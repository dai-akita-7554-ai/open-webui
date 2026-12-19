"""Board-only public search. No account, consent token, attachment, or private index."""

import asyncio
import json
import sys
from time import monotonic

from open_webui.bbs import feeds
from open_webui.models.config import Config
from open_webui.models.vault_limits import VaultLimits
from open_webui.utils.misc import is_host_allowed
from open_webui.utils.vault_fetch import read_pages
from open_webui.utils.vault_web import WebRound, clean_results, page_key, search_queries

_links = {}
_NEWS = """
import json, logging, sys
logging.disable(logging.CRITICAL)
from ddgs import DDGS
data = json.load(sys.stdin)
with DDGS(timeout=12) as engine:
    rows = engine.news(data['query'], region='jp-jp', timelimit='d', safesearch='moderate',
                       max_results=5, backend=data['backend'])
    json.dump(rows,sys.stdout)
"""


async def policy():
    config = await Config.get_many(
        'web.search.enable', 'web.search.engine', 'web.search.ddgs_backend', 'web.search.domain.filter_list'
    )
    return config if config.get('web.search.enable') and config.get('web.search.engine') == 'duckduckgo' else None


async def read_link(url):
    """Read one URL from a published post with the current Web policy, never via a search provider."""
    config = await policy()
    if not config:
        raise PermissionError
    domains = config.get('web.search.domain.filter_list')
    failed = dict(items=[], pages=0, failed=True, queries=0)
    try:
        link = feeds.target(url)
        if not is_host_allowed(link.raw_host, domains):
            return failed
        # Include the filter so a cached redirect cannot bypass a policy change.
        key = (str(link), tuple(domains or ()))
        now = monotonic()
        for old in [k for k, (expires, _) in _links.items() if expires <= now]:
            del _links[old]
        if key not in _links:
            if len(_links) >= 128:
                del _links[next(iter(_links))]
            # A failed or preempted read gets a short cooldown, without retaining diagnostics.
            _links[key] = (now + 60, None)
            page = await feeds.read(str(link), domains, fresh=False)
            if key in _links:
                _links[key] = (now + 1800, page)
        else:
            page = _links[key][1]
    except Exception:
        return failed
    return dict(items=[page.copy()], pages=1, failed=False, queries=0) if page else failed


async def _headlines(query, config):
    # DDGS is blocking. Isolate it and terminate on foreground preemption, as for regular web search.
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        '-c',
        _NEWS,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        async with asyncio.timeout(15):
            data = dict(query=query, backend=config.get('web.search.ddgs_backend') or 'auto')
            out, _ = await proc.communicate(json.dumps(data).encode())
        if proc.returncode:
            raise ValueError('News search failed')
        entries = []
        for item in clean_results(json.loads(out), 5):
            try:
                url = feeds.target(item['url'])
            except ValueError:
                continue
            entries.append((str(url), item['title'], None))
        return entries
    finally:
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            await proc.wait()


async def _ordinary(query, config):
    limits = VaultLimits(results=5, pages=3, webSeconds=15, pageSeconds=15, webPdfMB=8)
    state = WebRound()
    results = await search_queries([query], config, limits, state)
    domains = config.get('web.search.domain.filter_list')
    if domains:
        # With a custom domain policy use the policy-aware HTML reader, including on redirects.
        # Unsupported content (e.g. PDF) remains a search snippet in that case.
        loaded = await asyncio.gather(
            *(feeds.read(row['url'], domains, fresh=False) for row in results[: limits.pages]),
            return_exceptions=True,
        )
        for row, page in zip(results, loaded):
            state.pages[page_key(row['url'])] = page if isinstance(page, dict) else {**row, 'failed': True}
    elif results:
        await read_pages([], results, limits, state)
    # Unvisited snippets and failed downloads can both have a title and non-empty text.
    items = []
    for i, row in enumerate(state.sources()):
        try:
            url = feeds.target(row['url'])
        except ValueError:
            continue
        if row.get('text') and is_host_allowed(url.raw_host, domains):
            full = i < len(state.pages) and not row.get('failed')
            items.append(dict(url=str(url), title=row['title'][:160], text=row['text'][:1500], full=full))
    return dict(items=items, pages=sum(item['full'] for item in items), failed=state.failed, queries=1)


async def lookup(query, mode='web'):
    if (
        not isinstance(query, str)
        or not query.strip()
        or len(query) > 256
        or not query.isprintable()
        or mode not in ('web', 'news', 'follow', 'rss', 'popular')
    ):
        raise ValueError('Invalid search')
    config = await policy()
    if not config:
        raise PermissionError
    queries = int(mode in ('web', 'news', 'follow'))
    domains = config.get('web.search.domain.filter_list')
    try:
        async with asyncio.timeout(40):
            if mode == 'web':
                return await _ordinary(query, config)
            if queries:
                entries, failed = await _headlines(query, config), False
            else:
                entries, failed = await feeds.discover(mode, query, domains)
            items, count, unavailable = await feeds.pages(entries, domains)
            return dict(items=items, pages=count, failed=failed or unavailable, queries=queries)
    except Exception:
        return dict(items=[], pages=0, failed=True, queries=queries)


async def search(query):
    """Keep the legacy board adapter free of internal diagnostics."""
    return [{k: row[k] for k in ('url', 'title', 'text')} for row in (await lookup(query))['items']]
