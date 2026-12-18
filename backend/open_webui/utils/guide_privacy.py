"""Recognize questions about access to this service's conversations."""

import ipaddress
import re
from urllib.parse import urlsplit

CONVERSATION = re.compile(
    r'チャット(?!ボット)|会話|やり(?:とり|取り)|質問内容|ここでの?質問|この履歴|(?:この|自分の|私の|送った)メッセージ|'
    r'(?:書き込んだ|入力した|送信した|質問した)(?:もの|内容|こと|文章|文)'
)
PERSON = (
    r'(?:誰|だれ|他人|(?:ほか|他)の?(?:人|メンバー|ユーザ|利用者|アカウント)|(?:私|自分|本人)以外|'
    r'管理人|管理者|運営|同じ.{1,8}の人|第三者|同僚|みんな|メンバー|(?:私|自分|本人)しか)'
)
READ = r'(?:見られ|見れ|見え|見る|見てい|見てる|読め|読まれ|読む|閲覧|確認でき|バレ|ばれ|公開|丸見え|アクセスでき)'
AUDIENCE = re.compile(
    PERSON + r'.{0,32}?' + READ + r'|' + READ + r'.{0,12}?(?:誰|だれ|人はどこまで|のはどこまで)|'
    r'非公開|公開範囲|閲覧範囲|秘密に|秘密で|(?:自分|本人|私)だけ(?:が|に|の|で|ですか|しか|[?])|丸見え|外部に漏れ|他人に漏れ'
)
# Do not turn a document task or a question about another product into account help.
OTHER = re.compile(
    r'chatgpt|slack|zoom|discord|teams|lineの|github|google|他社|別のサービス|チャットボット|'
    r'論文|議事録|記事|教科書|(?:チャット|会話)で(?:話した|紹介|見た)|設定項目|書き直|リライト|'
    r'文章に|表にして|翻訳|css|例を(?:ください|示)|コードを公開|(?:誰|だれ)が(?:書|作)|引用して'
)
DELETE = re.compile(r'(?:チャット|会話|やりとり|履歴|ログ|スレッド)(?:の内容)?(?:を|の|を全部|ごと)?(?:削除|消す|消し|消せ)')


def topic(q):
    if not CONVERSATION.search(q):
        return None
    # A privacy concern may explain why the user wants to perform an operation.
    if DELETE.search(q) and not re.search('削除後|削除しても|消しても|消した後', q):
        return 'chat'
    if re.search('(?:チャット|会話)(?:の内容)?を(?:みんなに|他の人に)?公開(?:する方法|したい|するには)', q):
        return 'share'
    if not AUDIENCE.search(q) and not re.search('外部に送|プライバシー', q):
        return None
    if re.search('復旧キー|パスフレーズ', q) and re.search('変更|忘れ|再設定|紛失', q):
        return 'recovery'
    if re.search('添付.{0,8}(?:削除|外し)', q):
        return 'remove_file'
    if re.search('暗号化(?:に移行|に変更|に切り替|したい|するには|する方法|を設定|を有効)', q):
        return 'migration'
    if re.search('共有(?:するには|したい|する方法|の方法|方法)|共有リンクを作', q):
        return 'share'
    if re.search('(?:タイトル|題名)(?:を変|の変更)', q):
        return 'chat'
    if re.search('パスワード.{0,6}(?:変更|変え|設定)', q):
        return 'account'
    if re.search('ロック(?:したい|する方法|するには|を設定)', q):
        return 'lock'
    if re.search('(?:web|ウェブ)検索.{0,8}(?:オフ|無効|停止|切りたい|設定方法)', q):
        return 'web'
    return 'privacy'


def loopback(url):
    if not isinstance(url, str):
        return False
    try:
        parsed = urlsplit(url)
        host = parsed.hostname
        return parsed.scheme in ('http', 'https') and bool(host) and (
            host == 'localhost' or ipaddress.ip_address(host).is_loopback
        )
    except ValueError:
        return False


def inference_location(cfg):
    # A local endpoint may proxy another service. Describe only the configured connection.
    urls = []
    for provider, key in (('openai', 'openai.api_base_urls'), ('ollama', 'ollama.base_urls')):
        if cfg.get(provider + '.enable'):
            bases = cfg.get(key)
            if not isinstance(bases, list) or not bases:
                return ''
            urls.extend(bases)
    return '標準のモデル接続先はローカルです。' if urls and all(map(loopback, urls)) else ''
