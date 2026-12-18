import { it, expect } from 'vitest';
import { queriesFromReply, sourceContext } from './web';
it('only forwards the exact distinct proposals within the limit', () => {
	expect(queriesFromReply('{"queries":[" A ","A","B","C"]}', 2)).toEqual(['A', 'B']);
	expect(queriesFromReply('{"queries":[]}', 2)).toEqual([]);
	expect(() => queriesFromReply('unstructured private text', 2)).toThrow();
	expect(() =>
		queriesFromReply(JSON.stringify({ queries: ['bad\\nvalue'.replace('\\n', '\n')] }), 2)
	).toThrow();
	expect(sourceContext([])).toBe('');
});

it('selects relevant passages far from the start of long documents', () => {
	const test = {
		title: 'paper',
		url: 'https://example.org/',
		text: 'x'.repeat(72000) + ' UNIQUEKEY'
	};
	expect(sourceContext([test], 'uniquekey')).toContain('UNIQUEKEY');
});

it('keeps ranked esa sections together when web results share the budget', () => {
	const sources = Array.from({ length: 8 }, (_, i) => ({
		title: 'Sample',
		url: '',
		esa: true,
		text: i < 3 ? 'a'.repeat(4900) + 'END_OF_ARTICLE' : 'b'.repeat(950)
	}));
	sources.push({ title: 'Web', url: '', esa: false, text: ' PUBLICKEY' + 'x'.repeat(25000) });
	const context = sourceContext(sources, 'PUBLICKEY');
	expect(context.match(/END_OF_ARTICLE/g)).toHaveLength(3);
	expect(context).toContain('PUBLICKEY');
	const data: { text: string }[] = JSON.parse(context.slice(context.indexOf('[{')));
	expect(data.reduce((n, item) => n + item.text.length, 0)).toBeLessThanOrEqual(24000);
});
