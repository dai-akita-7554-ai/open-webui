<script lang="ts">
	import { getContext } from 'svelte';
	import { webAddress } from '$lib/encryption/citations';
	import type { Source } from '$lib/encryption/web';

	const i18n = getContext<any>('i18n');
	export let sources: Source[];
	let entries: HTMLDetailsElement[] = [];
	export function show(index: number) {
		const row = entries[index];
		if (!row) return;
		row.open = true;
		row.querySelector('summary')?.focus({ preventScroll: true });
		row.scrollIntoView({ block: 'nearest' });
	}
</script>

<section
	data-testid="vault-sources"
	class="mt-4 border-t border-base-200 dark:border-base-700 pt-3 text-sm"
	data-sveltekit-preload-data="off"
	data-sveltekit-preload-code="off"
>
	<h3 class="font-medium mb-1">{$i18n.t('vault.references')}</h3>
	<ol class="space-y-1">
		{#each sources as source, i}
			{@const url = webAddress(source.url)}
			<li class="break-words">
				{#if url}
					<a
						class="text-blue-700 dark:text-blue-300 underline underline-offset-2 break-all"
						target="_blank"
						rel="noopener noreferrer nofollow"
						referrerpolicy="no-referrer"
						href={url}
						title={[source.title, url].join('\n')}>[{i + 1}] {source.title || url}</a
					>
					{#if source.failed}<span class="text-xs text-base-500">{$i18n.t('vault.pageFailed')}</span
						>{/if}
				{:else}
					<details bind:this={entries[i]}>
						<summary class="cursor-pointer hover:underline"
							>[{i + 1}] {source.title || $i18n.t('Files')}</summary
						>
						<p
							class="my-2 whitespace-pre-wrap overflow-y-auto max-h-64 rounded-xl bg-base-50 dark:bg-base-850 p-3"
						>
							{source.text}{source.truncated ? '…' : ''}
						</p>
					</details>
				{/if}
			</li>
		{/each}
	</ol>
</section>
