<script lang="ts">
	import { citationParts, webAddress } from '$lib/encryption/citations';
	import type { Source } from '$lib/encryption/web';

	export let text: string;
	export let sources: Source[];
	export let showSource: (index: number) => void;
	const style =
		'inline-flex items-center rounded-md bg-base-100 dark:bg-base-800 px-1 mx-0.5 text-xs font-medium align-middle text-blue-700 dark:text-blue-300 hover:underline tabular-nums';
</script>

{#each citationParts(text, sources) as part}
	{#if part.index === undefined}
		{part.text}
	{:else}
		{@const index = part.index}
		{@const source = sources[index]}
		{@const url = webAddress(source.url)}
		{#if url}
			<a
				class={style}
				href={url}
				target="_blank"
				rel="noopener noreferrer nofollow"
				referrerpolicy="no-referrer"
				title={[source.title, url].join('\n')}
				data-sveltekit-preload-data="off"
				data-sveltekit-preload-code="off">{part.text}</a
			>
		{:else}
			<button type="button" class={style} title={source.title} on:click={() => showSource(index)}
				>{part.text}</button
			>
		{/if}
	{/if}
{/each}
