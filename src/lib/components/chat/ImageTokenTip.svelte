<script lang="ts">
	import { getContext, onDestroy } from 'svelte';
	import { fade } from 'svelte/transition';
	import Info from '../icons/Info.svelte';
	import XMark from '../icons/XMark.svelte';

	export let count: number;
	export let newChat = false;
	const i18n: any = getContext('i18n');
	let shown = false;
	let visible = false;
	let timeout: ReturnType<typeof setTimeout>;

	function dismiss() {
		clearTimeout(timeout);
		visible = false;
	}

	// The parent keys this component by draft. Do not restart the timer on every upload.
	$: if (count < 4) {
		dismiss();
	} else if (!shown) {
		shown = visible = true;
		timeout = setTimeout(dismiss, 6000);
	}
	onDestroy(() => clearTimeout(timeout));
</script>

{#if visible}
	<div
		data-testid="image-token-tip"
		class="absolute bottom-full inset-x-1 z-20 mx-auto {newChat
			? 'mb-20'
			: 'mb-2'} flex w-fit max-w-[calc(100%-0.5rem)] items-center gap-2 rounded-xl border border-base-200/80 bg-base-50 py-1 ps-3 pe-1 text-xs leading-5 text-base-600 shadow-sm dark:border-base-700 dark:bg-base-800 dark:text-base-300"
		transition:fade={{ duration: 150 }}
	>
		<Info className="size-4 shrink-0 text-base-500 dark:text-base-400" />
		<span role="status">{$i18n.t('vision.tokenTip')}</span>
		<button
			type="button"
			aria-label={$i18n.t('Close')}
			class="flex size-7 shrink-0 items-center justify-center rounded-lg hover:bg-base-200 focus-visible:ring-2 dark:hover:bg-base-700"
			on:click={dismiss}><XMark /></button
		>
	</div>
{/if}
