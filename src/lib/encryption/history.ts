import type { ImageOptions } from '$lib/apis/localImages';
import type { Source } from './web';

export type ChatMessage = {
	id: string;
	role: string;
	content: string;
	parentId: string | null;
	childrenIds: string[];
	files?: { id?: string; file?: { id?: string }; name?: string; automatic?: boolean }[];
	removedPdfs?: string[];
	model?: string;
	timestamp?: number;
	python?: string;
	pythonMode?: boolean;
	writingDraft?: boolean;
	localImage?: ImageOptions;
	urls?: string;
	research?: {
		queries: string[];
		sources: Source[];
		declined?: boolean;
		incomplete?: boolean;
		esaAnswer?: string;
		esaSummary?: string;
	};
};
export type History = { currentId: string | null; messages: Record<string, ChatMessage> };

export function branch(history?: History, leaf = history?.currentId) {
	const items: ChatMessage[] = [];
	const seen = new Set<string>();
	let id = leaf;
	while (id && history?.messages[id] && !seen.has(id)) {
		seen.add(id);
		items.push(history.messages[id]);
		id = history.messages[id].parentId;
	}
	return items.reverse();
}

// Derive siblings from parent IDs so older migrated records also work.
export function branches(history?: History) {
	const groups = new Map<string | null, string[]>();
	for (const m of Object.values(history?.messages ?? {})) {
		const key = m.parentId ?? null;
		if (!groups.has(key)) groups.set(key, []);
		groups.get(key)!.push(m.id);
	}
	return groups;
}

export function leafOf(groups: Map<string | null, string[]>, id: string) {
	const seen = new Set<string>();
	while (!seen.has(id)) {
		seen.add(id);
		const next = groups.get(id)?.at(-1);
		if (!next) break;
		id = next;
	}
	return id;
}
