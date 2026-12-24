import { readRecord, saveRecord, vaultRequest } from '$lib/apis/vault';
import { encode, decode, encryptField, sealChunk, openChunk, type Unlock, type Ref } from './vault';

const BLOCK = 2_000_000;

export async function saveAttachment(
	session: Unlock,
	ref: Ref,
	file: File,
	progress: (percent: number) => void,
	signal?: AbortSignal
) {
	const metadata = { filename: file.name, meta: { content_type: file.type } };
	if (file.size <= BLOCK)
		return saveRecord(session, ref, 0, file.name, {
			...metadata,
			bytes: encode(new Uint8Array(await file.arrayBuffer()))
		});
	const endpoint = 'attachments/' + ref.id;
	const label = await encryptField(session, ref, 1, 'label', file.name);
	const manifest = await encryptField(session, ref, 1, 'payload', {
		...metadata,
		chunked: 1,
		size: file.size
	});
	try {
		for (let i = 0; i * BLOCK < file.size; i++) {
			signal?.throwIfAborted();
			const end = Math.min(file.size, (i + 1) * BLOCK);
			const bytes = new Uint8Array(await file.slice(i * BLOCK, end).arrayBuffer());
			const ciphertext = await sealChunk(session, ref.id, i, file.size, bytes);
			await vaultRequest(
				endpoint,
				'PUT',
				{
					proof: session.proof,
					position: i,
					size: file.size,
					ciphertext,
					...(end === file.size ? { label, manifest } : {})
				},
				signal
			);
			progress(Math.floor((100 * end) / file.size));
		}
		return { revision: 1 };
	} catch (e) {
		await vaultRequest(
			endpoint,
			'DELETE',
			{ proof: session.proof },
			AbortSignal.timeout(5000)
		).catch(() => {});
		throw e;
	}
}

export async function readAttachment(session: Unlock, ref: Ref, signal?: AbortSignal) {
	const { value } = await readRecord(session, ref, signal);
	const parts: BlobPart[] = [];
	if (value.chunked === 1) {
		const size = value.size;
		if (!Number.isSafeInteger(size) || size <= 0 || size > 500_000_000)
			throw Error('Invalid attachment size');
		for (let i = 0; i * BLOCK < size; i++) {
			signal?.throwIfAborted();
			const data = await vaultRequest<string>(
				'attachments/' + ref.id + '/' + i,
				'GET',
				undefined,
				signal
			);
			const bytes = await openChunk(session, ref.id, i, size, data);
			if (bytes.byteLength !== Math.min(size - i * BLOCK, BLOCK))
				throw Error('Incomplete attachment');
			parts.push(new Blob([bytes]));
		}
	} else parts.push(decode(value.bytes));
	return new File(parts, value.filename, { type: value.meta?.content_type || '' });
}
