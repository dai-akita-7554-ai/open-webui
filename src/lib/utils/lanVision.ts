import type { ChatMessage } from '$lib/encryption/history';

export const visionModel = 'Qwen3.5-122B-A10B';
export const maxImages = 32;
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

// Limit the size of a single JSON request containing up to 32 inline images.
// Keep the uploaded original intact. Only resize the in-memory inference copy.
export async function inlineImage(file: File, proof = '', signal?: AbortSignal): Promise<Blob> {
	if (file.size <= 8_000_000) return file;
	// Give OCR the original before shrinking the inference copy. Older servers still work.
	try {
		const { prepareInlineImage } = await import('$lib/apis/imageOCR');
		return await prepareInlineImage(file, proof, signal);
	} catch {
		signal?.throwIfAborted();
	}
	const bitmap = await createImageBitmap(file);
	const canvas = document.createElement('canvas');
	try {
		const scale = Math.min(1, 2048 / Math.max(bitmap.width, bitmap.height));
		canvas.width = Math.max(1, Math.round(bitmap.width * scale));
		canvas.height = Math.max(1, Math.round(bitmap.height * scale));
		const ctx = canvas.getContext('2d');
		if (!ctx) throw Error('Canvas unavailable');
		ctx.fillStyle = 'white';
		ctx.fillRect(0, 0, canvas.width, canvas.height);
		ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
		return await new Promise<Blob>((resolve, reject) =>
			canvas.toBlob(
				(blob) => (blob ? resolve(blob) : reject(Error('Image encoding failed'))),
				'image/jpeg',
				0.95
			)
		);
	} finally {
		bitmap.close();
		canvas.width = canvas.height = 0;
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
