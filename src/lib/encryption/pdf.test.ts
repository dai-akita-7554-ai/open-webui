import { describe, expect, it, vi } from 'vitest';
import type { Entry } from '$lib/apis/vault';
import { branch, type ChatMessage } from './history';
import { fitPdfs, priorPdfs, type Paper } from './pdf';
import { sourceContext } from './web';

const entry = (id: string): Entry => ({ id, kind: 'file', label: id + '.PDF', revision: 1 });
const turn = (id: string, parentId: string | null, files: string[] = []): ChatMessage => ({
	id,
	parentId,
	role: 'user',
	childrenIds: [],
	content: 'question',
	files: files.map((id) => ({ id }))
});
const a = entry('a');
const b = entry('b');
const files = [a, b, { ...entry('text'), label: 'notes.txt' }];

describe('vault PDF references', () => {
	it('uses only the active branch and respects removal, reattachment, duplicates and missing originals', () => {
		const messages = {
			q: turn('q', null, ['a', 'text', 'missing']),
			left: turn('left', 'q', ['b', 'a']),
			right: { ...turn('right', 'q'), role: 'assistant', removedPdfs: ['a'] },
			later: turn('later', 'right'),
			reopen: turn('reopen', 'later', ['a'])
		};
		const active = (currentId: string) => branch({ messages, currentId });
		expect(priorPdfs(active('q'), files, [])).toEqual([a]);
		expect(priorPdfs(active('left'), files, [])).toEqual([a, b]);
		expect(priorPdfs(active('left'), files, [a])).toEqual([b]);
		expect(priorPdfs(active('later'), files, [])).toEqual([]);
		expect(priorPdfs(active('reopen'), files, [])).toEqual([a]);
		expect(priorPdfs(active('reopen'), [], [])).toEqual([]);
		expect(priorPdfs([], files, [])).toEqual([]);
	});
	it('keeps legacy IDs but excludes Python, local image tasks and generated files', () => {
		const input = turn('q', null, ['b']);
		const previous = [
			{ ...input, files: [{ file: { id: 'a' } }] },
			{ ...input, pythonMode: true },
			{ ...input, role: 'assistant' },
			{ ...input, localImage: {} as ChatMessage['localImage'] }
		];
		expect(priorPdfs(previous, files, [])).toEqual([a]);
	});
	it('honors migrated file controls until explicitly attached again in the vault', () => {
		const migrated = turn('initial', null, ['a', 'b']);
		const follow = { ...turn('next', 'initial', ['b']), pythonMode: false };
		expect(priorPdfs([migrated], files, [], [{ id: 'a' }])).toEqual([a]);
		expect(priorPdfs([migrated, follow], files, [], [])).toEqual([b]);
	});
});

function paper(pages: string[], id = 'a'): Paper {
	return {
		pages,
		source: { title: id + '.pdf', url: '', attachmentId: id, text: '', pdf: { partial: true } }
	};
}
const count = (context: number) => async (text: string) => ({ context, tokens: text.length });
const question = '本文中に引用がない文献をリストから抽出して。';
const study = () =>
	paper(['本文 [1]', ...Array(12).fill('sample '.repeat(250)), 'References [1] A [2] Bluebird']);
const plan = (papers: Paper[], size: number, replay = false, other = ['question'], images = 0) =>
	fitPdfs(papers, question, other, images, count(size), replay, 'no room');

describe('PDF budget and replay', () => {
	it('sends all extracted pages beyond the old thresholds without duplicating the whole PDF in history', async () => {
		const doc = study();
		const result = await plan([doc], 65536);
		expect(doc.source.pdf).toEqual({ partial: false });
		const prompt = sourceContext([doc.source], question, result);
		expect(prompt).toContain('全文参照');
		expect(prompt).toContain('本文 [1]');
		expect(prompt).toContain('[p.14] References');
		expect(prompt.match(/sample /g)).toHaveLength(12 * 250);
		expect(prompt).not.toContain('a.pdf');
		expect(doc.source.text.length).toBeLessThanOrEqual(1200);
		expect(JSON.stringify(doc.source)).not.toContain('Bluebird');
		expect(await plan([doc], 65536, true)).toEqual(result);
		await expect(plan([doc], 8192, true)).rejects.toThrow('no room');
	});
	it('ranks reference pages and cited text when only excerpts fit, and replays the same ranges', async () => {
		const doc = study();
		const selected = await plan([doc], 8192);
		const prompt = sourceContext([doc.source], question, selected);
		expect(prompt).toContain('部分参照');
		expect(prompt).toContain('断定しない');
		expect(prompt).toContain('Bluebird');
		expect(prompt).toContain('本文 [1]');
		expect(prompt.length).toBeLessThan(8192);
		const snapshot = structuredClone(doc.source);
		expect(await plan([doc], 65536, true)).toEqual(selected);
		expect(doc.source).toEqual(snapshot);
	});
	it('shares room across PDFs and accounts for history, other evidence and images', async () => {
		const long = study();
		const short = paper(['short paper'], 'b');
		const texts = await plan([long, short], 32768, false, ['query', 'history'.repeat(850)], 1);
		expect(short.source.pdf?.partial).toBe(false);
		expect(long.source.pdf?.partial).toBe(true);
		expect(texts.get('b')).toContain('short paper');
		expect(texts.get('a')).toContain('Bluebird');
		await expect(plan([short], 8192, false, ['x'.repeat(1200)], 1)).rejects.toThrow('no room');
		await expect(plan([short], 8192, false, ['x'.repeat(6000)])).rejects.toThrow('no room');
	});
	it('marks mixed text and scanned pages partial even when every readable page fits', async () => {
		const scan = paper(['first', '', 'last']);
		const selected = await plan([scan], 65536);
		expect(scan.source.pdf).toEqual({ partial: true });
		expect(selected.get('a')).toContain('[p.3] last');
	});
	it('covers different pages on a summary and prefers the conclusion over unrelated text', async () => {
		const doc = paper([
			'Abstract ' + 'a'.repeat(9000),
			'methods ' + 'b'.repeat(9000),
			'Conclusion: snow'
		]);
		const result = await fitPdfs([doc], '要約して', ['query'], 0, count(8192), false, 'no room');
		expect(result.get('a')).toMatch(/Abstract.*\n.*methods.*\n.*Conclusion: snow/s);
	});
	it('uses byte counts only if tokenization is unavailable and propagates permission and cancellation errors', async () => {
		const doc = paper(['日本語'.repeat(800)]);
		const measure = vi.fn(async () => ({ context: 8192, tokens: null }));
		await fitPdfs([doc], question, ['prompt'], 0, measure, false, 'no room');
		expect(doc.source.pdf?.partial).toBe(true);
		await plan([doc], 8192);
		expect(doc.source.pdf?.partial).toBe(false);
		for (const error of [new Error('denied'), new DOMException('cancelled', 'AbortError')]) {
			await expect(
				fitPdfs(
					[doc],
					question,
					['prompt'],
					0,
					async () => {
						throw error;
					},
					false,
					'no room'
				)
			).rejects.toBe(error);
		}
	});
	it('bounds token requests without breaking a surrogate pair', async () => {
		const doc = paper(['x'.repeat(1048568) + '🌟tail']);
		const measure = vi.fn(async (text: string) => {
			expect(text.length).toBeLessThanOrEqual(1048576);
			expect(text).not.toMatch(/^[\uDC00-\uDFFF]|[\uD800-\uDBFF]$/);
			return { context: 262144, tokens: 60000 };
		});
		const texts = await fitPdfs([doc], question, ['query'], 0, measure, false, 'no room');
		expect(measure).toHaveBeenCalledTimes(3);
		expect(texts.get('a')).toContain('🌟tail');
	});
});
