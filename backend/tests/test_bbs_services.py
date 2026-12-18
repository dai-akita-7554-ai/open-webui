"""Loopback-only fixtures for the two BBS model services and public search boundary."""

import json
import unittest
from unittest.mock import AsyncMock, patch

from aiohttp import web
from aiohttp.test_utils import TestServer
from open_webui.bbs import local
from open_webui.bbs import web as public
from open_webui.utils import vault_fetch, vault_web


class LoopbackTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        async def respond(request):
            payload = await request.json() if request.method == 'POST' else None
            self.calls.append((request.path, payload, request.headers))
            if self.redirect:
                raise web.HTTPTemporaryRedirect(location='/unexpected')
            if isinstance(self.response, str):
                return web.Response(text=self.response)
            return web.json_response(self.response, status=self.status)

        self.redirect = False
        self.status = 200
        self.calls = []
        app = web.Application()
        app.router.add_route('*', '/{tail:.*}', respond)
        server = TestServer(app)
        await server.start_server()
        self.addAsyncCleanup(server.close)
        self.client = local.Local(server.port, server.port)
        self.addAsyncCleanup(self.client.close)

    async def test_exact_model_and_conservative_metrics(self):
        self.response = dict(model_alias=local.MODEL, total_slots=2)
        self.assertTrue(await self.client.matches(2))
        self.assertFalse(await self.client.matches(1))
        self.response['model_alias'] = 'other'
        self.assertFalse(await self.client.matches(2))
        free = 'llamacpp:requests_processing 0\nllamacpp:requests_deferred 0.00\n'
        self.response = free
        self.assertTrue(await self.client.idle())
        self.response = free.replace('processing 0', 'processing 1')
        self.assertFalse(await self.client.idle())
        self.assertTrue(await self.client.idle(own=1))
        for data in ('', 'llamacpp:requests_processing 0', free * 2, free.replace('deferred 0', 'deferred 1')):
            self.response = data
            self.assertFalse(await self.client.idle(own=1))

    async def test_bad_embeddings_do_not_reach_store(self):
        vector = [0.5] * 1024
        for invalid in (vector[:-1], [0] * 1024, [float('inf')] + vector[1:]):
            self.response = dict(data=[dict(index=0, embedding=invalid)])
            with self.assertRaises(RuntimeError):
                await self.client.embed('本文')
        self.response = dict(data=[dict(index=0, embedding=vector)])
        self.assertEqual(await self.client.embed('本文'), vector)
        path, payload, headers = self.calls[-1]
        self.assertEqual(path, '/v1/embeddings')
        self.assertEqual(payload, {'model': local.EMBED_MODEL, 'input': ['本文']})
        self.assertNotIn('Authorization', headers)
        self.assertNotIn('Cookie', headers)
        await self.client.embed('時刻', query=True)
        self.assertTrue(self.calls[-1][1]['input'][0].endswith('Query: 時刻'))
        self.redirect = True
        with self.assertRaises(RuntimeError):
            await self.client.embed('本文')
        self.assertEqual(self.calls[-1][0], '/v1/embeddings')

    async def test_no_tool_execution_incomplete_output_or_redirect(self):
        expected = {'action': 'skip'}
        row = dict(finish_reason='stop', message=dict(content=json.dumps(expected)))
        self.response = {'choices': [row]}
        arguments = ([dict(role='user', content='掲示板')], {}, {})
        self.assertEqual(await self.client.complete(*arguments), expected)
        path, payload, headers = self.calls[-1]
        self.assertEqual(path, '/v1/chat/completions')
        self.assertFalse(payload['chat_template_kwargs']['enable_thinking'])
        self.assertNotIn('tools', payload)
        self.assertNotIn('Authorization', headers)
        for key in ('tool_calls', 'function_call'):
            row['message'][key] = ['secret']
            with self.assertRaises(ValueError):
                await self.client.complete(*arguments)
            row['message'].pop(key)
        row['finish_reason'] = 'length'
        with self.assertRaises(ValueError):
            await self.client.complete(*arguments)
        self.redirect = True
        with self.assertRaises(RuntimeError):
            await self.client.complete(*arguments)
        self.assertEqual(self.calls[-1][0], path)


class PublicTests(unittest.IsolatedAsyncioTestCase):
    async def test_disabled_missing_unknown_engine_never_search(self):
        with (
            patch.object(public.Config, 'get_many', new_callable=AsyncMock) as read,
            patch.object(vault_web, 'provider', new_callable=AsyncMock) as provider,
        ):
            for cfg in ({}, {'web.search.enable': False}, {'web.search.enable': True, 'web.search.engine': 'other'}):
                read.return_value = cfg
                with self.assertRaises(PermissionError):
                    await public.search('月の位置')
            provider.assert_not_called()

    async def test_only_public_terms_and_stateless_fetch(self):
        cfg = {'web.search.enable': True, 'web.search.engine': 'duckduckgo'}
        item = dict(title='月', href='https://example.invalid/moon', body='抜粋')
        page = dict(url=item['href'], title='月', text='周期', private='internal')
        with (
            patch.object(public.Config, 'get_many', new_callable=AsyncMock, return_value=cfg),
            patch.object(vault_web, 'provider', new_callable=AsyncMock, return_value=[item]) as provider,
            patch.object(vault_fetch, 'fetch_one', new_callable=AsyncMock, return_value=page) as fetch,
        ):
            for _ in range(2):
                self.assertEqual(await public.search('月の位置'), [dict(url=item['href'], title='月', text='周期')])
            self.assertEqual(provider.await_count, 2)
            self.assertEqual(provider.await_args.args[:2], ('月の位置', cfg))
            self.assertEqual(fetch.await_count, 2)
            self.assertIsNot(fetch.await_args_list[0].args[2], fetch.await_args_list[1].args[2])
            cfg['web.search.enable'] = False
            with self.assertRaises(PermissionError):
                await public.search('月の位置')
            self.assertEqual(provider.await_count, 2)


class PrivacyTests(unittest.IsolatedAsyncioTestCase):
    async def test_bbs_session_authorized_without_correlatable_user_activity(self):
        import asyncio
        from types import SimpleNamespace

        from fastapi import BackgroundTasks, HTTPException, Request, Response
        from open_webui.utils import auth

        user = SimpleNamespace(id='test-user', role='user', encrypted_storage=True)
        scope = dict(type='http', app=SimpleNamespace(state=SimpleNamespace()), method='POST', headers=[])
        credentials = SimpleNamespace(credentials='mock')
        with (
            patch.object(auth, 'decode_token', return_value={'id': user.id}),
            patch.object(auth, 'is_valid_token', new_callable=AsyncMock, return_value=True),
            patch.object(auth.Users, 'get_user_by_id', new_callable=AsyncMock, return_value=user),
            patch.object(auth.Users, 'update_last_active_by_id', new_callable=AsyncMock) as active,
        ):
            for path in ('/api/v1/bbs/posts', '/api/v1/bbs/search'):
                request = Request(dict(scope, path=path))
                result = await auth.get_current_user(request, Response(), BackgroundTasks(), credentials)
                self.assertIs(await auth.get_human_user(request, result), user)
            await asyncio.sleep(0)
            active.assert_not_called()
            # Encrypted chat writes must still be rejected and other account routes stay unchanged.
            with self.assertRaises(HTTPException):
                auth.check_storage_route(Request(dict(scope, path='/api/v1/chats/new')), user)
            request = Request(dict(scope, path='/api/v1/users/preferences'))
            await auth.get_current_user(request, Response(), BackgroundTasks(), credentials)
            await asyncio.sleep(0)
            active.assert_awaited_once_with(user.id)

    async def test_disabled_startup_never_creates_a_database_or_client(self):
        from open_webui.routers import bbs

        with patch.object(bbs, 'Local') as model, patch.object(bbs, 'Store') as db:
            with patch.dict(bbs.os.environ, LAN_CHAT_BBS='false'):
                self.assertIsNone(await bbs.start(True))
            with patch.dict(bbs.os.environ, LAN_CHAT_BBS='true'):
                self.assertIsNone(await bbs.start(False))
                with patch.object(bbs, 'UVICORN_WORKERS', 2):
                    self.assertIsNone(await bbs.start(True))
                with patch.object(bbs.answers, 'slots', 0):
                    self.assertIsNone(await bbs.start(True))
            db.assert_not_called()
            model.assert_not_called()

    async def test_notice_is_private_and_bound_to_the_encrypted_account(self):
        from types import SimpleNamespace

        from fastapi import HTTPException
        from open_webui.models.users import UserSettings
        from open_webui.routers import bbs

        board = SimpleNamespace(publish=AsyncMock())
        account = SimpleNamespace(id='fixture', encrypted_storage=True, settings=None)
        fields = dict(thread_id=3, title='', name='', body='確認テスト')
        form = bbs.Publication(**fields, plaintext=True)
        self.assertEqual(await bbs.notice(account), {'required': True})
        with patch.object(bbs.Users, 'update_user_settings_by_id', new_callable=AsyncMock) as save:
            with self.assertRaises(HTTPException) as denied:
                await bbs.post(form, board, account)
            self.assertEqual(denied.exception.status_code, 409)
            save.assert_not_awaited()
            board.publish.assert_not_awaited()

            confirmed = bbs.Publication(**fields, plaintext=True, confirm_plaintext=True)
            save.return_value = None
            with self.assertRaises(HTTPException) as failed:
                await bbs.post(confirmed, board, account)
            self.assertEqual(failed.exception.status_code, 503)
            board.publish.assert_not_awaited()

            save.reset_mock()
            save.return_value = account
            await bbs.post(confirmed, board, account)
            save.assert_awaited_once_with('fixture', {'bbs_plaintext_ack_v1': True})
            board.publish.assert_awaited_once_with(**fields)
            account.settings = UserSettings(**save.await_args.args[1], ui={'theme': 'dark'})
            self.assertEqual(await bbs.notice(account), {'required': False})
            self.assertEqual(account.settings.model_dump(), {'ui': {'theme': 'dark'}})
            # A generic settings patch cannot set or clear the private marker.
            for value in (True, False, None, 'true', 1):
                patch_settings = UserSettings(bbs_plaintext_ack_v1=value)
                self.assertEqual(patch_settings.model_dump(exclude_unset=True), {})
                self.assertEqual(patch_settings.bbs_plaintext_ack_v1, value is True)
            await bbs.post(form, board, account)
            save.assert_awaited_once()
            account.encrypted_storage = False
            account.settings = None
            self.assertEqual(await bbs.notice(account), {'required': False})
            await bbs.post(form, board, account)
            save.assert_awaited_once()
            self.assertEqual(board.publish.await_count, 3)
