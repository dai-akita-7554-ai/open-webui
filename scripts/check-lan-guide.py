"""Exercise the built UI against an ephemeral WebUI, model stub and empty local DB."""

import json
import os
import re
import secrets
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
from playwright.sync_api import expect, sync_playwright

from check_lab import check_lab, seed_lab
from check_local_images import mock_local_images
from check_writing import check_writing, check_writing_migration, setup_vault, writing_response

# Hold two streams past their response headers, then admit the third.
started = [threading.Event() for _ in range(3)]
finish = [threading.Event() for _ in range(3)]
vault_finish = [threading.Event() for _ in range(5)]
MODEL = 'Mistral-5-Nano-Preview'
OLD_MODEL = 'Qwen3.5-122B-A10B'
OLD_QUESTION = '雪が白い理由は？'
previous_requests = []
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
PDF_SUMMARY = '雪の研究の内容を簡潔にまとめてください。'
PDF_CITATIONS = '参考文献のうち本文中で引用されていないものを調べ、該当する英語の文献名を日本語の文で答えてください。'
PDF_REMOVED = 'ここからは資料なしで回答してください。'
pdf_calls = []
RESEARCH_QUESTION = '引用文献を取得して、本文の主張が原著と整合するか照合してください。'
RESEARCH_DOI = '10.9999/example.demo'
DOI_SUMMARY = f'{RESEARCH_DOI} の論文を要約してください。'
RETRY_DOI = '10.9999/example.retry'
RETRY_SUMMARY = f'https://doi.org/{RETRY_DOI} の論文を要約してください。'
LOCAL_SUMMARY = '添付資料を要約してください。'
FETCH_REFERENCES = '添付論文の参考文献を取得してください。'
REFERENCE_PAGE = 'https://example.invalid/3'


class ModelHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        if self.path == '/props':
            props = dict(model_alias=MODEL, total_slots=2, default_generation_settings={'n_ctx': 65536})
            self.wfile.write(json.dumps(props).encode())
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
                view = json.loads(payload['messages'][-1]['content'])
                assert '記事のあるスレ' not in str(payload) and 'followup_titles' not in view
                latest = view['最近の書き込み']
                if 'web' in choices and latest and latest[0]['title'] == '時計の仕組み 検索':
                    data = dict(action='post', thread_id=latest[0]['thread_id'], number=0, query='')
                elif 'web' in choices and 'PUBLIC_SAMPLE_42' not in str(payload):
                    data = dict(action='web', thread_id=0, number=0, query='public fixture')
                else:
                    data = dict(action='new', thread_id=0, number=0, query='')
            elif 'POSTED_PAGE_DETAIL' in str(payload):
                data = dict(title='', name='', body='リンク先の時計は振り子式なんですね。', source=1)
            else:
                suffix = '検索' if 'PUBLIC_SAMPLE_42' in str(payload) else '観測'
                data = dict(title='時計の仕組み ' + suffix, name='', body='時の流れを考える ' + suffix)
                if 'source' in schema:
                    assert 'PUBLIC_SAMPLE_42' in str(payload)
                    data['source'] = 1
            result = {'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(data)}}]}
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(json.dumps(result).encode())

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.path == '/tokenize':
            # Deterministic one-token-per-character limit, independent of the actual local tokenizer.
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps({'tokens': [1] * len(payload['content'])}).encode())
            return
        if payload.get('model') == 'Qwen3-Embedding-0.6B' or (
            payload.get('model') == MODEL and (payload.get('response_format') or {}).get('schema')
        ):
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
            elif payload['messages'][0]['content'].startswith('資料調査の検索計画。'):
                text = json.dumps({'queries': []})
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
            if OLD_QUESTION in prompt:
                previous_requests.append(payload.get('model'))
                text = f'引き継ぎ後の回答{len(previous_requests)}'
            if any(question in current for question in (PDF_SUMMARY, PDF_CITATIONS, PDF_REMOVED)):
                pdf_calls.append(payload['messages'])
                text = '架空の測定結果を報告した資料です。'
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
            if RESEARCH_QUESTION in prompt:
                # A long source must reach the answering model past both former Web excerpt limits.
                if 'ORIGINAL_START' in prompt and 'ORIGINAL_END' in prompt and 'DRAFT_SAMPLE' in prompt:
                    text = 'RESEARCH_VERIFIED [1]'
                elif 'ORIGINAL_START' not in prompt:
                    text = 'RECHECK_DECLINED' if 'DEMO_RECHECK' in current else 'RESEARCH_DECLINED'
            if REFERENCE_PAGE in current and 'PAGE_DIRECT_ONLY' in prompt:
                text = 'REFERENCE_VERIFIED [1]'
            latest = next((str(m['content']) for m in reversed(payload['messages']) if m['role'] == 'user'), '')
            if DOI_SUMMARY in latest:
                web_answers.append(payload)
                if 'ORIGINAL_START' in prompt and 'ORIGINAL_END' in prompt:
                    text = 'DOI_FULL_PAPER [1]'
                elif 'Web検索がオフ' in prompt:
                    text = 'DOI_OFFLINE'
            if RETRY_SUMMARY in latest and 'MANUSCRIPT_RESULTS' in prompt and 'ABSTRACT_ONLY' not in prompt:
                text = 'DOI_MANUSCRIPT [1]'
            if LOCAL_SUMMARY in latest and 'Web検索がオフ' in prompt:
                text = 'LOCAL_SUMMARY_ONLY'
            if FETCH_REFERENCES in latest and 'ORIGINAL_START' not in prompt:
                text = 'DOI_FROM_ATTACHMENT_DECLINED'
        elif 'Decide whether this request needs fresh public web evidence' in prompt:
            text = 'YES'
        text = writing_response(payload) or text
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
            gate = re.search(r'VAULT_GATE_([0-4])', current)
            if gate:
                index = int(gate[1])
                assert prompt.count('VAULT_GATE_') == 1, 'Unexpected history from a different vault chat'
                partial = 'Web検索はオフです。' if index == 3 else f'VAULT_REPLY_{index}'
                result.update(object='chat.completion.chunk', choices=[{'index': 0, 'delta': {'content': partial}}])
                self.wfile.write(f'data: {json.dumps(result)}\n\n'.encode())
                assert vault_finish[index].wait(45)
                text = '外部情報を確認していません。' if index == 3 else ' complete'
            if 'QUEUE_RESUME' in str(payload['messages'][-1]['content']):
                text = 'QUEUE_ANSWER'
            # Standard chat supplies file IDs to the model. Vault chat sends the extracted text.
            delta = text if isinstance(text, dict) else {'content': text}
            file = re.search(r'<file [^>]*\bid="([^"]+)"[^>]*name="(?:evidence|citation)\.txt"', prompt)
            if (task or RESEARCH_QUESTION in prompt) and file and not any(
                m['role'] == 'tool' for m in payload['messages']
            ):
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
                LAN_CHAT_MATRIX_DIR=str(Path(scratch).resolve() / 'relocated'),
                STATIC_DIR=scratch + '/static',
                FRONTEND_BUILD_DIR=str(stage / 'build'),
                ENV='prod',
                WEBUI_SECRET_KEY=secrets.token_hex(32),
                WEBUI_AUTH='true',
                ENABLE_SIGNUP='false',
                LAN_CHAT_BROWSER_FIXTURE='synthetic',
                LAN_CHAT_MAIN_MODEL=MODEL,
                LAN_CHAT_FAST_TITLE_MODEL=MODEL,
                LAN_CHAT_QUEUE_SLOTS='2',
                LAN_CHAT_LOCAL_GPU='true',
                LAN_CHAT_BBS_MODEL_PORT=str(model.server_port),
                LAN_CHAT_BBS_EMBED_PORT=str(model.server_port),
                LAN_CHAT_MAKAI_AUTO='false',
                LAN_CHAT_IMAGE_DIR=scratch + '/local-models',
                LAN_CHAT_SERVICE_NAME='Sample Assistant',
                LAN_CHAT_MACHINE='FIXTURE_MACHINE',
                ESA_ENABLED='true',
                ESA_DIR=scratch + '/data',
                ESA_EMBED_URL=f'http://127.0.0.1:{model.server_port}/v1/embeddings',
                ESA_EMBED_MODEL='fixture',
                ENABLE_WEB_SEARCH='true',
                ENABLE_WEB_SEARCH_CONFIRMATION='true',
                WEB_SEARCH_ENGINE='duckduckgo',
                LAN_CHAT_TAVILY_KEY_FILE=str(Path(scratch) / 'absent-fixture-key'),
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
                    assert client.post('/api/v1/vault/context-size', json={}).status_code in (401, 403)
                    assert client.post('/api/v1/vault/styles', json={}).status_code in (401, 403)
                    assert client.get('/api/v1/system-load').status_code in (401, 403)
                    public = client.get('/api/config').raise_for_status().json()
                    assert 'lan_chat_model' not in public
                    features = public['features']
                    assert features['bbs'] and features['browser_session_idle_timeout'] == -1
                    assert not features['lab']
                    seed_lab(env['HOME'])
                    assert client.get('/api/config').raise_for_status().json()['features']['lab']
                    assert not client.get('/api/v1/bbs/threads').raise_for_status().json()['items']
                    assert client.get('/api/v1/bbs/admin').status_code in (401, 403)
                    assert client.get('/api/v1/makai/admin').status_code in (401, 403)
                    assert client.get('/api/v1/makai/status').raise_for_status().json()['enabled']
                    # An isolated fixture bypasses the scheduled writer. No human publication endpoint.
                    paper = Path(env['LAN_CHAT_MATRIX_DIR']) / 'makai.sqlite3'
                    assert not (Path(scratch) / 'data/matrix').exists()
                    assert (Path(scratch) / 'data/.matrix-location').is_file()
                    with closing(sqlite3.connect(paper.as_uri() + '?mode=rw', uri=True)) as db, db:
                        picture = (stage / 'static/assets/welcome.webp').read_bytes()
                        # One more entry than a full page, so omission of the cursor repeats the first page.
                        db.executemany(
                            "INSERT INTO issues(day,state,title,category,body,caption,picture) "
                            "VALUES (?, 'public', ?, '文化', '過去の記事です。', '空の様子', ?)",
                            [(f'2025-12-{day:02}', f'夜空の観察記録 第{day}回', picture) for day in range(1, 13)],
                        )
                        db.execute(
                            "INSERT INTO issues(day,state,title,category,body,caption,picture) "
                            "VALUES ('2026-01-02','public','月が二度寝','社会','本日の夜は順延。','月の様子',?)",
                            (picture,),
                        )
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
    expect(panel.get_by_test_id('makai-link')).to_be_visible()
    expect(panel.get_by_test_id('lab-link')).to_be_visible()
    expect(panel.get_by_test_id('makai-link')).to_have_text('魔界ブログ')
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


def watch_bbs(board, *, moderation=False):
    failures = []

    def prompt(dialog):
        if moderation and dialog.type == 'confirm' and ('削除しますか' in dialog.message or '過去ログ' in dialog.message):
            dialog.accept()
            return
        failures.append('unexpected dialog')
        dialog.dismiss()

    def request(req):
        if req.url.startswith('https://example.invalid/'):
            failures.append('automatic external link request')
        if any(path in req.url for path in ('/api/v1/auths/', '/api/v1/users/user/settings', '/ws/socket.io')):
            failures.append('chat session bootstrap')
        path = re.split('/api/v1/(?:bbs|makai)/', req.url)[-1]
        if path == req.url and not req.url.endswith('/api/config'):
            return
        headers = req.all_headers()
        if 'authorization' in headers or 'cookie' in headers:
            failures.append('chat credentials')
        if 'x-bbs-admin' in headers and (not path.startswith('admin') or path == 'admin/login'):
            failures.append('unexpected admin credentials')
        if path == 'notice':
            failures.append('obsolete post notice')

    board.on('dialog', prompt)
    board.on('request', request)
    return failures


def submit_bbs_post(board):
    expect(board.locator('main')).not_to_contain_text('平文')
    with board.expect_response('**/bbs/posts') as submitted:
        board.get_by_test_id('bbs-submit').click()
    assert submitted.value.ok
    data = submitted.value.request.post_data_json
    assert data['plaintext'] is True and 'confirm_plaintext' not in data


def test_bbs(page, url, admin, user, encrypted):
    api = '/api/v1/bbs'
    root = api + '/admin'
    link = page.get_by_test_id('bbs-link').filter(visible=True)
    expect(link).to_have_text('Welcome to the Matrix')
    with page.context.expect_page() as tab:
        link.click()
    board = tab.value
    board.set_default_timeout(12000)
    board.route('https://example.invalid/**', lambda route: route.abort())
    failures = watch_bbs(board)
    item = board.get_by_test_id
    expect(board.locator('h1')).to_have_text('BBS')
    expect(board.locator('main')).not_to_contain_text('平文')
    expect(item('bbs-admin')).to_be_visible()
    if encrypted:
        expect(board.get_by_text('時計の仕組み 観測', exact=True)).to_be_visible()
    item('bbs-new').click()
    title = '試験 ' + ('二' if encrypted else '一')
    item('bbs-title').fill(title)
    source = 'https://example.invalid/' + 'moon-' * 25 + '?x=1&y=2'
    body = '月の表面 <img src=x onerror=alert(1)>\n' + source
    item('bbs-body').fill(body)
    submit_bbs_post(board)
    first = item('bbs-post-1')
    expect(first).to_contain_text('名無しさん')
    expect(first).to_contain_text(body)
    expect(first.locator('img')).to_have_count(0)
    link = first.locator('.message a')
    expect(link).to_have_text(source)
    expect(link).to_have_attribute('href', source)
    expect(link).to_have_attribute('target', '_blank')
    assert {'noopener', 'noreferrer'} <= set(link.get_attribute('rel').split())
    expect(item('bbs-web-stats')).to_have_count(0)
    board.set_viewport_size({'width': 350, 'height': 650})
    assert board.locator('main').evaluate('el => el.scrollWidth <= el.clientWidth')
    tid = int(re.search(r'thread=(\d+)', board.url)[1])
    if encrypted:
        board.reload(wait_until='domcontentloaded')
    item('bbs-reply-1').click()
    expect(item('bbs-close')).to_have_count(0)
    expect(item('bbs-delete-1')).to_have_count(0)
    expect(item('bbs-body')).to_have_value('>>1\n')
    item('bbs-name').fill('旅人')
    item('bbs-body').fill('>>1\n昼の月')
    submit_bbs_post(board)
    expect(item('bbs-post-2')).to_contain_text('旅人')
    expect(item('bbs-post-2').get_by_text('>>1', exact=True)).to_have_attribute('href', '#p1')
    settings = dict(enabled=True, interval=3600, web=encrypted)
    with httpx.Client(base_url=url, trust_env=False, headers={'Authorization': 'Bearer ' + user['token']}) as client:
        assert client.get(root).status_code in (401, 403)
        assert client.put(root, json=settings).status_code in (401, 403)
        thread = client.get(f'{api}/threads/{tid}').raise_for_status()
        assert thread.headers['cache-control'] == 'no-store'
        first, reply = thread.json()['posts']
        for post in (first, reply):
            assert set(post) == {'id', 'number', 'body', 'name', 'created', 'deleted', 'thread_id'}
        path = f"{root}/posts/{reply['id']}/delete"
        assert client.post(path, json={}).status_code in (401, 403)
        assert client.post(f'{root}/threads/{tid}/close', json={}).status_code in (401, 403)
        for invalid in ({'plaintext': False}, {'plaintext': True, 'resident_id': 1}, {}):
            response = client.post(api + '/posts', json=dict(title=title, body='TestAccount', **invalid))
            assert response.status_code == 422 and 'TestAccount' not in response.text
        item('bbs-search').click()
        item('bbs-query').fill('月の表面')
        expect(board.locator('main')).not_to_contain_text('平文')
        item('bbs-find').click()
        hit = item(f"bbs-result-{first['id']}")
        expect(hit).to_contain_text(title)
        expect(hit.locator('..').locator('.message a')).to_have_attribute('href', source)
        item('bbs-semantic').check()
        item('bbs-query').fill('天体')
        with board.expect_response('**/bbs/search') as search:
            item('bbs-find').click()
        assert search.value.request.post_data_json['semantic']
        item(f"bbs-result-{first['id']}").click()
        expect(item('bbs-post-1')).to_be_visible()
        admin.post(path, json={}).raise_for_status()
        admin.post(f'{root}/threads/{tid}/close', json={}).raise_for_status()
        assert client.post(api + '/posts', json=dict(thread_id=tid, body='終了', plaintext=True)).status_code == 422
        item('bbs-archive').click()
        item(f'bbs-thread-{tid}').click()
        expect(item('bbs-post-2')).not_to_contain_text('昼の月')
        expect(item('bbs-submit')).to_have_count(0)
    saved = admin.get(root).raise_for_status().json()
    assert not saved['enabled'] and saved['residents'] == 200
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
        web = int(settings['web'])
        assert {k: n - saved['web24'][k] for k, n in stats['web24'].items()} == dict(
            visits=1, searches=web, successes=web, failures=0, pages=web, used=web, links=web
        )
    finally:
        admin.put(root, json=dict(enabled=False, interval=0, web=False)).raise_for_status()
    item('bbs-list').click()
    generated = '時計の仕組み ' + ('検索' if encrypted else '観測')
    board.get_by_text(generated, exact=True).click()
    expect(item('bbs-post-1')).to_contain_text('名無しさん')
    links = item('bbs-post-1').locator('.message a')
    if encrypted:
        expect(links).to_have_attribute('href', 'https://example.invalid/0')
        admin.put(root, json=settings).raise_for_status()
        try:
            for _ in range(80):
                after = admin.get(root).raise_for_status().json()
                if after['posts'] > stats['posts']:
                    break
                time.sleep(0.1)
            assert {k: n - stats['web24'][k] for k, n in after['web24'].items()} == dict(
                visits=1, searches=1, successes=1, failures=0, pages=1, used=1, links=0
            )
            board.reload(wait_until='domcontentloaded')
            expect(item('bbs-post-2')).to_contain_text('リンク先の時計は振り子式なんですね。')
            expect(item('bbs-post-2').locator('.message a')).to_have_count(0)
        finally:
            admin.put(root, json=dict(enabled=False, interval=0, web=False)).raise_for_status()
    else:
        expect(links).to_have_count(0)
    assert board.evaluate('document.documentElement.scrollWidth <= innerWidth')
    assert not failures
    board.close()
    page.bring_to_front()
    print('PASS: BBS posting, search, archive, access boundaries, idle generation, web policy', encrypted, flush=True)


def open_bbs(browser, url, credentials=None, *, with_clock=False):
    page = browser.new_page(locale='ja-JP', viewport={'width': 1280, 'height': 860}, service_workers='block')
    if with_clock:
        page.clock.install()
    page.route('**/*', lambda r: r.continue_() if r.request.url.startswith(url + '/') else r.abort())
    if credentials:
        login = page.request.post(url + '/api/v1/auths/signin', data=credentials, headers={'Origin': url})
        assert login.ok and not login.json().get('token')
        assert page.request.get(url + '/api/v1/auths/').ok
    page.set_default_timeout(10000)
    page.goto(url + '/bbs', wait_until='domcontentloaded')
    return page


def login_bbs(page, credentials):
    item = page.get_by_test_id
    expect(item('bbs-login')).to_be_visible()
    expect(item('bbs-enabled')).to_have_count(0)
    expect(item('bbs-web-stats')).to_have_count(0)
    item('bbs-username').fill(credentials['username'])
    item('bbs-password').fill(credentials['password'])
    with page.expect_response('**/bbs/admin/login') as response:
        item('bbs-login').click()
    assert response.value.ok and response.value.headers['cache-control'] == 'no-store'
    assert 'set-cookie' not in response.value.all_headers()
    session = response.value.json()
    assert set(session) == {'token'} and session['token']
    expect(item('bbs-enabled')).to_be_visible()
    for value in (credentials['password'], session['token']):
        assert not page.evaluate('s => JSON.stringify([localStorage, sessionStorage]).includes(s)', value)
    return {'X-BBS-Admin': session['token']}


def test_bbs_login_link(browser, url):
    page = browser.new_page(locale='ja-JP', service_workers='block')
    page.context.route('**/*', lambda r: r.continue_() if r.request.url.startswith(url + '/') else r.abort())
    page.goto(url + '/auth', wait_until='domcontentloaded')
    username = page.locator('#username')
    username.fill('guest')
    link = page.get_by_test_id('bbs-login-link')
    blog = page.get_by_test_id('makai-login-link')
    lab = page.get_by_test_id('lab-login-link')
    expect(link).to_have_text('Welcome to the Matrix')
    expect(link).to_have_attribute('href', '/bbs')
    expect(link).to_have_attribute('target', '_blank')
    assert {'noopener', 'noreferrer'} <= set(link.get_attribute('rel').split())
    for width, height in ((1280, 860), (390, 760)):
        page.set_viewport_size({'width': width, 'height': height})
        expect(link).to_be_visible()
        expect(link).to_be_in_viewport(ratio=1)
        expect(blog).to_be_in_viewport(ratio=1)
        expect(lab).to_be_in_viewport(ratio=1)
        assert lab.bounding_box()['x'] > blog.bounding_box()['x']
        assert blog.bounding_box()['x'] > link.bounding_box()['x']
        form = page.locator('#auth-login-card form').bounding_box()
        assert link.bounding_box()['y'] >= form['y'] + form['height']
    with page.context.expect_page() as tab:
        link.click()
    board = tab.value
    expect(board.get_by_test_id('bbs-new')).to_be_visible()
    assert board.evaluate("window.opener === null && document.referrer === ''")
    expect(page).to_have_url(url + '/auth')
    expect(username).to_have_value('guest')
    assert page.evaluate('localStorage.getItem("token")') is None
    config = page.request.get(url + '/api/config').json()
    test_makai(page)
    check_lab(page)
    config['features']['bbs'] = False
    page.route('**/api/config', lambda route: route.fulfill(json=config))
    page.reload(wait_until='domcontentloaded')
    expect(username).to_be_visible()
    expect(link).to_have_count(0)
    expect(blog).to_have_count(0)
    expect(lab).to_be_visible()
    config['features']['lab'] = False
    page.reload(wait_until='domcontentloaded')
    expect(username).to_be_visible()
    expect(lab).to_have_count(0)
    page.context.close()
    print('PASS: desktop and mobile guest BBS and blog links on sign-in, hidden when disabled', flush=True)


def test_makai(page, encrypted=None):
    guest = encrypted is None
    link = page.get_by_test_id('makai-login-link' if guest else 'makai-link').filter(visible=True)
    expect(link).to_have_text('魔界ブログ')
    expect(link).to_have_attribute('href', '/makai')
    expect(link).to_have_attribute('target', '_blank')
    assert {'noopener', 'noreferrer'} <= set(link.get_attribute('rel').split())
    with page.context.expect_page() as tab:
        link.click()
    blog = tab.value
    failures = watch_bbs(blog)
    expect(blog.locator('header h1')).to_have_text('魔界ブログ')
    expect(blog).to_have_title('魔界ブログ')
    expect(blog.locator('header svg, header img')).to_have_count(0)
    expect(blog.locator('header')).not_to_contain_text('正午')
    assert blog.evaluate("window.opener === null && document.referrer === ''")
    previews = blog.locator('article.preview')
    expect(previews).to_have_count(12)
    headline = previews.first.locator('h2 a')
    expect(headline).to_have_text('月が二度寝')
    expect(previews.first.get_by_text('続きを読む')).to_be_visible()
    expect(previews.first.locator('img')).to_be_visible()
    previews.first.locator('img').evaluate('img => img.decode()')
    older = blog.get_by_role('button', name='以前の記事を読み込む')
    older.click()
    expect(previews).to_have_count(13)
    expect(previews.last.locator('h2')).to_have_text('夜空の観察記録 第1回')
    expect(older).to_have_count(0)
    expect(blog.locator('textarea')).to_have_count(0)
    blog.set_viewport_size({'width': 390, 'height': 760})
    assert blog.locator('main').evaluate('el => el.scrollWidth <= el.clientWidth')
    headline.click()
    expect(blog.locator('textarea')).to_be_visible()
    expect(blog.locator('article')).to_contain_text('本日の夜は順延。')
    expect(blog.locator('article img')).to_be_visible()
    blog.locator('article img').evaluate('img => img.decode()')
    assert not blog.get_by_role('button', name='記事を削除').count()
    assert blog.locator('main').evaluate('el => el.scrollWidth <= el.clientWidth')

    def submit_comment(body):
        blog.locator('textarea').fill(body)
        with blog.expect_response('**/makai/articles/*/comments') as posted:
            blog.get_by_role('button', name='書き込む', exact=True).click()
        assert posted.value.ok and posted.value.request.post_data_json['plaintext'] is True
        no = posted.value.json()['no']
        expect(blog.locator(f'#c{no}')).to_contain_text(body)
        return no

    body = '夜が待ち遠しいです。' if guest else '<img src="https://example.invalid/news"> 夕方も延期ですか'
    parent = submit_comment(body)
    # A long unrelated post separates the parent from the form. An inline mention stays in place.
    other = submit_comment(f'時報 >>{parent}\n' + '\n'.join(f'{hour}時' for hour in range(24)))
    blog.locator(f'#c{parent}').get_by_role('button', name='返信').click()
    expect(blog.locator('textarea')).to_have_value(f'>>{parent}\n')
    blog.locator('#comment-form input').fill('夜明け' * 13)
    reply = submit_comment(f'>>{parent}\n明日の朝は定刻です。\nたぶん。')
    thread = blog.locator(f'#c{parent} + #c{reply}')
    expect(thread).to_be_in_viewport()
    expect(thread.locator('a')).to_have_attribute('href', f'#c{parent}')
    expect(blog.locator(f'#c{reply} + #c{other}')).to_have_count(1)
    for width in (390, 1280):
        blog.set_viewport_size({'width': width, 'height': 760})
        assert thread.evaluate('el => el.offsetLeft > el.previousElementSibling.offsetLeft')
        assert blog.locator('main').evaluate('el => el.scrollWidth <= el.clientWidth')
    expect(blog.locator('.comment img')).to_have_count(0)
    thread.locator('a').click()
    expect(blog.locator(f'#c{parent}')).to_be_in_viewport()
    blog.get_by_role('link', name='過去記事', exact=True).click()
    blog.get_by_label('分類').select_option('社会')
    blog.get_by_label('年月').select_option('2026-01')
    blog.get_by_label('記事を検索').fill('二度寝')
    with blog.expect_response('**/makai/articles/search') as found:
        blog.get_by_role('button', name='検索').click()
    assert found.value.request.post_data_json['q'] == '二度寝'
    expect(blog.locator('.result')).to_contain_text('月が二度寝')
    blog.locator('.result').click()
    expect(blog.locator('article')).to_contain_text('本日の夜は順延。')
    expect(thread).to_have_count(1)
    assert not failures, failures
    blog.close()
    account = 'guest' if guest else 'encrypted' if encrypted else 'normal'
    print('PASS: public blog, article list and detail, archive, image and comments', account, flush=True)


def test_makai_admin(browser, url, credentials):
    blog = browser.new_page(locale='ja-JP', viewport={'width': 390, 'height': 760}, service_workers='block')
    blog.context.route('**/*', lambda r: r.continue_() if r.request.url.startswith(url + '/') else r.abort())
    blog.goto(url + '/makai?view=admin', wait_until='domcontentloaded')
    blog.get_by_label('ユーザー名').fill(credentials['username'])
    blog.get_by_label('パスワード').fill(credentials['password'])
    blog.get_by_role('button', name='ログイン', exact=True).click()
    form = blog.locator('form')
    expect(form).to_contain_text('毎日50%ずつ')
    expect(form).to_contain_text('使える候補がないときは完全創作に切り替えます')
    expect(form.get_by_role('checkbox')).not_to_be_checked()
    assert blog.locator('main').evaluate('el => el.scrollWidth <= el.clientWidth')
    with blog.expect_response('**/bbs/admin/logout') as logout:
        blog.get_by_role('button', name='管理を終了').click()
    assert logout.value.ok
    expect(blog.get_by_label('ユーザー名')).to_be_visible()
    blog.context.close()
    print('PASS: blog admin, daily draw and fallback, mobile layout, logout', flush=True)


def test_bbs_admin_entry(browser, url, credentials):
    chat = browser.new_page(locale='ja-JP', viewport={'width': 1360, 'height': 860}, service_workers='block')
    chat.context.route('**/*', lambda r: r.continue_() if r.request.url.startswith(url + '/') else r.abort())
    chat.goto(url + '/auth', wait_until='domcontentloaded')
    chat.locator('#username').fill(credentials['username'])
    chat.locator('#password').fill(credentials['password'])
    with chat.expect_response('**/auths/signin') as login:
        chat.locator('#auth-login-card form button[type=submit]').click()
    assert login.value.json()['role'] == 'admin'
    link = chat.get_by_test_id('bbs-link').filter(visible=True)
    expect(link).to_be_visible(timeout=20000)
    chat.keyboard.press('Escape')
    # The new tab must work even if the shared chat config request would fail.
    chat.context.route('**/api/config', lambda r: r.fulfill(status=503, json={}))
    with chat.context.expect_page() as tab:
        link.click()
    board = tab.value
    item = board.get_by_test_id
    expect(item('bbs-list')).to_be_visible()
    expect(item('bbs-logout')).to_have_count(0)
    board.route('**/api/config', lambda r: r.fulfill(json={'features': {}}))
    board.reload(wait_until='domcontentloaded')
    expect(item('bbs-new')).to_be_visible()
    item('bbs-admin').click()
    expect(item('bbs-login')).to_be_visible()
    # A disabled board and an unreachable board must not give the same message.
    board.route('**/bbs/status', lambda r: r.fulfill(json={'enabled': False, 'name': TEST_NAME}), times=1)
    board.reload(wait_until='domcontentloaded')
    expect(board.get_by_text('現在この掲示板は利用できません。', exact=True)).to_be_visible()
    expect(item('bbs-login')).to_have_count(0)
    board.route('**/bbs/status', lambda r: r.abort(), times=1)
    item('bbs-retry').click()
    expect(board.get_by_text('掲示板の状態を確認できませんでした。', exact=True)).to_be_visible()
    item('bbs-retry').click()
    expect(item('bbs-login')).to_be_visible()
    assert chat.request.get(url + '/api/v1/auths/').json()['role'] == 'admin'
    chat.context.close()
    print('PASS: admin opens public BBS despite failed or incomplete chat config, disabled state and retry', flush=True)


def test_bbs_guest(browser, url, credentials):
    page = open_bbs(browser, url)
    failures = watch_bbs(page)
    item = page.get_by_test_id
    item('bbs-new').click()
    item('bbs-title').fill('未ログインのスレッド')
    item('bbs-body').fill('月の満ち欠け')
    submit_bbs_post(page)
    expect(item('bbs-post-1')).to_contain_text('月の満ち欠け')
    page.reload(wait_until='domcontentloaded')
    expect(item('bbs-post-1')).to_contain_text('名無しさん')
    item('bbs-search').click()
    item('bbs-query').fill('時計の仕組み 観測')
    item('bbs-find').click()
    page.get_by_role('link', name='時計の仕組み 観測 >>1').click()
    item('bbs-reply-1').click()
    item('bbs-body').fill('>>1\n時計を観察しました')
    submit_bbs_post(page)
    expect(item('bbs-post-2')).to_contain_text('時計を観察しました')
    expect(item('bbs-close')).to_have_count(0)
    item('bbs-admin').click()
    headers = login_bbs(page, credentials)
    assert page.evaluate('localStorage.getItem("token")') is None
    assert page.request.get(url + '/api/v1/auths/').status in (401, 403)
    root = '/api/v1/bbs/admin'
    with httpx.Client(base_url=url, trust_env=False) as client:
        token = headers['X-BBS-Admin']
        assert client.get('/api/v1/auths/', headers={'Authorization': 'Bearer ' + token}).status_code in (401, 403)
        assert client.get(root).status_code in (401, 403)
        # Revoke the token server-side while the user still has the management screen open.
        client.post(root + '/logout', headers=headers, json={}).raise_for_status()
        item('bbs-refresh').click()
        expect(item('bbs-login')).to_be_visible()
        expect(item('bbs-enabled')).to_have_count(0)
        expect(item('bbs-web-stats')).to_have_count(0)
    item('bbs-list').click()
    expect(page.get_by_text('未ログインのスレッド', exact=True)).to_be_visible()
    assert not failures
    page.context.close()
    print('PASS: guest BBS posting, search, replies, management without chat access, revocation', flush=True)


def test_bbs_admin(browser, url, admin, credentials):
    # Even a chat admin needs a separate BBS sign-in. Keep the original chat session intact.
    root = '/api/v1/bbs/admin'
    token = admin.headers['Authorization'].removeprefix('Bearer ')
    assert admin.get(root).status_code in (401, 403)
    assert admin.get(root, headers={'X-BBS-Admin': token}).status_code in (401, 403)
    page = open_bbs(browser, url, credentials, with_clock=True)
    failures = watch_bbs(page, moderation=True)
    item = page.get_by_test_id
    item('bbs-admin').click()
    item('bbs-username').fill(credentials['username'])
    item('bbs-password').fill(secrets.token_urlsafe(32))
    with page.expect_response('**/bbs/admin/login') as rejected:
        item('bbs-login').click()
    assert rejected.value.status in (401, 403)
    previous = login_bbs(page, credentials)
    page.reload(wait_until='domcontentloaded')
    expect(item('bbs-login')).to_be_visible()
    # The keepalive logout on pagehide can arrive after the new document.
    for _ in range(40):
        if admin.get(root, headers=previous).status_code in (401, 403):
            break
        page.wait_for_timeout(50)
    else:
        raise AssertionError('BBS management session survived reload')

    headers = login_bbs(page, credentials)
    # Cover the former timer, focus handler and pre-request expiry check.
    page.clock.fast_forward(16 * 60 * 1000)
    page.evaluate("window.dispatchEvent(new Event('focus'))")
    expect(item('bbs-logout')).to_be_visible()
    with page.expect_response('**/bbs/admin') as refreshed:
        item('bbs-refresh').click()
    assert refreshed.value.ok
    metrics = item('bbs-web-stats')
    expect(metrics).to_be_visible()
    expect(item('bbs-web')).to_have_accessible_name('AI住人のWeb検索・ニュース取得・投稿リンクの閲覧を許可する')
    expect(metrics).to_contain_text('Web検索・ニュース・リンク取得')
    expect(metrics).to_contain_text('Webの情報を使った投稿')
    expect(metrics.locator('dd')).to_have_text(['3 回', '2 回', '2 回', '0 回', '2 件', '2 件', '1 件'])
    page.set_viewport_size({'width': 350, 'height': 650})
    assert page.locator('main').evaluate('el => el.scrollWidth <= el.clientWidth')
    page.set_viewport_size({'width': 1280, 'height': 860})
    expect(item('bbs-enabled')).not_to_be_checked()
    expect(item('bbs-interval')).to_have_value('0')
    item('bbs-interval').fill('10')
    item('bbs-save').click()
    expect(page.get_by_text('保存しました。', exact=True)).to_be_visible()
    assert admin.get(root, headers=headers).raise_for_status().json()['interval'] == 10
    item('bbs-list').click()
    page.get_by_text('時計の仕組み 検索', exact=True).click()
    item('bbs-delete-1').click()
    expect(item('bbs-post-1')).not_to_contain_text('時の流れ')
    item('bbs-close').click()
    expect(item('bbs-submit')).to_have_count(0)
    with page.expect_response('**/bbs/admin/logout') as logout:
        item('bbs-logout').click()
    assert logout.value.ok
    assert admin.get(root, headers=headers).status_code in (401, 403)
    assert page.evaluate('localStorage.getItem("token")') is None
    assert page.request.get(url + '/api/v1/auths/').ok
    item('bbs-admin').click()
    expect(item('bbs-login')).to_be_visible()
    expect(item('bbs-enabled')).to_have_count(0)
    assert not failures
    page.context.close()
    print('PASS: BBS admin after 16 minutes, moderation, reload and explicit logout', flush=True)


def test_wait(page, field, admin, bbs_admin, encrypted):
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
            bbs_admin.put('/api/v1/bbs/admin', json=settings).raise_for_status()
            other = page.evaluate("""async () => (await fetch('/api/v1/answer-queue', {
                headers: {'X-Answer-Id': 'gate-2'}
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
            bbs_admin.put('/api/v1/bbs/admin', json=settings).raise_for_status()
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


def test_vault_background(page, field, secret):
    sidebar = page.locator('aside')
    new_chat = sidebar.get_by_role('button', name='新しいチャット', exact=True)
    stream = page.get_by_test_id('vault-stream')
    replies = page.locator('article[data-role=assistant]')
    offer = page.locator('dialog[data-testid="web-offer"][open]')
    leaks = []

    def track(req):
        if req.method == 'POST' and req.url.endswith('/vault/web'):
            leaks.append('unexpected Web search')
        if req.method == 'PUT' and '/vault/records/' in req.url and b'VAULT_' in req.post_data_buffer:
            leaks.append('unexpected plaintext')

    def chat(index):
        return sidebar.locator(f'button[title="VAULT_GATE_{index}"]')

    def start(index):
        new_chat.click()
        field.fill(f'VAULT_GATE_{index}')
        field.press('Control+Enter')
        if index == 2:
            expect(page.get_by_test_id('answer-wait')).to_contain_text('次はあなたの番', timeout=10000)
        else:
            prefix = 'Web検索はオフです。' if index == 3 else f'VAULT_REPLY_{index}'
            expect(stream).to_contain_text(prefix, timeout=10000)
        expect(new_chat).to_be_enabled()
        expect(chat(index).get_by_test_id('vault-generating')).to_be_visible()
        expect(page.locator('main #chat-input')).to_be_disabled()

    page.on('request', track)
    try:
        for index in range(3):
            start(index)
        expect(sidebar.get_by_test_id('vault-generating')).to_have_count(3)
        desktop = page.viewport_size
        page.set_viewport_size({'width': 390, 'height': 844})
        page.locator('main header').get_by_role('button', name='チャット', exact=True).click()
        chat(0).click()
        expect(stream).to_have_text('VAULT_REPLY_0')
        expect(sidebar).to_be_hidden()
        page.set_viewport_size(desktop)
        chat(1).click()
        expect(stream).to_have_text('VAULT_REPLY_1')
        page.get_by_role('button', name='停止', exact=True).click()
        field.wait_for()
        vault_finish[1].set()
        chat(2).click()
        expect(stream).to_have_text('VAULT_REPLY_2', timeout=10000)
        full_search = sidebar.get_by_text('チャット本文検索', exact=True)
        full_search.click()
        keyword = sidebar.get_by_placeholder('キーワード（AND検索）')
        keyword.fill('VAULT_GATE_2')
        vault_finish[0].set()
        expect(chat(0).get_by_test_id('vault-generating')).to_have_count(0)
        expect(keyword).to_have_value('VAULT_GATE_2')
        full_search.click()
        expect(stream).to_have_text('VAULT_REPLY_2')
        expect(replies).to_have_count(0)
        chat(0).click()
        expect(replies).to_contain_text('VAULT_REPLY_0 complete')

        # A delayed Web suggestion must never request consent in a different chat.
        start(3)
        chat(0).click()
        expect(replies).to_contain_text('VAULT_REPLY_0 complete')
        vault_finish[3].set()
        expect(chat(3).get_by_test_id('vault-awaiting')).to_be_visible()
        expect(offer).to_have_count(0)
        chat(3).click()
        offer.get_by_role('button', name='検索せずに回答', exact=True).click()
        field.wait_for()

        # Reject only the background answer write; the displayed chat must remain untouched.
        start(4)
        chat(0).click()
        expect(replies).to_contain_text('VAULT_REPLY_0 complete')
        field.fill('unrelated draft')
        page.route('**/vault/records/chat/*', lambda route: route.fulfill(status=409, json={}), times=1)
        vault_finish[4].set()
        expect(chat(4)).to_contain_text('エラー')
        expect(field).to_have_value('unrelated draft')
        expect(page.get_by_test_id('vault-unsaved')).to_have_count(0)
        chat(4).click()
        expect(page.get_by_test_id('vault-unsaved')).to_contain_text('VAULT_REPLY_4 complete')
        expect(replies).to_have_count(0)

        # Lock with chat 2 still receiving a reply in the background, then decrypt fresh copies.
        expect(chat(2).get_by_test_id('vault-generating')).to_be_visible()
        page.get_by_role('button', name='ロック', exact=True).click()
        page.locator('form input[type=password]').fill(secret)
        vault_finish[2].set()
        page.locator('form button[type=submit]').click()
        field.wait_for()
        expect(sidebar.get_by_test_id('vault-generating')).to_have_count(0)
        for index in (0, 1, 2, 4):
            chat(index).click()
            expect(page.locator('article[data-role=user]')).to_contain_text(f'VAULT_GATE_{index}')
            expect(page.get_by_test_id('vault-unsaved')).to_have_count(0)
            if index == 0:
                expect(replies).to_contain_text('VAULT_REPLY_0 complete')
            else:
                expect(replies).to_have_count(0)
        assert not leaks
    finally:
        page.remove_listener('request', track)
        for event in vault_finish:
            event.set()
    print('PASS: parallel vault streams, queue, stop, background save, Web consent and lock', flush=True)


def test_esa(page, field, encrypted, url):
    # The preceding upload would trigger consent for attachment-derived searches.
    if encrypted:
        page.locator('aside').get_by_text('新しいチャット', exact=True).click()
    else:
        page.goto(url, wait_until='domcontentloaded')
    field.wait_for()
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
        page.locator('aside button[title="架空乙さんのコメントの内容を要約して"]').first.click()
        expect(toggle).to_be_checked()
        page.get_by_role('button', name='Web検索（検索結果のページも取得）').click()
    else:
        page.get_by_role('button', name=re.compile('ソースの表示を切り替え')).last.click()
        # Compact source chips abbreviate the middle of the title on narrow screens.
        expect(page.get_by_role('button', name=re.compile('ソースを表示.*コメント.*架空乙')).first).to_have_attribute(
            'aria-label', re.compile('WIP')
        )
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


def replay_local_answer(messages):
    """Replay the synthetic offline turn only. No production WebUI, proxy or tool execution."""
    with httpx.Client(base_url='http://127.0.0.1:18081', trust_env=False, timeout=90) as client:
        metrics = client.get('/metrics').raise_for_status().text
        for name in ('requests_processing', 'requests_deferred'):
            if not re.search(rf'^llamacpp:{name} 0(?:\.0+)?$', metrics, re.M):
                raise RuntimeError('Local model busy or metrics unavailable. Retry when idle.')
        assert [m['id'] for m in client.get('/v1/models').raise_for_status().json()['data']] == [MODEL]
        response = client.post('/v1/chat/completions', json={
            'model': MODEL,
            'messages': messages,
            'temperature': 0,
            'max_tokens': 2048,
            'chat_template_kwargs': {'reasoning_effort': 'low'},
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
    return answer


def test_vault_pdf(page, field):
    """Use the actual browser renderer and PDF extractor, with no fixture files on disk."""
    new_chat = page.locator('aside').get_by_text('新しいチャット', exact=True)
    remove = page.get_by_test_id('vault-pdf-remove')
    status = page.get_by_test_id('vault-pdf-status')
    markers = [f'PAPERPAGE{i:02d}' for i in range(1, 14)]
    leaks = []

    def track(req):
        if req.method not in ('PUT', 'POST', 'PATCH') or req.url.endswith('/vault/context-size'):
            return
        if req.url.endswith('/vault/infer') and req.post_data_json.get('stream'):
            return
        if any(term in (req.post_data_buffer or b'') for term in (b'PAPERPAGE', b'Bluebird', b'study.pdf')):
            leaks.append('unexpected plaintext PDF data')

    def attach(name, repeat=0):
        source = page.context.browser.new_page()
        try:
            pages = [
                'We measured snow depth using the method in [1].',
                *['Results.'] * 11,
                'References: [1] Snowfall. [2] Bluebird.',
            ]
            source.set_content(
                '<style>section { break-after: page; font: 8px/9px monospace }</style>'
                + ''.join(
                    f'<section>{marker} {line} {"Depth was five centimeters. " * repeat}</section>'
                    for marker, line in zip(markers, pages)
                )
            )
            pdf = source.pdf(format='A4')
        finally:
            source.close()
        page.locator('main form input[type=file][multiple]:not([accept])').last.set_input_files(
            dict(name=name, mimeType='application/pdf', buffer=pdf)
        )
        expect(page.locator('main')).to_contain_text(name)
        field.wait_for()

    def send(question):
        pdf_calls.clear()
        answers = page.locator('article[data-role=assistant]')
        previous = answers.count()
        field.fill(question)
        field.press('Control+Enter')
        expect(answers).to_have_count(previous + 1, timeout=20000)
        field.wait_for()
        assert len(pdf_calls) == 1
        return pdf_calls.pop()

    page.on('request', track)
    new_chat.click()
    attach('study.pdf')
    summary = send(PDF_SUMMARY)
    new_chat.click()
    expect(remove).to_have_count(0)
    assert 'PAPERPAGE' not in str(send(PDF_REMOVED))
    page.locator(f'aside button[title="{PDF_SUMMARY}"]').click()
    expect(page.locator('article[data-role=assistant]')).to_have_count(1)
    followup = send(PDF_CITATIONS)
    coverage = []
    for messages in (summary, followup):
        current = messages[-1]['content']
        coverage.append((sum(marker in current for marker in markers), 'Bluebird' in current))
    assert coverage == [(13, True), (13, True)], coverage
    expect(status).to_have_count(2)
    expect(status.filter(has_text='全文参照')).to_have_count(2)
    if os.environ.get('LAN_CHAT_REAL_MODEL_CHECK') == '1':
        assert 'bluebird' in replay_local_answer(followup).lower()
        print('PASS: real local model identified the uncited PDF entry on the follow-up', flush=True)

    remove.click()
    for _ in range(2):
        assert 'PAPERPAGE' not in str(send(PDF_REMOVED))
        expect(remove).to_have_count(0)
    expect(page.locator('aside button[title="study.pdf"]')).to_have_count(1)
    new_chat.click()
    attach('large-study.pdf', repeat=260)
    partial = send(PDF_SUMMARY)[-1]['content']
    assert 0 < partial.count('Depth') < 13 * 260 and len(partial) < 65536
    assert '部分参照' in partial
    expect(status).to_contain_text('部分参照')
    page.remove_listener('request', track)
    assert not leaks
    print('PASS: vault PDF full text, reopened thread, follow-up, removal and partial text', flush=True)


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


def test_document_web(page, field, encrypted):
    """A remembered public-search grant must not authorize terms from an attachment."""
    sample = f'DRAFT_SAMPLE. Snow depth doubled at all sites [1]. References [1] Snowfall. DOI {RESEARCH_DOI}'
    if encrypted:
        source = page.context.browser.new_page()
        try:
            source.set_content(f'<p>{sample}</p>')
            data = dict(name='citation.pdf', mimeType='application/pdf', buffer=source.pdf())
        finally:
            source.close()
        upload = page.locator('main form input[type=file][multiple]:not([accept])').last
    else:
        data = dict(name='citation.txt', mimeType='text/plain', buffer=sample.encode())
        upload = page.locator('input[type=file][multiple]').last
    upload.set_input_files(data)
    expect(page.locator('body')).to_contain_text(data['name'])
    field.wait_for()
    requests = []
    progress = []
    target = '**/vault/web' if encrypted else '**/vault/standard-web'

    def public_search(route):
        request = route.request.post_data_json
        requests.append((request['queries'], request['urls'], request.get('dois', [])))
        progress.append(page.locator('[role=status]').filter(has_text='Web検索中').first.is_visible())
        route.fallback()

    page.route(target, public_search)
    dialog = page.locator('dialog[open]').filter(has=page.locator('#search-consent'))
    for decision, outcome in [('キャンセル', 'RESEARCH_DECLINED'), ('OK', 'RESEARCH_VERIFIED')]:
        field.fill(RESEARCH_QUESTION)
        page.wait_for_timeout(350)
        field.press('Control+Enter')
        expect(dialog.locator('#search-consent li')).to_have_text([RESEARCH_DOI], timeout=15000)
        expect(dialog).not_to_contain_text('DRAFT_SAMPLE')
        expect(dialog.get_by_text('OK（このスレッドでは以後確認しない）')).to_have_count(0)
        assert not requests
        dialog.get_by_role('button', name=decision, exact=True).click()
        expect(page.locator('body')).to_contain_text(outcome, timeout=20000)
        field.wait_for()
    assert requests == [([], [], [RESEARCH_DOI])]
    assert progress == [True]
    coverage = page.get_by_test_id('vault-web-coverage' if encrypted else 'ordinary-web-coverage')
    expect(coverage.last).to_contain_text('全文参照')
    expect(coverage.filter(has_text='原著本文取得').last).to_be_visible()
    # A URL supplied by the user requires approval even on the previously granted thread.
    field.fill(f'このページを要約してください {REFERENCE_PAGE}')
    page.wait_for_timeout(350)
    field.press('Control+Enter')
    expect(dialog.locator('#search-consent li')).to_have_text([REFERENCE_PAGE], timeout=15000)
    assert len(requests) == 1
    dialog.get_by_role('button', name='OK', exact=True).click()
    expect(page.locator('body')).to_contain_text('REFERENCE_VERIFIED', timeout=20000)
    assert requests[1:] == [([], [REFERENCE_PAGE], [])]
    field.wait_for()
    if encrypted:
        toggle = page.get_by_role('button', name='Web検索（検索結果のページも取得）')
        toggle.click()
        expect(toggle).to_have_attribute('aria-pressed', 'false')
    else:
        # Clearing the selected tools in the composer must revoke the thread grant too.
        grant = "Object.keys(localStorage).some(k => k.startsWith('guided-web:') && ['approved', 'approved-tavily-ddg'].includes(localStorage[k]))"
        assert page.evaluate(grant)
        field.press('Escape')
        page.wait_for_function('!(' + grant + ')', timeout=4000)

    # The same inherited attachment can be summarized locally or used to fetch original papers.
    field.fill(LOCAL_SUMMARY)
    page.wait_for_timeout(350)
    field.press('Control+Enter')
    expect(page.locator('body')).to_contain_text('LOCAL_SUMMARY_ONLY', timeout=20000)
    field.wait_for()
    field.fill(FETCH_REFERENCES)
    page.wait_for_timeout(350)
    field.press('Control+Enter')
    offer = page.get_by_test_id('web-offer')
    offer.get_by_role('button', name='今回だけ検索する').click(timeout=10000)
    expect(dialog.locator('#search-consent li')).to_have_text([RESEARCH_DOI], timeout=15000)
    dialog.get_by_role('button', name='キャンセル', exact=True).click()
    expect(page.locator('body')).to_contain_text('DOI_FROM_ATTACHMENT_DECLINED', timeout=20000)
    assert len(requests) == 2
    field.wait_for()
    if encrypted:
        expect(toggle).to_have_attribute('aria-pressed', 'false')
        toggle.click()
        expect(toggle).to_have_attribute('aria-pressed', 'true')
    else:
        page.locator('#input-menu-button:visible').first.click()
        web = page.get_by_role('menuitemcheckbox', name='ウェブ検索')
        expect(web).not_to_be_checked()
        web.click()
        page.get_by_role('button', name='続行', exact=True).click()
    # Turning on Web search from the menu must reach the same flow as accepting an offer.
    field.fill(RESEARCH_QUESTION + ' DEMO_RECHECK')
    page.wait_for_timeout(350)
    field.press('Control+Enter')
    expect(dialog.locator('#search-consent li')).to_have_text([RESEARCH_DOI], timeout=15000)
    dialog.get_by_role('button', name='キャンセル', exact=True).click()
    field.wait_for()
    expect(page.locator('body')).to_contain_text('RECHECK_DECLINED', timeout=20000)
    assert len(requests) == 2
    page.unroute(target, public_search)
    print('PASS: DOI and URL approval, refusal, inherited file, progress and long source', encrypted, flush=True)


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

    # An explicit DOI is enough to request a paper, even without an upload or URL.
    send(DOI_SUMMARY)
    choose('検索せずに回答')
    expect(body).to_contain_text('DOI_OFFLINE', timeout=12000)
    check_web_answer('Web検索がオフ')
    send(DOI_SUMMARY)
    choose('今回だけ検索する')
    expect(terms.locator('li')).to_have_text([RESEARCH_DOI], timeout=15000)
    for provider in ('Crossref', 'Europe PMC', 'doi.org'):
        expect(page.locator('dialog[open]')).to_contain_text(provider)
    selection = terms.get_by_role('checkbox')
    expect(selection).to_be_checked()
    selection.uncheck()
    approve = page.locator('dialog[open]').get_by_role('button', name='OK', exact=True)
    expect(page.locator('dialog[open]').get_by_role('button', name='この組をスキップ')).to_be_visible()
    selection.check()
    assert calls == []
    approve.click()
    expect(body).to_contain_text('DOI_FULL_PAPER', timeout=20000)
    messages = check_web_answer('Web調査は終了')
    assert RESEARCH_DOI in str(messages) and 'ORIGINAL_END' in str(messages)
    assert calls == [[]]
    calls.clear()
    print('PASS: DOI with Web off, decline, one-time consent and full XML', encrypted, flush=True)
    # Searching by public title after a DOI lookup needs a fresh decision.
    send(RETRY_SUMMARY)
    choose('今回だけ検索する')
    expect(terms.locator('li')).to_have_text([RETRY_DOI], timeout=15000)
    assert calls == []
    approve.click()
    lookup = 'Rain observations Sample 2024'
    expect(terms.locator('li')).to_have_text([lookup], timeout=15000)
    expect(page.locator('dialog[open]')).to_contain_text('DuckDuckGo')
    assert calls == [[]]
    approve.click()
    expect(body).to_contain_text('DOI_MANUSCRIPT', timeout=20000)
    coverage = page.get_by_test_id('vault-web-coverage' if encrypted else 'ordinary-web-coverage')
    expect(coverage.filter(has_text='公開原稿取得').last).to_be_visible()
    assert calls == [[], [lookup]]
    calls.clear()
    # One-time access must not enable Web for the next question.
    send(COMPANY_QUESTION)
    choose('検索せずに回答')
    expect(body).to_contain_text('OFF_CONFIRMED', timeout=12000)
    messages = check_web_answer('Web検索がオフ')
    assert calls == []
    if os.environ.get('LAN_CHAT_REAL_MODEL_CHECK') == '1':
        replay_local_answer(messages)
        print('PASS: real local model, search declined, encrypted =', encrypted, flush=True)
    send('このお店の営業時間は？ DEMO_ONCE')
    choose('今回だけ検索する')
    expect(terms).to_contain_text('public fixture')
    expect(page.locator('dialog[open]')).to_contain_text('Tavily')
    assert calls == []
    expect(page.locator('dialog[open]').get_by_text('OK（このスレッドでは以後確認しない）')).to_have_count(0)
    page.get_by_role('button', name='OK', exact=True).click()
    status = page.locator('[role=status]')
    expect(status.filter(has_text='Tavily「public fixture」')).to_be_visible()
    expect(status.filter(has_text='Tavily → DuckDuckGo「public fixture」')).to_be_visible()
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
        credentials = dict(username=name, password=password)
        assert client.post('/api/v1/bbs/admin/login', json=credentials).status_code in (401, 403)
        user = client.post('/api/v1/auths/signin', json=credentials).raise_for_status().json()
    if user['role'] != 'user' or user['encrypted_storage'] != encrypted:
        raise RuntimeError('Invalid fixture user')
    return user, credentials


def browser_login(page, url, credentials):
    page.goto(url + '/auth', wait_until='domcontentloaded')
    page.locator('#username[autocomplete=username]').fill(credentials['username'])
    page.locator('#password[autocomplete=current-password]').fill(credentials['password'])
    with page.expect_response('**/auths/signin') as login:
        page.locator('#auth-login-card form button[type=submit]').click()
    assert login.value.ok and not login.value.json().get('token')
    page.wait_for_url(url + '/')
    assert page.evaluate('localStorage.getItem("token")') is None
    cookies = {item['name']: item for item in page.context.cookies()}
    assert cookies['token']['httpOnly'] and cookies['refresh_token']['httpOnly']
    assert abs(cookies['refresh_token']['expires'] - time.time() - 28 * 86400) < 60
    # Expire only the access cookie. The browser must renew the same login by itself.
    page.context.clear_cookies(name='token')
    with page.expect_response('**/auths/sessions/refresh/browser') as renewal:
        page.reload(wait_until='domcontentloaded')
    assert renewal.value.ok
    assert page.request.get(url + '/api/v1/auths/').ok
    assert page.evaluate('localStorage.getItem("token")') is None


def test_previous_model(browser, url, admin, grant):
    """Use real chat storage, then migrate the same conversations into a new vault."""
    user, credentials = create_user(url, admin, 'previousmodel', False)
    page = browser.new_page(locale='ja-JP', service_workers='block')
    page.route('**/*', lambda route: route.continue_() if route.request.url.startswith(url + '/') else route.abort())
    page.add_init_script("if(window===top){localStorage.locale='ja-JP';localStorage.sidebar='true';}")
    browser_login(page, url, credentials)
    profile = page.request.get(url + '/api/config').json()['lan_chat_model']
    assert profile['id'] == MODEL and profile['vision'] is True and OLD_MODEL in profile['previous']
    previous_requests.clear()

    def seed(title, model):
        question = dict(id='q', role='user', parentId=None, childrenIds=['a'], content=OLD_QUESTION, models=[model])
        response = dict(
            id='a', role='assistant', parentId='q', childrenIds=[], content='前回の説明。', model=model,
            user_id=user['id'], done=True,
        )
        chat = dict(title=title, models=[model], history=dict(messages=dict(q=question, a=response), currentId='a'))
        result = page.request.post(url + '/api/v1/chats/new', data=dict(chat=chat), headers={'Origin': url})
        assert result.ok
        return result.json()['id']

    old = seed('以前の説明', OLD_MODEL)
    unavailable = seed('利用不可', 'unavailable')
    # The profile describes a transition only. Neither model ID bypasses server access checks.
    access = '/api/v1/models/model/access/update'
    admin.post(access, json=dict(id=MODEL, access_grants=[])).raise_for_status()
    try:
        assert not page.request.get(url + '/api/models').json()['data']
        for alias in (MODEL, OLD_MODEL):
            denied = page.request.post(
                url + '/api/chat/completions', headers={'Origin': url},
                data=dict(model=alias, stream=True, messages=[dict(role='user', content=OLD_QUESTION)]),
            )
            assert denied.status in (400, 403, 404)
        assert not previous_requests
    finally:
        admin.post(access, json=dict(id=MODEL, access_grants=[grant])).raise_for_status()
    page.goto(url + '/c/' + unavailable, wait_until='domcontentloaded')
    expect(page.locator('#response-message-model-name')).to_have_text('unavailable')
    expect(page.locator('#model-selector-model-button')).to_be_visible()
    # A draft restores the switch, never approval to use the current search providers.
    page.evaluate("id => sessionStorage.setItem('chat-input-' + id, JSON.stringify({webSearchEnabled:true}))", old)
    page.goto(url + '/c/' + old, wait_until='domcontentloaded')
    labels = page.locator('#response-message-model-name')
    expect(labels).to_have_text([OLD_MODEL])
    consent = page.get_by_role('dialog', name='ウェブ検索を使用しますか？')
    page.locator('#message-a').get_by_role('button', name='再生成', exact=True).click()
    page.get_by_text('再試行', exact=True).click()
    expect(consent).to_contain_text('Tavily')
    expect(consent).to_contain_text('DuckDuckGo')
    consent.get_by_role('button', name='キャンセル', exact=True).click()
    expect(consent).to_be_hidden()
    page.locator('#continue-response-button').click()
    expect(consent).to_be_visible()
    assert not previous_requests
    with page.expect_request('**/api/chat/completions') as sent:
        consent.get_by_role('button', name='続行', exact=True).click()
    features = sent.value.post_data_json['features']
    assert features['web_search'] is True and features['tavily_fallback'] is True
    expect(page.locator('body')).to_contain_text('引き継ぎ後の回答1', timeout=15000)
    expect(labels).to_have_text([OLD_MODEL, MODEL])
    # The earlier turn's actions are only interactive while that row is hovered.
    page.locator('#message-a').hover()
    page.locator('#message-a').get_by_role('button', name='再生成', exact=True).click()
    page.get_by_text('再試行', exact=True).click()
    expect(page.locator('body')).to_contain_text('引き継ぎ後の回答2', timeout=15000)
    expect(labels).to_have_text([MODEL])
    saved = page.request.get(url + '/api/v1/chats/' + old).json()['chat']['history']['messages']
    assert saved['a']['model'] == OLD_MODEL and saved['a']['content'] == '前回の説明。'

    seed('引き継ぎ試験', OLD_MODEL)
    page.goto(url + '/?setup-encryption=1', wait_until='domcontentloaded')
    setup_vault(page)
    expect(page.locator('form h1')).to_have_text('既存データを暗号化')
    with page.expect_response('**/vault/finish', timeout=30000) as finish:
        page.locator('form button[type=submit]').click()
    assert finish.value.ok
    page.locator('aside button[title="利用不可"]').click()
    replies = page.locator('article[data-role=assistant]')
    expect(replies).to_contain_text('unavailable')
    expect(replies.get_by_role('button', name='再生成', exact=True)).to_be_disabled()
    page.locator('aside button[title="引き継ぎ試験"]').click()
    expect(replies).to_contain_text(OLD_MODEL)
    field = page.locator('main #chat-input:enabled')
    field.fill('続きを書いてください。')
    field.press('Control+Enter')
    expect(replies.last).to_contain_text('引き継ぎ後の回答3', timeout=15000)
    expect(replies.first).to_contain_text(OLD_MODEL)
    expect(replies.last).to_contain_text(MODEL)
    replies.first.get_by_role('button', name='再生成', exact=True).click()
    expect(replies).to_have_count(1)
    expect(replies).to_contain_text(MODEL)
    expect(replies).to_contain_text('引き継ぎ後の回答4')
    assert previous_requests == [MODEL] * 4
    page.context.close()
    print('PASS: previous model history and new replies, ordinary and encrypted', flush=True)


def exercise(browser, url, admin, bbs_admin, encrypted):
    name = 'encrypted' if encrypted else 'ordinary'
    user, credentials = create_user(url, admin, name, encrypted)
    with httpx.Client(base_url=url, trust_env=False, headers={'Authorization': 'Bearer ' + user['token']}) as client:
        assert client.get('/api/v1/vault/limits/schema').status_code in (401, 403)
        styles = '/api/v1/vault/styles'
        assert client.put(styles, json=dict(owner='other', revision=0, payload=None)).status_code == 403
        assert client.post(styles, json=dict(proof='0' * 64)).status_code == 403
        request = dict(model=MODEL, owner='other', samples=['見本'])
        assert client.post('/api/v1/vault/writing/analyze', json=request).status_code == 403
        request.update(answer_id='00000000-0000-4000-8000-000000000001', answer='回答です。', rules='')
        assert client.post('/api/v1/vault/writing/restyle', json=request).status_code == 403
        assert client.post('/api/v1/vault/esa/sync').status_code == 403
        assert client.post('/api/v1/vault/context-size', json=dict(proof='0' * 64, model=MODEL)).status_code == 403
        assert client.post('/api/v1/vault/esa/search', json=dict(proof='0' * 64, question='test')).status_code == 403
        assert 'error' not in client.get('/api/v1/vault/esa/status').raise_for_status().json()
        if not encrypted:
            client.get('/api/models').raise_for_status()
            long_prompt = '見出しの記号を処理するためのテスト用の少し長い文章で動作を確認してください'
            result = client.post(
                '/api/v1/system_model/title/completions',
                json={'model': MODEL, 'messages': [{'role': 'user', 'content': long_prompt}]},
            ).raise_for_status().json()
            assert json.loads(result['choices'][0]['message']['content']) == {'title': long_prompt[:30]}
    page = browser.new_page(locale='ja-JP', viewport={'width': 1360, 'height': 900}, service_workers='block')
    page.route('**/*', lambda route: route.continue_() if route.request.url.startswith(url + '/') else route.abort())
    check_images = mock_local_images(page, url, encrypted)
    page.add_init_script("if(window===top){localStorage.locale='ja-JP';localStorage.sidebar='true';}")
    browser_login(page, url, credentials)
    if encrypted:
        secret = setup_vault(page)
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
    check_lab(page, encrypted)
    test_makai(page, encrypted)
    test_bbs(page, url, bbs_admin, user, encrypted)
    check_images()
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
        assert title_calls == [(True, {'enable_thinking': False, 'reasoning_effort': 'low'}, 256)]
    history = page.locator('aside button' if encrypted else '#sidebar-chat-item a')
    title = history.get_by_text(TITLE_PROMPT if encrypted else TITLE, exact=True)
    expect(title).to_be_visible()
    expect(title).to_have_css('text-align', 'left')
    expect(title).to_have_css('text-overflow', 'ellipsis')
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
    test_wait(page, field, admin, bbs_admin, encrypted)
    upload = (
        page.locator('main input[type=file]').last if encrypted else page.locator('input[type=file][multiple]').last
    )
    upload.set_input_files({'name': 'evidence.txt', 'mimeType': 'text/plain', 'buffer': EVIDENCE.encode()})
    expect(page.locator('body')).to_contain_text('evidence.txt')
    ask(QUESTION, MARKER)
    field.wait_for()
    if encrypted:
        expect(page.locator('[data-role=assistant]').last).to_contain_text(MARKER)
    test_esa(page, field, encrypted, url)
    if encrypted:
        test_vault_pdf(page, field)
    ask('操作ガイド DOI', '論文名・著者名・年などで追加検索')
    test_web_offer(page, field, encrypted, url)
    test_document_web(page, field, encrypted)
    check_writing(page, url, field, encrypted, replay_local_answer)
    if encrypted:
        # Start with a fresh screen. Writing fallback notifications otherwise
        # cover the sidebar toggle when the test switches to a phone viewport.
        page.get_by_role('button', name='ロック', exact=True).click()
        page.locator('form input[type=password]').fill(secret)
        page.locator('form button[type=submit]').click()
        field.wait_for()
        test_vault_background(page, field, secret)
        page.locator('aside').get_by_text('新しいチャット', exact=True).click()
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
                credentials = dict(username='testadmin', password=secrets.token_urlsafe(32))
                account = (
                    admin.post('/api/v1/auths/signup', json=dict(name='Test', **credentials))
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
                test_previous_model(browser, url, admin, grant)
                with httpx.Client(base_url=url, trust_env=False) as bbs_admin:
                    root = '/api/v1/bbs/admin'
                    login = bbs_admin.post(root + '/login', json=credentials).raise_for_status()
                    assert not bbs_admin.cookies
                    bbs_admin.headers['X-BBS-Admin'] = login.json()['token']
                    for encrypted in (False, True):
                        exercise(browser, url, admin, bbs_admin, encrypted)
                    bbs_admin.post(root + '/logout', json={}).raise_for_status()
                migration, login = create_user(url, admin, 'profilemigration', False)
                page = browser.new_page(locale='ja-JP', service_workers='block')
                page.route(
                    '**/*', lambda route: route.continue_() if route.request.url.startswith(url + '/') else route.abort()
                )
                page.add_init_script("if(window===top){localStorage.locale='ja-JP';}")
                browser_login(page, url, login)
                check_writing_migration(page, url, migration['id'])
                page.context.close()
                test_bbs_login_link(browser, url)
                test_makai_admin(browser, url, credentials)
                test_bbs_admin_entry(browser, url, credentials)
                test_bbs_guest(browser, url, credentials)
                test_bbs_admin(browser, url, admin, credentials)
        finally:
            browser.close()
