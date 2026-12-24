import type { Entry } from '$lib/apis/vault';
import type { ChatMessage } from './history';
import { keywords } from './rank';
import type { Source } from './web';

// Only the caller's active branch is eligible. A removal belongs to the point where
// the user clicked ×, so revisiting another branch doesn't change that branch's files.
export function priorPdfs(
	previous: ChatMessage[],
	files: Entry[],
	inputs: Entry[],
	migratedFiles?: ChatMessage['files']
) {
	const available = new Map(files.map((entry) => [entry.id, entry]));
	const retained = migratedFiles && new Set(migratedFiles.map((f) => f.id ?? f.file?.id));
	const active = new Map<string, Entry>();
	for (const message of previous) {
		if (message.role === 'user' && !message.pythonMode && !message.localImage) {
			for (const ref of message.files ?? []) {
				const id = ref.id ?? ref.file?.id;
				if (!id || ref.automatic) continue;
				// A migrated normal chat can retain message references even after a
				// file was removed from chat controls. Vault turns record pythonMode.
				if (retained && message.pythonMode === undefined && !retained.has(id)) continue;
				const entry = available.get(id);
				if (
					entry &&
					(/\.pdf$/i.test(entry.label) ||
						message.research?.sources.some((s) => s.pdf && s.attachmentId === id))
				)
					active.set(entry.id, entry);
			}
		}
		for (const id of message.removedPdfs ?? []) active.delete(id);
	}
	for (const entry of inputs) active.delete(entry.id);
	return [...active.values()];
}

type Range = [page: number, start: number, end: number];
export type Paper = { source: Source; pages: string[] };
type Measurement = { context: number; tokens: number | null };
type Measure = (text: string) => Promise<Measurement>;
const encoder = new TextEncoder();

function render(pages: string[], ranges?: Range[]) {
	if (!ranges)
		return pages.map((page, i) => (page ? '[p.' + (i + 1) + '] ' + page : '')).join('\n');
	return ranges
		.map(([i, start, end]) => '[p.' + (i + 1) + '] ' + pages[i].slice(start, end))
		.join('\n');
}

// Count just the text, never image data URLs. Bound each call even for very large files.
export async function measureText(text: string, measure: Measure, stopAfter = Infinity) {
	let tokens = 0;
	let context = Infinity;
	for (let i = 0; i < text.length; ) {
		let end = Math.min(text.length, i + 1_048_576);
		if (end < text.length && /[\uDC00-\uDFFF]/.test(text[end])) end--;
		const part = text.slice(i, end);
		const result = await measure(part);
		context = Math.min(context, result.context);
		tokens += result.tokens ?? encoder.encode(part).length;
		if (tokens > Math.min(context, stopAfter)) break;
		i = end;
	}
	return { context, tokens };
}

// Keep high-scoring passages in document order. Reserve at most one token per
// UTF-8 byte including JSON escaping when the full document won't fit.
function excerpts(pages: string[], question: string, budget: number) {
	const terms = keywords(question).slice(0, 80);
	const citations = /文献|引用|bibliograph|references?|citat/i.test(question);
	const summary = /まとめ|要約|概要|概略|要点|summari[sz]|summary|overview/i.test(question);
	const width = Math.min(1200, Math.max(64, Math.floor(budget / 8)));
	const candidates: { range: Range; score: number }[] = [];
	for (const [i, page] of pages.entries()) {
		for (let start = 0; start < page.length; ) {
			let end = Math.min(page.length, start + width);
			if (end < page.length && /[\uDC00-\uDFFF]/.test(page[end])) end--;
			const text = page.slice(start, end);
			const words = new Set(keywords(text));
			let score = terms.filter((word) => words.has(word)).length;
			if (summary && /要旨|結論|\b(abstract|conclusions?)\b/i.test(text)) score += 4;
			if (citations) {
				if (/参考文献|引用文献|文献リスト|\b(references|bibliography)\b/i.test(text)) score += 8;
				if (/\[\d+[\d, –-]*\]/.test(text)) score++;
			}
			candidates.push({ range: [i, start, end], score });
			start = end;
		}
	}
	const ranges: Range[] = [];
	// On ties, sample across pages before taking more text from the first page.
	candidates.sort((a, b) => b.score - a.score || a.range[1] - b.range[1]);
	for (const { range } of candidates) {
		const size = encoder.encode(JSON.stringify(render(pages, [range]))).length;
		if (size <= budget) {
			ranges.push(range);
			budget -= size;
			if (budget < 16) break;
		}
	}
	return ranges.sort(([a, start], [b, other]) => a - b || start - other);
}

export async function fitPdfs(
	papers: Paper[],
	question: string,
	otherText: string[],
	imageCount: number,
	measure: Measure,
	replay: boolean,
	noRoom: string
) {
	const base = await measureText(otherText.join('\n'), measure);
	// Leave space for the system instructions, chat template, output and vision inputs.
	const reserve = Math.min(12288, Math.ceil(base.context * 0.375)) + 16 * otherText.length;
	let available = base.context - reserve - imageCount * 4096 - base.tokens;
	if (!(available > 0)) throw Error(noRoom);

	const sizes = [];
	for (const { source, pages } of papers) {
		const text = render(pages, replay ? source.pdf?.ranges : undefined);
		const { tokens, context } = await measureText(JSON.stringify(text), measure, available);
		if (context !== base.context) throw Error(noRoom);
		sizes.push({ source, pages, text, tokens });
	}
	// A large paper must not crowd out a smaller one. Split any remaining
	// capacity between the oversized papers without changing citation order.
	sizes.sort((a, b) => a.tokens - b.tokens);
	const texts = new Map<string, string>();
	for (const [index, { source, pages, text, tokens }] of sizes.entries()) {
		const share = Math.floor(available / (sizes.length - index));
		let selected = text;
		if (tokens > share) {
			if (replay) throw Error(noRoom);
			const ranges = excerpts(pages, question, share);
			if (!ranges.length) throw Error(noRoom);
			selected = render(pages, ranges);
			source.pdf = { partial: true, ranges };
			available -= share;
		} else {
			available -= tokens;
			if (!replay) source.pdf = { partial: pages.some((p) => !p) };
		}
		texts.set(source.attachmentId!, selected);
		if (!replay) {
			source.text = selected.slice(0, 1200);
			source.truncated = selected.length > 1200;
		}
	}
	return texts;
}
