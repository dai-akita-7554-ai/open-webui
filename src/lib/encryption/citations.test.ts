import { expect, it } from 'vitest';
import { answerSources, citationParts, webAddress } from './citations';
import { sourceContext } from './web';
import { localTokens } from './markdown';

const web = { title: 'Page', url: 'https://example.org/a?q=1#x', text: 'research' };
const file = { title: 'Private.txt', url: '', text: 'sample', attachmentId: 'a' };
const sources = [web, file];

it('uses only the parent question, including earlier branches', () => {
	const turn = {
		id: 'user',
		parentId: null,
		role: 'user',
		content: '',
		childrenIds: ['reply'],
		research: { queries: [], sources }
	};
	const answer = {
		id: 'reply',
		role: 'assistant',
		content: '[1]',
		parentId: 'user',
		childrenIds: []
	};
	const history = {
		currentId: 'later',
		messages: {
			user: turn,
			reply: answer,
			later: { ...turn, id: 'later', research: { queries: [], sources: [file] } }
		}
	};
	expect(answerSources(answer, history)).toEqual(sources);
	expect(answerSources({ ...answer, parentId: 'absent' }, history)).toEqual([]);
	expect(answerSources({ ...answer, python: 'print(1)' }, history)).toEqual([]);
});
it('resolves adjacent and grouped references without making up links', () => {
	const parts = citationParts('A[1][2] and [2, 1]【1】[0][9]', sources);
	expect(parts.map((x) => x.index).filter((i) => i !== undefined)).toEqual([0, 1, 1, 0, 0]);
	expect(parts.slice(-2)).toEqual([{ text: '[0]' }, { text: '[9]' }]);
	expect(
		citationParts('x [1]', [])
			.map((p) => p.text)
			.join('')
	).toBe('x [1]');
});
it('accepts only http(s) destinations without credentials', () => {
	expect(webAddress(web.url)).toBe(web.url);
	for (const address of [
		'//example.org',
		'javascript:alert(1)',
		'http://',
		'http:///foo',
		'https://user@example.org',
		'data:example',
		'file:///a',
		''
	])
		expect(webAddress(address)).toBe('');
});
it('does not reparse Markdown links, inline code, or images as reference text', () => {
	const tokens = localTokens(
		'[1](https://example.org) ' +
			String.fromCharCode(96) +
			'[2]' +
			String.fromCharCode(96) +
			' ![1](https://example.org/img)'
	);
	expect(tokens[0]).toMatchObject({
		tokens: [
			{ type: 'link' },
			{ type: 'text' },
			{ type: 'codespan' },
			{ type: 'text' },
			{ type: 'text', literal: true }
		]
	});
});
it('keeps short attachments whole for inference and uses the same numbering as the UI', () => {
	const context = sourceContext(sources, '', new Map([['a', 'full input']]));
	expect(context).toContain('"number":2,"title":"Attachment","text":"full input"');
	expect(context).not.toContain(file.title);
	expect(context).not.toContain(web.url);
});
