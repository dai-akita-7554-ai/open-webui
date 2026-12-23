import { vaultRequest } from '$lib/apis/vault';
import type { Unlock } from '$lib/encryption/vault';
import { captureSession } from '$lib/stores/session';
import type { WritingFallback } from './notice';
import { analysisSamples, examples } from './styles';
import { loadProfiles } from './storage';

export type WritingContext = { owner: string; model: string; session?: Unlock };

async function infer(
	{ owner, model, session }: WritingContext,
	purpose: 'analyze' | 'restyle',
	input: Record<string, unknown>,
	signal: AbortSignal
) {
	if (!model) throw Error('ローカルモデルを1つ選んでください。');
	const current = captureSession();
	const timeout = AbortSignal.timeout(180000);
	const request = AbortSignal.any([signal, timeout]);
	try {
		const result = await vaultRequest<{ content: string; partial?: boolean }>(
			'writing/' + purpose,
			'POST',
			{ owner, model, proof: session?.proof, ...input },
			request
		);
		request.throwIfAborted();
		if (!current()) throw Error();
		return result;
	} catch (e) {
		signal.throwIfAborted();
		if (timeout.aborted) throw Error('時間切れです。しばらく待ってからもう一度お試しください。');
		throw Error(
			'文体を処理できませんでした。利用可能なローカルモデルとログイン状態を確認してください。'
		);
	}
}

export async function analyzeStyle(
	context: WritingContext,
	samples: string[],
	signal: AbortSignal
) {
	const result = await infer(context, 'analyze', { samples: analysisSamples(samples) }, signal);
	return result.content;
}

// The encrypted composer has already finished inference, search and tool execution.
// Only the final prose and selected references are needed for this isolated request.
export async function styleAnswer(
	context: WritingContext,
	selected: string,
	answer: string,
	answerId: string,
	signal: AbortSignal
): Promise<{ content: string; fallback?: WritingFallback }> {
	signal.throwIfAborted();
	if (!selected || !answer.trim()) return { content: answer };
	const original = { content: answer, fallback: 'full' } as const;
	if (answer.length > 32000 || /<\/?(?:details|think|tool_call|tool_response)\b/i.test(answer))
		return original;
	const current = captureSession();
	try {
		const { profiles, owner } = await loadProfiles(context.session, signal);
		signal.throwIfAborted();
		const profile = profiles.find((p) => p.id === selected);
		if (!current() || owner !== context.owner || !profile) return original;
		const useSamples = profile.useSamples === true;
		const samples = useSamples ? examples(profile.samples, answer) : [];
		if (!profile.rules.trim() && !samples.length) return { content: answer };
		const result = await infer(
			context,
			'restyle',
			{
				answer,
				answer_id: answerId,
				rules: profile.rules,
				use_samples: useSamples,
				samples
			},
			signal
		);
		if (!result?.content?.trim() || result.content === answer) return original;
		return { content: result.content, fallback: result.partial ? 'partial' : undefined };
	} catch {
		signal.throwIfAborted();
		// Missing profile, denied model access, timeout or an invalid reply.
		return original;
	}
}
