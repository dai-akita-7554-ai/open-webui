<script lang="ts">
	import { getContext, onDestroy } from 'svelte';
	const i18n: any = getContext('i18n');
	let terms: string[] = [];
	let round = 1;
	let allowThread = true;
	let dialog: HTMLDialogElement;
	let answer: ((decision: 'cancel' | 'once' | 'thread') => void) | undefined;
	function choose(decision: 'cancel' | 'once' | 'thread') {
		dialog?.close();
		answer?.(decision);
		answer = undefined;
		terms = [];
	}
	export function ask(queries: string[], index: number, allow = true) {
		allowThread = allow;
		round = index;
		terms = queries;
		return new Promise<'cancel' | 'once' | 'thread'>((resolve) => {
			answer = resolve;
			dialog.showModal();
		});
	}
	onDestroy(() => choose('cancel'));
</script>

<dialog
	bind:this={dialog}
	aria-labelledby="search-consent"
	class="m-auto p-6 max-w-lg rounded-2xl text-base-900 dark:text-base-50 dark:bg-base-900 backdrop:bg-black/50"
	on:cancel|preventDefault={() => choose('cancel')}
>
	<p class="text-sm mb-2">{$i18n.t('vault.confirmRound', { round })}</p>
	<h2
		id="search-consent"
		class="max-h-[40dvh] overflow-auto text-lg font-semibold break-words whitespace-pre-wrap"
	>
		{$i18n.t('vault.ask', { terms: terms.map((t) => '"' + t + '"').join('、') })}
	</h2>
	<p class="text-sm my-4">{$i18n.t('vault.external')}</p>
	<div class="flex flex-wrap gap-2">
		<button class="p-2 rounded-lg border" on:click={() => choose('cancel')}
			>{$i18n.t('Cancel')}</button
		>
		<button class="py-2 px-4 rounded-lg bg-blue-600 text-white" on:click={() => choose('once')}
			>OK</button
		>
		{#if allowThread}<button class="p-2 rounded-lg border" on:click={() => choose('thread')}
				>{$i18n.t('vault.acceptThread')}</button
			>
		{/if}
	</div>
</dialog>
