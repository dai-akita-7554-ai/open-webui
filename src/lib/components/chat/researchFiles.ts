type Attachment = {
	type: string;
	id?: string;
	user_id?: string;
	itemId?: string;
	content?: string;
	status?: string;
	url?: string;
	content_type?: string;
	file?: { data?: { content?: string } };
};
type Turn = { role: string; user_id?: string; files?: Attachment[] };

// Work from the selected branch, intersecting older uploads with the files still
// enabled in chat controls. Never use outputs, knowledge selections or other users' turns.
export function researchFiles(turns: Turn[], retained: Attachment[], owner: string) {
	const ids = new Set<string>();
	const pages = new Map<string, string>();
	const selected = new Set(retained.map((f) => f.id || f.url).filter(Boolean));
	let images = 0;
	for (const [index, turn] of turns.entries()) {
		if (turn.role !== 'user' || (turn.user_id && turn.user_id !== owner)) continue;
		for (const file of turn.files ?? []) {
			if (file.type === 'image' || file.content_type?.startsWith('image/')) {
				images++;
				continue;
			}
			if (index < turns.length - 1 && !selected.has(file.id || file.url)) continue;
			// The Files picker stamps our own upload ID as its URL. A knowledge
			// selection can be processed too, but has no such upload provenance.
			if (
				file.status === 'processed' &&
				file.type === 'file' &&
				file.id &&
				file.user_id === owner &&
				file.url === file.id
			)
				ids.add(file.id);
			if (file.status !== 'uploaded') continue;
			if (
				file.type === 'text' &&
				!file.url &&
				file.itemId &&
				file.id &&
				typeof file.content === 'string' &&
				file.content.trim()
			)
				pages.set(file.id, file.content);
			if (file.type === 'file' && file.id) ids.add(file.id);
			if (file.type === 'text' && file.url && /^https?:\/\//i.test(file.url)) {
				const text = file.file?.data?.content;
				if (typeof text === 'string' && text.trim()) pages.set(file.url, text);
			}
		}
	}
	return { ids: [...ids], pages: [...pages.values()], images };
}
