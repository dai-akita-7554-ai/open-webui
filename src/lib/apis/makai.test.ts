import { afterEach, expect, it, vi } from 'vitest';
import { articleImage, newsRequest } from './makai';
import { LostSession } from './bbs';

vi.mock('$lib/constants', () => ({ WEBUI_API_BASE_URL: '/api/v1' }));

afterEach(() => {
	vi.unstubAllGlobals();
});

it('keeps search text, images and posts independent of chat and moderator credentials', async () => {
	const request = vi.fn(async (path: string, options: RequestInit) => {
		expect(options.credentials).toBe('omit');
		expect(options.cache).toBe('no-store');
		expect(options.redirect).toBe('error');
		expect(options.referrerPolicy).toBe('no-referrer');
		expect(options.headers).toEqual(options.body ? { 'Content-Type': 'application/json' } : {});
		return path.endsWith('/image')
			? new Response('image', { headers: { 'Content-Type': 'image/webp' } })
			: Response.json({});
	});
	vi.stubGlobal('fetch', request);
	const signal = new AbortController().signal;
	await newsRequest('admin', '/articles/search', signal, { q: '異変' });
	await newsRequest('admin', '/articles/7/comments', signal, { body: '投稿', plaintext: true });
	expect((await articleImage(7, signal)).type).toBe('image/webp');
	expect(request.mock.calls.map(([path]) => path)).toEqual([
		'/api/v1/makai/articles/search',
		'/api/v1/makai/articles/7/comments',
		'/api/v1/makai/articles/7/image'
	]);
	expect(request.mock.calls[0][1].body).toBe('{"q":"異変"}');
});

it('uses separate moderator sign-in, revocation and protected publication settings', async () => {
	const request = vi.fn(async (_path: string, _options: RequestInit) => Response.json({}));
	vi.stubGlobal('fetch', request);
	const signal = new AbortController().signal;
	await expect(newsRequest('', '/admin', signal)).rejects.toThrow(LostSession);
	expect(request).not.toHaveBeenCalled();
	await newsRequest('', '/admin/login', signal, {});
	await newsRequest('key', '/admin', signal, { enabled: false }, 'PUT');
	await newsRequest('key', '/admin/logout', signal, {});
	expect(
		request.mock.calls.map(([url, options]) => [
			url,
			options.method,
			new Headers(options.headers).get('X-BBS-Admin')
		])
	).toEqual([
		['/api/v1/bbs/admin/login', 'POST', null],
		['/api/v1/makai/admin', 'PUT', 'key'],
		['/api/v1/bbs/admin/logout', 'POST', 'key']
	]);
});
