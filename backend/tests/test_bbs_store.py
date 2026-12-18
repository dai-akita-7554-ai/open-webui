"""All tests use temporary private databases and synthetic post/vector data."""

import sqlite3
import struct
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from open_webui.bbs import store

ONE = [1, 0.125, -0.25]
TWO = [-1, 0, 0.5]
PEOPLE = [{'voice': 'private-a', 'interest': '科学'}, {'voice': 'private-b', 'frequency': 0.25}]


class StoreTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.board = store.Store(Path(tmp.name) / 'board' / 'test.sqlite3')
        self.board.init(PEOPLE)

    def test_persistence_and_recovery(self):
        b = self.board
        self.assertEqual(b.settings(), {'enabled': False, 'web': True, 'interval': 0})
        self.assertEqual(b.stats()['posts'], 0)
        self.assertEqual(b.path.stat().st_mode & 0o777, 0o600)
        b.configure(True, False, 0)
        b.post(None, '科学', '', '内緒の名前ではない', ONE, resident_id=1)
        b.post(1, '', '名無し', '>>1 誰？', TWO)
        backup = b.path.parent / 'backup.sqlite3'
        with closing(sqlite3.connect(b.path)) as src, closing(sqlite3.connect(backup)) as dst:
            src.backup(dst)
        b.delete(1)
        restored = store.Store(backup)
        restored.init([{'voice': 'new'}])
        self.assertEqual(restored.settings(), dict(enabled=True, web=False, interval=0))
        self.assertEqual(restored.context(1)['profile'], PEOPLE[0])
        self.assertEqual(restored.context(1)['replies'][0]['number'], 2)
        self.assertEqual(restored.search('科学')[0]['number'], 1)
        self.assertEqual(restored.search('科学', ONE)[0]['number'], 1)
        self.assertEqual(restored.stats()['residents'], 2)
        self.assertTrue(b.thread(1)['posts'][0]['deleted'])

    def test_unrelated_database_and_future_schema_refused_without_modification(self):
        b = self.board
        with self.assertRaises(ValueError):
            store.Store(Path(__file__))
        path = b.path.parent / 'foreign.sqlite3'
        with closing(sqlite3.connect(path)) as db:
            db.execute('CREATE TABLE existing(x)')
        data = path.read_bytes()
        with self.assertRaises(ValueError):
            store.Store(path).init(PEOPLE)
        self.assertEqual(data, path.read_bytes())
        with closing(sqlite3.connect(b.path)) as db:
            db.execute('PRAGMA user_version=2')
        with self.assertRaises(ValueError):
            b.init(PEOPLE)
        with self.assertRaises(ValueError):
            b.rebuild_indexes()
        with closing(sqlite3.connect(b.path)) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 2)

    def test_index_recovery_and_rollback_on_missing_vector(self):
        b = self.board
        b.post(None, '天文', '', '太陽', ONE, 1)
        b.post(1, '', '', '>>1 地球', TWO)
        b.post(1, '', '', '火星', TWO)
        b.delete(3)
        with closing(sqlite3.connect(b.path)) as db, db:
            db.execute("INSERT INTO words(words) VALUES('delete-all')")
            db.execute('DELETE FROM bands')
        self.assertEqual(b.search('天文'), [])
        b.rebuild_indexes()
        self.assertEqual([post['id'] for post in b.search('天文')], [1])
        self.assertEqual(b.search('火星'), [])
        self.assertEqual(b.context(1)['replies'][0]['number'], 2)
        with patch.object(store, 'EXACT', 1):
            self.assertEqual(b.search('類似', TWO)[0]['id'], 2)
        with closing(sqlite3.connect(b.path)) as db, db:
            original = db.execute('SELECT embedding FROM vectors WHERE post=2').fetchone()[0]
            self.assertEqual(original, struct.pack('<fff', *TWO))
            db.execute('DELETE FROM vectors WHERE post=2')
        with self.assertRaises(ValueError):
            b.rebuild_indexes()
        self.assertEqual(b.search('地球')[0]['id'], 2)
        with closing(sqlite3.connect(b.path)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM bands').fetchone()[0], 2 * store.BANDS)

    def test_public_post_has_no_provenance_and_residents_recognize_only_their_own(self):
        b = self.board
        first = b.post(None, 'テスト', '同名', '一人目', ONE, 1)
        b.post(1, '', '同名', '二人目', ONE, 2)
        b.post(1, '', '同名', '三人目', ONE)
        empty = b.post(1, '', ' ', '四人目', ONE, 1)
        self.assertEqual(empty['name'], '名無しさん')
        fields = {'id', 'thread_id', 'number', 'name', 'body', 'created', 'deleted'}
        self.assertEqual(set(first), fields)
        for row in b.thread(1)['posts']:
            self.assertEqual(set(row), fields)
        for row in b.search('人目'):
            self.assertEqual(set(row), fields | {'title'})
        self.assertEqual([p['mine'] for p in b.read(1, 1)['posts']], [True, False, False, True])
        self.assertEqual([p['mine'] for p in b.read(1, 2)['posts']], [False, True, False, False])
        self.assertEqual([p['mine'] for p in b.search('人目', resident_id=1)], [True, False, False, True])
        self.assertEqual([p['number'] for p in b.context(1)['memory']], [4, 1])
        self.assertEqual([t['id'] for t in b.context(1)['participating']], [1])
        self.assertEqual([p['number'] for p in b.context(2)['memory']], [2])
        self.assertNotIn('private-b', str(b.context(1)))
        self.assertEqual(set(b.activity()), {'posts', 'threads', 'today', 'first', 'hourly_24h'})

    def test_vectors_fts_and_indexes(self):
        b = self.board
        b.post(None, '科学について', '', '【空白】異世界のＡＩ', ONE)
        b.post(1, '', '', '世界の別の住人', TWO)
        self.assertEqual(b.stats()['vector_bytes'], 24)
        with closing(sqlite3.connect(b.path)) as db:
            rows = db.execute('SELECT embedding FROM vectors ORDER BY post').fetchall()
            self.assertEqual([r[0] for r in rows], [struct.pack('<fff', *v) for v in (ONE, TWO)])
        self.assertEqual(b.context(1)['related'][0]['id'], 1)
        self.assertEqual([p['id'] for p in b.search('世界')], [2, 1])
        self.assertEqual(b.search('異')[0]['id'], 1)
        self.assertEqual(b.search('科学 ai 【空白】')[0]['id'], 1)
        self.assertEqual(b.search('住人" OR *'), [])
        self.assertEqual([p['id'] for p in b.search('類似', TWO)], [2, 1])
        with patch.object(store, 'EXACT', 1):
            self.assertEqual(b.search('類似', ONE, limit=1)[0]['id'], 1)
        for v in [[1], [0, 0, 0], [float('nan'), 1, 0], [1, float('inf'), 2], [[1, 2, 3]]]:
            with self.assertRaises(ValueError):
                b.post(1, '', '', 'invalid', v)
            with self.assertRaises(ValueError):
                b.search('意味', v)
        self.assertEqual(b.stats()['posts'], 2)
        self.assertEqual(b.search('invalid'), [])

    def test_atomic_guard_covers_mood_replies_post_and_search(self):
        b = self.board
        with self.assertRaises(ValueError):
            b.post(None, '初回', '', '取消', [1, 0], guard=lambda: False)
        self.assertEqual(b.stats()['threads'], 0)
        b.post(None, '誰？', '', '私', ONE, 1)
        b.post(1, '', '', '>>1 >>1 重複アンカー', ONE)
        before = b.context(1)
        self.assertEqual(len(before['replies']), 1)
        b.post(1, '', '', '>>1 私も', ONE)
        profile = dict(PEOPLE[0], mood=[0.123])
        args = (before['seen'], profile)
        with self.assertRaises(ValueError):
            b.mark(1, *args, guard=lambda: False)
        with self.assertRaises(ValueError):
            b.post(1, '', '', '>>2 取消', ONE, 1, mark=args, guard=lambda: False)
        self.assertEqual(b.stats()['posts'], 3)
        self.assertEqual(b.stats()['vector_bytes'], 36)
        self.assertEqual(b.search('取消'), [])
        self.assertEqual(len(b.context(1)['replies']), 2)
        self.assertEqual(b.context(1)['profile'], PEOPLE[0])
        b.post(1, '', '', '>>2 返答', ONE, 1, mark=args, guard=lambda: True)
        after = b.context(1)
        self.assertEqual(after['profile'], profile)
        self.assertEqual([p['number'] for p in after['replies']], [3])
        self.assertEqual(b.choose(), 2)
        b.mark(1, after['seen'], profile)
        b.post(1, '', '', '>>1 自分への返信', ONE, 1)
        self.assertEqual(b.context(1)['replies'], [])
        self.assertEqual(b.thread(1)['posts'][-1]['number'], 5)

    def test_rejected_inputs_and_independent_threads(self):
        b = self.board
        for title, name, body in [
            ('', '', 'x'),
            ('題', 'a', '  '),
            ('a' * 121, '', 'x'),
            ('題', 'a' * 41, 'x'),
            ('題', '', 'x' * 4001),
            ('題', 'a\nb', 'x'),
            ('題', '', 'x\x00'),
            ('題', '', '>>1'),
        ]:
            with self.assertRaises(ValueError):
                b.post(None, title, name, body, ONE)
        with self.assertRaises(LookupError):
            b.thread(999)
        with self.assertRaises(LookupError):
            b.post(999, '', '', 'test', ONE)
        b.post(None, '題', '', '私', ONE, 1)
        b.post(1, '', '', '>>1 発言', ONE)
        b.post(None, '次', '', 'ここは誰？', ONE, 2)
        with self.assertRaises(ValueError):
            b.post(None, '次', '', '同じ題', ONE, 2)
        with self.assertRaises(ValueError):
            b.post(2, '', '', 'ここは誰？', ONE, 2)
        for body in ('>>2 他スレへのリンク', '>>0', '>>1001'):
            with self.assertRaises(ValueError):
                b.post(2, '', '', body, ONE)
        b.post(2, '', '', '>>1 返事', ONE)
        self.assertEqual([p['thread_id'] for p in b.context(1)['replies']], [1])
        self.assertEqual([p['thread_id'] for p in b.context(2)['replies']], [2])

    def test_tombstones_do_not_renumber_reuse_or_expose_text(self):
        b = self.board
        b.post(None, '消える題', '名前', '消える文章', ONE, 1)
        b.post(1, '', '', '>>1 残る', TWO, 2)
        b.delete(1)
        self.assertEqual(b.context(1)['replies'], [])
        self.assertEqual(b.context(1)['memory'], [])
        self.assertEqual(b.stats()['vector_bytes'], 12)
        self.assertEqual(b.stats()['posts'], 1)
        self.assertNotIn('消える', str(b.thread(1)))
        self.assertTrue(b.thread(1)['posts'][0]['deleted'])
        self.assertEqual(b.search('消える'), [])
        self.assertEqual(b.search('消える', ONE)[0]['id'], 2)
        with self.assertRaises(LookupError):
            b.delete(1)
        with self.assertRaises(ValueError):
            b.post(1, '', '', '>>1 削除済み', ONE)
        self.assertEqual(b.post(1, '', '', '続き', ONE)['number'], 3)
        with closing(sqlite3.connect(b.path)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM bands WHERE post=1').fetchone()[0], 0)
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(), [])

    def test_concurrent_posting_paging_capped_threads_and_backlog(self):
        b = self.board
        b.post(None, '最初', '', '開始', ONE, 1)
        with ThreadPoolExecutor(max_workers=4) as pool:
            posts = list(pool.map(lambda i: b.post(1, '', '', f'>>1 返信{i}', ONE), range(20)))
        self.assertEqual(sorted(p['number'] for p in posts), list(range(2, 22)))
        c = b.context(1)
        self.assertEqual(len(c['replies']), 15)
        b.mark(1, c['seen'], c['profile'])
        self.assertEqual(len(b.context(1)['replies']), 5)
        self.assertEqual([p['number'] for p in b.read(1, 2)['posts']], list(range(7, 22)))
        self.assertEqual(b.read(1, 2, 18)['posts'][0]['number'], 19)
        with patch.object(store, 'CAP', 22):
            b.post(1, '', '', '最後', ONE)
        with self.assertRaises(ValueError):
            b.post(1, '', '', '超過', ONE)
        for i in range(43):
            b.post(None, f'新規{i}', '', '文章', ONE)
        page = b.threads()
        second = b.threads(before=page['next'])
        self.assertEqual(len(page['items']), 40)
        self.assertEqual([t['id'] for t in second['items']], [4, 3, 2])
        self.assertIsNone(second['next'])
        b.close(3)
        self.assertEqual([t['id'] for t in b.threads(archive=True)['items']], [3, 1])
