import base64
import unittest
from io import BytesIO
from unittest.mock import patch

from PIL import Image

from open_webui.utils.lan_vision import prepare_messages


def part(fmt='PNG', color='red', size=(60, 80)):
    buf = BytesIO()
    im = Image.new('RGB', size, color)
    exif = im.getexif()
    exif[270] = 'private description'
    im.save(buf, fmt, exif=exif.tobytes())
    url = f'data:image/{fmt.lower()};base64,' + base64.b64encode(buf.getvalue()).decode()
    return {'type': 'image_url', 'image_url': {'url': url}}


def user(*parts):
    return {'role': 'user', 'content': [{'type': 'text', 'text': 'look'}, *parts]}


def decode(item):
    return Image.open(BytesIO(base64.b64decode(item['image_url']['url'].split(',')[1])))


class TestVision(unittest.TestCase):
    def test_bounds_and_original(self):
        for fmt in ('JPEG', 'PNG', 'WEBP', 'GIF'):
            original = user(part(fmt, size=(2700, 270)))
            item = prepare_messages([original])[0]['content'][1]
            self.assertEqual(decode(original['content'][1]).size, (2700, 270))
            self.assertEqual(decode(item).size, (2048, 205))
            self.assertFalse(decode(item).getexif())
            self.assertIn(decode(item).format, ('PNG', 'JPEG'))

    def test_history_order(self):
        a, b = user(part(), part(color='blue')), user(part(color='green'))
        result = prepare_messages([a, b], 2)
        self.assertEqual(len(result[0]['content']), 2)
        self.assertEqual(decode(result[0]['content'][1]).getpixel((0, 0)), (0, 0, 255))
        self.assertEqual(len(prepare_messages([a, b, {'role': 'user', 'content': 'again'}])[0]['content']), 3)
        with self.assertRaises(ValueError):
            prepare_messages([a], 1)

    def test_image_limit(self):
        from open_webui.models.vault_limits import VaultLimits

        self.assertEqual(VaultLimits().imageCount, 32)
        self.assertEqual(VaultLimits(imageCount=4).imageCount, 4)
        with self.assertRaises(ValueError):
            VaultLimits(imageCount=33)
        image = part()
        current = user(*([image] * 32))
        history, latest = prepare_messages([user(image), current])
        self.assertEqual(history['content'], current['content'][:1])
        self.assertEqual(len(latest['content']), 33)
        with self.assertRaisesRegex(ValueError, 'Too many images'):
            prepare_messages([user(*([image] * 33))])

    def test_invalid(self):
        for url in ('http://example.org/photo.png', 'data:image/png;base64,***', 'data:image/gif;base64,AAAA'):
            with self.assertRaises((ValueError, OSError)):
                prepare_messages([user({'type': 'image_url', 'image_url': {'url': url}})])
        with patch('open_webui.utils.lan_vision.MAX_PIXELS', 10), self.assertRaises(ValueError):
            prepare_messages([user(part())])
        with self.assertRaises(ValueError):
            prepare_messages([user(part())], image_mb=0)
