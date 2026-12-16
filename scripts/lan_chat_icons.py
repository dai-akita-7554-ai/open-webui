"""Build the local icon set in a disposable LAN Chat release snapshot (see LICENSE §4)."""

import base64
import hashlib
import sys
from pathlib import Path

from PIL import Image


def read_png(path):
    with Image.open(path, formats=['PNG']) as image:
        if image.width != image.height or image.width > 4096 or image.is_animated:
            raise ValueError(f'{path} must be a square, non-animated PNG up to 4096 pixels wide')
        return image.convert('RGBA')


def build_icons(source, static):
    icon = read_png(source / 'icon.png')
    assets = static / 'static'
    for name, size in (
        ('favicon.png', 512),
        ('favicon-96x96.png', 96),
        ('apple-touch-icon.png', 180),
        ('logo.png', 500),
        ('web-app-manifest-192x192.png', 192),
        ('web-app-manifest-512x512.png', 512),
        ('splash.png', 500),
        ('splash-dark.png', 500),
    ):
        image = icon
        if name.startswith('splash') and (source / name).exists():
            image = read_png(source / name)
        image.resize((size, size), Image.Resampling.LANCZOS).save(assets / name)
    icon.resize((32, 32), Image.Resampling.LANCZOS).save(assets / 'favicon.ico', sizes=[(32, 32)])
    png = (assets / 'favicon.png').read_bytes()
    (static / 'favicon.png').write_bytes(png)
    data = base64.b64encode(png).decode('ascii')
    (assets / 'favicon.svg').write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="512" height="512" viewBox="0 0 512 512">'
        f'<image width="512" height="512" href="data:image/png;base64,{data}"/></svg>\n'
    )
    print('LAN Chat favicon SHA-256', hashlib.sha256(png).hexdigest())


if __name__ == '__main__':
    stage = Path(__file__).resolve().parents[1]
    if not stage.name.startswith('lan-stage.') or (stage / '.git').exists():
        raise SystemExit('Run via scripts/release-lan-chat.sh in a temporary release snapshot.')
    build_icons(Path(sys.argv[1]), stage / 'static')
