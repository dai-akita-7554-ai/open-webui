import asyncio
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from pydantic import ValidationError

from open_webui.models.vault_limits import VaultLimits
from open_webui.routers import vault
from open_webui.utils import vault_fetch, vault_web


class RoundTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.limits = VaultLimits()
        self.enterContext(patch.object(vault, 'authorize', AsyncMock()))
        self.enterContext(patch.object(vault, 'vault_limits', return_value=self.limits))
        self.enterContext(patch.object(
            vault.Config, 'get_many', return_value={'web.search.enable': True, 'web.search.engine': 'duckduckgo'}
        ))

    async def run_round(self, queries, ms=1000, **kwargs):
        form = vault.WebForm(proof='f' * 64, queries=queries, remaining_ms=ms, **kwargs)
        return await vault.web(form, SimpleNamespace(id='test', role='admin'), AsyncMock())

    async def test_defaults_and_limits(self):
        self.assertEqual((self.limits.webRounds, self.limits.searchParallel, self.limits.webTotal), (10, 3, 300))
        self.assertEqual((self.limits.queries, self.limits.totalQueries), (0, 0))
        for values in [{'queries': -1}, {'webRounds': 11}, {'searchParallel': 0}]:
            with self.assertRaises(ValidationError):
                VaultLimits(**values)
        for key in ['queries', 'totalQueries']:
            setattr(self.limits, key, 1)
            with self.assertRaises(HTTPException) as exc:
                await self.run_round(['1', '2'])
            self.assertEqual(exc.exception.status_code, 422)
            setattr(self.limits, key, 0)

    async def test_bounded_workers_and_duplicate_urls(self):
        live = peak = 0

        async def provider(query, config, limits):
            nonlocal live, peak
            live += 1
            peak = max(live, peak)
            await asyncio.sleep(0.001)
            live -= 1
            if query == 'bad':
                raise TimeoutError()
            return [{'href': 'https://example.org/a#' + query}, {'href': 'https://example.org/b'}]

        with (
            patch.object(vault_web, 'provider', provider),
            patch.object(vault_fetch, 'fetch_one', return_value={'url': 'https://example.org/a', 'text': 'A'}) as read,
        ):
            terms = [str(i) for i in range(32)] + ['bad']
            result = await self.run_round(terms + terms, visited=['https://example.org/b#prior'])
            self.assertEqual(peak, 3)
            self.assertEqual(result['attempted'], terms)
            self.assertTrue(result['failed'])
            self.assertEqual(len(result['sources']), 1)
            read.assert_awaited_once()

    async def test_deadline_returns_completed_search_and_page_results(self):
        async def provider(query, config, limits):
            if query == 'slow':
                await asyncio.sleep(5)
            return [{'href': 'https://example.org/' + query, 'body': 'snippet'}]

        async def read(url, *args):
            if url.endswith('second'):
                await asyncio.sleep(5)
            return {'url': url, 'text': 'body'}

        with patch.object(vault_web, 'provider', provider), patch.object(vault_fetch, 'fetch_one', read):
            result = await self.run_round(['first', 'slow'], ms=100)
            self.assertTrue(result['expired'])
            self.assertEqual([s['text'] for s in result['sources']], ['snippet'])
            result = await self.run_round(['first', 'second'], ms=100)
            self.assertTrue(result['expired'])
            self.assertEqual([s['text'] for s in result['sources']], ['body', 'snippet'])
