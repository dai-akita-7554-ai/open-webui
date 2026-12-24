"""Short-lived, memory-only text extraction for public web documents."""

import io
import json
import logging
import sys


def extract(data, kind):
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
        return {'text': '\n\n'.join(pages), 'title': '', 'truncated': missing or left <= 0}
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(data, 'html.parser')
    title = soup.title.get_text(strip=True)[:512] if soup.title else ''
    for tag in soup.select(
        'script,style,noscript,nav,footer,aside,iframe,form,svg,template,[hidden],.ad,.ads,.advertisement'
    ):
        tag.decompose()
    body = soup.find('article') or soup.find('main') or soup.body or soup
    text = body.get_text('\n', strip=True)
    return {'text': text[:maximum], 'title': title, 'truncated': len(text) > maximum}


if __name__ == '__main__':
    logging.disable(logging.CRITICAL)
    if sys.platform.startswith('linux'):
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (1536 * 1024**2, 1536 * 1024**2))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    json.dump(extract(sys.stdin.buffer.read(), sys.argv[1]), sys.stdout)
