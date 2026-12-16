<script lang="ts">
	import { getContext } from 'svelte';
	import { copyToClipboard } from '$lib/utils';
	import { highlightCodeBlock } from '$lib/utils/codeHighlight';
	import Clipboard from '$lib/components/icons/Clipboard.svelte';
	import { toast } from 'svelte-sonner';

	export let code: string;
	export let language: string;
	const i18n = getContext<any>('i18n');
	$: lang = language.split(/\s+/)[0];
	$: highlighted = highlightCodeBlock(code, lang);
</script>

<div class="not-prose my-3 overflow-hidden rounded-xl border border-base-200 dark:border-base-700">
	<div class="flex items-center justify-between bg-base-50 dark:bg-base-850 px-4 py-2 text-xs">
		<span class="truncate">{lang}</span>
		<button
			type="button"
			class="flex items-center gap-1"
			aria-label={$i18n.t('vault.copyCode')}
			on:click={async () => {
				if (await copyToClipboard(code)) toast.success($i18n.t('Copied to clipboard'));
			}}><Clipboard />{$i18n.t('Copy')}</button
		>
	</div>
	<div class="local-code overflow-x-auto text-sm">
		{#await highlighted}<pre>{code}</pre>
		{:then html}{@html html}
		{:catch}<pre>{code}</pre>{/await}
	</div>
</div>

<style>
	.local-code :global(pre) {
		margin: 0;
		padding: 1rem;
	}
	:global(.dark) .local-code :global(.shiki),
	:global(.dark) .local-code :global(.shiki span) {
		color: var(--shiki-dark) !important;
		background-color: var(--shiki-dark-bg) !important;
	}
</style>
