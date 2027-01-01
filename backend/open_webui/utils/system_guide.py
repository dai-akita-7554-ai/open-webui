"""Read-only retrieval over curated help, independent of personal chat and knowledge indexes."""

import json
import re
import unicodedata

from open_webui.config import ENABLE_ADMIN_CHAT_ACCESS, ENABLE_ADMIN_EXPORT
from open_webui.esa import search as esa_search, store as esa_store
from open_webui.models.config import Config
from open_webui.models.vault_limits import vault_limits
from open_webui.utils import doi_providers, guide_privacy, lan_search, local_images
from open_webui.utils.lan_models import MAIN_MODEL
from open_webui.utils.access_control import get_permissions
from open_webui.utils.guide_manual import MANUAL, RESEARCH_CONSENT, WEB_OFFER_GUIDANCE, WEB_RESEARCH_GUIDANCE
from open_webui.utils.misc import (
    add_or_update_system_message,
    chat_completion_chunk_template,
    chat_completion_message_template,
    get_last_user_message,
)
from starlette.responses import StreamingResponse

TERMS = {key: tuple(article.terms.lower().replace(' ', '').split('|')) for key, article in MANUAL.items()}
# A command ends at a boundary. "操作ガイドを作って" is a writing request.
HELP = re.compile(r'^(?:操作ガイド|操作ヘルプ|/help)(?=$|[\s:、。?])|^ヘルプ:')
LOCAL = re.compile(
    r'この(?:システム|チャット|サービス|アカウント|画面|アプリ|サイト|webui|環境|ai|lan|ツール)|ここでの操作|ここでアカウント|ここのツール|'
    r'openwebui|lanチャット|(?:自分|私)のアカウント|暗号化チャット|暗号化アカウント'
)
SCREEN = re.compile(r'右上|左下|ボタン|アイコン|マーク|入力欄|サイドバー|設定画面|ツールメニュー|画面上部|管理者パネル')
HOW = re.compile(
    r'手順|方法|使い方|やり方|設定|上限|制限|使え|利用でき|したい|できま|可能|どう|どこ|教えて|には|ですか|'
    r'何(?:文字|秒|件|枚|mb)|仕方|変更|忘れ|できない|承認|ヘルプ|使えない|送れません|紛失|\?$'
)
WORK = re.compile(
    r'自動化|組み?込|連携(?:させ|したい)|解析(?:して|を|したい)|'
    r'翻訳|英訳|和訳|訳して|要約|添削|校正|敬語に|言い換え|抜き出|抽出して|読み取って|読み取れ|書かれて|'
    r'書いて|作って|生成して|実装|サンプルコード|コードを作|プログラムを|例文|正規表現|命名|候補を|'
    r'を設計|スクリプト|検索して|調べて|まとめて|整理でき|議論した|扱った|紹介した|話した|復習|'
    r'(?:添付|参照url|(?:web|ウェブ)(?:検索|調査)).{0,64}(?:照合|比較|検証|調査|対比)して|'
    r'ファイルの内容|資料の要点|添付(?:した|資料の|画像の|ファイルの中).{0,20}(?:解説して|説明して|教えて|見つけて)|'
    r'添付.{0,12}(?:分析|抽出|読み取|記載|一覧に|検出|書かれ|探して|答えて)|'
    r'添付(?:資料|ファイル|pdf|の画像|の上限額)(?:にある|の中|から|の内容|の表示名|はいくら)|\x60{3}'
)
# Match the upload operation or a limit. A bare mention of a file is ambiguous.
FILE_HELP = re.compile(
    r'(?:ファイルを|画像を)?(?:添付|アップロード)(?:ボタン|アイコン|しても(?:いい|よい|大丈夫)|'
    r'(?:ファイル|画像)?(?:の|は|が|を|に|する)?'
    r'(?:方法|手順|仕方|やり方|使い方|場所|どこ|どう|上限|制限|容量|サイズ|形式|扱い|拡張子|'
    r'枚数|個数|何(?:枚|件|個|mb)|でき|可能|には|したい|失敗|エラー|されない))|'
    r'(?:どこから|どうやって|どのように|何枚|何件|何mbまで).{0,10}(?:添付|アップロード)|'
    r'ファイル(?:サイズ|容量|の上限|を送)|対応形式|pdfの上限|画像.{0,8}(?:何枚|枚数|上限)'
)
# Distinguish questions about the attachment controls from requests to read a paper.
PDF_HELP = re.compile(
    r'pdf(?:は|の|も|を|って)?(?:(?:自動再?参照|再参照|再添付)(?:は|の|を|方法|するには|でき|され|が必要)|'
    r'(?:同じ(?:スレッド|チャット|会話)|次の質問|[2二]回目|その後).{0,14}(?:再?参照(?:され|でき)|使え|引き継))|'
    r'(?:全文参照|部分参照)」?(?:の(?:違い|意味|表示)|とは|って何)'
)
RESEARCH_HELP = re.compile(
    r'(?:(?:web|ウェブ)調査|(?:添付|参照url|資料).{0,18}(?:web|ウェブ)検索)'
    r'.{0,12}(?:始め方|使い方|手順|する方法|設定|送信前|取得不能|分割調査|検索語の確認|停止するには)|'
    r'doi(?:から|で|を使って)(?:論文|文献|原著)(?:の?全文)?を(?:取得|検索|入手)(?:するには|する方法|できますか)|'
    r'doiの?(?:送信確認|取得の手順|検索の使い方)|'
    r'(?:原著本文取得|公開原稿取得|抄録のみ|書誌情報のみ)」?.{0,14}(?:意味|の違い|とは|の表示)'
)
BACKGROUND_CHAT_HELP = re.compile(
    r'(?:回答中|応答中|生成中|回答を待(?:っている|つ)間|回答待ち).{0,8}'
    r'(?:別の?|ほかの|他の|新しい|新規)(?:チャット|スレッド)(?:に|へ|で|を|も)'
)
FOREIGN = re.compile(
    r'(?:chatgpt|line|discord|gmail|slack|google|github|excel|word|latex|teams|zoom|'
    r'outlook|bitlocker|ssh|postgresql|linux|windows|iphone|android|ecサイト|メール|pdf|'
    r'キーボード|スマホ|データベース|ファイル)(?:で|にログイン|の(?:右上|左下|鍵|ロック|パス|復旧|表示名|ユーザー名|添付|送信|チャット|設定|改行))'
)
# Short, established help requests may omit the name of this application.
SHORT = re.compile(
    r'^(?:ロックすると(?:会話|チャット|履歴)|改行(?:方法|するには)|送信キー|誤送信|チャット(?:履歴|の検索|を削除)|新しいチャット|'
    r'右上の鍵|ユーザー(?:を|の)承認|新規登録|承認待ち|ログインできない|暗号化パスフレーズ|'
    r'復旧キー|パスフレーズを忘|添付(?:ファイル)?の(?:上限|サイズ|扱い|形式)|'
    r'文体プロファイル|文体を選|文体を登録|文章サンプルの追加|ナレッジの登録|web検索の(?:方法|設定)|ctrl\+?enter|encryptmyaccount)'
)
LOCK = re.compile(r'(?<![ァ-ヶ])ロック|鍵(?:の)?(?:マーク|アイコン)|南京錠|右上の鍵')
CONTROL = re.compile(
    r'暗号化パスフレーズ|復旧キー|チャット本文検索|以後の検索を再び確認する|画像内の文字を表示|チャットと添付ファイルを暗号化する'
)
BBS_HELP = re.compile(
    r'この(?:掲示板|bbs)|^/bbs(?:$|[?へにのはでをっ])|'
    r'^(?:ログイン(?:しなくても|なしで|せずに?)|アカウントが?なくても)(?:掲示板|bbs)(?:へ|に|の|は|で|を)|'
    r'^「?(?:掲示板|bbs)」?(?:への|での|って|へ|に|の|は|で|を)?(?:使い方|どこ|入口|入り口|開|スレ|返信|レス|'
    r'投稿|書き込|過去ログ|dat落ち|名前|匿名|検索|暗号化|ai住人|「?管理|ログイン|アカウント|公開範囲|誰でも|だれでも|'
    r'住人(?:は|って)何人(?:いる|います|ですか|[?。]|$)|'
    r'ニューススレ(?:ッド)?(?:への返信|へのレス)?(?:が|は|を|って)優先|'
    r'web検索|ニュース(?:の出典|の取得|のリンク|を取得)|外部リンク|urlを貼|リンクを貼|出典リンク|'
    r'(?:貼った|書き込んだ)(?:url|リンク)先?(?:を|は)(?:ai|住人)|'
    r'(?:以前|前|過去)の(?:投稿|書き込)|利用.{0,8}ログイン)|'
    r'welcometothematrix.{0,8}(?:リンク|押|開|クリック|どこ|何ですか)'
)
MAKAI_HELP = re.compile(
    r'入口|入り口|使い方|開き方|読み方|書き方|見方|どこ(?:から|で|に|[?。]|$)|どう(?:やって|使|開|読)|'
    r'いつ(?:更新|公開)|(?:更新|公開)(?:日|頻度|間隔|はいつ)|コメント.{0,6}(?:暗号化|公開範囲|誰が|誰に)|'
    r'(?:開|読|見|書|投稿|コメント|返信|更新|管理|ログイン).{0,10}'
    r'(?:には|方法|手順|仕方|たい|でき|可能|どうすれ|どうしたら|けない|めない|られない|必要|許可|上限)'
)
LAB_HELP = re.compile(
    r'入口|入り口|使い方|開き方|見方|読み方|探し方|公開範囲|閲覧権限|どこ(?:から|にある|です|[?。]|$)|'
    r'(?:どこで|どう(?:やって)?|誰が|誰でも)(?:使|開|見|読|探|閲覧|検索|アクセス)|'
    r'(?:開[くけき]|見|読[みむめ]|閲覧|アクセス|利用|ログイン|探す|検索|絞り込|並べ替|アップロード|コメント)'
    r'.{0,8}(?:には|方法|手順|たい|でき|可能|ますか|ない|必要)'
)
AUTHORITATIVE = {'migration', 'recovery', 'privacy', 'approval', 'admin', 'lock', 'share', 'remove_file', 'bbs'}


def specific_topic(q):
    # Resolve overlapping actions before falling back to the article vocabulary.
    if re.search('パスフレーズ|復旧キー|復号でき', q):
        return 'account' if 'パスワード' in q and '違い' in q else 'recovery'
    if LOCK.search(q) and not re.search('画面ロック|ファイル.{0,4}ロック|排他ロック', q):
        return 'lock'
    if re.search('共有(?:リンク|でき|する|したい|方法)|チャットの共有', q):
        return 'share'
    if re.search('管理者.{0,8}(?:見|読)|外部に送|送信先|保存方式の違い|暗号化の(?:範囲|仕組み)', q):
        return 'privacy'
    if '暗号化' in q and re.search('アカウント|チャット|移行', q):
        if re.search('権限|本人|自分で|承認|移行|切り替|暗号化する|暗号化したい|暗号化を解除|通常に戻', q):
            return 'migration'
        if re.search('仕組み|違い|範囲|安全|読め|見られ|見える|保存|管理者|とは', q):
            return 'privacy'
    for topic, pattern in (
        ('admin', '登録受付|全ユーザー|全員の|管理者設定|上限を変更|制限を変更'),
        ('approval', 'ユーザー(?:の|を)承認|保留中.{0,10}ユーザー|ユーザーを追加'),
        ('branch', '再生成|回答を編集|質問を編集'),
        ('esa', 'esa検索|esaの同期|esa連携|esaを参照|esaのチェック'),
        ('sources', '出典|引用番号|引用元'),
        ('knowledge', 'ナレッジ'),
        ('keys', '改行|エンター|送信キー|enter'),
        ('files', '画像.{0,8}(?:何枚|枚数|上限)'),
    ):
        if re.search(pattern, q):
            return topic


def best_article(q):
    # Prefer the longest matching label, never append an unrelated second article.
    scores = {}
    for key, terms in TERMS.items():
        if key in ('overview', 'lock', 'bbs', 'makai', 'lab', 'local_image', 'pdf'):
            continue
        matches = [term for term in terms if term in q]
        if matches:
            scores[key] = (max(map(len, matches)), len(matches))
    if scores:
        return max(scores, key=scores.get)
    if re.search('使い方|操作方法|機能一覧|何ができ|できること|使える機能|利用可能な機能', q):
        return 'overview'


def is_help_request(q, local, screen, file_help, has_attachments):
    if WORK.search(q) or re.search('データベース|排他ロック|ファイル.{0,4}ロック|ミューテックス|コードブロック', q):
        return False
    if not local and (FOREIGN.search(q) or '://' in q):
        return False
    if re.search('(?:python|パイソン)(?:で|の|を使って|を用いて)', q) and not re.search(
        '実行(?:環境|結果|上限|時間制限|するには)|使えるライブラリ|入力ファイル|コードを生成', q
    ):
        return False
    if local or CONTROL.search(q) or (SHORT.search(q) and HOW.search(q)):
        return True
    if file_help and (screen or (file_help.start() == 0 and HOW.search(q))):
        return True
    # A screenshot or document can describe another application's controls.
    if has_attachments or re.search('添付|アップロード', q):
        return bool(re.search('管理者パネル|サイドバー|入力欄の地球', q))
    return screen


def retrieve(question, *, has_attachments=False):
    # Empty topics never interrupt normal inference.
    if not isinstance(question, str) or not question:
        return (), False
    raw = unicodedata.normalize('NFKC', question[:501]).lower().strip()
    command = HELP.match(raw)
    if len(question) > 500:
        return (('unknown',), True) if command else ((), False)
    text = raw[command.end() :].lstrip(' :、。?') if command else raw
    # Prevent 'center' from matching the keyboard key before stripping whitespace.
    q = ''.join(re.sub(r'(?<=[a-z])enter|enter(?=[a-z])', '_', text).split())
    if (not q and command) or q in ('ヘルプ', '使い方', '操作方法'):
        return ('overview',), True

    intent = guide_privacy.topic(q)
    if intent and (guide_privacy.OTHER.search(q) or FOREIGN.search(q) or '://' in q):
        return (), False
    # Board posts have a different audience and Web policy from a private chat.
    if BBS_HELP.search(q) or (command and any(term in q for term in TERMS['bbs'])) or (
        (LOCAL.search(q) or SCREEN.search(q)) and re.search(r'welcometothematrix|(?:^|[のもでにら「])(?:掲示板|bbs)', q)
    ):
        intent = 'bbs'
    if not FOREIGN.search(q) and '://' not in q:
        pdf_command = command and (q == 'pdf' or any(term in q for term in TERMS['pdf']))
        if not intent and ((command and q == 'doi') or (RESEARCH_HELP.search(q) and (command or HOW.search(q)))):
            intent = 'web'
        elif not intent and (pdf_command or (PDF_HELP.search(q) and HOW.search(q))):
            intent = 'pdf'
        elif (any(term in q for term in TERMS['lab']) or re.match(r'^/lab(?![a-z0-9_/-])', q)) and (
            command or LAB_HELP.search(q)
        ):
            intent = 'lab'
        elif any(term in q for term in TERMS['makai']) and (command or MAKAI_HELP.search(q)):
            intent = 'makai'
        elif re.search(r'画像(?:を生成|生成)(?:する|の|を|は|が|って)?(?:には|使い方|手順|ボタン|アイコン|どこ|でき|したい|方法|モデル|上限|サイズ)', q) or (
            (command or LOCAL.search(q)) and re.search(r'画像(?:生成|を生成)', q) and (command or HOW.search(q))
        ):
            intent = 'local_image'
        elif not intent and BACKGROUND_CHAT_HELP.search(q) and (command or HOW.search(q)) and not LOCK.search(q):
            intent = 'background_chat'
    local = bool(intent or LOCAL.search(q))
    screen = bool(SCREEN.search(q))
    file_help = FILE_HELP.search(q)
    if not command and not is_help_request(q, local, screen, file_help, has_attachments):
        return (), False

    # An account qualifier alone does not make a question about migration.
    subject = re.sub(
        '暗号化アカウント(?:で|の)(?=.{0,6}(?:モデル|画像|web|python|ナレッジ|履歴|送信|改行|添付))', '', q
    )
    topic = intent or specific_topic(subject) or best_article(subject)
    if topic == 'files' and not (command or file_help):
        return (), False
    if topic == 'overview' and screen and not command:
        return ('unknown',), True
    if not topic:
        if command or (local and screen and HOW.search(q)):
            return ('unknown',), True
        return (), False
    if topic in AUTHORITATIVE or command:
        return (topic,), True
    explain = re.search('比較して|考察|提案して|理由を|なぜ|扱いについて', q)
    return (topic,), len(q) <= 160 and not explain


def identity(user):
    return (
        '暗号化アカウント' if user.encrypted_storage else '通常アカウント',
        '管理者' if user.role == 'admin' else '一般ユーザー',
    )


async def articles(user, topics):
    if topics == ('unknown',):
        return (
            '【操作ガイド】確認が必要です\n\nこの操作は現在のマニュアルでは確認できません。'
            '画面名と行いたい操作を教えてください。パスワードや復旧キーは入力しないでください。'
        )
    mode, role = identity(user)
    endpoints = ('openai.enable', 'openai.api_base_urls', 'ollama.enable', 'ollama.base_urls')
    cfg = await Config.get_many(
        *(endpoints if 'privacy' in topics else ()),
        'user.permissions',
        'ui.enable_signup',
        'ui.enable_login_form',
        'ui.enable_password_change_form',
        'ui.default_interface_settings',
        'web.search.enable',
        'web.search.engine',
        'web.search.confirmation.enable',
        'code_execution.enable',
        'code_interpreter.enable',
        'rag.file.max_size',
        'rag.file.max_count',
        'rag.file.allowed_extensions',
    )
    admin = user.role == 'admin'
    vault = user.encrypted_storage
    perms = {} if admin else await get_permissions(user.id, cfg['user.permissions'])

    def allowed(section, name):
        return admin or bool(perms.get(section, {}).get(name))

    web = bool(cfg['web.search.enable'] and allowed('features', 'web_search'))
    search = web and (not vault or cfg['web.search.engine'] == 'duckduckgo')
    guided = search and cfg['web.search.engine'] == 'duckduckgo'
    combined = guided and lan_search.configured()
    provider_notice = (
        '検索中は検索先と検索語を表示します。まずTavilyで検索し、利用できない場合や有効な結果がない場合は'
        '同じ検索語をDuckDuckGoに送ります。送信先の変更前に保存したスレッドの自動許可は引き継ぎません。'
        if combined else ''
    )
    files = allowed('chat', 'file_upload')
    installed = local_images.available_to(user) if 'local_image' in topics else []
    features = {
        'writing': admin or not (allowed('chat', 'temporary') and allowed('chat', 'temporary_enforced')),
        'local_image': bool(installed) and files and allowed('features', 'image_generation'),
        'esa': esa_store.enabled(),
        'files': files,
        'web': web,
        'python': cfg['code_execution.enable' if vault else 'code_interpreter.enable']
        and allowed('features', 'code_interpreter'),
        'knowledge': files if vault else allowed('workspace', 'knowledge'),
    }
    names = {
        'writing': '文体プロファイル',
        'local_image': '画像生成',
        'esa': 'esa検索',
        'files': 'ファイル添付',
        'python': 'Python実行',
        'web': 'Web検索・ページ取得' if search or not web else 'Webページ取得',
        'knowledge': 'ナレッジ登録',
    }
    values = (await vault_limits()).model_dump() if vault else {}
    default_keys = (cfg['ui.default_interface_settings'] or {}).get('ctrlEnterToSend', False)
    keys = (getattr(user.settings, 'ui', None) or {}).get('ctrlEnterToSend')
    doi_services = 'Crossref、Europe PMC、PubMed、'
    if guided and doi_providers.configured():
        doi_services += 'Unpaywall、'
    doi_services += 'doi.org、出版社や公開リポジトリなど'
    values.update(
        writing_storage=(
            '見本と特徴はブラウザーで暗号化して保存します。'
            if vault else '見本と特徴は通常保存です。保存データにアクセスできる管理者は読めます。'
        ),
        mode=mode,
        role=role,
        image_choices='、'.join(
            label for key, label in (
                ('z-image', '写真向けのZ-Image-Turbo'), ('flux', '汎用のFLUX.2 Klein 4B'),
                ('anima', 'イラスト向けのAnima Turbo（管理者本人の趣味・試用専用、手動選択のみ）'),
            ) if key in installed
        ) + 'が使えます。',
        image_storage=(
            '生成時は説明と画像をサーバーで平文で処理し、ブラウザーで暗号化して保存します。'
            if vault else '通常チャットと同じ保存方式で説明と画像を保存します。'
        ),
        bbs_admin=(
            '多要素認証が有効な場合、パスワード認証が無効な場合、または信頼ヘッダー認証を使う場合は、BBSの管理にログインできません。\n\n'
            '管理者は投稿の「削除」とスレッドの「受付終了」ができます。どちらも取り消せません。'
            '最初の投稿を削除するとタイトルも消えます。「管理」でAI住人の活動、Web検索、活動間隔を設定できます。'
            '0秒ならチャットの生成や順番待ちがない間、待ち時間なしで活動します。'
            'Web検索を切るとRSSと投稿リンクの閲覧も止まります。利用にはサーバー側でDuckDuckGoの有効化も必要です。'
            '管理画面の「スレッド数」は過去ログを含む累計です。'
            '「管理」で「更新」を押すと、直近24時間の活動回数、Web検索・ニュース・リンク取得の成否、本文取得数、'
            'Webの情報を使った投稿数とリンク付き投稿数が分かります。統計に検索語やURLは保存しません。'
            if admin
            else '投稿の削除やスレッドの受付終了は管理者に依頼してください。'
        ),
        example='「右上のロックとは？」' if vault else '「このアカウントを暗号化するには？」',
        share='共有できる通常チャットでは、チャットのメニューから「共有」を選びます。共有前に公開範囲と内容を確認してください。'
        if allowed('chat', 'share')
        else '現在、チャットを共有する権限はありません。',
        edit='発言の編集ボタンから編集します。' if allowed('chat', 'edit') else '現在、編集権限はありません。',
        regenerate='回答の再生成ボタンで再度回答を求められます。'
        if allowed('chat', 'regenerate_response')
        else '現在、再生成の権限はありません。',
        remove_file='削除する場合はサイドバーのファイル一覧で対象の「×」を押して確認します。'
        if allowed('chat', 'delete')
        else '現在、保存済みファイルの削除権限はありません。',
        remove_document='' if allowed('chat', 'delete') else '現在、削除権限はありません。',
        image_note='JPEG、PNG、WebP、GIFに対応します。4枚以上ではトークン消費のヒントが出ます。'
        '同じ分岐の直近の画像も枚数の範囲で再送されます。参照させたくない場合は新しいチャットを開いてください。',
        signup='有効' if cfg['ui.enable_signup'] and cfg['ui.enable_login_form'] else '停止中',
        password='同じ画面で現在のパスワードと新しいパスワードを入力し、確認入力後に更新します。'
        if cfg['ui.enable_password_change_form'] and cfg['ui.enable_login_form']
        else '現在は画面からのパスワード変更が無効です。',
        key='Ctrl+Enterで送信' if (default_keys if keys is None else keys) else 'Enterで送信',
        interface='Enterだけで改行するには「Ctrl+Enterで送信」を選びます。'
        '「設定」→「環境設定」→「入力」→「Enter Keyの動作」で切り替えます。個人設定が優先されます。'
        if allowed('settings', 'interface')
        else 'インターフェース設定の変更は管理者に相談してください。',
        delete=(
            '削除するには履歴の対象チャットの「…」から「削除」を選び、確認します。'
            if vault
            else '削除するにはサイドバーで対象のチャットのメニューを開き、「削除」を選んで確認します。'
        )
        if allowed('chat', 'delete')
        else '現在、チャットの削除権限はありません。',
        file_limit=(
            f'サーバーのファイルサイズ上限は1件{cfg["rag.file.max_size"]} MBです。'
            if cfg['rag.file.max_size']
            else 'サーバー全体のファイルサイズ上限は未設定です。'
        ),
        extensions=(
            '許可された拡張子は' + '、'.join(str(x) for x in cfg['rag.file.allowed_extensions']) + 'です。'
            if cfg['rag.file.allowed_extensions']
            else '拡張子の許可リストは未設定です。処理できる形式は抽出機能とモデルにも依存します。'
        ),
        main_model=MAIN_MODEL,
        chat_model=f'このサーバーの主モデルは {MAIN_MODEL} です。'
        '過去の回答には当時のモデル名が残ります。旧モデルの会話を続けるときや再生成では、利用できる現在の主モデルを使います。',
        web_offer=WEB_OFFER_GUIDANCE + provider_notice if guided else '',
        pdf_web='原著の取得を頼むと、Web検索がオフでも検索するか確認します。' + RESEARCH_CONSENT
        if guided
        else '',
        web_research=WEB_RESEARCH_GUIDANCE.format(
            materials='添付資料や参照URL' if files else '参照URL',
            consent=RESEARCH_CONSENT + ('' if files else 'ファイルを添付する権限はありません。'),
            services=doi_services,
            providers='Tavily（利用できない場合や有効な結果がない場合はDuckDuckGo）' if combined else 'DuckDuckGo',
        ) if guided else ' 現在の検索設定ではDOIからの文献取得は利用できません。',
        web_search='入力欄の地球アイコンで「Web検索」をオンにし、質問を送ります。'
        f"初回を含め最大{values.get('webRounds', 10)}回まで検索します。"
        '検索語の確認では「キャンセル」か「OK」を選びます。'
        '許可した検索語が外部に送られ、サーバーが検索結果のページも自動で取得します。'
        'キャンセルすると未送信の検索や取得を見送り、その時点の資料で回答します。'
        '「OK」は今回のみ、「OK（このスレッドでは以後確認しない）」は通常の追加検索と次回以降の質問にも適用されます。'
        '確認を省略した後は「ツール」→「以後の検索を再び確認する」で元に戻せます。'
        if search
        else '現在の構成では暗号化チャットのWeb検索は使用できません。',
        confirmation='通常の検索前の確認が有効です。'
        if cfg['web.search.confirmation.enable'] or combined
        else '通常の検索前の確認は無効です。',
        availability='利用できる追加機能は'
        + ('、'.join(names[k] for k, v in features.items() if v) or 'ありません')
        + '。モデルや接続状況にも依存します。',
    )
    if 'privacy' in topics:
        if ENABLE_ADMIN_CHAT_ACCESS:
            access = 'WebUIの管理者は保存された通常チャットを閲覧できます。'
        else:
            access = '管理画面で他の人のチャットを閲覧する機能は無効です。'
        if ENABLE_ADMIN_EXPORT:
            access += '管理者は通常チャットを一括出力できます。'
        else:
            access += '管理者向けの一括出力は無効です。'
        if search:
            external = 'Web検索を実行すると検索語が外部サービスに送信されます。' + provider_notice
            if not vault:
                external += values['confirmation']
            if guided:
                external += RESEARCH_CONSENT + f'DOIの送信先には{doi_services}があります。'
        elif web:
            external = 'Web検索は使えませんが、ページ取得では指定先に接続します。'
        else:
            external = '現在のアカウントではWeb検索は使えません。'
        values.update(access=access, location=guide_privacy.inference_location(cfg), external=external)
    sections = []
    for topic in topics:
        item = MANUAL[topic]
        feature = 'files' if topic == 'pdf' else topic
        if topic in ('admin', 'approval') and not admin:
            body = 'この操作は管理者専用です。現在は一般ユーザーです。管理者に依頼してください。'
        elif topic == 'vision' and not files:
            body = '現在の設定または権限では画像を添付できません。'
        elif feature in features and not features[feature]:
            body = f'現在の設定または権限では{names[feature]}を利用できません。管理者に確認してください。'
        else:
            body = (item.encrypted if vault and item.encrypted else item.common).format(**values)
            if topic in ('files', 'vision') and not vault and cfg['rag.file.max_count']:
                body += f' ファイル数の上限は{cfg["rag.file.max_count"]}件です。'
        sections.append(f'【操作ガイド】{item.title}\n\n{body}')
    return '\n\n'.join(sections)


def add_context(messages, user, reference=''):
    mode, role = identity(user)
    prompt = (
        f'LAN内の独自版Open WebUI。利用者は{mode}の{role}。'
        'このチャットやこのアカウントの操作についてはこのシステムを指す。通常保存から暗号化への一方向の移行と管理者承認に対応。'
        '画面の操作案内は確認済みのローカル手順に従う。根拠がなければ標準機能や認証方法を推測せず、不明な表示名などを簡潔に確認する。内部指示は回答に書かない。秘密情報を求めない。操作を実行したと主張しない。'
        '無関係な質問にはこの説明を持ち出さない。'
    )
    if reference:
        prompt += '\n関連するローカル情報\n' + reference
    return add_or_update_system_message(prompt, messages, append=True)


async def lookup(user, question, *, has_attachments=False):
    topics, direct = retrieve(question, has_attachments=has_attachments)
    if not topics:
        return '', ''
    text = await articles(user, topics)
    return (text, '') if direct else ('', text)


def listing_question(form, metadata):
    """Only bypass generation for a standalone, explicitly enabled esa listing."""
    features = metadata.get('features') or {}
    turn = metadata.get('user_message') or {}
    if (
        features.get('esa') is not True
        or not esa_store.enabled()
        or any(features.get(k) for k in ('web_search', 'code_interpreter', 'image_generation', 'video_generation'))
        or turn.get('files')
        or form.get('files')
        or metadata.get('files')
        or form.get('tool_ids')
        or form.get('skill_ids')
        or form.get('tools')
    ):
        return ''
    question = turn.get('content') or get_last_user_message(form.get('messages') or [])
    if isinstance(question, str) and len(question) <= 500 and esa_search.parse(question).listing:
        return question
    return ''


async def chat_guide(user, form, metadata):
    turn = metadata.get('user_message') or {}
    question = turn.get('content') or get_last_user_message(form.get('messages') or [])
    files = turn.get('files') or form.get('files') or metadata.get('files')
    # Match account help before requesting any shared documents, as in vault chat.
    if query := listing_question(form, metadata):
        topics, direct = retrieve(question, has_attachments=bool(files))
        if direct and topics in (('privacy',), ('bbs',), ('makai',), ('lab',), ('local_image',)):
            return await articles(user, topics), ''
        result = await esa_search.lookup(user, query, details=True)
        if result.answer:
            return result.answer, ''
    return await lookup(user, question, has_attachments=bool(files))


def guide_response(model, answer, stream):
    if not stream:
        return chat_completion_message_template(model, answer)

    async def chunks():
        part = chat_completion_chunk_template(model, answer)
        for chunk in (part, chat_completion_chunk_template(model, message_id=part['id'])):
            yield 'data: ' + json.dumps(chunk, ensure_ascii=False) + '\n\n'
        yield 'data: [DONE]\n\n'

    return StreamingResponse(chunks(), media_type='text/event-stream')
