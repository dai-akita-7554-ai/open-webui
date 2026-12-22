import { WEBUI_API_BASE_URL } from '$lib/constants';

export type Thread = {
	id: number;
	title: string;
	updated: number;
	count: number;
	closed: boolean;
};

export type Post = {
	id: number;
	thread_id: number;
	number: number;
	name: string;
	body: string;
	created: number;
	deleted: boolean;
};

export type BoardAdmin = {
	enabled: boolean;
	web: boolean;
	interval: number;
	active: boolean;
	posts: number;
	today: number;
	threads: number;
	residents: number;
	db_bytes: number;
	vector_bytes: number;
	first: number | null;
	last30: number;
	last_error: string;
	web24: {
		visits: number;
		searches: number;
		successes: number;
		failures: number;
		pages: number;
		used: number;
		links: number;
	};
};

export class LostSession extends Error {}
export class BoardError extends Error {}

export function requiresBoardAdmin(path: string) {
	return path === '/admin' || (path.startsWith('/admin/') && path !== '/admin/login');
}

// Never put a search term or post in a URL, logs, or client-side storage.
export async function boardFetch(
	site: 'bbs' | 'makai',
	adminToken: string,
	path: string,
	signal: AbortSignal,
	data?: unknown,
	method: 'GET' | 'POST' | 'PUT' = data === undefined ? 'GET' : 'POST'
): Promise<Response> {
	const headers: Record<string, string> = {};
	if (method !== 'GET') headers['Content-Type'] = 'application/json';
	if (requiresBoardAdmin(path)) {
		if (!adminToken) throw new LostSession();
		headers['X-BBS-Admin'] = adminToken;
	}
	const response = await fetch(WEBUI_API_BASE_URL + '/' + site + path, {
		method,
		headers,
		credentials: 'omit',
		// Allow the logout request to finish when the tab closes or reloads.
		keepalive: path === '/admin/logout',
		signal,
		body: data === undefined ? undefined : JSON.stringify(data),
		cache: 'no-store',
		redirect: 'error',
		referrerPolicy: 'no-referrer'
	});
	if (requiresBoardAdmin(path) && (response.status === 401 || response.status === 403)) {
		throw new LostSession();
	}
	if (!response.ok) {
		const error = await response.json().catch(() => null);
		throw new BoardError(
			typeof error?.detail === 'string'
				? error.detail
				: '処理できませんでした。入力内容と接続状況を確認してください。'
		);
	}
	return response;
}

export async function boardRequest<T>(
	adminToken: string,
	path: string,
	signal: AbortSignal,
	data?: unknown,
	method?: 'GET' | 'POST' | 'PUT'
): Promise<T> {
	const response = await boardFetch('bbs', adminToken, path, signal, data, method);
	return response.json();
}
