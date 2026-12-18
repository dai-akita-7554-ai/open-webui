<script lang="ts">
	import { onMount } from 'svelte';
	import { WEBUI_API_BASE_URL } from '$lib/constants';
	import Activity from '../icons/Activity.svelte';
	import XMark from '../icons/XMark.svelte';

	export let owner: string;
	type Memory = { percent: number; total: number; used: number; free: number };
	type Sample = {
		cpu: number;
		ram: Memory;
		gpu: number;
		vram: Memory;
		temperature: number;
		watts: number;
		generating: number;
		waiting: number;
	};
	const metrics = ['cpu', 'ram', 'gpu', 'vram'] as const;
	type Metric = (typeof metrics)[number];
	type Point = { time: number; data: Partial<Sample> };
	const colors = { cpu: '#0284c7', ram: '#7c3aed', gpu: '#059669', vram: '#d97706' };
	const preference = 'server-load:' + owner;
	let panel: HTMLElement;
	let expanded = false;
	let pinned = true;
	let history: Point[] = [];
	let failed = false;
	let request: AbortController | undefined;
	let timer: ReturnType<typeof setTimeout>;
	$: latest = history.at(-1)?.data ?? {};
	const value = (sample: Partial<Sample>, key: Metric) =>
		key === 'ram' || key === 'vram' ? sample[key]?.percent : sample[key];
	const gib = (bytes: number) => (bytes / 2 ** 30).toFixed(1);
	const show = (n: number | undefined, unit: string) => (n == null ? '取得不可' : n + unit);

	function graph(points: Point[], key: Metric) {
		const end = points.at(-1)?.time ?? 0;
		let previous = -Infinity;
		let path = '';
		for (const point of points) {
			const n = value(point.data, key);
			if (n == null) continue;
			const x = (60_000 + point.time - end) / 200;
			const y = 32 - n * 0.3;
			// Show isolated samples as dots and leave gaps after pauses.
			path += point.time - previous > 3800 ? `M${x},${y}h0.1` : `L${x},${y}`;
			previous = point.time;
		}
		return path;
	}

	async function refresh() {
		const controller = new AbortController();
		request = controller;
		const timeout = setTimeout(() => controller.abort(), 4000);
		let data: Partial<Sample> = {};
		try {
			const response = await fetch(WEBUI_API_BASE_URL + '/system-load', {
				headers: { Authorization: 'Bearer ' + localStorage.token },
				signal: controller.signal,
				cache: 'no-store'
			});
			if (response.ok) data = await response.json();
		} catch {
			// Keep chat usable and leave a gap in the graph.
		} finally {
			clearTimeout(timeout);
		}
		if (request !== controller) return;
		request = undefined;
		failed = data.generating == null;
		const time = performance.now();
		history = [...history.filter((p) => time - p.time < 60_000), { time, data }];
		timer = setTimeout(refresh, 2000);
	}

	function sync() {
		clearTimeout(timer);
		if (!document.hidden && (pinned || expanded)) {
			if (!request) void refresh();
		} else {
			request?.abort();
			request = undefined;
			if (!pinned) history = [];
		}
	}

	onMount(() => {
		pinned = localStorage.getItem(preference) !== 'off';
		sync();
		document.addEventListener('visibilitychange', sync);
		return () => {
			document.removeEventListener('visibilitychange', sync);
			clearTimeout(timer);
			request?.abort();
			request = undefined;
		};
	});
</script>

<button
	type="button"
	class="flex h-7 shrink-0 items-center gap-2 rounded-lg px-1.5 text-xs tabular-nums text-base-600 hover:bg-base-100 dark:text-base-300 dark:hover:bg-base-800"
	aria-label="サーバー負荷"
	title="サーバー負荷"
	popovertarget="server-load-panel"
	data-testid="server-load"
>
	<Activity className="size-4" />
	{#if pinned}
		<span class="hidden lg:flex items-center gap-1.5" data-testid="load-summary">
			{#each metrics as key}
				{@const n = value(latest, key)}
				<span class="inline-flex items-center gap-1">
					<span class="text-[10px] font-medium">{key.toUpperCase()}</span>
					<strong class="w-[5ch] shrink-0 whitespace-nowrap text-start font-semibold"
						>{n == null ? '—' : Math.round(n) + '%'}</strong
					>
				</span>
			{/each}
		</span>
	{/if}
</button>

<section
	bind:this={panel}
	id="server-load-panel"
	popover="auto"
	aria-label="サーバー負荷の詳細"
	on:toggle={() => {
		expanded = panel.matches(':popover-open');
		if (!pinned) sync();
	}}
	class="fixed inset-auto right-2 top-11 m-0 w-[min(23rem,calc(100vw-1rem))] max-h-[calc(100dvh-3.25rem)] overflow-y-auto rounded-2xl border border-base-200 dark:border-base-700 bg-base-0 dark:bg-base-900 text-base-800 dark:text-base-100 shadow-xl p-4 text-sm tabular-nums"
>
	<div class="flex items-center justify-between">
		<h2 class="font-semibold">サーバー負荷</h2>
		<button
			type="button"
			class="rounded-lg p-1 hover:bg-base-100 dark:hover:bg-base-700"
			aria-label="負荷パネルを閉じる"
			on:click={() => panel.hidePopover()}
		>
			<XMark className="size-4" />
		</button>
	</div>
	<div class="mt-2 flex gap-4 rounded-lg bg-base-50 dark:bg-base-800 px-3 py-2 text-xs">
		<span>回答生成中 <strong>{show(latest.generating, '件')}</strong></span>
		<span>回答待ち <strong>{show(latest.waiting, '件')}</strong></span>
	</div>
	<p class="mt-3 text-xs text-base-500 dark:text-base-400">
		{failed ? '取得できませんでした。再試行中…' : '過去60秒 · 約2秒ごとに更新'}
	</p>
	{#each metrics as key}
		{@const percent = value(latest, key)}
		{@const memory = key === 'ram' || key === 'vram' ? latest[key] : undefined}
		<div class="mt-3">
			<div class="flex items-center justify-between">
				<span class="font-medium">{key === 'ram' ? 'メインメモリ' : key.toUpperCase()}</span>
				<strong>{show(percent, '%')}</strong>
			</div>
			{#if memory}
				<p class="text-xs text-base-500 dark:text-base-400">
					{gib(memory.used)} / {gib(memory.total)} GiB · {key === 'ram' ? '利用可能' : '空き'}
					{gib(memory.free)} GiB
				</p>
			{/if}
			<svg
				class="mt-1 w-full h-8 rounded bg-base-50 dark:bg-base-800"
				viewBox="0 0 300 34"
				preserveAspectRatio="none"
				aria-hidden="true"
			>
				<path
					d={graph(history, key)}
					fill="none"
					stroke={colors[key]}
					stroke-width="2.5"
					stroke-linecap="round"
					stroke-linejoin="round"
				/>
			</svg>
		</div>
	{/each}
	<div class="flex flex-wrap gap-x-5 gap-y-1 mt-3 text-xs">
		<span>GPU温度 <strong>{show(latest.temperature, ' ℃')}</strong></span>
		<span>消費電力 <strong>{show(latest.watts, ' W')}</strong></span>
	</div>
	<label
		class="flex items-center gap-2 mt-4 border-t border-base-200 dark:border-base-700 pt-3 text-xs"
	>
		<input
			type="checkbox"
			checked={pinned}
			on:change={(e) => {
				pinned = e.currentTarget.checked;
				localStorage.setItem(preference, pinned ? 'on' : 'off');
			}}
		/>
		PCの画面上部に使用率を表示
	</label>
	<slot />
</section>
