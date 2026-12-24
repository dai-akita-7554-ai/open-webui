"""Test document research with synthetic accounts and a loopback model stub."""

import asyncio
import json
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI, HTTPException
from open_webui.models.files import File
from open_webui.models.vault_limits import VaultLimits
from open_webui.routers import vault
from open_webui.utils import local_model
from open_webui.utils.answer_queue import AnswerQueue
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine


class LocalResearchTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        engine = create_async_engine('sqlite+aiosqlite:///:memory:')
        self.addAsyncCleanup(engine.dispose)
        async with engine.begin() as connection:
            for table in (vault.User, vault.VaultKey, File):
                await connection.run_sync(table.__table__.create)
        self.db = AsyncSession(engine)
        self.addAsyncCleanup(self.db.close)
        self.plain = SimpleNamespace(id='reader', role='user', encrypted_storage=False)
        self.secret = SimpleNamespace(id='private', role='user', encrypted_storage=True)
        for user in (self.plain, self.secret):
            self.db.add(vault.User(id=user.id, name=user.id, encrypted_storage=user.encrypted_storage))
        self.proof = vault.Proof(proof='a' * 64)
        self.db.add(
            vault.VaultKey(
                user_id=self.secret.id, proof_hash=self.proof.digest(), envelope={}, version=1, migrating=False
            )
        )
        self.text = '非公開の合成データ。'
        for file_id, owner, data in (
            ('one', 'reader', {'content': self.text, 'status': 'completed'}),
            ('other', 'someone', {'content': '別の利用者の資料'}),
            ('broken', 'reader', {'content': self.text, 'status': 'failed'}),
            ('unreadable', 'reader', {'content': ''}),
            ('large', 'reader', {'content': 'a' * 2**20 + 'b'}),
        ):
            self.db.add(File(id=file_id, user_id=owner, filename='synthetic.pdf', data=data))
        await self.db.commit()

        self.settings = {'web.search.enable': True, 'user.permissions': {}}
        self.enterContext(patch.object(vault.Config, 'get_many', return_value=self.settings))
        self.enterContext(patch.object(vault.Config, 'get', return_value={}))
        self.denied = set()
        self.enterContext(patch.object(vault, 'has_permission', side_effect=lambda _, key, __: key not in self.denied))
        self.creation = self.enterContext(patch.object(vault.Chats, 'require_chat_creation_permission'))
        self.model = 'local.study'
        state = SimpleNamespace(MODELS={self.model: {'id': self.model}}, OPENAI_MODELS={self.model: {'urlIdx': 0}})
        self.request = SimpleNamespace(app=SimpleNamespace(state=state), is_disconnected=AsyncMock(return_value=False))
        self.config = self.enterContext(patch.object(local_model, 'get_openai_runtime_config'))
        self.config.return_value = True, ['http://127.0.0.1:18081/v1'], ['dummy'], {'0': {'prefix_id': 'local'}}
        self.access = self.enterContext(patch.object(local_model, 'check_model_access'))
        self.calls = []
        self.context = 4096
        self.tokens = 2600
        self.reply = {'content': '根拠の有無を確認できません。'}
        self.running = asyncio.Event()

        async def respond(req):
            self.calls.append(req)
            if req.url.path == '/props':
                return httpx.Response(
                    200, json={'model_alias': 'study', 'default_generation_settings': {'n_ctx': self.context}}
                )
            if req.url.path == '/tokenize':
                return httpx.Response(200, json={'tokens': [1] * self.tokens})
            self.assertEqual(req.url.path, '/v1/chat/completions')
            self.running.set()
            if self.reply is None:
                await asyncio.sleep(10)
            if isinstance(self.reply, Exception):
                raise self.reply
            return httpx.Response(200, json={'choices': [{'message': self.reply, 'finish_reason': 'stop'}]})

        self.client = httpx.AsyncClient
        transport = httpx.MockTransport(respond)
        self.factory = self.enterContext(
            patch.object(httpx, 'AsyncClient', side_effect=lambda **kw: self.client(transport=transport, **kw))
        )

    async def read(self, file_id='one', user=None):
        return await vault.research_file(vault.ResearchFile(id=file_id), user or self.plain, self.db)

    async def local(self, user=None, **kwargs):
        user = user or self.plain
        data = dict(model=self.model, operation='review', text=self.text, document=True)
        if user.encrypted_storage:
            data['proof'] = self.proof.proof
        return await vault.research_local(self.request, vault.ResearchLocal(**(data | kwargs)), user, self.db)

    async def fails(self, status, request):
        with self.assertRaises(HTTPException) as exc:
            await request
        self.assertEqual(exc.exception.status_code, status)
        self.assertNotIn(self.text, str(exc.exception.detail))
        await self.db.rollback()

    async def test_file_requires_same_owner_including_admin_and_complete_text(self):
        self.assertEqual(await self.read(), {'text': self.text, 'truncated': False})
        for file_id in ('missing', 'other'):
            await self.fails(404, self.read(file_id))
            with patch.object(self.plain, 'role', 'admin'):
                await self.fails(404, self.read(file_id))
        await self.fails(403, self.read(user=self.secret))
        self.db.add(
            File(
                id='knowledge',
                user_id='reader',
                filename='reference.txt',
                data={'content': self.text},
                meta={'data': {'knowledge_id': 'private-library'}},
            )
        )
        await self.db.commit()
        await self.fails(404, self.read('knowledge'))
        for file_id in ('broken', 'unreadable'):
            await self.fails(422, self.read(file_id))
        result = await self.read('large')
        self.assertTrue(result['truncated'])
        self.assertEqual(len(result['text']), 2**20)
        self.assertFalse(self.calls)

    async def test_search_chat_account_attachment_and_model_permissions(self):
        self.settings['web.search.enable'] = False
        await self.fails(403, self.read())
        await self.fails(403, self.local())
        self.settings['web.search.enable'] = True
        for key in ('features.web_search', 'chat.file_upload'):
            self.denied.add(key)
            await self.fails(403, self.read())
            for user in (self.plain, self.secret):
                await self.fails(403, self.local(user))
            self.denied.clear()
        self.creation.side_effect = HTTPException(403)
        await self.fails(403, self.read())
        await self.fails(403, self.local(self.secret))
        self.creation.side_effect = None
        await self.fails(403, self.local(self.plain, proof=self.proof.proof))
        await self.fails(403, self.local(self.secret, proof=None))
        await self.fails(403, self.local(self.secret, proof='b' * 64))
        await self.fails(413, self.local(text='x' * (2**20 + 1)))
        self.access.side_effect = HTTPException(403)
        await self.fails(403, self.local())
        self.access.side_effect = None
        self.config.return_value = True, ['https://example.invalid/v1'], [], {}
        await self.fails(403, self.local())
        self.assertFalse(self.calls)

    async def test_http_validation_does_not_echo_documents_or_proofs(self):
        app = FastAPI()
        app.include_router(vault.router)
        app.dependency_overrides[vault.get_human_user] = lambda: self.plain
        app.dependency_overrides[vault.get_async_session] = lambda: self.db
        async with self.client(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
            response = await client.post('/research-file', json={'id': 'one'})
            self.assertEqual(response.json(), {'text': self.text, 'truncated': False})
            self.assertEqual(response.headers.get('cache-control'), 'no-store')
            for payload in (
                {'operation': 'plan', 'model': self.model, 'text': self.text, 'proof': self.text},
                {'operation': 'review', 'model': self.model, 'text': [self.text]},
                {'operation': 'merge', 'text': self.text},
            ):
                response = await client.post('/research-local', json=payload)
                self.assertEqual(response.status_code, 422)
                self.assertNotIn(self.text, response.text)
                self.assertEqual(response.headers.get('cache-control'), 'no-store')
        self.assertFalse(self.calls)

    async def test_slot_measurement_and_private_tool_free_requests(self):
        self.denied.add('chat.file_upload')
        result = await self.local(operation='measure', document=False)
        self.assertEqual(result, {'context': 4096, 'tokens': 2600})
        self.denied.clear()
        for user in (self.plain, self.secret):
            for op in ('plan', 'review', 'merge'):
                self.assertEqual(await self.local(user, operation=op), self.reply)
                payload = json.loads(self.calls[-1].content)
                self.assertEqual(payload['model'], 'study')
                self.assertLess(payload['max_tokens'] + self.tokens, self.context)
                self.assertEqual(payload['messages'][-1], {'role': 'user', 'content': self.text})
                self.assertNotIn('tools', payload)
                self.assertFalse(payload['chat_template_kwargs']['enable_thinking'])
        for req in self.calls:
            self.assertEqual(req.url.host, '127.0.0.1')
            self.assertNotIn(self.proof.proof, req.content.decode())
        for args in self.factory.call_args_list:
            self.assertFalse(args.kwargs['trust_env'])
            self.assertFalse(args.kwargs['follow_redirects'])
        self.calls.clear()
        self.tokens = self.context
        await self.fails(413, self.local())
        self.assertNotIn('/v1/chat/completions', [req.url.path for req in self.calls])

    async def test_disconnect_queue_cleanup_and_control_redaction(self):
        queue = self.enterContext(patch.object(local_model, 'answers', AnswerQueue(1)))
        for bad in (
            {'content': self.text, 'tool_calls': [{}]},
            {'content': self.text + '<tool_call>query</tool_call>'},
            httpx.ReadTimeout(self.text),
        ):
            self.reply = bad
            await self.fails(502, self.local())
            self.assertTrue(queue.idle.is_set())
        self.reply = None
        self.running.clear()
        task = asyncio.create_task(self.local(self.secret))
        await asyncio.wait_for(self.running.wait(), 3)
        self.request.is_disconnected.return_value = True
        await self.fails(499, asyncio.wait_for(task, 3))
        self.assertTrue(queue.idle.is_set())

    async def test_web_disconnect_stops_search_or_reading_in_both_modes(self):
        self.settings['web.search.engine'] = 'duckduckgo'
        self.enterContext(patch.object(vault, 'vault_limits', return_value=VaultLimits()))
        stopped = asyncio.Event()

        async def blocked(*args):
            self.running.set()
            try:
                await asyncio.sleep(10)
            finally:
                stopped.set()

        for encrypted in (False, True):

            def query():
                if encrypted:
                    form = vault.WebForm(proof=self.proof.proof, queries=['public topic'])
                    return vault.web(form, self.secret, self.db, request=self.request)
                return vault.standard_web(
                    vault.PublicSearch(queries=['public topic']), self.plain, request=self.request
                )

            with (
                patch.object(vault, 'search_queries', return_value=[]) as search,
                patch.object(vault, 'read_pages') as read,
            ):
                self.request.is_disconnected.return_value = True
                await self.fails(499, query())
                search.assert_not_awaited()
                for active in (search, read):
                    self.running.clear()
                    stopped.clear()
                    self.request.is_disconnected.return_value = False
                    active.side_effect = blocked
                    task = asyncio.create_task(query())
                    await asyncio.wait_for(self.running.wait(), 3)
                    self.request.is_disconnected.return_value = True
                    await self.fails(499, asyncio.wait_for(task, 3))
                    self.assertTrue(stopped.is_set())
                    if active is search:
                        read.assert_not_awaited()
                    active.side_effect = None
