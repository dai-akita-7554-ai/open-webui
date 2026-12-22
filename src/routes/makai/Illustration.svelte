<script lang="ts">
	import { onMount } from 'svelte';
	import { articleImage } from '$lib/apis/makai';

	export let article: number;
	export let caption: string;
	export let href = '';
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

<figure class:thumbnail={href !== ''}>
	{#if url}
		{#if href}
			<a {href}><img src={url} on:error={fail} alt={caption || '記事の挿絵'} /></a>
		{:else}
			<img src={url} on:error={fail} alt={caption || '記事の挿絵'} />
		{/if}
	{:else if failed}
		<span
			>画像を読み込めませんでした。<button type="button" on:click={load}>再読み込み</button></span
		>
	{:else}
		<span>画像を受信中…</span>
	{/if}
	{#if !href && caption}<figcaption>{caption}</figcaption>{/if}
</figure>

<style>
	figure {
		width: min(100%, 32rem);
		margin: 1.6rem auto;
		color: var(--muted);
		font: 0.82rem/1.7 sans-serif;
	}
	.thumbnail {
		width: 100%;
		margin: 0;
	}
	.thumbnail img {
		object-fit: cover;
	}
	img,
	span {
		display: block;
		width: 100%;
		aspect-ratio: 1;
		object-fit: contain;
		background: #f4f5f6;
	}
	a {
		display: block;
	}
	figcaption {
		margin-top: 0.6rem;
	}
	span {
		display: grid;
		place-content: center;
		text-align: center;
	}
	button {
		color: var(--link);
		text-decoration: underline;
	}
	@media (max-width: 40rem) {
		.thumbnail {
			float: left;
			width: 30%;
			margin-right: 1rem;
		}
	}
</style>
