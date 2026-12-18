"""Only generated documents and mock transports. No team credentials or live requests."""

import datetime as dt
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
            self.assertEqual(store.status(self.root, True)['next'], start + 3600)
            self.assertNotIn('error', store.status(self.root))
            self.assertNotIn('secret', (self.root / 'esa-sync.json').read_text())
            self.assertEqual(len(search(self.root, '記事一覧')), 1)
        with patch.object(sync, 'refresh') as run, patch('time.time', return_value=start + 3600):
            sync.tick(self.root)
            run.assert_called_once()
            self.assertEqual(dt.datetime.fromtimestamp(store.status(self.root, True)['next'], sync.JST).hour, 3)
            (self.root / 'esa-sync.request').touch()
            sync.tick(self.root)
            self.assertEqual(run.call_count, 2)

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
