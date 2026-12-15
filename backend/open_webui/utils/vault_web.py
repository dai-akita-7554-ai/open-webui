"""Search only approved terms. Do not invoke the document ingestion pipeline."""

import asyncio
import json
import sys
from urllib.parse import urlsplit

from open_webui.retrieval.web.main import get_filtered_results

# Isolate provider logs and timeouts. No prompts in argv, environment or error output.
_PROVIDER = """
import json, logging, sys
logging.disable(logging.CRITICAL)
from ddgs import DDGS
data = json.load(sys.stdin)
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
                'text': (row.get('body') or row.get('snippet') or '')[:3000],
            }
        )
        if len(sources) >= maximum:
            break
    return sources


async def search_queries(queries, config, limits):
    sources = {}
    for query in queries:
        async with asyncio.timeout(limits.webSeconds):
            rows = await provider(query, config, limits)
            filtered = await asyncio.to_thread(get_filtered_results, rows, config.get('web.search.domain.filter_list'))
            for source in clean_results(filtered, limits.results):
                sources.setdefault(source['url'], source)
    return list(sources.values())
