// Preserve all text, including malformed and out-of-range references. Only numbers in this
// thread become links. Never render post bodies as HTML or initiate external requests.
export function postParts(body: string, count: number) {
	return body.split(/(>>[0-9]+)/).map((text, i) => {
		const n = i % 2 === 1 ? Number(text.slice(2)) : 0;
		return { text, target: n > 0 && n <= count ? n : null };
	});
}

export function positiveId(value: string | null) {
	if (!value || !/^[1-9][0-9]*$/.test(value)) return 0;
	const n = Number(value);
	return Number.isSafeInteger(n) ? n : 0;
}
