<script lang="ts">
	import { getContext, onDestroy } from 'svelte';
	import { imageOCR } from '$lib/apis/imageOCR';
	import XMark from '../icons/XMark.svelte';

	export let src: string;
	export let proof: string;
	const i18n: any = getContext('i18n');
	let result: { text: string; url: string } | null = null;
	let pending: AbortController | null = null;
	let open = false;
	let status = '';

	function close() {
		pending?.abort();
		pending = null;
		open = false;
	}
	onDestroy(close);

	async function read() {
		open = true;
		status = '';
		if (result) return;
		const request = new AbortController();
		pending = request;
		try {
			const url = new URL(src, location.href);
			const inline = url.protocol === 'data:' || url.protocol === 'blob:';
			if (!inline && (url.origin !== location.origin || !url.pathname.includes('/api/v1/files/')))
				throw Error();
			const response = await fetch(url, {
				signal: request.signal,
				cache: 'no-store',
				redirect: 'error',
				headers: inline ? {} : { Authorization: 'Bearer ' + localStorage.token }
			});
			if (!response.ok) throw Error();
			const data = await imageOCR(await response.blob(), proof, request.signal);
			if (!request.signal.aborted) result = data;
		} catch {
			if (!request.signal.aborted) status = 'vision.ocrError';
		} finally {
			if (pending === request) pending = null;
		}
	}

	async function copy(text: string) {
		try {
			await navigator.clipboard.writeText(text);
			status = 'vision.copied';
		} catch {
			status = 'vision.manualCopy';
		}
	}
</script>

<div class="absolute bottom-6 inset-x-3 z-20 flex justify-center text-sm">
	{#if !open}
		<button
			type="button"
			class="rounded-full border border-white/20 bg-black/80 px-4 py-2 text-white shadow hover:bg-black"
			on:click={read}
		>
			{$i18n.t('vision.read')}
		</button>
	{:else}
		<div
			class="max-w-2xl w-full rounded-2xl bg-base-0 text-base-900 dark:bg-base-850 dark:text-base-100 border border-base-200 dark:border-base-700 shadow-lg p-3"
		>
			<div class="flex items-center gap-2 flex-wrap">
				{#if result?.text}
					<button type="button" class="underline p-1" on:click={() => copy(result?.text ?? '')}
						>{$i18n.t('vision.copy')}</button
					>
					{#if result.url}
						<button type="button" class="underline p-1" on:click={() => copy(result?.url ?? '')}
							>{$i18n.t('vision.copyUrl')}</button
						>
					{/if}
				{/if}
				<span class="text-xs" role="status"
					>{#if pending}{$i18n.t('vision.reading')}{:else if status}{$i18n.t(
							status
						)}{:else if !result?.text}{$i18n.t('vision.noText')}{/if}</span
				>
				<button type="button" aria-label={$i18n.t('Close')} class="ms-auto p-2" on:click={close}
					><XMark className="size-4" /></button
				>
			</div>
			{#if result?.text}
				<pre
					data-testid="ocr-text"
					class="mt-2 max-h-[30dvh] overflow-auto whitespace-pre-wrap break-all select-text text-xs leading-5">{result.text}</pre>
			{/if}
		</div>
	{/if}
</div>
