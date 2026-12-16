"""Read-only retrieval over curated help, independent of personal chat and knowledge indexes."""

import json
import re
import unicodedata

from open_webui.models.config import Config
from open_webui.models.vault_limits import vault_limits
from open_webui.utils.access_control import get_permissions
from open_webui.utils.guide_manual import MANUAL
from open_webui.utils.misc import (
    add_or_update_system_message,
    chat_completion_chunk_template,
    chat_completion_message_template,
    get_last_user_message,
)
from starlette.responses import StreamingResponse

TERMS = {key: tuple(article.terms.lower().replace(' ', '').split('|')) for key, article in MANUAL.items()}
LOCAL = re.compile(
    r'この(?:システム|チャット|サービス|アカウント|画面|アプリ|サイト|webui|環境|ai)|ここでの操作|openwebui|lanチャット|自分のアカウント|私のアカウント|このlan|このツール'
)
HOW = re.compile(
    r'手順|方法|使い方|やり方|設定|上限|制限|使え|利用でき|したい|できま|可能|どう|どこ|教えて|には|ですか|何(?:文字|秒|件|mb)|仕方|\?$'
)
OTHER = re.compile(
    r'https?://|\x60{3}|chatgpt|lineの|discord|gmail|windows|iphone|android|slack|google|github|excelの|翻訳|英訳|要約|和訳|訳して|のコードを書|を実装|プログラムを|検索して|調べて'
)
CLEAR = re.compile(
    r'暗号化アカウント|アカウントを暗号化|通常アカウント|復旧キー|管理者パネル|チャットの検索|チャット履歴|送信キー|誤送信|新規登録|ユーザーの承認|承認待ち|ユーザー名|表示名|ctrl\+?enter|encryptmyaccount|暗号化の手順|暗号化の範囲|添付.{0,8}(上限|サイズ|方法)|パスワード.{0,5}(変更|何文字|忘)|改行方法|改行するには|チャット.{0,5}(削除|検索)|ナレッジ.{0,6}(登録|検索)|web検索.{0,6}(使い方|設定)|python.{0,6}(実行時間|実行上限)'
)
HELP = re.compile(r'^(?:操作ガイド|操作ヘルプ|ヘルプ:|/help\b)')


def retrieve(question):
    """Return up to two ranked articles and whether a direct answer is appropriate."""
    if not isinstance(question, str) or not question or len(question) > 500:
        return (), False
    raw = unicodedata.normalize('NFKC', question).lower().strip()
    explicit = HELP.match(raw)
    q = ''.join(raw[explicit.end() if explicit else 0 :].split())
    if not explicit and (
        OTHER.search(q)
        or re.search(
            r'実装|サンプルコード|コードを書|sql文|生成して|考えて|コードを生成|コードを作|プログラムを書|例文|のサンプル|正規表現|命名|ランダムに生成|候補を|の実装|を設計|スクリプト|を作って|を書いて',
            q,
        )
    ):
        return (), False
    local = bool(explicit or LOCAL.search(q))
    if q in ('ヘルプ', '使い方', '操作方法') or (explicit and not q):
        return ('overview',), True
    if re.search('暗号化アカウントで|暗号化アカウントの', q) and re.search(
        'python|ナレッジ|web検索|添付|送信キー|改行|履歴|検索方法|パスフレーズ|復旧キー', q
    ):
        q = q.replace('暗号化アカウント', '')
        local = True
    if (
        not local
        and not HOW.search(q)
        and not re.search(
            '変更|忘れ|使い方|教え|できない|上限|手順|戻す|承認|暗号化したい|ヘルプ|使えない|ログインできない', q
        )
    ):
        return (), False
    q = expand_intent(q)
    return select_answer(q, rank_articles(q, local), local, bool(explicit))


def expand_intent(q):
    if '暗号化' in q and re.search('アカウント|チャット', q) and re.search('権限|本人|自分で', q):
        return q + '暗号化の手順'
    if '暗号化' in q and ('アカウント' in q or 'チャット' in q or '移行' in q):
        if re.search('移行|変更|切り替|変え|したい|するには|設定する|有効|方法|手順|解除|戻す', q):
            q += '暗号化の手順'
        elif re.search('仕組み|違い|範囲|安全|読め|見られ|見える|保存|管理者|とは', q):
            q += '暗号化の範囲'
    return q


def rank_articles(q, local):
    scores = {}
    for key, terms in TERMS.items():
        hits = [w for w in terms if w in q]
        if not hits or (key == 'overview' and not local):
            continue
        if hits == ['違い'] and not re.search('暗号|保存方式', q):
            continue
        scores[key] = max(map(len, hits)) + len(hits)
    if '暗号化の手順' in q:
        scores['migration'] = 30
    if '暗号化の範囲' in q:
        scores['privacy'] = 31
        scores.pop('migration', None)
    if '承認' in q and ('ユーザー' in q or '管理者' in q) and '承認待ち' not in q:
        scores['approval'] = 32
    if 'admin' in scores and ('変更' in q or '全員' in q):
        scores['admin'] = 33
    if len(scores) > 1:
        scores.pop('overview', None)
    return tuple(sorted(scores, key=scores.get, reverse=True)[:2])


def select_answer(q, topics, local, explicit):
    if (
        re.search('(?:操作|設定|機能|メニュー|使い方|対応|利用方法|どこ|できますか|使えますか)', q)
        and local
        and not topics
    ):
        return ('unknown',), True
    if not topics:
        return (('unknown',), True) if explicit else ((), False)
    clear = bool(
        topics[0] == 'approval'
        or CLEAR.search(q)
        or re.search(
            '承認方法|承認の仕方|サインイン|サインアップ|チャット.*(?:作成|使い方)|共有でき|添付.*(?:でき|使|制限|形式)|パスフレーズ|ナレッジ.*(?:使い方|上限)|web検索.*(?:方法|やり方|上限|確認)|ページ取得|python.*(?:使えるライブラリ|使えますか|実行するには)|enter.*送信|アカウント作成|ログインできない',
            q,
        )
    )
    if topics[0] == 'approval' and not re.search('ユーザー|アカウント|管理者|登録', q) and not local:
        return (), False
    if not local and not clear and (topics[0] in ('python', 'trouble', 'overview') or not HOW.search(q)):
        return (), False
    if 'migration' in topics and topics[0] != 'migration':
        topics = topics[:1]
    if topics[0] == 'overview' and not re.search(
        '使い方|操作方法|機能一覧|何ができ|できること|使える機能|利用可能な機能', q
    ):
        return ('unknown',), True
    # Keep access requirements and irreversible actions verbatim, even for explanations.
    if (local or clear) and set(topics).intersection({'migration', 'recovery', 'privacy', 'approval', 'admin'}):
        return topics, True
    direct = explicit or (
        len(q) <= 160 and (clear or local) and not re.search('比較して|考察|提案して|理由を|なぜ|例文|作って|書いて', q)
    )
    return topics, bool(direct)


def identity(user):
    return (
        '暗号化アカウント' if user.encrypted_storage else '通常アカウント',
        '管理者' if user.role == 'admin' else '一般ユーザー',
    )


async def articles(user, topics):
    if topics == ('unknown',):
        return '【操作ガイド】確認が必要です\n\nこの操作は現在のマニュアルでは確認できません。画面名と行いたい操作を教えてください。パスワードや復旧キーは入力しないでください。'
    mode, role = identity(user)
    cfg = await Config.get_many(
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
    files = allowed('chat', 'file_upload')
    features = {
        'files': files,
        'web': web,
        'python': cfg['code_execution.enable' if vault else 'code_interpreter.enable']
        and allowed('features', 'code_interpreter'),
        'knowledge': files if vault else allowed('workspace', 'knowledge'),
    }
    names = {
        'files': 'ファイル添付',
        'python': 'Python実行',
        'web': 'Web検索・ページ取得' if search or not web else 'Webページ取得',
        'knowledge': 'ナレッジ登録',
    }
    values = (await vault_limits()).model_dump() if vault else {}
    default_keys = (cfg['ui.default_interface_settings'] or {}).get('ctrlEnterToSend', False)
    keys = (getattr(user.settings, 'ui', None) or {}).get('ctrlEnterToSend')
    values.update(
        mode=mode,
        role=role,
        signup='有効' if cfg['ui.enable_signup'] and cfg['ui.enable_login_form'] else '停止中',
        password='同じ画面で現在のパスワードと新しいパスワードを入力し、確認入力後に更新します。'
        if cfg['ui.enable_password_change_form'] and cfg['ui.enable_login_form']
        else '現在は画面からのパスワード変更が無効です。',
        key='Ctrl+Enterで送信' if (default_keys if keys is None else keys) else 'Enterで送信',
        interface='「設定」→「インターフェース」→「入力」→「Enter Keyの動作」で切り替えます。個人設定が優先されます。'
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
        web_search='入力欄の地球アイコンで「Web検索」をオンにし、質問を送ります。検索語を確認し「キャンセル」「OK」「OK（このスレッドでは以後確認しない）」を選びます。許可した検索語が外部に送られ、サーバーが検索結果のページも自動で取得します。取得に失敗した場合は検索結果の説明文を使います。'
        if search
        else '現在の構成では暗号化チャットのWeb検索は使用できません。',
        confirmation='検索前の確認が有効です。'
        if cfg['web.search.confirmation.enable']
        else '検索前の確認は無効です。',
        availability='設定と権限に基づき利用できる機能は'
        + ('、'.join(names[k] for k, v in features.items() if v) or 'ありません')
        + '。モデルや接続状況にも依存します。',
    )
    sections = []
    for topic in topics:
        item = MANUAL[topic]
        if topic in ('admin', 'approval') and not admin:
            body = 'この操作は管理者専用です。現在は一般ユーザーです。管理者に依頼してください。承認されたら再度サインインしてください。'
        elif topic in features and not features[topic]:
            body = f'現在の設定または権限では{names[topic]}を利用できません。管理者に確認してください。'
        else:
            body = (item.encrypted if vault and item.encrypted else item.common).format(**values)
            if topic == 'privacy':
                body += ' 暗号化してもアカウント情報は対象外です。推論時は必要な内容が平文でモデルに渡ります。システムの改変や処理中の取得を防ぐものではありません。'
            if topic == 'files' and not vault and cfg['rag.file.max_count']:
                body += f' ファイル数の上限は{cfg["rag.file.max_count"]}件です。'
        sections.append(f'【操作ガイド】{item.title}\n\n{body}')
    return '\n\n'.join(sections)


def add_context(messages, user, reference=''):
    mode, role = identity(user)
    prompt = (
        f'LAN内の独自版Open WebUI。利用者は{mode}の{role}。'
        'このチャットやこのアカウントの操作についてはこのシステムを指す。通常保存から暗号化への一方向の移行と管理者承認に対応。'
        '操作案内は公式のローカル手順を優先し、不明な操作は推測せず確認する。秘密情報を求めない。操作を実行したと主張しない。'
        '無関係な質問にはこの説明を持ち出さない。'
    )
    if reference:
        prompt += '\n関連するローカル手順\n' + reference
    return add_or_update_system_message(prompt, messages, append=True)


async def lookup(user, question):
    topics, direct = retrieve(question)
    if not topics:
        return '', ''
    text = await articles(user, topics)
    return (text, '') if direct else ('', text)


async def chat_guide(user, form, metadata):
    turn = metadata.get('user_message') or {}
    question = turn.get('content') or get_last_user_message(form.get('messages') or [])
    return await lookup(user, question)


def guide_response(model, answer, stream):
    if not stream:
        return chat_completion_message_template(model, answer)

    async def chunks():
        part = chat_completion_chunk_template(model, answer)
        for chunk in (part, chat_completion_chunk_template(model, message_id=part['id'])):
            yield 'data: ' + json.dumps(chunk, ensure_ascii=False) + '\n\n'
        yield 'data: [DONE]\n\n'

    return StreamingResponse(chunks(), media_type='text/event-stream')
