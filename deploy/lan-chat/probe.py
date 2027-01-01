"""Run with the Web UI venv after boot. The only image sent is an in-memory test pattern."""

import argparse
import base64
import io
import os
from pathlib import Path
import ssl
import subprocess
import time

import httpx
from PIL import Image, ImageDraw

MODEL = 'Mistral-5-Nano-Preview'
ROOT = Path.home() / 'lan-chat'
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('revision')
parser.add_argument('--timeout', type=int, default=300)
args = parser.parse_args()
origin = next(line.split('=', 1)[1] for line in (ROOT / 'web.env').read_text().splitlines()
              if line.startswith('WEBUI_URL=')).rstrip('/')
pattern = Image.new('RGB', (320, 320), 'white')
ImageDraw.Draw(pattern).ellipse((20, 20, 300, 300), fill='blue')
stream = io.BytesIO()
pattern.save(stream, format='PNG')
png = 'data:image/png;base64,' + base64.b64encode(stream.getvalue()).decode()


def require(ok, check):
    if not ok:
        raise RuntimeError(check)


def probe(client):
    driver = subprocess.check_output(
        ['nvidia-smi', '--query-gpu=driver_version', '--format=csv,noheader'], text=True
    ).splitlines()
    module = Path('/sys/module/nvidia/version').read_text().strip()
    require(driver and set(driver) == {module}, 'NVIDIA driver mismatch')
    print('NVIDIA', module, 'kernel', os.uname().release)
    require(client.get(origin + '/health/db').raise_for_status().json()['status'], 'web database')
    revision = client.get(origin + '/_app/version.json').raise_for_status().json()['version']
    require(revision == args.revision, 'web revision')
    require(client.get(origin + '/api/v1/vault/status').status_code in (401, 403), 'vault authentication')
    api = 'http://127.0.0.1:18081'
    models = client.get(api + '/v1/models').raise_for_status().json()['data']
    require([m['id'] for m in models] == [MODEL], 'model selection')
    require('image' in models[0]['architecture']['input_modalities'], 'vision input')
    props = client.get(api + '/props').raise_for_status().json()
    require(props['total_slots'] == 2 and props['default_generation_settings']['n_ctx'] == 262144, 'context')
    require(client.get(origin + '/api/v1/answer-queue').status_code in (401, 403), 'queue authentication')
    metrics = client.get(api + '/metrics').raise_for_status().text
    require('llamacpp:requests_processing' in metrics and 'llamacpp:requests_deferred' in metrics, 'metrics')
    web_pid = subprocess.check_output(
        ['systemctl', '--user', 'show', 'lan-chat-web', '-p', 'MainPID', '--value'], text=True
    ).strip()
    env = (Path('/proc') / web_pid / 'environ').read_bytes().split(b'\0')
    require(f"LAN_CHAT_QUEUE_SLOTS={props['total_slots']}".encode() in env, 'queue capacity')
    for key in ('DEFAULT_MODELS', 'LAN_CHAT_MAIN_MODEL', 'LAN_CHAT_FAST_TITLE_MODEL'):
        require(f'{key}={MODEL}'.encode() in env, key)
    result = client.post('http://127.0.0.1:18082/v1/embeddings', json={
        'model': 'Qwen3-Embedding-0.6B', 'input': ['local embedding check']
    }).raise_for_status().json()
    require(len(result['data'][0]['embedding']) == 1024, 'embedding')
    reply = client.post(api + '/v1/chat/completions', json={
        'model': MODEL, 'temperature': 0, 'max_tokens': 512, 'chat_template_kwargs': {'reasoning_effort': 'low'},
        'messages': [{'role': 'user', 'content': [
            {'type': 'text', 'text': 'What color is the circle? One English word.'},
            {'type': 'image_url', 'image_url': {'url': png}},
        ]}],
    }).raise_for_status().json()
    choice = reply['choices'][0]
    require(choice.get('finish_reason') == 'stop' and 'blue' in (choice['message'].get('content') or '').lower(),
            'image recognition')
    gpu_pids = subprocess.check_output(
        ['nvidia-smi', '--query-compute-apps=pid', '--format=csv,noheader'], text=True
    ).splitlines()
    for service in ['lan-chat-model', 'lan-chat-embedding']:
        pid = subprocess.check_output(
            ['systemctl', '--user', 'show', '-p', 'MainPID', '--value', service], text=True
        ).strip()
        engine = (Path('/proc') / pid / 'exe').resolve()
        require(engine == ROOT / 'engine/llama-b13802/llama-server', service + ' engine')
        require(pid in gpu_pids, service + ' not on GPU')
    print('PASS', Path('/proc/sys/kernel/random/boot_id').read_text().strip(), revision,
          'HTTPS, database, authentication, CUDA, embeddings, local vision, answer queue')


deadline = time.monotonic() + args.timeout
with httpx.Client(verify=ssl.create_default_context(cafile=ROOT / 'lan-chat-ca.crt'),
                  trust_env=False, timeout=60) as client:
    while True:
        try:
            probe(client)
            break
        except (httpx.HTTPError, RuntimeError, OSError, subprocess.CalledProcessError) as exc:
            if time.monotonic() >= deadline:
                raise
            print('Waiting for services', type(exc).__name__, flush=True)
            time.sleep(8)
