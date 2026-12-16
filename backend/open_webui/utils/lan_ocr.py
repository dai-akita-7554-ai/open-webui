"""Offline PP-OCRv6 for LAN Chat. No downloaded models or saved OCR sidecars."""

import hashlib
import logging
import re
import threading
import time
from collections import OrderedDict
from functools import lru_cache
from pathlib import Path

log = logging.getLogger(__name__)
MAX_CHARS = 8192
MAX_LINES = 128
_TTL = 600
_cache = OrderedDict()
_lock = threading.Lock()
_expiry = None


def _expire():
    global _expiry
    with _lock:
        now = time.monotonic()
        while _cache and next(iter(_cache.values()))[0] <= now:
            _cache.popitem(last=False)
        _expiry = None
        if _cache:
            _schedule_expiry()


def _schedule_expiry():
    global _expiry
    if _expiry is None:
        _expiry = threading.Timer(max(1, next(iter(_cache.values()))[0] - time.monotonic()), _expire)
        _expiry.daemon = True
        _expiry.start()


def _remember(key, text):
    _cache[key] = (time.monotonic() + _TTL, text)
    _cache.move_to_end(key)
    while len(_cache) > 128:
        _cache.popitem(last=False)
    _schedule_expiry()


def remember_copy(owner, raw, text):
    # Large inline images are resized before entering the JSON request.
    with _lock:
        _remember((owner, hashlib.sha256(raw).digest()), text)


def recognize(owner, raw, image):
    # Serialize CPU work, including first load. Never retain images or log their contents.
    key = (owner, hashlib.sha256(raw).digest())
    with _lock:
        cached = _cache.get(key)
        if cached and cached[0] > time.monotonic():
            return cached[1]
        try:
            text = _engine().read(image)
        except Exception as exc:
            log.warning('Local image OCR unavailable (%s)', type(exc).__name__)
            return None
        _remember(key, text)
        return text


@lru_cache(maxsize=1)
def _engine():
    return Reader()


def _screen_rows(image, boxes):
    """Snap tightly spaced screen lines to blank rows instead of overlapping detector crops."""
    import numpy as np

    h, w = image.shape[:2]
    if w * h > 9_000_000:
        return
    # Suppress the frame of light or dark panels. Work in original pixel coordinates.
    grey = image.mean(axis=2, dtype=np.float32)
    background = np.median(grey[::4, ::4])
    if 45 < background < 210:
        return
    ink = grey < 210 if background >= 210 else grey > 45
    ink[ink.mean(axis=1) > 0.9, :] = False
    frame = ink.mean(axis=0) > 0.9
    ink[:, frame] = False
    spans = np.flatnonzero(np.diff(np.pad(ink.any(axis=1).astype('int8'), 1))).reshape(-1, 2)
    spans = [(a, b) for a, b in spans if b - a >= 4]
    # Several overlapping detections may split or repeat characters in one label.
    if len(spans) == 1:
        top, bottom = spans[0]
        height = bottom - top
        columns = np.flatnonzero(ink[top:bottom].any(axis=0))
        left, right = columns[[0, -1]]
        if height < 0.9 * h and right - left > height and np.diff(columns).max() < height:
            pad = max(1, height // 12)
            return [image[max(0, top - pad):bottom + pad, max(0, left - pad):right + pad + 1]]
        return
    if not (3 <= len(spans) <= MAX_LINES and 0.8 * len(boxes) <= len(spans) <= 1.2 * len(boxes)):
        return
    centers = np.array([box[:, 1].mean() for box in boxes])
    rows = []
    for top, bottom in spans:
        if not ((centers >= top - 1) & (centers <= bottom + 1)).any():
            return
        left, right = np.flatnonzero(ink[top:bottom].any(axis=0))[[0, -1]]
        if right - left < 3:
            return
        rows.append(image[max(0, top - 1):bottom + 1, max(0, left - 1):right + 2])
    return rows


class Reader:
    def __init__(self):
        import onnxruntime as ort
        import rapidocr

        models = Path(rapidocr.__file__).parent / 'models'
        self.detector = rapidocr.RapidOCR(params={
            'Global.log_level': 'error',
            'Det.model_path': str(models / 'PP-OCRv6_det_small.onnx'),
            'Det.limit_side_len': 1536,
            'Det.limit_type': 'max',
            'EngineConfig.onnxruntime.intra_op_num_threads': 3,
            'EngineConfig.onnxruntime.inter_op_num_threads': 1,
        })
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 3
        opts.enable_cpu_mem_arena = False
        self.session = ort.InferenceSession(
            str(models / 'PP-OCRv6_rec_small.onnx'), opts, providers=['CPUExecutionProvider']
        )
        self.alphabet = [''] + self.session.get_modelmeta().custom_metadata_map['character'].splitlines() + [' ']

    def line(self, image):
        import cv2
        import numpy as np

        if not image.size:
            return ''
        if np.median(image[0]) < 80 and np.median(image[-1]) < 80:
            image = 255 - image
        image = cv2.copyMakeBorder(image, 1, 1, 3, 3, cv2.BORDER_CONSTANT, value=(255, 255, 255))
        width = min(2048, max(24, round(48 * image.shape[1] / image.shape[0])))
        scaled = cv2.resize(image, (width, 48), interpolation=cv2.INTER_CUBIC)
        tensor = scaled.transpose(2, 0, 1)[None].astype('float32') / 127.5 - 1
        scores = self.session.run(None, {'x': tensor})[0][0]
        ids = scores.argmax(axis=1)
        # CTC blank and consecutive duplicates are not output characters.
        steps = np.flatnonzero((ids != 0) & np.r_[True, ids[1:] != ids[:-1]])
        if not len(steps) or scores[steps, ids[steps]].mean() < 0.65:
            return ''
        return ''.join(self.alphabet[ids[i]] for i in steps).strip()

    def read(self, image):
        import cv2
        import numpy as np

        if min(image.size) < 8:
            return ''
        bgr = cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2BGR)
        detected = self.detector(bgr, use_cls=False, use_rec=False)
        boxes = detected.boxes
        if boxes is None or not len(boxes):
            return ''
        rows = _screen_rows(bgr, boxes)
        if rows is None:
            rows = []
            for box in boxes[:MAX_LINES]:
                x, y, w, h = cv2.boundingRect(box.astype('float32'))
                rows.append(bgr[max(0, y):y+h, max(0, x):x+w])
        lines = []
        used = 0
        for row in rows:
            text = self.line(row)
            if text:
                lines.append(text)
                used += len(text) + 1
                if used >= MAX_CHARS:
                    break
        return '\n'.join(lines)[:MAX_CHARS]


def join_url(text):
    """Join a single wrapped URL. Preserve case, punctuation and percent escapes verbatim."""
    lines = text.splitlines()
    if not lines or not re.match(r'https?://', lines[0], re.I):
        return '', text
    parts = []
    for line in lines:
        if not re.fullmatch(r"[a-zA-Z0-9._~:/?#\[\]@!$&'()*+,;=%-]+", line):
            break
        if parts and re.match(r'https?://', line, re.I):
            return '', text
        parts.append(line)
    url = ''.join(parts)
    return url, '\n'.join([url, *lines[len(parts):]])
