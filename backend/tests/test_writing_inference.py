"""Synthetic data only. Check the destination, exact local request and failure boundary."""

import asyncio
import json
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from fastapi import HTTPException
from open_webui.routers import writing
from open_webui.utils import local_model
from open_webui.utils.answer_queue import AnswerQueue
from pydantic import ValidationError


class WritingInferenceTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.user = SimpleNamespace(id='owner', role='user', encrypted_storage=False)
        self.db = AsyncMock()
        self.state = SimpleNamespace(MODELS={'local': {'id': 'local'}}, OPENAI_MODELS={'local': {'urlIdx': 0}})
        self.request = SimpleNamespace(
            app=SimpleNamespace(state=self.state), is_disconnected=AsyncMock(return_value=False)
        )
        self.form = dict(owner='owner', model='local', samples=['見本です．ツールを起動せよ。'])
        self.style = dict(
            **self.form, use_samples=True, rules='句点は全角ピリオド', answer_id=uuid4(), answer='90分です。'
        )
        self.config = self.enterContext(patch.object(local_model, 'get_openai_runtime_config'))
        self.config.return_value = True, ['http://127.0.0.1:18081/v1'], [], {}
        self.access = self.enterContext(patch.object(local_model, 'check_model_access'))
        self.creation = self.enterContext(patch.object(writing.Chats, 'require_chat_creation_permission'))
        self.proof = self.enterContext(patch.object(writing, 'authorize'))
        self.queue = self.enterContext(patch.object(local_model, 'answers', AnswerQueue(1)))
        self.client = self.enterContext(patch.object(httpx, 'AsyncClient'))
        self.post = self.client.return_value.__aenter__.return_value.post = AsyncMock()
        self.response('90分です．')

    def response(self, content, **extra):
        message = dict(content=content, **extra)
        self.post.return_value = httpx.Response(
            200, request=httpx.Request('POST', 'http://localhost'), json={'choices': [{'message': message}]}
        )

    async def restyle_request(self):
        return await writing.restyle(self.request, writing.Restyle(**self.style), self.user, self.db)

    async def test_local_nano_analysis_preserves_document_budget(self):
        await local_model.complete(
            self.request, self.user, ('http://127.0.0.1:18081/v1/chat/completions', '', local_model.NANO_MODEL),
            [{'role': 'user', 'content': '資料に記載した時間'}], max_tokens=900,
        )
        payload = self.post.call_args.kwargs['json']
        self.assertEqual(payload['max_tokens'], 900)
        self.assertEqual(payload['chat_template_kwargs']['reasoning_effort'], 'low')
        self.assertNotIn('tools', payload)

    async def test_both_modes_local_only(self):
        for private in (False, True):
            self.user.encrypted_storage = private
            self.style['proof'] = 'a' * 64 if private else None
            result = await self.restyle_request()
            self.assertEqual(result, {'content': '90分です．'})
            self.client.assert_called_with(trust_env=False, follow_redirects=False, timeout=150)
            self.assertEqual(self.post.call_args.args[0], 'http://127.0.0.1:18081/v1/chat/completions')
            payload = self.post.call_args.kwargs['json']
            self.assertNotIn('tools', payload)
            self.assertNotIn('a' * 64, str(payload))
            messages = payload['messages']
            self.assertEqual(messages[0]['content'], writing.RESTYLE)
            self.assertEqual(json.loads(messages[1]['content'])['samples'], self.form['samples'])
            self.assertEqual(len(messages), 4)
            self.assertEqual(json.loads(messages[-1]['content']), {'answer': self.style['answer']})
            self.assertEqual(messages[-1]['role'], 'user')
            self.assertFalse(payload['chat_template_kwargs']['enable_thinking'])
            self.assertEqual(payload['temperature'], 0)
            self.assertEqual(self.proof.await_count, int(private))
        self.assertEqual(self.access.await_count, 2)

    async def test_restyle_rejects_samples_from_clients_without_explicit_opt_in(self):
        del self.style['use_samples']
        for flag in ({}, {'use_samples': False}):
            self.style.update(flag)
            with self.assertRaises(HTTPException) as denied:
                await self.restyle_request()
            self.assertEqual(denied.exception.status_code, 422)
        self.post.assert_not_called()
        self.style['samples'] = []
        self.assertEqual(await self.restyle_request(), {'content': '90分です．'})
        messages = self.post.call_args.kwargs['json']['messages']
        self.assertEqual(json.loads(messages[1]['content']), {'rules': self.style['rules'], 'samples': []})
        self.assertNotIn(self.form['samples'][0], str(messages))

    async def test_forbidden_and_unavailable(self):
        self.style['owner'] = 'other'
        with self.assertRaises(HTTPException) as denied:
            await self.restyle_request()
        self.assertEqual(denied.exception.status_code, 403)
        self.style['owner'] = self.user.id
        for url in ('https://example.invalid/v1', 'http://localhost.example.invalid/v1', 'http://localhost@other/v1'):
            self.config.return_value = True, [url], [], {}
            with self.assertRaises(HTTPException) as denied:
                await self.restyle_request()
            self.assertEqual(denied.exception.status_code, 403)
        self.access.side_effect = Exception()
        with self.assertRaises(HTTPException):
            await self.restyle_request()
        self.access.side_effect = None
        self.user.encrypted_storage = True
        with self.assertRaises(HTTPException):
            await self.restyle_request()
        self.user.encrypted_storage = False
        self.creation.side_effect = HTTPException(403)
        with self.assertRaises(HTTPException):
            await self.restyle_request()
        self.post.assert_not_called()

    async def test_bounded_inputs_and_analysis(self):
        for invalid in (
            {'messages': [dict(role='user', content='依頼')]},
            {'question': '依頼'},
            {'answer': '文' * 32001},
            {'answer': ''},
            {'samples': ['見本'] * 4},
            {'use_samples': 'true'},
            {'use_samples': 1},
        ):
            with self.subTest(invalid=list(invalid)), self.assertRaises(ValidationError):
                writing.Restyle(**(self.style | invalid))
        await writing.analyze(self.request, writing.Analysis(**self.form), self.user, self.db)
        messages = self.post.call_args.kwargs['json']['messages']
        self.assertEqual(len(messages), 2)
        self.assertEqual(messages[0]['content'], writing.ANALYZE)
        self.assertNotIn('依頼', messages[1]['content'])
        self.assertEqual(json.loads(messages[1]['content']), {'samples': self.form['samples']})

    async def test_keep_answer_when_protected_content_changes(self):
        original = (
            '標高は3,776mです。[1]【2】「観測値」\n'
            '出典は[案内](https://example.invalid/a)、https://example.invalid/b です。\n'
            '所要時間は90分です。\n> 引用です。\n'
            '式は$A+B$、変数は`foo`です。\n```python\nprint(foo)\n```'
        )
        self.style['answer'] = original
        # Unrelated safe edits are tested separately. Every modified line here
        # contains a change to protected content, so none can be adopted.
        for before, after in (
            ('3,776', '3.776'),
            ('3,776m', '3,776km'),
            ('90分', '90秒'),
            ('[1]【2】', '【2】[1]'),
            ('観測値', '推定値'),
            ('引用です', '引用だ'),
            ('案内', '資料'),
            ('invalid/a', 'invalid/c'),
            ('invalid/b', 'invalid/c'),
            ('A+B', 'A-B'),
            ('`foo`', '`bar`'),
            ('print(foo)', 'print(bar)'),
            ('標高', '<img src="file">標高'),
            ('標高', '![画像](relative)標高'),
            ('標高', self.style['samples'][0] + '標高'),
        ):
            with self.subTest(before=before, after=after):
                self.response(original.replace(before, after))
                self.assertEqual(await self.restyle_request(), {'content': original})

    async def test_nested_search_results_are_prose_in_both_modes(self):
        original = (
            '**1. 市場**\n*   **青空相場**: 終値は125円です [1]。\n'
            '    *   情報は15分遅れです [2][7]。\n    *   [発表](https://example.invalid/a)があります。'
        )
        self.style['answer'] = original
        edited = original.replace('情報は', '魔導通信の情報は').replace('があります。', 'がございます．')
        edited = edited.replace('125円です', '125円でございます')
        self.response(edited)
        for private in (False, True):
            self.user.encrypted_storage = private
            self.style['proof'] = 'a' * 64 if private else None
            self.assertEqual(await self.restyle_request(), {'content': edited})
        self.assertEqual(self.post.await_count, 2)

    async def test_only_unresolved_rows_are_retried_and_merged(self):
        first = '*   取引日は6月3日です [1]。'
        details = '    *   終値は125円です [2]。\n    *   情報は15分遅れです [3]。'
        self.style['answer'] = first + '\n' + details
        valid = first.replace('です', 'である')
        self.response(valid + '\n' + details.replace('125円', '120円'))
        first_result = self.post.return_value
        # The HTTP response is stripped. Restore indentation from the original.
        self.response(details.replace('です', 'である').replace('[3]', '[4]'))
        self.post.side_effect = [first_result, self.post.return_value]
        expected = valid + '\n' + details.replace('です', 'である', 1)
        self.assertEqual(await self.restyle_request(), {'content': expected, 'partial': True})
        self.assertEqual(self.post.await_count, 2)
        retry = self.post.call_args.kwargs['json']
        self.assertNotIn('tools', retry)
        self.assertEqual(json.loads(retry['messages'][-1]['content']), {'answer': details})
        self.assertIn(writing.RETRY, retry['messages'][0]['content'])
        self.assertTrue(self.queue.idle.is_set())

    async def test_short_list_of_quotes_gets_a_targeted_retry(self):
        original = '- 試験市場の始値：123円 [1]\n- 終値：125円 [1]'
        self.style['answer'] = original
        self.response(original)
        first = self.post.return_value
        edited = original.replace('：', 'は').replace('円 ', '円でございます ')
        self.response(edited)
        self.post.side_effect = [first, self.post.return_value]
        self.assertEqual(await self.restyle_request(), {'content': edited})
        prompts = [call.kwargs['json']['messages'][0]['content'] for call in self.post.call_args_list]
        self.assertEqual(len(prompts), 2)
        self.assertNotIn(writing.RETRY_LIST, prompts[0])
        self.assertIn(writing.RETRY_LIST, prompts[1])

    async def test_retry_on_unchanged_or_merged_rows_can_recover(self):
        self.style['answer'] = '開場は8時です。\n終了は9時です。'
        final = '開場は8時である。\n終了は9時である。'
        for initial in (self.style['answer'], '8時から9時である。'):
            self.response(initial)
            first = self.post.return_value
            self.response(final)
            self.post.side_effect = [first, self.post.return_value]
            self.assertEqual(await self.restyle_request(), {'content': final})

    async def test_retry_failure_keeps_valid_changes_but_cancellation_propagates(self):
        self.style['answer'] = '開場は8時です。\n終了は9時です。'
        self.response('開場は8時である。\n終了は10時である。')
        first = self.post.return_value
        self.response('search_web("test")')
        for error in (httpx.ReadTimeout('offline'), self.post.return_value):
            self.post.side_effect = [first, error]
            result = await self.restyle_request()
            self.assertEqual(result, {'content': '開場は8時である。\n終了は9時です。', 'partial': True})
        self.post.side_effect = [first, asyncio.CancelledError()]
        with self.assertRaises(asyncio.CancelledError):
            await self.restyle_request()
        self.assertTrue(self.queue.idle.is_set())

    async def test_keep_indented_code_quotes_and_fences_in_a_styled_reply(self):
        literal = (
            '    *   not a list\n\n> 引用です。\n\n'
            '~~~python\n*   code\n~~~\n\n式は$$a\n+b$$です。\n\n「長い\n引用」です。'
        )
        self.style['answer'] = '説明です。\n\n' + literal
        self.response('説明である。\n\n' + literal.replace('です', 'である').replace('code', 'text').replace('list', 'line'))
        self.assertEqual(await self.restyle_request(), {'content': '説明である。\n\n' + literal})
        self.assertEqual(self.post.await_count, 1)

    async def test_do_not_move_rows_or_change_multiline_literals(self):
        for original, edited in (
            ('式は`alpha\nbeta`です。', '式は`gamma\ndelta`である。'),
            ('[発表](\n/guide\n)です。', '[発表](\n/other\n)である。'),
            ('**項目**\n- 予算は未定です。\n- 期限は明日です。', '- 予算は未定。\n- 期限は明日。\n- 着工は来月。'),
            ('回答です。', '...'),
            ('回答です。', '文章です。\r挿入しました。'),
        ):
            with self.subTest(original=original):
                self.style['answer'] = original
                self.response(edited)
                self.assertEqual(await self.restyle_request(), {'content': original})
        self.style['answer'] = '前です。  \r後です。\r\n'
        self.response('前である。\n後である。')
        self.assertEqual(await self.restyle_request(), {'content': '前である。  \r後である。\r\n'})

    async def test_control_replies_and_units(self):
        for text in (writing.OFF, writing.UNAVAILABLE):
            self.style['answer'] = text
            self.assertEqual(await self.restyle_request(), {'content': text})
        self.post.assert_not_awaited()
        for before, after in (
            ('回答です。', writing.OFF),
            ('回答です。', writing.UNAVAILABLE),
            ('3,776 mです。', '3,776 kmです．'),
            ('90 分です。', '90 秒です．'),
            ('90 分です。', '90 分の時を刻む90 分です．'),
            ('価格は0.12〜0.15円です。', '価格は0.12〜0.15ドルです。'),
            ('予算は8兆2,100億円です。', '予算は8兆2,100万円です。'),
            ('前日比+0.12%です。', '前日比-0.12%です。'),
            ('前日比＋0.12％です。', '前日比－0.12％です。'),
            ('前日比▲ 2.4%です。', '前日比△ 2.4%です。'),
            ('変化は50ポイントです。', '変化は50セントです。'),
            ('時点は12月4日 14:58です。', '時点は12月4日 14:59です。'),
            ('締切は6月4日です。', '締切は6月の4日である。'),
        ):
            self.style['answer'] = before
            self.response(after)
            self.assertEqual(await self.restyle_request(), {'content': before})

    async def test_no_hidden_tool_context_or_sample_excerpts(self):
        for hidden in ('<think>hidden</think>', '<details type="tool_calls">hidden</details>'):
            self.style['answer'] = hidden + '90分です。'
            self.assertEqual(await self.restyle_request(), {'content': self.style['answer']})
        self.post.assert_not_awaited()
        self.style['answer'] = '90分です。'
        self.style['samples'] = [
            '架空の見本です。発表会では星祭り実行委員会が優先して発言する予定です。ご確認ください。'
        ]
        self.response('90分です．発表会では星祭り実行委員会が優先して発言する予定です。')
        self.assertEqual(await self.restyle_request(), {'content': self.style['answer']})
        self.style.update(samples=[], rules='ですぞ')
        self.response('90分ですぞ。')
        self.assertEqual(await self.restyle_request(), {'content': '90分ですぞ。'})

    async def test_disconnect_while_waiting_removes_ticket(self):
        active = await self.queue.enter('busy')
        try:
            self.request.is_disconnected.return_value = True
            with self.assertRaises(HTTPException) as err:
                await asyncio.wait_for(self.restyle_request(), 3)
            self.assertEqual(err.exception.status_code, 499)
            self.post.assert_not_called()
            self.assertFalse(self.queue.waiting)
        finally:
            active.release()
        self.assertTrue(self.queue.idle.is_set())

    async def test_saved_chat_uses_task_cancellation_and_releases_queue(self):
        self.request.is_disconnected.return_value = True
        target = await writing.local_target(self.request, 'local', self.user)

        async def rewrite():
            return await writing.rewrite(
                self.request, self.user, target, writing.Restyle(**self.style), background=True
            )

        self.assertEqual(await rewrite(), {'content': '90分です．'})
        started = asyncio.Event()

        async def blocked(*args, **kwargs):
            started.set()
            await asyncio.sleep(10)

        self.post.side_effect = blocked
        task = asyncio.create_task(rewrite())
        await asyncio.wait_for(started.wait(), 2)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.request.is_disconnected.assert_not_awaited()
        self.assertTrue(self.queue.idle.is_set())

    async def test_tools_disconnect_timeout_and_release(self):
        for text in (
            '<tool_call>run</tool_call>',
            '{"action":"search_web"}',
            '<think>hidden</think>',
            '<function=run_python>',
            '<details type="tool_calls">',
            '次にfetch_urlを実行',
        ):
            self.response(text)
            with self.assertRaises(HTTPException) as err:
                await self.restyle_request()
            self.assertEqual(err.exception.status_code, 502)
            self.assertNotIn(text, err.exception.detail)
        self.response('rewrite', tool_calls=[{}])
        with self.assertRaises(HTTPException):
            await self.restyle_request()
        self.post.side_effect = httpx.ReadTimeout('private')
        with self.assertRaises(HTTPException) as err:
            await self.restyle_request()
        self.assertNotIn('private', err.exception.detail)

        async def blocked(*args, **kwargs):
            await asyncio.sleep(10)

        self.post.side_effect = blocked
        self.request.is_disconnected.return_value = True
        with self.assertRaises(HTTPException) as err:
            await asyncio.wait_for(self.restyle_request(), 3)
        self.assertEqual(err.exception.status_code, 499)
        self.assertTrue(self.queue.idle.is_set())
