<script lang="ts">
	import { getContext, onDestroy } from 'svelte';
	import { config } from '$lib/stores';
	import type { Approval, Decision } from '$lib/encryption/research';
	let approval: Approval | undefined;
	const i18n: any = getContext('i18n');
	let terms: string[] = [];
	let round = 1;
	let allowThread = true;
	let dialog: HTMLDialogElement;
	let queryList: HTMLOListElement;
	let answer: ((decision: Decision) => void) | undefined;
	let selected: number[] = [];
	$: selectable = approval === 'doi' || approval === 'doiLookup';
	function choose(decision: 'cancel' | 'once' | 'thread') {
		dialog?.close();
		answer?.(decision === 'once' && selectable ? selected : decision);
		answer = undefined;
		terms = [];
	}
	export async function ask(
		queries: string[],
		index: number,
		allow = true,
		material?: Approval,
		signal?: AbortSignal,
		selectSubset = false
	) {
		signal?.throwIfAborted();
		if (answer) return 'cancel' as const;
		approval = material;
		const abort = () => choose('cancel');
		signal?.addEventListener('abort', abort, { once: true });
		allowThread = allow;
		round = index;
		terms = queries;
		selected = selectSubset ? [] : terms.map((_, i) => i);
		try {
			return await new Promise<Decision>((resolve) => {
				answer = resolve;
				dialog.showModal();
				queryList.scrollTop = 0;
			});
		} finally {
			signal?.removeEventListener('abort', abort);
		}
	}
	onDestroy(() => choose('cancel'));
</script>

<dialog
	bind:this={dialog}
	class:selectable
	aria-labelledby="search-round"
	aria-describedby="search-consent search-disclosure"
	class="m-auto rounded-2xl text-base-900 dark:text-base-50 dark:bg-base-900 backdrop:bg-black/50"
	on:cancel|preventDefault={() => choose('cancel')}
>
	<h2 id="search-round" class="font-semibold">
		{$i18n.t(approval === 'urls' ? 'vault.confirmUrls' : 'vault.confirmRound', {
			round,
			total: terms.length
		})}
	</h2>
	<ol bind:this={queryList} id="search-consent" class="rounded-lg bg-base-50 dark:bg-base-800">
		{#each terms as term, i}
			<li class="whitespace-pre-wrap">
				{#if selectable}
					<label class="cursor-pointer"
						><input type="checkbox" value={i} bind:group={selected} class="mr-1" /><bdi>{term}</bdi
						></label
					>
				{:else}
					<bdi>{term}</bdi>
				{/if}
			</li>
		{/each}
	</ol>
	<p id="search-disclosure">
		{$i18n.t(
			approval === 'doi'
				? 'vault.confirmDOI'
				: approval === 'doiLookup'
					? 'vault.confirmDoiLookup'
					: approval === 'urls'
						? 'vault.urlPrivacy'
						: approval === 'keywords'
							? 'vault.confirmTerms'
							: 'vault.external'
		)}
		{#if $config?.features?.tavily_fallback && approval !== 'urls' && approval !== 'doi'}
			{$i18n.t('vault.searchProviders')}
		{/if}
	</p>
	<div class="actions">
		<button class="rounded-lg border" on:click={() => choose('cancel')}>{$i18n.t('Cancel')}</button>
		<button class="rounded-lg bg-blue-600 text-white" on:click={() => choose('once')}
			>{selectable && !selected.length ? $i18n.t('vault.skipDoiBatch') : 'OK'}</button
		>
		{#if allowThread}
			<button class="thread rounded-lg border" on:click={() => choose('thread')}
				>{$i18n.t('vault.acceptThread')}</button
			>
		{/if}
	</div>
</dialog>

<style>
	dialog[open] {
		display: grid;
		grid-template-columns: minmax(0, 1fr);
		grid-template-rows: auto minmax(1lh, 1fr) auto auto;
		width: 32rem;
		max-width: 96vw;
		max-height: calc(100dvh - 12px);
		padding: min(1.5rem, 4vw);
		gap: 0.75rem;
		line-height: 1.4;
		overflow-wrap: anywhere;
	}

	/* Only the query list shrinks as additional search terms arrive. */
	#search-consent {
		list-style: decimal inside;
		overflow-y: auto;
		overscroll-behavior: contain;
		padding: 0.75rem;
	}

	#search-disclosure {
		font-size: 0.875em;
	}

	.selectable #search-disclosure {
		max-height: 32dvh;
		overflow-y: auto;
	}

	h2,
	#search-disclosure,
	.thread {
		text-wrap: balance;
	}

	.actions {
		display: grid;
		grid-template-columns: repeat(2, minmax(0, 1fr));
		gap: 0.5rem;
	}

	button {
		min-height: 42px;
		padding: 0.5em;
	}

	.thread {
		grid-column: 1 / -1;
	}

	@media (max-height: 28rem), (max-width: 30rem) and (max-height: 36rem) {
		dialog[open] {
			padding: 8px;
			font-size: 0.875rem;
			line-height: 1.25;
		}

		dialog[open],
		.actions {
			gap: 4px;
		}

		#search-consent {
			padding: 4px;
		}

		button {
			padding-block: 3px;
		}
	}
</style>
