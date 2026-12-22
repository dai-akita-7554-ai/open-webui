import { describe, expect, it } from 'vitest';
import { decode, decryptField, encode, encryptField, prepareKeys, unlock } from './vault';

describe('encrypted account storage', () => {
	const owner = 'owner';
	const password = 'synthetic test password';
	const ref = { kind: 'chat' as const, id: 'sample' };

	it('rejects empty passphrases and accepts a single character', async () => {
		await expect(prepareKeys(owner, '')).rejects.toThrow('Enter a passphrase');
		const { session, envelope } = await prepareKeys(owner, 'a');
		expect((await unlock(owner, envelope, 'a')).proof).toBe(session.proof);
	});

	it('authenticates owner, purpose, revision and bytes with a fresh IV', async () => {
		const { session, envelope } = await prepareKeys(owner, password);
		const first = await encryptField(session, ref, 2, 'payload', { text: 'こんにちは' });
		const second = await encryptField(session, ref, 2, 'payload', { text: 'こんにちは' });
		expect(first).not.toBe(second);
		expect(session.key.extractable).toBe(false);
		const reopened = await unlock(owner, envelope, password);
		expect(await decryptField(reopened, ref, 2, 'payload', first)).toEqual({ text: 'こんにちは' });
		await expect(decryptField(reopened, ref, 1, 'payload', first)).rejects.toThrow();
		await expect(decryptField(reopened, ref, 2, 'label', first)).rejects.toThrow();
		await expect(
			decryptField(reopened, { ...ref, id: 'other' }, 2, 'payload', first)
		).rejects.toThrow();
		await expect(
			decryptField(reopened, { ...ref, kind: 'file' }, 2, 'payload', first)
		).rejects.toThrow();
		const damaged = decode(first);
		damaged[15] ^= 1;
		await expect(decryptField(reopened, ref, 2, 'payload', encode(damaged))).rejects.toThrow();
		await expect(unlock('other', envelope, password)).rejects.toThrow();
		await expect(unlock(owner, envelope, 'wrong password')).rejects.toThrow();
	});

	it('rewraps the same key and rotates the recovery credential', async () => {
		const original = await prepareKeys(owner, password);
		const next = await prepareKeys(owner, 'あ', {
			envelope: original.envelope,
			recovery: false,
			secret: password
		});
		expect((await unlock(owner, next.envelope, 'あ')).proof).toBe(original.session.proof);
		const recovered = await prepareKeys(owner, '1', {
			envelope: next.envelope,
			recovery: true,
			secret: next.recovery
		});
		expect((await unlock(owner, recovered.envelope, '1')).proof).toBe(original.session.proof);
		await expect(unlock(owner, recovered.envelope, password)).rejects.toThrow();
		await expect(
			prepareKeys(owner, password, {
				envelope: recovered.envelope,
				recovery: true,
				secret: next.recovery
			})
		).rejects.toThrow();
	}, 15_000);
});
