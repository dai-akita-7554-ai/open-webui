<script lang="ts">
	import { onMount } from 'svelte';
	import { WEBUI_API_BASE_URL } from '$lib/constants';

	export let answerId: string;
	let ahead: number | null = null;

	onMount(() => {
		if (!answerId) return;
		let disposed = false;
		let controller: AbortController;
		let timer: ReturnType<typeof setTimeout>;

		async function refresh() {
			controller = new AbortController();
			const timeout = setTimeout(() => controller.abort(), 4000);
			try {
				const response = await fetch(WEBUI_API_BASE_URL + '/answer-queue', {
					headers: { Authorization: 'Bearer ' + localStorage.token, 'X-Answer-Id': answerId },
					signal: controller.signal,
					cache: 'no-store'
				});
				const value = response.ok ? (await response.json()).ahead : null;
				ahead = Number.isSafeInteger(value) && value >= 0 ? value : null;
			} catch {
				// A status lookup must never interrupt the actual answer.
				ahead = null;
			} finally {
				clearTimeout(timeout);
				if (!disposed) timer = setTimeout(refresh, 2000);
			}
		}

		timer = setTimeout(refresh, 350);
		return () => {
			disposed = true;
			clearTimeout(timer);
			controller?.abort();
		};
	});
</script>

{#if ahead !== null}
	<div
		role="status"
		aria-atomic="true"
		data-testid="answer-wait"
		class="my-2 flex items-start gap-2 text-sm text-base-700 dark:text-base-200"
	>
		<svg
			class="mt-0.5 size-4 shrink-0"
			viewBox="0 0 24 24"
			fill="none"
			stroke="currentColor"
			stroke-width="1.75"
			aria-hidden="true"
		>
			<circle cx="12" cy="12" r="9" />
			<path d="M12 7v5l3 2" stroke-linecap="round" stroke-linejoin="round" />
		</svg>
		<div>
			{#if ahead === 0}
				<span class="font-medium">次はあなたの番です</span>
			{:else}
				あなたの前に <strong class="tabular-nums">{ahead}件</strong> の質問が待っています
			{/if}
			<p class="mt-0.5 text-xs text-base-500 dark:text-base-400">
				空きができると自動で回答を開始します。
			</p>
		</div>
	</div>
{:else}
	<slot />
{/if}
