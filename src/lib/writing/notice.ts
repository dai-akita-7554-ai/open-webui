import { toast } from 'svelte-sonner';

export type WritingFallback = 'partial' | 'full';

// Keep notices out of the answer, copied text and the next prompt.
export function notifyWritingFallback(fallback: unknown) {
	if (fallback !== 'partial' && fallback !== 'full') return;
	toast.warning(
		fallback === 'partial'
			? '一部に文体を適用できなかったため、その部分は元の回答を表示しています。'
			: '文体を適用できなかったため、元の回答を表示しています。',
		{ duration: 8000 }
	);
}
