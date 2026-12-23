import { vaultRequest } from '$lib/apis/vault';
import { decryptField, encryptField, type Unlock } from '$lib/encryption/vault';
import { validateProfiles, type StyleProfile } from './styles';

const ref = { kind: 'styles', id: 'book' } as const;
type Stored = { owner: string; revision: number; payload: string | null };

export async function loadProfiles(session?: Unlock, signal?: AbortSignal) {
	try {
		const timeout = AbortSignal.timeout(45000);
		const { owner, revision, payload } = await vaultRequest<Stored>(
			'styles',
			'POST',
			{
				proof: session?.proof
			},
			signal ? AbortSignal.any([signal, timeout]) : timeout
		);
		if (session && owner !== session.owner) throw Error();
		const profiles: StyleProfile[] =
			payload === null
				? []
				: session
					? await decryptField(session, ref, revision, 'payload', payload)
					: JSON.parse(payload);
		validateProfiles(profiles);
		return { profiles, revision, owner };
	} catch {
		signal?.throwIfAborted();
		throw Error('文体を読み込めません。アカウントを確認し、画面を再読み込みしてください。');
	}
}

export async function saveProfiles(
	profiles: StyleProfile[],
	revision: number,
	owner: string,
	session?: Unlock
) {
	validateProfiles(profiles);
	if (session && session.owner !== owner) throw Error('アカウントを確認してください。');
	try {
		const payload = !profiles.length
			? null
			: session
				? await encryptField(session, ref, revision + 1, 'payload', profiles)
				: JSON.stringify(profiles);
		const saved = await vaultRequest<{ revision: number }>(
			'styles',
			'PUT',
			{
				owner,
				revision,
				payload,
				proof: session?.proof
			},
			AbortSignal.timeout(45000)
		);
		return saved.revision;
	} catch (error) {
		if (error instanceof Error && error.message.startsWith('Storage changed.'))
			throw Error('ほかの画面で文体が変更されました。画面を再読み込みしてください。');
		throw Error('文体を保存できません。保存の権限と接続を確認してください。');
	}
}
