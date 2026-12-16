import type { ChatMessage, History } from './history';
import type { Source } from './web';

// Numbers are one-based within a single request. Never search earlier turns by index.
export function answerSources(message: ChatMessage, history: History): Source[] {
	if (message.role !== 'assistant' || message.python || !message.parentId) return [];
	const parent = history.messages[message.parentId];
	if (parent?.role !== 'user') return [];
	return parent.research?.sources ?? [];
}

export function webAddress(value: string) {
	if (!/^https?:\/\/[^/\\\s]/i.test(value) || /[\s\\\u0000-\u001f\u007f]/.test(value)) return '';
	try {
		const url = new URL(value);
		return url.username || url.password ? '' : url.href;
	} catch {
		return '';
	}
}

export function citationParts(text: string, sources: Source[]) {
	const parts: { text: string; index?: number }[] = [];
	let cursor = 0;
	for (const match of text.matchAll(/\[(\d+(?:\s*[,、，]\s*\d+)*)\]|【(\d+)】/g)) {
		const ids = (match[1] ?? match[2]).split(/\s*[,、，]\s*/);
		if (match.index > cursor) parts.push({ text: text.slice(cursor, match.index) });
		for (const id of ids) {
			const index = Number(id) - 1;
			const label = ids.length === 1 ? match[0] : '[' + id + ']';
			parts.push(sources[index] ? { text: label, index } : { text: label });
		}
		cursor = match.index + match[0].length;
	}
	if (cursor < text.length) parts.push({ text: text.slice(cursor) });
	return parts;
}
