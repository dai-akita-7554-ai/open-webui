"""Synthetic, local-only archive and direct document access."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi import FastAPI
from open_webui.routers import lab

API = '/api/v1/lab'
HTML = '<!doctype html><title>架空の比較</title><script>document.title = "例"</script>'.encode()
PDF = b'%PDF-1.4\n%synthetic\n%%EOF'
REPORT = {
    'published': True,
    'date': '2026-01-01',
    'title': '架空の評価',
    'summary': '練習用テキストを使った例',
    'category': '文章',
    'models': ['Example'],
    'tags': ['テスト'],
    'files': [{'name': 'sample.html', 'label': '比較'}, {'name': 'sample.pdf', 'label': 'PDF'}],
}


class LabTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = self.home / 'lan-chat-lab' / 'reports'
        self.enterContext(patch.dict(os.environ, HOME=str(self.home)))
        os.environ.pop('LAN_CHAT_LAB_DIR', None)
        app = FastAPI()
        app.include_router(lab.router, prefix=API)
        self.client = await self.enterAsyncContext(
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='https://example.invalid')
        )

    def publish(self, slug='sample', **changes):
        path = self.root / slug
        path.mkdir(parents=True, exist_ok=True)
        (path / 'metadata.json').write_text(json.dumps({**REPORT, **changes}))
        (path / 'sample.html').write_bytes(HTML)
        (path / 'sample.pdf').write_bytes(PDF)
        return path

    async def hidden(self):
        self.assertFalse(await lab.enabled())
        self.assertEqual((await self.client.get(API)).json(), [])
        response = await self.client.get(f'{API}/sample/sample.html')
        self.assertEqual(response.status_code, 404)
        self.assertNotIn(str(self.home), response.text)
        self.assertEqual(response.headers['cache-control'], 'no-store')

    async def test_default_absent_added_then_withdrawn_without_restart(self):
        await self.hidden()
        self.assertFalse(self.root.exists())
        self.publish()
        self.assertTrue(await lab.enabled())
        self.publish('latest', date='2026-02-03', revision='第2版')
        self.publish('unreleased', published=False)
        response = await self.client.get(API)
        self.assertEqual(response.headers['cache-control'], 'no-store')
        self.assertEqual(
            response.json(),
            [
                {**REPORT, 'id': 'latest', 'date': '2026-02-03', 'revision': '第2版'},
                {**REPORT, 'id': 'sample'},
            ],
        )
        self.publish(published=False)
        (self.root / 'latest' / 'sample.pdf').unlink()
        await self.hidden()

    async def test_public_sandbox_read_only_and_registered_names_only(self):
        path = self.publish()
        (path / 'draft.html').write_text('draft')
        html = await self.client.get(f'{API}/sample/sample.html')
        self.assertEqual(html.content, HTML)
        self.assertEqual(html.headers['content-type'], 'text/html; charset=utf-8')
        policy = html.headers['content-security-policy']
        self.assertIn('sandbox allow-scripts;', policy)
        self.assertIn("default-src 'none'", policy)
        self.assertNotIn('allow-same-origin', policy)
        self.assertNotIn('allow-forms', policy)
        pdf = await self.client.get(f'{API}/sample/sample.pdf')
        self.assertEqual(pdf.content, PDF)
        self.assertEqual(pdf.headers['content-type'], 'application/pdf')
        for item in (html, pdf):
            self.assertEqual(int(item.headers['content-length']), len(item.content))
            self.assertEqual(item.headers['cache-control'], 'no-store')
            self.assertEqual(item.headers['x-content-type-options'], 'nosniff')
            self.assertEqual(item.headers['referrer-policy'], 'no-referrer')
            self.assertEqual(item.headers['cross-origin-resource-policy'], 'same-origin')
            self.assertIn("frame-ancestors 'none'", item.headers['content-security-policy'])
        for name in ('metadata.json', 'draft.html', 'sample.HTML', '.html', '%2e%2e%2fsample.html', 'sample%00.html'):
            self.assertEqual((await self.client.get(f'{API}/sample/{name}')).status_code, 404)
        for url in (API, f'{API}/sample/sample.html'):
            self.assertEqual((await self.client.post(url)).status_code, 405)

    async def test_local_and_navigation_only(self):
        self.publish()
        doc = f'{API}/sample/sample.html'
        for url in (API, doc):
            trusted = {'origin': 'https://example.invalid', 'sec-fetch-site': 'same-origin'}
            self.assertEqual((await self.client.get(url, headers=trusted)).status_code, 200)
            for headers in (
                {'origin': 'https://other.invalid'},
                {'origin': 'null'},
                {'sec-fetch-site': 'cross-site'},
                {'sec-fetch-site': 'same-site', 'sec-fetch-mode': 'cors'},
            ):
                self.assertEqual((await self.client.get(url, headers=headers)).status_code, 403)
        link = {'sec-fetch-site': 'cross-site', 'sec-fetch-mode': 'navigate', 'sec-fetch-dest': 'document'}
        self.assertEqual((await self.client.get(doc, headers=link)).status_code, 200)
        self.assertEqual((await self.client.get(API, headers=link)).status_code, 403)

    async def test_site_defaults_cannot_weaken_archive_headers(self):
        from open_webui.utils.asgi_middleware import AppHTTPMiddleware

        self.publish()
        app = FastAPI()
        app.include_router(lab.router, prefix=API)
        defaults = {'CACHE_CONTROL': 'public', 'REFERRER_POLICY': 'origin', 'CROSS_ORIGIN_RESOURCE_POLICY': 'cross-origin'}
        with patch.dict(os.environ, defaults):
            transport = httpx.ASGITransport(app=AppHTTPMiddleware(app))
        async with httpx.AsyncClient(transport=transport, base_url='https://example.invalid') as client:
            for url in (API, f'{API}/sample/sample.html'):
                response = await client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.headers['cache-control'], 'no-store')
                self.assertEqual(response.headers['referrer-policy'], 'no-referrer')
                self.assertEqual(response.headers['cross-origin-resource-policy'], 'same-origin')

    async def test_disabled_misconfigured_and_git_roots(self):
        self.publish()
        link = self.home / 'alias'
        link.symlink_to(self.root)
        for value in ('', 'relative', str(link), str(self.root / '..' / 'reports')):
            with patch.dict(os.environ, LAN_CHAT_LAB_DIR=value):
                await self.hidden()
        with patch.dict(os.environ, LAN_CHAT_LAB_DIR=str(self.root)):
            self.assertTrue(await lab.enabled())
        (self.root / 'sample' / '.git').mkdir()
        await self.hidden()
        (self.root / 'sample' / '.git').rmdir()
        (self.root.parent / '.git').mkdir()
        await self.hidden()

    async def test_refuse_symlinks_hardlinks_special_and_oversized_files(self):
        path = self.publish()
        outside = self.home / 'outside'
        path.rename(outside)
        path.symlink_to(outside)
        await self.hidden()
        path.unlink()
        path.mkdir()
        for name in ('sample.html', 'sample.pdf', 'metadata.json'):
            target = self.publish() / name
            target.unlink()
            target.symlink_to(outside / name)
            await self.hidden()
            target.unlink()
            target.hardlink_to(outside / name)
            await self.hidden()
            target.unlink()
            os.mkfifo(target)
            await self.hidden()
            target.unlink()
            target.mkdir()
            await self.hidden()
            target.rmdir()
            with target.open('wb') as stream:
                stream.truncate(32 * 1024 * 1024 + 1)
            await self.hidden()
        (self.publish() / 'sample.pdf').write_bytes(HTML)
        await self.hidden()

    async def test_invalid_manifests_are_never_served(self):
        for invalid in (
            {'published': 'true'},
            {'date': '2026-02-30'},
            {'summary': '  '},
            {'title': 'X' * 121},
            {'private_notes': 'draft'},
            {'files': []},
            {'files': REPORT['files'] * 2},
            {'files': [{'name': '../sample.html', 'label': 'x'}]},
            {'files': [{'name': '.hidden.html', 'label': 'x'}]},
            {'files': [{'name': 'sample.txt', 'label': 'x'}]},
        ):
            with self.subTest(invalid=invalid):
                self.publish(**invalid)
                await self.hidden()
        (self.publish() / 'metadata.json').write_bytes(b'{')
        await self.hidden()
