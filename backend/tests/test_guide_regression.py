"""Synthetic requests only. Test the route and the resulting guidance separately."""

import unittest
from collections import defaultdict
from types import SimpleNamespace
from unittest.mock import patch

from open_webui.models.vault_limits import VaultLimits
from open_webui.utils import system_guide as guide
from test_guide_coverage import CASES


class RoutingTests(unittest.TestCase):
    def test_review_cases(self):
        for case in CASES:
            with self.subTest(id=case['id'], question=case['question']):
                topics = (case['topic'],) if case['topic'] else ()
                self.assertEqual(guide.retrieve(case['question']), (topics, case['mode'] == 'direct'))
                self.assertEqual(
                    guide.retrieve(case['question'], has_attachments=True), (topics, case['mode'] == 'direct')
                )

    def test_ambiguous_button_with_file(self):
        q = '送信ボタンが動かない原因は？'
        self.assertEqual(guide.retrieve(q), (('keys',), True))
        self.assertEqual(guide.retrieve(q, has_attachments=True), ((), False))
        self.assertEqual(guide.retrieve('/help ' + q, has_attachments=True), (('keys',), True))

    def test_boundaries(self):
        q = 'このチャットで改行するには？'
        for length in (160, 161, 500):
            self.assertEqual(guide.retrieve(q.ljust(length, 'あ')), (('keys',), length == 160))
        self.assertEqual(guide.retrieve(q.ljust(501, 'あ')), ((), False))
        self.assertEqual(guide.retrieve('操作ガイド '.ljust(501, 'あ')), (('unknown',), True))
        for invalid in (None, {}, [], '', '  '):
            self.assertEqual(guide.retrieve(invalid), ((), False))

    def test_additional_examples(self):
        for q in ('操作ガイド ロック', '右上の鍵アイコンの意味は？', 'ロックすると会話は消えますか？'):
            self.assertEqual(guide.retrieve(q), (('lock',), True))
        for q in (
            'このチャットで排他ロックを解説して',
            'SSHの秘密鍵のパスフレーズは？',
            '金庫のロックを解除するには？',
        ):
            self.assertEqual(guide.retrieve(q), ((), False))


def permissions():
    return {
        'chat': dict.fromkeys(('file_upload', 'delete', 'share', 'edit', 'regenerate_response'), True),
        'features': {'web_search': True, 'code_interpreter': True},
        'settings': {'interface': True},
        'workspace': {'knowledge': True},
    }


class AnswerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.user = SimpleNamespace(id='test', role='user', encrypted_storage=False, settings=None)
        self.cfg = defaultdict(
            lambda: True,
            {
                'ui.default_interface_settings': {},
                'web.search.engine': 'duckduckgo',
                'rag.file.allowed_extensions': [],
                'rag.file.max_count': 2,
                'rag.file.max_size': 10,
            },
        )
        self.permissions = permissions()
        self.enterContext(patch.object(guide.Config, 'get_many', return_value=self.cfg))
        self.enterContext(patch.object(guide, 'get_permissions', return_value=self.permissions))
        self.enterContext(patch.object(guide, 'vault_limits', return_value=VaultLimits(imageCount=6, imageMB=15)))

    async def answer(self, q):
        answer, ref = await guide.lookup(self.user, q)
        self.assertFalse(ref)
        self.assertTrue(answer.startswith('【操作ガイド】'))
        return answer

    async def test_chat_title_help(self):
        q = 'このチャットのタイトルはどう決まりますか？'
        self.assertIn('冒頭30文字', await self.answer(q))
        self.user.encrypted_storage = True
        self.assertIn('モデルを呼び出しません', await self.answer(q))

    async def test_answer_queue(self):
        for encrypted in (False, True):
            self.user.encrypted_storage = encrypted
            answer = await self.answer('このチャットで順番待ちを取り消すには？')
            for term in ('2秒', '質問の件数', '内部処理は含みません', '自動', '停止ボタン', '履歴に残ります'):
                self.assertIn(term, answer)

    async def test_esa(self):
        question = 'このチャットでesa検索を使うには？'
        with patch.object(guide.esa_store, 'enabled', return_value=False):
            self.assertIn('利用できません', await self.answer(question))
        with patch.object(guide.esa_store, 'enabled', return_value=True):
            for vault in (False, True):
                self.user.encrypted_storage = vault
                answer = await self.answer(question)
                for term in ('平文', '全ユーザー', 'コメント', '管理者専用', '残ります', '72時間', '外部に送信',
                             '日本時間', '最終更新日', 'page:2', '最終同期日時'):
                    self.assertIn(term, answer)

    async def test_lock_and_recovery(self):
        q = 'このチャットの右上にある「ロック」はどういうものですか？'
        self.assertIn('暗号化チャット専用', await self.answer(q))
        self.user.encrypted_storage = True
        answer = await self.answer(q)
        for word in ('このタブ', '暗号化パスフレーズ', '保存済み', 'サインイン状態も続き', '別のタブや端末'):
            self.assertIn(word, answer)
        for word in ('PIN', '復旧キー', 'パスワード'):
            self.assertNotIn(word, answer)
        self.assertIn('復旧キーで再設定', await self.answer('このアカウントのパスフレーズを忘れた'))

    async def test_rights(self):
        for noun in ('管理者権限', '管理者の承認'):
            a = await self.answer(f'このアカウントを暗号化するには{noun}が必要ですか？')
            self.assertIn('管理者権限は不要', a)
            self.assertNotIn('管理者専用', a)
        q = 'このチャットを他のユーザーと共有できますか？'
        self.assertIn('「共有」', await self.answer(q))
        self.permissions['chat']['share'] = False
        self.assertIn('権限はありません', await self.answer(q))
        self.user.encrypted_storage = True
        self.assertIn('共有できません', await self.answer(q))
        self.assertNotIn('管理者専用', await self.answer(q))
        self.assertIn('管理者専用', await self.answer('ユーザーを承認する方法は？'))
        self.user.role = 'admin'
        self.assertIn('保留中', await self.answer('ユーザーを承認する方法は？'))

    async def test_complete_article_matrix(self):
        for encrypted in (False, True):
            for scenario in ('user', 'admin', 'restricted', 'custom'):
                self.user.role = 'admin' if scenario == 'admin' else 'user'
                self.user.encrypted_storage = encrypted
                self.user.settings = SimpleNamespace(ui={'ctrlEnterToSend': scenario == 'custom'})
                self.permissions.clear()
                if scenario != 'restricted':
                    self.permissions.update(permissions())
                self.cfg['web.search.engine'] = 'other' if scenario == 'custom' else 'duckduckgo'
                for topic in guide.MANUAL:
                    with self.subTest(vault=encrypted, settings=scenario, topic=topic):
                        article = await guide.articles(self.user, (topic,))
                        self.assertNotIn('{', article)
                        self.assertNotIn('}', article)

    async def test_applicable_instructions(self):
        self.user.encrypted_storage = True
        self.assertIn('6枚', await self.answer('このチャットで画像は何枚まで送れますか？'))
        self.assertIn('原本は残ります', await self.answer('このチャットで添付を外すと？'))
        self.assertIn('以後の検索を再び確認する', await self.answer('このチャットの地球アイコンとは？'))
        self.assertIn('ローカルサーバー', await self.answer('このチャットのOCRはどこで処理されますか？'))
        self.assertIn('抜粋', await self.answer('このチャットの回答の出典は？'))
        self.assertIn('やり直しません', await self.answer('このチャットで再生成するとWeb検索もやり直しますか？'))

    async def test_chat_files_are_evidence_not_help_queries(self):
        msg = {'role': 'user', 'content': '送信ボタンが動かない原因は？'}
        files = [{'name': '復旧キー.txt'}]
        for form, meta in (
            ({'messages': [msg], 'files': files}, {}),
            ({}, {'user_message': {**msg, 'files': files}}),
            ({'messages': [msg]}, {'files': files}),
        ):
            self.assertEqual(await guide.chat_guide(self.user, form, meta), ('', ''))
        for encrypted in (True, False):
            self.user.encrypted_storage = encrypted
            msg['content'] = '添付ボタンはどこですか？'
            answer, ref = await guide.chat_guide(self.user, {'messages': [msg], 'files': files}, {})
            self.assertIn('【操作ガイド】添付ファイル', answer)
            self.assertFalse(ref)
