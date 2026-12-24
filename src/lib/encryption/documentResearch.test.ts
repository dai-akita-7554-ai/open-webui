import { describe, expect, it, vi } from 'vitest';
import { referenceDois, referenceUrls, publicTerms } from './documentResearch';
import type { Limits } from './limits';
import { researchWeb, type Decision, type RoundRequest, type RoundResult } from './research';
import { sourceContext, type Source } from './web';
import { fitWeb } from './webBudget';

const question =
	'文献リストの論文を取得し，本文での記述と各論文の主張に齟齬がないか確かめてください';
const sample =
	'Nonpublic manuscript. https://example.invalid/hidden. [1] Study.\n参 考 文 献\n[1] DOI:10.9999/Snow. [2] https://doi.org/10.9999/Test07';
const page = (text: string, url = 'https://example.org'): Source => ({ url, text, title: 'Paper' });
const call = (context = 65536) => ({
	measure: vi.fn(async (text: string) => ({ context, tokens: text.length })),
	infer: vi.fn(
		async (op: string, _: string): Promise<string> =>
			op === 'plan' ? '{"queries":["public reference"]}' : '原著を確認。'
	)
});
function request() {
	const controller = new AbortController();
	const ask = vi.fn(async (): Promise<Decision> => 'once');
	return {
		question,
		controller,
		signal: controller.signal,
		web: { enabled: true, remember: true },
		input: { documents: [{ text: sample }], history: ['Secret before turn'] },
		urls: [] as string[],
		limits: { webTotal: 120, webRounds: 5, queries: 0, totalQueries: 0, pages: 10 } as Limits,
		local: call(),
		plan: vi.fn(async () => {
			throw Error('Must stay local');
		}),
		search: vi.fn(
			async (req: RoundRequest): Promise<RoundResult> => ({
				sources: req.dois
					? req.dois.map((doi) => ({
							...page('Results [1].', 'https://doi.org/' + doi),
							doi,
							access: 'fulltext' as const
						}))
					: [page('Results [1].', req.urls[0])],
				visited: [],
				attempted: req.queries.length ? req.queries : (req.dois ?? []),
				expired: false,
				failed: false
			})
		),
		ask,
		remember: vi.fn(),
		progress: vi.fn(),
		warn: vi.fn(),
		message: (s: string) => s
	};
}

describe('research from an attachment or reference URL', () => {
	it('finds unique DOI candidates including across whitespace, excluding prior metadata', () => {
		expect(referenceDois('10.9999/own ' + sample + ' doi:10.9999 / SNOW')).toEqual([
			'10.9999/snow',
			'10.9999/test07'
		]);
		expect(
			referenceUrls(
				'こちら https://example.org/a#first と https://example.org/a、https://user:pass@example.org/'
			)
		).toEqual(['https://example.org/a']);
	});
	it('asks before each public DOI batch, even on remembered threads and never sends a private link or context', async () => {
		const f = request();
		f.limits.queries = 1;
		const result = await researchWeb(f);
		expect(f.ask).toHaveBeenNthCalledWith(1, ['10.9999/snow'], 1, 'doi');
		expect(f.ask).toHaveBeenNthCalledWith(2, ['10.9999/test07'], 2, 'doi');
		expect(f.search.mock.calls[0][0]).toMatchObject({
			dois: ['10.9999/snow'],
			queries: [],
			urls: []
		});
		expect(JSON.stringify(f.search.mock.calls)).not.toMatch(/Secret|hidden|Nonpublic/);
		expect(result.queries).toEqual(['10.9999/snow', '10.9999/test07']);
		expect(f.plan).not.toHaveBeenCalled();
		expect(f.remember).not.toHaveBeenCalled();
	});
	it('retains approved results only, and reports an unprocessed DOI when the limit is reached', async () => {
		const f = request();
		f.limits.totalQueries = 1;
		expect(await researchWeb(f)).toMatchObject({ incomplete: true, queries: ['10.9999/snow'] });
		expect(f.search).toHaveBeenCalledOnce();
	});
	it('does not request a single URL or term on refusal, abort, disabled Web or plain local summary', async () => {
		for (const mode of ['cancel', 'abort', 'off', 'summary', 'wrong consent']) {
			const f = request();
			if (mode === 'off') f.web.enabled = false;
			if (mode === 'summary') f.question = '内容をまとめてください。';
			if (mode === 'cancel') f.ask.mockResolvedValue('cancel');
			if (mode === 'wrong consent') f.ask.mockResolvedValue('thread');
			if (mode === 'abort') {
				f.ask.mockImplementation(async () => {
					f.controller.abort();
					return 'once' as const;
				});
				await expect(researchWeb(f)).rejects.toMatchObject({ name: 'AbortError' });
			} else expect((await researchWeb(f)).sources).toHaveLength(0);
			expect(f.search).not.toHaveBeenCalled();
		}
	});
	it('reads an approved reference before choosing terms, with separate approvals on follow-ups', async () => {
		const f = request();
		f.input.documents = [];
		f.question = 'https://example.org/a の調査結果と最新の資料を比較して';
		f.ask.mockResolvedValueOnce('once').mockResolvedValueOnce('cancel');
		const result = await researchWeb(f);
		expect(f.ask).toHaveBeenNthCalledWith(1, ['https://example.org/a'], 1, 'urls');
		expect(f.ask).toHaveBeenNthCalledWith(2, ['public reference'], 2, 'keywords');
		expect(f.local.infer.mock.calls[0][1]).toContain('Results [1].');
		expect(f.local.infer.mock.calls[0][1]).not.toContain('Secret');
		expect(f.search).toHaveBeenCalledOnce();
		expect(result.sources).toHaveLength(1);
		expect(result.declined).toBe(true);
	});
	it('preserves direct retrieval without search and cancels an unapproved URL before any transfer', async () => {
		const f = request();
		f.urls = ['https://example.org/'];
		f.ask.mockResolvedValue('cancel');
		await researchWeb(f);
		expect(f.search).not.toHaveBeenCalled();
		f.web.enabled = false;
		await researchWeb(f);
		expect(f.search).toHaveBeenCalledOnce();
		expect(f.search.mock.calls[0][0]).toMatchObject({ queries: [], urls: f.urls });
		expect(f.local.infer).not.toHaveBeenCalled();
	});
	it('uses the document to plan locally and does not pass it, a pasted passage, credentials or tool output as a query', async () => {
		const f = request();
		f.question = '最近の調査結果と比較してください';
		f.local.infer.mockResolvedValueOnce(
			JSON.stringify({
				queries: [
					'https://example.org/evil',
					'person@example.org',
					sample.replace(/\s+/g, ' '),
					'public reference',
					'private_token',
					'search_web(abc)'
				]
			})
		);
		const result = await researchWeb(f);
		expect(f.local.infer.mock.calls[0][1]).toContain('Nonpublic manuscript');
		expect(result.queries).toEqual(['public reference']);
		expect(f.ask).toHaveBeenCalledWith(['public reference'], 1, 'keywords');
		expect(JSON.stringify(f.search.mock.calls)).not.toContain('Nonpublic');
		expect(publicTerms('{"queries":["secret key"]}', [], [])).toEqual([]);
	});
	it('does not downgrade a denied local plan to question-only public search', async () => {
		const f = request();
		f.question = '他社製品と比較してください';
		f.local.infer.mockRejectedValueOnce(Error('permission denied'));
		await expect(researchWeb(f)).rejects.toThrow('badPlan');
		expect(f.search).not.toHaveBeenCalled();
		expect(f.plan).not.toHaveBeenCalled();
	});
});

describe('measured web evidence', () => {
	const input = { documents: [], history: [] };
	it('preserves complete long text, distinguishes a snippet from an unavailable page and fits without the old shared cap', async () => {
		const body = 'a'.repeat(35000) + 'END';
		const docs = await fitWeb(
			[page(body), { ...page('just a snippet'), snippet: true }, { ...page(''), failed: true }],
			question,
			input,
			call(),
			new AbortController().signal,
			vi.fn(),
			vi.fn(),
			'no room'
		);
		expect(docs.map((s) => s.coverage)).toEqual(['full', 'partial', 'unavailable']);
		const prompt = sourceContext(docs);
		expect(prompt).toContain(body);
		expect(prompt).toContain('"number":3,"coverage":"unavailable"');
	});
	it('splits an oversized paper and combines evidence including the last section without changing citation indices', async () => {
		const local = call(4096);
		local.infer.mockImplementation(
			async (op, text) => op + ' ' + (text.includes('LASTPAGE') ? 'LASTPAGE' : 'earlier')
		);
		const progress = vi.fn();
		const result = await fitWeb(
			[page('a'.repeat(9000) + 'LASTPAGE'), page('short')],
			question,
			input,
			local,
			new AbortController().signal,
			progress,
			vi.fn(),
			'no room'
		);
		expect(local.infer.mock.calls.some(([op]) => op === 'merge')).toBe(true);
		expect(result[0]).toMatchObject({
			coverage: 'partial',
			reviewed: true,
			text: 'merge LASTPAGE'
		});
		expect(result[1]).toMatchObject({ coverage: 'full', text: 'short' });
		expect(progress).toHaveBeenCalledWith(
			'webReading',
			2,
			2,
			expect.any(Number),
			expect.any(Number)
		);
	});
	it('reserves space for history, current attachments and images, refuses empty space, and falls back visibly on review failure', async () => {
		const local = call(8192);
		local.infer.mockRejectedValue(Error('timeout'));
		const warn = vi.fn();
		const run = (images: number) =>
			fitWeb(
				[page('x'.repeat(4200))],
				question,
				{ history: ['prior'.repeat(100)], documents: [{ text: 'y'.repeat(3000) }], images },
				local,
				new AbortController().signal,
				vi.fn(),
				warn,
				'no room'
			);
		expect((await run(0))[0].coverage).toBe('partial');
		expect(warn).toHaveBeenCalledWith('webPartial');
		await expect(run(2)).rejects.toThrow('no room');
	});
	it('never continues a cancelled split review', async () => {
		const local = call(4096);
		const controller = new AbortController();
		local.infer.mockImplementation(async () => {
			controller.abort();
			return 'cancelled';
		});
		await expect(
			fitWeb(
				[page('x'.repeat(20000))],
				question,
				input,
				local,
				controller.signal,
				vi.fn(),
				vi.fn(),
				'no room'
			)
		).rejects.toMatchObject({ name: 'AbortError' });
		expect(local.infer).toHaveBeenCalledOnce();
	});
});

it('stops before falling through to a public planner for private URLs', async () => {
	for (const unsafe of ['https://user:pass@example.org/', 'https://example.org/?token=private']) {
		const f = request();
		f.question = '調査 ' + unsafe;
		f.input.documents = [];
		await expect(researchWeb(f)).rejects.toThrow('invalidUrls');
		expect(f.search).not.toHaveBeenCalled();
		expect(f.plan).not.toHaveBeenCalled();
	}
});
it('reports a deadline on the final group instead of claiming a complete comparison', async () => {
	const f = request();
	f.search.mockResolvedValueOnce({
		attempted: ['10.9999/snow'],
		sources: [page('early pages')],
		visited: [],
		expired: true,
		failed: false
	});
	expect(await researchWeb(f)).toMatchObject({ incomplete: true });
	expect(f.warn).toHaveBeenCalledWith('webPartial');
});
it('rejects an exhausted context rather than producing empty excerpts', async () => {
	const local = call(4096);
	local.measure.mockResolvedValueOnce({ context: 4096, tokens: 2431 });
	await expect(
		fitWeb(
			[page('a'), page('b')],
			'test',
			{ documents: [], history: [] },
			local,
			new AbortController().signal,
			vi.fn(),
			vi.fn(),
			'no space'
		)
	).rejects.toThrow('no space');
});

it('separates local citation audits from related research even when a paper has DOIs', async () => {
	const f = request();
	f.question = '文献リストの中で，本文中で引用されていないものがあるか確認してください．';
	await researchWeb(f);
	f.question = '添付した原著を要約してください';
	await researchWeb(f);
	expect(f.ask).not.toHaveBeenCalled();
	expect(f.search).not.toHaveBeenCalled();
	f.question = 'この論文に関連する最新の研究を調べてください';
	await researchWeb(f);
	expect(f.ask).toHaveBeenCalledWith(['public reference'], 1, 'keywords');
	expect(f.search.mock.calls[0][0].urls).toEqual([]);
});

it('resolves directly supplied DOI and DOI URL without disclosing URLs, private references or question', async () => {
	const f = request();
	f.question =
		'10.9999/Paper.1, https://dx.doi.org/10.9999%2FPaper.2 と DOI:10.9999/PAPER.1 を要約';
	await researchWeb(f);
	expect(f.ask).toHaveBeenCalledWith(['10.9999/paper.1', '10.9999/paper.2'], 1, 'doi');
	expect(f.search.mock.calls[0][0]).toMatchObject({
		dois: ['10.9999/paper.1', '10.9999/paper.2'],
		queries: [],
		urls: []
	});
	expect(f.local.infer).not.toHaveBeenCalled();
});

it('reassembles wrapped DOI suffixes and preserves balanced parentheses', () => {
	expect(
		referenceDois('DOI:10.9999/sample-2025-\n  07038-5. (10.9999/x(y)).\n10.9999/foo.\nNext')
	).toEqual(['10.9999/sample-2025-07038-5', '10.9999/x(y)', '10.9999/foo']);
});

it('ignores identifiers embedded in unrelated links and resolver query strings in an attachment', () => {
	expect(
		referenceDois(
			'https://example.org/references?token=10.9999/private ' +
				'https://example.org/10.9999/hidden https://doi.org/10.9999/public?token=10.9999/other ' +
				'https://doi.org/10.9999/\nwrapped-\n123'
		)
	).toEqual(['10.9999/public', '10.9999/wrapped-123']);
});

describe('DOI consent and recovery', () => {
	const first = '10.9999/snow';
	const second = '10.9999/test07';
	const response = (sources: Source[], attempted: string[]): RoundResult => ({
		sources,
		attempted,
		expired: false,
		failed: false,
		visited: []
	});
	const article = (doi: string, access: Source['access'], lookup?: string): Source => ({
		...page('Details for ' + doi),
		access,
		doi,
		lookup
	});

	it('accepts a bare DOI without attachments, deduplicates across the URL field, and avoids all general queries', async () => {
		const f = request();
		f.input.documents = [];
		f.question = first + ' を要約';
		f.urls = ['https://doi.org/' + first];
		await researchWeb(f);
		expect(f.ask).toHaveBeenCalledWith([first], 1, 'doi');
		expect(f.search.mock.calls[0][0]).toMatchObject({ dois: [first], queries: [], urls: [] });
		expect(f.plan).not.toHaveBeenCalled();
		expect(f.local.infer).not.toHaveBeenCalled();
		f.urls = [];
		f.web.enabled = false;
		await researchWeb(f);
		expect(f.search).toHaveBeenCalledOnce();
	});

	it('preserves a manually entered DOI resolver URL as a direct URL when guided Web is unavailable', async () => {
		const f = request();
		f.urls = ['https://doi.org/' + first];
		f.web.enabled = false;
		await researchWeb(f);
		expect(f.search).toHaveBeenCalledOnce();
		expect(f.search.mock.calls[0][0]).toMatchObject({ urls: f.urls, queries: [] });
		expect(f.search.mock.calls[0][0]).not.toHaveProperty('dois');
		expect(f.local.infer).not.toHaveBeenCalled();
	});

	it('cannot start a search on a refusal, help request or local rewrite even with thread permission', async () => {
		for (const question of [
			'Web検索せずに DOI ' + first + ' を説明',
			'DOIとは何ですか？',
			'以下を翻訳して。' + first
		]) {
			const f = request();
			f.input.documents = [];
			f.question = question;
			await researchWeb(f);
			expect(f.ask).not.toHaveBeenCalled();
			expect(f.search).not.toHaveBeenCalled();
			expect(f.plan).not.toHaveBeenCalled();
		}
	});

	it('does not turn an unrelated URL containing a DOI into a second request', async () => {
		const f = request();
		f.question = 'https://example.org/article/10.9999/other を要約してください';
		await researchWeb(f);
		expect(f.ask).toHaveBeenCalledWith(['https://example.org/article/10.9999/other'], 1, 'urls');
		expect(f.search).toHaveBeenCalledOnce();
	});

	it('reads a referenced page before offering DOI candidates and never follows embedded arbitrary links', async () => {
		const f = request();
		f.input.documents = [];
		f.question = 'https://example.org/page の原著を読んで要点をまとめて';
		f.search.mockResolvedValueOnce(response([page(sample)], []));
		await researchWeb(f);
		expect(f.ask.mock.calls).toEqual([
			[['https://example.org/page'], 1, 'urls'],
			[[first, second], 2, 'doi']
		]);
		expect(f.search.mock.calls[1][0]).toMatchObject({
			dois: [first, second],
			queries: [],
			urls: []
		});
		expect(JSON.stringify(f.search.mock.calls)).not.toMatch(/hidden|Nonpublic/);
	});

	it('accepts only chosen identifiers for requests limited to a subset, and can skip a batch', async () => {
		const f = request();
		f.question = '参考文献のうち、VRに関する研究を取得してください';
		f.ask.mockResolvedValueOnce([1]);
		await researchWeb(f);
		expect(f.ask).toHaveBeenCalledWith([first, second], 1, 'doi', true);
		expect(f.search.mock.calls[0][0].dois).toEqual([second]);
		const g = request();
		g.limits.queries = 1;
		g.ask.mockResolvedValueOnce([]).mockResolvedValueOnce([0]);
		await researchWeb(g);
		expect(g.search).toHaveBeenCalledOnce();
		expect(g.search.mock.calls[0][0].dois).toEqual([second]);
	});

	it('offers only incomplete results for extra title search and replaces the source without reordering', async () => {
		const f = request();
		const lookup = 'Public study Sample 2025';
		f.search
			.mockResolvedValueOnce(
				response(
					[article(first, 'abstract', lookup), article(second, 'fulltext', 'already complete')],
					[first, second]
				)
			)
			.mockResolvedValueOnce(response([article(first, 'manuscript')], [lookup]));
		const result = await researchWeb(f);
		expect(f.ask).toHaveBeenNthCalledWith(2, [lookup], 2, 'doiLookup');
		expect(f.search.mock.calls[1][0]).toMatchObject({ dois: [first], queries: [lookup], urls: [] });
		expect(f.search).toHaveBeenCalledTimes(2);
		expect(result.sources.map((s) => [s.doi, s.access])).toEqual([
			[first, 'manuscript'],
			[second, 'fulltext']
		]);
		expect(result.sources.every((s) => !('lookup' in s))).toBe(true);
	});

	it('binds approved titles to their own DOI and never replaces an abstract with a weaker result', async () => {
		const f = request();
		f.ask.mockResolvedValueOnce([0, 1]).mockResolvedValueOnce([1]);
		f.search
			.mockResolvedValueOnce(
				response(
					[article(first, 'metadata', 'Title 1'), article(second, 'abstract', 'Title 2')],
					[first, second]
				)
			)
			.mockResolvedValueOnce(response([article(second, 'metadata')], ['Title 2']));
		const result = await researchWeb(f);
		expect(f.search.mock.calls[1][0]).toMatchObject({ dois: [second], queries: ['Title 2'] });
		expect(result.sources[1]).toMatchObject({ doi: second, access: 'abstract' });
		expect(result.sources.every((s) => !('lookup' in s))).toBe(true);
	});

	it('never sends unapproved public metadata even with thread permission and keeps available evidence', async () => {
		const f = request();
		f.ask.mockResolvedValueOnce([0]).mockResolvedValueOnce('cancel');
		f.search.mockResolvedValueOnce(
			response([article(first, 'abstract', 'Another public study')], [first])
		);
		const result = await researchWeb(f);
		expect(result).toMatchObject({
			declined: true,
			queries: [first],
			sources: [{ doi: first, access: 'abstract' }]
		});
		expect(f.search).toHaveBeenCalledOnce();
		expect(JSON.stringify(result)).not.toContain('Another public study');
	});

	it('applies shared query and time budgets to DOI retries', async () => {
		const f = request();
		f.limits.totalQueries = 2;
		f.search.mockResolvedValueOnce(
			response([article(first, 'abstract', 'Title'), article(second, 'fulltext')], [first, second])
		);
		const result = await researchWeb(f);
		expect(result.incomplete).toBe(true);
		expect(f.search).toHaveBeenCalledOnce();
		expect(f.ask).toHaveBeenCalledOnce();
	});
});
