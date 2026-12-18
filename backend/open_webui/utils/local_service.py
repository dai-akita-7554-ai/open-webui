"""Opt-in facts for a single local inference service. Never read user data or the esa index."""

import asyncio
import os
import re
import subprocess
import unicodedata
from functools import lru_cache

SUBJECT = re.compile(
    r'この(?:チャット(?:サービス|システム)?|ai|サービス|システム|アプリ|webui|llm)|ここの(?:ai|llm|チャット)|'
    r'あなた(?:自身)?|君(?:自身)?|きみ'
)
SPECS = re.compile(
    r'gpu|vram|スペック|動作環境|実行環境|稼働環境|ハードウェア|サーバ|マシン|どのpc|どんなpc|パソコン|'
    r'モデル|llm|推論エンジン|コンテキスト|仕様|どこで動|どこで稼働|作った|開発者|サービス名'
)
OTHER = re.compile(
    r'翻訳|英訳|和訳|訳して|要約|校正|添削|言い換え|例文|コードを書|論文|添付|履歴|議論|紹介した|'
    r'話した|さっき|についての会話|チャット(?:の中|内|で(?!使って|使用|利用|動))|モデルを(?:変更|切り替|選)'
)


def normalized(text):
    return ''.join(unicodedata.normalize('NFKC', text).casefold().split())


def for_question(question):
    """Return the configured display name only for questions about this deployment."""
    name = os.getenv('LAN_CHAT_SERVICE_NAME', '').strip()[:100]
    if not name or not isinstance(question, str) or not 0 < len(question) <= 500:
        return ''
    q = normalized(question)
    if OTHER.search(q):
        return ''
    if re.search(r'^(?:どの|どんな|何の)(?:pc|マシン|サーバー?)で(?:動|稼働)', q):
        return name
    if normalized(name) in q or SUBJECT.search(q):
        if SPECS.search(q) or re.search('何者|誰が作|何という名前|どんなサービス', q):
            return name
    return ''


@lru_cache(maxsize=1)
def gpu_summary():
    # Only inspect the display name and total memory. Never pass through diagnostics.
    try:
        result = subprocess.run(
            ['nvidia-smi', '--query-gpu=name,memory.total', '--format=csv,noheader,nounits'],
            capture_output=True,
            text=True,
            timeout=3,
            check=True,
        )
        devices = []
        for line in result.stdout.splitlines():
            name, mib = line.rsplit(',', 1)
            devices.append(f'{name.strip()}（VRAM のシステム表示は約{int(mib) / 1024:.1f} GiB）')
        return '、'.join(devices)
    except (OSError, ValueError, subprocess.SubprocessError):
        return ''


async def context(name, model):
    facts = [f'サービス名は「{name}」。']
    for label, key in [('稼働機', 'LAN_CHAT_MACHINE'), ('推論エンジン', 'LAN_CHAT_ENGINE')]:
        if value := os.getenv(key, '').strip():
            facts.append(f'{label}は{value}。')
    if isinstance(model, str) and re.fullmatch(r'[a-zA-Z0-9_.:+-]{1,128}', model):
        facts.append(f'選択モデルは{model}。')
    if os.getenv('LAN_CHAT_LOCAL_GPU') == 'true':
        if devices := await asyncio.to_thread(gpu_summary):
            facts.append(f'稼働機の搭載GPUは{devices}。')
    return (
        'このチャット自身について利用者に開示できる稼働情報です。'
        + ''.join(facts)
        + '現在の構成はこの情報を優先し、esaの資料とは区別してください。'
        '同じサービスの資料があれば該当箇所を番号で引用してください。回答は質問された項目に絞り、'
        '無関係な機器の仕様や質問されていない個人名・接続先は挙げないでください。'
        '資料にない値を資料に帰属させず、確認できない情報を推測しないでください。'
    )
