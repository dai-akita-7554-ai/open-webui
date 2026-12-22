import { afterEach, expect, it, vi } from 'vitest';
import {
	bindTabStorage,
	captureSession,
	clearAccessToken,
	getAccessToken,
	hasSession,
	renewBrowserSession,
	setBrowserSession,
	watchSession
} from './session';
import { userSignIn, userSignUp } from '../apis/auths';

vi.mock('$lib/constants', () => ({ WEBUI_API_BASE_URL: '/api/v1' }));

function stubTabStorage() {
	const values = new Map<string, string>();
	vi.stubGlobal('sessionStorage', {
		setItem: (key: string, value: string) => values.set(key, value),
		getItem: (key: string) => values.get(key) ?? null,
		clear: () => values.clear()
	});
}

afterEach(() => {
	clearAccessToken(false);
	vi.unstubAllGlobals();
});

it.each([true, false])(
	'submits a local username and the chosen storage mode (%s) for approval',
	async (encrypted) => {
		const pending = { next_step: 'pending' };
		const request = vi.fn(async (_url: string, _init: RequestInit) => Response.json(pending));
		vi.stubGlobal('fetch', request);
		expect(await userSignUp('テスト', 'member', 'example', '/user.png', encrypted)).toEqual(
			pending
		);
		expect(await userSignIn('member', 'example')).toEqual(pending);
		const [signup, signin] = request.mock.calls.map(([, init]) => {
			expect(init.credentials).toBe('include');
			expect(new Headers(init.headers).get('X-WebUI-Client')).toBe('browser');
			return JSON.parse(String(init.body));
		});
		expect(signin).toEqual({ username: 'member', password: 'example' });
		expect(signup).toEqual({
			...signin,
			name: 'テスト',
			profile_image_url: '/user.png',
			encrypted_storage: encrypted
		});
		expect(hasSession()).toBe(false);
	}
);

it('keeps drafts on reload for the same account and removes them when another account signs in', () => {
	stubTabStorage();
	sessionStorage.setItem('auth:continue', '/auth/sessions/example');
	bindTabStorage('first');
	expect(sessionStorage.getItem('auth:continue')).toBe('/auth/sessions/example');
	sessionStorage.setItem('chat-input', 'private draft');
	sessionStorage.setItem('chat-input-example', 'existing thread');
	bindTabStorage('first');
	expect(sessionStorage.getItem('chat-input')).toBe('private draft');
	bindTabStorage('second');
	expect(sessionStorage.getItem('chat-input')).toBeNull();
	expect(sessionStorage.getItem('chat-input-example')).toBeNull();
});

it('keeps saves valid across cookie refreshes and invalidates them on a new login or cross-tab logout', async () => {
	stubTabStorage();
	sessionStorage.setItem('chat-input', 'private draft');
	const channel = { onmessage: (_event: { data: string }) => {}, close: vi.fn() };
	vi.stubGlobal(
		'BroadcastChannel',
		vi.fn(() => channel)
	);
	vi.stubGlobal('location', { replace: vi.fn() });
	vi.stubGlobal('navigator', { locks: { request: (_name: string, run: () => unknown) => run() } });
	vi.stubGlobal('localStorage', {
		getItem: () => null,
		setItem: vi.fn(),
		removeItem: vi.fn()
	});
	const stop = watchSession();
	try {
		expect(localStorage.removeItem).toHaveBeenCalledWith('token');
		const now = Math.floor(Date.now() / 1000);
		setBrowserSession(now + 30);
		const current = captureSession();
		await renewBrowserSession(async (_input, init) => {
			expect(init?.credentials).toBe('same-origin');
			return Response.json({ expires_at: now + 300 });
		});
		expect(getAccessToken()).toBe('');
		expect(current()).toBe(true);
		setBrowserSession(now + 300);
		expect(current()).toBe(false);
		const next = captureSession();
		channel.onmessage({ data: 'logout' });
		expect(next()).toBe(false);
		expect(sessionStorage.getItem('chat-input')).toBeNull();
		expect(location.replace).toHaveBeenCalledWith('/auth?state=logout');
	} finally {
		stop();
	}
});
