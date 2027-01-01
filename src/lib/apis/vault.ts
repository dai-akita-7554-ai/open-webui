import { WEBUI_API_BASE_URL } from '$lib/constants';
import {
	decryptField,
	encryptField,
	type Ref,
	type Unlock,
	type Envelope
} from '$lib/encryption/vault';

export type VaultStatus = {
	version: number;
	required?: boolean;
	envelope?: Envelope;
	migrating?: boolean;
};
export type Entry = Ref & {
	label: string;
	revision: number;
	updated_at?: number;
	cleaning?: boolean;
	source_hash?: string;
};

function path(ref: Ref) {
	return ref.kind + '/' + encodeURIComponent(ref.id);
}

async function vaultResponse(
	endpoint: string,
	method = 'GET',
	body?: unknown,
	signal?: AbortSignal
) {
	const response = await fetch(WEBUI_API_BASE_URL + '/vault/' + endpoint, {
		method,
		credentials: 'same-origin',
		headers: { 'Content-Type': 'application/json' },
		cache: 'no-store',
		signal,
		body: body === undefined ? undefined : JSON.stringify(body)
	});
	if (!response.ok) {
		const error = await response.json().catch(() => null);
		throw new Error(
			typeof error?.detail === 'string' ? error.detail : 'Storage error (' + response.status + ')'
		);
	}
	return response;
}

export async function vaultRequest<T>(
	endpoint: string,
	method = 'GET',
	body?: unknown,
	signal?: AbortSignal
): Promise<T> {
	return (await vaultResponse(endpoint, method, body, signal)).json();
}

// Provider events belong only to this authenticated request. Do not store
// terms or progress in a global store, a thread record or localStorage.
export async function searchRound<T>(
	endpoint: 'standard-web' | 'web',
	body: object,
	signal: AbortSignal,
	progress: (provider: string, query: string) => void
): Promise<T> {
	const response = await vaultResponse(endpoint, 'POST', { ...body, stream: true }, signal);
	if (!response.headers.get('content-type')?.includes('application/x-ndjson')) {
		return response.json();
	}
	const reader = response.body!.pipeThrough(new TextDecoderStream()).getReader();
	let buffer = '';
	try {
		while (true) {
			const { value, done } = await reader.read();
			signal.throwIfAborted();
			if (done) break;
			const lines = (buffer + value).split('\n');
			buffer = lines.pop()!;
			for (const line of lines) {
				const event = JSON.parse(line);
				if (event.result) return event.result;
				if (!['Tavily', 'DuckDuckGo'].includes(event.provider) || typeof event.query !== 'string')
					throw new Error('Web search failed');
				progress(event.provider, event.query);
			}
		}
		throw new Error('Incomplete search response');
	} finally {
		await reader.cancel().catch(() => {});
	}
}

export async function streamAnswer(
	body: Record<string, unknown>,
	signal: AbortSignal,
	update: (text: string) => void
): Promise<string> {
	const response = await vaultResponse('infer', 'POST', { ...body, stream: true }, signal);
	// Guide answers and non-streaming providers return the existing JSON envelope.
	if (!response.headers.get('content-type')?.includes('application/x-ndjson')) {
		const { content } = await response.json();
		if (typeof content !== 'string' || !content) throw new Error('Empty response');
		return content;
	}

	const reader = response.body!.pipeThrough(new TextDecoderStream()).getReader();
	let pending = '';
	let answer = '';
	try {
		while (true) {
			const { value, done } = await reader.read();
			if (done) break;
			pending += value;
			const lines = pending.split('\n');
			pending = lines.pop()!;
			for (const line of lines) {
				const event = JSON.parse(line);
				if (event.done && answer) return answer;
				if (typeof event.text !== 'string') throw new Error('Incomplete response');
				answer += event.text;
				update(answer);
			}
		}
		throw new Error('Incomplete response');
	} finally {
		await reader.cancel().catch(() => {});
	}
}

export async function listRecords(session: Unlock) {
	const records = await vaultRequest<Entry[]>('records');
	return Promise.all(
		records.map(async (item) => ({
			...item,
			label: await decryptField(session, item, item.revision, 'label', item.label)
		}))
	);
}

export async function readRecord(session: Unlock, ref: Ref, signal?: AbortSignal) {
	const row = await vaultRequest<Entry & { payload: string }>(
		'records/' + path(ref),
		'GET',
		undefined,
		signal
	);
	const value = await decryptField(session, ref, row.revision, 'payload', row.payload);
	const label = await decryptField(session, ref, row.revision, 'label', row.label);
	return { value, revision: row.revision, label };
}

export async function saveRecord(
	session: Unlock,
	ref: Ref,
	revision: number,
	title: string,
	value: unknown,
	source_hash?: string,
	signal?: AbortSignal
) {
	const label = await encryptField(session, ref, revision + 1, 'label', title);
	const payload = await encryptField(session, ref, revision + 1, 'payload', value);
	return vaultRequest<{ revision: number }>(
		'records/' + path(ref),
		'PUT',
		{ proof: session.proof, revision, label, payload, source_hash },
		signal
	);
}

export async function removeRecord(session: Unlock, entry: Entry) {
	return vaultRequest('records/' + path(entry), 'DELETE', {
		revision: entry.revision,
		proof: session.proof
	});
}

export async function migrate(session: Unlock, progress: (done: number, total: number) => void) {
	const pending = await vaultRequest<Ref[]>('legacy');
	const existing = new Map((await listRecords(session)).map((item) => [path(item), item]));
	const proof = session.proof;
	let done = existing.size - pending.filter((item) => existing.has(path(item))).length;
	const total = done + pending.length;
	progress(done, total);
	for (const ref of pending) {
		const endpoint = 'legacy/' + path(ref);
		const staged = existing.get(path(ref));
		let revision = staged?.revision ?? 0;
		if (!staged?.cleaning) {
			const source = await vaultRequest<{ value: any; source_hash: string }>(endpoint, 'POST', {
				proof
			});
			const { value, source_hash } = source;
			const label =
				ref.kind === 'styles' ? 'styles' : ref.kind === 'chat' ? value.title : value.filename;
			if (staged?.source_hash !== source_hash) {
				revision = (await saveRecord(session, ref, revision, label, value, source_hash)).revision;
			}
			const copy = await readRecord(session, ref);
			if (
				copy.revision !== revision ||
				copy.label !== label ||
				JSON.stringify(copy.value) !== JSON.stringify(value)
			) {
				throw new Error('Migration verification failed.');
			}
		} else {
			// A previous confirm reached durable file cleanup. Authenticate the saved copy again.
			await readRecord(session, ref);
		}
		await vaultRequest(endpoint + '/confirm', 'POST', { proof, revision });
		progress(++done, total);
	}
	await vaultRequest('finish', 'POST', { proof });
}
