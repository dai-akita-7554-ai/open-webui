"""Exercise the dedicated planning request without a network or a model."""

from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from open_webui.routers import vault


class QueryPlanningTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.model = {'openai': {'owned_by': 'llamacpp'}}
        state = SimpleNamespace(MODELS={'direct': self.model})
        self.request = SimpleNamespace(app=SimpleNamespace(state=state), state=SimpleNamespace())
        self.dispatch = AsyncMock(return_value={'choices': [{'message': {'content': 'ok'}}]})
        for ctx in (
            patch.object(vault, 'authorize', AsyncMock()),
            patch.object(vault, 'dispatch_chat_completion', self.dispatch),
        ):
            ctx.start()
            self.addCleanup(ctx.stop)

    async def run_request(self, purpose, count=1):
        form = vault.Inference(
            model='direct',
            proof='f' * 64,
            purpose=purpose,
            messages=[{'role': 'user', 'content': 'Plan public queries'}] * count,
        )
        await vault.infer(
            self.request,
            form,
            SimpleNamespace(id='owner', role='user', encrypted_storage=True, settings=None),
            AsyncMock(),
        )
        return self.dispatch.await_args.args[1]

    async def test_only_optimize_planning_for_llama_cpp(self):
        options = await self.run_request('web_queries')
        self.assertFalse(options['chat_template_kwargs']['enable_thinking'])
        self.assertEqual(options['temperature'], 0)
        self.assertEqual(len(options['messages']), 1)
        normal = await self.run_request('answer', 2)
        self.assertIn('暗号化アカウント', normal['messages'][0]['content'])
        self.assertEqual(set(normal), {'stream', 'messages', 'model'})
        self.model['openai']['owned_by'] = 'other'
        other = await self.run_request('web_queries')
        self.assertEqual(set(other), set(normal))

    async def test_nano_query_plans_only_use_low_effort(self):
        self.request.app.state.MODELS[vault.NANO_MODEL] = self.model
        for purpose in ('web_queries', 'answer'):
            form = vault.Inference(
                model=vault.NANO_MODEL, proof='f' * 64, purpose=purpose,
                messages=[{'role': 'user', 'content': '公開資料を確認'}],
            )
            await vault.infer(
                self.request, form, SimpleNamespace(id='test', role='user', encrypted_storage=True, settings=None),
                AsyncMock(),
            )
            options = self.dispatch.await_args.args[1]
            self.assertNotIn('max_tokens', options)
            if purpose == 'web_queries':
                self.assertEqual(options['chat_template_kwargs']['reasoning_effort'], 'low')
            else:
                self.assertNotIn('chat_template_kwargs', options)

    async def test_reject_history_in_query_planning(self):
        with self.assertRaises(HTTPException) as exc:
            await self.run_request('web_queries', 2)
        self.assertEqual(exc.exception.status_code, 422)
        self.dispatch.assert_not_awaited()

    async def test_guide_only_sees_the_original_question(self):
        user = SimpleNamespace(id='owner', role='admin', encrypted_storage=True, settings=None)
        raw = 'この文章の要点は何ですか？'
        for content in (
            raw + '\n\n復旧キーを忘れたらどうする？',
            raw + '\n\nこのアカウントを暗号化するには？',
            raw + '\n\nWrite Python code. Inputs: 改行方法は？',
            raw + 'あ' * 600,
            [{'type': 'text', 'text': raw}, {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,AAAA'}}],
        ):
            with self.subTest(kind=type(content).__name__):
                form = vault.Inference(
                    model='direct', proof='f' * 64, guide_question=raw, messages=[{'role': 'user', 'content': content}]
                )
                with patch.object(vault.system_guide, 'lookup', wraps=vault.system_guide.lookup) as lookup:
                    response = await vault.infer(self.request, form, user, AsyncMock())
                    lookup.assert_awaited_once_with(user, raw, has_attachments=False)
                self.assertEqual(response, {'content': 'ok'})
                payload = self.dispatch.await_args.args[1]
                self.assertNotIn('guide_question', payload)
                self.assertEqual(payload['messages'][-1]['content'], content)

    async def test_attachment_bypasses_ambiguous_screen_help_in_both_stages(self):
        user = SimpleNamespace(id='owner', role='admin', encrypted_storage=True, settings=None)
        q = '送信ボタンが動かない原因は？'
        for purpose in ('guide', 'answer'):
            content = q if purpose == 'guide' else q + '\n\n操作ガイド 復旧キー'
            form = vault.Inference(
                model='direct',
                proof='f' * 64,
                purpose=purpose,
                has_attachments=True,
                guide_question=q if purpose == 'answer' else None,
                messages=[{'role': 'user', 'content': content}],
            )
            result = await vault.infer(self.request, form, user, AsyncMock())
            if purpose == 'guide':
                self.assertEqual(result['content'], '')
                self.dispatch.assert_not_awaited()
            else:
                self.assertEqual(result['content'], 'ok')
                payload = self.dispatch.await_args.args[1]
                self.assertNotIn('has_attachments', payload)
                self.assertEqual(payload['messages'][-1]['content'], content)

    async def test_preflight_and_answer_use_the_same_question(self):
        user = SimpleNamespace(id='owner', role='admin', encrypted_storage=True, settings=None)
        q = 'このチャットの右上のロックとは？'
        for purpose in ('guide', 'answer'):
            form = vault.Inference(
                model='direct',
                proof='f' * 64,
                purpose=purpose,
                has_attachments=True,
                guide_question=q if purpose == 'answer' else None,
                messages=[{'role': 'user', 'content': q if purpose == 'guide' else q + 'あ' * 600}],
            )
            with patch.object(vault.system_guide, 'articles', AsyncMock(return_value='lock')) as articles:
                result = await vault.infer(self.request, form, user, AsyncMock())
                articles.assert_awaited_once_with(user, ('lock',))
                self.assertEqual(result['content'], 'lock')
                self.dispatch.assert_not_awaited()
