"""One temporary local llama.cpp process for a selected BBS resident's visit."""

import asyncio
import contextlib
import json
import logging
import os
import tempfile
from pathlib import Path

import aiohttp

from open_webui.bbs import budget
from open_webui.bbs.local import complete_json
from open_webui.utils.system_load import sampler

MODEL = 'Qwen3-4B-Instruct-2507'
# HTTP over the private Unix socket only, with no TCP listener.
_ENDPOINT = 'http://localhost'


def residents(store):
    """The private opt-in list is separate from both resident memory and public posts."""
    if os.getenv('LAN_CHAT_LOCAL_GPU') != 'true':
        return frozenset()
    path = store.path.parent / '4b-residents.json'
    try:
        ids = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(ids, list) or len(ids) != 20 or any(type(i) is not int for i in ids):
            raise ValueError
        roles = store.resident_roles()
        if len(set(ids)) != 20 or any(i not in roles or roles[i] == 'verify' for i in ids):
            raise ValueError
        return frozenset(ids)
    except FileNotFoundError:
        pass
    except (ValueError, OSError):
        logging.getLogger(__name__).warning('Invalid BBS 4B roster. Using the primary model.')
    return frozenset()


async def _start(temp, socket):
    from open_webui.env import DATA_DIR
    from open_webui.utils import local_images

    load = await sampler.snapshot(fresh=True)
    if any((load.get(key) or {}).get('free', 0) < limit * 1024**3 for key, limit in [('vram', 6), ('ram', 5)]):
        raise RuntimeError('Insufficient resources for BBS model')
    # Executables stay in the application installation even when the board moves.
    engine = DATA_DIR.parent / 'engine' / 'llama-b13802'
    cuda = DATA_DIR.parent / 'engine' / 'cudart-llama-b13802-bin-ubuntu-cuda-12.8-x64'
    model = local_images.root() / 'weights' / 'z-encoder.gguf'
    spawn = asyncio.create_subprocess_exec(
        str(engine / 'llama-server'),
        '--host',
        socket,
        '--alias',
        MODEL,
        '--model',
        str(model),
        '--parallel',
        '1',
        '--ctx-size',
        str(budget.CONTEXT),
        '--fit',
        'off',
        '--gpu-layers',
        '99',
        '--flash-attn',
        'on',
        '--cache-type-k',
        'q8_0',
        '--cache-type-v',
        'q8_0',
        '--batch-size',
        '512',
        '--ubatch-size',
        '256',
        '--threads',
        '2',
        '--threads-batch',
        '2',
        '--threads-http',
        '2',
        '--cache-ram',
        '0',
        '--no-context-shift',
        '--no-mmproj',
        '--offline',
        '--no-webui',
        '--no-slots',
        '--no-chat-input-special',
        '--jinja',
        cwd=temp,
        env={'LD_LIBRARY_PATH': f'{engine}:{cuda}', 'HOME': temp, 'LANG': 'C.UTF-8', 'CUDA_CACHE_DISABLE': '1'},
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    # Even if a foreground task arrives between fork and obtaining the process
    # handle, the owner of the GPU ticket must reap the child before admitting it.
    task = asyncio.create_task(spawn)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        with contextlib.suppress(OSError):
            await _release(await task)
        raise


async def _ready(client, process):
    async with asyncio.timeout(35):
        while process.returncode is None:
            try:
                async with client.get(_ENDPOINT + '/props', allow_redirects=False, timeout=3) as response:
                    if response.status == 200:
                        props = await response.json()
                        if (
                            props.get('model_alias') != MODEL
                            or props.get('total_slots') != 1
                            or props.get('default_generation_settings', {}).get('n_ctx') != budget.CONTEXT
                        ):
                            raise RuntimeError('Unexpected BBS model settings')
                        return
                    if response.status != 503:
                        raise RuntimeError('BBS model unavailable')
            except aiohttp.ClientConnectorError:
                pass  # The child has not bound its socket yet.
            await asyncio.sleep(0.05)
    raise RuntimeError('BBS model exited')


async def _count(client, messages):
    async def request(path, payload):
        async with client.post(_ENDPOINT + path, json=payload, allow_redirects=False, timeout=5) as response:
            if response.status != 200:
                raise RuntimeError('Unable to measure BBS input')
            return await response.json()

    rendered = await request(
        '/apply-template',
        {
            'messages': messages,
            'add_generation_prompt': True,
            'chat_template_kwargs': {'enable_thinking': False},
        },
    )
    tokens = await request('/tokenize', {'content': rendered['prompt'], 'add_special': False, 'parse_special': True})
    return len(tokens['tokens'])


async def _release(process):
    # This stateless, read-only worker has no files to flush. Reap even if the
    # first cancellation arrives while exiting a normally completed visit.
    if process.returncode is None:
        with contextlib.suppress(ProcessLookupError):
            process.kill()
    try:
        await process.wait()
    except asyncio.CancelledError:
        await process.wait()
        raise


@contextlib.asynccontextmanager
async def visit():
    with tempfile.TemporaryDirectory(dir='/dev/shm') as temp:
        socket = str(Path(temp) / 'bbs.sock')
        process = await _start(temp, socket)
        try:
            async with aiohttp.ClientSession(
                connector=aiohttp.UnixConnector(path=socket),
                cookie_jar=aiohttp.DummyCookieJar(),
                trust_env=False,
            ) as client:
                await _ready(client, process)

                async def complete(messages, schema, params):
                    fitted = await budget.fit(messages, params['max_tokens'], lambda rows: _count(client, rows))
                    return await complete_json(client, _ENDPOINT, MODEL, fitted, schema, params)

                yield complete
        finally:
            await _release(process)
