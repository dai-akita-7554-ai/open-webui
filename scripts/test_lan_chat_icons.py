import base64
import tempfile
import unittest
from pathlib import Path
from xml.etree import ElementTree

from lan_chat_icons import build_icons, prepare_favicon
from PIL import Image, UnidentifiedImageError


class IconTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = root / 'private'
        self.source.mkdir()
        self.static = root / 'static'
        self.assets = self.static / 'static'
        self.assets.mkdir(parents=True)
        self.icon = self.source / 'icon.png'
        Image.new('RGB', (512, 512), 'green').save(self.icon)

    def test_variants_and_optional_splash(self):
        Image.new('RGB', (256, 256), 'red').save(self.source / 'splash-dark.png')
        (self.source / 'private.txt').write_text('private')
        original = self.icon.read_bytes()
        build_icons(self.source, self.static)
        self.assertEqual(self.icon.read_bytes(), original)
        self.assertFalse((self.assets / 'private.txt').exists())
        for name, size in (
            ('favicon.ico', 32),
            ('favicon.png', 512),
            ('favicon-96x96.png', 96),
            ('logo.png', 500),
            ('splash.png', 500),
            ('splash-dark.png', 500),
            ('apple-touch-icon.png', 180),
            ('web-app-manifest-192x192.png', 192),
            ('web-app-manifest-512x512.png', 512),
        ):
            with Image.open(self.assets / name) as image:
                self.assertEqual(image.size, (size, size))
                self.assertEqual(image.getpixel((0, 0))[:3], (255, 0, 0) if name == 'splash-dark.png' else (0, 128, 0))
        svg = ElementTree.parse(self.assets / 'favicon.svg')
        embedded = svg.getroot()[0].attrib['href'].split(',')[1]
        png = (self.assets / 'favicon.png').read_bytes()
        self.assertEqual(base64.b64decode(embedded), png)
        self.assertEqual((self.static / 'favicon.png').read_bytes(), png)

    def test_tab_icon_and_cache_refresh(self):
        stage = self.static.parent
        (stage / 'src/routes').mkdir(parents=True)
        urls = []
        for color in ('green', 'green', 'blue'):
            Image.new('RGB', (512, 512), color).save(self.icon)
            build_icons(self.source, self.static)
            # Each build starts from the original templates.
            for source in ('src/app.html', 'src/routes/+layout.svelte'):
                (stage / source).write_bytes((Path(__file__).resolve().parents[1] / source).read_bytes())
            prepare_favicon(stage)
            self.assertEqual((self.static / 'favicon.ico').read_bytes(), (self.assets / 'favicon.ico').read_bytes())
            html = (stage / 'src/app.html').read_text()
            self.assertIn('rel="apple-touch-icon"', html)
            self.assertEqual(html.count('rel="icon"'), 1)
            self.assertNotIn('rel="shortcut icon"', html)
            self.assertNotIn('rel="icon"', (stage / 'src/routes/+layout.svelte').read_text())
            url = html.split('sizes="32x32" href="')[1].split('"')[0]
            urls.append(url)
            with Image.open(self.static / url.lstrip('/')) as icon:
                self.assertEqual(icon.size, (32, 32))
        self.assertEqual(urls[0], urls[1])
        self.assertNotEqual(urls[0], urls[2])

    def test_invalid_or_missing_icon_stops_build(self):
        Image.new('RGB', (512, 240)).save(self.icon)
        with self.assertRaises(ValueError):
            build_icons(self.source, self.static)
        self.icon.write_bytes(b'not a PNG')
        with self.assertRaises(UnidentifiedImageError):
            build_icons(self.source, self.static)
        self.icon.unlink()
        with self.assertRaises(FileNotFoundError):
            build_icons(self.source, self.static)


if __name__ == '__main__':
    unittest.main()
