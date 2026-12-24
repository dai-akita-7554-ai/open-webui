"""Bounded public web fetch. Check resolved destinations on every connection, including redirects."""

import asyncio
import ipaddress
import socket
import sys
from pathlib import Path

import aiohttp
import psutil
from open_webui.retrieval.web.utils import WEB_FETCH_FILTER_LIST, _embedded_ipv4, is_identity_encoding
from open_webui.utils.misc import is_host_allowed
from open_webui.utils.vault_web import WebRound, page_key
from yarl import URL


def networks():
    for addrs in psutil.net_if_addrs().values():
        for a in addrs:
            if a.family in (socket.AF_INET, socket.AF_INET6):
                host = ipaddress.ip_address(a.address.split('%')[0])
                prefix = int(ipaddress.ip_address(a.netmask)).bit_count() if a.netmask else host.max_prefixlen
                yield ipaddress.ip_network((host, prefix), strict=False)


def validate_addresses(host, addresses, local):
    items = [ipaddress.ip_address(a) for a in addresses]
    items.extend([ip for a in items for ip in _embedded_ipv4(a)])
    if not items or any(
        not ip.is_global or ip.is_multicast or ip.is_reserved or any(ip in network for network in local) for ip in items
    ):
        raise ValueError('Not a public destination')
    if not is_host_allowed([host, *map(str, items)], WEB_FETCH_FILTER_LIST):
        raise ValueError('Filtered destination')


class PublicOnly(aiohttp.TCPConnector):
    async def _resolve_host(self, host, port, traces=None):
        results = await super()._resolve_host(host, port, traces=traces)
        validate_addresses(host, [result['host'] for result in results], list(networks()))
        return results


def target(value, previous=None):
    if len(value) > 4096 or '\\' in value or any(not c.isprintable() or c.isspace() for c in value):
        raise ValueError('Invalid URL')
    url = URL(value)
    if previous:
        url = previous.join(url)
    if (
        url.scheme not in ('http', 'https')
        or not url.raw_host
        or url.user is not None
        or url.password is not None
        or url.port not in (80, 443)
        or '%' in url.raw_host
        or len(str(url)) > 4096
    ):
        raise ValueError('Invalid web destination')
    if not is_host_allowed(url.raw_host, WEB_FETCH_FILTER_LIST):
        raise ValueError('Filtered destination')
    return url.with_fragment(None)


def check_scholarly_url(url, domains=None):
    if (
        url.scheme != 'https'
        or url.port != 443
        or not is_host_allowed(url.raw_host, domains)
        or any(
            key.lower()
            in {
                'token',
                'key',
                'password',
                'signature',
                'access_token',
                'api_key',
                'x-amz-signature',
                'x-amz-credential',
                'x-amz-security-token',
                'email',
            }
            for key in url.query
        )
    ):
        raise ValueError('Unsafe scholarly URL')


async def download(url, limits, visited=None, *, metadata=False, scholarly=False, domains=None):
    loop = asyncio.get_running_loop()
    start = loop.time()
    async with (
        aiohttp.ClientSession(
            connector=PublicOnly(force_close=True, use_dns_cache=False),
            cookie_jar=aiohttp.DummyCookieJar(),
            trust_env=False,
            auto_decompress=False,
            headers={'Accept-Encoding': 'identity'},
            timeout=aiohttp.ClientTimeout(total=None, connect=limits.connectSeconds),
        ) as session,
        asyncio.timeout(limits.pageSeconds) as timeout,
    ):
        for _ in range(6):
            if scholarly:
                check_scholarly_url(url, domains)
            if visited is not None:
                if str(url) in visited:
                    raise ValueError('Already visited')
                visited.add(str(url))
            async with session.get(url, allow_redirects=False) as response:
                if response.status in {301, 302, 303, 307, 308}:
                    if metadata:
                        # A provider URL may include a contact email. Never forward it.
                        raise ValueError('Metadata redirect')
                    url = target(response.headers['Location'], url)
                    continue
                if response.status != 200 or not is_identity_encoding(response.headers.getall('Content-Encoding', [])):
                    raise ValueError('Unsupported response')
                kind = response.content_type
                if metadata:
                    if kind not in {
                        'application/json',
                        'application/xml',
                        'text/xml',
                        'application/vnd.crossref-api-message+json',
                    }:
                        raise ValueError('Unsupported metadata')
                elif kind not in {'application/pdf', 'text/html', 'application/xhtml+xml'}:
                    raise ValueError('Unsupported document')
                pdf = kind == 'application/pdf'
                timeout.reschedule(start + (limits.webPdfSeconds if pdf else limits.pageSeconds))
                maximum = (limits.webPdfMB if pdf else limits.pageMB) * 1_000_000
                if metadata:
                    maximum = min(maximum, 10_000_000)
                if (response.content_length or 0) > maximum:
                    raise ValueError('Document too large')
                data = bytearray()
                async for block in response.content.iter_chunked(65536):
                    if len(data) + len(block) > maximum:
                        raise ValueError('Document too large')
                    data.extend(block)
                return str(url), kind, data
    raise ValueError('Too many redirects')


async def fetch_one(value, limits, visited=None, *, scholarly=False, domains=None):
    import json

    url, kind, data = await download(target(value), limits, visited, scholarly=scholarly, domains=domains)
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        str(Path(__file__).with_name('vault_extract.py')),
        kind,
        *(['scholarly'] if scholarly else []),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        async with asyncio.timeout(limits.extractSeconds):
            out, _ = await proc.communicate(data)
            result = json.loads(out)
            if not result['text'] and not (scholarly and result.get('pdf_links')):
                raise ValueError('No text')
            return {**result, 'url': url, 'title': result['title'] or url}
    finally:
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            await proc.wait()


async def read_pages(urls, results, limits, state=None):
    state = state or WebRound()
    budget = asyncio.Semaphore(limits.parallel)
    selected = {page_key(url): url for url in urls}
    for row in results:
        key = page_key(row['url'])
        state.snippets.setdefault(key, row)
        selected.setdefault(key, row['url'])

    async def read(key, url):
        async with budget:
            try:
                page = await fetch_one(url, limits, state.visited)
                # Retain the approved identifier after a redirect to a publisher or repository.
                if url.startswith('https://doi.org/'):
                    doi = url.removeprefix('https://doi.org/')
                    page = {**page, 'title': f'DOI {doi} · {page.get("title") or page["url"]}'[:512]}
                state.pages[key] = page
            except Exception:
                fallback = state.snippets.get(key, {'url': url, 'title': url[:512], 'text': ''})
                state.pages[key] = {**fallback, 'failed': True}

    targets = [(key, url) for key, url in selected.items() if key not in state.visited][:limits.pages]
    await asyncio.gather(*(read(key, url) for key, url in targets))
    # Restore manual URL priority and stable citation order after concurrent reads.
    state.pages = {key: state.pages[key] for key, _ in targets}
    return state.sources()
