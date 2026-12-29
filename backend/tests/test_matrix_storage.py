"""Synthetic SQLite copies in two private directories. No live application settings or mounts."""

import os
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from open_webui.bbs.storage import location
from open_webui.bbs.store import Store
from open_webui.makai.store import Paper

PROFILES = [{'voice': 'test'}]
PICTURE = b'\x00synthetic-image\xff'


class MatrixStorageTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ))
        os.environ.pop('LAN_CHAT_MATRIX_DIR', None)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.data = self.root / 'data'
        self.public = self.root / 'static', self.root / 'public'
        self.target = self.root / 'external'
        self.marker = self.data / '.matrix-location'

        # The original independent databases and settings remain available for comparison.
        self.board = Store(self.data / 'matrix' / 'bbs.sqlite3')
        self.board.init(PROFILES)
        self.board.configure(True, False, 123)
        self.board.post(None, '科学', '', '昨日の投稿', [1, 0])
        self.paper = Paper(self.board.path.with_name('makai.sqlite3'))
        self.paper.init(True)
        with self.paper.connect(write=True) as db:
            db.execute(
                "INSERT INTO issues(day,state,title,body,picture) VALUES ('2026-01-01','public','号外','本文',?)",
                (PICTURE,),
            )
        self.paper.post(1, '読者', '前のコメント')

    def copy(self, target):
        target.mkdir(mode=0o700, parents=True)
        for original in (self.board.path, self.paper.path):
            dest = target / original.name
            dest.touch(mode=0o600)
            with closing(sqlite3.connect(original)) as src, closing(sqlite3.connect(dest)) as dst:
                src.backup(dst)

    def start(self):
        directory, guard = location(self.data, self.public)
        board = Store(directory / 'bbs.sqlite3', external=guard)
        board.init(PROFILES)
        paper = Paper(directory / 'makai.sqlite3', external=guard)
        paper.init(False)
        return board, paper

    def test_existing_data_survives_move_and_restart_without_writing_to_old_copies(self):
        self.assertEqual(location(self.data, self.public), (self.data / 'matrix', None))
        self.assertFalse(self.marker.exists())
        self.copy(self.target)
        os.environ['LAN_CHAT_MATRIX_DIR'] = str(self.target)
        board, paper = self.start()
        self.assertTrue(self.marker.is_file())
        self.assertEqual(self.marker.stat().st_mode & 0o777, 0o600)
        self.assertEqual(board.settings(), self.board.settings())
        self.assertEqual(board.thread(1), self.board.thread(1))
        self.assertEqual(paper.article(1), self.paper.article(1))
        self.assertTrue(paper.status()['enabled'])
        self.assertEqual(paper.picture(1), PICTURE)
        board.post(1, '', '', '新規返信', [0, 1])
        paper.post(1, '', '新規コメント')
        board, paper = self.start()
        self.assertEqual(board.thread(1)['posts'][1]['body'], '新規返信')
        self.assertEqual(paper.article(1)['comments'][1]['body'], '新規コメント')
        self.assertEqual(len(self.board.thread(1)['posts']), 1)
        self.assertEqual(len(self.paper.article(1)['comments']), 1)

    def test_missing_directory_or_incomplete_pair_is_never_created(self):
        os.environ['LAN_CHAT_MATRIX_DIR'] = str(self.target)
        with self.assertRaises((ValueError, OSError)):
            self.start()
        self.assertFalse(self.target.exists())
        self.copy(self.target)
        for name in ('bbs.sqlite3', 'makai.sqlite3'):
            path = self.target / name
            saved = path.rename(self.root / name)
            with self.subTest(name=name), self.assertRaises((ValueError, OSError)):
                self.start()
            self.assertFalse(path.exists())
            # An independent board can still start if only its optional newspaper is missing.
            self.assertEqual(self.marker.exists(), name == 'makai.sqlite3')
            saved.rename(path)

    def test_unsafe_locations_and_files_are_rejected(self):
        self.copy(self.target)
        linked = self.root / 'link'
        linked.symlink_to(self.target, target_is_directory=True)
        for root in self.public:
            self.copy(root / 'matrix')
        for bad in ('', 'relative', linked, self.data / 'matrix', *(root / 'matrix' for root in self.public)):
            os.environ['LAN_CHAT_MATRIX_DIR'] = str(bad)
            with self.subTest(path=bad), self.assertRaises((ValueError, OSError)):
                location(self.data, self.public)
        os.environ['LAN_CHAT_MATRIX_DIR'] = str(self.target)
        for path, mode in ((self.target, 0o700), (self.target / 'bbs.sqlite3', 0o600)):
            path.chmod(mode | 0o040)
            with self.subTest(path=path), self.assertRaises((ValueError, OSError)):
                self.start()
            path.chmod(mode)
        (self.target / '.git').mkdir()
        with self.assertRaises((ValueError, OSError)):
            self.start()
        (self.target / '.git').rmdir()
        path = self.target / 'bbs.sqlite3'
        saved = path.rename(self.root / path.name)
        path.symlink_to(saved)
        with self.assertRaises((ValueError, OSError)):
            self.start()
        path.unlink()
        path.hardlink_to(saved)
        with self.assertRaises((ValueError, OSError)):
            self.start()
        self.assertFalse(self.marker.exists())

    def test_nonempty_uninitialized_database_is_not_adopted(self):
        self.copy(self.target)
        os.environ['LAN_CHAT_MATRIX_DIR'] = str(self.target)
        path = self.target / 'bbs.sqlite3'
        path.unlink()
        path.touch(mode=0o600)
        with closing(sqlite3.connect(path)) as db:
            db.execute('VACUUM')
        before = path.read_bytes()
        self.assertTrue(before)
        with self.assertRaises(ValueError):
            self.start()
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse(self.marker.exists())

    def test_pin_prevents_silent_fallback_and_directory_replacement(self):
        self.copy(self.target)
        os.environ['LAN_CHAT_MATRIX_DIR'] = str(self.target)
        board, paper = self.start()
        self.target.rename(self.root / 'unmounted')
        self.copy(self.target)
        for operation in (self.start, board.settings, paper.status, lambda: paper.post(1, '', '送信しない')):
            with self.subTest(operation=operation), self.assertRaises((ValueError, OSError)):
                operation()
        os.environ['LAN_CHAT_MATRIX_DIR'] = str(self.root / 'unmounted')
        with self.assertRaises((ValueError, OSError)):
            self.start()
        del os.environ['LAN_CHAT_MATRIX_DIR']
        with self.assertRaises((ValueError, OSError)):
            self.start()

    def test_open_stores_reject_replaced_databases(self):
        self.copy(self.target)
        os.environ['LAN_CHAT_MATRIX_DIR'] = str(self.target)
        board, paper = self.start()
        for db, read in ((board.path, board.settings), (paper.path, paper.status)):
            saved = db.rename(self.root / db.name)
            shutil.copyfile(saved, db)
            db.chmod(0o600)
            with self.subTest(path=db), self.assertRaises((ValueError, OSError)):
                read()
            saved.replace(db)
