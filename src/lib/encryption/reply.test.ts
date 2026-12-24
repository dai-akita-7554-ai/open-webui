import { describe, expect, test } from 'vitest';
import { branch } from './history';
import { VaultReply, withMessage, type ChatDocument } from './reply';

function start(id: string, web: boolean) {
	const entry = { id, kind: 'chat' as const, label: id, revision: 5 };
	const document: ChatDocument = {
		chat: { history: { currentId: null, messages: {} } },
		vaultWeb: { enabled: web, remember: web },
		vaultDocuments: [id],
		esaEnabled: web
	};
	const data = withMessage(
		document,
		entry,
		{
			id: 'question',
			parentId: null,
			role: 'user',
			childrenIds: [],
			content: id
		},
		id
	);
	return new VaultReply(entry, data, 'question', id, false);
}

describe('vault replies in one unlocked tab', () => {
	test('out-of-order replies preserve the source, settings and regeneration branch', () => {
		const first = start('first', false);
		const other = start('other', true);
		const second = other.withAnswer('second answer');
		const original = first.withAnswer('original');
		const retry = new VaultReply(first.entry, original, 'question', 'new model', false);
		const regenerated = retry.withAnswer('replacement');
		expect(branch(second.chat.history).map((m) => m.content)).toEqual(['other', 'second answer']);
		expect(second.vaultWeb?.remember).toBe(true);
		expect(regenerated.vaultWeb?.enabled).toBe(false);
		expect(regenerated.esaEnabled).toBe(false);
		expect(regenerated.vaultDocuments).toEqual(['first']);
		expect(regenerated.chat.models).toEqual(['new model']);
		expect(branch(regenerated.chat.history).map((m) => m.content)).toEqual([
			'first',
			'replacement'
		]);
		expect(regenerated.chat.history.messages.question.childrenIds).toHaveLength(2);
		expect(original.chat.history.messages.question.childrenIds).toHaveLength(1);
		expect(first.document.chat.history.messages.question.childrenIds).toEqual([]);
	});

	test('a pending search can resume or abort independently', async () => {
		const first = start('first', false);
		const other = start('other', false);
		const firstWait = first.waitForChat();
		const otherWait = other.waitForChat();
		first.resume?.();
		await firstWait;
		expect(first.phase).toBe('search');
		expect(first.resume).toBeUndefined();
		expect(other.phase).toBe('waiting');
		other.task.abort();
		await expect(otherWait).rejects.toMatchObject({ name: 'AbortError' });
		expect(other.resume).toBeUndefined();
		expect(first.task.signal.aborted).toBe(false);
	});
});
