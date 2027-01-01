"""Local inference only. No user credentials, tools or chat middleware."""

import asyncio
import json
import math
import re

import aiohttp

from open_webui.bbs import DraftError, markers
from open_webui.utils.lan_models import MAIN_MODEL as MODEL, NANO_MODEL

EMBED_MODEL = 'Qwen3-Embedding-0.6B'
DIMENSIONS = 1024


class Local:
    def __init__(self, model_port=18081, embed_port=18082):
        self.model = f'http://127.0.0.1:{int(model_port)}'
        self.embedding = f'http://127.0.0.1:{int(embed_port)}/v1/embeddings'
        self.client = aiohttp.ClientSession(trust_env=False, cookie_jar=aiohttp.DummyCookieJar())
        self.embed_slots = asyncio.Semaphore(2)

    async def close(self):
        await self.client.close()

    async def matches(self, slots):
        async with self.client.get(self.model + '/props', allow_redirects=False, timeout=3) as r:
            props = await r.json()
            return r.status == 200 and props.get('model_alias') == MODEL and props.get('total_slots') == slots

    async def idle(self, own=0):
        async with self.client.get(self.model + '/metrics', allow_redirects=False, timeout=3) as r:
            if r.status != 200:
                return False
            data = await r.text()
        for name, maximum in (('processing', own), ('deferred', 0)):
            counts = re.findall(rf'^llamacpp:requests_{name} (\d+)(?:\.0+)?$', data, re.M)
            if len(counts) != 1 or int(counts[0]) > maximum:
                return False
        return True

    async def embed(self, body, *, query=False):
        if query:
            body = 'Instruct: Given a query, retrieve relevant Japanese forum posts.\nQuery: ' + body
        async with (
            self.embed_slots,
            self.client.post(
                self.embedding, json={'model': EMBED_MODEL, 'input': [body]}, allow_redirects=False, timeout=30
            ) as r,
        ):
            if r.status != 200:
                raise RuntimeError('Embedding unavailable')
            data = await r.json()
        rows = data.get('data', [])
        if len(rows) != 1 or rows[0].get('index') != 0:
            raise RuntimeError('Incomplete embedding')
        vec = rows[0]['embedding']
        if len(vec) != DIMENSIONS or not all(math.isfinite(n) for n in vec) or not any(vec):
            raise RuntimeError('Invalid embedding')
        return vec

    async def complete(self, messages, schema, params):
        return await complete_json(self.client, self.model, MODEL, messages, schema, params)


async def complete_json(client, endpoint, model, messages, schema, params):
    # Closing an in-flight request on cancellation also signals llama.cpp to stop.
    template = {'enable_thinking': False}
    if model == NANO_MODEL:
        # Keep a separate reasoning budget so the schema can finish within max_tokens.
        template['reasoning_effort'] = 'low'
        params = {**params, 'reasoning_budget_tokens': 0}
    payload = {
        **params,
        'model': model,
        'chat_template_kwargs': template,
        'messages': messages,
        'response_format': {'type': 'json_object', 'schema': schema},
        'stream': False,
    }
    async with client.post(endpoint + '/v1/chat/completions', json=payload, allow_redirects=False, timeout=120) as r:
        if r.status != 200:
            raise RuntimeError('Inference unavailable')
        row = (await r.json())['choices'][0]
    message = row['message']
    if message.get('tool_calls') or message.get('function_call'):
        raise ValueError('Unexpected tool request')
    if row.get('finish_reason') == 'length':
        raise DraftError('Incomplete generation')
    if row.get('finish_reason') != 'stop':
        raise ValueError('Incomplete generation')
    obj = json.loads(message['content'])
    if not isinstance(obj, dict) or any(markers.contains(v) for v in obj.values() if isinstance(v, str)):
        raise ValueError('Invalid generation')
    return obj
