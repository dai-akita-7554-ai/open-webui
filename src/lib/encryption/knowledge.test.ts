import { it, expect, vi } from 'vitest';
import { prepareKeys } from './vault';
import { vaultRequest } from '../apis/vault';
import type { Limits } from './limits';
import { listDocuments, register, retrieve, original, extract } from './knowledge';
vi.mock('$lib/utils', () => ({ extractContentFromFile: (file: File) => file.text() }));
vi.mock('$lib/apis/vault', () => ({ vaultRequest: vi.fn() }));

it('resumes an encrypted document without repeating batches, and only opens selected excerpts', async () => {
	const { session } = await prepareKeys('test', 'a synthetic passphrase');
	const signal = new AbortController().signal;
	const limits = {
		topK: 1,
		indexSeconds: 60,
		extractSeconds: 60,
		embedSeconds: 60,
		documentMB: 1
	} as Limits;
	const state = { session, limits, signal, progress: vi.fn() };
	const file = new File(['test '.repeat(4000) + 'apple rare-sentence'], 'paper.txt', {
		type: 'text/plain'
	});
	let manifest: Record<string, unknown> | undefined;
	let fail = true;
	let opens = 0;
	let batchCount = 0;
	const stored = new Map<string, string>();
	vi.mocked(vaultRequest).mockImplementation(async (path, method, body: any) => {
		if (path === 'embed') {
			if (!body.query && ++batchCount === 2 && fail) throw Error('interrupt');
			return {
				model: 'synthetic',
				vectors: body.texts.map((s: string) => (s.includes('apple') ? [1, 0] : [0, 1]))
			};
		}
		if (path === 'documents') return [manifest];
		if (method === 'PUT') {
			expect(JSON.stringify(body)).not.toMatch(/rare-sentence|paper.txt|test library/);
			manifest = { payload: body.manifest, id: path.split('/')[1], revision: body.revision + 1 };
			for (const p of body.parts) {
				const key = p.kind + p.position;
				expect(stored.has(key)).toBe(false);
				stored.set(key, p.ciphertext);
			}
			return { revision: body.revision + 1 };
		}
		const url = new URL('https://example.org/' + path);
		const kind = url.pathname.split('/').pop()!;
		if (kind === 'excerpt') opens++;
		return Array.from({ length: Number(url.searchParams.get('count')) }, (_, i) =>
			stored.get(kind + (Number(url.searchParams.get('first')) + i))
		);
	});
	await expect(register(state, 'test library', [], file)).rejects.toThrow('interrupt');
	const docs = await listDocuments(session);
	expect(docs[0].chunks).toBe(16);
	const copy = await original(state, docs[0]);
	expect(await copy.text()).toBe(await file.text());
	fail = false;
	await register(state, 'test library', docs, copy);
	expect(batchCount).toBe(3);
	const sources = await retrieve(state, await listDocuments(session), 'apple');
	expect(sources[0].title).toContain('paper.txt');
	expect(sources[0].text).toContain('rare-sentence');
	expect(opens).toBe(1);
});

it('keeps sheet names and sheet numbers in local workbook excerpts', async () => {
	const xlsx = await import('xlsx');
	const book = xlsx.utils.book_new();
	for (const name of ['First', 'Second']) {
		xlsx.utils.book_append_sheet(book, xlsx.utils.aoa_to_sheet([[name, 42]]), name);
	}
	const file = new File([xlsx.write(book, { type: 'array', bookType: 'xlsx' })], 'table.xlsx');
	const pages = await extract(file, new AbortController().signal);
	expect(pages[1]).toEqual({ page: 2, text: '[Second]\nSecond\t42' });
});
