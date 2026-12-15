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
