"""Send one approved search term to Tavily with one DuckDuckGo fallback."""

import asyncio
import inspect
import json
import os
import re
import stat
from pathlib import Path

import aiohttp
import validators
from open_webui.retrieval.web.main import get_filtered_results
from open_webui.retrieval.web.utils import is_identity_encoding

_KEY_PATH = 'LAN_CHAT_TAVILY_KEY_FILE'


def configured():
    """Report the selected policy, even when a key is temporarily unavailable."""
    return bool(os.getenv(_KEY_PATH))


def _key():
    # Read on each attempt so rotating or removing the key requires no restart.
    path = Path(os.environ[_KEY_PATH])
    if not path.is_absolute():
        return None
    directory = os.open(path.parent, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY)
    try:
        parent = os.fstat(directory)
        if parent.st_uid != os.getuid() or parent.st_mode & 0o077:
            return None
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, 'rb') as file:
            info = os.fstat(fd)
            if (
                not stat.S_ISREG(info.st_mode)
                or stat.S_IMODE(info.st_mode) != 0o600
                or info.st_uid != os.getuid()
                or info.st_nlink != 1
            ):
                return None
            value = file.read(512).removesuffix(b'\n').removesuffix(b'\r')
            if re.fullmatch(rb'tvly-[a-zA-Z0-9._~-]{12,240}', value):
                return value.decode('ascii')
    finally:
        os.close(directory)


async def _tavily(query, count, key):
    payload = {'query': query, 'search_depth': 'basic', 'max_results': min(count, 20)}
    headers = {'Authorization': 'Bearer ' + key, 'Accept-Encoding': 'identity'}
    async with (
        aiohttp.ClientSession(trust_env=False, auto_decompress=False, cookie_jar=aiohttp.DummyCookieJar()) as client,
        client.post('https://api.tavily.com/search', json=payload, headers=headers, allow_redirects=False) as response,
    ):
        if response.status != 200 or not is_identity_encoding(response.headers.getall('Content-Encoding', [])):
            return []
        raw = bytearray()
        async for chunk in response.content.iter_chunked(65536):
            raw.extend(chunk)
            if len(raw) > 1_000_000:
                return []
    data = json.loads(raw)
    if not isinstance(data, dict) or key in str(data):
        return []
    return data.get('results')


def _usable(rows, count, filters, *, tavily):
    # vault_fetch imports vault_web, which also uses this provider.
    from open_webui.utils.vault_fetch import target, validate_addresses

    if not isinstance(rows, list):
        return []
    parsed = []
    # Bound work on unexpected extra results before processing URLs or resolving filter entries.
    for row in rows[: max(50, count)]:
        if not isinstance(row, dict):
            continue
        url = row.get('url') if tavily else row.get('href') or row.get('url')
        title = row.get('title')
        text = row.get('content') if tavily else row.get('body') or row.get('snippet')
        title = url if title is None or title == '' else title
        text = '' if text is None else text
        if not all(isinstance(field, str) for field in (url, title, text)):
            continue
        try:
            # JSON can represent unpaired surrogates that cannot reach a UTF-8 response.
            title.encode()
            text.encode()
            host = target(url).raw_host.lower().rstrip('.')
            if not validators.url(url, strict_query=False):
                continue
            if ':' in host or host.rsplit('.', 1)[-1].isdigit():
                validate_addresses(host, [host], [])
            elif host.endswith(('.local', '.localhost', '.localdomain', '.lan', '.internal', '.arpa')):
                continue
        except ValueError:
            continue
        parsed.append({'href': url, 'title': title[:512], 'body': text[:3000]})
    return get_filtered_results(parsed, filters)[:count]


async def search(query, count, timeout, filters, fallback, progress=None, *, allow_primary=True):
    """Search within one deadline. The caller owns authorization and cancellation."""
    if not isinstance(query, str) or not query.strip() or count <= 0:
        return []
    if timeout <= 0:
        raise TimeoutError

    async def announce(provider):
        if progress is not None:
            update = progress(provider, query)
            if inspect.isawaitable(update):
                await update

    async with asyncio.timeout(timeout):
        key = None
        if allow_primary and configured():
            try:
                key = _key()
            except OSError:
                pass
        if key:
            await announce('Tavily')
            try:
                # Reserve half the budget for DuckDuckGo even on a slow first provider.
                async with asyncio.timeout(timeout / 2):
                    rows = await _tavily(query, count, key)
                    results = await asyncio.to_thread(_usable, rows, count, filters, tavily=True)
                if results:
                    return results
            except Exception:
                # Never log terms, provider bodies or request credentials. Cancellation propagates.
                pass
        await announce('DuckDuckGo')
        try:
            rows = await fallback()
            return await asyncio.to_thread(_usable, rows, count, filters, tavily=False)
        except TimeoutError:
            raise TimeoutError('Search timed out') from None
        except Exception:
            raise ValueError('Search provider failed') from None
