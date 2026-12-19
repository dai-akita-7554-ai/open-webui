import { afterEach, expect, it, vi } from 'vitest';
import { boardRequest, BoardError, LostSession } from './bbs';
import { postParts, positiveId } from '../utils/bbs';

vi.mock('$lib/constants', () => ({ WEBUI_API_BASE_URL: '/api/v1' }));

afterEach(() => {
	vi.unstubAllGlobals();
});

it.each([
	['/threads', undefined],
	['/threads/42', undefined],
	['/search', { query: '時間について', semantic: true }],
	['/posts', { body: '投稿', plaintext: true }],
	['/admin/login', { username: 'example', password: 'sample' }]
] as const)('omits chat and admin credentials for %s, even when signed in', async (path, data) => {
	vi.stubGlobal('localStorage', { token: 'chat' });
	const request = vi.fn(async () => Response.json({ items: [] }));
	vi.stubGlobal('fetch', request);
	await boardRequest('board', path, new AbortController().signal, data);
	expect(request).toHaveBeenCalledWith(
		'/api/v1/bbs' + path,
		expect.objectContaining({
			method: data ? 'POST' : 'GET',
			headers: data ? { 'Content-Type': 'application/json' } : {},
			credentials: 'omit',
			keepalive: false,
			cache: 'no-store',
			redirect: 'error',
			referrerPolicy: 'no-referrer',
			body: JSON.stringify(data)
		})
	);
});

it('reads and posts without a session or browser storage', async () => {
	vi.stubGlobal('fetch', async () => Response.json({ ok: true }));
	const signal = new AbortController().signal;
	await boardRequest('', '/threads', signal);
	await boardRequest('', '/posts', signal, { body: '投稿', plaintext: true });
});

it.each([
	['/admin', 'GET'],
	['/admin', 'PUT'],
	['/admin/posts/2/delete', 'POST'],
	['/admin/threads/1/close', 'POST'],
	['/admin/logout', 'POST']
] as const)('requires only a board admin session for %s %s', async (path, method) => {
	const request = vi.fn(async () => Response.json({ ok: true }));
	vi.stubGlobal('fetch', request);
	const signal = new AbortController().signal;
	const data = method === 'GET' ? undefined : {};
	await expect(boardRequest('', path, signal, data, method)).rejects.toThrow(LostSession);
	expect(request).not.toHaveBeenCalled();
	await boardRequest('board', path, signal, data, method);
	expect(request).toHaveBeenCalledWith(
		'/api/v1/bbs' + path,
		expect.objectContaining({
			method,
			headers: { 'X-BBS-Admin': 'board', ...(data ? { 'Content-Type': 'application/json' } : {}) },
			keepalive: path === '/admin/logout',
			credentials: 'omit'
		})
	);
});

it.each([401, 403])('expires only a protected admin request on HTTP %s', async (status) => {
	vi.stubGlobal('fetch', async () => new Response(null, { status }));
	const signal = new AbortController().signal;
	await expect(boardRequest('board', '/admin', signal)).rejects.toThrow(LostSession);
	await expect(boardRequest('', '/admin/login', signal, {})).rejects.toThrow(BoardError);
	await expect(boardRequest('', '/posts', signal, {})).rejects.toThrow(BoardError);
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
