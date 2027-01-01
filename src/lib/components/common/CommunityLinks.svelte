<script lang="ts">
	import { config } from '$lib/stores';

	export let placement: string;
	export let login = false;
</script>

<div
	class="{placement} flex-wrap items-center justify-center gap-x-3 font-mono text-[11px] text-base-500 dark:text-base-400"
>
	{#if $config?.features?.bbs}
		<a
			href="/bbs"
			target="_blank"
			rel="noopener noreferrer"
			data-testid={login ? 'bbs-login-link' : 'bbs-link'}
			class="hover:text-emerald-700 dark:hover:text-emerald-300">Welcome to the Matrix</a
		>
		{#if $config.features.makai}
			<a
				href="/makai"
				target="_blank"
				rel="noopener noreferrer"
				data-testid={login ? 'makai-login-link' : 'makai-link'}
				class="whitespace-nowrap hover:text-sky-700 dark:hover:text-sky-300">魔界ブログ</a
			>
		{/if}
	{/if}
	{#if $config?.features?.lab}
		<a
			href="/lab"
			target="_blank"
			rel="noopener noreferrer"
			data-testid={login ? 'lab-login-link' : 'lab-link'}
			class="whitespace-nowrap hover:text-teal-700 dark:hover:text-teal-300">Local LLM Lab</a
		>
	{/if}
</div>
