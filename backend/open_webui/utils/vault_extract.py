"""Short-lived, memory-only text extraction for public web documents."""

import io
import json
import logging
import re
import sys


def article_metadata(soup, body):
    """Extract identifiers from the publication header, never from its bibliography."""
    meta = {}
    for tag in soup.find_all('meta', content=True):
        key = (tag.get('name') or tag.get('property') or '').lower()
        meta.setdefault(key, tag['content'].strip())

    def first(*names):
        return next((meta[name] for name in names if meta.get(name)), '')

    maximum_abstract = 20000
    abstract = first('citation_abstract')
    node = body.select_one('#abstract, .abstract, [role="doc-abstract"], .c-article-section__content[id^="Abs"]')
    if node:
        abstract = node.get_text(' ', strip=True) or abstract
    links = [first('citation_pdf_url', 'eprints.document_url')]
    for tag in soup.select('link[type="application/pdf"][href], a[href]'):
        href = tag['href']
        # A PDF linked by a cited paper is not a download for this article.
        if tag.name == 'a':
            if not re.fullmatch(
                r'(?:(?:download|view|full text) )?pdf(?:\s*\(.*\))?', tag.get_text(' ', strip=True), re.I
            ):
                continue
            if (
                tag.find_parent(['li', 'aside', 'footer'])
                or tag.find_parent(id=re.compile('ref|biblio|supplement', re.I))
                or tag.find_parent(class_=re.compile('ref-list|bibliograph|supplement', re.I))
            ):
                continue
        links.append(href)
        if len(links) >= 6:
            break
    # Extracted text is already saved. Exclude structured abstracts and
    # reference lists from detection of the actual article sections.
    if node is not None:
        node.extract()
    for refs in body.select('#references, .references, [role="doc-bibliography"], .ref-list, .bibliography'):
        refs.extract()
    headings = [h.get_text(' ', strip=True).lower() for h in body.select('h1,h2,h3,h4')]
    # Reject navigation-only section lists, abstracts and subscription previews.
    sections = sum(
        any(re.search(pattern, h) for h in headings)
        for pattern in (
            r'introduction|background|はじめに|序論|背景',
            r'method|materials|手法|方法',
            r'results?|findings|結果',
            r'discussion|conclusion|考察|結論',
        )
    )
    paragraphs = sum(len(p.get_text(strip=True)) for p in body.find_all('p'))
    return dict(
        paper_doi=first('citation_doi', 'dc.identifier.doi', 'prism.doi', 'dc.identifier')[:512],
        paper_title=first('citation_title', 'dc.title', 'og:title')[:512],
        author=first('citation_author', 'dc.creator')[:256],
        year=first('citation_publication_date', 'citation_date', 'dc.date')[:48],
        abstract=abstract[:maximum_abstract],
        abstract_truncated=len(abstract) > maximum_abstract,
        pdf_links=[url for url in links if url and len(url) <= 4096],
        has_body=paragraphs > 800 + (len(abstract) if node is None else 0)
        and (sections >= 2 or body.select_one('[itemprop="articleBody"]') is not None),
    )


def extract(data, kind, scholarly=False):
    maximum = 250_000
    if kind == 'application/pdf':
        from pypdf import PdfReader

        pdf = PdfReader(io.BytesIO(data))
        pages = []
        left = maximum
        missing = False
        for i, page in enumerate(pdf.pages, 1):
            text = (page.extract_text() or '').strip()
            if not text:
                missing = True
            if text:
                pages.append(f'[p.{i}] {text[:left]}')
                left -= len(text)
                if left <= 0:
                    break
        result = {'text': '\n\n'.join(pages), 'title': '', 'truncated': missing or left <= 0}
        if scholarly:
            metadata = pdf.metadata or {}
            result.update(
                is_pdf=True,
                paper_doi=str(metadata.get('/doi') or metadata.get('/DOI') or '')[:512],
                paper_title=str(metadata.get('/Title') or '')[:512],
                author=str(metadata.get('/Author') or '')[:256],
                has_body=len(result['text']) > 1500
                and (
                    len(pages) > 1
                    or bool(re.search(r'\b(?:methods|results|discussion)\b|方法|考察', result['text'], re.I))
                ),
            )
        return result
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(data, 'html.parser')
    title = soup.title.get_text(strip=True)[:512] if soup.title else ''
    for tag in soup.select(
        'script,style,noscript,nav,footer,aside,iframe,form,svg,template,[hidden],.ad,.ads,.advertisement'
    ):
        tag.decompose()
    body = soup.find('article') or soup.find('main') or soup.body or soup
    text = body.get_text('\n', strip=True)
    result = {'text': text[:maximum], 'title': title, 'truncated': len(text) > maximum}
    if scholarly:
        result.update(article_metadata(soup, body))
    return result


if __name__ == '__main__':
    logging.disable(logging.CRITICAL)
    if sys.platform.startswith('linux'):
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (1536 * 1024**2, 1536 * 1024**2))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    json.dump(extract(sys.stdin.buffer.read(), sys.argv[1], 'scholarly' in sys.argv[2:]), sys.stdout)
