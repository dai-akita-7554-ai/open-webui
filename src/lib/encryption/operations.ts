import type { Limits } from './limits';
export function uploadLimit(file: File, limits: Limits) {
	if (file.type.startsWith('image/') || /\.(png|jpg|jpeg|gif|webp)$/i.test(file.name))
		return limits.imageMB;
	if (file.type === 'application/pdf' || /\.pdf$/i.test(file.name)) return limits.pdfMB;
	if (/\.(csv|tsv|xls|xlsx|ods)$/i.test(file.name)) return limits.sheetMB;
	return limits.textMB;
}

export async function within<T>(
	seconds: number,
	parent: AbortSignal,
	work: (signal: AbortSignal) => Promise<T>
): Promise<T> {
	parent.throwIfAborted();
	const controller = new AbortController();
	const signal = controller.signal;
	const timer = setTimeout(
		() => controller.abort(new DOMException('Time limit reached', 'TimeoutError')),
		seconds * 1000
	);
	const abort = () => controller.abort(parent.reason);
	parent.addEventListener('abort', abort, { once: true });
	try {
		return await Promise.race([
			work(signal),
			new Promise<never>((_, reject) => {
				signal.addEventListener('abort', () => reject(signal.reason), { once: true });
			})
		]);
	} finally {
		clearTimeout(timer);
		parent.removeEventListener('abort', abort);
	}
}
