// Optional per-device cache. Only authenticated ciphertext is written to IndexedDB.
import { encryptField, decryptField, type Unlock, type Ref } from './vault';

async function cache<T>(
	mode: IDBTransactionMode,
	action: (store: IDBObjectStore) => IDBRequest<T>
) {
	const request = indexedDB.open('encrypted-search-v1', 1);
	request.onupgradeneeded = () => request.result.createObjectStore('packets');
	const db = await new Promise<IDBDatabase>((resolve, reject) => {
		request.onsuccess = () => resolve(request.result);
		request.onerror = () => reject(request.error);
	});
	try {
		return await new Promise<T>((resolve, reject) => {
			const tx = db.transaction('packets', mode);
			const req = action(tx.objectStore('packets'));
			tx.oncomplete = () => resolve(req.result);
			tx.onabort = () => reject(tx.error);
		});
	} finally {
		db.close();
	}
}

function key(session: Unlock, ref: Ref) {
	return [session.owner, ref.kind, ref.id];
}
export async function discard(session: Unlock, ref: Ref) {
	await cache('readwrite', (s) => s.delete(key(session, ref))).catch(() => {});
}

export async function cached<T>(
	session: Unlock,
	ref: Ref & { revision: number },
	load: () => Promise<T>,
	signal: AbortSignal
): Promise<T> {
	const id = key(session, ref);
	const packet = await cache('readonly', (s) => s.get(id)).catch(() => null);
	signal.throwIfAborted();
	if (typeof packet === 'string') {
		try {
			return await decryptField(session, ref, ref.revision, 'search', packet);
		} catch {
			/* stale revision, rotated key or corrupt entry */
		}
	}
	const value = await load();
	signal.throwIfAborted();
	const encrypted = await encryptField(session, ref, ref.revision, 'search', value);
	signal.throwIfAborted();
	await cache('readwrite', (s) => s.put(encrypted, id)).catch(() => {});
	return value;
}
