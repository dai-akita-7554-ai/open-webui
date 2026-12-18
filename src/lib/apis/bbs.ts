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
};

export class LostSession extends Error {}
export class BoardError extends Error {}

// Never put a search term or post in a URL, logs, or client-side storage.
export async function boardRequest<T>(
	token: string,
	path: string,
	signal: AbortSignal,
	data?: unknown,
	method: 'GET' | 'POST' | 'PUT' = data === undefined ? 'GET' : 'POST'
): Promise<T> {
	if (!token || localStorage.token !== token) throw new LostSession();
	const response = await fetch(WEBUI_API_BASE_URL + '/bbs' + path, {
		method,
		headers: { Authorization: 'Bearer ' + token, 'Content-Type': 'application/json' },
		signal,
		body: data === undefined ? undefined : JSON.stringify(data),
		cache: 'no-store',
		redirect: 'error',
		referrerPolicy: 'no-referrer'
	});
	if (response.status === 401 || response.status === 403 || localStorage.token !== token) {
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
	return response.json();
}
