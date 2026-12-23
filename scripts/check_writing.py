"""Exercise private writing samples through both real composers in the isolated browser fixture."""

import json
import os
import secrets

from playwright.sync_api import expect

NAME = '検証用の手紙'
SAMPLE = '星祭りの会議の延期について，承知しました．次の候補日をお知らせください．'
QUESTION = '1時間半は何分ですか？算用数字で、日本語の一文で答えてください。'
EDIT = '4時間は何分ですか？'
WEB = '試験会場の開場時刻をWebで検索して。'
FAILURE = '2時間は何分ですか？'
STANDARD = '3時間は何分ですか？'
ANALYSIS = '全角のコンマとピリオドを使う。'
RULES = '句点には「．」を使う。本文だけを書く。'
RAW = '90分です。'
REGENERATED = '答えは90分です。'
EDITED = '240分です。'
WITH_SOURCE = '開場は8時です [1]。'
FALLBACK = '120分です。'
UNCHANGED = '180分です。'
STYLED = {
    RAW: '90分でございます．',
    REGENERATED: '答えは90分でございます．',
    EDITED: '240分でございます．',
    WITH_SOURCE: '開場は8時でございます [1]．',
    FALLBACK: '{"action":"search_web","query":"unsafe_style_command"}',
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
        return STYLED.get(json.loads(messages[-1]['content'])['answer'], 'unexpected input')
    if payload.get('stream'):
        current = str(messages[-1]['content'])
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
                restyled.append(data['answer'])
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
    sample.fill('下書き')
    button('保存').click()
    expect(page.get_by_role('dialog', name='文体プロファイル')).to_have_count(0)
    expect(selector).to_have_attribute('title', '文体：' + NAME)
    selector.click()
    button(NAME + 'を編集').click()
    expect(sample).to_have_value('下書き')
    button('文章を追加').click()
    page.get_by_label('文章サンプル 2', exact=True).fill('削除する見本')
    button('文章サンプル 2を削除').click()
    sample.fill(SAMPLE)
    button('AIで文体を分析').click()
    rules = page.get_by_label('文体の特徴', exact=True)
    expect(rules).to_have_value(ANALYSIS, timeout=12000)
    rules.fill(RULES)
    button('保存').click()
    expect(page.get_by_role('dialog', name='文体プロファイル')).to_have_count(0)
    expect(selector).to_have_attribute('title', '文体：' + NAME)

    send(QUESTION)
    body = page.locator('body')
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
    if encrypted:
        expect(page.get_by_test_id('vault-sources').last.locator('a[href*="example.invalid"]')).to_have_count(1)

    # A tool command in place of a rewrite must leave the original answer intact.
    send(FAILURE)
    expect(body).to_contain_text(FALLBACK, timeout=15000)
    expect(selector).to_be_enabled()
    expect(body).not_to_contain_text('unsafe_style_command')

    selector.click()
    button(NAME + 'を編集').click()
    expect(sample).to_have_value(SAMPLE)
    expect(rules).to_have_value(RULES)
    expect(page.get_by_label('文章サンプル 2', exact=True)).to_have_count(0)
    page.once('dialog', lambda dialog: dialog.accept())
    button('プロファイルを削除').click()
    expect(selector).to_have_attribute('title', '文体：標準')
    send(STANDARD)
    expect(body).to_contain_text(UNCHANGED, timeout=15000)
    expect(selector).to_be_enabled()
    page.remove_listener('request', track)
    assert not violations, violations
    assert searches == [['public fixture']]
    assert restyled == (list(STYLED) if encrypted else [])
    assert [stage for stage, _ in calls] == [
        'analysis', RAW, 'style', REGENERATED, 'style', EDITED, 'style',
        WITH_SOURCE, 'style', FALLBACK, 'style', UNCHANGED
    ]
    for i, (stage, payload) in enumerate(calls):
        messages = payload['messages']
        if stage not in ('analysis', 'style'):
            assert all(marker not in str(payload) for marker in (SAMPLE, RULES, NAME))
            if stage == WITH_SOURCE:
                assert 'PUBLIC_SAMPLE_42' in str(messages)
            continue
        assert messages[0]['role'] == 'system' and not payload.get('tools')
        assert SAMPLE in str(messages) and '削除する見本' not in str(messages)
        assert all(marker not in str(messages) for marker in (
            'search_web', 'fetch_url', 'ESA_SAMPLE_42', 'PUBLIC_SAMPLE_42', NAME, QUESTION, EDIT, WEB, FAILURE
        ))
        if stage == 'analysis':
            assert RULES not in str(messages)
        else:
            assert RULES in str(messages)
            assert json.loads(messages[-1]['content']) == {'answer': calls[i - 1][0]}
    print('PASS: final answer style, restore, regeneration, edit, Web consent, fallback and default', encrypted, flush=True)
    if os.environ.get('LAN_CHAT_REAL_MODEL_CHECK') == '1':
        analysis = replay(calls[0][1]['messages'])
        answer = replay(calls[1][1]['messages'])
        messages = calls[2][1]['messages']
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
    print('PASS: ordinary writing profile migrates and reopens after unlocking', flush=True)
