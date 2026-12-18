"""Isolated browser test entry point. Replace network providers only inside this process."""

import datetime as dt
import os
import sys
from pathlib import Path

import uvicorn


def start():
    backend = Path.cwd()
    sys.path[:0] = [str(backend), str(backend / 'tests')]
    from open_webui.esa import store, sync
    from open_webui.main import app
    from open_webui.routers import vault
    from open_webui.utils import middleware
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

    async def web(request, form, user):
        if form.queries != ['public fixture']:
            raise AssertionError('Unexpected public query')
        return dict(
            filenames=['https://example.invalid/'],
            docs=[dict(content='PUBLIC_SAMPLE_42', metadata=dict(source='https://example.invalid/'))],
        )

    async def queries(terms, config, limits):
        if terms != ['public fixture']:
            raise AssertionError('Unexpected approved query')
        return [dict(title='Public', text='PUBLIC_SAMPLE_42', url='https://example.invalid/')]

    async def pages(urls, results, limits):
        return results

    middleware.process_web_search = web
    vault.search_queries = queries
    vault.read_pages = pages
    uvicorn.run(app, fd=int(sys.argv[1]), access_log=False)


if __name__ == '__main__' and os.environ.get('LAN_CHAT_BROWSER_FIXTURE') == 'synthetic':
    start()
