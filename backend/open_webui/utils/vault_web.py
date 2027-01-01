"""Search only approved terms. Do not invoke the document ingestion pipeline."""

import asyncio
import json
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from yarl import URL

from open_webui.retrieval.web.main import get_filtered_results
from open_webui.utils import lan_search

# Isolate provider logs and timeouts. No prompts in argv, environment or error output.
_PROVIDER = """
import json, logging, sys
logging.disable(logging.CRITICAL)
from ddgs import DDGS
data = json.load(sys.stdin)
if data['backend'] == 'duckduckgo':
    # DDGS silently switches to auto if the requested backend is unavailable.
    from ddgs.engines import ENGINES
    if 'duckduckgo' not in ENGINES['text']:
        raise ValueError('Provider unavailable')
with DDGS(timeout=data['timeout']) as engine:
    rows = engine.text(data['query'], safesearch='moderate', max_results=data['count'], backend=data['backend'])
    json.dump(rows,sys.stdout)
"""


async def provider(query, config, limits):
    if config['web.search.engine'] != 'duckduckgo':
        raise ValueError('Unsupported encrypted search provider')
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        '-c',
        _PROVIDER,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        data = dict(
            query=query,
            timeout=limits.webSeconds,
            count=limits.results,
            backend=config.get('web.search.ddgs_backend') or 'auto',
        )
        out, _ = await proc.communicate(json.dumps(data).encode())
        if proc.returncode:
            raise ValueError('Provider failed')
        return json.loads(out)
    finally:
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            await proc.wait()


def clean_results(rows, maximum):
    sources = []
    for row in rows:
        url = row.get('href') or row.get('url') or ''
        try:
            target = urlsplit(url)
            if target.scheme not in ('http', 'https') or not target.hostname or target.username is not None:
                continue
        except ValueError:
            continue
        if len(url) > 4096 or '\\' in url or any(c.isspace() for c in url):
            continue
        sources.append(
            {
                'url': url,
                'title': (row.get('title') or url)[:512],
                'snippet': True,
                'text': (row.get('body') or row.get('snippet') or '')[:3000],
            }
        )
        if len(sources) >= maximum:
            break
    return sources


def page_key(value):
    try:
        return str(URL(value).with_fragment(None))
    except ValueError:
        return value


@dataclass
class WebRound:
    """Transient progress for returning completed work even at the deadline."""

    visited: set[str] = field(default_factory=set)
    attempted: list[str] = field(default_factory=list)
    snippets: dict[str, dict] = field(default_factory=dict)
    pages: dict[str, dict] = field(default_factory=dict)
    failed: bool = False
    progress: Callable[[str, str], None] | None = None

    def sources(self):
        return [*self.pages.values(), *(v for k, v in self.snippets.items() if k not in self.pages)]


async def search_queries(queries, config, limits, state):
    # A fixed worker pool avoids allocating a task or a subprocess per proposed term.
    pending = iter(enumerate(queries))
    ranks = {}

    async def worker():
        for index, query in pending:
            state.attempted.append(query)
            try:
                async with asyncio.timeout(limits.webSeconds):
                    domains = config.get('web.search.domain.filter_list')
                    if config.get('lan_chat_search'):
                        # Only approved chat terms. Automated BBS visits have a separate policy.
                        fallback = {**config, 'web.search.ddgs_backend': 'duckduckgo'}
                        filtered = await lan_search.search(
                            query, limits.results, limits.webSeconds, domains,
                            lambda: provider(query, fallback, limits), state.progress,
                        )
                    else:
                        rows = await provider(query, config, limits)
                        filtered = await asyncio.to_thread(get_filtered_results, rows, domains)
                    for rank, source in enumerate(clean_results(filtered, limits.results)):
                        key = page_key(source['url'])
                        if key not in state.visited:
                            if key not in ranks or (rank, index) < ranks[key]:
                                ranks[key] = (rank, index)
                                state.snippets[key] = source
            except Exception:
                # Do not log search terms. Keep results from the other workers.
                state.failed = True

    await asyncio.gather(*(worker() for _ in range(min(limits.searchParallel, len(queries)))))
    # Give each query a chance at a full page before the page budget is spent.
    return [state.snippets[key] for key in sorted(ranks, key=ranks.get)]
