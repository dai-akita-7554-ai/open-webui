import type { Limits } from './limits';
import { within } from './operations';
import { excerpts, proposal, queriesFromReply, type Source, type WebState } from './web';

export type RoundRequest = {
	queries: string[];
	urls: string[];
	visited: string[];
	remaining_ms: number;
};
export type RoundResult = {
	sources: Source[];
	visited: string[];
	attempted: string[];
	expired: boolean;
	failed: boolean;
};
type Research = {
	question: string;
	urls: string[];
	web: WebState;
	limits: Limits;
	signal: AbortSignal;
	plan: (prompt: string) => Promise<string>;
	ask: (terms: string[], round: number) => Promise<'once' | 'thread' | 'cancel'>;
	remember: () => void;
	search: (request: RoundRequest, signal: AbortSignal) => Promise<RoundResult>;
	progress: (stage: 'planning' | 'reviewing' | 'searching', round: number, count: number) => void;
	warn: (key: string) => void;
	message: (key: string) => string;
};

function address(value: string) {
	try {
		const url = new URL(value);
		url.hash = '';
		return url.href;
	} catch {
		return value;
	}
}

// Keep the planner separate from the answer context, including prior messages and local evidence.
export async function researchWeb(options: Research) {
	const { question, urls, web, limits, signal, progress, warn, message } = options;
	const queries: string[] = [];
	const sources: Source[] = [];
	const visited = new Set<string>();
	const included = new Set<string>();
	let remaining = limits.webTotal * 1000;
	let latest: Source[] = [];
	let remember = web.remember;
	for (let round = 1; round <= limits.webRounds && remaining >= 1; round++) {
		signal.throwIfAborted();
		const direct = round === 1 ? urls : [];
		const left = limits.totalQueries ? limits.totalQueries - queries.length : Infinity;
		if (left <= 0) break;
		const cap = Math.min(limits.queries || Infinity, left);
		let terms: string[] = [];
		if (web.enabled) {
			progress(round === 1 ? 'planning' : 'reviewing', round, sources.length);
			try {
				const prompt = proposal(question, Number.isFinite(cap) ? cap : 0, queries, sources, latest);
				const reply = await options.plan(prompt);
				signal.throwIfAborted();
				terms = queriesFromReply(reply, cap, queries);
			} catch {
				signal.throwIfAborted();
				if (!sources.length) throw Error(message('badPlan'));
				warn('webPartial');
				break;
			}
			if (terms.length && !remember) {
				const decision = await options.ask(terms, round);
				signal.throwIfAborted();
				if (decision === 'cancel') break;
				if (decision === 'thread') {
					remember = true;
					options.remember();
				}
			}
		}
		if (!terms.length && !direct.length) break;
		progress('searching', round, sources.length);
		const request = {
			queries: terms,
			urls: direct,
			visited: [...visited],
			remaining_ms: Math.floor(remaining)
		};
		// Only charge network work. Allow the server to deliver partial results at its deadline.
		const started = performance.now();
		let result: RoundResult;
		try {
			result = await within(remaining / 1000 + 5, signal, (s) => options.search(request, s));
		} catch (e) {
			signal.throwIfAborted();
			if (!sources.length && !(e instanceof DOMException && e.name === 'TimeoutError')) throw e;
			warn('webPartial');
			break;
		}
		signal.throwIfAborted();
		remaining -= performance.now() - started;
		queries.push(...result.attempted);
		for (const url of result.visited) visited.add(url);
		const before = sources.length;
		for (const source of result.sources) {
			if (!source.url || !source.text.trim()) continue;
			const key = address(source.url);
			visited.add(key);
			if (included.has(key)) continue;
			included.add(key);
			// Bound stored excerpts even for large HTML and PDF downloads.
			const text = excerpts(source.text, question, 12000);
			sources.push({
				...source,
				text,
				truncated: source.truncated || text.length < source.text.length
			});
		}
		if (result.expired || remaining < 1) {
			warn('webPartial');
			break;
		}
		if (result.failed || result.sources.some((s) => s.failed)) warn('pageFailed');
		if (sources.length === before) {
			if (!sources.length) throw Error(message(direct.length ? 'pageFailed' : 'noWebResults'));
			break;
		}
		if (!web.enabled || !terms.length) break;
		latest = sources.slice(before);
	}
	return { queries, sources };
}
