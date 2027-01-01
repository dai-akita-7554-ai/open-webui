"""Isolated browser test entry point. Replace network providers only inside this process."""

import datetime as dt
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import unquote_plus

import uvicorn


def start():
    backend = Path.cwd()
    sys.path[:0] = [str(backend), str(backend / 'tests')]
    from open_webui.bbs import minds, news
    from open_webui.bbs import web as bbs_web
    from open_webui.esa import store, sync
    from open_webui.main import app
    from open_webui.tools import builtin
    from open_webui.utils import doi_research, lan_search, middleware, vault_fetch, vault_web
    from test_esa import sample

    post = sample()
    post['comments'][0]['body_md'] = 'ESA_SAMPLE_42'
    service = dict(
        sample(2), name='Sample Assistant', body_md='FIXTURE_START\n# GPU\nFIXTURE_END',
        wip=False, category='Service', comments=[], comments_count=0,
    )
    yesterday = (dt.datetime.now(sync.JST) - dt.timedelta(days=1)).isoformat()
    recent = [
        dict(service, number=i, name=title, created_at=yesterday, updated_at=yesterday, tags=[], body_md='短い記事')
        for i, title in [(3, '試験用の手引き'), (4, '架空の観測記録')]
    ]
    sync.publish(store.directory(), 'example', [post, service, *recent], store.Encoder())

    async def web(request, form, user, event_emitter=None):
        if form.queries != ['public fixture']:
            raise AssertionError('Unexpected public query')
        return dict(
            filenames=['https://example.invalid/'],
            docs=[dict(content='PUBLIC_SAMPLE_42', metadata=dict(source='https://example.invalid/'))],
        )

    async def search_web(request, engine, query, user, event_emitter=None):
        assert query == 'public fixture'
        return [SimpleNamespace(title='Market', link='https://example.invalid/rates', snippet='Market report')]

    async def fetch_url(request, url):
        assert url == 'https://example.invalid/rates'
        return 'PUBLIC_SAMPLE_42', None

    terms = ['public fixture', 'follow up', 'final check']
    doi = '10.9999/example.demo'
    retry_doi = '10.9999/example.retry'
    manuscript = 'https://example.invalid/manuscript'

    async def public_get(url, limits):
        # Exercise the real DOI parser and matching logic. No public request leaves this fixture.
        endpoint = 'https://www.ebi.ac.uk/europepmc/webservices/rest/'
        pmcid = 'PMC9999000'
        title = 'Snowfall at two sites'
        decoded = unquote_plus(str(url))
        assert 'DRAFT_SAMPLE' not in decoded
        if decoded == f'https://api.crossref.org/works/{retry_doi}':
            return json.dumps({'message': {
                'DOI': retry_doi, 'title': ['Rain observations'], 'author': [{'family': 'Sample'}],
                'published': {'date-parts': [[2024]]}, 'abstract': 'ABSTRACT_ONLY',
            }}).encode()
        if decoded == f'https://api.crossref.org/works/{doi}':
            return json.dumps({'message': {
                'DOI': doi, 'title': [title], 'author': [{'family': 'Sample'}],
                'published': {'date-parts': [[2024]]},
            }}).encode()
        if decoded.startswith(endpoint + 'search?'):
            if retry_doi in decoded or 'Rain observations' in decoded:
                return b'{"resultList":{"result":[]}}'
            assert doi in decoded
            return json.dumps({'resultList': {'result': [{
                'doi': doi, 'pmcid': pmcid, 'isOpenAccess': 'Y', 'title': title,
                'authorList': {'author': [{'lastName': 'Sample'}]}, 'pubYear': '2024',
            }]}}).encode()
        if decoded == endpoint + pmcid + '/fullTextXML':
            body = (
                f'ORIGINAL_START. Snowfall. DOI {doi}. We examined sites A and B.\n'
                + ''.join(f'Observation {i}: the sensor passed calibration.\n' for i in range(600))
                + 'Results: Snow depth doubled at site A only. Site B showed no change. ORIGINAL_END.'
            )
            return (
                f'<article><front><article-meta><article-id pub-id-type="doi">{doi}</article-id>'
                f'<title-group><article-title>{title}</article-title></title-group></article-meta></front>'
                f'<body><sec><title>Results</title><p>{body}</p></sec></body></article>'
            ).encode()
        raise AssertionError('Unexpected scholarly source request')

    async def queries(term, config, limits):
        if term == 'Rain observations Sample 2024':
            return [dict(title='Public manuscript', body='Snippet', href=manuscript)]
        # Each consent round contributes one new page, even for a large batch of queries.
        index = term.split()[0] if term.startswith('layout-') else terms.index(term)
        return [dict(title='Public', body='Snippet', href=f'https://example.invalid/{index}')]

    async def page(url, limits, visited=None, *, scholarly=False, domains=None):
        if scholarly:
            if url == 'https://doi.org/' + retry_doi:
                raise ValueError('No public publisher copy')
            assert url == manuscript
            return dict(title='Rain observations', text='MANUSCRIPT_RESULTS', url=url,
                        paper_doi=retry_doi, has_body=True)
        if url == 'https://example.invalid/3':
            return dict(title='Reference page', text='PAGE_DIRECT_ONLY', url=url)
        name = url.rsplit('/', 1)[-1]
        if name.startswith('layout-'):
            text = 'LAYOUT_PAGE_' + name.removeprefix('layout-')
        else:
            text = ['PUBLIC_SAMPLE_42', 'FOLLOW_UP_SAMPLE', 'VERIFIED_SAMPLE'][int(name)]
        return dict(title='Public', text=text, url=url)

    # Simulate a manual search and a later visit to the published article.
    profiles = minds.profiles

    def residents():
        return [dict(p, web_rate=0.1, link_style='always') for p in profiles()]

    async def lookup(query, mode):
        assert (query, mode) == ('public fixture', 'web')
        source = dict(title='Public', text='PUBLIC_SAMPLE_42', url='https://example.invalid/0', full=True)
        return dict(items=[source], pages=1, queries=1, failed=False)

    async def read_link(url):
        if url != 'https://example.invalid/0':
            return dict(items=[], pages=0, queries=0, failed=True)
        article = dict(title='時計の仕組み', text='POSTED_PAGE_DETAIL 振り子式の時計', url=url, full=True)
        return dict(items=[article], pages=1, queries=0, failed=False)

    minds.profiles = residents
    # Reopen an existing pair outside the web data directory in both account flows.
    from open_webui.bbs.store import Store
    from open_webui.makai.store import Paper

    matrix = Path(os.environ['LAN_CHAT_MATRIX_DIR'])
    assert matrix == Path(os.environ['HOME']).resolve().parent / 'relocated'
    matrix.mkdir(mode=0o700)
    Store(matrix / 'bbs.sqlite3').init(residents())
    Paper(matrix / 'makai.sqlite3').init(auto=False)
    news.consider = lambda profile: False
    bbs_web.lookup = lookup
    bbs_web.read_link = read_link
    builtin._search_web = search_web
    builtin.get_content_from_url = fetch_url
    middleware.process_web_search = web
    # The public fixture simulates an unavailable primary, then a successful fallback.
    async def synthetic_search(query, count, timeout, filters, fallback, progress, *, allow_primary=True):
        import asyncio
        import inspect

        async def notify(provider):
            if progress:
                result = progress(provider, query)
                if inspect.isawaitable(result):
                    await result

        await notify('Tavily')
        if query == 'public fixture':
            await asyncio.sleep(0.55)
            await notify('DuckDuckGo')
            await asyncio.sleep(0.55)
            return await fallback()
        return await queries(query, {}, None)

    lan_search.search = synthetic_search
    vault_web.provider = queries
    vault_fetch.fetch_one = page
    doi_research.public_get = public_get
    uvicorn.run(app, fd=int(sys.argv[1]), access_log=False)


if __name__ == '__main__' and os.environ.get('LAN_CHAT_BROWSER_FIXTURE') == 'synthetic':
    start()
