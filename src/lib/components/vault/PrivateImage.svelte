<script lang="ts">
	import { onMount, getContext } from 'svelte';
	import type { Entry } from '$lib/apis/vault';
	import { imageTypes } from '$lib/utils/lanVision';
	import Image from '../common/Image.svelte';

	export let entry: Entry;
	export let proof: string;
	export let loadFile: (entry: Entry) => Promise<File>;
	export let compact = false;
	const i18n: any = getContext('i18n');
	let host: HTMLDivElement;
	let url = '';
	let failed = false;
	onMount(() => {
		let active = true;
		// Generate previews on demand from encrypted originals, without another persisted copy.
		const observer = new IntersectionObserver(([state]) => {
			if (!state.isIntersecting) return;
			observer.disconnect();
			loadFile(entry)
				.then((file) => {
					if (!imageTypes.includes(file.type)) throw Error();
					if (active) url = URL.createObjectURL(file);
				})
				.catch(() => (failed = true));
		});
		observer.observe(host);
		return () => {
			active = false;
			observer.disconnect();
			if (url) URL.revokeObjectURL(url);
		};
	});
</script>

<div bind:this={host} class={compact ? 'h-14 w-20' : 'my-2 min-h-12'}>
	{#if url}
		<Image
			src={url}
			ocrProof={proof}
			alt={entry.label}
			imageClassName={compact
				? 'h-14 w-20 rounded-xl object-contain border border-base-200 dark:border-base-700'
				: 'max-w-full max-h-72 rounded-xl object-contain'}
		/>
	{:else if failed}
		<span class="text-xs">{$i18n.t('Image unavailable')}</span>
	{:else}
		<div class="size-12 animate-pulse rounded-xl bg-base-100 dark:bg-base-800"></div>
	{/if}
</div>
