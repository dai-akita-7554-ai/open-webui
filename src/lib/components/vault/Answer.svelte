<script lang="ts">
	import { setContext } from 'svelte';
	import MarkdownTokens from '../chat/Messages/Markdown/MarkdownTokens.svelte';
	import { localTokens } from '$lib/encryption/markdown';
	import type { Source } from '$lib/encryption/web';
	import CitationText from './CitationText.svelte';
	import Sources from './Sources.svelte';

	export let id: string;
	export let content: string;
	export let sources: Source[];
	export let markdown: boolean;
	let list: Sources;
	const showSource = (index: number) => list?.show(index);
	setContext('markdown', {
		localOnly: true,
		allowRemoteContent: false,
		get citations() {
			return sources;
		},
		showSource
	});
	$: tokens = markdown ? localTokens(content) : [];
</script>

{#if markdown}
	<div
		class="prose prose-base dark:prose-invert w-full max-w-none break-words markdown"
		data-sveltekit-preload-data="off"
		data-sveltekit-preload-code="off"
	>
		<MarkdownTokens {id} {tokens} editCodeBlock={false} />
	</div>
{:else}
	<div dir="auto" class="whitespace-pre-wrap">
		<CitationText text={content} {sources} {showSource} />
	</div>
{/if}
{#if sources.length}<Sources bind:this={list} {sources} />{/if}
