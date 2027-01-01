"""Loopback-only fixtures for the two BBS model services and public search boundary."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import httpx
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

    async def test_nano_uses_low_effort_and_never_returns_internal_markers(self):
        from open_webui.utils.lan_models import MAIN_MODEL, NANO_MODEL, QWEN_MODEL

        self.assertEqual(local.MODEL, MAIN_MODEL)
        self.assertEqual(local.EMBED_MODEL, 'Qwen3-Embedding-0.6B')
        row = dict(finish_reason='stop', message=dict(content='{"query":"星"}', reasoning_content='[THINK]'))
        self.response = {'choices': [row]}
        arguments = ([dict(role='user', content='掲示板')], {}, {'max_tokens': 160})
        for model, expected in (
            (QWEN_MODEL, {'enable_thinking': False}),
            (NANO_MODEL, {'enable_thinking': False, 'reasoning_effort': 'low'}),
        ):
            with patch.object(local, 'MODEL', model):
                self.assertEqual(await self.client.complete(*arguments), {'query': '星'})
                payload = self.calls[-1][1]
                self.assertEqual(payload['model'], model)
                self.assertEqual(payload['chat_template_kwargs'], expected)
                self.assertEqual(payload['max_tokens'], 160)
                self.assertEqual(arguments[-1], {'max_tokens': 160})
                if model == NANO_MODEL:
                    self.assertEqual(payload['reasoning_budget_tokens'], 0)
                else:
                    self.assertNotIn('reasoning_budget_tokens', payload)
        for marker in ('[THINK]', '[INST]', '[TOOL_RESULTS]', '［ＡＲＧＳ］'):
            row['message']['content'] = json.dumps({'query': marker})
            with self.assertRaises(ValueError):
                await self.client.complete(*arguments)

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
    async def test_missing_external_storage_does_not_interrupt_chat_or_initialize_a_board(self):
        from open_webui.routers import bbs

        with tempfile.TemporaryDirectory() as scratch:
            data = Path(scratch) / 'data'
            data.mkdir()
            missing = Path(scratch) / 'not-mounted'
            with (
                patch.object(bbs, 'DATA_DIR', data),
                patch.object(bbs, 'UVICORN_WORKERS', 1),
                patch.object(bbs.answers, 'slots', 1),
                patch.dict(bbs.os.environ, LAN_CHAT_BBS='true', LAN_CHAT_MATRIX_DIR=str(missing)),
                self.assertLogs(bbs.log, 'ERROR') as logs,
            ):
                self.assertIsNone(await bbs.start(True))
                self.assertNotIn(scratch, str(logs.output))
            self.assertFalse(missing.exists())
            self.assertFalse((data / 'matrix').exists())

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

    async def test_legacy_acknowledgement_remains_private(self):
        from open_webui.models.users import UserSettings

        for value in (True, False, None, 'true', 1):
            settings = UserSettings(bbs_plaintext_ack_v1=value, ui={'theme': 'dark'})
            self.assertEqual(settings.model_dump(exclude_unset=True), {'ui': {'theme': 'dark'}})


class AccessTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from fastapi import FastAPI
        from open_webui.routers import bbs

        self.bbs = bbs
        self.app = FastAPI()
        self.app.state.redis = None
        self.app.include_router(bbs.router)
        self.board = self.app.state.bbs = SimpleNamespace(
            admin_sessions={},
            store=SimpleNamespace(threads=Mock(return_value={'items': []}), thread=Mock(return_value={'posts': []})),
            publish=AsyncMock(return_value={'id': 1}),
            search=AsyncMock(return_value=[]),
            status=AsyncMock(return_value={'enabled': False}),
            moderate=AsyncMock(),
            configure=AsyncMock(),
        )
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url='https://example.invalid')
        self.addAsyncCleanup(self.client.aclose)
        self.user = SimpleNamespace(id='fixture', role='admin', archived_at=None)
        self.auth = SimpleNamespace(session_stamp='original')
        self.credentials = {'username': 'testadmin', 'password': ' synthetic passphrase '}
        self.mfa = SimpleNamespace(ENABLE_MFA=False)
        self.enterContext(patch.object(bbs, 'ENABLE_PASSWORD_AUTH', True))
        self.enterContext(patch.object(bbs, 'WEBUI_AUTH_TRUSTED_EMAIL_HEADER', None))
        self.enterContext(patch.object(bbs, 'get_mfa_config', return_value=self.mfa))
        self.limited = self.enterContext(patch.object(bbs.signin_rate_limiter, 'is_limited', return_value=False))
        self.authenticate = self.enterContext(
            patch.object(bbs.Auths, 'authenticate_user', return_value=(self.user, self.auth))
        )
        self.users = self.enterContext(patch.object(bbs.Users, 'get_user_by_id', return_value=self.user))
        self.get_auth = self.enterContext(patch.object(bbs.Auths, 'get_auth_by_id', return_value=self.auth))

    async def test_public_availability_uses_board_not_account_or_resident_settings(self):
        self.app.state.WEBUI_NAME = 'Sample Assistant'
        for board in (self.board, None):
            self.app.state.bbs = board
            response = await self.client.get('/status')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers['cache-control'], 'no-store')
            self.assertEqual(response.json(), {'enabled': board is not None, 'name': 'Sample Assistant'})
        self.users.assert_not_called()
        self.get_auth.assert_not_called()
        self.board.status.assert_not_awaited()

    async def test_guest_requests_do_not_use_accounts(self):
        for path in ('/threads', '/threads?archive=true', '/threads/1'):
            result = await self.client.get(path)
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.headers['cache-control'], 'no-store')
        for semantic in (True, False):
            result = await self.client.post('/search', json={'query': '時計', 'semantic': semantic})
            self.assertEqual(result.status_code, 200)
        for thread_id, title in ((None, '時計'), (3, '')):
            fields = dict(thread_id=thread_id, title=title, name='', body='観測')
            result = await self.client.post('/posts', json=dict(fields, plaintext=True))
            self.assertEqual(result.status_code, 200)
            self.board.publish.assert_awaited_with(**fields)
        self.assertEqual((await self.client.get('/notice')).status_code, 404)
        self.authenticate.assert_not_called()
        self.users.assert_not_called()
        self.get_auth.assert_not_called()
        self.app.state.bbs = None
        self.assertEqual((await self.client.get('/threads')).status_code, 404)
        self.assertEqual((await self.client.post('/admin/login', json=self.credentials)).status_code, 404)
        self.authenticate.assert_not_called()

    async def test_reject_cross_origin_and_invalid_input_without_echo(self):
        for headers in ({'Origin': 'https://other.invalid'}, {'Origin': 'null'}, {'Sec-Fetch-Site': 'cross-site'}):
            self.assertEqual((await self.client.get('/threads', headers=headers)).status_code, 403)
            response = await self.client.post('/admin/login', headers=headers, json=self.credentials)
            self.assertEqual(response.status_code, 403)
        self.assertEqual((await self.client.post('/posts', data={'body': 'example'})).status_code, 415)
        self.assertEqual((await self.client.post('/posts', json={'body': 'x' * 65536})).status_code, 413)
        self.board.publish.assert_not_called()
        response = await self.client.post('/admin/login', json={**self.credentials, 'extra': True})
        self.assertEqual(response.status_code, 422)
        self.assertNotIn('passphrase', response.text)
        self.authenticate.assert_not_called()

    async def test_every_management_operation_requires_dedicated_login(self):
        for headers in ({}, {'Authorization': 'Bearer fixture', 'Cookie': 'token=fixture'}, {'X-BBS-Admin': 'invalid'}):
            for method, path, body in (
                ('GET', '/admin', None),
                ('PUT', '/admin', {'enabled': False, 'web': False, 'interval': 0}),
                ('POST', '/admin/posts/1/delete', {}),
                ('POST', '/admin/threads/1/close', {}),
                ('POST', '/admin/logout', {}),
            ):
                result = await self.client.request(method, path, json=body, headers=headers)
                self.assertEqual(result.status_code, 401)
        self.board.status.assert_not_called()
        self.board.moderate.assert_not_called()
        self.board.configure.assert_not_called()

    async def test_admin_disabled_and_denied(self):
        async def attempt():
            return (await self.client.post('/admin/login', json=self.credentials)).status_code

        with patch.object(self.bbs, 'ENABLE_PASSWORD_AUTH', False):
            self.assertEqual(await attempt(), 403)
        with patch.object(self.bbs, 'WEBUI_AUTH_TRUSTED_EMAIL_HEADER', 'test'):
            self.assertEqual(await attempt(), 403)
        self.mfa.ENABLE_MFA = True
        self.assertEqual(await attempt(), 403)
        self.mfa.ENABLE_MFA = False
        self.limited.return_value = True
        self.assertEqual(await attempt(), 429)
        self.authenticate.assert_not_called()
        self.limited.return_value = False
        with patch.object(self.user, 'archived_at', 1):
            self.assertEqual(await attempt(), 403)
        for role in ('pending', 'user'):
            self.user.role = role
            self.assertEqual(await attempt(), 403)
        self.authenticate.return_value = None
        self.assertEqual(await attempt(), 403)
        self.assertFalse(self.board.admin_sessions)

    async def login(self):
        result = await self.client.post('/admin/login', json=self.credentials)
        self.assertEqual(result.status_code, 200)
        self.assertNotIn('set-cookie', result.headers)
        self.assertEqual(result.headers['cache-control'], 'no-store')
        self.assertEqual(set(result.json()), {'token'})
        return {'X-BBS-Admin': result.json()['token']}

    async def test_admin_sessions_are_independent_and_revocable(self):
        first = await self.login()
        second = await self.login()
        self.assertNotEqual(first, second)
        self.assertEqual((await self.client.post('/admin/logout', json={}, headers=first)).status_code, 200)
        self.assertEqual((await self.client.get('/admin', headers=first)).status_code, 401)
        self.assertEqual((await self.client.get('/admin', headers=second)).status_code, 200)
        self.assertEqual((await self.client.post('/admin/logout', json={}, headers=second)).status_code, 200)
        for obj, attr, value in (
            (self.auth, 'session_stamp', 'changed'),
            (self.user, 'archived_at', 1),
            (self.user, 'role', 'user'),
            (self.mfa, 'ENABLE_MFA', True),
        ):
            headers = await self.login()
            with patch.object(obj, attr, value):
                self.assertEqual((await self.client.get('/admin', headers=headers)).status_code, 401)
            self.assertEqual((await self.client.get('/admin', headers=headers)).status_code, 401)
        self.assertFalse(self.board.admin_sessions)

    async def test_abandoned_tabs_are_bounded_per_admin(self):
        with patch.object(self.bbs, 'MAX_SESSIONS_PER_ADMIN', 2):
            with patch.object(self.user, 'id', 'other-admin'):
                other = await self.login()
            oldest = await self.login()
            second = await self.login()
            newest = await self.login()
        self.assertEqual(len(self.board.admin_sessions), 3)
        self.assertEqual((await self.client.get('/admin', headers=oldest)).status_code, 401)
        for headers in (second, newest, other):
            self.assertEqual((await self.client.get('/admin', headers=headers)).status_code, 200)
        self.users.assert_awaited_with('other-admin')
