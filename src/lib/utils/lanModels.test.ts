import { expect, it } from 'vitest';
import { restoreChatModel } from './lanModels';

const profile = { id: 'current', vision: true, previous: ['older', 'old'] };
const current = { id: 'current', owned_by: 'openai' };

it('resolves only a known retired model to a visible direct replacement', () => {
	const saved = ['old', 'older', 'unknown'];
	expect(saved.map((id) => restoreChatModel(id, [current], profile))).toEqual([
		'current',
		'current',
		''
	]);
	expect(saved).toEqual(['old', 'older', 'unknown']);
	expect(restoreChatModel('current', [current], profile)).toBe('current');
	expect(restoreChatModel('old', [current, { id: 'old' }], profile)).toBe('old');
	expect(restoreChatModel('old', [current])).toBe('');
	expect(restoreChatModel('old', [], profile)).toBe('');
	expect(restoreChatModel('old', [{ id: 'different' }], profile)).toBe('');
});

it('never uses hidden models, presets, routers or personal connections as replacements', () => {
	for (const disallowed of [
		{ info: { meta: { hidden: true } } },
		{ info: { base_model_id: 'other' } },
		{ owned_by: 'router' },
		{ owner_id: 'other' },
		{ pipe: {} },
		{ pipeline: {} }
	]) {
		expect(restoreChatModel('old', [{ ...current, ...disallowed }], profile)).toBe('');
	}
	const hidden = { id: 'old', info: { meta: { hidden: true } } };
	expect(restoreChatModel('old', [current, hidden], profile)).toBe('');
});
