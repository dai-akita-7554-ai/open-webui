"""Resolve approved public identifiers. Only one verified source per DOI leaves this request."""

import asyncio
import re
import unicodedata
from urllib.parse import urljoin, urlsplit

from open_webui.utils import doi_providers as providers
from open_webui.utils import vault_fetch, vault_web
from open_webui.utils.misc import is_host_allowed

API_HOSTS = {'api.crossref.org', 'www.ebi.ac.uk', 'eutils.ncbi.nlm.nih.gov', 'api.unpaywall.org'}
RANK = {'unavailable': 0, 'metadata': 1, 'abstract': 2, 'manuscript': 3, 'fulltext': 4}


async def public_get(url, limits):
    """Only fixed API destinations. Keep headers, contact parameters and exceptions out of results."""
    endpoint = vault_fetch.target(url)
    if endpoint.scheme != 'https' or endpoint.raw_host not in API_HOSTS or endpoint.port != 443:
        raise ValueError('Invalid metadata provider')
    # The OA XML is a full document and consumes one page of the shared budget.
    article = endpoint.raw_host == 'www.ebi.ac.uk' and endpoint.path.endswith('/fullTextXML')
    async with asyncio.timeout(limits.pageSeconds if article else limits.webSeconds):
        _, _, data = await vault_fetch.download(endpoint, limits, metadata=True)
    return bytes(data)


def lookup_terms(meta):
    """The user sees and separately approves the exact public title, author and year."""
    fields = [str(meta.get(k) or '').strip() for k in ('title', 'author', 'year')]
    text = ' '.join(fields)
    if (
        all(fields)
        and len(text) <= 256
        and text.isprintable()
        and re.fullmatch(r'[0-9]{4}', fields[2])
        and not re.search(r'[@<>\\{}]|://|\b(?:token|password|api_key)\b', text, re.I)
    ):
        return text
    return ''


def _key(s):
    return re.sub(r'[\W_]+', '', unicodedata.normalize('NFKC', s).casefold())


def _matches(page, doi, meta):
    """An identifier listed among other references is not a document identifier."""
    header = page.get('paper_doi', '').strip().lower()
    header = re.sub(r'^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)', '', header)
    title = _key(meta.get('title') or '')
    name = _key(meta.get('author') or '')
    year = str(meta.get('year') or '')
    heading = _key(page.get('paper_title') or page['title'])
    # Compare a declared title when available. Some publishers append the journal.
    if header.startswith('10.'):
        return header == doi and (not title or not page.get('paper_title') or title in heading)
    # Use only the beginning of a PDF. Never search the references for a match.
    front = re.split(r'(?im)^\s*(?:references|bibliography|参考文献)\s*$', page['text'][:2400])[0]
    if page.get('is_pdf'):
        heading = _key(front[:900])
        identifiers = re.findall(r'\b10\.\d{4,9}/[-._;()/:a-z0-9]+', front, re.I)
        if identifiers:
            return bool(title and title in heading and identifiers[0].lower().rstrip('.,;') == doi)
    if not title or len(title) < 10 or title not in heading:
        return False
    byline = page.get('author') or front
    date = page.get('year') or front
    return bool(name and year and name in _key(byline) and year in date)


def _candidate_url(value):
    url = vault_fetch.target(value)
    vault_fetch.check_scholarly_url(url)
    return str(url)


async def _optional(request):
    try:
        return await request
    except Exception:
        # Cancellation must propagate. Provider failures must not hide later routes.
        return {}


class _Article:
    def __init__(self, doi, state, limits, config, budget):
        self.doi = doi
        self.state = state
        self.limits = limits
        self.domains = config.get('web.search.domain.filter_list')
        self.budget = budget
        self.canonical = 'https://doi.org/' + doi
        self.meta = {}
        self.open_links = []
        self.save('unavailable', self.canonical, '')

    @property
    def best(self):
        return self.state.pages[self.doi]

    def save(self, access, url, text, *, title='', truncated=False):
        current = self.state.pages.get(self.doi)
        if current is not None:
            if RANK[current['access']] > RANK[access]:
                return
            if current['access'] == access and (truncated or len(current['text']) >= len(text)):
                return
        source = dict(
            doi=self.doi,
            access=access,
            url=url,
            title=('DOI ' + self.doi + ' · ' + (title or self.meta.get('title') or '')).rstrip(' ·')[:512],
            text=text[:250000],
            truncated=truncated or len(text) > 250000,
        )
        if access == 'unavailable':
            source['failed'] = True
        self.state.pages[self.doi] = source

    def metadata(self, record):
        if not record:
            return
        for key in ('title', 'author', 'year'):
            if record.get(key) and not self.meta.get(key):
                self.meta[key] = record[key]
        url = self.canonical
        if record.get('url'):
            try:
                url = _candidate_url(record['url'])
            except ValueError:
                pass
        fields = ' '.join(str(self.meta.get(key) or '') for key in ('author', 'year', 'title')).strip()
        if fields:
            self.save('metadata', url, fields)
        if record.get('abstract'):
            self.save('abstract', url, record['abstract'])

    async def get(self, url):
        if not is_host_allowed(urlsplit(url).hostname, self.domains):
            raise ValueError('Filtered scholarly provider')
        return await public_get(url, self.limits)

    async def europe(self, query=None):
        result = await _optional(providers.europe(self.doi, self.get, query=query))
        self.metadata(result)
        self.open_links.extend(result.get('links', []))
        if result.get('pmcid') and self.budget:
            self.budget -= 1
            xml = await _optional(providers.europe_full(self.doi, result['pmcid'], self.get))
            if xml.get('text'):
                access = 'manuscript' if xml.get('manuscript') else 'fulltext'
                self.save(
                    access, xml['url'], xml['text'], title=xml.get('title'), truncated=xml.get('truncated', False)
                )
                return access == 'fulltext'
        return False

    def save_page(self, page, final, manuscript):
        title = page.get('paper_title') or self.meta.get('title') or page['title']
        if page.get('has_body') and page['text'].strip():
            self.save(
                'manuscript' if manuscript else 'fulltext',
                final,
                page['text'],
                title=title,
                truncated=page.get('truncated', False),
            )
            return True
        if page.get('abstract'):
            self.save('abstract', final, page['abstract'], title=title, truncated=page.get('abstract_truncated', False))
        elif title:
            self.save('metadata', final, title, title=title)
        return False

    async def pages(self, links, manuscript=False):
        # Only follow PDF candidates discovered in the verified publication header
        # or official landing page. Do not recurse into other articles' bibliographies.
        pending = [(link, True) for link in links]
        while pending and self.budget > 0:
            value, follow = pending.pop(0)
            try:
                url = _candidate_url(value)
                if url in self.state.visited:
                    continue
                self.budget -= 1
                page = await vault_fetch.fetch_one(
                    url, self.limits, self.state.visited, scholarly=True, domains=self.domains
                )
                final = _candidate_url(page['url'])
                if not _matches(page, self.doi, self.meta):
                    continue
                if self.save_page(page, final, manuscript):
                    return True
                if follow and not page.get('is_pdf'):
                    for link in reversed(page.get('pdf_links', [])):
                        pdf = urljoin(final, link)
                        if urlsplit(pdf).hostname == urlsplit(final).hostname:
                            pending.insert(0, (pdf, False))
            except Exception:
                continue
        return False


async def _retry(article, query, config):
    doi = article.doi
    # Retry only explicitly reapproved public terms. An arbitrary query, DOI
    # reordering or changed record cannot silently expand this permission.
    if not lookup_terms(article.meta):
        if await article.europe():
            return
        if providers.configured() and not lookup_terms(article.meta):
            article.metadata(await _optional(providers.unpaywall(doi, article.get)))
        if not lookup_terms(article.meta):
            article.metadata(await _optional(providers.pubmed(doi, article.get)))
    if query != lookup_terms(article.meta) or article.best['access'] == 'fulltext':
        return
    if await article.europe(query=article.meta):
        return
    if article.best['access'] == 'manuscript' or not article.budget:
        return
    search = vault_web.WebRound(visited=article.state.visited.copy(), progress=article.state.progress)
    results = await vault_web.search_queries([query], config, article.limits, search)
    article.state.failed |= search.failed
    # Secondary links from search may be accepted versions. Never use snippets.
    await article.pages([row['url'] for row in results], manuscript=True)


async def _publisher(article, metadata):
    doi = article.doi
    # Start with the publisher, retaining room for an independently linked OA copy.
    if await article.pages([article.canonical]):
        return True
    public = {}
    if providers.configured() and article.budget:
        public = await _optional(providers.unpaywall(doi, article.get))
        article.metadata(public)
        if await article.pages(public.get('links', [])):
            return True
    if article.best['access'] != 'manuscript':
        if await article.pages(public.get('manuscript_links', []), manuscript=True):
            return True
    official = [*metadata.get('links', []), metadata.get('url'), *article.open_links]
    if await article.pages(filter(None, official)):
        return True
    if article.best['access'] == 'manuscript' or await article.pages(
        metadata.get('manuscript_links', []), manuscript=True
    ):
        return True
    return False


async def _resolve(article, query, config):
    doi = article.doi
    metadata = await _optional(providers.crossref(doi, article.get))
    article.metadata(metadata)
    if query:
        return await _retry(article, query, config)
    if await article.europe() or await _publisher(article, metadata):
        return
    if RANK[article.best['access']] < RANK['abstract']:
        article.metadata(await _optional(providers.pubmed(doi, article.get)))
    if terms := lookup_terms(article.meta):
        article.best['lookup'] = terms


async def resolve(dois, queries, config, limits, state):
    """A shared deadline is enforced by the caller; return completed entries on timeout."""
    slots = asyncio.Semaphore(min(limits.parallel, limits.searchParallel))
    # Reserve a fair share of page/PDF requests per identifier, including XML.
    articles = [
        _Article(doi, state, limits, config, limits.pages // len(dois) + int(i < limits.pages % len(dois)))
        for i, doi in enumerate(dois)
    ]

    async def run(index, article):
        async with slots:
            query = queries[index] if queries else ''
            state.attempted.append(query or article.doi)
            try:
                await _resolve(article, query, config)
            except Exception:
                state.failed = True

    await asyncio.gather(*(run(index, article) for index, article in enumerate(articles)))
