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
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
from playwright.sync_api import expect, sync_playwright

MODEL = 'local-test'
TEST_NAME = '検証用チャット'
QUESTION = '在庫一覧の更新ボタンを自動化したいです。ソースを添付します。'
EVIDENCE = '<button id="refresh-stock">更新</button><!-- 復旧キーを忘れたらどうする？ -->'
MARKER = 'TEST_DOCUMENT_RECEIVED'


class ModelHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(json.dumps({'object': 'list', 'data': [{'id': MODEL, 'owned_by': 'local'}]}).encode())

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        prompt = '\n'.join(str(message['content']) for message in payload['messages'])
        task = QUESTION in prompt and '【操作ガイド】添付ファイル' not in prompt
        text = MARKER if task and 'refresh-stock' in prompt else 'ordinary inference'
        result = {'model': MODEL, 'id': 'test', 'created': int(time.time())}
        self.send_response(200)
        if payload.get('stream'):
            self.send_header('Content-Type', 'text/event-stream')
            self.end_headers()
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
                    '-m',
                    'uvicorn',
                    'open_webui.main:app',
                    '--fd',
                    str(listener.fileno()),
                    '--no-access-log',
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
                yield url
            finally:
                model.shutdown()
                proc.terminate()
                try:
                    proc.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


def exercise(browser, url, admin, encrypted):
    name = 'encrypted' if encrypted else 'ordinary'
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

    def ask(q, expected):
        field.fill(q)
        page.wait_for_timeout(450)
        field.press('Control+Enter')
        expect(page.locator('body')).to_contain_text(expected, timeout=20000)

    ask(
        'このチャットの右上にある「ロック」はどういうものですか？',
        '別のタブや端末は個別に' if encrypted else '暗号化チャット専用',
    )
    upload = page.locator('main input[type=file]').last if encrypted else page.locator('input[type=file][multiple]').last
    upload.set_input_files({'name': 'evidence.txt', 'mimeType': 'text/plain', 'buffer': EVIDENCE.encode()})
    expect(page.locator('body')).to_contain_text('evidence.txt')
    ask(QUESTION, MARKER)
    field.wait_for()
    if encrypted:
        expect(page.locator('[data-role=assistant]').last).to_contain_text(MARKER)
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
                grant = dict(principal_type='user', principal_id='*', permission='read')
                admin.post(
                    '/api/v1/models/create', json=dict(id=MODEL, name=MODEL, meta={}, params={}, access_grants=[grant])
                ).raise_for_status()
                for encrypted in (False, True):
                    exercise(browser, url, admin, encrypted)
        finally:
            browser.close()
