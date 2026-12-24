import {
	citationTask,
	documentPrompt,
	localTask,
	publicTerms,
	referenceDois,
	referenceUrls,
	type LocalResearch,
	type ResearchInput
} from './documentResearch';
import { fitWeb } from './webBudget';
export type { ResearchInput };
export type Approval = 'keywords' | 'urls' | 'doi';
import type { Limits } from './limits';
import { within } from './operations';
import { proposal, queriesFromReply, type Source, type WebState } from './web';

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
	input?: ResearchInput;
	local?: LocalResearch;
	plan: (prompt: string) => Promise<string>;
	ask: (
		terms: string[],
		round: number,
		material?: Approval
	) => Promise<'once' | 'thread' | 'cancel'>;
	remember: () => void;
	search: (request: RoundRequest, signal: AbortSignal) => Promise<RoundResult>;
	progress: (stage: string, round: number, count: number, part?: number, parts?: number) => void;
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

// Document-derived terms require fresh approval even when public queries
// have thread permission. No stored history, esa or knowledge goes to a planner.
export async function researchWeb(options: Research) {
	const { question, urls, web, limits, signal, progress, warn, message } = options;
	const queries: string[] = [];
	const sources: Source[] = [];
	const visited = new Set<string>();
	const included = new Set<string>();
	let remaining = limits.webTotal * 1000;
	let latest: Source[] = [];
	let remember = web.remember;
	const { input = { documents: [], history: [] }, local } = options;
	const requested = web.enabled
		? referenceUrls(question, message('invalidUrls') + ' ' + limits.pages)
		: [];
	const targets = [...new Set([...urls, ...requested])];
	if (targets.some((url) => !referenceUrls(url).length) || targets.length > limits.pages)
		throw Error(message('invalidUrls') + ' ' + limits.pages);
	const material = web.enabled && !!(input.documents.length || targets.length || input.images);
	if (input.documents.length && web.enabled && !local) throw Error(message('badPlan'));
	const readOnly = material && localTask(question);
	const bibliographic = material && !readOnly && citationTask(question);
	let ids = bibliographic
		? [...new Set(input.documents.flatMap((d) => referenceDois(d.text)))]
		: [];
	if (input.documents.some((d) => d.truncated)) warn('webInputPartial');
	let lookup = ids.length > 0;

	let incomplete = false;
	let searchFailed = false;
	let declined = false;
	for (let round = 1; round <= limits.webRounds && remaining >= 1; round++) {
		signal.throwIfAborted();
		let direct = round === 1 ? targets : [];
		const left = limits.totalQueries ? limits.totalQueries - queries.length : Infinity;
		if (left <= 0) break;
		const cap = Math.min(limits.queries || Infinity, left);
		let terms: string[] = [];
		let approval: Approval | undefined;
		if (material && direct.length && local) {
			approval = 'urls';
		} else if (web.enabled && !readOnly) {
			progress(round === 1 ? 'planning' : 'reviewing', round, sources.length);
			try {
				if (material && local) {
					if (lookup) {
						if (!ids.length) break;
						terms = ids.splice(0, Math.min(cap, Math.ceil(limits.pages / 2)));
						// Leave page slots for accessible full texts beyond the DOI landing pages.
						direct = terms.map((id) => 'https://doi.org/' + id);
						approval = 'doi';
					} else {
						approval = 'keywords';
						const { context } = await local.measure(question);
						const prompt = documentPrompt(
							question,
							input.documents,
							sources,
							queries,
							Math.min(12, cap),
							Math.floor(context / 3)
						);
						const reply = await local.infer('plan', prompt);
						terms = publicTerms(reply, input.documents, queries).slice(0, Math.min(12, cap));
					}
				} else {
					const prompt = proposal(
						question,
						Number.isFinite(cap) ? cap : 0,
						queries,
						sources,
						latest
					);
					const reply = await options.plan(prompt);
					terms = queriesFromReply(reply, cap, queries);
				}
				signal.throwIfAborted();
			} catch {
				signal.throwIfAborted();
				if (!sources.length) throw Error(message('badPlan'));
				incomplete = true;
				break;
			}
		}
		if (approval === 'urls' || (terms.length && (!remember || approval))) {
			const decision = approval
				? await options.ask(approval === 'urls' ? direct : terms, round, approval)
				: await options.ask(terms, round);
			signal.throwIfAborted();
			if (decision === 'cancel' || (approval && decision !== 'once')) {
				declined = true;
				break;
			}
			if (decision === 'thread') {
				remember = true;
				options.remember();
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
			incomplete = true;
			break;
		}
		signal.throwIfAborted();
		remaining -= performance.now() - started;
		queries.push(...result.attempted);
		for (const url of result.visited) visited.add(url);
		const before = sources.length;
		for (const source of result.sources) {
			if (!source.url || (!source.text.trim() && !source.failed)) continue;
			const key = address(source.url);
			visited.add(key);
			if (included.has(key)) continue;
			if (sources.length >= 300) {
				incomplete = true;
				break;
			}
			included.add(key);
			sources.push({
				...source,
				coverage: !source.text.trim()
					? 'unavailable'
					: source.failed || source.snippet || source.truncated
						? 'partial'
						: 'full'
			});
		}
		if (approval === 'urls') {
			if (bibliographic) {
				ids = [...new Set([...ids, ...sources.flatMap((s) => referenceDois(s.text))])];
				lookup = ids.length > 0;
			}
		}
		if (result.expired || remaining < 1) {
			incomplete = true;
			break;
		}
		if (result.failed) searchFailed = true;
		if (result.failed || result.sources.some((s) => s.failed)) warn('pageFailed');
		if (sources.length === before) {
			if (!sources.length) throw Error(message(direct.length ? 'pageFailed' : 'noWebResults'));
			break;
		}
		if (
			incomplete ||
			!web.enabled ||
			readOnly ||
			(!terms.length && approval !== 'urls') ||
			(lookup && !ids.length)
		)
			break;
		latest = sources.slice(before);
	}
	if (ids.length || incomplete) warn('webPartial');
	signal.throwIfAborted();
	const prepared = local
		? await fitWeb(sources, question, input, local, signal, progress, warn, message('webNoRoom'))
		: sources;
	return {
		queries,
		sources: prepared,
		declined,
		incomplete:
			incomplete ||
			searchFailed ||
			!!ids.length ||
			(material && input.documents.some((d) => d.truncated))
	};
}
