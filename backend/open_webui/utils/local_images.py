"""One-shot local image rendering. Neither the prompt nor the image goes into argv or a log."""

import asyncio
import contextlib
import io
import os
from pathlib import Path
import tempfile

from PIL import Image

from open_webui.bbs.local import Local
from open_webui.utils.answer_queue import answers
from open_webui.utils.system_load import sampler

# Only operator-installed model triples may be selected. Never accept a model path or CLI options.
MODELS = {'z-image': ('z', 8), 'flux': ('flux', 4), 'anima': ('anima', 10)}
SIZES = (512, 768, 1024)
_DRIVER = '/usr/share/vulkan/icd.d/nvidia_icd.json'
_render_lock = asyncio.Lock()


def root():
    if path := os.environ.get('LAN_CHAT_IMAGE_DIR'):
        return Path(path).resolve()
    from open_webui.env import DATA_DIR

    return (DATA_DIR.parent / 'illustration').resolve()


def weights(model):
    prefix, _ = MODELS[model]
    encoder = 'safetensors' if model == 'anima' else 'gguf'
    return (f'{prefix}.gguf', f'{prefix}-encoder.{encoder}', f'{prefix}-vae.safetensors')


def models():
    if (
        answers.slots < 1
        or os.getenv('LAN_CHAT_LOCAL_GPU') != 'true'
        or os.getenv('UVICORN_WORKERS', '1') != '1'
        or not Path(_DRIVER).is_file()
    ):
        return []
    folder = root()
    if not os.access(folder / 'bin/sd-cli', os.X_OK):
        return []
    return [
        model for model in MODELS
        if all((folder / 'weights' / name).is_file() for name in weights(model))
    ]


def available_to(user):
    # Anima is reserved for personal hobby testing by the operator.
    return [name for name in models() if name != 'anima' or user.role == 'admin']


async def describe(prompt, model, choices):
    """Only an explicit description is sent to the local LLM, without any chat history or tools."""
    local = Local(os.getenv('LAN_CHAT_BBS_MODEL_PORT', '18081'), os.getenv('LAN_CHAT_BBS_EMBED_PORT', '18082'))
    try:
        if not await local.matches(answers.slots):
            raise RuntimeError('model unavailable')
        schema = {
            'type': 'object',
            'properties': {
                'model': {'type': 'string', 'enum': choices if model == 'auto' else [model]},
                'description': {'type': 'string'},
            },
            'required': ['model', 'description'],
            'additionalProperties': False,
        }
        result = await local.complete(
            [
                {'role': 'system', 'content': (
                    'Turn the provided visual request into a single English image caption, under 100 words. '
                    'Respect composition, counts, style and quoted lettering in its original language. '
                    'Describe only what is visible. No commands, markup, URLs or explanations. '
                    'Prefer z-image for photos and flux for other compositions. '
                    'Use only a model allowed by the JSON schema.'
                )},
                {'role': 'user', 'content': prompt},
            ], schema, {'temperature': 0.25, 'max_tokens': 512},
        )
        selected = result['model'] if model == 'auto' else model
        text = result['description'].strip()
        if selected not in choices or not text or len(text) > 2000 or '\x00' in text:
            raise ValueError('invalid image request')
        return selected, text
    finally:
        await local.close()


async def render(model: str, prompt: str, size: int) -> bytes:
    if model not in models() or size not in SIZES or not 1 <= len(prompt.strip()) <= 2000 or '\x00' in prompt:
        raise ValueError('invalid image request')
    async with _render_lock, asyncio.timeout(150):
        load = await sampler.snapshot(fresh=True)
        if any((load.get(name) or {}).get('free', 0) < limit * 1024**3 for name, limit in [('vram', 6), ('ram', 9)]):
            raise RuntimeError('image resources unavailable')
        return await _generate(root(), model, prompt, size)


async def _generate(folder, model, prompt, size):
    diffusion, encoder, vae = weights(model)
    binary = folder / 'bin'
    # sd-cli uses the extension to select the output codec. Only a symlink lives on tmpfs.
    with (
        os.fdopen(os.memfd_create('description'), 'wb') as source,
        os.fdopen(os.memfd_create('render'), 'rb') as output,
        tempfile.TemporaryDirectory(dir='/dev/shm') as temp,
    ):
        source.write(prompt.encode('utf-8'))
        source.flush()
        target = Path(temp) / 'render.png'
        target.symlink_to(f'/proc/self/fd/{output.fileno()}')
        proc = await asyncio.create_subprocess_exec(
            str(binary / 'sd-cli'),
            '--backend', 'vulkan0', '--max-vram', '5', '--max-ram', '7', '--offload-to-cpu',
            '--diffusion-model', diffusion, '--llm', encoder, '--vae', vae,
            '--prompt-file', f'/proc/self/fd/{source.fileno()}', '--output', str(target),
            '--threads', '2', '--sampling-method', 'euler', '--cfg-scale', '1',
            '--steps', str(MODELS[model][1]), '--seed', '-1', '-W', str(size), '-H', str(size),
            '--disable-image-metadata', '--vae-tiling',
            cwd=folder / 'weights', pass_fds=(source.fileno(), output.fileno()),
            env={'LD_LIBRARY_PATH': str(binary), 'VK_DRIVER_FILES': _DRIVER, 'HOME': temp,
                 '__GL_SHADER_DISK_CACHE': '0', 'LANG': 'C.UTF-8'},
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            if await proc.wait():
                raise RuntimeError('image generator failed')
        finally:
            if proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                await proc.wait()
        if not 0 < os.fstat(output.fileno()).st_size <= 6 * 1024**2:
            raise ValueError('invalid image size')
        data = output.read()
    with Image.open(io.BytesIO(data), formats=['PNG']) as image:
        if image.size != (size, size) or image.info:
            raise ValueError('invalid image output')
        image.verify()
    return data


async def generate(user_id, prompt, model, size, disconnected):
    """Join the foreground FIFO, with no overlap between renders or with background work."""
    ticket = await answers.enter(user_id, disconnected, exclusive=True)
    try:
        current = [name for name in models() if name != 'anima' or model == 'anima']
        if model != 'auto' and model not in current or not current:
            raise RuntimeError('image model unavailable')

        async def run():
            selected, caption = await describe(prompt, model, current)
            return selected, await render(selected, caption, size)

        task = asyncio.create_task(run())
        try:
            async with asyncio.timeout(210):
                while not task.done():
                    if await disconnected():
                        raise ConnectionAbortedError
                    await asyncio.wait({task}, timeout=0.25)
                return task.result()
        finally:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    finally:
        ticket.release()
