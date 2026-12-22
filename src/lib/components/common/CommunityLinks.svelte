<script lang="ts">
	import { config } from '$lib/stores';

	export let placement: string;
	export let login = false;
</script>

<div
	class="{placement} flex-wrap items-center justify-center gap-x-3 font-mono text-[11px] text-base-500 dark:text-base-400"
>
	<a
		href="/bbs"
		target="_blank"
		rel="noopener noreferrer"
		data-testid={login ? 'bbs-login-link' : 'bbs-link'}
		class="hover:text-emerald-700 dark:hover:text-emerald-300">Welcome to the Matrix</a
	>
	{#if $config?.features?.makai}
		<a
			href="/makai"
			target="_blank"
			rel="noopener noreferrer"
			data-testid={login ? 'makai-login-link' : 'makai-link'}
			class="whitespace-nowrap hover:text-purple-700 dark:hover:text-purple-300">魔界日報</a
		>
	{/if}
</div>
