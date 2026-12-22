import { afterEach, expect, it, vi } from 'vitest';
import { prepareKeys } from '../encryption/vault';
import { migrate, vaultRequest } from './vault';
import { imageOCR } from './imageOCR';

vi.mock('$lib/constants', () => ({ WEBUI_API_BASE_URL: '/api/v1' }));

afterEach(() => {
	vi.unstubAllGlobals();
});

it('keeps the original on a bad readback and resumes from the verified copy', async () => {
	const { session } = await prepareKeys('test-user', 'test passphrase for migration');
	const ref = { kind: 'chat', id: 'example' };
	const value = { title: 'sensitive title', chat: { content: 'sensitive message' } };
	let record: Record<string, unknown> | undefined;
	let confirmed = false;
	let finished = false;
	let corrupt = true;
	let writes = 0;
	vi.stubGlobal('localStorage', { token: 'session' });
	vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
		const body = JSON.parse(String(init.body ?? '{}'));
		switch (url.slice('/api/v1/vault/'.length)) {
			case 'legacy':
				return Response.json([ref]);
			case 'records':
				return Response.json(record ? [record] : []);
			case 'legacy/chat/example':
				return Response.json({ value, source_hash: 'a'.repeat(64) });
			case 'records/chat/example':
				if (init.method === 'PUT') {
					expect(init.body).not.toContain('sensitive');
					record = { ...ref, ...body, revision: 1 };
					writes++;
					return Response.json({ revision: 1 });
				}
				return Response.json(corrupt ? { ...record, payload: record?.label } : record);
			case 'legacy/chat/example/confirm':
				expect(body.revision).toEqual(1);
				confirmed = true;
				return Response.json(true);
			case 'finish':
				expect(confirmed).toBe(true);
				finished = true;
				return Response.json(true);
			default:
				throw new Error('Unexpected endpoint');
		}
	});
	await expect(migrate(session, vi.fn())).rejects.toThrow();
	expect(confirmed).toBe(false);
	expect(finished).toBe(false);
	corrupt = false;
	await migrate(session, vi.fn());
	expect(finished).toBe(true);
	expect(writes).toBe(1);
});

it('uses same-origin credentials for vault and OCR even with an old token in storage', async () => {
	vi.stubGlobal('localStorage', { token: 'obsolete' });
	const send = vi.fn(async (_url: string, _init: RequestInit) => Response.json({}));
	vi.stubGlobal('fetch', send);
	await vaultRequest('status');
	await imageOCR(new Blob(), 'proof', new AbortController().signal);
	for (const [, init] of send.mock.calls) {
		expect(init.credentials).toBe('same-origin');
		expect(new Headers(init.headers).has('Authorization')).toBe(false);
	}
	expect(new Headers(send.mock.calls[1][1].headers).get('X-Vault-Proof')).toBe('proof');
});
