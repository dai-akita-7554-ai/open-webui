import { expect, it } from 'vitest';
import { commentThreads } from './makai';

function comment(no: number, body = '月', deleted = false) {
	return { id: 100 + no, no, name: '名無しの悪魔', body, deleted, created: no };
}

it('keeps posting numbers and sibling order while grouping replies below each parent', () => {
	const comments = [
		comment(1),
		comment(2),
		comment(3, '>>1\n返信'),
		comment(4, '>>01 ふたつめ'),
		comment(5, '>>3\n孫\n>>2'),
		comment(6, '>>2\n夜明け')
	];
	expect(commentThreads(comments).map(({ entry, depth }) => [entry.no, depth])).toEqual([
		[1, 0],
		[3, 1],
		[5, 2],
		[4, 1],
		[2, 0],
		[6, 1]
	]);
	expect(comments.map(({ no }) => no)).toEqual([1, 2, 3, 4, 5, 6]);
});

it('only nests leading references to an existing earlier number', () => {
	const comments = [
		comment(1, '>>2'),
		comment(2, '>>2'),
		comment(3, '>>0'),
		comment(4, '>>99999999999999999999'),
		comment(5, '本文 >>1'),
		comment(6, '>>-1'),
		comment(8, '>>7')
	];
	expect(commentThreads(comments)).toEqual(comments.map((entry) => ({ entry, depth: 0 })));
});

it('keeps replies visible below a deleted placeholder', () => {
	const parent = comment(1, '', true);
	const other = comment(2);
	const reply = comment(3, '>>1\n？');
	expect(commentThreads([parent, other, reply])).toEqual([
		{ entry: parent, depth: 0 },
		{ entry: reply, depth: 1 },
		{ entry: other, depth: 0 }
	]);
});

it('handles long reply chains without recursive calls', () => {
	const comments = Array.from({ length: 15000 }, (_, i) => comment(i + 1, '>>' + i));
	const rows = commentThreads(comments);
	expect(rows).toHaveLength(comments.length);
	expect(rows.at(-1)).toEqual({ entry: comments.at(-1), depth: comments.length - 1 });
});
