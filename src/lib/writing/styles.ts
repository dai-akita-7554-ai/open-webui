import { keywords } from '$lib/encryption/rank';

export type StyleProfile = {
	id: string;
	name: string;
	description: string;
	samples: string[];
	rules: string;
};

export const LIMITS = {
	profiles: 30,
	name: 48,
	description: 300,
	samples: 150,
	sample: 8000,
	rules: 3000,
	bytes: 2_000_000
};

export function validateProfiles(profiles: StyleProfile[]) {
	if (!Array.isArray(profiles) || profiles.length > LIMITS.profiles)
		throw Error('文体は30件まで保存できます。');
	const ids = new Set<string>();
	const names = new Set(['標準']);
	for (const { id, name, description, samples, rules } of profiles) {
		if (typeof id !== 'string' || !/^[a-zA-Z0-9_-]{1,64}$/.test(id) || ids.has(id))
			throw Error('文体の識別子が不正です。');
		ids.add(id);
		if (typeof name !== 'string' || !name.trim() || name.length > LIMITS.name)
			throw Error('文体名を48文字以内で入力してください。');
		const key = name.trim().normalize('NFKC').toLowerCase();
		if (names.has(key)) throw Error('「標準」や登録済みの名前は使えません。');
		names.add(key);
		if (typeof description !== 'string' || description.length > LIMITS.description)
			throw Error('説明は300文字以内で入力してください。');
		if (typeof rules !== 'string' || rules.length > LIMITS.rules)
			throw Error('文体の特徴は3000文字以内で入力してください。');
		if (
			!Array.isArray(samples) ||
			samples.length > LIMITS.samples ||
			samples.some((s) => typeof s !== 'string' || !s.trim() || s.length > LIMITS.sample)
		)
			throw Error('サンプルは1件1〜8000文字で150件まで登録できます。');
		if (!samples.length && !rules.trim()) throw Error('サンプルか文体の特徴を入力してください。');
	}
	if (new TextEncoder().encode(JSON.stringify(profiles)).length > LIMITS.bytes)
		throw Error('文体全体で2 MBを超えています。サンプルを減らしてください。');
}

// Rank on the device. Rare matching bigrams (e.g. 納期) count more than common greetings.
export function examples(samples: string[], question: string) {
	const terms = new Set(keywords(question));
	const frequency = new Map<string, number>();
	const rows = samples.map((text) => {
		const words = keywords(text);
		const matches = words.filter((w) => terms.has(w));
		for (const w of matches) frequency.set(w, (frequency.get(w) ?? 0) + 1);
		return { text, matches, size: words.length };
	});
	return rows
		.map(({ text, matches, size }) => ({
			text,
			score:
				matches.reduce((sum, w) => sum + Math.log(1 + rows.length / frequency.get(w)!), 0) /
				Math.sqrt(50 + size)
		}))
		.sort((a, b) => b.score - a.score)
		.slice(0, 3)
		.map(({ text }) => excerpt(text, 1600));
}

// Preserve the opening and sign-off. Do not cut through surrogate pairs.
function excerpt(text: string, size: number) {
	if (text.length <= size) return text;
	const half = Math.floor((size - 3) / 2);
	return (
		text.slice(0, half).replace(/[\uD800-\uDBFF]$/, '') +
		'\n…\n' +
		text.slice(-half).replace(/^[\uDC00-\uDFFF]/, '')
	);
}

export function analysisSamples(samples: string[]) {
	const size = Math.floor(24000 / samples.length);
	return samples.map((s) => excerpt(s, size));
}

type Turn = { role: string; content: unknown };

export function writingHistory(history: Turn[]) {
	const messages: { role: string; content: string }[] = [];
	let remaining = 32000;
	for (const { role, content } of history.slice().reverse()) {
		if (!['user', 'assistant'].includes(role) || typeof content !== 'string' || !content.trim())
			continue;
		if (content.length > remaining || messages.length >= 20) break;
		messages.unshift({ role, content });
		remaining -= content.length;
	}
	if (!messages.length || messages.at(-1)?.role !== 'user')
		throw Error('依頼を32000文字以内の文章で入力してください。');
	return messages;
}
