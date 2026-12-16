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


class TestLocalOCR(unittest.TestCase):
    def test_projection_matches_text_rows(self):
        import numpy as np
        from open_webui.utils.lan_ocr import _screen_rows

        pixels = np.full((80, 100, 3), 255, dtype=np.uint8)
        pixels[:, 0] = 0
        boxes = []
        for y in (10, 28, 46):
            pixels[y:y+12, 4:80:2] = 0
            boxes.append(np.array([[1, y-4], [85, y-4], [85, y+16], [1, y+16]]))
        rows = _screen_rows(pixels, boxes)
        self.assertEqual([a.shape for a in rows], [(14, 77, 3)] * 3)

    def test_one_line_with_overlapping_detections(self):
        import numpy as np
        from open_webui.utils.lan_ocr import _screen_rows

        for background in (0, 255):
            pixels = np.full((60, 120, 3), background, dtype=np.uint8)
            pixels[20:40, 10:110:4] = 255 - background
            boxes = [np.array([[x, 16], [x + 60, 16], [x + 60, 44], [x, 44]]) for x in (0, 60)]
            rows = _screen_rows(pixels, boxes)
            self.assertEqual(len(rows), 1)
            self.assertGreaterEqual(rows[0].shape[1], 97)

    def test_url(self):
        from open_webui.utils.lan_ocr import join_url

        text = 'https://example.org/?a=Ab%\nE3%81%82&b=2\nタップして表示'
        url, joined = join_url(text)
        self.assertEqual(url, 'https://example.org/?a=Ab%E3%81%82&b=2')
        self.assertEqual(joined, url + '\nタップして表示')
        for other in ('no link', 'https://a.example\nhttps://b.example', ''):
            self.assertEqual(join_url(other), ('', other))

    @patch('open_webui.utils.lan_ocr.recognize')
    def test_inference_only(self, read):
        sizes = []
        values = iter(['ABC-123', '', 'https://example.org/?a=\nZ'])

        def capture(owner, raw, image):
            sizes.append(image.size)
            return next(values)

        read.side_effect = capture
        source = user(part(size=(2700, 270)), part(), part())
        output = prepare_messages([source], owner='alice')[0]['content']
        self.assertEqual(len(source['content']), 4)
        self.assertEqual(sizes[0], (2700, 270))
        self.assertEqual(decode(output[1]).size, (2048, 205))
        self.assertEqual([p['type'] for p in output], ['text', 'image_url', 'text', 'image_url', 'image_url', 'text'])
        self.assertIn('ABC-123', output[2]['text'])
        self.assertIn('https://example.org/?a=Z', output[-1]['text'])
        self.assertEqual(len(prepare_messages([source])[0]['content']), 4)

    @patch('open_webui.utils.lan_ocr._engine')
    def test_reuse_isolated_per_owner(self, engine):
        from open_webui.utils import lan_ocr

        with patch.object(lan_ocr, '_cache', lan_ocr.OrderedDict()):
            engine.return_value.read.side_effect = ['abc', 'def']
            for owner, expected in [('a', 'abc'), ('a', 'abc'), ('b', 'def')]:
                self.assertEqual(lan_ocr.recognize(owner, b'raw', None), expected)
            self.assertEqual(engine.return_value.read.call_count, 2)

    @patch('open_webui.utils.lan_ocr._engine', side_effect=OSError)
    def test_recognizer_failure_preserves_vision(self, engine):
        result = prepare_messages([user(part())], owner='other')
        self.assertEqual(len(result[0]['content']), 2)
        self.assertEqual(decode(result[0]['content'][1]).size, (60, 80))

    @patch('open_webui.utils.lan_ocr.recognize', return_value='x' * 8192)
    def test_latest_first_budget(self, read):
        result = prepare_messages([user(part()), user(part(), part(), part())], owner='a')
        self.assertEqual(len(result[0]['content']), 2)
        self.assertEqual(read.call_count, 3)
        for part_data in result[-1]['content'][2::2]:
            self.assertIn('x' * 8000, part_data['text'])
