import json
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from open_webui.routers import vault
from open_webui.utils import web_advice as policy


class WebAdviceTests(IsolatedAsyncioTestCase):
    def test_modes(self):
        system = '日付。調査では search_web と fetch_url を使う。検索語は短く。別の指示。'
        for mode in ('off', 'empty', 'sources'):
            payload = {'messages': [{'role': 'user', 'content': 'test'}]}
            self.assertEqual(policy.answer_prompt(system, payload, mode), '日付。別の指示。')
            self.assertIn('実行できません', payload['messages'][0]['content'])
        self.assertEqual(policy.answer_prompt(system, {}, 'native'), system)

    def test_preserves_examples(self):
        self.assertFalse(policy.web_command('{"name":"company","query":"test"}'))
        self.assertFalse(policy.web_command('例えば {"action":"search_web","query":"test"}'))
        self.assertTrue(policy.web_command('{"action":"search_web","query":"test"}\n```'))
        self.assertTrue(policy.web_command('fetch_url("https://example.org")'))
        self.assertTrue(policy.EXAMPLE.search('JSONで出力して'))

    async def test_stream_no_raw_pseudo_calls(self):
        async def events(parts):
            for part in parts:
                row = {'choices': [{'delta': {'content': part}}]}
                yield b'data: ' + json.dumps(row).encode() + b'\n'
                yield b'\n'
            yield b'data: [DONE]\n'

        for parts, expected in [
            (['```json\n{', '"action":"search_web",', '"query":"secret"}\n```'], policy.OFF),
            (['{"name":"fetch_url","arguments":{"url":"secret"}}'], policy.OFF),
            (['{"name":"OK"}'], '{"name":"OK"}'),
            (['a', 'b'], 'ab'),
        ]:
            output = [line async for line in policy.clean_stream(events(parts), policy.OFF)]
            self.assertNotIn(b'secret', b''.join(output))
            self.assertEqual(output[-1], b'data: [DONE]\n')
            text = ''.join(json.loads(row[5:])['choices'][0]['delta']['content'] for row in output[:-1] if row.strip())
            self.assertEqual(text, expected)

    async def test_permission_and_encrypted_proof_boundaries(self):
        actor = SimpleNamespace(id='test', role='user', encrypted_storage=True)
        form = vault.PublicSearch(queries=['example'])
        with self.assertRaises(HTTPException):
            await vault.standard_web(form, actor)
        with self.assertRaises(HTTPException):
            await vault.standard_plan(None, vault.StandardPlan(model='x', purpose='web_queries', prompt='test'), actor)
        actor.encrypted_storage = False
        with patch.object(vault.Config, 'get_many', return_value={'web.search.enable': False}):
            with self.assertRaises(HTTPException):
                await vault.standard_web(form, actor)

    async def test_classification_uses_question_only(self):
        request = SimpleNamespace(
            app=SimpleNamespace(state=SimpleNamespace(MODELS={'demo': {'id': 'demo'}})), state=SimpleNamespace()
        )
        user = SimpleNamespace(id='demo', role='user', encrypted_storage=True)
        form = vault.Inference(
            model='demo', proof='a' * 64, purpose='web_advice', messages=[{'role': 'user', 'content': 'test'}]
        )
        with (
            patch.object(vault, 'authorize', AsyncMock()) as auth,
            patch.object(
                vault,
                'dispatch_chat_completion',
                AsyncMock(return_value={'choices': [{'message': {'content': 'YES'}}]}),
            ) as dispatch,
        ):
            result = await vault.infer(request, form, user, AsyncMock())
        self.assertEqual(result, {'recommend': True})
        auth.assert_awaited_once()
        self.assertEqual(dispatch.await_args.args[1]['messages'][-1]['content'], 'test')
        self.assertTrue(dispatch.await_args.kwargs['bypass_system_prompt'])
        self.assertTrue(request.state.local_web_plan)
