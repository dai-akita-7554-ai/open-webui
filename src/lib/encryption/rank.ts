import { encode, decode } from './vault';
export const BATCH = 16;
export type Passage = { page: number; text: string };
export type Vector = { v: string; terms: string[] };
export function split(text: string, page = 1): Passage[] {
	const chunks: Passage[] = [];
	const clean = text.trim();
	let start = 0;
	while (start < clean.length) {
		let end = Math.min(start + 1200, clean.length);
		if (end < clean.length && /[\uDC00-\uDFFF]/.test(clean[end])) end--;
		const piece = clean.slice(start, end).trim();
		if (piece) chunks.push({ text: piece, page });
		if (end === clean.length) break;
		start = end - 120;
		if (/[\uDC00-\uDFFF]/.test(clean[start])) start--;
	}
	return chunks;
}

// Quantize each vector independently; scaling cancels in cosine similarity.
export function quantize(vector: number[]) {
	const size = vector.reduce((n, v) => Math.max(n, Math.abs(v)), 0);
	if (!Number.isFinite(size) || !size) throw Error('Empty embedding');
	return encode(Uint8Array.from(vector, (v) => 128 + Math.round((v / size) * 127)));
}
export function keywords(text: string) {
	const words =
		text
			.toLowerCase()
			.normalize('NFKC')
			.match(/[a-z0-9_]+|[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}]+/gu) ?? [];
	const tokens = new Set<string>();
	for (const word of words) {
		if (/^[a-z0-9_]+$/.test(word) || word.length <= 2) tokens.add(word);
		else for (let i = 0; i + 1 < word.length; i++) tokens.add(word.slice(i, i + 2));
	}
	return [...tokens];
}
export function similarity(query: number[], words: string[], row: Vector) {
	const v = decode(row.v);
	if (v.length !== query.length)
		throw Error('Embedding dimensions changed. Re-index this document.');
	let dot = 0,
		x = 0,
		y = 0;
	for (let i = 0; i < v.length; i++) {
		const n = v[i] - 128;
		x += n * n;
		y += query[i] * query[i];
		dot += n * query[i];
	}
	const semantic = dot / (Math.sqrt(x * y) || 1);
	const tokens = new Set(row.terms);
	const lexical = words.filter((w) => tokens.has(w)).length / Math.max(1, words.length);
	return 0.75 * semantic + 0.25 * lexical;
}
