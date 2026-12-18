<script lang="ts">
	import { config } from '$lib/stores';
	import ServerLoad from './ServerLoad.svelte';

	export let owner: string;
</script>

{#snippet entrance(placement: string)}
	{#if $config?.features?.bbs}
		<a
			href="/bbs"
			target="_blank"
			rel="noopener noreferrer"
			data-testid="bbs-link"
			class="{placement} font-mono text-[11px] text-base-500 dark:text-base-400 hover:text-emerald-700 dark:hover:text-emerald-300"
			>Welcome to the Matrix</a
		>
	{/if}
{/snippet}

{#if $config?.features?.enable_system_load}
	{@render entrance('hidden xl:inline-block whitespace-nowrap')}
	<ServerLoad {owner}>
		{@render entrance('block xl:hidden mt-3 py-2 text-center')}
	</ServerLoad>
{:else}
	{@render entrance('inline-block leading-tight max-w-24 sm:max-w-none')}
{/if}
