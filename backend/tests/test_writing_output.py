"""Synthetic normal-chat completions. No profiles in model or tool metadata."""

import asyncio
import copy
import json
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi import HTTPException
from open_webui.routers import vault, writing
from open_webui.utils import writing_output


class WritingOutputTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.user = SimpleNamespace(id='owner', role='user', encrypted_storage=False)
        self.request = SimpleNamespace(state=SimpleNamespace(auth_type='jwt', claims={'typ': 'session', 'sid': 's'}))
        self.meta = {'session_id': 'tab', 'model_id': 'local', 'message_id': str(uuid4())}
        self.ctx = {'user': self.user, 'request': self.request, 'metadata': self.meta, 'writing_id': 'letter'}
        self.output = [
            {'type': 'reasoning', 'content': [{'type': 'output_text', 'text': 'internal'}]},
            {'type': 'function_call', 'name': 'read_file'},
            {'type': 'function_call_output', 'output': 'private source'},
            {'type': 'message', 'role': 'assistant', 'content': [{'type': 'output_text', 'text': '90分です [1]。'}]},
        ]
        self.allowed = self.enterContext(patch.object(vault.Chats, 'require_chat_creation_permission'))
        self.read = self.enterContext(patch.object(vault, 'read_styles', new_callable=AsyncMock))
        self.read.return_value = {
            'payload': json.dumps(
                [
                    {'id': 'other', 'samples': ['other'], 'rules': 'private'},
                    {'id': 'letter', 'samples': ['見本です．'], 'rules': '丁寧に'},
                ]
            )
        }
        self.target = self.enterContext(patch.object(writing, 'local_target', new_callable=AsyncMock))
        self.rewrite = self.enterContext(patch.object(writing, 'rewrite', new_callable=AsyncMock))
        self.rewrite.return_value = {'content': '90分でございます [1]．'}

    async def test_only_human_interactive_own_chat(self):
        async def select(existing=None, new=False, selected='letter', **extras):
            return await writing_output.select_style(
                self.request, self.user, selected, {**self.meta, **extras}, existing, new
            )

        owner = SimpleNamespace(user_id=self.user.id)
        self.assertEqual(await select(owner), 'letter')
        self.assertEqual(await select(new=True), 'letter')
        self.assertEqual(await select(chat_id='temporary:tab'), 'letter')
        self.assertIsNone(await select(SimpleNamespace(user_id='other')))
        self.assertIsNone(await select(owner, selected=''))
        self.assertIsNone(await select(owner, internal=True))
        self.assertIsNone(await select(owner, session_id=None))
        self.user.encrypted_storage = True
        self.assertIsNone(await select(owner))
        self.user.encrypted_storage = False
        self.request.state.auth_type = 'api_key'
        with self.assertRaises(HTTPException):
            await select(owner)

    async def test_resumed_turn_retains_only_selector_for_owner(self):
        from open_webui.utils import middleware, tool_approval

        save = self.enterContext(patch.object(vault.Chats, 'upsert_message_to_chat_by_id_and_message_id'))
        self.enterContext(patch.object(middleware, 'get_event_emitter', AsyncMock(return_value=None)))
        meta = {**self.meta, 'params': {'system': 'synthetic'}}
        await middleware.pause_for_tool_approval('chat', 'answer', [], {}, meta, writing_id='letter')
        saved = save.call_args.args[2]['meta']
        self.assertNotIn('見本', str(saved))
        chat = SimpleNamespace(chat={}, user_id=self.user.id, variables={})
        load = self.enterContext(patch.object(vault.Chats, 'get_message_by_id_and_message_id'))
        for author in ('owner', 'guest'):
            load.side_effect = [
                {'user_id': author, 'parentId': 'question', 'model': 'local', 'meta': saved},
                {'id': 'question', 'content': '質問'},
            ]
            payload = await tool_approval.build_tool_approval_resume_payload('chat', 'answer', chat)
            self.assertEqual(payload.get('writing_id'), 'letter' if author == 'owner' else None)

    async def test_final_prose_only(self):
        original = copy.deepcopy(self.output)
        self.assertTrue(await writing_output.style_output(self.ctx, self.output, 'stop'))
        self.assertIsNone(self.ctx.get('writing_fallback'))
        self.assertEqual(self.output[:-1], original[:-1])
        self.assertEqual(self.output[-1]['content'][0]['text'], '90分でございます [1]．')
        self.assertIs(self.read.call_args.args[1], self.user)
        self.target.assert_awaited_once_with(self.request, 'local', self.user)
        form = self.rewrite.call_args.args[-1]
        self.assertEqual(form.answer, '90分です [1]。')
        self.assertEqual(form.samples, [])
        self.assertFalse(form.use_samples)
        self.assertEqual(form.rules, '丁寧に')
        self.assertTrue(self.rewrite.call_args.kwargs['background'])
        self.assertNotIn('見本', str(self.ctx))

    async def test_sample_only_profile_requires_explicit_opt_in(self):
        profile = {'id': 'letter', 'rules': '  ', 'samples': ['見本です．']}
        with patch.object(writing_output, 'examples') as rank:
            for flag in ({}, {'useSamples': False}, {'useSamples': 'true'}, {'useSamples': 1}):
                self.read.return_value = {'payload': json.dumps([profile | flag])}
                self.assertFalse(await writing_output.style_output(self.ctx, self.output, 'stop'))
                self.assertNotIn('writing_fallback', self.ctx)
            rank.assert_not_called()
            self.target.assert_not_awaited()
            self.rewrite.assert_not_awaited()

        self.read.return_value = {'payload': json.dumps([profile | {'useSamples': True}])}
        self.assertTrue(await writing_output.style_output(self.ctx, self.output, 'stop'))
        form = self.rewrite.call_args.args[-1]
        self.assertTrue(form.use_samples)
        self.assertEqual(form.samples, profile['samples'])

    async def test_do_not_style_partial_or_non_answers(self):
        for ctx, output, reason in [
            ({}, self.output, 'stop'),
            (self.ctx, self.output, 'length'),
            (self.ctx, self.output[:-1], 'stop'),
            (self.ctx, self.output[:1], 'completed'),
        ]:
            self.assertFalse(await writing_output.style_output(ctx, output, reason))
            self.assertIsNone(ctx.get('writing_fallback'))
        for text, fallback in (
            ('Web検索はオフです。外部情報を確認していません。', None),
            ('<think>private</think>', 'full'),
            ('あ' * 32001, 'full'),
        ):
            self.output[-1]['content'][0]['text'] = text
            self.assertFalse(await writing_output.style_output(self.ctx, self.output, 'stop'))
            self.assertEqual(self.ctx.get('writing_fallback'), fallback)
        self.read.assert_not_awaited()
        self.rewrite.assert_not_awaited()

    async def test_private_fallback_status_is_not_part_of_the_answer(self):
        for result, fallback, changed in (
            ({'content': '90分です [1]。'}, 'full', False),
            ({'content': '90分でございます [1]．', 'partial': True}, 'partial', True),
            ({'content': '90分でございます [1]．'}, None, True),
        ):
            output = copy.deepcopy(self.output)
            self.rewrite.return_value = result
            self.assertEqual(await writing_output.style_output(self.ctx, output, 'stop'), changed)
            self.assertEqual(self.ctx.get('writing_fallback'), fallback)
            self.assertEqual(output[-1]['content'], [{'type': 'output_text', 'text': result['content']}])
            self.assertNotIn('writing_fallback', self.meta)

    async def test_fallback_notice_is_excluded_from_shared_events(self):
        from open_webui.socket import main

        send = self.enterContext(patch.object(main.sio, 'emit', new_callable=AsyncMock))
        emit = await main.get_event_emitter({**self.meta, 'chat_id': 'thread', 'user_id': self.user.id})
        await emit({'type': 'chat:completion', 'data': {'done': True, 'writing_fallback': 'partial'}})
        events = {call.kwargs['room']: call.args[1]['data']['data'] for call in send.await_args_list}
        self.assertEqual(events['user:owner']['writing_fallback'], 'partial')
        self.assertEqual(events['chat:thread'], {'done': True})

    async def test_nonstream_continuation_and_stop_keep_the_answer(self):
        from open_webui.utils import middleware, subagents

        emit = AsyncMock()
        self.enterContext(patch.object(middleware, 'log_model_usage'))
        self.enterContext(patch.object(middleware, 'outlet_filter_handler'))
        self.enterContext(patch.object(middleware, 'background_tasks_handler'))
        self.enterContext(patch.object(middleware, 'publish_chat_finished_event'))
        self.enterContext(patch.object(subagents, 'has_upcoming_reply', return_value=False))
        self.enterContext(patch.object(vault.Chats, 'get_chat_title_by_id', return_value='title'))
        save = self.enterContext(patch.object(vault.Chats, 'upsert_message_to_chat_by_id_and_message_id'))
        self.meta.update(chat_id='chat', assistant_message_id=self.meta['message_id'])
        self.ctx.update(event_emitter=emit, events=[], form_data={'model': 'local'})
        response = {'choices': [{'message': {'content': '90分です [1]。'}, 'finish_reason': 'stop'}]}
        for fallback in (None, 'partial', 'full', 'cancelled'):
            self.ctx['assistant_message'] = {'content': '続き。'}
            if fallback == 'cancelled':
                self.rewrite.side_effect = asyncio.CancelledError()
                with self.assertRaises(asyncio.CancelledError):
                    await middleware.non_streaming_chat_response_handler(copy.deepcopy(response), self.ctx)
                expected = '続き。90分です [1]。'
            else:
                text = '90分です [1]。' if fallback == 'full' else '90分でございます [1]．'
                self.rewrite.return_value = {'content': text, 'partial': fallback == 'partial'}
                await middleware.non_streaming_chat_response_handler(copy.deepcopy(response), self.ctx)
                expected = '続き。' + text
                self.assertEqual(self.ctx['assistant_message']['content'], expected)
                event = emit.call_args.args[0]['data']
                self.assertTrue(event['done'])
                self.assertEqual(event.get('writing_fallback'), fallback)
                self.assertNotIn('writing_fallback', self.ctx['assistant_message'])
                self.assertEqual(middleware.get_output_text(event['output']), expected)
            self.assertNotIn('writing_fallback', str(save.call_args.args[2]))
            self.assertEqual(self.rewrite.call_args.args[-1].answer, '90分です [1]。')
            self.assertEqual(middleware.get_output_text(save.call_args.args[2]['output']), expected)

    async def test_revoked_permission_prevents_style_access(self):
        self.allowed.side_effect = HTTPException(403)
        self.assertFalse(await writing_output.style_output(self.ctx, self.output, 'stop'))
        self.assertEqual(self.ctx.get('writing_fallback'), 'full')
        self.read.assert_not_awaited()
        self.target.assert_not_awaited()
        self.rewrite.assert_not_awaited()

    async def test_fallback_and_stop(self):
        original = copy.deepcopy(self.output)
        for failure in (TimeoutError(), HTTPException(403)):
            self.rewrite.side_effect = failure
            self.assertFalse(await writing_output.style_output(self.ctx, self.output, 'stop'))
            self.assertEqual(self.ctx.get('writing_fallback'), 'full')
        self.rewrite.side_effect = asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError):
            await writing_output.style_output(self.ctx, self.output, 'stop')
        self.assertIsNone(self.ctx.get('writing_fallback'))
        self.ctx['writing_id'] = 'deleted'
        self.assertFalse(await writing_output.style_output(self.ctx, self.output, 'stop'))
        self.assertEqual(self.output, original)

    def test_rank_against_answer_and_bound_excerpts(self):
        selected = writing_output.examples(['見本', '依頼', '資料', '延期の件です' + 'あ' * 2000], '延期します。')
        self.assertEqual(len(selected), 3)
        self.assertTrue(selected[0].startswith('延期'))
        self.assertLessEqual(len(selected[0]), 1600)
