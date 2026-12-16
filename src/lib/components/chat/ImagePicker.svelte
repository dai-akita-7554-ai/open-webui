<script lang="ts">
	import { getContext } from 'svelte';
	import Photo from '../icons/Photo.svelte';
	import { imageTypes } from '$lib/utils/lanVision';
	const i18n: any = getContext('i18n');
	export let disabled = false;
	export let pick: (files: FileList) => void;
	let picker: HTMLInputElement;
</script>

<input
	hidden
	type="file"
	multiple
	accept={imageTypes.join(',')}
	bind:this={picker}
	on:change={() => {
		if (picker.files?.length) pick(picker.files);
		picker.value = '';
	}}
/>
<button
	type="button"
	{disabled}
	aria-label={$i18n.t('vision.attach')}
	title={$i18n.t('vision.attach')}
	class="inline-flex size-8 shrink-0 items-center justify-center rounded-full text-base-600 hover:bg-base-100 dark:text-base-300 dark:hover:bg-base-800 disabled:opacity-40"
	on:click={() => picker.click()}><Photo className="size-5" /></button
>
