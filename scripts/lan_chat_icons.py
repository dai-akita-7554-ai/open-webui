"""Build the local icon set in a disposable LAN Chat release snapshot (see LICENSE §4)."""

import base64
import hashlib
import re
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


def prepare_favicon(stage):
    """Give the tab a single, small icon with a distinct URL when its pixels change."""
    assets = stage / 'static/static'
    ico = (assets / 'favicon.ico').read_bytes()
    (stage / 'static/favicon.ico').write_bytes(ico)
    with Image.open(assets / 'favicon.png') as image:
        tab = image.convert('RGBA').resize((32, 32), Image.Resampling.LANCZOS)
    digest = hashlib.sha256(tab.tobytes()).hexdigest()[:16]
    name = f'favicon-{digest}.png'
    tab.save(assets / name)
    link = f'<link rel="icon" type="image/png" sizes="32x32" href="/static/{name}" />'

    # Only edit the temporary build inputs. Keep apple-touch-icon and other links intact.
    pattern = re.compile(r'<link\b[^>]*\brel="(?:shortcut )?icon"[^>]*>')
    for relative in ('src/app.html', 'src/routes/+layout.svelte'):
        path = stage / relative
        text = path.read_text()
        links = pattern.findall(text)
        if not links or any('/static/favicon' not in item for item in links):
            raise ValueError(f'Review upstream favicon links in {relative}')
        # The initial HTML remains present after Svelte mounts. Avoid a second runtime override.
        replacement = link if relative == 'src/app.html' else ''
        text = pattern.sub(replacement, text, count=1)
        if len(links) > 1:
            for item in links[1:]:
                text = text.replace(item, '')
        path.write_text(text)
    print('LAN Chat tab icon', name)


if __name__ == '__main__':
    stage = Path(__file__).resolve().parents[1]
    if not stage.name.startswith('lan-stage.') or (stage / '.git').exists():
        raise SystemExit('Run via scripts/release-lan-chat.sh in a temporary release snapshot.')
    if len(sys.argv) > 1:
        build_icons(Path(sys.argv[1]), stage / 'static')
    prepare_favicon(stage)
