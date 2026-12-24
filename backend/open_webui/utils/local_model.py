"""Resolve private requests to a permitted, direct loopback chat model."""

import asyncio
import json
import re

import httpx
from fastapi import HTTPException
from open_webui.config import BYPASS_ADMIN_ACCESS_CONTROL
from open_webui.routers.openai import get_openai_runtime_config
from open_webui.utils.model_ids import strip_provider_model_prefix
from open_webui.utils.models import check_model_access, get_all_models


async def local_target(request, model_id, user):
    if model_id not in request.app.state.MODELS:
        await get_all_models(request, user=user)
    model = request.app.state.MODELS.get(model_id)
    provider = request.app.state.OPENAI_MODELS.get(model_id)
    if (
        not model
        or not provider
        or model.get('owned_by') in ('ollama', 'router')
        or any(
            m.get(k) for m in (model, provider) for k in ('pipe', 'pipeline', 'preset', 'router', 'tether', 'owner_id')
        )
    ):
        raise HTTPException(403, 'Select a direct local model.')
    if user.role != 'admin' or not BYPASS_ADMIN_ACCESS_CONTROL:
        try:
            await check_model_access(user, model)
        except Exception:
            raise HTTPException(403, 'Model access denied.') from None
    enabled, urls, keys, configs = await get_openai_runtime_config()
    index = provider.get('urlIdx')
    if not enabled or not isinstance(index, int) or not 0 <= index < len(urls):
        raise HTTPException(403)
    url = urls[index].rstrip('/')
    config = configs.get(str(index), configs.get(urls[index], {}))
    # Match the entire configured destination. No proxy, URL credentials, redirects or remote adapters.
    if not config.get('enable', True) or not re.fullmatch(
        r'https?://(?:127\.0\.0\.1|localhost|\[::1\])(?::\d{1,5})?(?:/v1)?', url
    ):
        raise HTTPException(403, 'Local model required.')
    key = keys[index] if index < len(keys) else ''
    return url + '/chat/completions', key, strip_provider_model_prefix(model_id, config.get('prefix_id'))


async def _read_json(response, limit):
    if response.status_code != 200:
        raise ValueError
    data = bytearray()
    async for chunk in response.aiter_bytes():
        if len(data) + len(chunk) > limit:
            raise ValueError
        data.extend(chunk)
    return json.loads(data)


async def measure_context(target, text, disconnected):
    """Use llama.cpp's per-slot context. Do not send text unless the selected model is confirmed."""
    url, key, model = target
    base = url.removesuffix('/chat/completions').removesuffix('/v1')
    headers = {'Authorization': f'Bearer {key}'} if key else {}
    context = None
    try:
        async with (
            asyncio.timeout(15),
            httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=10, headers=headers) as client,
        ):
            async with client.stream('GET', base + '/props') as response:
                props = await _read_json(response, 2**20)
            n_ctx = props['default_generation_settings']['n_ctx']
            if props['model_alias'] != model or type(n_ctx) is not int or not 0 < n_ctx <= 2**24:
                raise ValueError
            context = n_ctx
            if text is None:
                return {'context': context, 'tokens': None}
            if await disconnected():
                raise HTTPException(499)
            body = {'content': text, 'add_special': False, 'parse_special': False}
            async with client.stream('POST', base + '/tokenize', json=body) as response:
                tokens = (await _read_json(response, 8 * 2**20))['tokens']
            if not isinstance(tokens, list) or (not tokens and text):
                raise ValueError
            if any(type(t) is not int or t < 0 for t in tokens):
                raise ValueError
            return {'context': context, 'tokens': len(tokens)}
    except (httpx.HTTPError, TimeoutError, KeyError, TypeError, ValueError, RecursionError):
        if context is None:
            raise HTTPException(503, 'PDFの参照に必要なモデルの入力上限を確認できません。') from None
        # Let the browser use the UTF-8 byte count as a conservative upper bound.
        return {'context': context, 'tokens': None}
