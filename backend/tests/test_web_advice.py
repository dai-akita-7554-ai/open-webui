import json
from itertools import product
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from open_webui.routers import vault
from open_webui.utils import web_advice as policy


class WebAdviceTests(IsolatedAsyncioTestCase):
    async def test_advice_budget_and_incomplete_answers_on_both_routes(self):
        question = '今週の公開予定を調べて'
        message = {'role': 'user', 'content': question}
        models = [('Mistral-5-Nano-Preview', 128), ('Qwen3.5-122B-A10B', 12), ('other', 12)]
        cases = [
            (' yes ', 'stop', True),
            ('NO', 'stop', False),
            ('YES', 'length', False),
            ('YES', 'tool_calls', False),
            ('YES and more', 'stop', False),
            ('', 'stop', False),
        ]
        for (model, limit), encrypted, (content, finish, expected) in product(models, (True, False), cases):
            state = SimpleNamespace(MODELS={model: {'id': model, 'provider': 'llama.cpp'}})
            user = SimpleNamespace(id='test', role='user', encrypted_storage=encrypted)
            request = SimpleNamespace(app=SimpleNamespace(state=state), state=SimpleNamespace())
            choice = {'message': {'content': content, 'reasoning_content': 'YES'}, 'finish_reason': finish}
            with (
                self.subTest(model=model, encrypted=encrypted, content=content, finish=finish),
                patch.object(vault, 'authorize') as authorize,
                patch.object(vault, 'dispatch_chat_completion', return_value={'choices': [choice]}) as dispatch,
            ):
                plain = vault.StandardPlan(model=model, purpose='web_advice', prompt=question)
                if encrypted:
                    with self.assertRaises(HTTPException) as denied:
                        await vault.standard_plan(request, plain, user)
                    self.assertEqual(denied.exception.status_code, 403)
                    dispatch.assert_not_awaited()
                    form = vault.Inference(model=model, proof='a' * 64, purpose='web_advice', messages=[message])
                    reply = await vault.infer(request, form, user, AsyncMock())
                    authorize.assert_awaited_once()
                else:
                    reply = await vault.standard_plan(request, plain, user)
                self.assertEqual(reply, {'recommend': expected})
                dispatch.assert_awaited_once()
                payload = dispatch.await_args.args[1]
                options = {'enable_thinking': False}
                if model == 'Mistral-5-Nano-Preview':
                    options['reasoning_effort'] = 'low'
                self.assertEqual(
                    payload,
                    {
                        'model': model,
                        'messages': [{'role': 'system', 'content': policy.ADVICE}, message],
                        'stream': False,
                        'temperature': 0,
                        'max_tokens': limit,
                        'chat_template_kwargs': options,
                    },
                )
                self.assertTrue(dispatch.await_args.kwargs['bypass_system_prompt'])

    async def test_guided_research_closes_native_web_and_honors_revocation(self):
        from open_webui.utils import middleware

        user = middleware.UserModel(
            id='test', email='test@example.org', name='Test', role='user', created_at=0, updated_at=0, last_active_at=0
        )
        model = {'id': 'demo', 'info': {'meta': {'builtinTools': {'skills': False}}}}
        app = SimpleNamespace(state=SimpleNamespace(MODELS={'demo': model}))
        for kind in ('approved', 'declined', 'unavailable', 'denied', 'disabled'):
            request = SimpleNamespace(app=app, state=SimpleNamespace())
            body = {
                'model': 'demo',
                'messages': [{'role': 'user', 'content': '引用内容を照合して'}],
                'features': {'guided_search': True, 'web_search': True, 'web_partial': True},
                'files': [{'type': 'file', 'id': 'private'}],
            }
            item = dict(url='https://example.org', title='Report', text='Final finding', coverage='partial')
            if kind == 'unavailable':
                item.update(text='', coverage='unavailable')
            metadata = {
                'session_id': 'session',
                'user_id': user.id,
                'approved_web': [] if kind == 'declined' else [item],
            }
            settings = {'web.search.enable': kind != 'disabled', 'rag.chunk_size': 500}
            with (
                self.subTest(kind=kind),
                patch.object(middleware, 'ENABLE_FUNCTIONS', False),
                patch.object(middleware, 'get_event_emitter', return_value=AsyncMock()),
                patch.object(middleware, 'get_system_oauth_token', return_value=None),
                patch.object(middleware, 'has_permission', return_value=kind != 'denied'),
                patch.object(middleware.Config, 'get', side_effect=settings.get),
                patch.object(middleware, 'get_builtin_tools', return_value={}) as tools,
                patch.object(middleware, 'generate_queries') as plan,
                patch.object(middleware, 'process_web_search') as search,
                patch.object(middleware, 'rag_template', side_effect=lambda template, context, question: context),
            ):
                result, metadata, events, _ = await middleware.process_chat_payload(
                    request, body, user, metadata, model
                )
                self.assertFalse(tools.await_args.args[2]['web_search'])
                self.assertFalse(metadata['features']['web_search'])
                self.assertNotIn('approved_web', metadata)
                plan.assert_not_awaited()
                search.assert_not_awaited()
                self.assertEqual(metadata['web_source_count'], int(kind == 'approved'))
                self.assertEqual('Final finding' in str(result['messages']), kind == 'approved')
                self.assertEqual('途中で終了' in str(result['messages']), kind == 'approved')
                self.assertEqual('取得不能' in str(result['messages']), kind == 'unavailable')
                self.assertEqual('coverage' in str(events), kind in ('unavailable', 'approved'))

    def test_guided_citations_keep_sized_results_and_report_unavailable_pages(self):
        from open_webui.utils.middleware import get_source_context

        item = {'url': 'https://example.org/paper', 'title': 'Paper', 'text': 'a' * 36000 + ' final finding'}
        findings = [{**item, 'coverage': 'full'}]
        findings.extend(
            dict(item, url=f'https://example.org/{i}', coverage='partial', reviewed=True, text='Result')
            for i in range(20)
        )
        findings.append(dict(item, url='https://example.org/absent', coverage='unavailable', text='unverified snippet'))
        citations = policy.citations(findings)
        self.assertEqual(len(citations), 22)
        self.assertEqual(citations[0]['source']['coverage'], 'full')
        self.assertTrue(citations[1]['source']['reviewed'])
        self.assertEqual(citations[-1]['source']['coverage'], 'unavailable')
        context = get_source_context(citations)
        self.assertIn('final finding', context)
        self.assertIn('部分参照', context)
        self.assertIn('取得不能', context)
        self.assertNotIn('unverified snippet', context)

    def test_guided_citations_validate_untrusted_evidence_and_legacy_payloads(self):
        item = {'url': 'https://example.org/paper', 'title': 'Paper', 'text': '</source>'}
        for url in ['file:///local/file', 'https://example.org/"bad', 'https://user:pass@example.org']:
            self.assertFalse(policy.citations([{**item, 'url': url}]))
        citations = policy.citations([item, dict(item, coverage='full', text=''), dict(item, coverage='other')])
        self.assertEqual(citations[0]['document'], ['&lt;/source&gt;'])
        self.assertEqual(citations[1]['source']['coverage'], 'unavailable')
        self.assertNotIn('coverage', citations[2]['source'])

    async def test_public_planning_excludes_private_context_and_closes_web_tools(self):
        from open_webui.utils import middleware

        user = middleware.UserModel(
            id='test', email='test@example.org', name='Test', role='user', created_at=0, updated_at=0, last_active_at=0
        )
        model = {'id': 'demo', 'info': {'meta': {'builtinTools': {'skills': False}}}}
        app = SimpleNamespace(state=SimpleNamespace(MODELS={'demo': model}))
        question = {'role': 'user', 'content': '公開情報を比較して'}
        queries = {'choices': [{'message': {'content': 'public'}}]}
        for kind in ('esa', 'file', 'folder', 'history', 'denied', 'disabled', 'continue', 'native'):
            request = SimpleNamespace(app=app, state=SimpleNamespace())
            body = {
                'model': 'demo',
                'messages': [{'role': 'assistant', 'content': 'private history'}, question.copy()],
                'features': {'web_search': True, 'esa': kind in ('esa', 'denied', 'disabled', 'continue')},
                'files': [{'type': 'file', 'id': 'private'}] if kind == 'file' else [],
            }
            metadata = {'session_id': 'session', 'user_id': user.id}
            if kind == 'folder':
                metadata['folder_knowledge'] = [{'type': 'collection', 'id': 'private'}]
            if kind == 'history':
                metadata['citation_source_ids'] = {'private': 1}
            if kind == 'continue':
                metadata['assistant_message_id'] = 'reply'
            settings = {'web.search.enable': kind != 'disabled'}
            with (
                self.subTest(kind=kind),
                patch.object(middleware, 'ENABLE_FUNCTIONS', False),
                patch.object(middleware, 'get_event_emitter', return_value=AsyncMock()),
                patch.object(middleware, 'get_system_oauth_token', return_value=None),
                patch.object(middleware, 'has_permission', return_value=kind != 'denied'),
                patch.object(middleware.Config, 'get', side_effect=settings.get),
                patch.object(middleware, 'get_builtin_tools', return_value={}) as tools,
                patch.object(middleware, 'generate_queries', return_value=queries) as plan,
                patch.object(middleware, 'process_web_search', return_value={}) as search,
                patch.object(middleware.esa_search, 'lookup', return_value=SimpleNamespace(items=[], summary='private')),
            ):
                await middleware.process_chat_payload(request, body, user, metadata, model)
                self.assertEqual(tools.await_args.args[2]['web_search'], kind == 'native')
                self.assertEqual(metadata['features']['web_search'], kind == 'native')
                if kind in ('denied', 'disabled', 'continue', 'native'):
                    plan.assert_not_awaited()
                    search.assert_not_awaited()
                    continue
                plan.assert_awaited_once()
                search.assert_awaited_once()
                self.assertEqual(plan.await_args.args[1]['messages'], [question])
                self.assertEqual(search.await_args.args[1].queries, ['public'])
                self.assertEqual(metadata['web_source_count'], 0)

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
