"""All tests use temporary private databases and synthetic post/vector data."""

import json
import sqlite3
import struct
import tempfile
import unittest
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from open_webui.bbs import news, store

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

    def test_original_population_upgrades_atomically_once_and_preserves_history(self):
        for size in (150, 200):
            with self.subTest(size=size):
                self.check_original_upgrade(size)

    def check_original_upgrade(self, size):
        b = store.Store(self.board.path.parent / f'v1-{size}.sqlite3')
        old = [dict(voice=f'original-{i}', interest='宇宙', frequency=0.8, mood=[0.2, 0.9]) for i in range(100)]
        b.init(old)
        b.configure(True, False, 42)
        url = 'https://example.invalid/science'
        b.post(None, '軌道', '', url, ONE, 1, mark=(0, old[0]))
        b.post(1, '', '', '>>1 新発見', TWO)
        # The original v1 schema has neither the link index nor the web counts.
        with closing(sqlite3.connect(b.path)) as db:
            db.executescript('DROP TRIGGER forget_links; DROP TABLE news_links; DROP TABLE web_minutes;')
            originals = db.execute('SELECT * FROM vectors ORDER BY post').fetchall()
        new = [dict(voice='replacement', frequency=1.2, mood=[1, 1], role='ordinary', web_rate=0.2)] * size
        with self.assertRaises(ValueError):
            b.init([*new[:-1], dict(new[-1], frequency=-1)])
        with closing(sqlite3.connect(b.path)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM residents').fetchone(), (100,))
            self.assertEqual(json.loads(db.execute('SELECT profile FROM residents WHERE id=1').fetchone()[0]), old[0])
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_schema WHERE name='news_links'").fetchone())
        b.init(new)
        b.init([dict(p, web_rate=0.8) for p in new])
        b.init(old)
        self.assertEqual(b.settings(), dict(enabled=True, web=False, interval=42))
        self.assertEqual(b.stats()['residents'], size)
        self.assertEqual(b.context(1)['profile'], dict(old[0], role='ordinary', web_rate=0.2))
        self.assertEqual(b.context(size)['profile'], new[-1])
        self.assertEqual(b.context(1)['memory'][0]['id'], 1)
        self.assertEqual(b.context(1)['replies'][0]['id'], 2)
        self.assertEqual(b.known_sources([url]), {url})
        self.assertEqual(b.post_link(1, 1), url)
        self.assertEqual(b.search('新発見')[0]['number'], 2)
        self.assertEqual(b.search('軌道', ONE)[0]['body'], url)
        with closing(sqlite3.connect(b.path)) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 1)
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(), [])
            self.assertEqual(db.execute('SELECT frequency, turn FROM residents WHERE id=1').fetchone(), (0.8, 1))
            self.assertEqual(db.execute('SELECT * FROM vectors ORDER BY post').fetchall(), originals)
        self.board.init(new)
        self.assertEqual(self.board.stats()['residents'], 2)

    def test_news_population_converts_eight_in_place_and_adds_fifty_once(self):
        b = store.Store(self.board.path.parent / 'news.sqlite3')
        group = ['news', 'reaction', 'verify', 'chat', 'ordinary', 'news', 'reaction', 'chat', 'ordinary', 'reaction']
        old = [
            dict(
                role=role,
                voice=f'voice-{i}',
                interest=f'話題{i}',
                frequency=0.7,
                mood=[0.1, 0.9],
                pace=0.5,
                temperature=[0.9, 1.2],
                top_p=[0.91, 0.94],
                length=50,
                research='',
                link_style='always',
                headline='見出し' if role == 'news' else '',
                web_rate=0.7 if role == 'news' else 0.4,
            )
            for i, role in enumerate(['ordinary'] * 100 + group * 5)
        ]
        new = news.populate([dict(voice='replacement') for _ in range(150)]) + [
            dict(voice=f'new-{i}', frequency=1.3) for i in range(50)
        ]
        b.init(old)
        b.configure(True, False, 10)
        b.post(None, '見出し', '', '記憶', ONE, 106, mark=(0, old[105]))
        b.post(1, '', '', '>>1 未読', TWO, 103, mark=(0, old[102]))

        def rows():
            with closing(sqlite3.connect(b.path)) as db:
                return db.execute('SELECT id,profile,frequency,turn FROM residents ORDER BY id').fetchall()

        original = rows()
        with self.assertRaises(ValueError):
            b.init([*new[:-1], dict(new[-1], frequency=-1)])
        self.assertEqual(rows(), original)
        b.init(new)
        after = rows()
        self.assertEqual(len(after), 200)
        changed = Counter()
        for before, saved in zip(original, after[:150], strict=True):
            if before == saved:
                continue
            self.assertEqual(before[0], saved[0])
            self.assertEqual(before[2:], saved[2:])
            profile = json.loads(saved[1])
            previous = json.loads(before[1])
            changed[previous['role']] += 1
            self.assertTrue(0.05 <= profile['web_rate'] < 0.2)
            self.assertEqual(profile, dict(previous, role='chat', headline='', web_rate=profile['web_rate']))
        self.assertEqual(changed, {'news': 5, 'verify': 3})
        self.assertEqual([json.loads(r[1]) for r in after[150:]], new[150:])
        self.assertEqual(b.context(106)['profile']['role'], 'chat')
        self.assertEqual(b.context(103)['profile']['role'], 'chat')
        self.assertEqual(b.context(106)['memory'][0]['body'], '記憶')
        self.assertEqual(b.context(106)['replies'][0]['number'], 2)
        self.assertEqual(b.context(103)['memory'][0]['number'], 2)
        self.assertEqual(b.settings(), dict(enabled=True, web=False, interval=10))
        # Starting with the previous version's templates must leave the new roles and identities intact.
        b.init(old)
        b.post(1, '', '', '>>1 追記', ONE, 200)
        b.init([dict(voice='replacement')] * 200)
        self.assertEqual(rows(), after)
        self.assertEqual(b.context(200)['memory'][0]['number'], 3)

    def test_web_counts_are_rolling_private_and_commit_with_posts(self):
        b = self.board
        now = 1_750_000_000
        empty = dict(visits=0, searches=0, successes=0, failures=0, pages=0, used=0, links=0)
        url = 'https://example.invalid/post'
        with patch.object(store.time, 'time', return_value=now):
            self.assertEqual(b.stats()['web24'], empty)
            b.count_web(visits=3, searches=2, successes=1, failures=1)
            b.count_web(pages=3, searches=1, successes=1)
            for bad in [dict(query='非公開'), dict(pages=-1), dict(searches=1.1)]:
                with self.assertRaises(ValueError):
                    b.count_web(**bad)
            with self.assertRaises(ValueError):
                b.post(None, '中断', '', url, ONE, 1, source_url=url, guard=lambda: False)
            self.assertFalse(b.known_sources([url]))
            b.post(None, '記事', '', url, ONE, 1, used_web=True, source_url=url)
            b.post(1, '', '', '要約だけ', ONE, 2, used_web=True)
            b.post(1, '', '', '感想', TWO, 2)
            b.post(1, '', '', url, TWO)
            b.delete(1)
            self.assertNotIn('web24', b.activity())
            self.assertNotIn('web24', b.context(2))
            totals = dict(visits=3, searches=3, successes=2, failures=1, pages=3, used=2, links=1)
            self.assertEqual(b.stats()['web24'], totals)
        with patch.object(store.time, 'time', return_value=now + 86_340):
            b.init(PEOPLE)
            self.assertEqual(b.stats()['web24'], totals)
        with patch.object(store.time, 'time', return_value=now + 86_400):
            self.assertEqual(b.stats()['web24'], empty)
            b.count_web(visits=1)
            self.assertEqual(b.stats()['web24'], dict(empty, visits=1))
            with closing(sqlite3.connect(b.path)) as db:
                self.assertEqual(db.execute('SELECT count(*) FROM web_minutes').fetchone(), (1,))

    def test_news_link_deduplication_and_moderation(self):
        b = self.board
        b.mark(1, 0, dict(PEOPLE[0], role='news'))
        url = 'https://example.invalid/page?id=42&utm_source=test#top'
        variant = 'https://EXAMPLE.invalid:443/page/?id=42'
        other = 'https://example.invalid/page?id=43'
        title = '共同研究チームが新たな小惑星の観測に世界で初めて成功'
        with self.assertRaises(ValueError):
            b.post(None, '捏造', '', '出典なし', ONE, 1, source_url=url)
        b.post(None, 'ニュース', '', url, ONE, 1, source_url=url, source_title=title)
        self.assertEqual(b.known_sources([url, variant, other]), {url, variant})
        with self.assertRaises(store.DuplicateNews):
            b.post(None, '続き', '', variant, ONE, 2, source_url=variant)
        with self.assertRaises(store.DuplicateNews):
            b.post(None, '別媒体', '', other, ONE, 2, source_url=other, source_title=title + '！速報')
        self.assertFalse(b.known_sources([other]))
        b.post(1, '', '', '続報\n' + other, TWO, 2, source_url=other, source_title=title)
        self.assertEqual(b.stats()['web24']['links'], 2)
        self.assertNotIn(title, str(b.context(1)))
        with closing(sqlite3.connect(b.path)) as db:
            key, fingerprint = db.execute('SELECT source,headline FROM news_links WHERE post=1').fetchone()
            self.assertEqual((len(key), len(fingerprint)), (32, 128))
            self.assertNotIn(url.encode(), key)
        self.assertEqual(b.context(1)['followup_titles'], ['ニュース'])
        b.close(1)
        self.assertEqual(b.context(1)['followup_titles'], [])
        b.delete(1)
        self.assertEqual(b.known_sources([url, variant, other]), {other})
        self.assertIsNone(b.read(1, 2)['opening'])
        b.post(None, '新情報', '', variant, ONE, 2, source_url=variant, source_title=title)

    def test_post_links_follow_visible_punctuation_and_never_use_partial_urls(self):
        first = 'https://example.invalid/記事?a=1&b=2#原文'
        second = 'http://other.invalid/news'
        standalone = 'https://example.invalid/news?q=a)!'
        body = f'>>1\nソース「{first}」。\n({second}).\n出典\n{standalone}'
        self.assertEqual(list(store.post_links(body)), [first, second, standalone])
        self.assertEqual(list(store.post_links(f'参照{second}、結論はこちら。')), [second])
        self.assertEqual(list(store.post_links(f'{first}(a) 参照')), [first + '(a)'])
        limit = second.ljust(2048, 'x')
        self.assertEqual(list(store.post_links(f'{limit}x {limit}')), [limit])
        bad = (
            'ftp://example.invalid //example.invalid xhttps://example.invalid https:///bad '
            'https://[broken https://bad\\path https://example.invalid/\u202etxt '
            'https://name@example.invalid https://:pass@example.invalid https://example.invalid:99999'
        )
        self.assertEqual(list(store.post_links(bad)), [])

    def test_post_link_resolves_only_that_live_post_body(self):
        b = self.board
        human = 'https://example.invalid/article'
        ai = 'https://other.invalid/report'
        b.post(None, ai, ai, '本文にリンクなし', ONE)
        b.post(None, '別のスレ', '', human, TWO)
        b.post(1, '', '', '>>1\n' + ai, ONE, 1, source_url=ai)
        b.post(2, '', '', '長' * 605 + f'\n{human} {ai}', TWO)
        self.assertIsNone(b.post_link(1, 1))
        self.assertEqual(b.post_link(2, 1), human)
        self.assertEqual(b.post_link(1, 2), ai)
        self.assertEqual(b.post_link(2, 2), human)
        for invalid in (None, True, 1.0, '1', ai, 0, -1, 3, 2**63):
            self.assertIsNone(b.post_link(invalid, 2))
            self.assertIsNone(b.post_link(2, invalid))
        b.delete(3)
        b.close(2)
        self.assertIsNone(b.post_link(1, 2))
        self.assertIsNone(b.post_link(2, 1))
        self.assertIsNone(b.post_link(2, 2))

    def test_only_collectors_get_recent_and_earlier_titles_for_followup(self):
        b = self.board
        url = 'https://example.invalid/human'
        now = 1_750_000_000
        with patch.object(store.time, 'time', return_value=now):
            b.mark(1, 0, dict(PEOPLE[0], role='verify'))
            b.post(None, '話題', '', '最初の記事\n' + url, ONE)
            b.post(None, '壊れたリンク', '', 'https://[broken', ONE)
            self.assertEqual(b.known_sources([url]), {url})
            self.assertEqual(b.context(1)['followup_titles'], ['話題'])
            self.assertEqual(b.context(2)['followup_titles'], [])
        with patch.object(store.time, 'time', return_value=now + 2 * 86_400):
            for n in range(6):
                b.post(None, f'新着{n}', '', f'{url}/{n}', ONE)
            self.assertEqual(b.context(1)['followup_titles'], [f'新着{n}' for n in range(5, 0, -1)] + ['話題'])
            b.mark(2, 0, dict(PEOPLE[1], role='reaction'))
            self.assertEqual(b.context(2)['followup_titles'], [])
        with patch.object(store.time, 'time', return_value=now + 10 * 86_400):
            self.assertEqual(b.context(1)['followup_titles'], [])

    def test_read_keeps_opening_once_with_or_without_link(self):
        b = self.board
        for thread, body in enumerate(['雑談', '記事 https://example.invalid/news'], 1):
            b.post(None, f'話題{thread}', '', body, ONE, 2)
            self.assertIsNone(b.read(thread, 1)['opening'])
            for n in range(17):
                b.post(thread, '', '', str(n), TWO)
            view = b.read(thread, 1)
            self.assertEqual(view['posts'][0]['number'], 4)
            self.assertEqual(view['opening']['body'], body)
            self.assertFalse(view['opening']['mine'])
            self.assertNotIn('resident', view['opening'])
            self.assertTrue(b.read(thread, 2, after=1)['opening']['mine'])

    def test_interest_draw_uses_title_and_latest_comment_regardless_of_link_or_role(self):
        b = store.Store(self.board.path.parent / 'pool.sqlite3')
        b.init(
            [
                PEOPLE[0],
                dict(role='reaction', interest='科学'),
                dict(role='verify', interest='映画'),
                dict(role='chat', interest='政治・社会'),
                dict(role='reaction', interest='睡眠'),
            ]
        )
        b.post(None, '科学の話', '', '睡眠\nhttps://example.invalid/story', ONE, 1)
        for suffix in ('', '\nhttps://example.invalid/映画'):
            b.post(1, '', '', '>>1 社会への影響は？' + suffix, TWO, 2)
            with patch.object(store.random, 'choices', side_effect=[[[1, 4]], [1]]) as choose:
                self.assertEqual(b.choose(), 1)
            first = choose.call_args_list[0]
            self.assertEqual(first.kwargs['weights'], (40, 20, 15, 15, 10))
            self.assertEqual(first.args[0][2], [1, 4])
        for n in range(5):
            b.post(None, f'日常{n}', '', '昼ごはん', ONE)
        with patch.object(store.random, 'choices', side_effect=[[[1]], [1]]) as choose:
            b.choose()
        self.assertEqual(choose.call_args_list[0].kwargs['weights'], (40, 20, 15, 10))

    def test_same_five_latest_comments_for_all_roles(self):
        b = self.board
        for i in range(1, 9):
            b.post(None, f'話題{i}', '', f'最初{i}', ONE)
        b.close(8)
        b.delete(7)
        b.post(1, '', '', '続き', TWO, 1)
        for role in ('ordinary', 'news', 'verify', 'reaction', 'chat', 'joke'):
            b.mark(1, 0, dict(PEOPLE[0], role=role))
            comments = b.context(1)['comments']
            self.assertEqual([p['thread_id'] for p in comments], [1, 6, 5, 4, 3])
            self.assertEqual(comments[0]['body'], '続き')
            self.assertTrue(comments[0]['mine'])
            self.assertFalse(any('resident' in p for p in comments))
        self.assertFalse(b.context(2)['comments'][0]['mine'])

    def test_general_draw_adjusts_news_preference_without_changing_web_off(self):
        b = store.Store(self.board.path.parent / 'weighted.sqlite3')
        b.init([dict(role=role, interest='料理') for role in ('news', 'ordinary')])
        b.post(None, '料理', '', 'なに作る？', ONE)

        def weights(web, group=None):
            with patch.object(store.random, 'choices', side_effect=[[group], [1]]) as choose:
                b.choose(web)
                return choose.call_args.kwargs['weights']

        self.assertEqual(weights(False), [1, 1])
        self.assertEqual(weights(True, [1, 2]), [1, 1])
        self.assertGreater(weights(True)[0], 1)
        url = 'https://example.invalid/synthetic'
        b.post(None, '記事', '', url, ONE, 1, source_url=url)
        self.assertLess(weights(True)[0], 1)
        self.assertEqual(weights(False), [1, 1])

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

    def test_archive_at_1000_open_threads_keeps_900_by_last_post(self):
        b = self.board
        # Same-second writes must follow posting order, including replies to old threads.
        with patch.object(store.time, 'time', return_value=1_750_000_000):
            b.post(None, '終了済み', '', '本文', ONE)
            b.close(1)
            b.post(None, '再開した話題', '', '最初', ONE)
            b.post(None, '古い話題', '', '星座の観測', TWO, 1)
            for i in range(4, 1001):
                b.post(None, f'話題{i}', '', '本文', ONE)
            b.post(2, '', '', '久しぶり', ONE)
            self.assertEqual([t['id'] for t in b.threads(archive=True)['items']], [1])
            with self.assertRaisesRegex(ValueError, 'Cancelled turn'):
                b.post(None, '中断', '', '本文', ONE, 1, guard=lambda: False)
            self.assertEqual([t['id'] for t in b.threads(archive=True)['items']], [1])
            b.post(None, '新着', '', '本文', ONE, 2)

        with closing(sqlite3.connect(b.path)) as db:
            archived = [row[0] for row in db.execute('SELECT id FROM threads WHERE closed=1 ORDER BY id')]
            self.assertEqual(archived, [1, *range(3, 103)])
            self.assertEqual(db.execute('SELECT count(*) FROM threads WHERE closed=0').fetchone()[0], 900)
        self.assertEqual([t['id'] for t in b.threads()['items'][:2]], [1001, 2])
        self.assertTrue(b.thread(3)['thread']['closed'])
        self.assertTrue(b.read(3, 1)['posts'][0]['mine'])
        self.assertEqual(b.search('星座')[0]['thread_id'], 3)
        self.assertEqual(b.search('天体', TWO, limit=1)[0]['thread_id'], 3)
        for resident in (None, 2):
            with self.assertRaisesRegex(ValueError, 'Thread closed'):
                b.post(3, '', '', '>>1 返信', ONE, resident)

    def test_archive_on_upgrade_and_concurrent_new_threads(self):
        b = self.board
        for i in range(6):
            b.post(None, f'旧版{i}', '', '本文', ONE)
        b.post(1, '', '', '最新の返信', ONE)
        with patch.object(store, 'THREAD_LIMIT', 4), patch.object(store, 'THREAD_KEEP', 2):
            b.init(PEOPLE)
            b.init(PEOPLE)
            self.assertEqual([t['id'] for t in b.threads()['items']], [1, 6])
            b.post(None, '次', '', '本文', ONE)
            with ThreadPoolExecutor(max_workers=2) as pool:
                list(pool.map(lambda i: b.post(None, f'新着{i}', '', '本文', ONE), range(2)))
            self.assertEqual([t['id'] for t in b.threads()['items']], [9, 8, 7])
            self.assertEqual([t['id'] for t in b.threads(archive=True)['items']], [1, 6, 5, 4, 3, 2])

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
