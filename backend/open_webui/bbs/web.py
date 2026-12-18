"""Board-only public search. No account, consent token, attachment, or private index."""

import asyncio

from open_webui.models.config import Config
from open_webui.models.vault_limits import VaultLimits
from open_webui.utils.vault_fetch import read_pages
from open_webui.utils.vault_web import WebRound, search_queries


async def policy():
    config = await Config.get_many(
        'web.search.enable', 'web.search.engine', 'web.search.ddgs_backend', 'web.search.domain.filter_list'
    )
    return config if config.get('web.search.enable') and config.get('web.search.engine') == 'duckduckgo' else None


async def search(query):
    if not isinstance(query, str) or not query.strip() or len(query) > 256 or not query.isprintable():
        raise ValueError('Invalid search')
    config = await policy()
    if not config:
        raise PermissionError
    # Limits on one fetch, not a per-user, thread or lifetime query quota.
    limits = VaultLimits(results=5, pages=3, webSeconds=15, pageSeconds=15, webPdfMB=8)
    state = WebRound()
    async with asyncio.timeout(40):
        results = await search_queries([query], config, limits, state)
        if not results:
            return []
        pages = await read_pages([], results, limits, state)
    return [
        {'url': row['url'], 'title': row['title'][:160], 'text': row['text'][:1500]} for row in pages if row.get('text')
    ]
