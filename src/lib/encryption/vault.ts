import { argon2id } from 'hash-wasm';

export type Envelope = { format: 1; salt: string; password: string; recovery: string };
export type Unlock = { key: CryptoKey; proof: string; owner: string };
const encoder = new TextEncoder();

export function encode(bytes: Uint8Array): string {
	const native = bytes as Uint8Array & { toBase64?: () => string };
	if (native.toBase64) return native.toBase64();
	const chunks: string[] = [];
	for (let i = 0; i < bytes.length; i += 8192) {
		chunks.push(String.fromCharCode(...bytes.subarray(i, i + 8192)));
	}
	return btoa(chunks.join(''));
}

export function decode(value: string) {
	const native = Uint8Array as typeof Uint8Array & {
		fromBase64?: (s: string) => Uint8Array<ArrayBuffer>;
	};
	if (native.fromBase64) return native.fromBase64(value);
	const binary = atob(value);
	const bytes = new Uint8Array(binary.length);
	for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
	return bytes;
}

async function importKey(raw: Uint8Array) {
	return crypto.subtle.importKey('raw', new Uint8Array(raw), 'AES-GCM', false, [
		'encrypt',
		'decrypt'
	]);
}

async function derive(password: string, salt: string) {
	const bytes = await argon2id({
		password,
		salt: decode(salt),
		iterations: 3,
		parallelism: 4,
		memorySize: 65536,
		hashLength: 32,
		outputType: 'binary'
	});
	try {
		return await importKey(bytes);
	} finally {
		bytes.fill(0);
	}
}

function context(parts: (string | number)[]) {
	return encoder.encode(JSON.stringify(['open-webui-vault', 1, ...parts]));
}

async function seal(key: CryptoKey, aad: Uint8Array, bytes: Uint8Array) {
	const iv = crypto.getRandomValues(new Uint8Array(12));
	const encrypted = await crypto.subtle.encrypt(
		{ name: 'AES-GCM', iv, additionalData: new Uint8Array(aad) },
		key,
		new Uint8Array(bytes)
	);
	const packet = new Uint8Array(iv.length + encrypted.byteLength);
	packet.set(iv);
	packet.set(new Uint8Array(encrypted), iv.length);
	return encode(packet);
}

async function open(key: CryptoKey, aad: Uint8Array, value: string) {
	const packet = decode(value);
	const raw = await crypto.subtle.decrypt(
		{ name: 'AES-GCM', iv: packet.slice(0, 12), additionalData: new Uint8Array(aad) },
		key,
		packet.subarray(12)
	);
	return new Uint8Array(raw);
}

async function unwrap(owner: string, envelope: Envelope, secret: string, recovery: boolean) {
	if (envelope.format !== 1) throw new Error('Unknown encryption format');
	const kind = recovery ? 'recovery' : 'password';
	const key = recovery
		? await importKey(decode(secret.trim()))
		: await derive(secret, envelope.salt);
	return open(key, context([owner, kind]), envelope[kind]);
}

async function session(owner: string, raw: Uint8Array): Promise<Unlock> {
	// This per-key write credential cannot decrypt records. The server stores only its digest.
	const digest = await crypto.subtle.digest('SHA-256', new Uint8Array(raw));
	const proof = Array.from(new Uint8Array(digest), (v) => v.toString(16).padStart(2, '0')).join('');
	return { owner, key: await importKey(raw), proof };
}

export async function unlock(owner: string, envelope: Envelope, secret: string) {
	const raw = await unwrap(owner, envelope, secret, false);
	try {
		return await session(owner, raw);
	} finally {
		raw.fill(0);
	}
}

export async function prepareKeys(
	owner: string,
	password: string,
	previous?: { envelope: Envelope; secret: string; recovery: boolean }
) {
	if (password.length < 12) throw new Error('Use at least 12 characters.');
	const raw = previous
		? await unwrap(owner, previous.envelope, previous.secret, previous.recovery)
		: crypto.getRandomValues(new Uint8Array(32));
	const recovery = crypto.getRandomValues(new Uint8Array(32));
	try {
		const salt = encode(crypto.getRandomValues(new Uint8Array(16)));
		const envelope: Envelope = {
			format: 1,
			salt,
			password: await seal(await derive(password, salt), context([owner, 'password']), raw),
			recovery: await seal(await importKey(recovery), context([owner, 'recovery']), raw)
		};
		return { envelope, recovery: encode(recovery), session: await session(owner, raw) };
	} finally {
		raw.fill(0);
		recovery.fill(0);
	}
}

export type Ref = { kind: 'chat' | 'file' | 'doc' | 'block' | 'vectors' | 'excerpt'; id: string };
type Field = 'label' | 'payload' | 'search';

export function encryptField(
	unlocked: Unlock,
	ref: Ref,
	revision: number,
	field: Field,
	value: unknown
) {
	return seal(
		unlocked.key,
		context([unlocked.owner, ref.kind, ref.id, revision, field]),
		encoder.encode(JSON.stringify(value))
	);
}

export async function decryptField(
	unlocked: Unlock,
	ref: Ref,
	revision: number,
	field: Field,
	value: string
) {
	const bytes = await open(
		unlocked.key,
		context([unlocked.owner, ref.kind, ref.id, revision, field]),
		value
	);
	return JSON.parse(new TextDecoder().decode(bytes));
}

export function sealChunk(
	session: Unlock,
	id: string,
	index: number,
	size: number,
	bytes: Uint8Array
) {
	return seal(session.key, context([session.owner, 'attachment', id, index, size]), bytes);
}

export function openChunk(
	session: Unlock,
	id: string,
	index: number,
	size: number,
	packet: string
) {
	return open(session.key, context([session.owner, 'attachment', id, index, size]), packet);
}
