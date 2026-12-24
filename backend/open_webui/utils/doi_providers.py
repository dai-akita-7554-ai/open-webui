"""Metadata and open article providers. Only the caller's bounded public client performs I/O."""

import asyncio
import html
import json
import os
import re
import time
import unicodedata
from urllib.parse import quote, urlencode, urlsplit

from defusedxml.ElementTree import fromstring

_EUROPE = 'https://www.ebi.ac.uk/europepmc/webservices/rest'
_PUBMED = 'https://eutils.ncbi.nlm.nih.gov/entrez/eutils'
_PMC = re.compile(r'PMC[0-9]{1,14}')
_PMID = re.compile(r'[0-9]{1,12}')
_MAX_TEXT = 250_000


class _Paced:
    """Serialize public requests in this server and space out starts without caching queries."""

    def __init__(self, spacing):
        self.lock = asyncio.Lock()
        self.spacing = spacing
        self.next_start = 0

    async def __call__(self, get, url):
        async with self.lock:
            await asyncio.sleep(max(0, self.next_start - time.monotonic()))
            self.next_start = time.monotonic() + self.spacing
            return await get(url)


_crossref = _Paced(0.21)  # Public pool, one concurrent request and at most five per second.
_ncbi = _Paced(0.35)  # All E-utilities share the same unauthenticated limit.


def valid_doi(doi: str) -> bool:
    return (
        isinstance(doi, str)
        and len(doi) <= 256
        and re.fullmatch(r'10\.[0-9]{4,9}/[A-Za-z0-9._;()/:-]+', doi) is not None
        and not doi.endswith('/')
        and '..' not in doi
        and '://' not in doi
        and '.' not in doi.split('/')
    )


def _plain(value):
    # Crossref and Europe PMC abstracts can contain inline HTML or JATS markup.
    if not isinstance(value, str):
        return ''
    return ' '.join(html.unescape(re.sub(r'</?[A-Za-z][^<>]*>', ' ', value)).split())


def _text(node):
    return ' '.join(''.join(node.itertext()).split()) if node is not None else ''


def _url(value):
    # The downloader separately checks the public destination and every redirect.
    if not isinstance(value, str) or len(value) > 4096 or re.search(r'[\s\\<>"\x00-\x1f]', value):
        return ''
    try:
        url = urlsplit(value)
        if url.scheme == 'https' and url.hostname and url.username is None and url.port in (None, 443):
            return value
    except ValueError:
        pass
    return ''


def _metadata(doi, title, author, year, abstract='', *, url='', links=(), manuscripts=()):
    def unique(items):
        return list(dict.fromkeys(filter(None, map(_url, items))))[:8]

    return {
        'doi': doi.lower(),
        'title': _plain(title)[:512],
        'author': _plain(author)[:100],
        'year': str(year) if re.fullmatch('[0-9]{4}', str(year)) else '',
        'abstract': _plain(abstract),
        'url': _url(url) or 'https://doi.org/' + doi,
        'links': unique(links),
        'manuscript_links': unique(manuscripts),
    }


async def crossref(doi, get):
    if not valid_doi(doi):
        return {}
    # Crossref expects the original forward slashes, including any in the suffix.
    response = await _crossref(get, 'https://api.crossref.org/works/' + quote(doi, safe='/'))
    item = json.loads(response).get('message') or {}
    if (item.get('DOI') or '').lower() != doi.lower():
        return {}
    date = item.get('published') or item.get('issued') or {}
    first_date = (date.get('date-parts') or [[]])[0]
    links, manuscripts = [], []
    for link in sorted(item.get('link') or [], key=lambda row: row.get('content-type') != 'application/pdf'):
        if link.get('intended-application') not in (None, 'text-mining', 'unspecified'):
            continue
        if link.get('content-type') not in (None, 'application/pdf', 'text/html', 'unspecified'):
            continue
        version = link.get('content-version')
        if version in (None, 'vor', 'unspecified'):
            links.append(link.get('URL'))
        elif version == 'am':
            manuscripts.append(link.get('URL'))
    return _metadata(
        doi,
        (item.get('title') or [''])[0],
        (item.get('author') or [{}])[0].get('family'),
        first_date[0] if first_date else '',
        item.get('abstract'),
        url=item.get('resource', {}).get('primary', {}).get('URL'),
        links=links,
        manuscripts=manuscripts,
    )


def _key(text):
    return ''.join(c for c in unicodedata.normalize('NFKC', text).casefold() if c.isalnum())


def _matched(doi, row, query):
    actual = row['doi']
    if query is None:
        return actual == doi.lower()
    # Some PubMed records have an extra slash after the registrant. Never repair
    # a DOI blindly or accept a different DOI just because titles are similar.
    return (
        actual in ('', doi.lower(), doi.lower().replace('/', '//', 1))
        and _key(row.get('title') or '') == _key(query['title'])
        and _key(row.get('author') or '') == _key(query['author'])
        and row.get('year') == query['year']
    )


async def europe(doi, get, *, query=None):
    if not valid_doi(doi):
        return {}
    expression = f'DOI:"{doi}"'
    if query is not None:
        # Only the independently approved public fields may be used here.
        title, author, year = (query.get(key) or '' for key in ('title', 'author', 'year'))
        if not (_key(title) and _key(author) and re.fullmatch('[0-9]{4}', year)):
            return {}
        title, author = (re.sub(r'["\\]', ' ', field) for field in (title, author))
        expression = f'TITLE:"{title}" AND AUTH:"{author}" AND FIRST_PDATE:{year}'
    params = urlencode(dict(query=expression, resultType='core', format='json', pageSize=10))
    items = json.loads(await get(f'{_EUROPE}/search?{params}')).get('resultList', {}).get('result', [])
    matches = []
    for item in items:
        authors = (item.get('authorList') or {}).get('author') or [{}]
        pmcid = item.get('pmcid') or ''
        pmid = item.get('pmid') or ''
        url = f'https://pubmed.ncbi.nlm.nih.gov/{pmid}/' if _PMID.fullmatch(pmid) else ''
        locations = (item.get('fullTextUrlList') or {}).get('fullTextUrl') or []
        locations = sorted(locations, key=lambda entry: entry.get('documentStyle') != 'pdf')
        meta = _metadata(
            item.get('doi') or '',
            item.get('title'),
            authors[0].get('lastName'),
            item.get('pubYear'),
            item.get('abstractText'),
            url=url,
            links=[entry.get('url') for entry in locations if entry.get('availabilityCode') == 'OA'],
        )
        if not _matched(doi, meta, query):
            continue
        meta['doi'] = doi.lower()
        meta['url'] = url or 'https://doi.org/' + doi
        if _PMC.fullmatch(pmcid) and item.get('isOpenAccess') == 'Y':
            meta['pmcid'] = pmcid
        matches.append(meta)
    return max(matches, key=lambda m: (bool(m.get('pmcid')), len(m['abstract'])), default={})


def _jats_text(element):
    for node in element.iter():
        if node.tag in ('title', 'p', 'sec', 'list-item', 'tr', 'caption'):
            node.tail = '\n' + (node.tail or '')
        elif node.tag in ('td', 'th'):
            node.tail = ' ' + (node.tail or '')
    return '\n'.join(line.strip() for line in ''.join(element.itertext()).splitlines() if line.strip())


def _body(data, doi, pmcid):
    # Both JATS and PubMed may declare a PUBLIC DTD. Never fetch it or process entities.
    root = fromstring(data, forbid_entities=True, forbid_external=True)
    meta = root.find('./front/article-meta')
    body = root.find('body')
    if root.tag != 'article' or meta is None or body is None:
        return {}
    # Never accept a DOI from the bibliography, cited papers or editorial comments.
    ids = meta.findall('article-id[@pub-id-type="doi"]')
    if len(ids) != 1 or _text(ids[0]).lower() != doi.lower():
        return {}
    abstract = meta.find('abstract')
    summary = _jats_text(abstract) if abstract is not None else ''
    for child in list(body):
        if (
            child.tag == 'abstract'
            or child.get('sec-type') == 'abstract'
            or _key(_text(child.find('title'))) == 'abstract'
        ):
            body.remove(child)
    text = _jats_text(body)
    if not text or (summary and _key(text) == _key(summary)):
        return {}
    if summary:
        text = summary + '\n\n' + text
    return {
        'doi': doi.lower(),
        'title': _text(meta.find('title-group/article-title'))[:512],
        'manuscript': meta.find('article-id[@pub-id-type="manuscript"]') is not None,
        'text': text[:_MAX_TEXT],
        'url': f'https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/',
        'truncated': len(text) > _MAX_TEXT,
    }


async def europe_full(doi, pmcid, get):
    if not valid_doi(doi) or not _PMC.fullmatch(pmcid or ''):
        return {}
    data = await get(f'{_EUROPE}/{pmcid}/fullTextXML')
    return await asyncio.to_thread(_body, data, doi, pmcid)


async def pubmed(doi, get):
    if not valid_doi(doi):
        return {}
    params = urlencode(dict(db='pubmed', retmode='json', retmax=3, term=f'"{doi}"[AID]'))
    result = json.loads(await _ncbi(get, f'{_PUBMED}/esearch.fcgi?{params}')).get('esearchresult') or {}
    ids = [x for x in result.get('idlist', []) if isinstance(x, str) and _PMID.fullmatch(x)][:3]
    if not ids:
        return {}
    params = urlencode(dict(db='pubmed', retmode='xml', id=','.join(ids)))
    data = await _ncbi(get, f'{_PUBMED}/efetch.fcgi?{params}')
    root = fromstring(data, forbid_entities=True, forbid_external=True)
    for item in root.findall('PubmedArticle'):
        pmid = item.findtext('./MedlineCitation/PMID')
        actual = item.findtext('./PubmedData/ArticleIdList/ArticleId[@IdType="doi"]') or ''
        article = item.find('./MedlineCitation/Article')
        if pmid not in ids or actual.lower() != doi.lower() or article is None:
            continue
        return _metadata(
            doi,
            _text(article.find('ArticleTitle')),
            article.findtext('./AuthorList/Author/LastName'),
            article.findtext('./Journal/JournalIssue/PubDate/Year') or article.findtext('./ArticleDate/Year'),
            ' '.join(_text(part) for part in article.findall('./Abstract/AbstractText')),
            url=f'https://pubmed.ncbi.nlm.nih.gov/{pmid}/',
        )
    return {}


def _email():
    value = os.getenv('LAN_CHAT_UNPAYWALL_EMAIL', '').strip()
    return value if re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', value) else ''


def configured():
    return bool(_email())


async def unpaywall(doi, get):
    email = _email()
    if not email or not valid_doi(doi):
        return {}
    url = 'https://api.unpaywall.org/v2/' + quote(doi, safe='/') + '?' + urlencode({'email': email})
    item = json.loads(await get(url))
    if (item.get('doi') or '').lower() != doi.lower() or item.get('is_oa') is not True:
        return {}
    links, manuscripts = [], []
    for loc in [item.get('best_oa_location') or {}, *(item.get('oa_locations') or [])]:
        version = loc.get('version')
        if version in ('publishedVersion', 'acceptedVersion'):
            dest = links if version == 'publishedVersion' else manuscripts
            dest.extend((loc.get('url_for_pdf'), loc.get('url_for_landing_page'), loc.get('url')))
    return _metadata(
        doi,
        item.get('title'),
        (item.get('z_authors') or [{}])[0].get('family'),
        item.get('year'),
        links=links,
        manuscripts=manuscripts,
    )
