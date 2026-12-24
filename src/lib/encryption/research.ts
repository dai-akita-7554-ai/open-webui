import {
	citationTask,
	documentPrompt,
	doiUrl,
	explicitDois,
	localTask,
	publicTerms,
	referenceDois,
	referenceUrls,
	type LocalResearch,
	type ResearchInput
} from './documentResearch';
import { offlineIntent } from './webAdvice';
import { fitWeb } from './webBudget';
export type { ResearchInput };
export type Approval = 'keywords' | 'urls' | 'doi' | 'doiLookup';
export type Decision = 'once' | 'thread' | 'cancel' | number[];
import type { Limits } from './limits';
import { within } from './operations';
import { proposal, queriesFromReply, type Source, type WebState } from './web';

export type RoundRequest = {
	queries: string[];
	urls: string[];
	dois?: string[];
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
		material?: Approval,
		selectSubset?: boolean
	) => Promise<Decision>;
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

// A second, explicitly approved title search can upgrade a previous source
// without changing its citation number or replacing an abstract with a failure.
function betterEvidence(next: Source, prior: Source) {
	const quality = (s: Source) =>
		['unavailable', 'metadata', 'abstract', 'manuscript', 'fulltext'].indexOf(
			s.access ?? 'unavailable'
		);
	return (
		quality(next) > quality(prior) ||
		(quality(next) === quality(prior) && next.text.length > prior.text.length)
	);
}

// Document-derived terms require fresh approval even when public queries
// have thread permission. No stored history, esa or knowledge goes to a planner.
export async function researchWeb(options: Research) {
	const { question, urls, web, limits, signal, progress, warn, message } = options;
	const queries: string[] = [];
	const sources: Source[] = [];
	signal.throwIfAborted();
	if (offlineIntent(question)) return { queries, sources, declined: false, incomplete: false };
	const visited = new Set<string>();
	const included = new Set<string>();
	let remaining = limits.webTotal * 1000;
	let latest: Source[] = [];
	let remember = web.remember;
	const { input = { documents: [], history: [] }, local } = options;
	const requested = web.enabled
		? referenceUrls(question, message('invalidUrls') + ' ' + limits.pages)
		: [];
	const supplied = [...new Set([...urls, ...requested])];
	if (supplied.some((url) => !referenceUrls(url).length))
		throw Error(message('invalidUrls') + ' ' + limits.pages);
	// Without guided search, keep the vault's direct URL field as a URL-only
	// request. Refusing the offer clears this field from the request altogether.
	const targets = web.enabled ? supplied.filter((url) => !doiUrl(url)) : supplied;
	if (targets.length > limits.pages) throw Error(message('invalidUrls') + ' ' + limits.pages);
	const explicit = web.enabled
		? [...new Set([...explicitDois(question), ...urls.flatMap((url) => doiUrl(url) ?? [])])]
		: [];
	const material =
		web.enabled && !!(input.documents.length || supplied.length || input.images || explicit.length);
	if ((input.documents.length || explicit.length) && web.enabled && !local)
		throw Error(message('badPlan'));
	// Naming a paper directly does not imply a request for every paper it cites.
	const bibliographic = material && !explicit.length && citationTask(question);
	const readOnly = material && !explicit.length && !bibliographic && localTask(question);
	let ids = bibliographic
		? [...new Set(input.documents.flatMap((d) => referenceDois(d.text)))]
		: explicit;
	const selectSubset =
		bibliographic &&
		/のうち|の中(?:の|から|で)|だけ|のみ|に関する|に関連|[（(\[]\d+[）)\]]|(?:文献|引用|reference)\s*\d+|\bonly\b/i.test(
			question
		);
	const titles = new Map<string, string>();
	const positions = new Map<string, number>();
	if (input.documents.some((d) => d.truncated)) warn('webInputPartial');
	let lookup = ids.length > 0;

	let incomplete = false;
	let searchFailed = false;
	let declined = false;
	for (let round = 1; round <= limits.webRounds && remaining >= 1; round++) {
		signal.throwIfAborted();
		const direct = round === 1 ? targets : [];
		const left = limits.totalQueries ? limits.totalQueries - queries.length : Infinity;
		if (left <= 0) break;
		const cap = Math.min(limits.queries || Infinity, left);
		let terms: string[] = [];
		let dois: string[] = [];
		let approval: Approval | undefined;
		if (material && direct.length && local) {
			approval = 'urls';
		} else if (web.enabled && !readOnly) {
			progress(round === 1 ? 'planning' : 'reviewing', round, sources.length);
			try {
				if (material && local) {
					if (lookup) {
						const batch = Math.min(cap, Math.ceil(limits.pages / 2));
						if (ids.length) {
							terms = dois = ids.splice(0, batch);
							approval = 'doi';
						} else if (titles.size) {
							dois = [...titles.keys()].slice(0, batch);
							terms = dois.map((id) => titles.get(id)!);
							for (const id of dois) titles.delete(id);
							approval = 'doiLookup';
						} else break;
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
			const decision =
				approval === 'doi' && selectSubset
					? await options.ask(terms, round, approval, true)
					: approval
						? await options.ask(approval === 'urls' ? direct : terms, round, approval)
						: await options.ask(terms, round);
			signal.throwIfAborted();
			if (Array.isArray(decision) && dois.length) {
				// Only indices into the originally presented, immutable list are allowed.
				const selected = new Set(decision);
				dois = dois.filter((_, i) => selected.has(i));
				terms = terms.filter((_, i) => selected.has(i));
				if (!dois.length) {
					if (ids.length || titles.size) continue;
					declined = sources.length === 0;
					break;
				}
			} else if (
				decision === 'cancel' ||
				Array.isArray(decision) ||
				(approval && decision !== 'once')
			) {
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
			queries: approval === 'doi' ? [] : terms,
			...(dois.length ? { dois } : {}),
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
		for (const { lookup: title, ...source } of result.sources) {
			if (!source.url || (!source.text.trim() && !source.failed)) continue;
			const id = source.doi;
			if (dois.length && (!id || !dois.includes(id))) continue;
			if (
				id &&
				approval === 'doi' &&
				title &&
				source.access !== 'fulltext' &&
				source.access !== 'manuscript'
			)
				titles.set(id, title);
			const key = address(source.url);
			visited.add(key);
			if (id && positions.has(id)) {
				const index = positions.get(id)!;
				if (betterEvidence(source, sources[index])) sources[index] = source;
				continue;
			}
			if (!id && included.has(key)) continue;
			if (sources.length >= 300) {
				incomplete = true;
				break;
			}
			included.add(key);
			if (id) positions.set(id, sources.length);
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
		if (sources.length === before && !dois.length) {
			if (!sources.length) throw Error(message(direct.length ? 'pageFailed' : 'noWebResults'));
			break;
		}
		if (
			incomplete ||
			!web.enabled ||
			readOnly ||
			(!terms.length && approval !== 'urls') ||
			(lookup && !ids.length && !titles.size)
		)
			break;
		latest = sources.slice(before);
	}
	if (ids.length || titles.size || incomplete) warn('webPartial');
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
			!!titles.size ||
			(material && input.documents.some((d) => d.truncated))
	};
}
