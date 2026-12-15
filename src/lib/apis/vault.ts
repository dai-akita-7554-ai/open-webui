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

export async function vaultRequest<T>(
	endpoint: string,
	method = 'GET',
	body?: unknown,
	signal?: AbortSignal
): Promise<T> {
	const response = await fetch(WEBUI_API_BASE_URL + '/vault/' + endpoint, {
		method,
		headers: { Authorization: 'Bearer ' + localStorage.token, 'Content-Type': 'application/json' },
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
	return response.json();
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
	source_hash?: string
) {
	const label = await encryptField(session, ref, revision + 1, 'label', title);
	const payload = await encryptField(session, ref, revision + 1, 'payload', value);
	return vaultRequest<{ revision: number }>('records/' + path(ref), 'PUT', {
		proof: session.proof,
		revision,
		label,
		payload,
		source_hash
	});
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
			const label = ref.kind === 'chat' ? value.title : value.filename;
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
