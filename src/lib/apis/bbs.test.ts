import { afterEach, expect, it, vi } from 'vitest';
import { boardRequest, LostSession } from './bbs';
import { postParts, positiveId } from '../utils/bbs';

vi.mock('$lib/constants', () => ({ WEBUI_API_BASE_URL: '/api/v1' }));

afterEach(() => {
	vi.unstubAllGlobals();
});

it('keeps board search terms out of URLs and disallows redirects and cached responses', async () => {
	vi.stubGlobal('localStorage', { token: 'session' });
	const search = { query: '時間について', semantic: true };
	const request = vi.fn(async () => Response.json({ items: [] }));
	vi.stubGlobal('fetch', request);
	await boardRequest('session', '/search', new AbortController().signal, search);
	expect(request).toHaveBeenCalledWith(
		'/api/v1/bbs/search',
		expect.objectContaining({
			method: 'POST',
			cache: 'no-store',
			redirect: 'error',
			referrerPolicy: 'no-referrer',
			body: JSON.stringify(search)
		})
	);
});

it('refuses to read responses and submit drafts after a change of account', async () => {
	vi.stubGlobal('localStorage', { token: 'first' });
	const request = vi.fn(async () => {
		localStorage.token = 'second';
		return Response.json({ items: [] });
	});
	vi.stubGlobal('fetch', request);
	const signal = new AbortController().signal;
	await expect(boardRequest('first', '/threads', signal)).rejects.toThrow(LostSession);
	await expect(boardRequest('first', '/posts', signal, { body: '下書き' })).rejects.toThrow(
		LostSession
	);
	expect(request).toHaveBeenCalledTimes(1);
});

it.each([401, 403])('drops access on HTTP %s', async (status) => {
	vi.stubGlobal('localStorage', { token: 'session' });
	vi.stubGlobal('fetch', async () => new Response(null, { status }));
	await expect(boardRequest('session', '/threads', new AbortController().signal)).rejects.toThrow(
		LostSession
	);
});

it('only creates anchors for valid reply numbers, preserving all other plain text', () => {
	const body = '>>1\nテスト>>012 <img src="example">>>13 >>12345 >>0';
	const parts = postParts(body, 12);
	expect(parts.map(({ text }) => text).join('')).toBe(body);
	expect(parts.filter(({ target }) => target)).toEqual([
		{ text: '>>1', target: 1 },
		{ text: '>>012', target: 12 }
	]);
});

it('only follows positive integer thread ids and cursors', () => {
	expect(positiveId('1024')).toBe(1024);
	for (const id of [null, '-1', '../admin', '9007199254740992', '1e3', '1&archive=true']) {
		expect(positiveId(id)).toBe(0);
	}
});
