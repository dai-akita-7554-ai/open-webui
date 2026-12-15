import { expect, it, vi } from 'vitest';
import { prepareKeys, decryptField, openChunk } from './vault';
import { readRecord, vaultRequest } from '../apis/vault';
import { saveAttachment, readAttachment } from './attachment';

vi.mock('$lib/apis/vault', () => ({
	readRecord: vi.fn(),
	vaultRequest: vi.fn(),
	saveRecord: vi.fn()
}));

it('binds attachment parts to size, order and file, and publishes metadata on the last part only', async () => {
	const { session } = await prepareKeys('owner', 'attachment example');
	const ref = { kind: 'file' as const, id: crypto.randomUUID() };
	const file = new File([new Uint8Array(2_000_000), 'tail-marker'], 'secret.txt', {
		type: 'text/plain'
	});
	const parts: any[] = [];
	vi.mocked(vaultRequest).mockImplementation(async (path, method, body) => {
		if (method === 'PUT') {
			parts.push(body);
			return true;
		}
		return parts[Number(path.split('/').pop())].ciphertext;
	});
	await saveAttachment(session, ref, file, vi.fn());
	expect(parts).toHaveLength(2);
	expect(parts[0].manifest).toBeUndefined();
	expect(parts[0].label).toBeUndefined();
	expect(JSON.stringify(parts)).not.toMatch(/tail-marker|secret.txt/);
	const value = await decryptField(session, ref, 1, 'payload', parts[1].manifest);
	vi.mocked(readRecord).mockResolvedValue({ label: file.name, revision: 1, value });
	const copy = await readAttachment(session, ref);
	expect(copy.name).toBe(file.name);
	expect(copy.size).toBe(file.size);
	expect(await copy.slice(2_000_000).text()).toBe('tail-marker');
	for (const [id, index, size] of [
		[ref.id, 0, file.size],
		['other', 1, file.size],
		[ref.id, 1, file.size + 1]
	] as const) {
		await expect(openChunk(session, id, index, size, parts[1].ciphertext)).rejects.toThrow();
	}
});

it('discards pending parts after a failed upload without deleting a completed file', async () => {
	const { session } = await prepareKeys('owner', 'attachment example');
	const ref = { kind: 'file' as const, id: crypto.randomUUID() };
	const file = new File([new Uint8Array(2_000_001)], 'sample');
	const api = vi.mocked(vaultRequest);
	api
		.mockReset()
		.mockResolvedValueOnce(true)
		.mockRejectedValueOnce(new Error('interrupted'))
		.mockResolvedValueOnce(true);
	await expect(saveAttachment(session, ref, file, vi.fn())).rejects.toThrow('interrupted');
	expect(api.mock.calls[2].slice(0, 2)).toEqual(['attachments/' + ref.id, 'DELETE']);
});
