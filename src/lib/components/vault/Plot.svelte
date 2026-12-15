<script lang="ts">
	import { onMount } from 'svelte';
	import type { Entry } from '$lib/apis/vault';
	export let entry: Entry;
	export let loadFile: (e: Entry) => Promise<File>;
	let url = '';
	onMount(() => {
		let active = true;
		loadFile(entry)
			.then((file) => {
				if (active) url = URL.createObjectURL(file.slice(0, file.size, 'image/png'));
			})
			.catch(() => {});
		return () => {
			active = false;
			if (url) URL.revokeObjectURL(url);
		};
	});
</script>

{#if url}<img class="max-w-full rounded-xl" src={url} alt={entry.label} />{/if}
