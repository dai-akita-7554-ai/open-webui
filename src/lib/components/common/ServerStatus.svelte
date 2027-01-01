<script lang="ts">
	import { config } from '$lib/stores';
	import CommunityLinks from './CommunityLinks.svelte';
	import ServerLoad from './ServerLoad.svelte';

	export let owner: string;
</script>

{#snippet entrance(placement: string)}
	{#if $config?.features?.bbs || $config?.features?.lab}
		<CommunityLinks {placement} />
	{/if}
{/snippet}

{#if $config?.features?.enable_system_load}
	{@render entrance('hidden xl:flex whitespace-nowrap')}
	<ServerLoad {owner}>
		{@render entrance('flex xl:hidden mt-3 py-2 text-center')}
	</ServerLoad>
{:else}
	{@render entrance('inline-flex leading-tight max-w-24 sm:max-w-none')}
{/if}
