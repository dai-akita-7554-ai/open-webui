"""No outbound calls. Simulate provider responses and inspect the exact request."""

import asyncio
import json
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, call, patch

from multidict import CIMultiDict
from open_webui.utils import lan_search

QUERY = '公開資料の目録'
URL = 'https://example.org/doc'
PRIMARY = {'url': URL, 'title': '資料', 'content': '抜粋', 'raw_content': 'unused'}
SECONDARY = {'href': URL, 'title': '予備', 'body': '検索結果'}


class SearchTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'provider.key'
        self.key = 'tvly-' + 'synthetic' * 2
        self.path.write_text(self.key + '\n')
        self.path.chmod(0o600)
        self.enterContext(patch.dict(os.environ, LAN_CHAT_TAVILY_KEY_FILE=str(self.path)))
        self.post = self.enterContext(patch.object(lan_search.aiohttp.ClientSession, 'post'))
        self.fallback = AsyncMock(return_value=[SECONDARY])
        self.progress = Mock()

    def response(self, data, status=200, headers=None):
        async def chunks(size):
            payload = data if isinstance(data, bytes) else json.dumps(data).encode()
            for start in range(0, len(payload), size):
                yield payload[start : start + size]

        self.post.return_value.__aenter__.return_value = SimpleNamespace(
            status=status, headers=CIMultiDict(headers or {}), content=SimpleNamespace(iter_chunked=chunks)
        )

    async def lookup(self, *, count=5, filters=None, timeout=2):
        return await lan_search.search(QUERY, count, timeout, filters, self.fallback, self.progress)

    async def test_primary_sends_only_approved_query_and_basic_options(self):
        self.response({'results': [PRIMARY]})
        self.progress = AsyncMock()
        self.assertEqual(await self.lookup(count=50), [{'href': URL, 'title': '資料', 'body': '抜粋'}])
        self.post.assert_called_once_with(
            'https://api.tavily.com/search',
            headers={'Authorization': 'Bearer ' + self.key, 'Accept-Encoding': 'identity'},
            json={'query': QUERY, 'max_results': 20, 'search_depth': 'basic'},
            allow_redirects=False,
        )
        self.progress.assert_awaited_once_with('Tavily', QUERY)
        self.fallback.assert_not_awaited()

    async def test_bad_status_invalid_or_empty_body_falls_back_once(self):
        for status, data in (
            (301, {'results': [PRIMARY]}),
            (401, {}),
            (403, {}),
            (429, {}),
            (500, {}),
            (200, b'corrupt'),
            (200, {'results': 'not a list'}),
            (200, {'results': []}),
            (200, {'results': [None, {}, {'url': 123}, {**PRIMARY, 'title': [1]}]}),
            (200, {'results': [{**PRIMARY, 'content': '\ud800'}]}),
            (200, {'results': [{**PRIMARY, 'content': self.key}]}),
            (200, {'results': [PRIMARY], 'padding': 'x' * 1_000_000}),
        ):
            with self.subTest(status=status):
                self.post.reset_mock()
                self.progress.reset_mock()
                self.fallback.reset_mock()
                self.response(data, status)
                self.assertEqual(await self.lookup(), [SECONDARY])
                self.assertEqual(self.progress.call_args_list, [call('Tavily', QUERY), call('DuckDuckGo', QUERY)])
                self.post.assert_called_once()
                self.fallback.assert_awaited_once_with()

    async def test_compressed_body_is_not_read_and_key_rotation_is_immediate(self):
        self.response({'results': [PRIMARY]}, headers={'Content-Encoding': 'gzip'})
        self.assertEqual(await self.lookup(), [SECONDARY])
        self.path.write_text(self.key + '2')
        self.response({'results': [PRIMARY]})
        self.assertEqual((await self.lookup())[0]['body'], '抜粋')
        self.assertEqual(self.post.call_args.kwargs['headers']['Authorization'], 'Bearer ' + self.key + '2')
        self.fallback.assert_awaited_once()

    async def test_empty_queries_or_no_budget_do_not_start_providers(self):
        for query in ('', '  '):
            self.assertEqual(await lan_search.search(query, 5, 1, [], self.fallback, self.progress), [])
        with self.assertRaises(TimeoutError):
            await self.lookup(timeout=0)
        self.post.assert_not_called()
        self.fallback.assert_not_awaited()
        self.progress.assert_not_called()

    async def test_invalid_urls_and_domain_policy_apply_to_both_providers_before_result_cap(self):
        bad = [
            'http://127.0.0.1/file',
            'https://[::1]/',
            'file:///etc',
            'javascript:void(0)',
            'https://user@example.org/',
            'https://example.org:bad/',
            'https://example.org/a b',
            'https://example.org/a\\b',
            'https://badexample.org/',
            'https://blocked.example.org/',
        ]
        self.response({'results': [{'url': url} for url in bad]})
        self.fallback.return_value = [{'href': url} for url in bad] + [SECONDARY, {'href': URL + '2'}]
        filters = ['example.org', '!blocked.example.org']
        self.assertEqual(await self.lookup(count=1, filters=filters), [SECONDARY])
        self.fallback.assert_awaited_once()
        self.response({'results': [{'url': bad[0]}, PRIMARY, {**PRIMARY, 'url': URL + '2'}]})
        self.assertEqual(await self.lookup(count=1, filters=filters), [{'href': URL, 'title': '資料', 'body': '抜粋'}])
        self.fallback.assert_awaited_once()

    async def test_missing_and_insecure_files_never_attempt_primary(self):
        self.assertTrue(lan_search.configured())
        self.path.chmod(0o644)
        self.assertEqual(await self.lookup(), [SECONDARY])
        self.path.chmod(0o600)
        other = self.path.with_name('other')
        os.link(self.path, other)
        self.assertEqual(await self.lookup(), [SECONDARY])
        self.path.unlink()
        self.path.symlink_to(other)
        self.assertEqual(await self.lookup(), [SECONDARY])
        self.path.unlink()
        self.assertEqual(await self.lookup(), [SECONDARY])
        self.path.write_text(self.key + '\ninvalid')
        self.path.chmod(0o600)
        self.assertEqual(await self.lookup(), [SECONDARY])
        self.path.write_text(self.key)
        self.path.parent.chmod(0o755)
        self.assertEqual(await self.lookup(), [SECONDARY])
        del os.environ['LAN_CHAT_TAVILY_KEY_FILE']
        self.assertFalse(lan_search.configured())
        self.assertEqual(await self.lookup(), [SECONDARY])
        self.post.assert_not_called()
        self.assertEqual(self.progress.call_args_list, [call('DuckDuckGo', QUERY)] * 7)

    async def test_timeout_budget_covers_both_attempts(self):
        async def wait(*args):
            await asyncio.Event().wait()

        with patch.object(lan_search, '_tavily', side_effect=wait):
            self.assertEqual(await self.lookup(timeout=0.2), [SECONDARY])
            self.fallback.side_effect = wait
            with self.assertRaises(TimeoutError):
                await self.lookup(timeout=0.2)
        self.assertEqual(self.fallback.await_count, 2)

    async def test_cancellation_never_starts_another_search(self):
        started = asyncio.Event()

        async def wait(*args):
            started.set()
            await asyncio.Event().wait()

        with patch.object(lan_search, '_tavily', side_effect=wait):
            task = asyncio.create_task(self.lookup())
            await asyncio.wait_for(started.wait(), 1)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.fallback.assert_not_awaited()
        self.progress.assert_called_once_with('Tavily', QUERY)

    async def test_provider_errors_are_sanitized(self):
        self.post.side_effect = OSError('sensitive')
        self.fallback.side_effect = RuntimeError(QUERY)
        with self.assertRaisesRegex(ValueError, '^Search provider failed$'):
            await self.lookup()
        self.fallback.assert_awaited_once_with()
