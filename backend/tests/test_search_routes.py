"""No real providers, credentials, conversations, or HTTP clients."""

import asyncio
import json
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

from open_webui.models.vault_limits import VaultLimits
from open_webui.routers import retrieval, vault
from open_webui.utils import lan_search, vault_fetch, vault_web


class SearchRouteTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.config = {
            'web.search.enable': True,
            'web.search.engine': 'duckduckgo',
            'web.search.ddgs_backend': 'auto',
            'web.search.result_count': 5,
            'user.permissions': {},
        }
        self.enterContext(patch.object(lan_search, 'configured', return_value=True))
        self.enterContext(patch.object(lan_search, '_key', return_value='synthetic'))
        self.primary = self.enterContext(patch.object(lan_search, '_tavily', return_value=[]))
        self.secondary = self.enterContext(patch.object(
            vault_web, 'provider', return_value=[{'href': 'https://example.org/clock', 'body': 'Clock'}]
        ))
        self.enterContext(patch.object(vault.Config, 'get_many', return_value=self.config))
        self.enterContext(patch.object(vault, 'vault_limits', return_value=VaultLimits()))
        self.enterContext(patch.object(vault_fetch, 'fetch_one', return_value={'url': 'https://example.org/clock', 'text': 'Test'}))
        self.permission = self.enterContext(patch.object(vault, 'has_permission', return_value=True))
        self.enterContext(patch.object(retrieval, 'has_permission', self.permission))
        self.authorize = self.enterContext(patch.object(vault, 'authorize'))
        self.user = SimpleNamespace(id='fixture', role='user', encrypted_storage=False)

    async def send(self, encrypted, query='clock'):
        args = dict(queries=[query], remaining_ms=5000, stream=True)
        self.user.encrypted_storage = encrypted
        if encrypted:
            return await vault.web(vault.WebForm(**args, proof='f' * 64), self.user, AsyncMock())
        return await vault.standard_web(vault.PublicSearch(**args), self.user)

    async def test_rejected_before_stream_or_provider(self):
        self.permission.return_value = False
        for encrypted in (True, False):
            with self.assertRaises(HTTPException) as exc:
                await self.send(encrypted)
            self.assertEqual(exc.exception.status_code, 403)
        with self.assertRaises(HTTPException):
            await retrieval.search_web(None, 'duckduckgo', 'clock', self.user)
        self.permission.return_value = True
        self.authorize.side_effect = HTTPException(403)
        with self.assertRaises(HTTPException):
            await self.send(True)
        with self.assertRaises(HTTPException):
            await vault.standard_web(vault.PublicSearch(queries=['clock']), self.user)
        self.primary.assert_not_called()
        self.secondary.assert_not_called()

    async def test_independent_progress_and_results(self):
        async def consume(encrypted, query):
            stream = await self.send(encrypted, query)
            self.assertEqual(stream.headers['cache-control'], 'no-store')
            events = [json.loads(event) async for event in stream.body_iterator]
            self.assertEqual(events[:-1], [
                {'provider': provider, 'query': query} for provider in ('Tavily', 'DuckDuckGo')
            ])
            self.assertEqual(events[-1]['result']['attempted'], [query])
            self.assertEqual(events[-1]['result']['sources'][0]['text'], 'Test')

        await asyncio.gather(consume(True, 'public clock'), consume(False, 'observatory'))
        self.assertEqual(self.primary.await_count, 2)
        self.assertEqual(self.secondary.await_count, 2)
        for call in self.secondary.await_args_list:
            self.assertEqual(call.args[1]['web.search.ddgs_backend'], 'duckduckgo')
        self.assertEqual(self.config['web.search.ddgs_backend'], 'auto')

    async def test_cancel_after_first_event_prevents_fallback(self):
        cancelled = asyncio.Event()

        async def delay(*args):
            try:
                await asyncio.sleep(30)
            finally:
                cancelled.set()

        self.primary.side_effect = delay
        stream = (await self.send(True)).body_iterator
        self.assertEqual(json.loads(await anext(stream))['provider'], 'Tavily')
        await stream.aclose()
        self.assertTrue(cancelled.is_set())
        self.secondary.assert_not_called()

    async def test_manual_tool_status_and_selected_provider(self):
        emit = AsyncMock()
        request = SimpleNamespace(state=SimpleNamespace(tavily_fallback=True))
        results = await retrieval.search_web(request, 'duckduckgo', 'clock', self.user, event_emitter=emit)
        self.assertEqual([r.link for r in results], ['https://example.org/clock'])
        events = [call.args[0]['data'] for call in emit.await_args_list]
        self.assertEqual([event['provider'] for event in events[:-1]], ['Tavily', 'DuckDuckGo'])
        self.assertTrue(events[-1]['done'] and events[-1]['hidden'])
        self.assertEqual(self.secondary.await_count, 1)

    async def test_disconnect_during_send_cancels_outstanding_request(self):
        cancelled = asyncio.Event()

        async def delay(*args):
            try:
                await asyncio.sleep(30)
            finally:
                cancelled.set()

        async def disconnected(event):
            if event['type'] == 'http.response.body':
                raise OSError('Disconnected')

        self.primary.side_effect = delay
        stream = await self.send(True)
        with self.assertRaises(OSError):
            await stream.stream_response(disconnected)
        self.assertTrue(cancelled.is_set())
        self.secondary.assert_not_called()

    async def test_legacy_client_retains_previous_recipient(self):
        await retrieval.search_web(None, 'duckduckgo', 'clock', self.user)
        self.primary.assert_not_called()
        self.assertEqual(self.secondary.await_args.args[1]['web.search.ddgs_backend'], 'duckduckgo')
        self.secondary.reset_mock()
        self.primary.return_value = [{'url': 'https://example.org/clock', 'content': 'Clock'}]
        form = vault.PublicSearch(queries=['clock'])
        result = await vault.standard_web(form, self.user)
        self.assertIsInstance(result, list)
        self.assertEqual(result[0]['text'], 'Test')
        self.primary.assert_not_called()
        self.assertEqual(self.secondary.await_args.args[1]['web.search.ddgs_backend'], 'duckduckgo')
        self.secondary.reset_mock()
        stream = await self.send(False)
        events = [json.loads(event) async for event in stream.body_iterator]
        self.assertEqual([event.get('provider') for event in events], ['Tavily', None])
        self.secondary.assert_not_called()
