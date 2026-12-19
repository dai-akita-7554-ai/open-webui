"""On-demand BBS discovery. Cache feed metadata, never articles, comments or search terms."""

import asyncio
import datetime as dt
import json
import random
import time
from email.utils import parsedate_to_datetime

import aiohttp
from defusedxml.ElementTree import fromstring
from lxml import etree

from open_webui.retrieval.web.utils import is_identity_encoding
from open_webui.utils.misc import is_host_allowed
from open_webui.utils.vault_fetch import PublicOnly, validate_addresses
from open_webui.utils.vault_fetch import target as public_target

_JST = dt.timezone(dt.timedelta(hours=9))
_FEEDS = {
    'rss': (
        'https://b.hatena.ne.jp/entrylist.rss',
        'https://www.jaxa.jp/rss/press_j.rdf',
        'https://www.riken.jp/feed/press_feed/',
    ),
    'popular': ('https://b.hatena.ne.jp/hotentry.rss',),
}
_XML = {'application/xml', 'application/rdf+xml', 'application/rss+xml', 'text/xml'}
_HTML = {'text/html', 'application/xhtml+xml'}
_CREDENTIALS = {'auth', 'authorization', 'jwt', 'key', 'passwd', 'pwd', 'session', 'sessionid', 'sig'}
_cache = {}
_recent = {}


def target(value, previous=None):
    url = public_target(value, previous)
    host = url.raw_host.rstrip('.').lower()
    # Check literals and local names before DNS. The connector checks the actual
    # resolved addresses and locally attached networks again on every hop.
    if ':' in host or host.rsplit('.', 1)[-1].isdigit():
        validate_addresses(host, [host], [])
    elif '.' not in host or host.endswith(('.local', '.localhost', '.localdomain', '.lan', '.internal', '.arpa')):
        raise ValueError('Local article')
    for key in url.query:
        name = key.casefold().replace('-', '').replace('_', '')
        if name in _CREDENTIALS or name.endswith(
            ('token', 'signature', 'password', 'secret', 'credential', 'apikey', 'accesskey', 'authkey')
        ):
            raise ValueError('Credentialed article')
    return url


class _Connector(PublicOnly):
    """Retain the public DNS/redirect checks and apply the search domain policy too."""

    def __init__(self, domains):
        super().__init__(force_close=True, use_dns_cache=False)
        self.domains = domains

    async def _resolve_host(self, host, port, traces=None):
        rows = await super()._resolve_host(host, port, traces=traces)
        if not is_host_allowed([host, *(row['host'] for row in rows)], self.domains):
            raise ValueError('Excluded search destination')
        return rows


async def _download(value, domains, *, feed=False):
    url = target(value)
    maximum = 1_000_000 if feed else 3_000_000
    async with (
        asyncio.timeout(10),
        aiohttp.ClientSession(
            connector=_Connector(domains),
            auto_decompress=False,
            headers={'Accept-Encoding': 'identity'},
            cookie_jar=aiohttp.DummyCookieJar(),
            trust_env=False,
        ) as session,
    ):
        for _ in range(5):
            if not is_host_allowed(url.raw_host, domains):
                raise ValueError('Excluded search destination')
            async with session.get(url, allow_redirects=False) as response:
                if not feed and response.status in {301, 302, 303, 307, 308}:
                    url = target(response.headers['Location'], url)
                    continue
                if (
                    response.status != 200
                    or response.content_type not in (_XML if feed else _HTML)
                    or not is_identity_encoding(response.headers.getall('Content-Encoding', []))
                    or (response.content_length or 0) > maximum
                ):
                    raise ValueError('Unsupported response')
                data = bytearray()
                async for block in response.content.iter_chunked(65536):
                    if len(data) + len(block) > maximum:
                        raise ValueError('Response too large')
                    data.extend(block)
                return str(url), bytes(data)
    raise ValueError('Too many redirects')


def _date(value):
    if not isinstance(value, str) or not 0 < len(value) <= 80:
        return None
    try:
        try:
            stamp = dt.datetime.fromisoformat(value.strip())
        except ValueError:
            stamp = parsedate_to_datetime(value.strip())
        return (stamp if stamp.tzinfo else stamp.replace(tzinfo=_JST)).astimezone(_JST)
    except (TypeError, ValueError, OverflowError):
        return None


def _fresh(stamp):
    return stamp is not None and dt.timedelta() <= dt.datetime.now(_JST) - stamp <= dt.timedelta(days=1)


def _entries(source, data):
    root = fromstring(data, forbid_dtd=True)
    origin = target(source).raw_host
    items = []
    for node in root.findall('.//{*}item')[:100]:
        try:
            url = target(node.findtext('{*}link', '').strip())
        except ValueError:
            continue
        title = node.findtext('{*}title', '').strip()[:160]
        # A bookmark's date is not the publication date of the underlying article.
        stamp = None
        if origin != 'b.hatena.ne.jp' and url.raw_host == origin:
            stamp = _date(node.findtext('{*}date') or node.findtext('{*}pubDate'))
        if title and (stamp is None or _fresh(stamp)):
            items.append((str(url), title, stamp))
    return items


async def _feed(source, domains):
    if not is_host_allowed(target(source).raw_host, domains):
        return []
    now = time.monotonic()
    expires, entries = _cache.get(source, (0, []))
    if expires > now:
        return entries
    # Reserve before I/O so concurrent calls, failures and cancellations all respect the feed interval.
    _cache[source] = (now + 1800, [])
    _, data = await _download(source, domains, feed=True)
    items = await asyncio.to_thread(_entries, source, data)
    _cache[source] = (now + 1800, items)
    return items


async def discover(mode, query, domains):
    groups = await asyncio.gather(*(_feed(src, domains) for src in _FEEDS[mode]), return_exceptions=True)
    items = [item for rows in groups if isinstance(rows, list) for item in rows]
    random.shuffle(items)
    # Bigram overlap is useful for Japanese queries without spaces. Keep ties diverse.
    words = {query[i : i + 2].casefold() for i in range(len(query) - 1)}
    items.sort(key=lambda row: sum(w in row[1].casefold() for w in words), reverse=True)
    return items, all(isinstance(rows, Exception) for rows in groups)


def _structured_articles(page):
    for raw in page.xpath('./head/script[@type="application/ld+json"]/text()')[:8]:
        if len(raw) > 200000:
            continue
        try:
            data = json.loads(raw)
        except (ValueError, RecursionError):
            continue
        if isinstance(data, dict):
            data = data.get('@graph', [data])
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict) and str(item.get('@type')).endswith(('Article', 'BlogPosting')):
                    yield item


def _published(page, url):
    # Restrict dates to the document head. A comment or related story can be newer than this article.
    dates = page.xpath(
        './head/meta[@property="article:published_time" or @name="pubdate" or @name="parsely-pub-date" '
        'or @itemprop="datePublished"]/@content'
    )
    if dates:
        return _date(dates[0])
    articles = []
    for item in _structured_articles(page):
        ref = item.get('url') or item.get('mainEntityOfPage') or item.get('@id')
        if isinstance(ref, dict):
            ref = ref.get('@id')
        if ref:
            if isinstance(ref, str) and ref.split('#')[0] == url:
                return _date(item.get('datePublished'))
            continue
        articles.append(item)
    return _date(articles[0].get('datePublished')) if len(articles) == 1 else None


def _article(data, url, stamp, fresh=True):
    # Parse without executing page code, resolving entities or trusting a supplied canonical URL.
    page = etree.HTML(data, parser=etree.HTMLParser(encoding='utf-8', no_network=True))
    if page is None:
        raise ValueError('Missing article')
    published = _published(page, url) or stamp
    title = ' '.join(page.xpath('./head/title/text()')).strip()
    for element in page.xpath(
        '//script|//style|//noscript|//nav|//aside|//footer|//form|//svg|//template|//*[@hidden]'
    ):
        element.getparent().remove(element)
    content = page.find('.//article')
    if content is None:
        content = page.find('.//main')
    if content is None:
        content = page.find('.//body')
    text = ' '.join(' '.join(content.itertext()).split()) if content is not None else ''
    if not title or len(text) < 50:
        raise ValueError('Missing article text')
    row = dict(title=title[:160], url=url, text=text[:1500], full=True)
    if fresh:
        if not _fresh(published):
            return None
        row['published'] = published.date().isoformat()
    return row


async def read(link, domains, stamp=None, *, fresh=True):
    final, data = await _download(link, domains)
    return await asyncio.to_thread(_article, data, final, stamp if final == link else None, fresh)


async def pages(entries, domains):
    now = time.monotonic()
    for key in [key for key, expires in _recent.items() if expires <= now]:
        del _recent[key]
    selected = []
    for url, _, stamp in entries:
        if url in _recent or not is_host_allowed(target(url).raw_host, domains):
            continue
        if stamp and not _fresh(stamp):
            continue
        if len(_recent) >= 512:
            del _recent[next(iter(_recent))]
        _recent[url] = now + 1800
        selected.append((url, stamp))
        if len(selected) == 3:
            break

    rows = await asyncio.gather(*(read(url, domains, stamp) for url, stamp in selected), return_exceptions=True)
    count = sum(not isinstance(item, Exception) for item in rows)
    return [item for item in rows if isinstance(item, dict)], count, bool(rows) and count == 0
