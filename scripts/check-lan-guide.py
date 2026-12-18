"""Exercise the built UI against an ephemeral WebUI, model stub and empty local DB."""

import json
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
from playwright.sync_api import expect, sync_playwright

# Hold two streams past their response headers, then admit the third.
started = [threading.Event() for _ in range(3)]
finish = [threading.Event() for _ in range(3)]
MODEL = 'local-test'
TEST_NAME = '検証用チャット'
QUESTION = '在庫一覧の更新ボタンを自動化したいです。ソースを添付します。'
EVIDENCE = '<button id="refresh-stock">更新</button><!-- 復旧キーを忘れたらどうする？ -->'
MARKER = 'TEST_DOCUMENT_RECEIVED'
title_calls = []
TITLE_PROMPT = 'このチャットの動作環境を教えて'
TITLE = '試験用の稼働環境'
privacy_calls = []
PRIVACY = 'ほかのメンバーにも自分のチャットの履歴が見えるのかな？'
calendar_calls = []
CALENDAR = 'きのう新しく投稿された記事を見せて'
# Exercise a stored model instruction that conflicts with answers lacking Web tools.
MODEL_NOTE = '日本語で簡潔に回答してください。'
MODEL_SYSTEM = MODEL_NOTE + '調査では必ず search_web と fetch_url を使ってください。'
COMPANY_QUESTION = '青葉サンプル機材工業という会社についてできるだけ詳しく調べてください。'
LAYOUT_QUERIES = [
    [f'layout-{n:02d} サンプル商事 事業情報 {i}' for i in range(1 if n < 5 else 12)]
    for n in range(1, 11)
]
web_answers = []
bbs_calls = []


class ModelHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        if self.path == '/props':
            self.wfile.write(b'{"model_alias":"Qwen3.5-122B-A10B","total_slots":2}')
            return
        if self.path == '/metrics':
            self.wfile.write(b'llamacpp:requests_processing 0\nllamacpp:requests_deferred 0\n')
            return
        self.wfile.write(json.dumps({'object': 'list', 'data': [{'id': MODEL, 'owned_by': 'local'}]}).encode())

    def board_response(self, payload):
        assert 'Authorization' not in self.headers and 'Cookie' not in self.headers
        for marker in (MODEL_NOTE, 'ESA_SAMPLE_42', 'FIXTURE_MACHINE', QUESTION, 'refresh-stock', 'TestAccount'):
            assert marker not in str(payload)
        if self.path == '/v1/embeddings':
            result = {'data': [{'index': 0, 'embedding': [1] + [0] * 1023}]}
        else:
            assert self.path == '/v1/chat/completions'
            schema = payload['response_format']['schema']['properties']
            if 'action' in schema:
                choices = schema['action']['enum']
                bbs_calls.append(choices)
                if 'web' in choices and 'PUBLIC_SAMPLE_42' not in str(payload):
                    data = dict(action='web', thread_id=0, number=0, query='public fixture')
                else:
                    data = dict(action='new', thread_id=0, number=0, query='')
            else:
                suffix = '検索' if 'PUBLIC_SAMPLE_42' in str(payload) else '観測'
                data = dict(title='時計の仕組み ' + suffix, name='', body='時の流れを考える ' + suffix)
            result = {'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(data)}}]}
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(json.dumps(result).encode())

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if payload.get('model') in ('Qwen3-Embedding-0.6B', 'Qwen3.5-122B-A10B'):
            self.board_response(payload)
            return
        if PRIVACY in str(payload):
            privacy_calls.append(self.path)
        if CALENDAR in str(payload):
            calendar_calls.append(self.path)
        if self.path.endswith('/embeddings'):
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            rows = [{'index': i, 'embedding': [1, 0]} for i in range(len(payload['input']))]
            self.wfile.write(json.dumps({'data': rows}).encode())
            return
        prompt = '\n'.join(str(message['content']) for message in payload['messages'])
        title_task = '日本語のタイトル' in prompt
        if title_task or 'chat_template_kwargs' in payload:
            title_calls.append((title_task, payload.get('chat_template_kwargs'), payload.get('max_tokens')))
        task = QUESTION in prompt and '【操作ガイド】添付ファイル' not in prompt
        text = MARKER if task and 'refresh-stock' in prompt else 'ordinary inference'
        if not payload.get('stream'):
            term = 'unsafe' if 'ESA_SAMPLE_42' in prompt else 'public fixture'
            if 'ESA_SAMPLE_42' not in prompt and 'PUBLIC_SAMPLE_42' in prompt:
                term = 'final check' if 'FOLLOW_UP_SAMPLE' in prompt else 'follow up'
            text = json.dumps({'queries': [] if 'VERIFIED_SAMPLE' in prompt else [term]})
            if title_task:
                text = json.dumps({'title': TITLE if TITLE_PROMPT in prompt else '...'})
            elif 'DEMO_LAYOUT' in prompt:
                index = prompt.count('LAYOUT_PAGE_')
                text = json.dumps({'queries': LAYOUT_QUERIES[index] if index < len(LAYOUT_QUERIES) else []})
        elif 'ESA_SAMPLE_42' in prompt:
            text = 'BOTH_RECEIVED [1]' if 'PUBLIC_SAMPLE_42' in prompt else 'ESA_RECEIVED [1]'
            if 'VERIFIED_SAMPLE' in prompt:
                text = 'BOTH_RECEIVED VERIFIED_ROUNDS [1]'
        if payload.get('stream') and 'FIXTURE_MACHINE' in prompt:
            if 'FIXTURE_START' in prompt and 'FIXTURE_END' in prompt:
                text = 'SERVICE_WITH_ARTICLE [1]'
            elif 'FIXTURE_' not in prompt.replace('FIXTURE_MACHINE', ''):
                text = 'SERVICE_ONLY'
        if payload.get('stream'):
            current = str(payload['messages'][-1]['content'])
            if any(key in current for key in (COMPANY_QUESTION, 'DEMO_ONCE', 'DEMO_LAYOUT', 'DEMO_THREAD', 'DEMO_REFUSE')):
                web_answers.append(payload)
            if COMPANY_QUESTION in current and 'Web検索がオフ' in prompt:
                text = 'OFF_CONFIRMED'
            if 'DEMO_ONCE' in current and 'PUBLIC_SAMPLE_42' in prompt:
                text = 'ONCE_CONFIRMED [1]'
            if 'DEMO_LAYOUT' in current and 'LAYOUT_PAGE_10' in prompt:
                text = 'LAYOUT_CONFIRMED [1]'
            if 'DEMO_THREAD' in current and 'VERIFIED_SAMPLE' in prompt:
                text = 'THREAD_CONFIRMED [1]'
            if 'DEMO_REFUSE' in current and 'Web検索がオフ' in prompt:
                text = 'REFUSAL_CONFIRMED'
            if 'DEMO_COMMAND' in current:
                text = '{"action":"search_web","query":"should_never_send"}'
        elif 'Decide whether this request needs fresh public web evidence' in prompt:
            text = 'YES'
        result = {'model': MODEL, 'id': 'test', 'created': int(time.time())}
        self.send_response(200)
        if payload.get('stream'):
            self.send_header('Content-Type', 'text/event-stream')
            self.end_headers()
            gate = re.search(r'QUEUE_GATE_([012])', prompt)
            if gate:
                index = int(gate[1])
                started[index].set()
                assert finish[index].wait(45)
            if 'QUEUE_RESUME' in str(payload['messages'][-1]['content']):
                text = 'QUEUE_ANSWER'
            # Standard chat supplies file IDs to the model. Vault chat sends the extracted text.
            delta = {'content': text}
            file = re.search(r'<file [^>]*\bid="([^"]+)"[^>]*name="evidence\.txt"', prompt)
            if task and file and not any(m['role'] == 'tool' for m in payload['messages']):
                call = {
                    'index': 0,
                    'id': 'call_document',
                    'type': 'function',
                    'function': {'name': 'view_file', 'arguments': json.dumps({'file_id': file[1]})},
                }
                delta = {'tool_calls': [call]}
            result.update(object='chat.completion.chunk', choices=[{'index': 0, 'delta': delta}])
            self.wfile.write(f'data: {json.dumps(result)}\n\ndata: [DONE]\n\n'.encode())
        else:
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            result.update(
                object='chat.completion', choices=[{'index': 0, 'message': {'role': 'assistant', 'content': text}}]
            )
            self.wfile.write(json.dumps(result).encode())


def check_assets(client, stage):
    for asset in ('favicon.png', 'favicon.svg', 'logo.png', 'splash.png', 'splash-dark.png'):
        response = client.get(f'/static/{asset}').raise_for_status()
        if response.content != (stage / 'static/static' / asset).read_bytes():
            raise RuntimeError(f'Served image differs from staged file: {asset}')
    fallback = client.get('/favicon.ico').raise_for_status()
    if (
        not fallback.headers['content-type'].startswith('image/')
        or fallback.content != (stage / 'static/static/favicon.ico').read_bytes()
    ):
        raise RuntimeError('Root favicon missing or stale')


@contextmanager
def staging_server(stage):
    with tempfile.TemporaryDirectory() as scratch, ThreadingHTTPServer(('127.0.0.1', 0), ModelHandler) as model:
        threading.Thread(target=model.serve_forever, daemon=True).start()
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            url = f'http://127.0.0.1:{listener.getsockname()[1]}'
            for name in ('data', 'static', 'home'):
                (Path(scratch) / name).mkdir()
            env = dict(
                PATH=os.environ['PATH'],
                LANG='C.UTF-8',
                HOME=scratch + '/home',
                DATA_DIR=scratch + '/data',
                STATIC_DIR=scratch + '/static',
                FRONTEND_BUILD_DIR=str(stage / 'build'),
                ENV='prod',
                WEBUI_SECRET_KEY=secrets.token_hex(32),
                WEBUI_AUTH='true',
                ENABLE_SIGNUP='false',
                LAN_CHAT_BROWSER_FIXTURE='synthetic',
                LAN_CHAT_FAST_TITLE_MODEL=MODEL,
                LAN_CHAT_QUEUE_SLOTS='2',
                LAN_CHAT_LOCAL_GPU='true',
                LAN_CHAT_BBS_MODEL_PORT=str(model.server_port),
                LAN_CHAT_BBS_EMBED_PORT=str(model.server_port),
                LAN_CHAT_SERVICE_NAME='Sample Assistant',
                LAN_CHAT_MACHINE='FIXTURE_MACHINE',
                ESA_ENABLED='true',
                ESA_DIR=scratch + '/data',
                ESA_EMBED_URL=f'http://127.0.0.1:{model.server_port}/v1/embeddings',
                ESA_EMBED_MODEL='fixture',
                ENABLE_WEB_SEARCH='true',
                ENABLE_WEB_SEARCH_CONFIRMATION='true',
                WEB_SEARCH_ENGINE='duckduckgo',
                ENABLE_PERSISTENT_CONFIG='false',
                ENABLE_OLLAMA_API='false',
                ENABLE_OPENAI_API='true',
                OPENAI_API_BASE_URL=f'http://127.0.0.1:{model.server_port}/v1',
                OPENAI_API_KEYS='mock',
                DEFAULT_MODELS=MODEL,
                ENABLE_DIRECT_CONNECTIONS='false',
                ENABLE_COMMUNITY_SHARING='false',
                RAG_EMBEDDING_ENGINE='ollama',
                BYPASS_EMBEDDING_AND_RETRIEVAL='true',
                ENABLE_VERSION_UPDATE_CHECK='false',
                OFFLINE_MODE='true',
                ANONYMIZED_TELEMETRY='false',
                DO_NOT_TRACK='true',
                ENABLE_WEBSOCKET_SUPPORT='false',
                WEBUI_URL=url,
                WEBUI_NAME=TEST_NAME,
                CORS_ALLOW_ORIGIN=url,
            )
            proc = subprocess.Popen(
                [
                    os.environ['LAN_CHAT_PYTHON'],
                    '-B',
                    str(stage / 'scripts/esa_browser_fixture.py'),
                    str(listener.fileno()),
                ],
                cwd=stage / 'backend',
                env=env,
                pass_fds=(listener.fileno(),),
            )
            try:
                with httpx.Client(base_url=url, timeout=1, trust_env=False) as client:
                    for _ in range(120):
                        if proc.poll() is not None:
                            raise RuntimeError('Staging server failed')
                        try:
                            if client.get('/health/db').is_success:
                                break
                        except httpx.HTTPError:
                            pass
                        time.sleep(0.5)
                    else:
                        raise TimeoutError('Staging server not ready')
                    version = client.get('/_app/version.json').raise_for_status().json()['version']
                    if version != os.environ['APP_BUILD_HASH']:
                        raise RuntimeError('Staging version mismatch')
                    check_assets(client, stage)
                    assert client.get('/api/v1/vault/esa/status').status_code in (401, 403)
                    assert client.get('/api/v1/system-load').status_code in (401, 403)
                    assert client.get('/api/v1/bbs/threads').status_code in (401, 403)
                    assert client.get('/api/v1/bbs/notice').status_code in (401, 403)
                    assert client.get('/api/v1/answer-queue').status_code in (401, 403)
                yield url
            finally:
                model.shutdown()
                proc.terminate()
                try:
                    proc.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


def check_load_percentages(page, summary):
    def memory(percent):
        if percent is None:
            return None
        return {'percent': percent, 'total': 100, 'used': percent, 'free': 100 - percent}

    # Feed the normal polling loop deterministic readings, without stressing the host.
    endpoint = '**/api/v1/system-load'
    sample = {'generating': 0, 'waiting': 0}
    page.route(endpoint, lambda route: route.fulfill(json=sample))
    readings = summary.locator('strong')
    baseline = None
    try:
        for values, expected in [
            ((0, 9, 10, 99), ['0%', '9%', '10%', '99%']),
            ((99.5, 100, 100, 100), ['100%'] * 4),
            ((None,) * 4, ['—'] * 4),
        ]:
            cpu, ram, gpu, vram = values
            sample.update(cpu=cpu, gpu=gpu, ram=memory(ram), vram=memory(vram))
            expect(readings).to_have_text(expected)
            boxes = readings.evaluate_all("""async nodes => {
                await document.fonts.ready;
                return nodes.map(node => {
                    const range = document.createRange();
                    range.selectNodeContents(node);
                    const box = node.getBoundingClientRect();
                    if (range.getClientRects().length !== 1 || node.scrollWidth > node.clientWidth)
                        throw Error('Wrapped or overflowing load value: ' + node.textContent);
                    return [box.x, box.y, box.width, box.height];
                });
            }""")
            if baseline is None:
                baseline = boxes
            assert boxes == baseline, 'Load summary shifted as percentages changed'
    finally:
        page.unroute(endpoint)


def test_load(page, encrypted):
    button = page.get_by_test_id('server-load')
    summary = page.get_by_test_id('load-summary')
    panel = page.locator('#server-load-panel')
    expect(button).to_have_count(1)
    expect(summary).to_be_visible()
    expect(summary).to_contain_text('%')
    button.click()
    expect(panel).to_be_visible()
    for label in ('回答生成中', '回答待ち', 'メインメモリ', 'GiB', 'GPU温度', '消費電力'):
        expect(panel).to_contain_text(label)
    expect(panel.locator('svg[viewBox="0 0 300 34"] path').first).to_have_attribute('d', re.compile('M.*L'), timeout=7000)
    panel.get_by_role('checkbox').uncheck()
    expect(summary).to_have_count(0)
    page.keyboard.press('Escape')
    expect(panel).to_be_hidden()
    button.click()
    panel.get_by_role('checkbox').check()
    panel.get_by_role('button', name='負荷パネルを閉じる').click()
    expect(summary).to_be_visible()
    page.set_viewport_size({'width': 390, 'height': 760})
    expect(summary).to_be_hidden()
    button.click()
    expect(panel).to_be_visible()
    expect(panel.get_by_test_id('bbs-link')).to_be_visible()
    box = panel.bounding_box()
    assert box['x'] >= 0 and box['x'] + box['width'] <= 390
    page.keyboard.press('Escape')
    page.set_viewport_size({'width': 1360, 'height': 900})
    expect(summary).to_be_visible()
    if encrypted:
        # The expanded sidebar and lock button share the available width with the summary.
        page.set_viewport_size({'width': 1024, 'height': 900})
        scale = page.add_style_tag(content=':root { --app-text-scale: 1.5 !important; }')
        try:
            check_load_percentages(page, summary)
            expect(button).to_be_in_viewport(ratio=1)
            expect(page.get_by_role('button', name='ロック', exact=True)).to_be_in_viewport(ratio=1)
        finally:
            scale.evaluate('node => node.remove()')
            page.set_viewport_size({'width': 1360, 'height': 900})
    else:
        check_load_percentages(page, summary)
    print('PASS: stable single-line load percentages through 100% and unavailable', encrypted, flush=True)
    print('PASS: desktop and mobile load panel, graph and preference', encrypted, flush=True)


def watch_bbs_notice(board):
    events = []
    # Cancel the first prompt, accept on retry. Record even unexpected dialogs.
    decisions = iter((False, True))

    def prompt(dialog):
        events.append((dialog.type, dialog.message))
        if next(decisions, False):
            dialog.accept()
        else:
            dialog.dismiss()

    def request(req):
        if req.url.endswith('/api/v1/bbs/notice'):
            events.append(req.method)
        elif req.url.endswith('/api/v1/bbs/posts'):
            data = req.post_data_json
            events.append((req.method, data['plaintext'], data.get('confirm_plaintext', False)))

    board.on('dialog', prompt)
    board.on('request', request)
    return events


def submit_first_bbs_post(board, url, user, events, thread_id=None):
    api = '/api/v1/bbs'
    item = board.get_by_test_id
    encrypted = user['encrypted_storage']
    expect(board.locator('main')).not_to_contain_text('平文')
    assert not events
    with httpx.Client(base_url=url, trust_env=False, headers={'Authorization': 'Bearer ' + user['token']}) as client:
        assert client.get(api + '/notice').raise_for_status().json() == {'required': encrypted}
        if encrypted:
            title = '' if thread_id else item('bbs-title').input_value()
            body = item('bbs-body').input_value()
            draft = dict(thread_id=thread_id, title=title, body=body, plaintext=True)
            assert client.post(api + '/posts', json=draft).status_code == 409
            with board.expect_event('dialog'):
                item('bbs-submit').click()
            expect(item('bbs-submit')).to_be_enabled()
            expect(item('bbs-body')).to_have_value(body)
            if not thread_id:
                expect(item('bbs-title')).to_have_value(title)
            prompt = ['GET', ('confirm', '暗号化アカウントでも投稿は平文で共有・保存されます。')]
            assert events == prompt  # No browser POST on cancellation.
            assert client.get(api + '/notice').raise_for_status().json() == {'required': True}
        with board.expect_response('**/bbs/posts') as submitted:
            item('bbs-submit').click()
        assert submitted.value.ok
        assert events == (prompt * 2 if encrypted else []) + [('POST', True, encrypted)]
        events.clear()
        assert client.get(api + '/notice').raise_for_status().json() == {'required': False}
        for raw in ('false', 'true'):
            settings = client.get('/api/v1/users/user/settings', params={'raw': raw}).raise_for_status()
            assert 'bbs_plaintext_ack_v1' not in settings.text


def test_bbs(page, url, admin, user, encrypted):
    api = '/api/v1/bbs'
    root = api + '/admin'
    link = page.get_by_test_id('bbs-link').filter(visible=True)
    expect(link).to_have_text('Welcome to the Matrix')
    with page.context.expect_page() as tab:
        link.click()
    board = tab.value
    board.set_default_timeout(12000)
    events = watch_bbs_notice(board)
    item = board.get_by_test_id
    expect(board.locator('h1')).to_have_text('BBS')
    expect(board.locator('main')).not_to_contain_text('平文')
    expect(item('bbs-admin')).to_have_count(0)
    if encrypted:
        expect(board.get_by_text('時計の仕組み 観測', exact=True)).to_be_visible()
    item('bbs-new').click()
    title = '試験 ' + ('二' if encrypted else '一')
    item('bbs-title').fill(title)
    body = '月の表面 <img src=x onerror=alert(1)>'
    item('bbs-body').fill(body)
    submit_first_bbs_post(board, url, user, events)
    first = item('bbs-post-1')
    expect(first).to_contain_text('名無しさん')
    expect(first).to_contain_text(body)
    expect(first.locator('img')).to_have_count(0)
    tid = int(re.search(r'thread=(\d+)', board.url)[1])
    if encrypted:
        board.reload(wait_until='domcontentloaded')
    item('bbs-reply-1').click()
    expect(board.locator('main')).not_to_contain_text('平文')
    assert not events
    expect(item('bbs-body')).to_have_value('>>1\n')
    item('bbs-name').fill('旅人')
    item('bbs-body').fill('>>1\n昼の月')
    item('bbs-submit').click()
    expect(item('bbs-post-2')).to_contain_text('旅人')
    expect(item('bbs-post-2').get_by_text('>>1', exact=True)).to_have_attribute('href', '#p1')
    assert events == (['GET'] if encrypted else []) + [('POST', True, False)]
    events.clear()
    settings = dict(enabled=True, interval=3600, web=encrypted)
    with httpx.Client(base_url=url, trust_env=False, headers={'Authorization': 'Bearer ' + user['token']}) as client:
        assert client.get(root).status_code == 403
        assert client.put(root, json=settings).status_code == 403
        thread = client.get(f'{api}/threads/{tid}').raise_for_status()
        assert thread.headers['cache-control'] == 'no-store'
        first, reply = thread.json()['posts']
        for post in (first, reply):
            assert set(post) == {'id', 'number', 'body', 'name', 'created', 'deleted', 'thread_id'}
        path = f"{root}/posts/{reply['id']}/delete"
        assert client.post(path).status_code == 403
        assert client.post(f'{root}/threads/{tid}/close').status_code == 403
        for invalid in ({'plaintext': False}, {'plaintext': True, 'resident_id': 1}, {}):
            response = client.post(api + '/posts', json=dict(title=title, body='TestAccount', **invalid))
            assert response.status_code == 422 and 'TestAccount' not in response.text
        item('bbs-search').click()
        item('bbs-query').fill('月の表面')
        expect(board.locator('main')).not_to_contain_text('平文')
        item('bbs-find').click()
        expect(item(f"bbs-result-{first['id']}")).to_contain_text(title)
        item('bbs-semantic').check()
        item('bbs-query').fill('天体')
        with board.expect_response('**/bbs/search') as search:
            item('bbs-find').click()
        assert search.value.request.post_data_json['semantic']
        item(f"bbs-result-{first['id']}").click()
        expect(item('bbs-post-1')).to_be_visible()
        admin.post(path).raise_for_status()
        admin.post(f'{root}/threads/{tid}/close').raise_for_status()
        assert client.post(api + '/posts', json=dict(thread_id=tid, body='終了', plaintext=True)).status_code == 422
        item('bbs-archive').click()
        item(f'bbs-thread-{tid}').click()
        expect(item('bbs-post-2')).not_to_contain_text('昼の月')
        expect(item('bbs-submit')).to_have_count(0)
    saved = admin.get(root).raise_for_status().json()
    assert not saved['enabled'] and saved['residents'] == 100
    assert saved['vector_bytes'] == saved['posts'] * 4096
    bbs_calls.clear()
    admin.put(root, json=settings).raise_for_status()
    try:
        for _ in range(80):
            stats = admin.get(root).raise_for_status().json()
            if stats['posts'] > saved['posts']:
                break
            time.sleep(0.1)
        assert stats['posts'] == saved['posts'] + 1 and stats['vector_bytes'] == saved['vector_bytes'] + 4096
        assert bbs_calls and all(('web' in choices) == encrypted for choices in bbs_calls)
    finally:
        admin.put(root, json=dict(enabled=False, interval=0, web=False)).raise_for_status()
    item('bbs-list').click()
    generated = '時計の仕組み ' + ('検索' if encrypted else '観測')
    board.get_by_text(generated, exact=True).click()
    expect(item('bbs-post-1')).to_contain_text('名無しさん')
    board.set_viewport_size({'width': 350, 'height': 650})
    assert board.evaluate('document.documentElement.scrollWidth <= innerWidth')
    assert not events
    board.close()
    page.bring_to_front()
    print('PASS: BBS posting, search, archive, access boundaries, idle generation, web policy', encrypted, flush=True)


def open_bbs(browser, url, token):
    page = browser.new_page(locale='ja-JP', viewport={'width': 1280, 'height': 860}, service_workers='block')
    page.route('**/*', lambda r: r.continue_() if r.request.url.startswith(url + '/') else r.abort())
    page.add_init_script('if(window===top){localStorage.token=' + json.dumps(token) + ";localStorage.locale='ja-JP';}")
    page.set_default_timeout(10000)
    page.goto(url + '/bbs', wait_until='domcontentloaded')
    return page


def test_bbs_first_reply(browser, url, admin):
    # Another encrypted account must still confirm, even when first posting via a search result.
    user = create_user(url, admin, 'replying', True)
    page = open_bbs(browser, url, user['token'])
    events = watch_bbs_notice(page)
    item = page.get_by_test_id
    item('bbs-search').click()
    item('bbs-query').fill('時計の仕組み 観測')
    item('bbs-find').click()
    page.get_by_role('link', name='時計の仕組み 観測 >>1').click()
    item('bbs-reply-1').click()
    item('bbs-body').fill('>>1\n時計を観察しました')
    submit_first_bbs_post(page, url, user, events, int(re.search(r'thread=(\d+)', page.url)[1]))
    expect(item('bbs-post-2')).to_contain_text('時計を観察しました')
    page.context.close()
    print('PASS: encrypted BBS confirmation isolated by account, first reply after search', flush=True)


def test_bbs_admin(browser, url, admin):
    # Exercise a distinct account and browser context after the same board was used by both users.
    assert admin.get('/api/v1/bbs/notice').raise_for_status().json() == {'required': False}
    page = open_bbs(browser, url, admin.headers['Authorization'].removeprefix('Bearer '))
    item = page.get_by_test_id
    item('bbs-admin').click()
    expect(item('bbs-enabled')).not_to_be_checked()
    expect(item('bbs-interval')).to_have_value('0')
    item('bbs-interval').fill('10')
    item('bbs-save').click()
    expect(page.get_by_text('保存しました。', exact=True)).to_be_visible()
    assert admin.get('/api/v1/bbs/admin').raise_for_status().json()['interval'] == 10
    item('bbs-list').click()
    page.get_by_text('時計の仕組み 検索', exact=True).click()
    page.on('dialog', lambda d: d.accept())
    item('bbs-delete-1').click()
    expect(item('bbs-post-1')).not_to_contain_text('時の流れ')
    item('bbs-close').click()
    expect(item('bbs-submit')).to_have_count(0)
    page.evaluate('localStorage.removeItem("token")')
    page.evaluate('window.dispatchEvent(new Event("storage"))')
    page.wait_for_url(lambda value: '/bbs' not in value.split('?')[0])
    page.context.close()
    print('PASS: BBS admin, moderation and logout', flush=True)


def test_wait(page, field, admin, encrypted):
    def block(index):
        return admin.post(
            '/api/chat/completions',
            json={
                'id': f'gate-{index}', 'stream': True, 'model': MODEL,
                'messages': [{'role': 'user', 'content': f'QUEUE_GATE_{index}'}],
            },
            timeout=60,
        ).raise_for_status()

    def position():
        response = admin.get('/api/v1/answer-queue', headers={'X-Answer-Id': 'gate-2'}).raise_for_status()
        assert response.headers['cache-control'] == 'no-store'
        return response.json()

    notice = page.get_by_test_id('answer-wait')
    for event in started + finish:
        event.clear()
    with ThreadPoolExecutor(max_workers=3) as pool:
        try:
            jobs = [pool.submit(block, i) for i in (0, 1)]
            for i in (0, 1):
                if not started[i].wait(10):
                    jobs[i].result(timeout=1)
                    raise AssertionError('Missing active stream')
            jobs.append(pool.submit(block, 2))
            for _ in range(100):
                if position() == {'ahead': 0}:
                    break
                time.sleep(0.1)
            assert position() == {'ahead': 0} and not started[2].is_set()
            response = admin.get('/api/v1/system-load').raise_for_status()
            assert response.headers['cache-control'] == 'no-store'
            load = response.json()
            assert set(load) == {'cpu', 'ram', 'gpu', 'vram', 'temperature', 'watts', 'generating', 'waiting'}
            assert (load['generating'], load['waiting']) == (2, 1)
            bbs_calls.clear()
            settings = dict(enabled=True, interval=0, web=False)
            admin.put('/api/v1/bbs/admin', json=settings).raise_for_status()
            other = page.evaluate("""async () => (await fetch('/api/v1/answer-queue', {
                headers: {Authorization: 'Bearer ' + localStorage.token, 'X-Answer-Id': 'gate-2'}
            })).json()""")
            assert other == {'ahead': None}
            for prompt in ('QUEUE_CANCEL', 'QUEUE_RESUME'):
                field.fill(prompt)
                page.wait_for_timeout(400)
                field.press('Control+Enter')
                expect(notice).to_contain_text('1件', timeout=10000)
                if prompt == 'QUEUE_CANCEL':
                    page.get_by_role('button', name='停止', exact=True).last.click()
                    expect(notice).to_have_count(0)
                    field.wait_for()
                    page.wait_for_timeout(900)
            assert not bbs_calls
            settings['enabled'] = False
            admin.put('/api/v1/bbs/admin', json=settings).raise_for_status()
            finish[0].set()
            assert started[2].wait(8)
            expect(notice).to_contain_text('次はあなたの番', timeout=7000)
            finish[1].set()
            expect(page.locator('body')).to_contain_text('QUEUE_ANSWER', timeout=10000)
            expect(notice).to_have_count(0)
        finally:
            for event in finish:
                event.set()
        for job in jobs:
            job.result()
    print('PASS: answer count, cancellation and automatic start', encrypted, flush=True)


def test_esa(page, field, encrypted):
    control = page.get_by_test_id('esa-control').filter(visible=True).first
    toggle = control.get_by_role('checkbox')
    expect(toggle).not_to_be_checked()
    control.get_by_role('button', name='esaの同期状態').click()
    dialog = page.get_by_role('dialog', name='esaの同期情報')
    expect(dialog).to_contain_text('アーカイブ')
    expect(dialog.get_by_text('今すぐ同期')).to_have_count(0)
    dialog.get_by_text('閉じる').click()
    toggle.check()
    field.fill('架空乙さんのコメントの内容を要約して')
    field.press('Control+Enter')
    expect(page.locator('body')).to_contain_text('ESA_RECEIVED', timeout=20000)
    if encrypted:
        link = page.get_by_test_id('vault-sources').last.locator('a').first
        expect(link).to_have_attribute('href', 'https://example.esa.io/posts/1#comment-99')
        expect(link).to_contain_text('WIP')
        page.locator('aside').get_by_text('新しいチャット', exact=True).click()
        expect(toggle).not_to_be_checked()
        page.locator('aside button[title*="ロック"]').first.click()
        expect(toggle).to_be_checked()
        page.get_by_role('button', name='Web検索（検索結果のページも取得）').click()
    else:
        page.get_by_role('button', name=re.compile('ソースの表示を切り替え')).last.click()
        expect(page.get_by_role('button', name=re.compile('ソースを表示.*コメント.*架空乙')).first).to_contain_text('WIP')
        page.wait_for_timeout(650)
        page.reload(wait_until='domcontentloaded')
        field.wait_for()
        expect(toggle).to_be_checked()
        page.locator('#input-menu-button:visible').first.click()
        page.get_by_role('menuitemcheckbox', name='ウェブ検索').click()
        page.get_by_role('button', name='続行', exact=True).click()
    expect(toggle).to_be_checked()
    field.fill('コメントと公開情報を比較して')
    field.press('Control+Enter')
    if encrypted:
        expect(page.locator('#search-consent')).to_contain_text('public fixture')
        expect(page.locator('#search-consent')).not_to_contain_text('ESA_SAMPLE_42')
        page.get_by_role('button', name='OK', exact=True).click()
        expect(page.locator('#search-consent')).to_contain_text('follow up')
        expect(page.locator('#search-consent')).not_to_contain_text('ESA_SAMPLE_42')
        page.get_by_role('button', name='OK（このスレッドでは以後確認しない）', exact=True).click()
        expect(page.locator('body')).to_contain_text('VERIFIED_ROUNDS', timeout=20000)
        expect(page.get_by_test_id('vault-sources').last.locator('a[href*="example.invalid"]')).to_have_count(3)
    expect(page.locator('body')).to_contain_text('BOTH_RECEIVED', timeout=20000)
    toggle.uncheck()
    print('PASS: esa, Web consent and citations', encrypted, flush=True)


def check_local_answer(messages, encrypted):
    """Replay the synthetic offline turn only. No production WebUI, proxy or tool execution."""
    with httpx.Client(base_url='http://127.0.0.1:18081', trust_env=False, timeout=90) as client:
        metrics = client.get('/metrics').raise_for_status().text
        for name in ('requests_processing', 'requests_deferred'):
            if not re.search(rf'^llamacpp:{name} 0(?:\.0+)?$', metrics, re.M):
                raise RuntimeError('Local model busy or metrics unavailable. Retry when idle.')
        response = client.post('/v1/chat/completions', json={
            'model': 'Qwen3.5-122B-A10B',
            'messages': messages,
            'temperature': 0,
            'max_tokens': 512,
            'chat_template_kwargs': {'enable_thinking': False},
        }).raise_for_status()
    choice = response.json()['choices'][0]
    message = choice['message']
    answer = (message.get('content') or '').strip()
    if (
        choice.get('finish_reason') != 'stop' or message.get('tool_calls') or message.get('function_call')
        or not re.search(r'[ぁ-んァ-ン一-龯]', answer)
        or re.search(r'search_web|fetch_url|<tool_call>|^(```|\{)', answer, re.I)
    ):
        raise AssertionError('Expected a complete Japanese answer without a search command')
    print('PASS: real local model, search declined, encrypted =', encrypted, flush=True)


def check_consent_rounds(page, terms, calls):
    original = page.viewport_size
    dialog = page.locator('dialog[open]').filter(has=page.locator('#search-consent'))
    thread = 'OK（このスレッドでは以後確認しない）'
    buttons = [dialog.get_by_role('button', name=name, exact=True) for name in ('キャンセル', 'OK', thread)]
    # Keep the same small window through the jump in query count on round five.
    page.set_viewport_size({'width': 640, 'height': 350})
    for n, queries in enumerate(LAYOUT_QUERIES, 1):
        expect(terms).to_contain_text(queries[-1])
        if n == 6:
            page.set_viewport_size({'width': 400, 'height': 320})
        if n == 8:
            page.set_viewport_size({'width': 640, 'height': 480})
            scale = page.add_style_tag(content=':root { --app-text-scale: 1.5 !important; }')
        if n == 10:
            page.set_viewport_size({'width': 400, 'height': 320})
        # Check before clicking. Playwright would automatically scroll a clipped button into view.
        expect(terms).to_have_js_property('scrollTop', 0)
        for button in buttons:
            expect(button).to_be_in_viewport(ratio=1)
        expect(terms.locator('li')).to_have_text(queries)
        expect(dialog.locator('h2')).to_contain_text(f'{n}回目・{len(queries)}件')
        if n >= 5:
            before = [button.bounding_box() for button in buttons]
            assert terms.evaluate('el => { el.scrollTop = el.scrollHeight; return el.scrollTop > 0; }')
            assert [button.bounding_box() for button in buttons] == before
        assert calls == [['public fixture'], *LAYOUT_QUERIES[:n - 1]]
        buttons[2 if n == 10 else 1].click()
    scale.evaluate('style => style.remove()')
    page.set_viewport_size(original)


def test_web_offer(page, field, encrypted, url):
    if encrypted:
        page.locator('aside').get_by_text('新しいチャット', exact=True).click()
    else:
        page.goto(url, wait_until='domcontentloaded')
    field.wait_for()
    page.wait_for_timeout(650)
    calls = []

    def track(req):
        if req.method == 'POST' and req.url.endswith(('/vault/web', '/vault/standard-web')):
            calls.append(req.post_data_json['queries'])

    page.on('request', track)
    body = page.locator('body')
    offer = page.locator('dialog[data-testid="web-offer"][open]')
    terms = page.locator('dialog[open] #search-consent')
    def send(text):
        field.fill(text)
        page.wait_for_timeout(350)
        field.press('Control+Enter')

    def choose(label):
        expect(offer).to_be_visible(timeout=10000)
        offer.get_by_role('button', name=label, exact=True).click()

    def check_web_answer(expected):
        # Check the actual provider request independently of the simulated answer.
        assert len(web_answers) == 1
        payload = web_answers.pop()
        system = '\n'.join(str(m['content']) for m in payload['messages'] if m['role'] == 'system')
        tools = {t['function']['name'] for t in payload.get('tools') or [] if t.get('type') == 'function'}
        assert MODEL_NOTE in system, 'Non-search part of the stored model instruction was lost'
        assert expected in system and 'Web検索やURL取得を実行できません' in system
        assert 'search_web' not in system and 'fetch_url' not in system
        assert tools.isdisjoint({'search_web', 'fetch_url'})
        return payload['messages']

    send(COMPANY_QUESTION)
    choose('検索せずに回答')
    expect(body).to_contain_text('OFF_CONFIRMED', timeout=12000)
    messages = check_web_answer('Web検索がオフ')
    assert calls == []
    if os.environ.get('LAN_CHAT_REAL_MODEL_CHECK') == '1':
        check_local_answer(messages, encrypted)
    send('このお店の営業時間は？ DEMO_ONCE')
    choose('今回だけ検索する')
    expect(terms).to_contain_text('public fixture')
    assert calls == []
    expect(page.locator('dialog[open]').get_by_text('OK（このスレッドでは以後確認しない）')).to_have_count(0)
    page.get_by_role('button', name='OK', exact=True).click()
    expect(terms).to_contain_text('follow up')
    page.locator('dialog[open]').get_by_role('button', name='キャンセル', exact=True).click()
    expect(body).to_contain_text('ONCE_CONFIRMED', timeout=12000)
    check_web_answer('Web調査は終了')
    assert calls == [['public fixture']]
    send('DEMO_COMMAND')
    choose('検索せずに回答')
    expect(body).not_to_contain_text('should_never_send')
    assert calls == [['public fixture']]
    send('サンプル商事の会社情報を調べてください DEMO_LAYOUT')
    choose('このスレッドでWeb検索を有効にする')
    check_consent_rounds(page, terms, calls)
    expect(body).to_contain_text('LAYOUT_CONFIRMED', timeout=12000)
    check_web_answer('Web調査は終了')
    assert calls == [['public fixture'], *LAYOUT_QUERIES]
    print('PASS: consent buttons in all ten rounds at small sizes and 150% text', encrypted, flush=True)
    # Approval on the last round also covers all searches for the next question.
    send('最新のニュースを調べてください DEMO_THREAD')
    expect(body).to_contain_text('THREAD_CONFIRMED', timeout=12000)
    check_web_answer('Web調査は終了')
    assert calls == [['public fixture'], *LAYOUT_QUERIES, ['public fixture'], ['follow up'], ['final check']]
    send('Web検索せずに回答してください DEMO_REFUSE')
    expect(body).to_contain_text('REFUSAL_CONFIRMED', timeout=12000)
    check_web_answer('Web検索がオフ')
    assert len(calls) == 4 + len(LAYOUT_QUERIES)
    page.remove_listener('request', track)
    print('PASS: web offer, decline, once, pseudo call, thread and refusal', encrypted, flush=True)


def create_user(url, admin, name, encrypted):
    password = secrets.token_urlsafe(32)
    admin.post(
        '/api/v1/auths/add',
        json=dict(username=name, name=name, password=password, role='user', encrypted_storage=encrypted),
    ).raise_for_status()
    with httpx.Client(base_url=url, trust_env=False) as client:
        user = (
            client.post('/api/v1/auths/signin', json=dict(username=name, password=password)).raise_for_status().json()
        )
    if user['role'] != 'user' or user['encrypted_storage'] != encrypted:
        raise RuntimeError('Invalid fixture user')
    return user


def exercise(browser, url, admin, encrypted):
    name = 'encrypted' if encrypted else 'ordinary'
    user = create_user(url, admin, name, encrypted)
    with httpx.Client(base_url=url, trust_env=False, headers={'Authorization': 'Bearer ' + user['token']}) as client:
        assert client.get('/api/v1/vault/limits/schema').status_code in (401, 403)
        assert client.post('/api/v1/vault/esa/sync').status_code == 403
        assert client.post('/api/v1/vault/esa/search', json=dict(proof='0' * 64, question='test')).status_code == 403
        assert 'error' not in client.get('/api/v1/vault/esa/status').raise_for_status().json()
        if not encrypted:
            client.get('/api/models').raise_for_status()
            long_prompt = '見出しの記号を処理するためのテスト用の少し長い文章で動作を確認してください'
            result = client.post(
                '/api/v1/tasks/title/completions',
                json={'model': MODEL, 'messages': [{'role': 'user', 'content': long_prompt}]},
            ).raise_for_status().json()
            assert json.loads(result['choices'][0]['message']['content']) == {'title': long_prompt[:30]}
    page = browser.new_page(locale='ja-JP', viewport={'width': 1360, 'height': 900}, service_workers='block')
    page.route('**/*', lambda route: route.continue_() if route.request.url.startswith(url + '/') else route.abort())
    page.add_init_script(
        'if(window===top){localStorage.token ||= '
        + json.dumps(user['token'])
        + ";localStorage.locale='ja-JP';localStorage.sidebar='true';}"
    )
    page.goto(url, wait_until='domcontentloaded')
    if encrypted:
        secret = secrets.token_urlsafe(25)
        for i in range(2):
            page.locator('form input[type=password]').nth(i).fill(secret)
        page.locator('form button[type=submit]').click()
        page.get_by_test_id('recovery-key').wait_for()
        page.locator('form input[type=checkbox]').check()
        page.locator('form button[type=submit]').click()
    field = page.locator('main #chat-input:enabled' if encrypted else '#chat-input').first
    field.wait_for()
    page.wait_for_timeout(1200)
    label = page.locator('aside span[title]' if encrypted else '#sidebar-webui-name').filter(
        has_text=f'{TEST_NAME} (Open WebUI)'
    )
    expect(label).to_be_visible()
    expect(label).to_have_text(f'{TEST_NAME} (Open WebUI)')
    icon = page.locator('aside img[src="/static/favicon.png"]' if encrypted else '.sidebar-new-chat-icon:visible')
    expect(icon).to_be_visible()
    expect(icon).to_have_attribute('src', '/static/favicon.png')
    expect(icon).to_have_js_property('complete', True)
    if not icon.evaluate('img => img.naturalWidth > 0'):
        raise RuntimeError('Broken sidebar icon')

    tab = page.locator('head link[rel~="icon"]')
    expect(tab).to_have_count(1)
    path = tab.evaluate('el => new URL(el.href).pathname')
    if not path.startswith('/static/favicon-') or not path.endswith('.png'):
        raise RuntimeError('Unexpected tab icon URL')
    if not tab.evaluate("""async el => {
        const img = new Image();
        img.src = el.href;
        await img.decode();
        return img.naturalWidth === 32 && img.naturalHeight === 32;
    }"""):
        raise RuntimeError('Unexpected tab icon dimensions')

    test_load(page, encrypted)
    test_bbs(page, url, admin, user, encrypted)
    if not encrypted:
        # The empty chat renders a different composer from an existing thread.
        first_toggle = page.get_by_test_id('esa-control').filter(visible=True).first.get_by_role('checkbox')
        expect(first_toggle).not_to_be_checked()
        first_toggle.check()
        field.fill('架空乙さんのコメントの内容を要約して')
        with page.expect_request(lambda req: req.url.endswith('/api/chat/completions') and req.method == 'POST') as sent:
            field.press('Control+Enter')
        assert sent.value.post_data_json['features']['esa'] is True
        expect(page.locator('body')).to_contain_text('ESA_RECEIVED', timeout=20000)
        expect(first_toggle).to_be_checked()
        page.goto(url, wait_until='domcontentloaded')
        field.wait_for()
        expect(first_toggle).not_to_be_checked()
        expect(page.get_by_text('架空乙さんのコメントの内容を要約して', exact=True).first).to_be_visible(timeout=10000)
        print('PASS: esa on the first message and reset on new chat', flush=True)

    def ask(q, expected):
        field.fill(q)
        page.wait_for_timeout(450)
        field.press('Control+Enter')
        expect(page.locator('body')).to_contain_text(expected, timeout=20000)

    toggle = page.get_by_test_id('esa-control').filter(visible=True).first.get_by_role('checkbox')
    expect(toggle).not_to_be_checked()
    title_calls.clear()
    ask(TITLE_PROMPT, 'SERVICE_ONLY')
    if encrypted:
        expect(page.locator('aside')).to_contain_text(TITLE_PROMPT)
        assert not title_calls
    else:
        expect(page.get_by_text(TITLE, exact=True).first).to_be_visible(timeout=10000)
        assert title_calls == [(True, {'enable_thinking': False}, 96)]
    print('PASS: title settings isolated from answers', encrypted, flush=True)
    toggle.check()
    ask('このサービスのGPUは何ですか？', 'SERVICE_WITH_ARTICLE')
    calendar_calls.clear()
    ask(CALENDAR, '全2件です')
    expect(page.locator('body')).to_contain_text('最終同期')
    for number, title in [(3, '試験用の手引き'), (4, '架空の観測記録')]:
        link = page.locator(f'a[href="https://example.esa.io/posts/{number}"]').last
        expect(link).to_contain_text(title)
    assert not calendar_calls, 'A direct listing reached the model'
    print('PASS: complete calendar listing without inference', encrypted, flush=True)
    privacy_calls.clear()
    for count, enabled in enumerate((True, False), 1):
        toggle.set_checked(enabled)
        field.fill(PRIVACY)
        page.wait_for_timeout(450)
        field.press('Control+Enter')
        expect(page.get_by_text('【操作ガイド】保存とプライバシー', exact=False)).to_have_count(count, timeout=15000)
        expect(page.locator('body')).to_contain_text(
            '保存データだけでは管理者も本文を読めません' if encrypted else 'WebUIの管理者は保存された通常チャットを閲覧できます'
        )
        field.wait_for()
    assert not privacy_calls, 'Privacy help reached a model or embedding provider'
    print('PASS: privacy by account with esa enabled and disabled', encrypted, flush=True)
    # Keep earlier citation numbering and thread consent out of the next scenario.
    if encrypted:
        page.locator('aside').get_by_text('新しいチャット', exact=True).click()
    else:
        page.goto(url, wait_until='domcontentloaded')
    field.wait_for()
    expect(toggle).not_to_be_checked()
    print('PASS: service facts with and without esa', encrypted, flush=True)

    ask(
        'このチャットの右上にある「ロック」はどういうものですか？',
        '別のタブや端末は個別に' if encrypted else '暗号化チャット専用',
    )
    test_wait(page, field, admin, encrypted)
    upload = (
        page.locator('main input[type=file]').last if encrypted else page.locator('input[type=file][multiple]').last
    )
    upload.set_input_files({'name': 'evidence.txt', 'mimeType': 'text/plain', 'buffer': EVIDENCE.encode()})
    expect(page.locator('body')).to_contain_text('evidence.txt')
    ask(QUESTION, MARKER)
    field.wait_for()
    if encrypted:
        expect(page.locator('[data-role=assistant]').last).to_contain_text(MARKER)
    test_esa(page, field, encrypted)
    test_web_offer(page, field, encrypted, url)
    if encrypted:
        page.get_by_role('button', name='ロック', exact=True).click()
        page.locator('form input[type=password]').fill(secret)
        page.locator('form button[type=submit]').click()
        field.wait_for()
        ask('このチャットで改行するには？', 'Shift+Enter')
        destination = '#enter-key-behavior-label-control'
    else:
        ask('このアカウントを暗号化するには管理者の承認が必要ですか？', '管理者権限は不要')
        destination = 'a[href="/?setup-encryption=1"]'
    page.get_by_test_id('guide-links').get_by_role('button').last.click()
    page.locator(destination).first.wait_for()
    page.context.close()
    print(f'PASS: {name} browser and settings', flush=True)


if __name__ == '__main__':
    with staging_server(Path(sys.argv[1]).resolve()) as url, sync_playwright() as p:
        shells = sorted(
            Path.home().glob(
                '.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell'
            )
        )
        executable = os.environ.get('LAN_CHAT_CHROMIUM') or (str(shells[-1]) if shells else None)
        browser = p.chromium.launch(
            executable_path=executable, args=['--no-proxy-server', '--disable-background-networking']
        )
        try:
            with httpx.Client(base_url=url, trust_env=False) as admin:
                account = (
                    admin.post(
                        '/api/v1/auths/signup',
                        json=dict(username='testadmin', name='Test', password=secrets.token_urlsafe(32)),
                    )
                    .raise_for_status()
                    .json()
                )
                admin.headers['Authorization'] = 'Bearer ' + account['token']
                schema = admin.get('/api/v1/vault/limits/schema').raise_for_status().json()
                assert schema['queries']['minimum'] == schema['totalQueries']['minimum'] == 0
                assert schema['webRounds']['maximum'] == 10
                assert schema['searchParallel']['default'] == 3
                assert admin.post('/api/v1/vault/esa/sync').raise_for_status().json()['queued']
                assert admin.get('/api/v1/vault/esa/status').raise_for_status().json()['pending']
                grant = dict(principal_type='user', principal_id='*', permission='read')
                admin.post(
                    '/api/v1/models/create',
                    json=dict(id=MODEL, name=MODEL, meta={}, params={'system': MODEL_SYSTEM}, access_grants=[grant]),
                ).raise_for_status()
                for encrypted in (False, True):
                    exercise(browser, url, admin, encrypted)
                test_bbs_first_reply(browser, url, admin)
                test_bbs_admin(browser, url, admin)
        finally:
            browser.close()
