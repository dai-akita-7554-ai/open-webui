export type SearchRow = { id: string; role: string; text: string; time: number };
export type Filter = {
	query: string;
	title: boolean;
	user: boolean;
	assistant: boolean;
	from: string;
	until: string;
};
export function indexChat(value: any): SearchRow[] {
	const messages: any[] = Object.values(value.chat?.history?.messages ?? {});
	return messages
		.filter((m) => ['user', 'assistant'].includes(m.role))
		.map((m) => ({
			id: m.id,
			role: m.role,
			time: Number(m.timestamp ?? value.updated_at ?? value.created_at ?? 0),
			text:
				typeof m.content === 'string'
					? m.content
					: Array.isArray(m.content)
						? m.content.map((p: any) => p.text ?? '').join(' ')
						: ''
		}));
}
export function terms(query: string) {
	return [...new Set(query.trim().toLowerCase().split(/\s+/).filter(Boolean))];
}
export function match(rows: SearchRow[], filter: Filter) {
	const words = terms(filter.query);
	const start = filter.from ? Date.parse(filter.from + 'T00:00:00') : -Infinity;
	const end = filter.until ? Date.parse(filter.until + 'T23:59:59.999') : Infinity;
	return rows
		.filter((row) => {
			const t = row.time > 1e12 ? row.time : row.time * 1000;
			return filter[row.role as 'user' | 'assistant' | 'title'] && t >= start && t <= end;
		})
		.flatMap((row) => {
			const lower = row.text.toLowerCase();
			const positions = words.map((w) => lower.indexOf(w));
			if (positions.some((i) => i < 0)) return [];
			const start = Math.max(0, Math.min(0x7fffffff, ...positions) - 32);
			return [
				{ ...row, text: words.length ? row.text.slice(start, start + 150) : row.text.slice(0, 150) }
			];
		});
}
export function highlight(text: string, query: string) {
	const parts: { text: string; hit: boolean }[] = [];
	const words = terms(query);
	const lower = text.toLowerCase();
	let i = 0;
	while (i < text.length) {
		let pos = text.length;
		let word = '';
		for (const w of words) {
			const j = lower.indexOf(w, i);
			if (j !== -1 && (j < pos || (j === pos && w.length > word.length))) {
				pos = j;
				word = w;
			}
		}
		if (pos > i) parts.push({ text: text.slice(i, pos), hit: false });
		if (word) parts.push({ text: text.slice(pos, pos + word.length), hit: true });
		i = pos + word.length;
	}
	return parts;
}
