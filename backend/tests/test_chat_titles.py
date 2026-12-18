import json
import os
import unittest
from unittest.mock import patch

from open_webui.utils import chat_titles as titles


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
