<script lang="ts">
	import { onMount } from 'svelte';
	import { WEBUI_API_BASE_URL } from '$lib/constants';
	import ArrowLeft from '$lib/components/icons/ArrowLeft.svelte';
	import ArrowUpRight from '$lib/components/icons/ArrowUpRight.svelte';
	import Search from '$lib/components/icons/Search.svelte';

	type Report = {
		id: string;
		date: string;
		title: string;
		summary: string;
		category: string;
		models: string[];
		tags: string[];
		revision?: string;
		files: { name: string; label: string }[];
	};

	const endpoint = WEBUI_API_BASE_URL + '/lab';
	const normalize = (text: string) => text.normalize('NFKC').toLowerCase();
	let reports: Report[] = [];
	let pending = true;
	let failed = false;
	let query = '';
	let category = '';
	let order = 'newest';
	let controller: AbortController;

	async function load() {
		controller = new AbortController();
		const timeout = setTimeout(() => controller.abort(), 15000);
		pending = true;
		failed = false;
		try {
			const response = await fetch(endpoint, {
				credentials: 'omit',
				cache: 'no-store',
				redirect: 'error',
				referrerPolicy: 'no-referrer',
				signal: controller.signal
			});
			if (!response.ok) throw new Error();
			reports = await response.json();
		} catch {
			failed = true;
		} finally {
			clearTimeout(timeout);
			pending = false;
		}
	}

	onMount(() => {
		void load();
		return () => controller.abort();
	});

	// Keep search terms in this tab. The server sends the newest entries first.
	$: categories = [...new Set(reports.map((r) => r.category))];
	$: terms = normalize(query).trim().split(/\s+/);
	$: matches = reports.filter((r) => {
		if (category && r.category !== category) return false;
		const text = normalize([r.title, r.summary, r.category, ...r.models, ...r.tags].join(' '));
		return terms.every((term) => text.includes(term));
	});
	$: visible = order === 'newest' ? matches : [...matches].reverse();

	function reset() {
		query = '';
		category = '';
	}
</script>

<svelte:head>
	<title>Local LLM Lab</title>
	<meta name="robots" content="noindex,nofollow" />
	<meta name="referrer" content="no-referrer" />
</svelte:head>

<main id="main-content" lang="ja" dir="ltr">
	<header>
		<div class="wrap relative">
			<svg class="wave" viewBox="0 0 540 210" fill="none" aria-hidden="true">
				<defs>
					<linearGradient id="pulse">
						<stop stop-color="#49dbc9" stop-opacity="0" />
						<stop offset=".36" stop-color="#49dbc9" />
						<stop offset=".75" stop-color="#96f2d0" />
						<stop offset="1" stop-color="#70bafc" stop-opacity="0" />
					</linearGradient>
				</defs>
				<g stroke="url(#pulse)" stroke-width="1.1">
					{#each Array(27) as _, i}
						<path
							d="M0 {152 - i * 3} C110 {158 - i * 5} 135 {10 + i * 8} 220 {73 + i * 3} S315 {232 -
								i * 11} 380 {124 - i * 3} S475 {12 + i * 7} 540 {84 + i * 3}"
						/>
					{/each}
				</g>
			</svg>
			<a class="back" href="/" data-sveltekit-reload><ArrowLeft /> チャットに戻る</a>
			<h1>Local LLM Lab</h1>
			<p class="relative text-sm tracking-wide">ローカルLLMの実機検証・比較レポート</p>
		</div>
	</header>

	<div class="wrap py-8">
		{#if pending}
			<p role="status">レポート一覧を読み込んでいます…</p>
		{:else if failed || !reports.length}
			<p role="status">
				{failed ? 'レポート一覧を取得できませんでした。' : '現在、公開中のレポートはありません。'}
			</p>
			<button class="action mt-4" on:click={load}>再読み込み</button>
		{:else}
			<div class="flex flex-wrap items-center gap-3" role="search">
				<label class="search">
					<Search className="size-5 shrink-0" />
					<input
						type="search"
						maxlength="200"
						placeholder="タイトル、モデル名、タグで検索"
						aria-label="レポートを検索"
						autocomplete="off"
						bind:value={query}
					/>
				</label>
				<select aria-label="検証日の並び順" bind:value={order}>
					<option value="newest">新しい順</option>
					<option value="oldest">古い順</option>
				</select>
			</div>
			<div class="filters" role="group" aria-label="カテゴリー">
				{#each ['', ...categories] as value}
					<button aria-pressed={category === value} on:click={() => (category = value)}>
						{value || 'すべて'}
					</button>
				{/each}
			</div>
			<div class="mb-3 flex items-center justify-between text-sm text-slate-600">
				<p role="status">{visible.length} 件のレポート</p>
				{#if query || category}<button class="underline underline-offset-4" on:click={reset}
						>絞り込みを解除</button
					>{/if}
			</div>
			{#each visible as report (report.id)}
				<article>
					<div class="meta">
						<time datetime={report.date}>{report.date.replaceAll('-', '.')}</time>
						<span>{report.category}</span>
					</div>
					<div>
						<h2>{report.title}</h2>
						{#if report.revision}<p class="mt-1 text-xs text-slate-500">{report.revision}</p>{/if}
						<p class="mt-2 text-sm leading-7 text-slate-700">{report.summary}</p>
						{#if report.models.length || report.tags.length}
							<ul class="mt-3 flex flex-wrap gap-x-3 gap-y-1 text-xs leading-5 text-slate-600">
								{#each report.models as model}<li class="font-mono">{model}</li>{/each}
								{#each report.tags as tag}<li>#{tag}</li>{/each}
							</ul>
						{/if}
						<div class="mt-5 flex flex-wrap gap-2">
							{#each report.files as file}
								<a
									class="action"
									href="{endpoint}/{report.id}/{file.name}"
									target="_blank"
									rel="noopener noreferrer"
									data-sveltekit-reload
								>
									{file.label}<ArrowUpRight className="size-3.5 shrink-0" strokeWidth="2" />
								</a>
							{/each}
						</div>
					</div>
				</article>
			{:else}
				<p class="py-10 text-center text-sm">条件に合うレポートがありません。</p>
			{/each}
		{/if}
	</div>
</main>

<style>
	main {
		height: 100dvh;
		overflow: auto;
		overflow-wrap: anywhere;
		color-scheme: light;
		background: #f4f7f8;
		color: #132a40;
		font-family: system-ui, 'Noto Sans CJK JP', sans-serif;
		--teal: #076960;
		--line: #cedbe0;
	}
	.wrap {
		width: min(62rem, 91%);
		margin: auto;
	}
	header {
		background: #10283e;
		color: white;
		overflow: hidden;
	}
	header .wrap {
		padding-block: 1.5rem 2.5rem;
	}
	.back {
		position: relative;
		display: inline-flex;
		align-items: center;
		gap: 0.5rem;
		color: #c8e3e9;
		font-size: 0.825rem;
	}
	.back:hover {
		text-decoration: underline;
	}
	h1 {
		position: relative;
		margin-block: 1.3rem 0.4rem;
		font-size: clamp(2rem, 5.5vw, 3.4rem);
		font-weight: 700;
		letter-spacing: -0.04em;
		line-height: 1.15;
	}
	.wave {
		position: absolute;
		width: 58%;
		right: -5%;
		top: 54%;
		transform: translateY(-50%);
	}
	.search,
	select,
	article {
		background-color: white;
		border: 1px solid var(--line);
		border-radius: 0.65rem;
	}
	.search {
		flex: 1 1 18rem;
		display: flex;
		align-items: center;
		gap: 0.7rem;
		color: #58707f;
		padding-inline: 1rem;
	}
	input,
	select {
		min-height: 2.85rem;
		color: #132a40;
		font-size: 1rem;
	}
	input {
		width: 100%;
		min-width: 0;
		background: transparent;
	}
	input::placeholder {
		color: #64748b;
		font-size: 0.9rem;
	}
	select {
		padding: 0 2.25rem 0 1rem;
		background-position: right 0.5rem center;
		color-scheme: light;
		font-size: 0.9rem;
	}
	:focus-visible,
	.search:focus-within {
		outline: 2px solid #158680;
		outline-offset: 3px;
	}
	input:focus-visible {
		outline: none;
	}
	.filters {
		display: flex;
		flex-wrap: wrap;
		gap: 0.45rem;
		margin-block: 1rem 1.75rem;
	}
	.filters button {
		border: 1px solid var(--line);
		border-radius: 2rem;
		padding: 0.42rem 0.95rem;
		font-size: 0.85rem;
	}
	.filters button[aria-pressed='true'] {
		background: #17354c;
		border-color: #17354c;
		color: white;
	}
	article {
		display: grid;
		grid-template-columns: 8.5rem minmax(0, 1fr);
		gap: 1rem;
		padding: 1.65rem 2rem;
		margin-bottom: 1rem;
		border-color: #dce5e9;
		box-shadow: 0 2px 4px #10283e05;
	}
	.meta {
		display: flex;
		flex-direction: column;
		align-items: flex-start;
		gap: 0.6rem;
		font-size: 0.8rem;
		font-weight: 600;
		color: var(--teal);
	}
	time {
		font:
			0.92rem/1.9 ui-monospace,
			monospace;
		color: #496173;
	}
	h2 {
		font-size: 1.25rem;
		font-weight: 700;
		line-height: 1.5;
		text-wrap: balance;
	}
	.action {
		display: inline-flex;
		align-items: center;
		justify-content: center;
		gap: 0.45rem;
		padding: 0.5rem 0.85rem;
		border: 1px solid #b6d3d0;
		border-radius: 0.45rem;
		color: var(--teal);
		font-size: 0.83rem;
		font-weight: 600;
	}
	.action:first-child {
		background: var(--teal);
		border-color: var(--teal);
		color: white;
	}
	.filters button:hover,
	.action:hover {
		background: #dfefed;
		color: #064c47;
	}
	@media (max-width: 44rem) {
		.wave {
			right: -22%;
			opacity: 0.42;
			width: 76%;
		}
		article {
			grid-template-columns: minmax(0, 1fr);
			padding: 1.15rem;
			gap: 0.45rem;
		}
		.meta {
			flex-direction: row;
			flex-wrap: wrap;
			align-items: center;
			gap: 1rem;
		}
		.search {
			flex-basis: 100%;
		}
		select {
			margin-left: auto;
			min-height: 2.25rem;
		}
		h2 {
			font-size: 1.1rem;
		}
	}
</style>
