"""Exercise PDF input measurement without contacting the model or storing any document."""

import asyncio
import json
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import HTTPException
from open_webui.routers import openai, vault
from open_webui.utils import local_model
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine


class PdfContextTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.user = SimpleNamespace(id='reader', role='user', encrypted_storage=True)
        self.proof = vault.Proof(proof='a' * 64)
        engine = create_async_engine('sqlite+aiosqlite:///:memory:')
        self.addAsyncCleanup(engine.dispose)
        async with engine.begin() as connection:
            await connection.run_sync(vault.VaultKey.__table__.create)
        self.db = AsyncSession(engine)
        self.addAsyncCleanup(self.db.close)
        self.db.add(
            vault.VaultKey(
                user_id=self.user.id, proof_hash=self.proof.digest(), envelope={}, version=1, migrating=False
            )
        )
        await self.db.commit()
        self.model = 'local.paper'
        self.state = SimpleNamespace(
            MODELS={self.model: {'id': self.model}}, OPENAI_MODELS={self.model: {'urlIdx': 0}}
        )
        self.request = SimpleNamespace(
            app=SimpleNamespace(state=self.state),
            state=SimpleNamespace(),
            is_disconnected=AsyncMock(return_value=False),
        )
        self.url = 'http://127.0.0.1:18081/v1'
        self.config = self.enterContext(patch.object(local_model, 'get_openai_runtime_config'))
        self.config.return_value = True, [self.url], ['dummy'], {'0': {'prefix_id': 'local'}}
        self.access = self.enterContext(patch.object(local_model, 'check_model_access'))
        self.enterContext(patch.object(vault.Config, 'get', return_value={}))
        self.permission = self.enterContext(patch.object(vault, 'has_permission', return_value=True))
        self.enterContext(patch.object(vault.Chats, 'require_chat_creation_permission'))
        self.text = '本文の一節 [1]。'
        self.props = {'model_alias': 'paper', 'total_slots': 2, 'default_generation_settings': {'n_ctx': 12345}}
        self.tokens = [4, 5, 6]
        self.calls = []

        def respond(request):
            self.calls.append(request)
            if request.url.path == '/props':
                return httpx.Response(200, json=self.props)
            if isinstance(self.tokens, BaseException):
                raise self.tokens
            return httpx.Response(200, json={'tokens': self.tokens})

        client = httpx.AsyncClient
        transport = httpx.MockTransport(respond)
        self.factory = self.enterContext(
            patch.object(httpx, 'AsyncClient', side_effect=lambda **kw: client(transport=transport, **kw))
        )

    async def measure(self, **options):
        data = {'proof': self.proof.proof, 'model': self.model, 'text': self.text, **options}
        return await vault.context_size(self.request, vault.ContextSize(**data), self.user, self.db)

    async def test_per_slot_limit_and_count_only_on_direct_local_model(self):
        self.assertEqual(await self.measure(text=None), {'context': 12345, 'tokens': None})
        self.assertEqual(await self.measure(), {'context': 12345, 'tokens': 3})
        self.assertEqual([c.url.path for c in self.calls], ['/props', '/props', '/tokenize'])
        for call in self.calls:
            self.assertEqual(call.url.host, '127.0.0.1')
            self.assertEqual(call.headers['authorization'], 'Bearer dummy')
            self.assertNotIn(self.proof.proof, call.content.decode())
        self.assertEqual(
            json.loads(self.calls[-1].content), {'content': self.text, 'add_special': False, 'parse_special': False}
        )
        self.assertFalse(self.factory.call_args.kwargs['trust_env'])
        self.assertFalse(self.factory.call_args.kwargs['follow_redirects'])
        self.permission.assert_awaited_with('reader', 'chat.file_upload', {})
        self.access.assert_awaited_with(self.user, self.state.MODELS[self.model])

    async def test_proof_account_permissions_model_and_size_before_transport(self):
        with self.assertRaises(HTTPException) as exc:
            await self.measure(text='x' * (2**20 + 1))
        self.assertEqual(exc.exception.status_code, 413)
        with self.assertRaises(HTTPException) as exc:
            await self.measure(proof='b' * 64)
        self.assertEqual(exc.exception.status_code, 403)
        await self.db.rollback()
        for change in ({'id': 'other'}, {'encrypted_storage': False}):
            with patch.multiple(self.user, **change), self.assertRaises(HTTPException) as exc:
                await self.measure()
            self.assertEqual(exc.exception.status_code, 403)
            await self.db.rollback()
        self.permission.return_value = False
        with self.assertRaises(HTTPException) as exc:
            await self.measure()
        self.assertEqual(exc.exception.status_code, 403)
        self.permission.return_value = True
        self.access.side_effect = Exception()
        with self.assertRaises(HTTPException) as exc:
            await self.measure()
        self.assertEqual(exc.exception.status_code, 403)
        self.access.side_effect = None
        self.config.return_value = True, ['https://example.invalid/v1'], [], {}
        with self.assertRaises(HTTPException) as exc:
            await self.measure()
        self.assertEqual(exc.exception.status_code, 403)
        self.factory.assert_not_called()

    async def test_reject_alias_change_invalid_limits_and_disconnect_before_tokenization(self):
        for props in (
            {**self.props, 'model_alias': 'other'},
            {**self.props, 'default_generation_settings': {'n_ctx': True}},
            {},
        ):
            with patch.object(self, 'props', props), self.assertRaises(HTTPException) as exc:
                await self.measure()
            self.assertEqual(exc.exception.status_code, 503)
        self.request.is_disconnected.return_value = True
        with self.assertRaises(HTTPException) as exc:
            await self.measure()
        self.assertEqual(exc.exception.status_code, 499)
        self.assertTrue(all(c.url.path == '/props' for c in self.calls))

    async def test_unavailable_or_invalid_tokenizer_never_reports_false_fit(self):
        for tokens in ([], ['bad'], httpx.ReadTimeout(self.text)):
            self.tokens = tokens
            self.assertEqual(await self.measure(), {'context': 12345, 'tokens': None})
        self.tokens = asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError):
            await self.measure()

    async def test_attachment_permission_and_destination_rechecked_for_answer(self):
        form = vault.Inference(
            proof=self.proof.proof,
            model=self.model,
            has_attachments=True,
            has_pdf=True,
            messages=[{'role': 'user', 'content': self.text}],
        )
        dispatch = self.enterContext(patch.object(vault, 'dispatch_chat_completion'))
        self.permission.return_value = False
        for has_pdf in (False, True):
            form.has_pdf = has_pdf
            with self.assertRaises(HTTPException) as exc:
                await vault.infer(self.request, form, self.user, self.db)
            self.assertEqual(exc.exception.status_code, 403)
        self.permission.return_value = True
        self.config.return_value = True, ['https://example.invalid/v1'], [], {}
        with self.assertRaises(HTTPException) as exc:
            await vault.infer(self.request, form, self.user, self.db)
        self.assertEqual(exc.exception.status_code, 403)
        dispatch.assert_not_called()

    async def test_pdf_chat_connection_is_pinned_and_cannot_follow_redirects(self):
        self.request.state.vault_pdf_target = (self.url + '/chat/completions', 'paper')
        self.request.state.vault_inference = True
        self.enterContext(patch.object(openai.Config, 'get', return_value=True))
        self.enterContext(patch.object(openai, 'get_model_info', return_value=None))
        self.enterContext(patch.object(openai, 'get_tether_model', return_value=None))
        self.enterContext(patch.object(openai, 'check_model_access'))
        self.enterContext(patch.object(openai, 'get_headers_and_cookies', return_value=({}, {})))
        self.enterContext(patch.object(openai, 'answers', SimpleNamespace(slots=0)))
        connection = self.enterContext(patch.object(openai, 'get_openai_connection'))
        factory = self.enterContext(patch.object(openai.aiohttp, 'ClientSession'))
        pool = self.enterContext(patch.object(openai, 'get_session'))
        client = factory.return_value
        client.closed = False
        client.close = AsyncMock()
        client.request = AsyncMock()
        response = client.request.return_value
        response.status, response.headers, response.closed = 200, {}, True
        response.json.return_value = {'choices': []}
        data = {'model': self.model, 'messages': [{'role': 'user', 'content': self.text}]}
        connection.return_value = 'https://example.invalid/v1', '', {'prefix_id': 'local'}
        with self.assertRaises(HTTPException):
            await openai.generate_chat_completion(self.request, data, self.user)
        client.request.assert_not_awaited()
        connection.return_value = self.url, '', {'prefix_id': 'local'}
        await openai.generate_chat_completion(self.request, data, self.user)
        pool.assert_not_awaited()
        self.assertFalse(factory.call_args.kwargs['trust_env'])
        self.assertFalse(client.request.await_args.kwargs['allow_redirects'])
        client.close.assert_awaited_once()
        publish = self.enterContext(patch.object(openai, 'publish_model_provider_request_failed'))
        for status in (307, 500):
            response.status = status
            response.headers = {'Location': 'https://example.invalid/', 'Content-Type': 'text/event-stream'}
            response.text.return_value = self.text
            result = await openai.generate_chat_completion(self.request, data, self.user)
            self.assertEqual(result.status_code, 502)
            self.assertNotIn('location', result.headers)
            self.assertNotIn(self.text, result.body.decode())
        publish.assert_not_awaited()
        self.assertEqual(client.close.await_count, 3)
