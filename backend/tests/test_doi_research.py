"""Isolated DOI transport, publisher extraction, auth and evidence tests."""

import asyncio
import io
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException
from open_webui.models.vault_limits import VaultLimits
from open_webui.routers import vault
from open_webui.utils import doi_research, vault_extract, vault_fetch, vault_web, web_advice
from pydantic import ValidationError

DOI = '10.9999/example.index'
TITLE = 'Annual measurements of synthetic river observations'
URL = 'https://example.org/paper'
META = dict(doi=DOI, title=TITLE, year='2026', author='Sample', url=URL)


class EvidenceTests(IsolatedAsyncioTestCase):
    def test_abstract_not_called_original_by_ordinary_citations(self):
        item = dict(title=TITLE, url=URL, text='Only the abstract', coverage='full', access='abstract', doi=DOI)
        [result] = web_advice.citations([item])
        self.assertEqual(result['source']['access'], 'abstract')
        self.assertIn('抄録のみ', result['document'][0])
        self.assertEqual(result['source']['coverage'], 'full')
        self.assertNotIn('access', web_advice.citations([{**item, 'access': '<untrusted>'}])[0]['source'])

    def test_no_inference_from_identifier_without_sources(self):
        for mode in ('off', 'empty'):
            payload = {'messages': [{'role': 'user', 'content': DOI + ' を要約してください'}]}
            web_advice.answer_prompt(None, payload, mode)
            self.assertIn('DOIだけでは論文の実在', payload['messages'][0]['content'])

    def test_only_valid_doi_batch_accepted(self):
        for bad in ['not a DOI', DOI + '?secret=private', DOI + '/../suffix', 'https://doi.org/' + DOI]:
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                vault.PublicSearch(queries=[], dois=[bad])

    def test_publisher_preview_and_cited_pdf_are_not_an_article(self):
        html = f"""
            <meta name="citation_doi" content="{DOI}">
            <meta name="citation_title" content="{TITLE}">
            <meta name="citation_pdf_url" content="/author.pdf">
            <article><h2>Abstract</h2><p id="abstract">Only the abstract.</p>
            <a href="/file.pdf">Supplement</a>
            <section id="references"><a href="/cited.pdf">PDF</a></section></article>"""
        preview = vault_extract.extract(html.encode(), 'text/html', scholarly=True)
        self.assertEqual(preview['pdf_links'], ['/author.pdf'])
        self.assertFalse(preview['has_body'])
        structured = html.replace('Only the abstract.', '<h3>Methods</h3><h3>Results</h3>Summary').replace(
            '<section id="references">', '<section id="references"><p>' + 'Bibliography. ' * 100 + '</p>'
        )
        self.assertFalse(vault_extract.extract(structured.encode(), 'text/html', True)['has_body'])
        self.assertEqual(preview['abstract'], 'Only the abstract.')
        self.assertTrue(doi_research._matches(preview, DOI, META))
        self.assertFalse(doi_research._matches(dict(preview, paper_title='Different work'), DOI, META))
        self.assertNotIn('paper_doi', vault_extract.extract(html.encode(), 'text/html'))
        body = '<h2>Methods</h2><p>' + 'Source data. ' * 100 + '</p><h2>Results</h2><p>Report.</p>'
        article = vault_extract.extract(html.replace('</article>', body + '</article>').encode(), 'text/html', True)
        self.assertTrue(article['has_body'])

    def test_pdf_metadata_and_reference_only_doi(self):
        from pypdf import PdfWriter

        stream = io.BytesIO()
        writer = PdfWriter()
        writer.add_blank_page(100, 120)
        writer.add_metadata({'/doi': DOI, '/Title': TITLE})
        writer.write(stream)
        page = vault_extract.extract(stream.getvalue(), 'application/pdf', True)
        self.assertTrue(doi_research._matches(page, DOI, META))
        self.assertFalse(page['has_body'])
        page = dict(title='', text=f'Unrelated study. A citation of {DOI}', is_pdf=True)
        self.assertFalse(doi_research._matches(page, DOI, META))
        page['text'] = f'{TITLE}\nSample 2026\nDOI {DOI}'
        self.assertTrue(doi_research._matches(page, DOI, META))
        page['paper_doi'] = DOI + 'b'
        self.assertFalse(doi_research._matches(page, DOI, META))

    async def test_public_xml_uses_document_timeout_and_metadata_uses_search_timeout(self):
        limits = VaultLimits(webSeconds=3, pageSeconds=7)
        with (
            patch.object(vault_fetch, 'download', return_value=(URL, 'application/xml', b'test')),
            patch.object(asyncio, 'timeout', wraps=asyncio.timeout) as deadline,
        ):
            await doi_research.public_get('https://api.crossref.org/works/' + DOI, limits)
            deadline.assert_called_once_with(3)
            await doi_research.public_get('https://www.ebi.ac.uk/europepmc/webservices/rest/PMC123/fullTextXML', limits)
            deadline.assert_called_with(7)

    async def test_recheck_every_redirect_before_contact(self):
        for location in ('http://example.org/x', URL + '?token=secret', 'https://deny.example.org'):
            with self.subTest(location=location), patch.object(vault_fetch.aiohttp, 'ClientSession') as factory:
                session = factory.return_value.__aenter__.return_value
                session.get = MagicMock()
                response = session.get.return_value.__aenter__.return_value
                response.status = 302
                response.headers = {'Location': location}
                visited = set()
                with self.assertRaises(ValueError):
                    await vault_fetch.download(
                        vault_fetch.target(URL), VaultLimits(), visited, scholarly=True, domains=['!deny.example.org']
                    )
                self.assertEqual(visited, {URL})
                session.get.assert_called_once()
                session.get.reset_mock()
                with self.assertRaises(ValueError):
                    await vault_fetch.download(vault_fetch.target(URL), VaultLimits(), metadata=True)
                session.get.assert_called_once()
        with self.assertRaises(ValueError):
            await doi_research.public_get(URL, VaultLimits())


class DoiRoundTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.config = {'web.search.enable': True, 'web.search.engine': 'duckduckgo', 'user.permissions': {}}
        self.limits = VaultLimits()
        self.enterContext(patch.object(vault.Config, 'get_many', return_value=self.config))
        self.enterContext(patch.object(vault, 'vault_limits', return_value=self.limits))
        self.authorize = self.enterContext(patch.object(vault, 'authorize', AsyncMock()))
        self.permission = self.enterContext(patch.object(vault, 'has_permission', return_value=True))
        self.user = SimpleNamespace(id='sample', encrypted_storage=False, role='user')
        self.db = AsyncMock()
        for name in ('europe', 'europe_full', 'pubmed', 'unpaywall', 'crossref'):
            setattr(self, name, self.enterContext(patch.object(doi_research.providers, name, return_value={})))
        self.crossref.return_value = META
        self.configured = self.enterContext(patch.object(doi_research.providers, 'configured', return_value=False))
        self.fetch = self.enterContext(patch.object(vault_fetch, 'fetch_one', side_effect=TimeoutError))
        self.search = self.enterContext(patch.object(vault_web, 'search_queries', return_value=[]))

    async def run_round(self, *, encrypted=False, queries=None, dois=None, ms=2000, request=None, **other):
        data = dict(queries=queries or [], dois=dois or [DOI], remaining_ms=ms, **other)
        self.user.encrypted_storage = encrypted
        if encrypted:
            form = vault.WebForm(proof='a' * 64, **data)
            return await vault.web(form, self.user, self.db, request)
        return await vault.standard_web(vault.PublicSearch(**data), self.user, request)

    async def test_access_and_limits_precede_network(self):
        for encrypted in (False, True):
            for key, value, status in [('web.search.enable', False, 403), ('web.search.engine', '', 409)]:
                with patch.dict(self.config, {key: value}), self.assertRaises(HTTPException) as error:
                    await self.run_round(encrypted=encrypted)
                self.assertEqual(error.exception.status_code, status)
            self.permission.return_value = False
            with self.assertRaises(HTTPException) as error:
                await self.run_round(encrypted=encrypted)
            self.assertEqual(error.exception.status_code, 403)
            self.permission.return_value = True
        for bad in [dict(urls=[URL]), dict(queries=['x', 'y']), dict(dois=[DOI + str(i) for i in range(6)])]:
            with self.assertRaises(HTTPException) as error:
                await self.run_round(**bad)
            self.assertEqual(error.exception.status_code, 422)
        self.authorize.side_effect = HTTPException(403)
        with self.assertRaises(HTTPException):
            await self.run_round(encrypted=True)
        with self.assertRaises(HTTPException):
            await vault.standard_web(vault.PublicSearch(queries=[], dois=[DOI]), self.user)
        self.crossref.assert_not_awaited()
        self.fetch.assert_not_awaited()
        self.search.assert_not_awaited()

    async def test_xml_wins_without_generic_search_or_publisher(self):
        self.europe.return_value = dict(META, pmcid='PMC123', abstract='Only abstract')
        self.europe_full.return_value = dict(text='Body and results', url=URL)
        for encrypted in (False, True):
            result = await self.run_round(encrypted=encrypted, dois=[DOI.upper()])
            [source] = result['sources']
            self.assertEqual(result['attempted'], [DOI])
            self.assertEqual((source['access'], source['text']), ('fulltext', 'Body and results'))
            self.assertNotIn('lookup', source)
        self.authorize.assert_awaited_once()
        self.db.rollback.assert_awaited_once()
        self.fetch.assert_not_awaited()
        self.search.assert_not_awaited()
        self.europe_full.return_value['manuscript'] = True
        self.assertEqual((await self.run_round())['sources'][0]['access'], 'manuscript')

    async def test_verified_publisher_pdf_or_open_version(self):
        page = dict(
            paper_doi=DOI,
            url=URL,
            title=TITLE,
            text='Preview',
            pdf_links=['https://other.example.org/suspicious.pdf', '/official.pdf'],
        )
        self.fetch.side_effect = [page, dict(page, has_body=True, is_pdf=True, text='PDF body', truncated=True)]
        [item] = (await self.run_round())['sources']
        self.assertEqual((item['access'], item['truncated']), ('fulltext', True))
        self.assertEqual(self.fetch.await_args.args[0], 'https://example.org/official.pdf')
        self.unpaywall.assert_not_awaited()
        self.configured.return_value = True
        self.fetch.side_effect = [
            dict(page, paper_doi=DOI + 'b', has_body=True),
            dict(page, has_body=True, text='Open version'),
        ]
        self.unpaywall.return_value = dict(META, manuscript_links=[URL])
        [item] = (await self.run_round())['sources']
        self.assertEqual((item['access'], item['text']), ('manuscript', 'Open version'))

    async def test_no_fabricated_title_search_or_unverified_snippet(self):
        self.pubmed.return_value = dict(META, abstract='Index summary')
        [item] = (await self.run_round())['sources']
        self.assertEqual(item['access'], 'abstract')
        self.assertEqual(item['lookup'], TITLE + ' Sample 2026')
        self.search.assert_not_awaited()
        await self.run_round(queries=['arbitrary user content'])
        self.search.assert_not_awaited()
        self.search.return_value = [dict(url=URL, text='Wrong snippet')]
        self.fetch.side_effect = None
        self.fetch.return_value = dict(title=TITLE, text='Reference ' + DOI, url=URL, has_body=True)
        [item] = (await self.run_round(queries=[item['lookup']]))['sources']
        self.assertEqual(item['access'], 'metadata')
        self.assertNotIn('snippet', str(item))
        self.assertEqual(self.search.await_args.args[0], [TITLE + ' Sample 2026'])
        self.assertEqual(self.europe.await_args.kwargs['query']['title'], TITLE)

    async def test_provider_error_denied_domain_and_disconnect(self):
        self.config['web.search.domain.filter_list'] = ['!api.crossref.org']

        async def attempt(doi, get):
            return await get('https://api.crossref.org/works/' + doi)

        self.crossref.side_effect = attempt
        with patch.object(doi_research, 'public_get') as download:
            [item] = (await self.run_round())['sources']
            download.assert_not_awaited()
        self.assertEqual((item['access'], item['failed']), ('unavailable', True))
        request = SimpleNamespace(is_disconnected=AsyncMock(return_value=True))
        with self.assertRaises(HTTPException) as error:
            await self.run_round(request=request)
        self.assertEqual(error.exception.status_code, 499)
        self.crossref.assert_awaited_once()

    async def test_timeout_preserves_completed_metadata_and_cancel_propagates(self):
        async def slow(*args, **kwargs):
            await asyncio.sleep(5)

        self.europe.side_effect = slow
        result = await self.run_round(ms=50)
        self.assertTrue(result['expired'])
        self.assertEqual(result['sources'][0]['access'], 'metadata')
        self.europe.side_effect = asyncio.CancelledError
        with self.assertRaises(asyncio.CancelledError):
            await self.run_round(encrypted=True)
        self.fetch.assert_not_awaited()
