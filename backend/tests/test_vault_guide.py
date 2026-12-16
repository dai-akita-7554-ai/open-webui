import unittest
from collections import defaultdict
from types import SimpleNamespace
from unittest.mock import patch

from open_webui.models.vault_limits import VaultLimits
from open_webui.utils import system_guide as guide


class GuideTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.user = SimpleNamespace(id='private-id', role='user', encrypted_storage=False, settings=None)
        self.cfg = defaultdict(lambda: None, {'ui.default_interface_settings': {'ctrlEnterToSend': True}})
        self.enterContext(patch.object(guide.Config, 'get_many', return_value=self.cfg))
        self.enterContext(patch.object(guide, 'get_permissions', return_value={'chat': {'file_upload': True}}))
        self.enterContext(patch.object(guide, 'vault_limits', return_value=VaultLimits(pdfMB=91)))

    async def test_migration(self):
        msg = {'role': 'user', 'content': 'このアカウントを暗号化アカウントに変更する手順は？'}
        answer, ref = await guide.chat_guide(self.user, {'messages': [msg]}, {})
        self.assertFalse(ref)
        for term in ('データコントロール', '1文字以上', '12文字以上のパスフレーズを推奨', '復旧キー', '戻せず'):
            self.assertIn(term, answer)
        for question in (
            'このチャットで暗号化アカウントに変更する手順と注意点を、理由を含めて短く説明してください。',
            'このアカウントを暗号化するのに管理者権限が必要ですか？',
        ):
            self.assertIn('管理者権限は不要', (await guide.lookup(self.user, question))[0])
        self.user.encrypted_storage = True
        answer, _ = await guide.chat_guide(self.user, {}, {'user_message': msg})
        self.assertIn('既に暗号化', answer)
        self.assertNotIn('データコントロール', answer)
        response = guide.guide_response('demo', answer, True)
        self.assertTrue(''.join([s async for s in response.body_iterator]).strip().endswith('[DONE]'))

    async def test_passphrase_requirements(self):
        for encrypted in (True, False):
            self.user.encrypted_storage = encrypted
            answer, _ = await guide.lookup(self.user, '暗号化パスフレーズは何文字からですか？')
            self.assertIn('1文字以上で設定できます', answer)
            self.assertIn('ユーザー名と同じ値も使えます', answer)
            self.assertIn('12文字以上のパスフレーズを推奨', answer)

    async def test_settings_and_permissions(self):
        self.assertIn('管理者専用', (await guide.lookup(self.user, 'ユーザーを承認する方法は？'))[0])
        self.assertIn('Ctrl+Enter', (await guide.lookup(self.user, '改行方法は？'))[0])
        self.user.settings = SimpleNamespace(ui={'ctrlEnterToSend': False})
        self.assertIn('「Enterで送信」', (await guide.lookup(self.user, '改行方法は？'))[0])
        self.user.encrypted_storage = True
        self.assertIn('91 MB', (await guide.lookup(self.user, '添付の上限は？'))[0])
        self.assertIn('利用できません', (await guide.lookup(self.user, 'このチャットでWeb検索を使う方法は？'))[0])
        self.user.role = 'admin'
        self.assertIn('保留中', (await guide.lookup(self.user, 'ユーザーを承認する方法は？'))[0])
        self.cfg.update({'web.search.enable': True, 'code_execution.enable': True, 'code_interpreter.enable': True})
        for vault in (True, False):
            self.user.encrypted_storage = vault
            for key in guide.MANUAL:
                self.assertNotIn('{', await guide.articles(self.user, (key,)))

    async def test_retrieval(self):
        for q in (
            'PythonでCSVを読む方法は？',
            'GitHubのユーザー名の変更方法は？',
            '改行するコードを書いて',
            '地球の大きさは？',
        ):
            self.assertEqual(guide.retrieve(q), ((), False))
        self.assertEqual(guide.retrieve('このチャットシステムの使い方は？'), (('overview',), True))
        self.assertEqual(guide.retrieve('操作ガイド 未知の操作'), (('unknown',), True))
        answer, ref = await guide.lookup(self.user, '添付ファイルの扱いについて教えてください')
        self.assertFalse(answer)
        self.assertIn('添付ファイル', ref)
        messages = guide.add_context([{'role': 'system', 'content': 'original'}], self.user, ref)
        self.assertIn('original', messages[0]['content'])
        self.assertIn(ref, messages[0]['content'])
        self.assertNotIn(self.user.id, str(messages))
