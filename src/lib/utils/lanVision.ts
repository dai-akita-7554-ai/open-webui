import type { ChatMessage } from '$lib/encryption/history';

export const visionModel = 'Qwen3.5-122B-A10B';
export const maxImages = 4;
export const imageTypes = ['image/jpeg', 'image/png', 'image/webp', 'image/gif'];
export const imageName = (name: string) => /\.(jpe?g|png|webp|gif)$/i.test(name);

export async function checkImage(file: File, mb: number, t: (key: string) => string) {
	if (!imageTypes.includes(file.type)) throw Error(t('vision.invalid'));
	if (file.size > mb * 1e6) throw Error(t('vault.tooLarge') + ' ' + mb + ' MB');
	const url = URL.createObjectURL(file);
	try {
		const image = new Image();
		image.src = url;
		await image.decode();
		const { naturalWidth: w, naturalHeight: h } = image;
		if (!w || !h || w * h > 40_000_000 || Math.max(w, h) > 32768) throw Error();
	} catch {
		throw Error(t('vision.invalid'));
	} finally {
		URL.revokeObjectURL(url);
	}
}

// Select only the active branch's latest user images. Never resolve unrelated files.
export function priorImages(
	history: ChatMessage[],
	files: { id: string; label: string }[],
	remaining: number
) {
	const labels = new Map(files.map((e) => [e.id, e.label]));
	const refs = history.flatMap((message) =>
		message.role === 'user' && !message.pythonMode
			? (message.files ?? []).flatMap((file) => {
					const id = file.id ?? file.file?.id;
					return id && imageName(labels.get(id) ?? '') ? [{ message, id }] : [];
				})
			: []
	);
	return remaining > 0 ? refs.slice(-remaining) : [];
}
