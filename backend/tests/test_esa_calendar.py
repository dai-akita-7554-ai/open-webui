"""Generated metadata only. No private articles or network requests."""

import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from open_webui.esa import search, sync
from open_webui.esa.query import parse
from open_webui.utils import system_guide
from test_esa import FakeEncoder, sample

TODAY = date(2028, 3, 1)


def article(number, created, **fields):
    item = dict(
        sample(number),
        created_at=created,
        updated_at=created,
        wip=False,
        category='Sample',
        name=f'書類{number}',
        comments=[],
        comments_count=0,
    )
    item.update(fields)
    return item


class CalendarTests(unittest.TestCase):
    def test_periods(self):
        for period, start, end in [
            ('今日', '2028-03-01', '2028-03-02'),
            ('昨日', '2028-02-29', '2028-03-01'),
            ('一昨日', '2028-02-28', '2028-02-29'),
            ('今週', '2028-02-28', '2028-03-02'),
            ('先週', '2028-02-21', '2028-02-28'),
            ('今月', '2028-03-01', '2028-03-02'),
            ('先月', '2028-02-01', '2028-03-01'),
            ('今年度', '2027-04-01', '2028-03-02'),
            ('直近７日間', '2028-02-24', '2028-03-02'),
            ('最近', '2028-02-24', '2028-03-02'),
            ('2月29日', '2028-02-29', '2028-03-01'),
            ('2027年12月30日から2028年1月2日', '2027-12-30', '2028-01-03'),
            ('2月25日から29日まで', '2028-02-25', '2028-03-01'),
            ('2028-02-29', '2028-02-29', '2028-03-01'),
        ]:
            with self.subTest(period=period):
                plan = parse(period + 'の記事は何件ですか？', TODAY)
                self.assertEqual(plan.args, [start, end])
                self.assertTrue(plan.listing)
        self.assertEqual(parse('先月の記事', date(2028, 1, 1)).args, ['2027-12-01', '2028-01-01'])

    def test_routing(self):
        for question in (
            '本日は何か投稿されましたか？',
            '最近どんな記事が書かれていますか？',
            '今月は何件の記事が追加された？',
            '架空甲さんが今年書いた記事を教えて',
            '先週コメントが付いた記事は？',
            '昨日の新規記事を見せて',
            '昨日追加された記事を一覧にしてください',
        ):
            self.assertTrue(parse(question, TODAY).listing, question)
        for question in (
            '昨日の天気は？',
            '昨日の記事を要約して',
            '記事管理ツールの作り方',
            '写真の整理方法',
            '今週追加したノートの使い方を説明して',
            '記事一覧の作り方を教えて',
        ):
            self.assertFalse(parse(question, TODAY).listing, question)
        for mistake in ('2月30日の記事一覧', '2月20日〜15日の記事', 'page:0', 'after:2028-15-42'):
            self.assertTrue(parse(mistake, TODAY).error, mistake)


class ListingTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.encoder = FakeEncoder()
        self.posts = [
            article(1, '2028-02-28T15:00:00Z', body_md='青いカード', updated_at='2028-03-01T09:20:00+09:00'),
            article(2, '2028-02-29T14:59:59Z', wip=True),
            article(3, '2028-02-29T15:00:00Z', body_md='緑のカード'),
            article(4, '2027-02-28T12:00:00+09:00', updated_at='2028-02-29T01:00:00+09:00'),
        ]
        self.posts[-1].update(
            comments=[dict(sample()['comments'][0], id=i, created_at=f'2028-02-29T1{i}:00:00+09:00') for i in (1, 2)],
            comments_count=2,
        )
        self.publish()

    def publish(self):
        sync.publish(self.root, 'example', self.posts, self.encoder)

    def listing(self, q):
        no_embedding = Mock(side_effect=AssertionError)
        result = search.retrieve(self.root, q, no_embedding, today=TODAY)
        no_embedding.assert_not_called()
        self.assertTrue(result.answer)
        self.assertIn('最終同期', result.answer)
        self.assertIn('日本時間', result.answer)
        return result

    def test_jst_boundaries_and_links(self):
        result = self.listing('昨日新しく投稿された記事はありますか？')
        self.assertIn('全2件', result.answer)
        self.assertIn('全件を表示', result.answer)
        self.assertIn('WIP', result.answer)
        self.assertIn('架空甲', result.answer)
        self.assertIn('2028-02-29 00:00', result.answer)
        self.assertIn('https://example.esa.io/posts/2', result.answer)
        self.assertNotIn('書類4', result.answer)
        self.assertNotIn('青いカード', result.answer)
        self.assertEqual(len(result.items), 2)
        self.assertIn('全0件', self.listing('一昨日の記事は？').answer)

    def test_comment_parent_dedup_and_editor(self):
        self.assertIn('全2件', self.listing('昨日のコメント一覧').answer)
        grouped = self.listing('昨日コメントが付いた記事は？').answer
        for word in ('全1件', '書類4', 'コメント2件', '12:00'):
            self.assertIn(word, grouped)
        self.assertIn('全0件', self.listing('昨日架空甲さんが更新した記事は？').answer)
        result = self.listing('昨日架空乙さんが編集した記事一覧')
        self.assertIn('書類4', result.answer)
        self.assertIn('最終更新者 架空乙', result.answer)
        self.assertIn('過去の編集履歴', result.answer)
        self.assertIn('全2件', self.listing('架空甲さんが昨日作成した記事').answer)

    def test_mixed_search_restricts_candidates_before_ranking(self):
        result = search.retrieve(self.root, '先月追加されたカードに関する記事は？', self.encoder, today=TODAY)
        self.assertFalse(result.answer)
        self.assertTrue(self.encoder.calls[-1].endswith('Query: カード'))
        self.assertTrue(result.items[0]['url'].endswith('/1'))
        self.assertIn('検索対象は2件', result.summary)
        self.assertNotIn('/3', [item['url'][-2:] for item in result.items])
        self.assertIn('最終同期', result.summary)

    def test_pages_and_untrusted_metadata(self):
        self.posts = [
            article(i, '2028-02-29T07:00:00+09:00', name='x](https://example.invalid)\n<img src=x>')
            for i in range(1, 24)
        ]
        self.publish()
        first = self.listing('昨日の新規記事一覧')
        self.assertEqual(len(first.items), 20)
        self.assertIn('全23件', first.answer)
        self.assertIn('page:2', first.answer)
        self.assertNotIn('](https://example.invalid)', first.answer)
        self.assertNotIn('<img', first.answer)
        second = self.listing('昨日の新規記事一覧 page:2')
        self.assertEqual(len(second.items), 3)
        self.assertEqual(len({r['url'] for r in first.items + second.items}), 23)
        self.assertIn('範囲外', self.listing('昨日の記事一覧 page:3').answer)


class AccessTests(unittest.IsolatedAsyncioTestCase):
    async def test_standalone_only(self):
        q = '昨日の投稿記事は何件？'
        user = SimpleNamespace(role='user')
        form = {'messages': [{'role': 'user', 'content': q}]}
        with (
            patch.dict('os.environ', ESA_ENABLED='true'),
            patch.object(search, 'lookup', return_value=SimpleNamespace(answer='実例')) as lookup,
        ):
            for features in (
                {},
                {'esa': False},
                {'esa': True, 'web_search': True},
                {'esa': True, 'code_interpreter': True},
            ):
                self.assertEqual(await system_guide.chat_guide(user, form, {'features': features}), ('', ''))
            metadata = {'features': {'esa': True}}
            self.assertEqual(await system_guide.chat_guide(user, form, {**metadata, 'files': [{}]}), ('', ''))
            lookup.assert_not_called()
            self.assertEqual(await system_guide.chat_guide(user, form, metadata), ('実例', ''))
            lookup.assert_awaited_once_with(user, q, details=True)
