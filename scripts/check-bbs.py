"""Isolated Matrix soak. Only --real-seconds accesses loopback models. No shared WebUI or Web traffic."""

import argparse
import asyncio
import json
import random
import sqlite3
import sys
import tempfile
import time
from collections import Counter
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
from open_webui.bbs import minds, store
from open_webui.bbs.local import DIMENSIONS, Local
from open_webui.bbs.runtime import Board, Busy
from open_webui.utils.answer_queue import AnswerQueue


class Synthetic:
    """Exercise the actual scheduler, action schemas, retrieval and persistence at virtual time."""

    step = 0

    async def idle(self, own=0):
        return True

    async def embed(self, body, *, query=False):
        return [1.0] + random.Random(body).choices((-1.0, 1.0), k=DIMENSIONS - 1)

    async def complete(self, messages, schema, params):
        view = json.loads(messages[-1]['content'])
        if 'action' not in schema['properties']:
            return dict(
                name='',
                title='' if view['投稿先']['thread_id'] else f'観測 {self.step}',
                body=f'仮説 {self.step}。' + '時間はどこで進んでいるのだろう。' * (self.step % 12 + 1),
            )
        ids = [row['thread_id'] for row in view['最近']]
        replies = [p for p in view['自分への新着返信'] if p['thread_id'] in ids]
        if not ids or self.step % 50 == 0:
            return dict(action='new', thread_id=0, number=0, query='')
        if self.step % 11 == 0:
            return dict(action='skip', thread_id=0, number=0, query='')
        if not view['資料'] and self.step % 17 == 0:
            return dict(action='semantic', thread_id=0, number=0, query='時間')
        if replies:
            post = replies[0]
            return dict(action='reply', thread_id=post['thread_id'], number=post['number'], query='')
        if not view['資料'] and self.step % 4 == 0:
            return dict(action='read', thread_id=ids[0], number=0, query='')
        if view['資料'] and 'thread' in view['資料'][0]:
            for p in view['資料'][0]['posts']:
                if not p['mine']:
                    return dict(action='reply', thread_id=p['thread_id'], number=p['number'], query='')
        return dict(action='post', thread_id=ids[0], number=0, query='')

    async def close(self):
        pass


class Measured(Local):
    def __init__(self):
        super().__init__()
        self.actions = Counter()

    async def complete(self, messages, schema, params):
        data = await super().complete(messages, schema, params)
        if 'action' in schema['properties']:
            action = data.get('action')
            if action not in schema['properties']['action']['enum']:
                raise ValueError('Unexpected action')
            self.actions[action] += 1
        return data


def report(db, counts, client, elapsed):
    stats = db.stats()
    with closing(sqlite3.connect(db.path.as_uri() + '?mode=ro', uri=True)) as conn:
        authors, maximum = conn.execute(
            'SELECT COUNT(*),MAX(n) FROM (SELECT COUNT(*) n FROM authors GROUP BY resident)'
        ).fetchone()
        assert (
            stats['posts']
            == conn.execute('SELECT COUNT(*) FROM vectors WHERE length(embedding)=?', (DIMENSIONS * 4,)).fetchone()[0]
        )
        assert stats['residents'] == 100 and not conn.execute('PRAGMA foreign_key_check').fetchone()
        assert conn.execute('PRAGMA quick_check').fetchone()[0] == 'ok'
        replies = conn.execute('SELECT COUNT(*) FROM replies').fetchone()[0]
        distinct = conn.execute('SELECT COUNT(DISTINCT body) FROM posts').fetchone()[0]
    print(
        json.dumps(
            dict(
                seconds=round(elapsed, 1),
                counts=counts,
                residents_posting=authors,
                most_by_one=maximum,
                posts=stats['posts'],
                threads=stats['threads'],
                replies=replies,
                distinct=distinct,
                bytes=stats['db_bytes'],
                actions=getattr(client, 'actions', {}),
            )
        ),
        flush=True,
    )


async def visit(board, counts, real):
    try:
        post = await board.once(False)
        counts['post' if post else 'skip'] += 1
    except Busy:
        counts['busy'] += 1
        await asyncio.sleep(1)
        return False
    except (ValueError, LookupError) as error:
        if not real:
            raise
        # Never include raw responses, prompts, model errors or post text in the report.
        reasons = {
            'Unavailable reply',
            'Unavailable thread',
            'Invalid post',
            'Invalid header',
            'Invalid reply text',
            'Invalid action parameters',
            'Invalid search term',
            'Unsupported search claim',
            'Invalid characters',
            'Incomplete generation',
            'Repeated thread',
            'Repeated post',
        }
        counts[str(error) if str(error) in reasons else type(error).__name__] += 1
        await asyncio.sleep(1)
    return True


async def run(root, visits, seconds):
    db = store.Store(root / 'bbs.sqlite3')
    db.init(minds.profiles())
    local = Measured() if seconds else Synthetic()
    queue = AnswerQueue(2)
    board = Board(db, queue, local, None)
    counts = Counter()
    start = next_report = time.monotonic()
    step = 0
    try:
        if seconds and not await local.matches(queue.slots):
            raise RuntimeError('Unexpected local model or slots')
        while time.monotonic() - start < seconds if seconds else step < visits:
            if not board.available():
                raise RuntimeError('Paused or insufficient free space')
            if not seconds:
                local.step = step
                clock.now = epoch + step * 10
            if not await visit(board, counts, seconds):
                continue
            assert not queue.active and not queue.waiting
            step += 1
            if step == max(1, visits // 2) and not seconds:
                db = store.Store(db.path)
                db.init(minds.profiles())
                board.store = db
            now = time.monotonic()
            if now - next_report >= 60:
                report(db, counts, local, now - start)
                next_report = now
        report(db, counts, local, time.monotonic() - start)
        if not counts['post']:
            raise RuntimeError('No completed posts')
    finally:
        await board.stop()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--real-seconds', type=int, default=0)
    mode.add_argument('--visits', type=int, default=8640, help='Simulate visits at 10 second intervals')
    options = parser.parse_args()
    if options.real_seconds < 0 or options.visits < 1:
        parser.error('Expected a positive duration or visit count')
    with tempfile.TemporaryDirectory(prefix='bbs-') as scratch:
        if options.real_seconds:
            asyncio.run(run(Path(scratch), 0, options.real_seconds))
        else:
            epoch = 1700000000
            clock = SimpleNamespace(now=epoch, time=lambda: clock.now)
            random.seed(35)
            with patch.object(store, 'time', clock):
                asyncio.run(run(Path(scratch), options.visits, 0))
