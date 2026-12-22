<script lang="ts">
	import { onMount } from 'svelte';
	import { articleImage } from '$lib/apis/makai';

	export let article: number;
	export let caption: string;
	let controller: AbortController;
	let url = '';
	let failed = false;

	async function load() {
		failed = false;
		controller = new AbortController();
		const timer = setTimeout(() => controller.abort(), 30000);
		try {
			const data = await articleImage(article, controller.signal);
			if (!controller.signal.aborted) url = URL.createObjectURL(data);
		} catch {
			failed = true;
		} finally {
			clearTimeout(timer);
		}
	}

	function fail() {
		URL.revokeObjectURL(url);
		url = '';
		failed = true;
	}

	onMount(() => {
		void load();
		return () => {
			controller.abort();
			if (url) URL.revokeObjectURL(url);
		};
	});
</script>

<figure>
	{#if url}
		<img src={url} on:error={fail} alt={caption || '記事の挿絵'} />
	{:else if failed}
		<span
			>画像を読み込めませんでした。<button type="button" on:click={load}>再読み込み</button></span
		>
	{:else}
		<span>画像を受信中…</span>
	{/if}
	{#if caption}<figcaption>▲ {caption}</figcaption>{/if}
</figure>

<style>
	figure {
		float: right;
		width: min(47%, 21rem);
		margin: 0.55rem 0 1rem 1.7rem;
		color: var(--muted);
		font: 0.8rem/1.65 sans-serif;
	}
	img,
	span {
		display: block;
		width: 100%;
		aspect-ratio: 1;
		object-fit: contain;
		background: #160f20;
		outline: 1px solid var(--line);
		outline-offset: 3px;
		margin-bottom: 0.85rem;
	}
	span {
		display: grid;
		place-content: center;
	}
	button {
		color: var(--amethyst);
		text-decoration: underline;
	}
	@media (max-width: 40rem) {
		figure {
			float: none;
			width: min(96%, 23rem);
			margin: 1.6rem auto;
		}
	}
</style>
