"""Local, transient embeddings. Never invoke the shared vector store or cache."""

import asyncio
import math

import aiohttp
from open_webui.models.config import Config
from yarl import URL


def endpoint(base, engine):
    url = URL(base)
    if (
        url.scheme not in ('http', 'https')
        or url.host not in ('localhost', '127.0.0.1', '::1')
        or url.user is not None
        or url.query
        or url.fragment
    ):
        raise ValueError('A local embedding service is required')
    return url / ('embeddings' if engine == 'openai' else 'api/embed')


async def embed(texts, query, seconds):
    config = await Config.get_many(
        'rag.embedding_engine',
        'rag.embedding_model',
        'rag.embedding_batch_size',
        'rag.embedding_query_prefix',
        'rag.embedding_content_prefix',
        'rag.openai.api_base_url',
        'rag.openai.api_key',
        'rag.ollama.base_url',
        'rag.ollama.api_key',
    )
    engine = config['rag.embedding_engine']
    if engine not in ('openai', 'ollama'):
        raise ValueError('Unsupported embedding engine')
    model = config['rag.embedding_model']
    prefix = config.get('rag.embedding_query_prefix' if query else 'rag.embedding_content_prefix') or ''
    base = config['rag.openai.api_base_url' if engine == 'openai' else 'rag.ollama.base_url']
    url = endpoint(base, engine)
    token = config.get(f'rag.{engine}.api_key')
    headers = {'Authorization': 'Bearer ' + token} if token else {}
    size = max(1, min(16, int(config.get('rag.embedding_batch_size') or 1)))
    result = []
    async with (
        asyncio.timeout(seconds),
        aiohttp.ClientSession(
            trust_env=False, cookie_jar=aiohttp.DummyCookieJar(), timeout=aiohttp.ClientTimeout(total=seconds)
        ) as client,
    ):
        for first in range(0, len(texts), size):
            batch = [prefix + t for t in texts[first : first + size]]
            async with client.post(
                url, json={'model': model, 'input': batch}, headers=headers, allow_redirects=False
            ) as r:
                if r.status != 200:
                    raise ValueError('Embedding service unavailable')
                data = await r.json()
                vectors = (
                    data['embeddings']
                    if engine == 'ollama'
                    else [item['embedding'] for item in sorted(data['data'], key=lambda row: row.get('index', 0))]
                )
                if len(vectors) != len(batch) or any(
                    not 1 <= len(v) <= 16384 or not all(math.isfinite(n) for n in v) for v in vectors
                ):
                    raise ValueError('Invalid embedding')
                result.extend(vectors)
    return {'model': model, 'vectors': result}
