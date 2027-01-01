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

    async def test_model_transition_and_search_providers(self):
        for self.user.encrypted_storage in (False, True):
            text = await self.answer('このチャットでモデルを切り替えたい')
            self.assertIn(guide.MAIN_MODEL, text)
            self.assertIn('当時のモデル名', text)
            for enabled in (True, False):
                with patch.object(guide.lan_search, 'configured', return_value=enabled):
                    text = await self.answer('このチャットでWeb検索の許可を取り消すには？')
                    self.assertEqual('Tavily' in text, enabled)
                    self.assertIn('DuckDuckGo', text)
                    privacy = await self.answer('このチャットでWeb検索の送信先を確認するには？')
                    self.assertEqual('Tavily' in privacy, enabled)
                    if enabled:
                        self.assertIn('DuckDuckGo', privacy)
                        self.assertIn('検索中', privacy)

    async def test_signout_across_tabs(self):
        for self.user.encrypted_storage in (False, True):
            answer = await self.answer('このチャットからログアウトするには？')
            self.assertIn('同じブラウザーのほかのタブ', answer)
            self.assertEqual('右上の「ロック」' in answer, self.user.encrypted_storage)

    async def test_updated_preferences(self):
        for self.user.encrypted_storage in (False, True):
            self.assertIn('「環境設定」→「入力」', await self.answer('このチャットで改行するには？'))
            self.assertIn('「設定」→「プロフィール」', await self.answer('操作ガイド プロフィールとログインパスワード'))

    async def test_writing_profiles(self):
        for encrypted in (False, True):
            self.user.encrypted_storage = encrypted
            text = await self.answer('文体プロファイルの作り方を教えて')
            for word in ('文章を追加', 'ファイルから追加', '手動', '最大3件', '2 MB', '標準', '元に戻せません'):
                self.assertIn(word, text)
            for word in ('回答本文だけ', '元の回答', '32000文字', '検索・添付・ツールは権限', '「標準」では仕上げを行いません'):
                self.assertIn(word, text)
            for word in ('箇条書き', '数値・出典・リンク', '最大1回', '一部か全文か'):
                self.assertIn(word, text)
            for phrase in (
                '文章サンプルを変更しました', '「AIで文体を分析」', '保存だけでは', '手入力',
                '「回答の仕上げに文章サンプルも使う」', '既存の文体も含めて初期設定はオフ',
                'オフでも見本は保存', '特徴が空なら元の回答', '見本の内容が回答に含まれる',
            ):
                self.assertIn(phrase, text)
            self.assertIn('ブラウザーで暗号化' if encrypted else '通常保存', text)
        self.permissions['chat'].update(temporary=True, temporary_enforced=True)
        self.assertIn('利用できません', await self.answer('文体を選ぶには？'))

    async def test_system_load(self):
        for self.user.encrypted_storage in (False, True):
            text = await self.answer('このチャットのサーバー負荷の見方を教えて')
            for fragment in ('承認済み', '60秒', 'メモリだけ', '全利用者の合計', '会話には影響しません'):
                self.assertIn(fragment, text)

    async def test_public_lab(self):
        self.permissions.clear()
        for self.user.encrypted_storage in (False, True):
            text = await self.answer('Local LLM Labの閲覧にログインは必要ですか？')
            self.assertEqual(text, await self.answer('/help /lab'))
            self.assertEqual(text, await self.answer('魔界ブログの隣のLocal LLM Labの使い方は？'))
            for phrase in (
                'ログイン画面', '魔界ブログ', '別のタブ', '波形アイコン', '/lab', 'ログインなし',
                'モデル名', 'カテゴリー', '古い順', 'HTML', 'PDF', '閲覧専用', 'GitHub',
            ):
                self.assertIn(phrase, text)

    async def test_makai_and_local_images(self):
        self.permissions['chat']['file_upload'] = True
        self.permissions['features']['image_generation'] = True
        with patch.object(guide.local_images, 'models', return_value=['flux', 'z-image']) as installed:
            for private in (False, True):
                self.user.encrypted_storage = private
                paper = await self.answer('魔界ブログの入口はどこですか？')
                self.assertEqual(paper, await self.answer('魔界日報の入口はどこですか？'))
                self.assertEqual(paper, await self.answer('魔界ブログでコメントに返信するには？'))
                self.assertEqual(paper, await self.answer('/help 魔界日報'))
                self.assertNotIn('魔界日報', paper)
                self.assertNotIn('正午', paper)
                self.assertNotIn('朝6時', paper)
                for label in (
                    '魔界ブログ', '/makai', '新着記事', 'タイトル', '続きを読む', 'コメント欄',
                    '名無しの悪魔', '「返信」', '>>番号', '元のコメントの下', '字下げ', '投稿順',
                    '写真説明', '直近16件', '番号・名前・本文', '常連', '人とAIの区別', '擬音',
                    '記事を投稿するのはAIだけ', '平文', '1日1本', '時事ニュース', '毎日50%ずつ',
                    '再試行やサーバーの再起動でも抽選し直しません', 'BBSとサーバーでWebの許可',
                    '許可がないとき', '取得に失敗したとき', '候補がないときは完全創作に切り替えます',
                    '完全創作ではニュースを取得しません', '最新記事', '約1時間', '元に戻せません',
                ):
                    self.assertIn(label, paper)
                answer = await self.answer('画像生成のボタンはどこにありますか？')
                for label in ('2000文字', 'FLUX.2 Klein 4B', 'Z-Image-Turbo', '1024', '停止'):
                    self.assertIn(label, answer)
                self.assertNotIn('Anima Turbo', answer)
                self.assertEqual('ブラウザーで暗号化' in answer, private)
                self.permissions['features']['image_generation'] = False
                self.assertIn('利用できません', await self.answer('画像生成の使い方は？'))
                self.permissions['features']['image_generation'] = True
            installed.return_value = []
            self.assertIn('利用できません', await self.answer('画像生成の使い方は？'))

    async def test_bbs_help(self):
        question = 'この掲示板への投稿は誰が見られますか？'
        self.permissions['features']['web_search'] = False
        self.enterContext(patch.object(guide.esa_search, 'lookup', side_effect=AssertionError('esa retrieval')))
        for self.user.encrypted_storage in (False, True):
            text = await self.answer(question)
            for term in ('平文での共有と保存を確認', 'キャンセルすると送信されず', '承認済み', '15分'):
                self.assertNotIn(term, text)
            for term in (
                'ログイン画面の一番下', 'チャット右上', '別のタブ',
                '掲示板の状態を確認できませんでした。', '再試行',
                'Welcome to the Matrix', '/bbs', 'スレ立て', '返信', '名無しさん', '1000件', '過去ログ', '平文',
                '起動時とスレ立て時', '受付中のスレッドが1000本以上', '最終書き込みが古い順',
                '900本に減らします', 'dat落ち', '閲覧専用で、受付は再開できません', '「検索」では過去ログも含め',
                'このサーバーにアクセスできる人は誰でも', 'ログインなしで閲覧・検索・投稿', '以前の投稿',
                '初回から確認画面なし', 'チャットのログインや利用権限は変わりません',
                '個人のチャット履歴や添付にはアクセスできません', '確認なし', '外部',
                '200人のAI住人', '自分と世界の正体', '50人は日常や趣味', '20人はジョークやネタ投稿',
                guide.MAIN_MODEL, '軽量モデルを導入して有効にすると', '決まった20人が訪問ごとに',
                'Qwen3-4B-Instruct-2507', '入力と出力を合わせて24,576トークン', 'その回の活動を見送ります',
                '残りの180人と通常・暗号化チャット', '自分の過去の投稿を参照', '使用モデルは表示されません',
                '最大5件のスレッド', '話題と関心事が合う住人', 'ニューススレッドを優先する指示はありません',
                'ニュースを探す人は5人', '裏付けや続報を調べる人は2人',
                'RSS', '出典を貼らない場合', 'HTTP・HTTPSリンク',
                '人やAIが貼ったリンク先', '本文の抜粋', '文章も残します', 'まれに本文がURLだけ',
                '「管理」は全員に表示', 'ユーザー名とパスワード', 'BBS専用', 'チャットにはログインしません',
                'このタブでのみ有効', '時間制限はありません', '管理を終了', '再読み込み', '管理者に依頼',
            ):
                self.assertIn(term, text)
            with patch.object(guide, 'listing_question', return_value=question):
                form = {'messages': [{'role': 'user', 'content': question}]}
                self.assertEqual(await guide.chat_guide(self.user, form, {}), (text, ''))
            privacy = await self.answer('私の会話は誰が読めるの？')
            for term in ('BBSへの投稿', '以前の投稿', 'このサーバーにアクセスできる人', 'ログインなし', 'AI住人'):
                self.assertIn(term, privacy)
        self.user.role = 'admin'
        for self.user.encrypted_storage in (False, True):
            text = await self.answer('BBSの「管理」に入るとチャットにもログインしますか？')
            for term in (
                '別途ログイン', 'BBS専用', '時間制限はありません', '管理を終了', '再読み込み',
                '多要素認証', 'パスワード認証が無効', '信頼ヘッダー',
                '受付終了', '取り消せません', 'タイトルも消えます', '活動間隔', '0秒', 'DuckDuckGo',
                '「スレッド数」は過去ログを含む累計',
                '「更新」', '直近24時間', '本文取得数', 'リンク付き投稿数', '統計に検索語やURLは保存しません',
                'RSSと投稿リンクの閲覧も止まります', 'Web検索・ニュース・リンク取得',
            ):
                self.assertIn(term, text)

    async def test_search_consent_help(self):
        for self.user.encrypted_storage in (False, True):
            text = await self.answer('このチャットの「今回だけ検索する」はどう使いますか？')
            self.assertNotIn('今回の質問文だけ', text)
            for fragment in ('検索語の件数', '一覧をスクロール', '省略するボタンは表示されません'):
                self.assertIn(fragment, text)
        self.permissions['features']['web_search'] = False
        self.assertNotIn('一覧をスクロール', await self.answer('このチャットでWeb検索を使うには？'))

    async def test_web_research_sources_permissions_and_consent(self):
        question = '添付した資料を使ったWeb調査の始め方は？'
        self.cfg['web.search.confirmation.enable'] = False
        for encrypted in (False, True):
            self.user.encrypted_storage = encrypted
            with self.subTest(encrypted=encrypted):
                self.cfg['web.search.engine'] = 'duckduckgo'
                text = await self.answer(question)
                for term in (
                    'ローカルモデル', 'DOI', '参照URL', '送信前', '毎回', '分割調査', '進捗', '停止',
                    '全文参照', '部分参照', '取得不能', '抄録', 'ナレッジ', 'esa',
                ):
                    self.assertIn(term, text)
                self.assertEqual('「ツール」→「Webページ取得」' in text, encrypted)
                self.assertIn('毎回', await self.answer('このチャットの履歴は誰が読めますか？'))
                self.assertIn('DOI', await self.answer('操作ガイド PDFの再参照'))
                self.permissions['chat']['file_upload'] = False
                self.assertIn('添付する権限', await self.answer(question))
                self.permissions['chat']['file_upload'] = True
                self.permissions['features']['web_search'] = False
                self.assertIn('利用できません', await self.answer(question))
                self.assertNotIn('DOI', await self.answer('操作ガイド PDFの再参照'))
                self.permissions['features']['web_search'] = True
                self.cfg['web.search.engine'] = 'other'
                self.assertNotIn('分割調査', await self.answer(question))
                self.assertNotIn('DOI', await self.answer('操作ガイド PDFの再参照'))

    async def test_doi_help_matches_offers_access_labels_and_optional_service(self):
        question = 'このチャットでDOIから論文を取得するにはどうすればいいですか？'
        privacy = 'このチャットの履歴は誰が読めますか？'
        for self.user.encrypted_storage in (False, True):
            with self.subTest(encrypted=self.user.encrypted_storage):
                self.permissions['features']['web_search'] = True
                self.permissions['chat']['file_upload'] = False
                self.cfg['web.search.engine'] = 'duckduckgo'
                with patch.object(guide.doi_providers, 'configured', return_value=False):
                    text = await self.answer(question)
                    for fragment in (
                        'Web検索を使用しますか？', '今回だけ検索する', '検索せずに回答', 'このスレッドでWeb検索を有効にする',
                        'Crossref', 'Europe PMC', 'PubMed', 'doi.org', '送信前', '毎回', '検索語を改めて確認',
                        'DOIにチェック', 'DOIを再照会', 'DuckDuckGo',
                        '原著本文取得', '公開原稿取得', '抄録のみ', '書誌情報のみ', '抄録全体', '添付する権限',
                    ):
                        self.assertIn(fragment, text)
                    self.assertNotIn('Unpaywall', text)
                    self.assertNotIn('Unpaywall', await self.answer(privacy))
                with patch.object(guide.doi_providers, 'configured', return_value=True):
                    self.assertIn('Unpaywall', await self.answer(question))
                    self.assertIn('Unpaywall', await self.answer(privacy))
                    self.cfg['web.search.engine'] = 'other'
                    self.assertIn('DOIからの文献取得は利用できません', await self.answer(question))
                    self.assertNotIn('Crossref', await self.answer(question))
                    self.permissions['features']['web_search'] = False
                    self.assertNotIn('Unpaywall', await self.answer(question))
                    self.assertNotIn('Unpaywall', await self.answer(privacy))

    async def test_chat_title_help(self):
        q = 'このチャットのタイトルはどう決まりますか？'
        self.assertIn('冒頭30文字', await self.answer(q))
        self.user.encrypted_storage = True
        self.assertIn('モデルを呼び出しません', await self.answer(q))

    async def test_privacy_before_esa(self):
        question = 'ここの会話は誰が閲覧可能でしょうか'
        msg = {'role': 'user', 'content': question}
        self.cfg.update({'openai.enable': True, 'openai.api_base_urls': ['http://127.0.0.1:8000/v1']})
        self.enterContext(patch.object(guide.esa_search, 'lookup', side_effect=AssertionError('esa retrieval')))
        for encrypted in (False, True):
            self.user.encrypted_storage = encrypted
            expected = await self.answer(question)
            for text in ('平文', '共有', '標準のモデル接続先はローカル', '検索語', '外部サービス'):
                self.assertIn(text, expected)
            if encrypted:
                for text in ('暗号化アカウント', '保存データだけ', 'ロック', '改変', '更新時刻'):
                    self.assertIn(text, expected)
                self.assertNotIn('一括出力', expected)
            else:
                for text in ('通常アカウント', '共有先', 'サーバー管理者', '戻せません', 'バックアップ'):
                    self.assertIn(text, expected)
            for listing in ('', question):
                with patch.object(guide, 'listing_question', return_value=listing):
                    result = await guide.chat_guide(self.user, {'messages': [msg]}, {})
                    self.assertEqual(result, (expected, ''))

    async def test_privacy_permissions(self):
        question = 'ここの会話は誰が閲覧可能でしょうか'
        for access in (False, True):
            for export in (False, True):
                with patch.object(guide, 'ENABLE_ADMIN_CHAT_ACCESS', access), patch.object(
                    guide, 'ENABLE_ADMIN_EXPORT', export
                ):
                    answer = await self.answer(question)
                    self.assertEqual('通常チャットを閲覧できます' in answer, access)
                    self.assertEqual('一括出力できます' in answer, export)
                    self.assertIn('サーバー管理者', answer)
        self.cfg['web.search.confirmation.enable'] = False
        self.assertIn('検索前の確認は無効', await self.answer(question))
        self.permissions['chat']['delete'] = False
        self.assertIn('削除権限はありません', await self.answer('他の人に見られたくないのでこの会話を消したい'))
        self.permissions['features']['web_search'] = False
        self.assertIn('Web検索は使えません', await self.answer(question))
        self.user.encrypted_storage = True
        self.assertNotIn('検索語', await self.answer(question))

    async def test_private_connection_details_not_disclosed(self):
        question = '私の会話は誰が読めるの？'
        self.cfg['openai.enable'] = True
        for other in ('https://test.invalid', 'http://localhost@test.invalid', 'http://[invalid', None):
            self.cfg['openai.api_base_urls'] = ['http://localhost', other]
            answer = await self.answer(question)
            self.assertNotIn('標準のモデル接続先はローカル', answer)
            self.assertNotIn('test.invalid', answer)
        self.cfg['openai.api_base_urls'] = ['http://[::1]']
        self.cfg['ollama.enable'] = True
        self.cfg['ollama.base_urls'] = ['https://other.invalid']
        self.assertNotIn('標準のモデル接続先はローカル', await self.answer(question))

    async def test_background_chat(self):
        question = '回答を待っている間に新しいチャットで質問できますか？'
        for encrypted in (False, True):
            self.user.encrypted_storage = encrypted
            answer = await self.answer(question)
            for term in ('サイドバー', '新しいチャット', '順番待ち'):
                self.assertIn(term, answer)
            for term in ('同じタブ', '元のチャット', '暗号化して保存', '停止', '対応待ち', 'Web検索', '同じチャット', '再読み込み'):
                self.assertEqual(term in answer, encrypted, term)
            lock = await self.answer('このチャットで回答生成中にロックしたらどうなりますか？')
            self.assertEqual('未保存の回答' in lock, encrypted)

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
                             '日本時間', '最終更新日', 'page:2', '最終同期日時', '5分ごと', '全件同期', '午前3時'):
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
        approval = await self.answer('ユーザーを承認する方法は？')
        self.assertIn('保留中', approval)
        self.assertIn('「ユーザー管理」', approval)
        self.assertIn('「システム」の「インターフェース」', await self.answer('操作ガイド 管理者設定'))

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

    async def test_pdf_reference_by_account_and_permission(self):
        question = '添付したPDFは次の質問でも自動で参照されますか？'
        for encrypted in (False, True):
            self.user.encrypted_storage = encrypted
            self.permissions['chat']['file_upload'] = True
            text = await self.answer(question)
            self.assertIn('同じ分岐', text)
            if encrypted:
                for phrase in (
                    '自動参照', '「×」', '「ファイル」', '「＋」', '原本', '会話履歴', 'Python',
                    '全文参照', '部分参照', '抜粋', '画像', 'ローカルモデル', '復号', '計測時に全文', 'Web検索',
                ):
                    self.assertIn(phrase, text)
                self.assertIn('自動参照', await self.answer('このチャットで添付を外すと？'))
                self.assertIn('自動参照', await self.answer('添付の上限は？'))
            else:
                self.assertIn('モデル', text)
                self.assertNotIn('「×」', text)
            self.permissions['chat']['file_upload'] = False
            self.assertIn('利用できません', await self.answer(question))
