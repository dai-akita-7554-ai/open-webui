import { afterEach, expect, it, vi } from 'vitest';
import { migrate } from '$lib/apis/vault';
import { prepareKeys } from '$lib/encryption/vault';
import { loadProfiles, saveProfiles } from './storage';

const profiles = [
	{ id: 'mail', name: '招待文', description: '例文', samples: ['見本です．'], rules: '短文' }
];
const owner = 'synthetic';
afterEach(() => {
	vi.unstubAllGlobals();
});

it('binds encrypted profiles to the owner and revision, including after recovery', async () => {
	const initial = await prepareKeys(owner, 'example');
	const { session } = await prepareKeys(owner, 'new', {
		envelope: initial.envelope,
		recovery: true,
		secret: initial.recovery
	});
	let revision = 1;
	let payload = '';
	const api = vi.fn(async (_, options) => {
		expect(JSON.stringify(options)).not.toMatch(/招待文|例文|見本です|短文/);
		const body = JSON.parse(options.body);
		expect(body.proof).toBe(session.proof);
		if (options.method === 'PUT') payload = body.payload;
		return Response.json({ owner, revision, payload });
	});
	vi.stubGlobal('fetch', api);
	await expect(saveProfiles(profiles, 0, 'other', initial.session)).rejects.toThrow();
	expect(api).not.toHaveBeenCalled();
	await expect(saveProfiles(profiles, 0, owner, initial.session)).resolves.toBe(1);
	expect((await loadProfiles(session)).profiles).toEqual(profiles);
	await expect(loadProfiles({ ...session, owner: 'other' })).rejects.toThrow();
	revision++;
	await expect(loadProfiles(session)).rejects.toThrow();
});

it('authenticates the migrated styles before confirming removal of the original', async () => {
	const { session } = await prepareKeys(owner, 'example');
	let row: { label: string; payload: string; revision: number } | undefined;
	let confirmed = false;
	let damaged = true;
	const ref = { kind: 'styles', id: 'book' };
	vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
		switch (url.replace('/api/v1/vault/', '')) {
			case 'legacy':
				return Response.json([ref]);
			case 'records':
				return Response.json(row ? [{ ...row, ...ref }] : []);
			case 'legacy/styles/book':
				return Response.json({ value: profiles, source_hash: 'source' });
			case 'records/styles/book':
				if (init.method === 'PUT') {
					expect(String(init.body)).not.toContain(profiles[0].name);
					row = { ...JSON.parse(String(init.body)), revision: 1 };
					return Response.json({ revision: 1 });
				}
				return Response.json(damaged ? { ...row, payload: 'invalid' } : row);
			case 'legacy/styles/book/confirm':
				confirmed = true;
				return Response.json(true);
			case 'finish':
				return Response.json(true);
			case 'styles':
				return Response.json({ ...row, owner });
			default:
				throw Error('Unexpected endpoint');
		}
	});
	await expect(migrate(session, vi.fn())).rejects.toThrow();
	expect(confirmed).toBe(false);
	damaged = false;
	await migrate(session, vi.fn());
	expect(confirmed).toBe(true);
	expect((await loadProfiles(session)).profiles).toEqual(profiles);
});

it('cancels an outstanding read and rejects conflicting edits without retrying', async () => {
	const stop = new AbortController();
	const api = vi.fn(async (_: string, options: RequestInit) => {
		if (options.method === 'PUT')
			return Response.json({ detail: 'Storage changed. Reload to continue.' }, { status: 409 });
		stop.abort();
		options.signal?.throwIfAborted();
	});
	vi.stubGlobal('fetch', api);
	await expect(loadProfiles(undefined, stop.signal)).rejects.toMatchObject({ name: 'AbortError' });
	await expect(saveProfiles(profiles, 1, owner)).rejects.toThrow('ほかの画面');
	expect(api).toHaveBeenCalledTimes(2);
});
