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
