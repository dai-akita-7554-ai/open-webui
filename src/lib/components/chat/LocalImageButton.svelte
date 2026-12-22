<script lang="ts">
	import Sparkles from '../icons/Sparkles.svelte';

	export let open: () => void;
	export let disabled = false;
</script>

<button
	type="button"
	{disabled}
	aria-label="画像を生成"
	title="画像を生成"
	aria-haspopup="dialog"
	class="inline-flex shrink-0 items-center justify-center gap-1 rounded-full p-1.5 text-xs text-base-600 hover:bg-base-100 dark:text-base-300 dark:hover:bg-base-800 disabled:opacity-40"
	on:click={() => open()}
>
	<Sparkles className="size-5" />
	<span class="hidden md:inline">画像生成</span>
</button>
