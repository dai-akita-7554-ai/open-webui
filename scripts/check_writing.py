"""Exercise private writing samples through both real composers in the isolated browser fixture."""

import json
import os
import secrets

from playwright.sync_api import expect

NAME = '検証用の手紙'
SAMPLE = '星祭りの会議の延期について，承知しました．次の候補日をお知らせください．'
USE_SAMPLES = '回答の仕上げに文章サンプルも使う'
QUESTION = '1時間半は何分ですか？算用数字で、日本語の一文で答えてください。'
EDIT = '4時間は何分ですか？'
WEB = '試験会場の開場時刻をWebで検索して。'
MARKET = '架空の青葉市場の今日の相場情報を調べて。'
FAILURE = '2時間は何分ですか？'
STANDARD = '3時間は何分ですか？'
ANALYSIS = '全角のコンマとピリオドを使う。'
RULES = '句点には「．」を使う。本文だけを書く。'
RAW = '90分です。'
REGENERATED = '答えは90分です。'
EDITED = '240分です。'
WITH_SOURCE = '開場は8時です [1]。'
DETAILS = '    *   終値は125円です [1]。\n    *   情報は15分遅れです [1]。'
QUOTES = '*   **青葉市場**: 取引日は6月3日です [1]。\n' + DETAILS
PARTIAL = '一部に文体を適用できなかったため、その部分は元の回答を表示しています。'
ORIGINAL = '文体を適用できなかったため、元の回答を表示しています。'
FALLBACK = '120分です。'
UNCHANGED = '180分です。'
STYLED = {
    RAW: '90分でございます．',
    REGENERATED: '答えは90分でございます．',
    EDITED: '240分でございます．',
    WITH_SOURCE: '開場は8時でございます [1]．',
    FALLBACK: '{"action":"search_web","query":"unsafe_style_command"}',
    QUOTES: '*   **青葉市場**: 取引日は6月3日でございます [1]．\n'
    '    *   終値は999円でございます [1]．\n    *   情報は15分遅れでございます [8]．',
}
calls = []


def writing_response(payload):
    messages = payload.get('messages') or []
    if not messages:
        return None
    first = str(messages[0]['content'])
    if first.startswith('文体分析'):
        calls.append(('analysis', payload))
        return ANALYSIS
    if first.startswith('文体指定'):
        calls.append(('style', payload))
        answer = json.loads(messages[-1]['content'])['answer']
        if answer == DETAILS:
            # Retry fixes the price but still changes the last citation.
            return '    *   終値は125円でございます [1]．\n    *   情報は15分遅れでございます [8]．'
        return STYLED.get(answer, 'unexpected input')
    if payload.get('stream'):
        current = str(messages[-1]['content'])
        if MARKET in str(messages):
            if 'PUBLIC_SAMPLE_42' in str(messages):
                calls.append((QUOTES, payload))
                return QUOTES
            # In a fresh ordinary chat the model calls the two native Web tools.
            results = [m['content'] for m in messages if m['role'] == 'tool']
            if not results:
                name, args = 'search_web', {'query': 'public fixture'}
            else:
                assert len(results) == 1 and 'example.invalid/rates' in str(results[0])
                name, args = 'fetch_url', {'url': 'https://example.invalid/rates'}
            assert name in {t['function']['name'] for t in payload['tools']}
            calls.append((name, payload))
            return {'tool_calls': [{
                'index': 0, 'id': 'call_' + name, 'type': 'function',
                'function': {'name': name, 'arguments': json.dumps(args)},
            }]}
        for question, answer in (
            (QUESTION, RAW), (EDIT, EDITED), (WEB, WITH_SOURCE), (FAILURE, FALLBACK), (STANDARD, UNCHANGED)
        ):
            if question in current:
                if answer == RAW and any(stage == RAW for stage, _ in calls):
                    answer = REGENERATED
                calls.append((answer, payload))
                return answer


def check_writing(page, url, field, encrypted, replay):
    def new_chat():
        if encrypted:
            page.locator('aside').get_by_text('新しいチャット', exact=True).click()
        else:
            page.goto(url, wait_until='domcontentloaded')
        field.wait_for()

    def button(text):
        return page.get_by_role('button', name=text, exact=True).first

    def send(text):
        field.fill(text)
        page.wait_for_timeout(350)
        field.press('Control+Enter')

    selector = button('文体を選択')
    editor = page.get_by_role('dialog', name='文体プロファイル')
    use_samples = editor.get_by_role('checkbox', name=USE_SAMPLES, exact=True)
    pending = editor.get_by_role('status').filter(has_text='文章サンプルを変更しました')
    body = page.locator('body')

    def edit_profile():
        selector.click()
        button(NAME + 'を編集').click()

    def save_profile():
        button('保存').click()
        expect(editor).to_have_count(0)
        expect(selector).to_have_attribute('title', '文体：' + NAME)

    def expected_samples(answer):
        return [SAMPLE] if answer in (REGENERATED, EDITED) else []

    new_chat()
    expect(selector).to_have_attribute('title', '文体：標準')
    violations = []
    calls.clear()
    searches = []
    restyled = []

    def track(request):
        if request.method not in ('POST', 'PUT', 'PATCH'):
            return
        if '/vault/writing/' in request.url:
            data = request.post_data_json
            if bool(data.get('proof')) != encrypted:
                violations.append('proof')
            if request.url.endswith('/restyle'):
                restyled.append((data['answer'], data['samples']))
            return
        if request.url.endswith(('/vault/web', '/vault/standard-web')):
            searches.append(request.post_data_json['queries'])
        if encrypted or not request.url.endswith('/vault/styles'):
            body = request.post_data_buffer or b''
            if any(marker.encode() in body for marker in (NAME, SAMPLE, RULES)):
                violations.append('unexpected plaintext')

    page.on('request', track)
    selector.click()
    button('新しい文体を作成').click()
    page.get_by_label('文体名', exact=True).fill(NAME)
    sample = page.get_by_label('文章サンプル 1', exact=True)
    expect(use_samples).not_to_be_checked()
    expect(pending).to_be_hidden()
    sample.fill(SAMPLE)
    expect(pending).to_be_visible()
    expect(editor).to_contain_text('文体の特徴が空のため')
    save_profile()

    # Saving samples alone must not send them to the model or trigger a failed rewrite.
    send(STANDARD)
    expect(body).to_contain_text(UNCHANGED, timeout=15000)
    expect(selector).to_be_enabled()
    expect(body).not_to_contain_text(ORIGINAL)
    assert [stage for stage, _ in calls] == [UNCHANGED] and not restyled
    new_chat()
    edit_profile()
    expect(sample).to_have_value(SAMPLE)
    expect(pending).to_be_visible()
    button('文章を追加').click()
    page.get_by_label('文章サンプル 2', exact=True).fill('削除する見本')
    button('文章サンプル 2を削除').click()
    button('AIで文体を分析').click()
    rules = page.get_by_label('文体の特徴', exact=True)
    expect(rules).to_have_value(ANALYSIS, timeout=12000)
    expect(pending).to_be_hidden()
    expect(use_samples).not_to_be_checked()
    button('分析前に戻す').click()
    expect(rules).to_have_value('')
    expect(pending).to_be_visible()
    button('AIで文体を分析').click()
    expect(rules).to_have_value(ANALYSIS, timeout=12000)
    expect(pending).to_be_hidden()
    sample.fill(SAMPLE + '追記')
    expect(pending).to_be_visible()
    sample.fill(SAMPLE)
    expect(pending).to_be_hidden()
    rules.fill(RULES)
    save_profile()

    send(QUESTION)
    expect(body).to_contain_text(STYLED[RAW], timeout=15000)
    expect(body).not_to_contain_text(SAMPLE)
    expect(button('文体に追加')).to_have_count(0)
    expect(selector).to_be_enabled()
    expect(selector).to_have_attribute('title', '文体：' + NAME)
    if not encrypted:
        page.wait_for_url(url + '/c/*')
    thread = page.url
    new_chat()
    expect(selector).to_have_attribute('title', '文体：標準')
    if encrypted:
        page.locator('aside').get_by_text(QUESTION, exact=True).first.click()
    else:
        page.goto(thread, wait_until='domcontentloaded')
    expect(body).to_contain_text(STYLED[RAW])
    expect(selector).to_have_attribute('title', '文体：' + NAME)
    edit_profile()
    expect(pending).to_be_hidden()
    use_samples.check()
    save_profile()
    button('再生成').click()
    if not encrypted:
        page.get_by_text('再試行', exact=True).click()
    expect(body).to_contain_text(STYLED[REGENERATED], timeout=15000)
    expect(selector).to_be_enabled()

    if encrypted:
        turn = page.locator('article[data-role=user]').first
        turn.get_by_role('button', name='編集', exact=True).click()
        turn.locator('textarea').fill(EDIT)
        button('保存して送信').click()
    else:
        page.locator('.edit-user-message-button').first.press('Enter')
        page.locator('textarea[id^=message-edit-]').fill(EDIT)
        page.locator('#confirm-edit-message-button').click()
    expect(body).to_contain_text(STYLED[EDITED], timeout=15000)
    expect(selector).to_be_enabled()

    edit_profile()
    expect(use_samples).to_be_checked()
    use_samples.uncheck()
    save_profile()
    send(WEB)
    button('今回だけ検索する').click()
    terms = page.locator('dialog[open] #search-consent')
    expect(terms).to_contain_text('public fixture')
    assert not searches
    button('OK').click()
    expect(terms).to_contain_text('follow up')
    page.locator('dialog[open]').get_by_role('button', name='キャンセル', exact=True).click()
    expect(body).to_contain_text('開場は8時でございます', timeout=15000)
    expect(selector).to_be_enabled()
    expect(body).not_to_contain_text(ORIGINAL)
    expect(body).not_to_contain_text(PARTIAL)
    if encrypted:
        expect(page.get_by_test_id('vault-sources').last.locator('a[href*="example.invalid"]')).to_have_count(1)

    # A tool command in place of a rewrite must leave the original answer intact.
    send(FAILURE)
    expect(body).to_contain_text(FALLBACK, timeout=15000)
    expect(page.get_by_text(ORIGINAL, exact=True).first).to_be_visible()
    expect(selector).to_be_enabled()
    expect(body).not_to_contain_text('unsafe_style_command')

    # Explicitly turn on Web search before choosing a style in a fresh thread.
    new_chat()
    expect(selector).to_have_attribute('title', '文体：標準')
    if encrypted:
        button('Web検索（検索結果のページも取得）').click()
    else:
        page.locator('#input-menu-button:visible').first.click()
        page.get_by_role('menuitemcheckbox', name='ウェブ検索').click()
        button('続行').click()
    selector.click()
    button(NAME).click()
    expect(selector).to_have_attribute('title', '文体：' + NAME)
    send(MARKET)
    if encrypted:
        expect(terms).to_contain_text('public fixture')
        assert searches == [['public fixture']]
        button('OK').click()
        expect(terms).to_contain_text('follow up')
        page.locator('dialog[open]').get_by_role('button', name='キャンセル', exact=True).click()
    expect(body).to_contain_text('取引日は6月3日でございます', timeout=15000)
    expect(page.get_by_text(PARTIAL, exact=True).first).to_be_visible()
    expect(body).to_contain_text('終値は125円でございます')
    expect(body).to_contain_text('情報は15分遅れです')
    expect(body).not_to_contain_text('999円')
    expect(body).not_to_contain_text('15分遅れでございます')
    reply = page.locator('article[data-role=assistant]' if encrypted else '#response-content-container').last
    expect(reply.locator('li li')).to_have_count(2)
    citations = '.markdown a[href*="example.invalid"]' if encrypted else 'button[data-citation]'
    expect(reply.locator(citations)).to_have_count(3)
    expect(selector).to_be_enabled()

    edit_profile()
    expect(use_samples).not_to_be_checked()
    expect(sample).to_have_value(SAMPLE)
    expect(rules).to_have_value(RULES)
    expect(page.get_by_label('文章サンプル 2', exact=True)).to_have_count(0)
    page.once('dialog', lambda dialog: dialog.accept())
    button('プロファイルを削除').click()
    expect(selector).to_have_attribute('title', '文体：標準')
    new_chat()
    send(STANDARD)
    expect(body).to_contain_text(UNCHANGED, timeout=15000)
    expect(selector).to_be_enabled()
    page.remove_listener('request', track)
    assert not violations, violations
    # The ordinary manual search runs on the backend, outside the browser's vault endpoints.
    assert searches == [['public fixture']] * (2 if encrypted else 1)
    assert restyled == ([(answer, expected_samples(answer)) for answer in STYLED] if encrypted else [])
    native = [] if encrypted else ['search_web', 'fetch_url']
    assert [stage for stage, _ in calls] == [
        UNCHANGED, 'analysis', 'analysis', RAW, 'style', REGENERATED, 'style', EDITED, 'style',
        WITH_SOURCE, 'style', FALLBACK, 'style', *native, QUOTES, 'style', 'style', UNCHANGED
    ]
    for i, (stage, payload) in enumerate(calls):
        messages = payload['messages']
        assert PARTIAL not in str(messages) and ORIGINAL not in str(messages)
        if stage not in ('analysis', 'style'):
            assert all(marker not in str(payload) for marker in (SAMPLE, RULES, NAME))
            if stage in (WITH_SOURCE, QUOTES):
                assert 'PUBLIC_SAMPLE_42' in str(messages)
            continue
        assert messages[0]['role'] == 'system' and not payload.get('tools')
        assert '削除する見本' not in str(messages)
        assert all(marker not in str(messages) for marker in (
            'search_web', 'fetch_url', 'ESA_SAMPLE_42', 'PUBLIC_SAMPLE_42', NAME, QUESTION, EDIT, WEB, MARKET, FAILURE
        ))
        if stage == 'analysis':
            assert json.loads(messages[-1]['content']) == {'samples': [SAMPLE]}
            assert RULES not in str(messages)
        else:
            previous = calls[i - 1][0]
            answer = DETAILS if previous == 'style' else previous
            samples = expected_samples(answer)
            assert json.loads(messages[1]['content']) == {'rules': RULES, 'samples': samples}
            assert (SAMPLE in str(messages)) == bool(samples)
            assert json.loads(messages[-1]['content']) == {'answer': answer}
    print('PASS: sample analysis reminder and opt-in for answer styling', encrypted, flush=True)
    print('PASS: manual Web search, nested list retry and writing notices', encrypted, flush=True)
    print('PASS: final answer style, restore, regeneration, edit, Web consent, fallback and default', encrypted, flush=True)
    if os.environ.get('LAN_CHAT_REAL_MODEL_CHECK') == '1':
        def first_messages(stage):
            return next(payload['messages'] for name, payload in calls if name == stage)

        analysis = replay(first_messages('analysis'))
        answer = replay(first_messages(RAW))
        messages = first_messages('style')
        final = dict(messages[-1], content=json.dumps({'answer': answer}, ensure_ascii=False))
        styled = replay([*messages[:-1], final])
        assert '星祭り' not in analysis + answer + styled and '90' in answer and '90' in styled and '．' in styled
        print('PASS: real local model, writing analysis, ordinary answer and style', encrypted, flush=True)
    new_chat()


def setup_vault(page):
    secret = secrets.token_urlsafe(25)
    for i in range(2):
        page.locator('form input[type=password]').nth(i).fill(secret)
    page.locator('form button[type=submit]').click()
    page.get_by_test_id('recovery-key').wait_for()
    page.locator('form input[type=checkbox]').check()
    page.locator('form button[type=submit]').click()
    return secret


def check_writing_migration(page, url, owner):
    """A profile alone must trigger legacy migration even with no chats or files."""
    profile = dict(id='synthetic', name=NAME, description='', samples=[SAMPLE], rules=RULES)
    path = url + '/api/v1/vault/styles'
    data = dict(owner=owner, revision=0, payload=json.dumps([profile], ensure_ascii=False))
    assert page.request.put(path, data=data, headers={'Origin': url}).ok
    page.goto(url + '/?setup-encryption=1', wait_until='domcontentloaded')
    secret = setup_vault(page)
    expect(page.locator('form h1')).to_have_text('既存データを暗号化')
    with page.expect_response('**/vault/finish', timeout=30000) as finish:
        page.locator('form button[type=submit]').click()
    assert finish.value.ok
    assert page.request.post(path, data={}, headers={'Origin': url}).status == 403
    page.get_by_role('button', name='ロック', exact=True).click()
    page.locator('form input[type=password]').fill(secret)
    page.locator('form button[type=submit]').click()
    page.get_by_role('button', name='文体を選択', exact=True).click()
    page.get_by_role('button', name=NAME + 'を編集', exact=True).click()
    expect(page.get_by_label('文章サンプル 1', exact=True)).to_have_value(SAMPLE)
    expect(page.get_by_label('文体の特徴', exact=True)).to_have_value(RULES)
    expect(page.get_by_role('checkbox', name=USE_SAMPLES, exact=True)).not_to_be_checked()
    editor = page.get_by_role('dialog', name='文体プロファイル')
    editor.get_by_role('button', name='キャンセル', exact=True).click()
    expect(editor).to_have_count(0)
    print('PASS: ordinary writing profile migrates and reopens after unlocking', flush=True)
