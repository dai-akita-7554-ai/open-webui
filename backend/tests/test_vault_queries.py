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

    async def test_reject_history_in_query_planning(self):
        with self.assertRaises(HTTPException) as exc:
            await self.run_request('web_queries', 2)
        self.assertEqual(exc.exception.status_code, 422)
        self.dispatch.assert_not_awaited()
