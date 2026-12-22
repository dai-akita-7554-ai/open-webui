import { boardFetch } from './bbs';

export type Article = {
	id: number;
	day: string;
	title: string;
	category: string;
	body: string;
	caption: string;
	count: number;
};

export type Issue = Article & {
	comments: {
		id: number;
		no: number;
		name: string;
		body: string;
		created: number;
		deleted: boolean;
	}[];
};

export type Archive = {
	items: Article[];
	categories: string[];
	months: string[];
	next: number | null;
};

export type NewsAdmin = {
	enabled: boolean;
	web: boolean;
	pending: boolean;
	next_comment: number | null;
	status: string;
};

export async function newsRequest<T>(
	token: string,
	path: string,
	signal: AbortSignal,
	data?: unknown,
	method?: 'PUT'
): Promise<T> {
	// Moderator sign-in and revocation share the BBS endpoints. Never restore an existing token.
	const site = path === '/admin/login' || path === '/admin/logout' ? 'bbs' : 'makai';
	const response = await boardFetch(site, token, path, signal, data, method);
	return response.json();
}

// Loading the article URL directly into an img would send chat cookies.
export async function articleImage(id: number, signal: AbortSignal) {
	const response = await boardFetch('makai', '', '/articles/' + id + '/image', signal);
	const image = await response.blob();
	if (image.type !== 'image/webp') throw new Error('画像の形式を確認できません。');
	return image;
}
