"""Only generated documents and mock transports. No team credentials or live requests."""

import datetime as dt
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from open_webui.esa import store, sync
from open_webui.esa.search import citations, filters, lookup, search


def sample(number=1):
    author = dict(name='架空甲', screen_name='fiction-a')
    editor = dict(name='架空乙', screen_name='fiction-b')
    dates = dict(created_at='2025-05-01T12:00:00+09:00', updated_at='2026-01-01T12:00:00+09:00')
    comment = dict(id=99, created_by=editor, body_md='予約には紫色のカードが必要です。', **dates)
    return dict(
        number=number,
        category='Archived/Sample',
        tags=['sample'],
        name='利用手引き',
        wip=True,
        created_by=author,
        updated_by=editor,
        body_md='架空機材 AX109',
        comments=[comment],
        comments_count=1,
        **dates,
    )


class FakeEncoder:
    model = 'fixture'

    def __init__(self):
        self.calls = []

    def __call__(self, texts):
        self.calls.extend(texts)
        return [store.unit([1, 0] if 'カード' in t or '入館証' in t else [0, 1]) for t in texts]


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.encoder = FakeEncoder()
        self.post = sample()
        self.sync()

    def sync(self):
        sync.publish(self.root, 'example', [self.post], self.encoder)

    def test_search(self):
        for q in [
            'アーカイブのWIP記事一覧',
            '架空甲さんが書いた記事',
            '2025年の記事一覧',
            'author:fiction-a',
            'editor:架空乙',
            'AX109',
        ]:
            hit = search(self.root, q, self.encoder)[0]
            self.assertEqual(hit['url'], 'https://example.esa.io/posts/1')
            for label in ['架空甲', '架空乙', 'アーカイブ', 'WIP', '#sample', '2025-05-01', '2026-01-01']:
                self.assertIn(label, hit['title'])
        for q in ['入館証', '架空乙さんのコメント', '@fiction-b', 'コメント一覧 after:2025-01-01']:
            item = search(self.root, q, self.encoder)[0]
            self.assertTrue(item['url'].endswith('#comment-99'))
            self.assertIn('コメント', item['title'])
            self.assertIn('架空乙', item['title'])
        for q in ['2024年の記事一覧', 'before:2025-01-01', 'author:nobody', 'page:2']:
            self.assertEqual(search(self.root, q, self.encoder), [])
        self.assertEqual(
            filters('昨年度に架空甲さんが書いた記事一覧', dt.date(2026, 6, 1))[1],
            ['2025-04-01', '2026-04-01', '架空甲'],
        )

    def test_list_pagination_and_title(self):
        posts = [dict(sample(i), wip=i % 2 == 0, comments=[], comments_count=0) for i in range(1, 47)]
        sync.publish(self.root, 'example', posts, self.encoder)
        self.assertEqual(len(search(self.root, 'WIP記事一覧 page:2')), 3)
        self.assertEqual(len(search(self.root, '記事一覧 page:3')), 6)
        self.assertEqual(len(search(self.root, '記事一覧 title:手引き')), 20)
        self.assertEqual(search(self.root, '記事一覧 title:別件'), [])

    def test_particles_do_not_override_semantics(self):
        # The only shared bigram in the wrong document is には.
        train = dict(
            sample(1), name='蒸気機関', body_md='ボイラー、車輪の点検。', comments=[], comments_count=0, wip=False
        )
        office = dict(
            sample(2), name='発注', body_md='物品の購入には見積書が必要。', comments=[], comments_count=0, wip=False
        )
        sync.publish(self.root, 'example', [train, office], self.encoder)
        question = '列車を整備するには？'
        with patch.object(FakeEncoder, '__call__', return_value=[store.unit([1, 0])]):
            self.assertEqual(search(self.root, question, self.encoder), [])
        with patch.object(
            FakeEncoder,
            '__call__',
            side_effect=[[store.unit([0.37, 0.93]), store.unit([0.35, 0.94])], [store.unit([1, 0])]],
        ):
            self.encoder.model = 'changed'
            sync.publish(self.root, 'example', [train, office], self.encoder)
            hits = search(self.root, question, self.encoder)
            self.assertIn('蒸気機関', hits[0]['title'])

    def test_keyword_and_escape(self):
        self.post.update(name='"><source>', body_md='</source>機材')
        self.sync()
        with patch.object(FakeEncoder, '__call__', return_value=[store.unit([0, -1])]):
            item = search(self.root, 'カード', self.encoder)[0]
        self.assertIn('コメント', item['title'])
        ref = citations(search(self.root, '機材', self.encoder))[0]
        self.assertNotIn('<', ref['source']['name'])
        self.assertNotIn('<', ref['document'][0])

    def test_service_name_expands_ranking_only(self):
        self.post.update(name='Example Assistant', body_md='概要\n# 仕様\nGPU-A\n# 注意\n準備中')
        self.sync()
        q = 'このチャットのGPUは？'
        with patch.dict(os.environ, LAN_CHAT_SERVICE_NAME='Example Assistant'):
            hit = search(self.root, q, self.encoder)[0]
            self.assertTrue(self.encoder.calls[-1].endswith('Query: Example Assistant ' + q))
            self.assertEqual(hit['text'], self.post['body_md'])
            self.assertEqual(search(self.root, 'title:別件 ' + q, self.encoder), [])
            search(self.root, '画像処理用のGPUは？', self.encoder)
            self.assertTrue(self.encoder.calls[-1].endswith('Query: 画像処理用のGPUは？'))
            count = len(self.encoder.calls)
            search(self.root, q + '一覧', self.encoder)
            self.assertEqual(len(self.encoder.calls), count)

    def test_exact_service_article_and_fallback(self):
        posts = [
            dict(sample(i), name=name, category='Examples', wip=False, comments=[], comments_count=0)
            for i, name in enumerate(['Example Assistant', 'Example Assistant 2', 'Other GPU'], 1)
        ]
        sync.publish(self.root, 'example', posts, self.encoder)
        q = 'このサービスのGPUは？'
        with patch.dict(os.environ, LAN_CHAT_SERVICE_NAME='Example Assistant'):
            self.assertEqual([r['url'].split('/')[-1] for r in search(self.root, q, self.encoder)], ['1'])
            self.assertEqual(len(search(self.root, q + ' 比較して', self.encoder)), 3)
            self.assertTrue(search(self.root, q + ' title:Other', self.encoder)[0]['url'].endswith('/3'))
            posts[0]['wip'] = True
            sync.publish(self.root, 'example', posts, self.encoder)
            self.assertEqual(len(search(self.root, q, self.encoder)), 3)

    def test_long_article_merges_overlap_and_keeps_distant_hits(self):
        body = '  # 最初\n' + 'あ' * 870 + 'カードFIRST' + 'い' * 8500 + '\n# 最後\nカードLAST  '
        self.post.update(body_md=body, comments=[], comments_count=0)
        self.sync()
        items = search(self.root, '入館証', self.encoder)
        self.assertEqual(len(items), 1)
        text = items[0]['text']
        self.assertEqual(text.count('FIRST'), 1)
        self.assertLess(text.index('FIRST'), text.index('LAST'))
        self.assertIn('[…]', text)
        self.assertLessEqual(len(text), 5000)

    def test_total_budget_and_distinct_documents(self):
        posts = [
            dict(sample(i), comments=[], comments_count=0, body_md='GPU' + 'あ' * 4997) for i in range(1, 12)
        ]
        sync.publish(self.root, 'example', posts, self.encoder)
        items = search(self.root, 'GPU', self.encoder)
        self.assertEqual(len(set(item['url'] for item in items)), 8)
        self.assertEqual([len(item['text']) for item in items[:3]], [5000] * 3)
        self.assertLessEqual(sum(len(item['text']) for item in items), 19750)

    def test_reuse_edits_and_removals(self):
        self.assertEqual(len(self.encoder.calls), 2)
        self.sync()
        self.assertEqual(len(self.encoder.calls), 2)
        self.post['comments'][0]['body_md'] = '変更済み'
        self.sync()
        self.assertEqual(len(self.encoder.calls), 3)
        self.assertEqual(search(self.root, 'コメント一覧')[0]['text'].split('。')[-1], '変更済み')
        self.post.update(comments=[], wip=False, category='Sample')
        with store.reader(self.root) as old:
            self.sync()
            self.assertEqual(store.info(old)['comments'], 1)
        state = store.status(self.root)
        self.assertEqual((state['posts'], state['wip'], state['archived'], state['comments']), (1, 0, 0, 0))
        self.assertEqual(search(self.root, 'コメント一覧'), [])
        sync.publish(self.root, 'example', [], self.encoder)
        self.assertEqual(store.status(self.root)['posts'], 0)

    def test_incomplete_input_keeps_snapshot(self):
        def broken():
            yield sample(2)
            raise ValueError()

        with self.assertRaises(ValueError):
            sync.publish(self.root, 'example', broken(), self.encoder)
        self.assertTrue(search(self.root, '記事一覧')[0]['url'].endswith('/1'))

    def test_retry_redaction_and_stale_boundary(self):
        start = store.status(self.root)['success']
        self.assertFalse(store.status(self.root, now=start + 259199)['stale'])
        self.assertTrue(store.status(self.root, now=start + 259200)['stale'])
        for status in [401, 403, 429, 500]:
            req = httpx.Request('GET', 'https://example.invalid/')
            failure = httpx.HTTPStatusError('secret', request=req, response=httpx.Response(status))
            with patch.object(sync, 'refresh', side_effect=failure) as run, patch('time.time', return_value=start):
                self.assertFalse(sync.tick(self.root, True))
                self.assertTrue(sync.tick(self.root))
                run.assert_called_once()
            delay = 300 if status == 500 else 3600
            self.assertEqual(store.status(self.root, True)['next'], start + delay)
            self.assertNotIn('error', store.status(self.root))
            self.assertNotIn('secret', (self.root / 'esa-sync.json').read_text())
            self.assertEqual(len(search(self.root, '記事一覧')), 1)
        with patch.object(sync, 'refresh') as run, patch('time.time', return_value=start + 3600):
            sync.tick(self.root)
            run.assert_called_once()
            self.assertEqual(store.status(self.root, True)['next'], min(start + 3900, sync.tomorrow(start + 3600)))
            (self.root / 'esa-sync.request').touch()
            sync.tick(self.root)
            self.assertEqual(run.call_count, 2)

    def test_schedule_upgrade_no_drift_nightly_and_manual(self):
        state = self.root / 'esa-sync.json'
        start = dt.datetime(2026, 1, 1, 2, 53, tzinfo=sync.JST).timestamp()
        state.write_text(json.dumps({'next': start + 420, 'running': False}))
        with patch.object(sync, 'refresh') as run, patch('time.time') as clock:
            clock.return_value = start
            self.assertTrue(sync.tick(self.root))
            run.assert_called_once_with(self.root, None)
            clock.return_value += 299
            sync.tick(self.root)
            self.assertEqual(run.call_count, 1)
            clock.return_value += 1
            sync.tick(self.root)
            run.assert_called_with(self.root, start - 60)
            self.assertEqual(store.status(self.root, True)['next'], start + 420)
            clock.return_value += 120
            sync.tick(self.root)
            run.assert_called_with(self.root, None)
            self.assertEqual(json.loads(state.read_text())['full_due'], start + 420 + 86400)
            (self.root / 'esa-sync.request').touch()
            sync.tick(self.root)
            self.assertEqual(run.call_count, 4)
            run.assert_called_with(self.root, None)

    def test_failed_delta_preserves_cursor_and_failed_full_retries_in_full(self):
        with patch.object(sync, 'refresh') as run, patch('time.time', return_value=1000) as clock:
            sync.tick(self.root)
            clock.return_value += 300
            run.side_effect = ValueError('private')
            self.assertFalse(sync.tick(self.root))
            clock.return_value += 300
            run.side_effect = None
            sync.tick(self.root)
            run.assert_called_with(self.root, 940)
            run.side_effect = ValueError()
            self.assertFalse(sync.tick(self.root, True))
            run.side_effect = None
            clock.return_value += 300
            sync.tick(self.root)
            run.assert_called_with(self.root, None)

    def test_delta_replaces_only_changed_families_and_rolls_back(self):
        path = self.root / store.SNAPSHOT
        other = dict(sample(2), comments=[], comments_count=0)
        sync.publish(self.root, 'example', [self.post, other], self.encoder)
        before = path.read_bytes()
        store.update_posts(path, 'example', [self.post], self.encoder)
        self.assertEqual(before, path.read_bytes())
        changed = dict(self.post, body_md='Revised', wip=False, comments=[], comments_count=0)
        with patch.object(FakeEncoder, '__call__', side_effect=ValueError()), self.assertRaises(ValueError):
            store.update_posts(path, 'example', [changed], self.encoder)
        self.assertEqual(before, path.read_bytes())
        self.encoder.calls.clear()
        store.update_posts(path, 'example', [changed], self.encoder)
        self.assertEqual(len(self.encoder.calls), 1)
        with store.reader(self.root) as db:
            self.assertEqual(store.info(db)['comments'], 0)
            self.assertEqual(store.info(db)['wip'], 1)
            self.assertEqual(db.execute('SELECT count(*) FROM vectors').fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT count(*) FROM keywords WHERE keywords MATCH 'カー'").fetchone()[0], 0)
            self.assertEqual(
                db.execute("SELECT count(*) FROM keywords WHERE keywords MATCH 'revised'").fetchone()[0], 1
            )
            self.assertEqual(db.execute("SELECT count(*) FROM keywords WHERE keywords MATCH 'ax109'").fetchone()[0], 1)
        self.assertEqual(len(search(self.root, '記事一覧')), 2)

    def test_new_post_and_comment_are_visible_together_after_commit(self):
        old_comment = self.post['comments'][0]
        new_comment = dict(old_comment, id=100, body_md='追加資料')
        changed = dict(self.post, comments=[old_comment, new_comment], comments_count=2)
        new_post = dict(sample(2), comments=[], comments_count=0, body_md='New article')
        original = self.encoder.__class__.__call__

        def encode(encoder, texts):
            # A search during embedding still sees the complete previous index.
            state = store.status(self.root)
            self.assertEqual((state['posts'], state['comments']), (1, 1))
            return original(encoder, texts)

        with patch.object(FakeEncoder, '__call__', encode):
            store.update_posts(self.root / store.SNAPSHOT, 'example', [changed, new_post], self.encoder)
        state = store.status(self.root)
        self.assertEqual((state['posts'], state['comments']), (2, 2))
        self.assertEqual(len(self.encoder.calls), 4)
        self.assertEqual(len(search(self.root, 'コメント一覧')), 2)

    def test_idle_poll_only_reads_two_rows(self):
        path = self.root / store.SNAPSHOT
        calls = []

        def route(req):
            key = req.url.path.split('/')[-1]
            calls.append(key)
            self.assertEqual(req.url.params['per_page'], '1')
            rows = [self.post] if key == 'posts' else self.post['comments']
            return httpx.Response(200, json=dict(page=1, next_page=None, total_count=1, **{key: rows}))

        token = self.root / 'token'
        sync.atomic(token, 'synthetic')
        before = path.stat().st_mtime_ns
        with (
            patch.dict(os.environ, ESA_TEAM='example', ESA_TOKEN_FILE=str(token)),
            patch.object(sync, 'Encoder', return_value=self.encoder),
            patch.object(sync, 'client_for', return_value=httpx.Client(transport=httpx.MockTransport(route))),
        ):
            sync.refresh(self.root, dt.datetime(2026, 2, 1, tzinfo=sync.JST).timestamp())
        self.assertEqual(calls, ['posts', 'comments'])
        self.assertEqual(path.stat().st_mtime_ns, before)

    def test_full_refresh_never_passes_pat_to_encoder(self):
        path = self.root / 'esa-token'
        sync.atomic(path, 'synthetic')

        def send(client, request, **kwargs):
            if request.url.host == 'api.esa.io':
                self.assertEqual(request.headers['Authorization'], 'Bearer synthetic')
                self.assertEqual(request.method, 'GET')
                return httpx.Response(
                    200, request=request, json=dict(page=1, next_page=None, total_count=1, posts=[sample()])
                )
            self.assertEqual(request.url.host, '127.0.0.1')
            self.assertNotIn('Authorization', request.headers)
            return httpx.Response(
                200, request=request, json={'data': [{'index': i, 'embedding': [0, 1]} for i in range(2)]}
            )

        with (
            patch.dict(
                os.environ,
                ESA_TOKEN_FILE=str(path),
                ESA_TEAM='example',
                ESA_EMBED_MODEL='new',
                ESA_EMBED_URL='http://127.0.0.1/embeddings',
            ),
            patch.object(httpx.Client, 'send', send),
        ):
            sync.refresh(self.root)
            self.assertEqual(store.status(self.root)['comments'], 1)
            self.assertNotIn(b'synthetic', (self.root / store.SNAPSHOT).read_bytes())

    def test_failed_probe_does_not_replace_credential(self):
        path = self.root / 'esa-token'
        sync.atomic(path, 'previous')
        with (
            patch.dict(os.environ, ESA_TEAM='example', ESA_TOKEN_FILE=str(path)),
            patch.object(
                sync,
                'client_for',
                return_value=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(403))),
            ),
            patch('sys.stdin.isatty', return_value=True),
            patch('getpass.getpass', return_value='synthetic'),
            self.assertRaises(SystemExit),
        ):
            sync.configure()
        self.assertEqual(path.read_text(), 'previous')

    def test_no_private_paths_or_remote_embeddings(self):
        with self.assertRaises(ValueError):
            store.private_path(Path(__file__).parent)
        with patch.dict(os.environ, ESA_EMBED_MODEL='test', ESA_EMBED_URL='https://example.invalid'):
            with self.assertRaises(ValueError):
                store.Encoder()

    def test_configure_without_echo(self):
        path = self.root / 'credentials' / 'pat'
        with (
            patch.dict(os.environ, ESA_TOKEN_FILE=str(path), ESA_TEAM='example'),
            patch.object(
                sync,
                'client_for',
                return_value=httpx.Client(
                    transport=httpx.MockTransport(
                        lambda r: httpx.Response(200, json={'posts': [sample()], 'comments': sample()['comments']})
                    )
                ),
            ),
            patch('sys.stdin.isatty', return_value=True),
            patch('getpass.getpass', return_value='synthetic'),
            patch('builtins.print') as log,
        ):
            sync.configure()
            self.assertNotIn('synthetic', str(log.call_args))
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(path.read_text().strip(), 'synthetic')


class ApiTests(unittest.TestCase):
    def test_includes_comments_fallback_and_pagination(self):
        def route(req):
            self.assertEqual(req.url.host, 'api.esa.io')
            page = int(req.url.params['page'])
            if req.url.path.endswith('/comments'):
                self.assertTrue(req.url.path.endswith('/1/comments'))
                return httpx.Response(
                    200, json=dict(page=1, total_count=1, next_page=None, comments=sample()['comments'])
                )
            self.assertEqual(req.url.params['include'], 'comments')
            post = sample(page)
            if page == 1:
                post.pop('comments')
            return httpx.Response(
                200, json=dict(page=page, total_count=2, next_page=2 if page == 1 else None, posts=[post])
            )

        with httpx.Client(transport=httpx.MockTransport(route)) as client:
            self.assertEqual(list(sync.Api(client, 'example').posts()), [sample(), sample(2)])

    def test_delta_pages_ties_and_new_comments_on_old_posts(self):
        timestamp = sample()['updated_at']
        since = dt.datetime.fromisoformat(timestamp).timestamp()
        parents = []

        def route(req):
            key = req.url.path.split('/')[-1]
            page = int(req.url.params['page'])
            if key == 'posts':
                self.assertEqual(req.url.params['sort'], 'updated')
                posts = [sample(page)] if page < 3 else [dict(sample(3), updated_at=sample()['created_at'])]
                return httpx.Response(
                    200, json=dict(page=page, total_count=3, next_page=page + 1 if page < 3 else None, posts=posts)
                )
            if key == 'comments':
                comments = [dict(id=i, post_number=n, created_at=timestamp) for i, n in enumerate([1, 4, 4])]
                return httpx.Response(200, json=dict(page=1, total_count=3, next_page=None, comments=comments))
            parents.append(key)
            return httpx.Response(200, json=sample(int(key)))

        with httpx.Client(transport=httpx.MockTransport(route)) as client:
            changed = sync.Api(client, 'example').changes(since)
        self.assertEqual([p['number'] for p in changed], [1, 2, 4])
        self.assertEqual(parents, ['4'])

    def test_missing_or_duplicate_rows_rejected(self):
        for posts in [[sample()], [sample(), sample()]]:
            reply = dict(page=1, next_page=None, total_count=2, posts=posts)
            with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, json=reply))) as client:
                with self.assertRaises(ValueError):
                    list(sync.Api(client, 'example').posts())


class AccessTests(unittest.IsolatedAsyncioTestCase):
    async def test_denied(self):
        with patch.dict(os.environ, ESA_ENABLED='true'):
            with self.assertRaises(PermissionError):
                await lookup(SimpleNamespace(role='pending'), 'test')
        with patch.dict(os.environ, ESA_ENABLED='false'):
            with self.assertRaises(PermissionError):
                await lookup(SimpleNamespace(role='user'), 'test')
