type PostPart = { text: string; target?: number; url?: string };

function externalLink(raw: string, standalone: boolean): PostPart | undefined {
	let text = standalone ? raw : raw.replace(/[.,!?'”’]+$/, '');
	if (!standalone && text.endsWith(')') && !text.includes('(')) text = text.slice(0, -1);
	if (/[\p{Cc}\p{Cf}\\]/u.test(text) || /^https?:\/\/\//i.test(text)) return;
	try {
		const url = new URL(text);
		if (url.username || url.password || !['http:', 'https:'].includes(url.protocol)) return;
		return { text, url: url.href };
	} catch {
		return;
	}
}

// Keep punctuation and invalid references as plain text. Never parse a post as HTML.
export function postParts(body: string, count: number) {
	const parts: PostPart[] = [];
	let start = 0;
	for (const match of body.matchAll(/>>[0-9]+|\bhttps?:\/\/[^\s<>"「」『』【】（）、。！？]+/gi)) {
		const text = match[0];
		let part: PostPart | undefined;
		if (text.startsWith('>>')) {
			const n = Number(text.slice(2));
			if (n > 0 && n <= count) part = { text, target: n };
		} else {
			const after = match.index + text.length;
			const standalone =
				(match.index === 0 || body[match.index - 1] === '\n') &&
				(after === body.length || body[after] === '\n');
			part = externalLink(text, standalone);
		}
		if (!part) continue;
		if (match.index > start) parts.push({ text: body.slice(start, match.index) });
		parts.push(part);
		start = match.index + part.text.length;
	}
	if (start < body.length) parts.push({ text: body.slice(start) });
	return parts;
}

export function positiveId(value: string | null) {
	if (!value || !/^[1-9][0-9]*$/.test(value)) return 0;
	const n = Number(value);
	return Number.isSafeInteger(n) ? n : 0;
}
