import { it, expect } from 'vitest';
import { indexChat, match, highlight } from './search';
it('matches AND terms in selected roles and local dates, including Japanese', () => {
	const rows = indexChat({
		chat: {
			history: {
				messages: {
					a: { id: 'a', content: '研究 CUDA', timestamp: 1700000000, role: 'user' },
					b: { id: 'b', content: '研究', role: 'assistant' }
				}
			}
		}
	});
	const filter = {
		user: true,
		assistant: true,
		title: true,
		query: 'cuda　研究',
		from: '2023-01-01',
		until: '2023-12-31'
	};
	expect(match(rows, filter).map((r) => r.id)).toEqual(['a']);
	expect(match(rows, { ...filter, user: false })).toEqual([]);
	expect(match(rows, { ...filter, until: '2022-01-01' })).toEqual([]);
	expect(
		highlight('a.b <a>', '. <a>')
			.filter((p) => p.hit)
			.map((p) => p.text)
	).toEqual(['.', '<a>']);
});
