"""Exercise private writing samples through both real composers in the isolated browser fixture."""

import json
import os
import secrets

from playwright.sync_api import expect

NAME = '検証用の手紙'
SAMPLE = '星祭りの会議の延期について，承知しました．次の候補日をお知らせください．'
QUESTION = '会議の延期をお願いする短いメールを書いて。'
ANALYSIS = '全角のコンマとピリオドを使う。'
RULES = '句点には「．」を使う。本文だけを書く。'
ANSWER = '会議の延期をお願いいたします．'
RETRY = '会議を延期していただけると幸いです．'
calls = []


def writing_response(payload):
    messages = payload.get('messages') or []
    if not messages or not str(messages[0]['content']).startswith(('文体分析', '文体指定')):
        return None
    calls.append(payload)
    if messages[0]['content'].startswith('文体分析'):
        return ANALYSIS
    return ANSWER if len(calls) == 2 else RETRY


def check_writing(page, url, field, encrypted, replay):
    def new_chat():
        if encrypted:
            page.locator('aside').get_by_text('新しいチャット', exact=True).click()
        else:
            page.goto(url, wait_until='domcontentloaded')
        field.wait_for()

    def button(text):
        return page.get_by_role('button', name=text, exact=True).first

    selector = button('文体を選択')
    new_chat()
    expect(selector).to_have_attribute('title', '文体：標準')
    violations = []
    calls.clear()

    def track(request):
        if request.method not in ('POST', 'PUT', 'PATCH'):
            return
        if '/vault/writing/' in request.url:
            if bool(request.post_data_json.get('proof')) != encrypted:
                violations.append('proof')
            return
        if request.url.endswith(('/vault/web', '/vault/standard-web', '/chat/completions', '/vault/infer')):
            violations.append('other inference or tool')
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

    field.fill(QUESTION)
    page.wait_for_timeout(350)
    field.press('Control+Enter')
    body = page.locator('body')
    expect(body).to_contain_text(ANSWER, timeout=15000)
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
    expect(body).to_contain_text(ANSWER)
    expect(selector).to_have_attribute('title', '文体：' + NAME)
    button('再生成').click()
    if not encrypted:
        page.get_by_text('再試行', exact=True).click()
    expect(body).to_contain_text(RETRY, timeout=15000)

    selector.click()
    button(NAME + 'を編集').click()
    expect(sample).to_have_value(SAMPLE)
    expect(rules).to_have_value(RULES)
    expect(page.get_by_label('文章サンプル 2', exact=True)).to_have_count(0)
    page.once('dialog', lambda dialog: dialog.accept())
    button('プロファイルを削除').click()
    expect(selector).to_have_attribute('title', '文体：標準')
    page.remove_listener('request', track)
    assert not violations, violations
    assert len(calls) == 3
    for i, payload in enumerate(calls):
        messages = payload['messages']
        assert messages[0]['role'] == 'system' and not payload.get('tools')
        assert SAMPLE in str(messages) and '削除する見本' not in str(messages)
        assert all(marker not in str(messages) for marker in ('search_web', 'fetch_url', 'ESA_SAMPLE_42', NAME))
        if i == 0:
            assert QUESTION not in str(messages) and RULES not in str(messages)
        else:
            assert RULES in str(messages) and QUESTION in messages[-1]['content']
            assert ANSWER not in str(messages)
    print('PASS: private writing profile, analysis, new chat, restore and regeneration', encrypted, flush=True)
    if os.environ.get('LAN_CHAT_REAL_MODEL_CHECK') == '1':
        analysis = replay(calls[0]['messages'])
        draft = replay(calls[1]['messages'])
        assert '星祭り' not in analysis + draft and '延期' in draft and '．' in draft
        print('PASS: real local model, writing analysis and draft', encrypted, flush=True)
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
