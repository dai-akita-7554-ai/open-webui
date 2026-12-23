import { vaultRequest } from '$lib/apis/vault';
import type { Unlock } from '$lib/encryption/vault';
import { captureSession } from '$lib/stores/session';
import { analysisSamples, examples, writingHistory } from './styles';
import { loadProfiles } from './storage';

export type WritingContext = { owner: string; model: string; session?: Unlock };

async function infer(
	{ owner, model, session }: WritingContext,
	purpose: 'analyze' | 'draft',
	input: Record<string, unknown>,
	signal: AbortSignal
) {
	if (!model) throw Error('ローカルモデルを1つ選んでください。');
	const current = captureSession();
	const timeout = AbortSignal.timeout(180000);
	const request = AbortSignal.any([signal, timeout]);
	try {
		const { content } = await vaultRequest<{ content: string }>(
			'writing/' + purpose,
			'POST',
			{ owner, model, proof: session?.proof, ...input },
			request
		);
		request.throwIfAborted();
		if (!current()) throw Error();
		return content;
	} catch (e) {
		signal.throwIfAborted();
		if (timeout.aborted) throw Error('時間切れです。しばらく待ってからもう一度お試しください。');
		throw Error(
			'文体を処理できませんでした。利用可能なローカルモデルとログイン状態を確認してください。'
		);
	}
}

export function analyzeStyle(context: WritingContext, samples: string[], signal: AbortSignal) {
	return infer(context, 'analyze', { samples: analysisSamples(samples) }, signal);
}

export async function writeDraft(
	context: WritingContext,
	selected: string,
	history: Parameters<typeof writingHistory>[0],
	answerId: string,
	signal: AbortSignal
) {
	// Recheck after edits or deletion in another tab. Never silently submit through ordinary tools.
	const messages = writingHistory(history);
	const current = captureSession();
	const { profiles, owner } = await loadProfiles(context.session, signal);
	signal.throwIfAborted();
	const profile = profiles.find((p) => p.id === selected);
	if (!current() || owner !== context.owner || !profile)
		throw Error('文体を読み込めません。文体を選び直してください。');
	return infer(
		context,
		'draft',
		{
			messages,
			answer_id: answerId,
			rules: profile.rules,
			samples: examples(profile.samples, messages.at(-1)!.content)
		},
		signal
	);
}
