"""Bound image work on the local inference path. Never rewrite the saved original."""

import asyncio
import base64
from io import BytesIO

from PIL import Image, ImageOps
from fastapi import HTTPException

MODEL = 'Qwen3.5-122B-A10B'
MAX_PIXELS = 40_000_000
MAX_IMAGES = 32
MAX_EDGE = 2048
_decode_slots = asyncio.Semaphore(2)


def _image_part(item):
    return isinstance(item, dict) and item.get('type') in ('image_url', 'input_image')


def _normalize(url, byte_limit):
    header, sep, data = url.partition(',')
    if not sep or header not in {
        'data:image/png;base64', 'data:image/jpeg;base64', 'data:image/webp;base64', 'data:image/gif;base64'
    }:
        raise ValueError('Unsupported image source')
    if len(data) > 4 * ((byte_limit + 2) // 3):
        raise ValueError('Image too large')
    raw = base64.b64decode(data, validate=True)
    if len(raw) > byte_limit:
        raise ValueError('Image too large')
    with Image.open(BytesIO(raw), formats=('JPEG', 'PNG', 'GIF', 'WEBP')) as source:
        if source.width * source.height > MAX_PIXELS or max(source.size) > 32768:
            raise ValueError('Image dimensions too large')
        # Read the first frame. Resize before conversion and remove EXIF/GPS metadata.
        source.thumbnail((MAX_EDGE, MAX_EDGE), Image.Resampling.LANCZOS)
        oriented = ImageOps.exif_transpose(source)
        if oriented.has_transparency_data:
            rgba = oriented.convert('RGBA')
            rgb = Image.new('RGB', rgba.size, 'white')
            rgb.paste(rgba, mask=rgba.getchannel('A'))
        else:
            rgb = oriented.convert('RGB')
        rgb.info.clear()
        out = BytesIO()
        if source.format == 'JPEG':
            rgb.save(out, 'JPEG', quality=95, subsampling=0)
            mime = 'jpeg'
        else:
            rgb.save(out, 'PNG', compress_level=2)
            mime = 'png'
    return f'data:image/{mime};base64,' + base64.b64encode(out.getvalue()).decode('ascii')


def select_images(messages, count=MAX_IMAGES):
    """Keep the latest user images in order, without dropping part of the current question."""
    result = list(messages)
    remaining = min(MAX_IMAGES, count)
    latest = True
    for index in reversed(range(len(result))):
        message = result[index]
        if not isinstance(message, dict) or message.get('role') != 'user':
            continue
        parts = message.get('content')
        current, latest = latest, False
        if not isinstance(parts, list):
            continue
        images = sum(map(_image_part, parts))
        if not images:
            continue
        if current and images > remaining:
            raise ValueError('Too many images')
        skip = max(0, images - remaining)
        content = []
        for part in parts:
            if not _image_part(part):
                content.append(part)
            elif skip:
                skip -= 1
            else:
                content.append(part)
                remaining -= 1
        result[index] = {**message, 'content': content or '[Earlier image omitted]'}
    return result


def prepare_messages(messages, count=MAX_IMAGES, image_mb=30):
    result = select_images(messages, count)
    for message in result:
        if not isinstance(message, dict) or message.get('role') != 'user':
            continue
        parts = message.get('content')
        if not isinstance(parts, list):
            continue
        for index, part in enumerate(parts):
            if not _image_part(part):
                continue
            image = part.get('image_url')
            url = image.get('url') if isinstance(image, dict) else image
            if not isinstance(url, str):
                raise ValueError('Missing image')
            normalized = _normalize(url, image_mb * 1_000_000)
            parts[index] = {'type': 'image_url', 'image_url': {'url': normalized}}
    return result


async def prepare_vision(request, payload):
    if payload.get('model') != MODEL:
        return
    messages = payload.get('messages') or []
    if not any(
        isinstance(m, dict) and isinstance(m.get('content'), list) and any(map(_image_part, m['content']))
        for m in messages
    ):
        return
    count, mb = MAX_IMAGES, 30
    if getattr(request.state, 'vault_inference', False):
        from open_webui.models.vault_limits import vault_limits

        limits = await vault_limits()
        count, mb = limits.imageCount, limits.imageMB
    async with _decode_slots:
        try:
            payload['messages'] = await asyncio.to_thread(prepare_messages, messages, count, mb)
        except (ValueError, OSError, SyntaxError, Image.DecompressionBombError) as exc:
            raise HTTPException(422, 'Invalid image or image limit exceeded') from exc
