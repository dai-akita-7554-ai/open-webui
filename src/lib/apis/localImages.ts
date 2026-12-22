import { v4 as uuidv4 } from 'uuid';
import { WEBUI_API_BASE_URL } from '$lib/constants';
import type { History } from '$lib/encryption/history';

export const imageLabels = {
	auto: 'おまかせ',
	'z-image': 'Z-Image-Turbo',
	flux: 'FLUX.2 Klein 4B',
	anima: 'Anima Turbo'
};

export type ImageModel = keyof typeof imageLabels;
export type ImageOptions = { model: ImageModel; size: number };
export type ImageRequest = ImageOptions & { prompt: string; questionId?: string };
export type ImageResult = ImageRequest & { file: File };
export type ImageQuestion = { id: string; content: string; localImage?: ImageOptions };

export function isImageModel(value: unknown): value is Exclude<ImageModel, 'auto'> {
	return typeof value === 'string' && value !== 'auto' && Object.hasOwn(imageLabels, value);
}

export async function generateLocalImage(
	request: ImageRequest,
	signal: AbortSignal,
	proof?: string
): Promise<ImageResult> {
	const { model, size, prompt } = request;
	// Send only the contents of the image dialog. Never attach thread history or tool state.
	const response = await fetch(WEBUI_API_BASE_URL + '/vault/local-images', {
		method: 'POST',
		headers: { Authorization: 'Bearer ' + localStorage.token, 'Content-Type': 'application/json' },
		body: JSON.stringify({ model, size, prompt, proof }),
		cache: 'no-store',
		redirect: 'error',
		signal
	});
	if (!response.ok) {
		const error = await response.json().catch(() => null);
		throw Error(typeof error?.detail === 'string' ? error.detail : '画像を生成できませんでした。');
	}
	const selected = response.headers.get('X-Image-Model');
	const image = await response.blob();
	signal.throwIfAborted();
	if (!isImageModel(selected) || image.type !== 'image/png' || !image.size) {
		throw Error('生成結果を確認できませんでした。');
	}
	const file = new File([image], selected + '-' + Date.now() + '.png', { type: image.type });
	return { ...request, file, model: selected };
}

// Save both messages together, after the image is ready. A retry creates a sibling answer;
// a changed prompt creates a sibling question without overwriting the earlier branch.
export function imageTurn(
	history: History,
	{ questionId, prompt, model, size }: ImageRequest,
	file: { id?: string; name: string; type?: string; content_type?: string; url?: string },
	chatModel: string,
	userId?: string
) {
	const original = questionId ? history.messages[questionId] : null;
	if (questionId && (!original?.localImage || original.role !== 'user')) {
		throw Error('元の画像の指示を確認できません。');
	}
	const messages = { ...history.messages };
	const timestamp = Math.floor(Date.now() / 1000);
	const localImage = { model, size };
	const author = userId ? { user_id: userId } : {};
	let parentId = original ? original.parentId : history.currentId;
	function link(id: string) {
		if (parentId) {
			const parent = messages[parentId];
			messages[parentId] = { ...parent, childrenIds: [...(parent.childrenIds ?? []), id] };
		}
		parentId = id;
	}
	if (original && original.content === prompt) {
		parentId = original.id;
	} else {
		const id = uuidv4();
		const question = {
			...author,
			id,
			parentId,
			role: 'user',
			content: prompt,
			timestamp,
			localImage,
			childrenIds: [],
			models: [chatModel],
			model: chatModel
		};
		messages[id] = question;
		link(id);
	}
	const id = uuidv4();
	const answer = {
		...author,
		id,
		parentId,
		role: 'assistant',
		timestamp,
		localImage,
		content: `画像を生成しました（${imageLabels[model]}・${size}×${size}）`,
		childrenIds: [],
		model: chatModel,
		modelIdx: 0,
		done: true,
		files: [file]
	};
	messages[id] = answer;
	link(id);
	return { messages, currentId: id };
}
