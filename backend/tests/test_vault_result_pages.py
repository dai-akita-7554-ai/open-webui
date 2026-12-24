from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from open_webui.models.vault_limits import VaultLimits
from open_webui.routers import vault
from open_webui.utils import vault_fetch


class ResultPageTests(IsolatedAsyncioTestCase):
    async def test_search_always_reads_pages(self):
        result = {'url': 'https://example.org/', 'text': 'snippet'}
        page = {**result, 'text': 'page body'}
        with (
            patch.object(vault, 'authorize', AsyncMock()),
            patch.object(
                vault.Config, 'get_many', return_value={'web.search.enable': True, 'web.search.engine': 'duckduckgo'}
            ),
            patch.object(vault, 'vault_limits', return_value=VaultLimits()),
            patch.object(vault, 'search_queries', return_value=[result]),
            patch.object(vault_fetch, 'fetch_one', return_value=page) as fetch,
        ):
            for options in ({}, {'expand': False}, {'expand': True}):
                form = vault.WebForm(proof='f' * 64, queries=['example'], **options)
                self.assertEqual(await vault.web(form, SimpleNamespace(id='owner', role='admin'), AsyncMock()), [page])
                fetch.assert_awaited_once()
                fetch.reset_mock()

    async def test_manual_urls_first_and_snippet_fallback(self):
        urls = [f'https://example.org/{n}' for n in range(3)]
        results = [{'url': url, 'text': 'snippet'} for url in urls]
        first = {'url': urls[0], 'text': 'page body'}
        with patch.object(vault_fetch, 'fetch_one', side_effect=[first, TimeoutError()]) as fetch:
            pages = await vault_fetch.read_pages(urls[:1], results, VaultLimits(pages=2, parallel=1))
            self.assertEqual([call.args[0] for call in fetch.await_args_list], urls[:2])
            self.assertEqual(pages, [first, {**results[1], 'failed': True}, results[2]])

    async def test_unavailable_manual_page_keeps_the_requested_source(self):
        url = 'https://example.org/unavailable'
        with patch.object(vault_fetch, 'fetch_one', side_effect=TimeoutError()):
            pages = await vault_fetch.read_pages([url], [], VaultLimits())
        self.assertEqual(pages, [{'url': url, 'title': url, 'text': '', 'failed': True}])

    async def test_publisher_redirect_keeps_approved_identifier(self):
        url = 'https://doi.org/10.9999/demo'
        source = {'url': 'https://example.org/article', 'title': 'Study', 'text': 'Full text'}
        with patch.object(vault_fetch, 'fetch_one', return_value=source):
            pages = await vault_fetch.read_pages([url], [], VaultLimits())
        self.assertEqual(pages[0]['url'], source['url'])
        self.assertIn('10.9999/demo', pages[0]['title'])
