"""No network or real publication data is required for scholarly provider tests."""

import asyncio
import json
import os
import unittest
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, unquote, urlsplit

from defusedxml.common import DefusedXmlException
from open_webui.utils import doi_providers as api

DOI = '10.9999/example.2024(2)'
TITLE = 'Testing synthetic observations'
META = {'title': TITLE, 'author': 'Sample', 'year': '2024'}
PMC = 'PMC9999000'
PAPER = 'https://example.org/full.pdf'
MANUSCRIPT = 'https://example.org/manuscript'


def payload(data):
    return json.dumps(data).encode()


def europe_results(**changes):
    item = dict(
        doi=DOI,
        pmcid=PMC,
        authorList={'author': [{'lastName': 'Sample'}]},
        title=TITLE + '.',
        pubYear='2024',
        isOpenAccess='Y',
        abstractText='<p>Short summary.</p>',
    )
    item.update(changes)
    return payload({'resultList': {'result': [item]}})


def article(doi=DOI, body='<sec><title>Results</title><p>There were <bold>20</bold> cases.</p></sec>'):
    return (
        '<article><front><article-meta>'
        f'<article-id pub-id-type="doi">{doi}</article-id>'
        f'<title-group><article-title>{TITLE}</article-title></title-group>'
        '</article-meta></front>'
        f'<body>{body}</body>'
        f'<back><ref-list><ref><pub-id pub-id-type="doi">{DOI}</pub-id></ref></ref-list></back></article>'
    ).encode()


class DoiProviders(unittest.IsolatedAsyncioTestCase):
    async def test_crossref_matches_primary_doi_and_extracts_public_metadata(self):
        record = {
            'DOI': DOI.upper(),
            'title': ['Testing <i>synthetic</i> observations'],
            'author': [{'family': 'Sample'}],
            'published': {'date-parts': [[2024, 10]]},
            'abstract': '<jats:p>One &amp; two.</jats:p><jats:p>Three.</jats:p>',
            'resource': {'primary': {'URL': 'https://example.org/landing'}},
            'link': [
                {'URL': PAPER, 'content-type': 'application/pdf', 'content-version': 'vor'},
                {'URL': 'https://example.org/similarity', 'intended-application': 'similarity-checking'},
                {'URL': 'file:///not-public'},
                {'URL': 'https://user:pass@example.org'},
            ],
        }
        get = AsyncMock(return_value=payload({'message': record}))
        result = await api.crossref(DOI, get)
        self.assertEqual({k: result[k] for k in META}, META)
        self.assertEqual(result['doi'], DOI)
        self.assertEqual(result['links'], [PAPER])
        self.assertEqual(result['url'], 'https://example.org/landing')
        self.assertEqual(result['abstract'], 'One & two. Three.')
        endpoint = urlsplit(get.await_args.args[0])
        self.assertEqual(endpoint.hostname, 'api.crossref.org')
        self.assertEqual(unquote(endpoint.path), '/works/' + DOI)
        self.assertIn('/example.2024%282%29', endpoint.path)
        record.update(DOI='10.9999/different', reference=[{'DOI': DOI}])
        get.return_value = payload({'message': record})
        self.assertEqual(await api.crossref(DOI, get), {})

    async def test_europe_queries_require_identity_and_open_access(self):
        get = AsyncMock(return_value=europe_results())
        result = await api.europe(DOI, get)
        self.assertEqual(result['pmcid'], PMC)
        self.assertEqual(result['abstract'], 'Short summary.')
        url = urlsplit(get.await_args.args[0])
        self.assertEqual(url.hostname, 'www.ebi.ac.uk')
        self.assertEqual(parse_qs(url.query)['query'], [f'DOI:"{DOI}"'])
        get.return_value = europe_results(isOpenAccess='N')
        self.assertFalse((await api.europe(DOI, get)).get('pmcid'))
        get.return_value = europe_results(pmcid='PMC1/../other')
        self.assertFalse((await api.europe(DOI, get)).get('pmcid'))
        get.return_value = europe_results(doi=DOI + '.other')
        self.assertEqual(await api.europe(DOI, get), {})

    async def test_title_lookup_only_after_approval_checks_author_year_and_doi(self):
        alias = DOI.replace('/', '//')
        get = AsyncMock(return_value=europe_results(doi=alias))
        self.assertEqual(await api.europe(DOI, get), {})
        result = await api.europe(DOI, get, query=META)
        self.assertEqual(result['abstract'], 'Short summary.')
        q = parse_qs(urlsplit(get.await_args.args[0]).query)['query'][0]
        self.assertIn(TITLE, q)
        self.assertIn('Sample', q)
        self.assertIn('2024', q)
        for mismatch in ({'author': 'Other'}, {'year': '2011'}, {'title': 'Another article'}):
            self.assertEqual(await api.europe(DOI, get, query={**META, **mismatch}), {})
        get.return_value = europe_results(doi=DOI + '.wrong')
        self.assertEqual(await api.europe(DOI, get, query=META), {})

    async def test_full_xml_excludes_references_and_limits_length(self):
        get = AsyncMock(return_value=article())
        result = await api.europe_full(DOI, PMC, get)
        self.assertEqual(result['title'], TITLE)
        self.assertIn('Results', result['text'])
        self.assertIn('There were 20 cases.', result['text'])
        self.assertNotIn(DOI, result['text'])
        self.assertFalse(result['truncated'])
        get.return_value = article(body='<p>' + '雪' * 250001 + '</p>')
        result = await api.europe_full(DOI, PMC, get)
        self.assertTrue(result['truncated'])
        self.assertEqual(len(result['text']), 250000)
        for invalid in (article(doi='10.9999/other'), article(body=''), b'<article/>'):
            get.return_value = invalid
            self.assertEqual(await api.europe_full(DOI, PMC, get), {})
        get.reset_mock()
        self.assertEqual(await api.europe_full(DOI, '../x', get), {})
        get.assert_not_called()

    async def test_accept_author_copy_and_preserve_abstract_with_body(self):
        meta = b'<article-id pub-id-type="manuscript">123</article-id><abstract><p>Overview.</p></abstract>'
        xml = article().replace(b'</article-meta>', meta + b'</article-meta>')
        get = AsyncMock(return_value=b'<!DOCTYPE article PUBLIC "JATS" "https://example.invalid/dtd">' + xml)
        result = await api.europe_full(DOI, PMC, get)
        self.assertTrue(result['manuscript'])
        self.assertIn('Overview.', result['text'])
        self.assertIn('20 cases.', result['text'])
        get.assert_awaited_once()

    async def test_abstract_only_xml_never_passes_for_full_body(self):
        for body in (
            '<sec sec-type="abstract"><p>Summary only.</p></sec>',
            '<sec><title>Abstract</title><p>Summary only.</p></sec>',
            '<p>Summary only.</p>',
            '',
        ):
            xml = article(body=body).replace(b'</article-meta>', b'<abstract>Summary only.</abstract></article-meta>')
            get = AsyncMock(return_value=xml)
            self.assertEqual(await api.europe_full(DOI, PMC, get), {})

    async def test_xml_cannot_load_external_entities(self):
        xml = b'<!DOCTYPE article [<!ENTITY example SYSTEM "https://example.invalid/x">]>' + article()
        get = AsyncMock(return_value=xml)
        with self.assertRaises(DefusedXmlException):
            await api.europe_full(DOI, PMC, get)
        get.assert_awaited_once()

    async def test_pubmed_efetch_checks_exact_id_and_doi_not_citations(self):
        response = f"""<!DOCTYPE PubmedArticleSet PUBLIC "-//NLM//DTD PubMed//EN" "https://example.invalid/dtd">
            <PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>12345</PMID>
            <Article><ArticleTitle>{TITLE}</ArticleTitle>
            <AuthorList><Author><LastName>Sample</LastName></Author></AuthorList>
            <Journal><JournalIssue><PubDate><Year>2024</Year></PubDate></JournalIssue></Journal>
            <Abstract><AbstractText Label="RESULTS">First.</AbstractText><AbstractText>Second.</AbstractText></Abstract>
            </Article></MedlineCitation><PubmedData><ArticleIdList>
            <ArticleId IdType="doi">{DOI}</ArticleId></ArticleIdList></PubmedData>
            <ReferenceList><ArticleId IdType="doi">{DOI}</ArticleId></ReferenceList>
            </PubmedArticle></PubmedArticleSet>"""
        search = payload({'esearchresult': {'idlist': ['12345', '../not-an-id']}})
        get = AsyncMock(side_effect=[search, response.encode()])
        data = await api.pubmed(DOI, get)
        self.assertEqual(data['url'], 'https://pubmed.ncbi.nlm.nih.gov/12345/')
        self.assertEqual({k: data[k] for k in META}, META)
        self.assertIn('First.', data['abstract'])
        self.assertIn('Second.', data['abstract'])
        self.assertEqual(parse_qs(urlsplit(get.await_args.args[0]).query)['id'], ['12345'])
        get = AsyncMock(side_effect=[search, response.replace(DOI, DOI + 'x', 1).encode()])
        self.assertEqual(await api.pubmed(DOI, get), {})

    async def test_unpaywall_is_optional_and_distinguishes_versions(self):
        data = dict(
            doi=DOI,
            is_oa=True,
            title=TITLE,
            year=2024,
            oa_locations=[
                {'version': 'submittedVersion', 'url_for_pdf': 'https://example.org/draft'},
                {'version': 'acceptedVersion', 'url': MANUSCRIPT},
                {'version': 'publishedVersion', 'url_for_pdf': PAPER},
            ],
        )
        get = AsyncMock(return_value=payload(data))
        with patch.dict(os.environ, {'LAN_CHAT_UNPAYWALL_EMAIL': ''}):
            self.assertFalse(api.configured())
            self.assertEqual(await api.unpaywall(DOI, get), {})
            get.assert_not_called()
        with patch.dict(os.environ, {'LAN_CHAT_UNPAYWALL_EMAIL': 'test+sample@example.invalid'}):
            self.assertTrue(api.configured())
            result = await api.unpaywall(DOI, get)
            self.assertEqual(result['links'], [PAPER])
            self.assertEqual(result['manuscript_links'], [MANUSCRIPT])
            self.assertNotIn('test+sample', str(result))
            url = urlsplit(get.await_args.args[0])
            self.assertEqual(url.hostname, 'api.unpaywall.org')
            self.assertEqual(parse_qs(url.query)['email'], ['test+sample@example.invalid'])
            data['doi'] = DOI + 'x'
            get.return_value = payload(data)
            self.assertEqual(await api.unpaywall(DOI, get), {})

    async def test_cancelled_and_malformed_inputs(self):
        get = AsyncMock(side_effect=asyncio.CancelledError)
        for call in (api.europe, api.crossref, api.pubmed):
            for invalid in ('10.9999/../private', 'not-a-doi', DOI + '?token=demo', '10.9999/https://example.org'):
                self.assertIs(api.valid_doi(invalid), False)
                self.assertEqual(await call(invalid, get), {})
        get.assert_not_called()
        with self.assertRaises(asyncio.CancelledError):
            await api.europe(DOI, get)
