"""BBS-only search and RSS checks. All external responses are synthetic."""

import asyncio
import datetime as dt
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from defusedxml.common import DefusedXmlException
from open_webui.bbs import feeds, web
from open_webui.utils import vault_fetch, vault_web

FEED = 'https://example.invalid/feed'
LINK = 'https://example.invalid/article'
BODY = '模擬記事に掲載された調査の方法と内容。' * 5


def article(meta=''):
    return f'<title>記事</title>{meta}<article>{BODY}<script>REMOVED</script></article>'.encode()


def now():
    return dt.datetime.now(dt.UTC) - dt.timedelta(minutes=3)


def feed(url=LINK):
    return (
        '<rss><channel><item><title>研究発表</title>'
        f'<link>{url}</link><pubDate>{now().isoformat()}</pubDate>'
        '<description>NOT A SOURCE</description></item></channel></rss>'
    ).encode()


class FeedTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.cfg = {'web.search.enable': True, 'web.search.engine': 'duckduckgo'}
        self.enterContext(patch.object(web.Config, 'get_many', AsyncMock(return_value=self.cfg)))
        self.enterContext(patch.object(feeds, '_cache', {}))
        self.enterContext(patch.object(feeds, '_recent', {}))

    async def test_off_and_unknown_engine_disable_feed_and_query(self):
        with (
            patch.object(feeds, '_download') as downloader,
            patch.object(web, '_headlines') as headlines,
            patch.object(web, 'search_queries') as regular,
        ):
            for enabled, engine in ((False, 'duckduckgo'), (True, 'other')):
                self.cfg.update({'web.search.enable': enabled, 'web.search.engine': engine})
                for mode in ('rss', 'popular', 'follow', 'news', 'web'):
                    with self.assertRaises(PermissionError):
                        await web.lookup('試験', mode)
            downloader.assert_not_called()
            headlines.assert_not_called()
            regular.assert_not_called()

    async def test_feed_query_stays_local_and_repeated_visits_do_not_refetch(self):
        with (
            patch.object(feeds, '_FEEDS', {'rss': (FEED,)}),
            patch.object(feeds, '_download', side_effect=[(FEED, feed()), (LINK, article())]) as download,
            patch.object(web, '_headlines') as headlines,
        ):
            result = await web.lookup('研究発表', 'rss')
            self.assertEqual(result['pages'], 1)
            self.assertEqual(result['queries'], 0)
            self.assertEqual(result['items'][0]['text'], BODY)
            self.assertEqual(result['items'][0]['url'], LINK)
            self.assertTrue(result['items'][0]['full'])
            self.assertTrue(result['items'][0]['published'])
            self.assertEqual((await web.lookup('話題', 'rss'))['pages'], 0)
            self.assertEqual([call.args[0] for call in download.await_args_list], [FEED, LINK])
            headlines.assert_not_called()

    async def test_feed_cache_handles_cancellation_and_failure(self):
        for failure in (asyncio.CancelledError, TimeoutError):
            feeds._cache.clear()
            with patch.object(feeds, '_download', side_effect=failure) as download:
                with self.assertRaises(failure):
                    await feeds._feed(FEED, [])
                self.assertEqual(await feeds._feed(FEED, []), [])
                self.assertEqual(download.await_count, 1)

    def test_unsafe_xml_and_markup_are_never_sources(self):
        with self.assertRaises(DefusedXmlException):
            feeds._entries(FEED, b'<!DOCTYPE rss [<!ENTITY demo "X">]><rss/>')
        for link in ('file:///example', 'https://bad@example.invalid/', 'javascript:void(0)'):
            self.assertEqual(feeds._entries(FEED, feed(link)), [])

    def test_publication_date_not_bookmark_time_or_modified_time(self):
        at = now()
        popular = feeds._FEEDS['popular'][0]
        self.assertIsNone(feeds._entries(popular, feed(popular + '/story'))[0][2])
        self.assertIsNone(feeds._article(article(f'<meta itemprop="dateModified" content="{at}">'), LINK, None))
        for stamp in (at - dt.timedelta(days=1), at + dt.timedelta(days=1)):
            page = article(f'<meta property="article:published_time" content="{stamp}">')
            self.assertIsNone(feeds._article(page, LINK, at))
        one = json.dumps({'@graph': [{'@type': 'NewsArticle', 'datePublished': at.isoformat()}]})
        page = article(f'<script type="application/ld+json">{one}</script>')
        self.assertEqual(feeds._article(page, LINK, None)['published'], at.astimezone(feeds._JST).date().isoformat())

    def test_no_publication_date_from_comments_or_other_articles(self):
        at = now().isoformat()
        for kind, link in (('Comment', LINK), ('NewsArticle', LINK + '/related')):
            graph = json.dumps({'@type': kind, 'url': link, 'datePublished': at})
            page = article(f'<script type="application/ld+json">{graph}</script>')
            page += f'<aside><time itemprop="datePublished" datetime="{at}"></time></aside>'.encode()
            self.assertIsNone(feeds._article(page, LINK, None))

    async def test_query_uses_stdin_and_only_fully_loaded_fresh_articles(self):
        data = [dict(url=LINK, title='話題', body='NOT A SOURCE'), dict(url=LINK + '2', title='他の記事')]
        proc = SimpleNamespace(returncode=0, communicate=AsyncMock(return_value=(json.dumps(data).encode(), None)))
        page = article(f'<meta property="article:published_time" content="{now()}">')
        with (
            patch.object(asyncio, 'create_subprocess_exec', return_value=proc) as start,
            patch.object(feeds, '_download', side_effect=[(LINK + '/final', page), TimeoutError]),
        ):
            result = await web.lookup('調査例', 'follow')
            self.assertEqual(result['pages'], 1)
            self.assertEqual(result['queries'], 1)
            self.assertEqual([i['url'] for i in result['items']], [LINK + '/final'])
            self.assertNotIn('調査例', str(start.await_args))
            self.assertEqual(json.loads(proc.communicate.await_args.args[0]), {'query': '調査例', 'backend': 'auto'})

    async def test_cancel_terminates_provider_and_propagates(self):
        proc = MagicMock(returncode=None, communicate=AsyncMock(side_effect=asyncio.CancelledError), wait=AsyncMock())
        with patch.object(asyncio, 'create_subprocess_exec', return_value=proc):
            with self.assertRaises(asyncio.CancelledError):
                await web.lookup('試験', 'news')
        proc.kill.assert_called_once()
        proc.wait.assert_awaited_once()

    async def test_domain_rules_block_feed_and_redirect(self):
        self.cfg['web.search.domain.filter_list'] = ['example.invalid']
        with patch.object(feeds, '_download') as get:
            self.assertFalse((await web.lookup('試験', 'popular'))['items'])
            get.assert_not_called()
        reply = SimpleNamespace(status=302, headers={'Location': 'https://other.invalid/'})
        with patch.object(feeds.aiohttp.ClientSession, 'get') as get:
            get.return_value.__aenter__.return_value = reply
            with self.assertRaises(ValueError):
                await feeds._download(LINK, ['example.invalid'])
            self.assertEqual(get.call_count, 1)

    async def test_public_resolution_rejects_loopback_before_connecting(self):
        async with feeds._Connector([]) as connector:
            with self.assertRaises(ValueError):
                await connector._resolve_host('127.0.0.1', 80)

    async def test_filtered_regular_search_rechecks_redirects_before_connecting(self):
        self.cfg['web.search.domain.filter_list'] = ['example.invalid']
        rows = [dict(href=LINK, title='調査', body='抜粋')]
        with (
            patch.object(vault_web, 'provider', return_value=rows),
            patch.object(feeds.aiohttp.ClientSession, 'get') as get,
        ):
            for location in (
                'https://other.invalid/',
                'https://bad@example.invalid/',
                'https://:pass@example.invalid/',
                LINK + '?token=private',
            ):
                get.reset_mock()
                get.return_value.__aenter__.return_value = SimpleNamespace(status=302, headers={'Location': location})
                result = await web.lookup('公開検索')
                self.assertEqual(get.call_count, 1)
                self.assertEqual(result['pages'], 0)
                self.assertNotIn(location, str(result))
                self.assertFalse(result['items'][0]['full'])

    async def test_text_snippets_remain_distinct_from_fetched_pages(self):
        rows = [dict(href=LINK + str(i), title='検索', body='抜粋') for i in range(4)]
        with (
            patch.object(vault_web, 'provider', return_value=rows),
            patch.object(
                vault_fetch,
                'fetch_one',
                side_effect=[dict(url=LINK, title='記事', text=BODY), TimeoutError, ValueError],
            ),
        ):
            result = await web.lookup('試験')
            self.assertEqual([r['full'] for r in result['items']], [True, False, False, False])
            self.assertEqual(result['pages'], 1)

    async def test_provider_failure_returns_no_diagnostics(self):
        with patch.object(web, '_headlines', side_effect=RuntimeError('sensitive')):
            self.assertEqual(await web.lookup('試験', 'news'), dict(items=[], pages=0, failed=True, queries=1))


class PostedLinkTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.cfg = {'web.search.enable': True, 'web.search.engine': 'duckduckgo'}
        self.enterContext(patch.object(web.Config, 'get_many', AsyncMock(return_value=self.cfg)))
        self.enterContext(patch.object(web, '_links', {}))
        self.clock = self.enterContext(patch.object(web, 'monotonic', return_value=100))

    async def test_posted_page_uses_public_html_without_search_or_news_age_limit(self):
        with (
            patch.object(feeds, '_download', return_value=(LINK, article())) as download,
            patch.object(web, 'search_queries') as search,
            patch.object(web, '_headlines') as headlines,
        ):
            result = await web.read_link(LINK + '#section')
            page = {'title': '記事', 'url': LINK, 'text': BODY, 'full': True}
            self.assertEqual(result, dict(items=[page], pages=1, failed=False, queries=0))
            result['items'][0]['text'] = 'changed'
            self.assertEqual((await web.read_link(LINK))['items'], [page])
            download.assert_awaited_once_with(LINK, None)
            self.clock.return_value += 1800
            self.assertTrue((await web.read_link(LINK))['items'])
            self.assertEqual(download.await_count, 2)
            search.assert_not_called()
            headlines.assert_not_called()

    async def test_permission_and_filter_checked_even_for_cached_links_and_redirects(self):
        final = 'https://other.invalid/page'
        with patch.object(feeds, '_download', return_value=(final, article())):
            self.assertEqual((await web.read_link(LINK))['items'][0]['url'], final)
        with patch.object(feeds.aiohttp.ClientSession, 'get') as get:
            self.cfg['web.search.enable'] = False
            with self.assertRaises(PermissionError):
                await web.read_link(LINK)
            self.cfg.update({'web.search.enable': True, 'web.search.engine': 'other'})
            with self.assertRaises(PermissionError):
                await web.read_link(LINK)
            self.cfg.update({'web.search.engine': 'duckduckgo', 'web.search.domain.filter_list': ['other.invalid']})
            self.assertFalse((await web.read_link(LINK))['items'])
            get.assert_not_called()
            self.cfg['web.search.domain.filter_list'] = ['example.invalid']
            get.return_value.__aenter__.return_value = SimpleNamespace(status=302, headers={'Location': final})
            self.assertFalse((await web.read_link(LINK))['items'])
            get.assert_called_once()

    async def test_local_and_credentialed_links_rejected_including_redirects(self):
        blocked_links = (
            'file:///example',
            'https://127.0.0.1/',
            'https://localhost/',
            'https://bad@example.invalid/',
            LINK + '?Access%5FToken=private',
            LINK + '?accessToken=private',
            LINK + '?X-Amz-Signature=private',
            LINK + '?client_secret=private',
            LINK + '?sessionid=private',
        )
        with patch.object(feeds.aiohttp.ClientSession, 'get') as get:
            for index, blocked in enumerate(blocked_links):
                get.reset_mock()
                self.assertFalse((await web.read_link(blocked))['items'])
                get.assert_not_called()
                get.return_value.__aenter__.return_value = SimpleNamespace(status=302, headers={'Location': blocked})
                result = await web.read_link(LINK + str(index))
                self.assertEqual(result, dict(items=[], pages=0, failed=True, queries=0))
                get.assert_called_once()

    async def test_no_ambient_credentials_and_no_non_html_response(self):
        with patch.object(feeds.aiohttp.ClientSession, 'get', autospec=True) as get:
            get.return_value.__aenter__.return_value = SimpleNamespace(status=200, content_type='image/png')
            self.assertFalse((await web.read_link(LINK))['items'])
            session, url = get.call_args.args
            self.assertEqual(str(url), LINK)
            self.assertEqual(get.call_args.kwargs, {'allow_redirects': False})
            self.assertFalse(session.trust_env)
            self.assertIsInstance(session.cookie_jar, feeds.aiohttp.DummyCookieJar)
            self.assertFalse({'authorization', 'referer', 'cookie'} & {h.lower() for h in session.headers})

    async def test_cancel_timeout_and_bounded_failure_cache(self):
        with patch.object(feeds, '_download', side_effect=asyncio.CancelledError) as download:
            with self.assertRaises(asyncio.CancelledError):
                await web.read_link(LINK)
            self.assertTrue((await web.read_link(LINK))['failed'])
            self.clock.return_value += 60
            download.side_effect = TimeoutError('sensitive')
            result = await web.read_link(LINK)
            self.assertEqual(result, dict(items=[], pages=0, failed=True, queries=0))
            self.assertEqual(await web.read_link(LINK), result)
            self.assertEqual(download.await_count, 2)
            for index in range(130):
                await web.read_link(LINK + str(index))
            self.assertLessEqual(len(web._links), 128)
