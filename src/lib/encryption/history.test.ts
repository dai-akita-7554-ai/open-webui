import { expect, test } from 'vitest';
import { branch, branches, leafOf, type History } from './history';
import { localTokens } from './markdown';

test('questions and regenerated answers keep their own descendants', () => {
	const item = (id: string, parentId: string | null) => ({
		id,
		parentId,
		childrenIds: [],
		content: id,
		role: 'user'
	});
	const history: History = {
		currentId: 'c',
		messages: {
			a: item('a', null),
			b: item('b', 'a'),
			c: item('c', 'a'),
			d: item('d', 'b'),
			e: item('e', null)
		}
	};
	const groups = branches(history);
	expect(groups.get(null)).toEqual(['a', 'e']);
	expect(groups.get('a')).toEqual(['b', 'c']);
	expect(branch(history).map((m) => m.id)).toEqual(['a', 'c']);
	expect(branch(history, leafOf(groups, 'b')).map((m) => m.id)).toEqual(['a', 'b', 'd']);
	expect(history.currentId).toBe('c');
	expect(branch(history, null)).toEqual([]);
});

test('local Markdown keeps formatting without active content', () => {
	const text =
		'# Title\n\n**bold** $x^2$\n\n> ![img](https://example.org/i)\n\n|a|b|\n|-|-|\n|<img src="url">|[x](javascript:x)|\n\n<iframe src="url"></iframe>';
	const tokens = JSON.stringify(localTokens(text));
	for (const type of ['strong', 'heading', 'inlineKatex', 'blockquote', 'table'])
		expect(tokens).toContain('"type":"' + type + '"');
	for (const type of ['html', 'image', 'iframe', 'link'])
		expect(tokens).not.toContain('"type":"' + type + '"');
});
