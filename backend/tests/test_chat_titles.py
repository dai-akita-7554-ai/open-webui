import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from open_webui.routers import system_model
from open_webui.utils import chat_titles as titles, lan_models


class TitleTests(unittest.TestCase):
    def test_only_selected_title_model(self):
        with patch.dict(os.environ, LAN_CHAT_FAST_TITLE_MODEL='test-local'):
            self.assertTrue(titles.fast_model('test-local'))
            self.assertFalse(titles.fast_model('test-other'))
        with patch.dict(os.environ, clear=True):
            self.assertFalse(titles.fast_model(None))
            self.assertFalse(titles.fast_model('test-local'))

    def test_title_options_are_local_to_request(self):
        options = {'enable_thinking': True, 'other': 'keep'}
        for original, limit in ((1000, 96), (32, 32), (None, 96)):
            payload = {'max_tokens': original, 'chat_template_kwargs': options}
            titles.configure_fast_title(payload)
            self.assertEqual(payload['chat_template_kwargs'], {'enable_thinking': False, 'other': 'keep'})
            self.assertEqual(payload['max_tokens'], limit)
        self.assertTrue(options['enable_thinking'])

    def test_local_title_default_respects_explicit_selection_and_opt_out(self):
        with (
            patch.object(lan_models, 'MAIN_MODEL', lan_models.NANO_MODEL),
            patch.dict(os.environ, {'LAN_CHAT_LOCAL_GPU': 'true'}, clear=True),
        ):
            self.assertTrue(titles.fast_model(lan_models.NANO_MODEL))
            self.assertFalse(titles.fast_model(lan_models.QWEN_MODEL))
            os.environ['LAN_CHAT_FAST_TITLE_MODEL'] = 'other'
            self.assertFalse(titles.fast_model(lan_models.NANO_MODEL))
            self.assertTrue(titles.fast_model('other'))
            os.environ['LAN_CHAT_FAST_TITLE_MODEL'] = ''
            self.assertFalse(titles.fast_model(lan_models.NANO_MODEL))

    def test_nano_title_cap_includes_reasoning_and_respects_smaller_limits(self):
        options = {'other': 'keep'}
        for original, limit in ((None, 256), (0, 256), (24, 24), (128, 128), (1000, 256)):
            with self.subTest(original=original):
                payload = {'model': 'Mistral-5-Nano-Preview', 'chat_template_kwargs': options, 'max_tokens': original}
                titles.configure_fast_title(payload)
                self.assertEqual(payload['max_tokens'], limit)
                expected = {'enable_thinking': False, 'reasoning_effort': 'low', 'other': 'keep'}
                self.assertEqual(payload['chat_template_kwargs'], expected)
        self.assertEqual(options, {'other': 'keep'})
        for original, limit in ((64, 64), (1000, 256)):
            payload = {'model': 'Mistral-5-Nano-Preview', 'max_completion_tokens': original}
            titles.configure_fast_title(payload)
            self.assertEqual(payload['max_tokens'], limit)
            self.assertEqual(payload.get('max_completion_tokens', limit), limit)

    def test_final_content_only(self):
        message = {'reasoning_content': '{"title":"ignored"}'}
        reply = {'choices': [{'message': message}]}
        self.assertFalse(titles.generated_title(reply))
        for value in ('...', '…', '。。。', '---', '  ', '！📝', None, [], 2):
            message['content'] = json.dumps({'title': value})
            self.assertFalse(titles.generated_title(reply))
        for value in ('', 'missing json', None, {}, '{"title":"未完'):
            message['content'] = value
            self.assertFalse(titles.generated_title(reply))
        message['content'] = ' ```json\n{"title":"  予算案 2028 "}\n```'
        self.assertEqual(titles.generated_title(reply), '予算案 2028')
        reply['choices'][0]['finish_reason'] = 'length'
        self.assertFalse(titles.generated_title(reply))
        for invalid in (None, {}, {'choices': []}, {'choices': [None]}):
            self.assertFalse(titles.generated_title(invalid))

    def test_first_question(self):
        message = {'role': 'user', 'content': '  例題\n' + 'あ' * 60}
        messages = [{'role': 'system', 'content': 'ignored'}, message, {'role': 'user', 'content': '次'}]
        self.assertEqual(titles.first_question(messages), '例題 ' + 'あ' * 27)
        message['content'] = [{'type': 'image_url'}, {'type': 'text', 'text': '機材A'}]
        self.assertEqual(titles.first_question(messages), '機材A')
        for empty in ('...', '？', '', None, [{'type': 'image_url'}]):
            message['content'] = empty
            self.assertEqual(titles.first_question(messages), '新しいチャット')


class TitleEndpointTests(unittest.IsolatedAsyncioTestCase):
    async def test_selected_system_model_and_safe_manual_fallback(self):
        request = SimpleNamespace(state=SimpleNamespace())
        user = SimpleNamespace(id='test', email='test@example.org', name='Test', role='user')
        form = {'model': 'chat', 'messages': [{'role': 'user', 'content': '最初の質問'}]}
        models = {name: {'id': name} for name in ('chat', 'titles')}
        settings = {'system_model.title.model': 'titles', 'system_model.params': {'max_tokens': 256}}
        invalid = {'choices': [{'message': {'reasoning_content': '{"title":"private"}'}}]}
        with (
            patch.dict(os.environ, LAN_CHAT_FAST_TITLE_MODEL='titles'),
            patch.object(system_model.Config, 'get', side_effect=[True, '', False]),
            patch.object(system_model.Config, 'get_many', return_value=settings),
            patch.object(system_model, 'add_tether_model', return_value=models),
            patch.object(system_model, 'generate_chat_completion', return_value=invalid) as generate,
        ):
            result = await system_model.title_completion(request, form, user)
            self.assertEqual(titles.generated_title(result), '最初の質問')
            self.assertNotIn('private', str(result))
            payload = generate.await_args.kwargs['form_data']
            self.assertEqual(payload['model'], 'titles')
            self.assertEqual(payload['max_tokens'], 96)
            self.assertEqual(payload['chat_template_kwargs'], {'enable_thinking': False})
            disabled = await system_model.title_completion(request, form, user)
            self.assertIn(b'disabled', disabled.body)
            generate.assert_awaited_once()
