import { afterEach, expect, it, vi } from 'vitest';
import type { Limits } from './limits';
import { researchWeb, type RoundRequest } from './research';
import { proposal, sourceContext } from './web';

afterEach(() => {
	vi.restoreAllMocks();
});

function fixture() {
	let turn = 0;
	const controller = new AbortController();
	const plan = vi.fn(async (_prompt: string) => JSON.stringify({ queries: ['query ' + ++turn] }));
	const ask = vi.fn(
		async (_terms: string[], _round: number): Promise<'once' | 'thread' | 'cancel'> => 'once'
	);
	const search = vi.fn(async (request: RoundRequest) => ({
		attempted: request.queries,
		expired: false,
		failed: false,
		visited: ['https://example.org/redirect'],
		sources: [{ url: 'https://example.org/' + turn, title: 'Title', text: 'Evidence ' + turn }]
	}));
	return {
		controller,
		signal: controller.signal,
		question: 'Public request',
		web: { enabled: true, remember: false },
		limits: { webTotal: 300, webRounds: 10, queries: 0, totalQueries: 0 } as Limits,
		urls: [] as string[],
		plan,
		ask,
		search,
		remember: vi.fn(),
		progress: vi.fn(),
		warn: vi.fn(),
		message: (key: string) => key
	};
}

it('reviews actual results, asks each round and stops at ten including the first', async () => {
	const f = fixture();
	const result = await researchWeb(f);
	expect(result.queries).toHaveLength(10);
	expect(f.ask).toHaveBeenCalledTimes(10);
	expect(f.plan.mock.calls[1][0]).toContain('Evidence 1');
	expect(f.search.mock.calls[1][0].visited).toContain('https://example.org/redirect');
	expect(f.search.mock.calls[1][0].visited).toContain('https://example.org/1');
});

it('stops prompting immediately after thread consent, honors saved consent and stops on sufficient evidence', async () => {
	const f = fixture();
	f.ask.mockResolvedValueOnce('once').mockResolvedValueOnce('thread');
	await researchWeb(f);
	expect(f.ask).toHaveBeenCalledTimes(2);
	expect(f.remember).toHaveBeenCalledOnce();
	f.web.remember = true;
	f.plan.mockResolvedValueOnce('{"queries":["another"]}').mockResolvedValueOnce('{"queries":[]}');
	expect((await researchWeb(f)).queries).toEqual(['another']);
	expect(f.ask).toHaveBeenCalledTimes(2);
});

it('deduplicates before consent, enforces both optional caps and preserves only approved queries', async () => {
	const f = fixture();
	f.limits.queries = 2;
	f.limits.totalQueries = 3;
	f.plan
		.mockResolvedValueOnce('{"queries":["A","a","B","C"]}')
		.mockResolvedValueOnce('{"queries":["Ａ","C","D"]}');
	expect((await researchWeb(f)).queries).toEqual(['A', 'B', 'C']);
	expect(f.ask.mock.calls).toEqual([
		[['A', 'B'], 1],
		[['C'], 2]
	]);
	expect(f.plan).toHaveBeenCalledTimes(2);
});

it('allows more than twenty queries and stops if nothing new is proposed', async () => {
	const f = fixture();
	const terms = Array.from({ length: 42 }, (_, i) => 'term ' + i);
	f.plan.mockResolvedValue(JSON.stringify({ queries: terms }));
	expect((await researchWeb(f)).queries).toEqual(terms);
	expect(f.ask).toHaveBeenCalledOnce();
});

it('cancels just the unapproved round including manual URLs and keeps previous evidence', async () => {
	const f = fixture();
	f.urls = ['https://example.org/'];
	f.ask.mockResolvedValueOnce('cancel');
	expect((await researchWeb(f)).sources).toEqual([]);
	expect(f.search).not.toHaveBeenCalled();
	f.ask.mockResolvedValueOnce('once').mockResolvedValueOnce('cancel');
	expect((await researchWeb(f)).sources).toHaveLength(1);
	expect(f.search).toHaveBeenCalledOnce();
});

it('charges only web requests to one deadline and retains incomplete results', async () => {
	const f = fixture();
	let now = 0;
	vi.spyOn(performance, 'now').mockImplementation(() => now);
	f.ask.mockImplementation(async () => {
		now += 500000;
		return 'once' as const;
	});
	const search = f.search.getMockImplementation()!;
	f.search.mockImplementation(async (request) => {
		now += 160000;
		return search(request);
	});
	expect((await researchWeb(f)).sources).toHaveLength(2);
	expect(f.search.mock.calls.map(([r]) => r.remaining_ms)).toEqual([300000, 140000]);
	expect(f.warn).toHaveBeenCalledWith('webPartial');
});

it('does not search on abort and falls back on a broken follow-up plan', async () => {
	const f = fixture();
	f.ask.mockImplementation(async () => {
		f.controller.abort();
		return 'once' as const;
	});
	await expect(researchWeb(f)).rejects.toMatchObject({ name: 'AbortError' });
	expect(f.search).not.toHaveBeenCalled();
	const g = fixture();
	g.plan.mockResolvedValueOnce('{"queries":["a"]}').mockResolvedValueOnce('not a plan');
	expect((await researchWeb(g)).queries).toEqual(['a']);
	expect(g.warn).toHaveBeenCalledWith('webPartial');
});

it('isolates private sources and preserves original citation indices after ranking', () => {
	const sources = [
		{ url: '', title: 'Private', text: 'Private knowledge' },
		{ url: 'https://example.org/esa', title: 'Private', text: 'Private esa', esa: true },
		{ url: '', title: 'Private', text: 'Private file', attachmentId: 'file' },
		...Array.from({ length: 25 }, (_, i) => ({
			url: 'https://example.org/' + i,
			title: 'Public',
			text: i === 24 ? 'Relevant' : 'Other'
		}))
	];
	const prompt = proposal('relevant', 0, [], sources);
	expect(prompt).not.toContain('Private');
	expect(prompt).toContain('Relevant');
	const context = sourceContext(sources, 'relevant');
	expect(context).toContain('"number":28');
	expect(context).toContain('Private knowledge');
	expect(context).toContain('Private esa');
	expect(context).toContain('Private file');
});

it('keeps complete web papers above both old clipping thresholds when the model has room', async () => {
	const f = fixture();
	f.limits.webRounds = 1;
	const text = 'a'.repeat(30000) + ' END';
	f.search.mockImplementationOnce(async (r) => ({
		attempted: r.queries,
		expired: false,
		failed: false,
		visited: [],
		sources: [{ url: 'https://example.org/paper', title: 'Paper', text }]
	}));
	const { sources } = await researchWeb(f);
	expect(sources[0].text.length).toBe(text.length);
	expect(sourceContext(sources)).toContain(' END');
});
