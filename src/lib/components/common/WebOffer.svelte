<script lang="ts">
	import { getContext, onDestroy } from 'svelte';
	import { toast } from 'svelte-sonner';
	import { searchRound, vaultRequest } from '$lib/apis/vault';
	import type { Limits } from '$lib/encryption/limits';
	import { researchWeb, type ResearchInput, type RoundResult } from '$lib/encryption/research';
	import { searchIntent, type Choice } from '$lib/encryption/webAdvice';
	import WebConsent from '../vault/WebConsent.svelte';
	import { config, user } from '$lib/stores';

	const i18n: any = getContext('i18n');
	export let proof: string | undefined = undefined;
	let dialog: HTMLDialogElement;
	let consent: WebConsent;
	let finish: ((choice: Choice) => void) | undefined;
	let stage = '';
	function choose(choice: Choice) {
		dialog?.close();
		finish?.(choice);
		finish = undefined;
	}
	onDestroy(() => choose('offline'));
	export function available() {
		return !!(
			$config?.features?.guided_web_search &&
			$config?.features?.enable_web_search &&
			($user?.role === 'admin' || $user?.permissions?.features?.web_search)
		);
	}
	function plan<T>(model: string, purpose: string, prompt: string, signal: AbortSignal) {
		return proof
			? vaultRequest<T>(
					'infer',
					'POST',
					{ proof, model, purpose, messages: [{ role: 'user', content: prompt }] },
					signal
				)
			: vaultRequest<T>('standard-plan', 'POST', { model, purpose, prompt }, signal);
	}
	export async function decide(
		question: string,
		model: string,
		privateInput: boolean,
		signal: AbortSignal,
		fallback = false
	): Promise<Choice> {
		const intent = searchIntent(question, privateInput);
		if (intent === 'never') return 'offline';
		if (!available() || (!fallback && intent === 'skip')) return 'skip';
		if (!fallback && intent === 'ask-model') {
			try {
				const { recommend } = await plan<{ recommend: boolean }>(
					model,
					'web_advice',
					question,
					signal
				);
				if (!recommend) return 'skip';
			} catch {
				signal.throwIfAborted();
				return 'skip';
			}
		}
		signal.throwIfAborted();
		if (finish) return 'offline';
		const cancel = () => choose('offline');
		signal.addEventListener('abort', cancel, { once: true });
		try {
			return await new Promise<Choice>((resolve) => {
				finish = resolve;
				dialog.showModal();
			});
		} finally {
			signal.removeEventListener('abort', cancel);
		}
	}
	export async function collect(
		question: string,
		model: string,
		signal: AbortSignal,
		enabled: boolean,
		once: boolean,
		remember: boolean,
		onRemember: () => void,
		urls: string[] = [],
		settings?: Limits,
		onProgress?: (s: string) => void,
		input?: ResearchInput
	) {
		const limits = settings ?? (await vaultRequest<Limits>('limits', 'GET', undefined, signal));
		const runLocal = <T,>(operation: string, text: string) =>
			vaultRequest<T>(
				'research-local',
				'POST',
				{ proof, model, operation, text, document: !!input?.documents.length },
				signal
			);
		let label = '';
		const show = (text: string) => {
			if (signal.aborted) return;
			if (onProgress) onProgress(text);
			else stage = text;
		};
		try {
			return await researchWeb({
				input,
				local: {
					measure: (text) => runLocal<{ context: number; tokens: number | null }>('measure', text),
					infer: async (operation, text) =>
						(await runLocal<{ content: string }>(operation, text)).content
				},
				question,
				urls,
				web: { enabled, remember: !once && remember },
				limits,
				signal,
				plan: async (prompt) =>
					(await plan<{ content: string }>(model, 'web_queries', prompt, signal)).content,
				ask: (terms, round, material, selectSubset) =>
					consent.ask(terms, round, !once && !material, material, signal, selectSubset),
				remember: onRemember,
				search: (request, abort) => {
					const attempted = new Set<string>();
					return searchRound<RoundResult>(
						proof ? 'web' : 'standard-web',
						proof ? { proof, ...request } : request,
						abort,
						(provider, query) => {
							const fallback = provider === 'DuckDuckGo' && attempted.has(query);
							attempted.add(query);
							const route = fallback ? 'Tavily → DuckDuckGo' : provider;
							const term = Array.from(query).slice(0, 60).join('');
							show(label + ' · ' + route + '「' + term + (term === query ? '' : '…') + '」');
						}
					);
				},
				progress: (key, round, count, part, parts) => {
					label = $i18n.t('vault.' + key, { round, count, part, parts });
					show(label);
				},
				warn: (key) => toast.warning($i18n.t('vault.' + key)),
				message: (key) => $i18n.t('vault.' + key)
			});
		} finally {
			stage = '';
		}
	}
</script>

<dialog
	bind:this={dialog}
	data-testid="web-offer"
	aria-label={$i18n.t('webOffer.title')}
	class="m-auto w-[min(29rem,94vw)] rounded-2xl p-6 text-base-900 dark:text-base-50 dark:bg-base-900 backdrop:bg-black/50"
	on:cancel|preventDefault={() => choose('offline')}
>
	<h2 class="font-semibold text-lg">{$i18n.t('webOffer.title')}</h2>
	<p class="text-sm mt-3">{$i18n.t('webOffer.detail')}</p>
	{#if $config?.features?.tavily_fallback}
		<p class="text-sm mt-2">{$i18n.t('vault.searchProviders')}</p>
	{/if}
	{#if $config?.features?.enable_web_search_confirmation && $config.features.web_search_confirmation_content}
		<p class="text-sm mt-2">{$config.features.web_search_confirmation_content}</p>
	{/if}
	<div class="grid gap-2 mt-5">
		<button class="rounded-lg border p-2" on:click={() => choose('offline')}
			>{$i18n.t('webOffer.offline')}</button
		>
		<button class="rounded-lg bg-blue-600 text-white p-2" on:click={() => choose('once')}
			>{$i18n.t('webOffer.once')}</button
		>
		<button class="rounded-lg border p-2" on:click={() => choose('thread')}
			>{$i18n.t('webOffer.thread')}</button
		>
	</div>
</dialog>
<WebConsent bind:this={consent} />
{#if stage}<p
		role="status"
		class="fixed left-1/2 top-16 -translate-x-1/2 z-40 w-max max-w-[92vw] break-words rounded-xl shadow bg-white dark:bg-base-900 px-4 py-2 text-sm"
	>
		{stage}
	</p>{/if}
