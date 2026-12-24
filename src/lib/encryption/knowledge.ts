import { vaultRequest } from '$lib/apis/vault';
import { encryptField, decryptField, encode, decode, type Unlock } from './vault';
import { cached, discard } from './cache';
import { BATCH, keywords, quantize, similarity, split, type Passage, type Vector } from './rank';
import type { Limits } from './limits';
import { within } from './operations';
import type { Source } from './web';
import { extractContentFromFile } from '$lib/utils';
import workerUrl from 'pdfjs-dist/build/pdf.worker.mjs?url';

const BLOCK = 2_000_000;
type Manifest = {
	library: string;
	name: string;
	type: string;
	size: number;
	digest: string;
	uploaded: number;
	chunks: number;
	total: number;
	model: string;
	ready: boolean;
};
export type DocumentEntry = Manifest & { id: string; revision: number };
type Kind = 'block' | 'excerpt' | 'vectors';
type State = {
	session: Unlock;
	limits: Limits;
	signal: AbortSignal;
	progress: (value: string) => void;
};
type Piece = { kind: Kind; position: number; ciphertext: string };

const piece = (id: string, kind: Kind, n: number) => ({
	id: id + '.' + String(n).padStart(6, '0'),
	kind
});
export async function listDocuments(session: Unlock) {
	const rows = await vaultRequest<{ id: string; revision: number; payload: string }[]>('documents');
	return Promise.all(
		rows.map(
			async ({ id, revision, payload }): Promise<DocumentEntry> => ({
				...(await decryptField(session, { kind: 'doc', id }, revision, 'payload', payload)),
				id,
				revision
			})
		)
	);
}

async function save(state: State, doc: DocumentEntry, parts: Piece[]) {
	const { session, signal } = state;
	const { id, revision, ...meta } = doc;
	const manifest = await encryptField(session, { id, kind: 'doc' }, revision + 1, 'payload', meta);
	const result = await vaultRequest<{ revision: number }>(
		'documents/' + id,
		'PUT',
		{ proof: session.proof, revision, manifest, parts },
		signal
	);
	doc.revision = result.revision;
}

async function seal(
	session: Unlock,
	id: string,
	kind: Kind,
	position: number,
	value: unknown
): Promise<Piece> {
	const ciphertext = await encryptField(session, piece(id, kind, position), 1, 'payload', value);
	return { kind, position, ciphertext };
}
async function read<T>(
	state: State,
	id: string,
	kind: Kind,
	first: number,
	count = 1
): Promise<T[]> {
	const packets = await vaultRequest<string[]>(
		'documents/' + id + '/' + kind + '?first=' + first + '&count=' + count,
		'GET',
		undefined,
		state.signal
	);
	if (packets.length !== count) throw Error('Incomplete document');
	return Promise.all(
		packets.map((packet, i) =>
			decryptField(state.session, piece(id, kind, first + i), 1, 'payload', packet)
		)
	);
}
async function digest(file: File) {
	return encode(new Uint8Array(await crypto.subtle.digest('SHA-256', await file.arrayBuffer())));
}
export async function original(state: State, doc: DocumentEntry) {
	if (doc.uploaded !== doc.size) throw Error('Reselect the original file to resume uploading.');
	const pieces: BlobPart[] = [];
	for (let n = 0; n * BLOCK < doc.size; n++) {
		const [part] = await read<string>(state, doc.id, 'block', n);
		pieces.push(decode(part));
	}
	const file = new File(pieces, doc.name, { type: doc.type });
	if ((await digest(file)) !== doc.digest) throw Error('File verification failed');
	return file;
}

export async function extract(file: File, signal: AbortSignal): Promise<Passage[]> {
	if (/\.(?:xlsx?|ods)$/i.test(file.name)) {
		const [data, sheet] = await Promise.all([file.arrayBuffer(), import('xlsx')]);
		signal.throwIfAborted();
		const workbook = sheet.read(data, { type: 'array' });
		return workbook.SheetNames.flatMap((name, index) => {
			signal.throwIfAborted();
			const text = sheet.utils.sheet_to_csv(workbook.Sheets[name], { FS: '\t' });
			return split(text, index + 1).map((part) => ({
				...part,
				text: '[' + name + ']\n' + part.text
			}));
		});
	}
	if (file.type !== 'application/pdf' && !/\.pdf$/i.test(file.name)) {
		const text = await extractContentFromFile(file);
		if (typeof text !== 'string' || text.includes('\u0000')) throw Error('Unsupported document');
		return split(text);
	}
	return (await extractPdfPages(file, signal)).flatMap((text, i) => split(text, i + 1));
}

// Keep page boundaries and empty pages. Indexing chunks overlap and cannot reconstruct a PDF.
export async function extractPdfPages(file: File, signal: AbortSignal): Promise<string[]> {
	const pdf = await import('pdfjs-dist');
	pdf.GlobalWorkerOptions.workerSrc = workerUrl;
	const job = pdf.getDocument({ data: await file.arrayBuffer(), isEvalSupported: false });
	const cancel = () => {
		void job.destroy();
	};
	signal.addEventListener('abort', cancel, { once: true });
	try {
		signal.throwIfAborted();
		const doc = await job.promise;
		const pages: string[] = [];
		for (let i = 1; i <= doc.numPages; i++) {
			signal.throwIfAborted();
			const page = await doc.getPage(i);
			const content = await page.getTextContent();
			pages.push(
				content.items
					.map((item) => ('str' in item ? item.str : ''))
					.join(' ')
					.trim()
			);
			page.cleanup();
		}
		return pages;
	} finally {
		signal.removeEventListener('abort', cancel);
		await job.destroy();
	}
}

async function embed(state: State, texts: string[], query = false) {
	return within(state.limits.embedSeconds, state.signal, (signal) =>
		vaultRequest<{ model: string; vectors: number[][] }>(
			'embed',
			'POST',
			{ texts, query, proof: state.session.proof },
			signal
		)
	);
}

export async function register(
	state: State,
	library: string,
	existing: DocumentEntry[],
	file: File
) {
	const { signal, limits, session, progress } = state;
	if (file.size > limits.documentMB * 1e6 || !file.size) throw Error('Document size limit');
	const fingerprint = await digest(file);
	let found = existing.find((d) => d.library === library && d.digest === fingerprint);
	if (found?.ready) return;
	const doc: DocumentEntry = found
		? { ...found }
		: {
				id: crypto.randomUUID(),
				revision: 0,
				name: file.name,
				type: file.type,
				size: file.size,
				digest: fingerprint,
				library,
				uploaded: 0,
				chunks: 0,
				total: 0,
				model: '',
				ready: false
			};
	for (let offset = doc.uploaded; offset < file.size; offset += BLOCK) {
		signal.throwIfAborted();
		const block = encode(new Uint8Array(await file.slice(offset, offset + BLOCK).arrayBuffer()));
		doc.uploaded = Math.min(file.size, offset + BLOCK);
		await save(state, doc, [await seal(session, doc.id, 'block', offset / BLOCK, block)]);
		progress(file.name + ' · ' + Math.floor((100 * doc.uploaded) / file.size) + '%');
	}
	const chunks = await within(limits.extractSeconds, signal, (s) => extract(file, s));
	if (!chunks.length) throw Error('No extractable text');
	if (doc.total && doc.total !== chunks.length)
		throw Error('Extraction changed. Register the document again.');
	doc.total = chunks.length;
	for (let i = doc.chunks; i < chunks.length; i += BATCH) {
		signal.throwIfAborted();
		progress(file.name + ' · ' + i + ' / ' + chunks.length);
		const batch = chunks.slice(i, i + BATCH);
		const data = await embed(
			state,
			batch.map((v) => v.text)
		);
		if (doc.model && doc.model !== data.model) throw Error('Embedding model changed');
		doc.model = data.model;
		const vectors = batch.map((v, n) => ({
			terms: keywords(v.text),
			v: quantize(data.vectors[n])
		}));
		const parts = await Promise.all(
			batch.map((v, n) => seal(session, doc.id, 'excerpt', i + n, v))
		);
		parts.push(await seal(session, doc.id, 'vectors', i / BATCH, vectors));
		doc.chunks = i + batch.length;
		doc.ready = doc.chunks === doc.total;
		await save(state, doc, parts);
	}
}

function indexPage(id: string, first: number) {
	return { ...piece(id, 'vectors', first), revision: 1 };
}
export async function removeDocument(session: Unlock, doc: DocumentEntry) {
	await vaultRequest('documents/' + doc.id, 'DELETE', {
		revision: doc.revision,
		proof: session.proof
	});
	for (let i = 0; i * BATCH < doc.chunks; i += 32) await discard(session, indexPage(doc.id, i));
}

type Match = { doc: DocumentEntry; position: number; score: number };
export async function retrieve(
	state: State,
	docs: DocumentEntry[],
	question: string
): Promise<Source[]> {
	if (!docs.length) return [];
	const { signal, progress, session, limits } = state;
	const query = question.trim().slice(0, 4000);
	const {
		model,
		vectors: [vector]
	} = await embed(state, [query], true);
	const words = keywords(query).slice(0, 100);
	let best: Match[] = [];
	let n = 0;
	for (const doc of docs) {
		if (!doc.ready || doc.model !== model)
			throw Error('Register the document with the current embedding model.');
		progress(doc.library + ' · ' + ++n + ' / ' + docs.length);
		const count = Math.ceil(doc.total / BATCH);
		for (let first = 0; first < count; first += 32) {
			signal.throwIfAborted();
			const pages = await cached(
				session,
				indexPage(doc.id, first),
				() => read<Vector[]>(state, doc.id, 'vectors', first, Math.min(32, count - first)),
				signal
			);
			for (const [index, batch] of pages.entries()) {
				for (const [j, row] of batch.entries()) {
					const score = similarity(vector, words, row);
					best.push({ doc, position: (first + index) * BATCH + j, score });
				}
			}
			best = best.sort((a, b) => b.score - a.score).slice(0, limits.topK);
		}
	}
	return Promise.all(
		best.map(async ({ doc, position }) => {
			const [passage] = await read<Passage>(state, doc.id, 'excerpt', position);
			return {
				url: '',
				title: doc.library + ' / ' + doc.name + ' · p.' + passage.page,
				text: passage.text
			};
		})
	);
}

// One-off long attachments are ranked in memory. Only chosen library items are indexed persistently.
export async function selectAttachment(
	pages: Passage[],
	name: string,
	question: string,
	k: number
): Promise<Source[]> {
	const wanted = keywords(question).slice(0, 80);
	const ranked = pages.map((p) => {
		const tokens = new Set(keywords(p.text));
		return { ...p, score: wanted.filter((w) => tokens.has(w)).length };
	});
	return ranked
		.sort((a, b) => b.score - a.score)
		.slice(0, k)
		.map((p) => ({ url: '', title: name + ' · p.' + p.page, text: p.text }));
}
