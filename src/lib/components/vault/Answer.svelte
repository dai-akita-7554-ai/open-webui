<script lang="ts">
	import { setContext } from 'svelte';
	import MarkdownTokens from '../chat/Messages/Markdown/MarkdownTokens.svelte';
	import { localTokens } from '$lib/encryption/markdown';

	export let id: string;
	export let content: string;
	setContext('markdown', { localOnly: true, allowRemoteContent: false });
	$: tokens = localTokens(content);
</script>

<div
	class="prose prose-base dark:prose-invert w-full max-w-none break-words markdown"
	data-sveltekit-preload-data="off"
	data-sveltekit-preload-code="off"
>
	<MarkdownTokens {id} {tokens} editCodeBlock={false} />
</div>
