<script lang="ts">
	import { getContext } from 'svelte';
	export let inputId = 'chat-input';
	export let disabled = false;
	const i18n = getContext<any>('i18n');
</script>

<button
	id={inputId === 'chat-input' ? 'send-message-button' : `${inputId}-send-message-button`}
	aria-label={$i18n.t('Send message')}
	class="{!disabled
		? 'bg-base-1000 text-base-0 hover:bg-base-900 dark:bg-base-0 dark:text-base-1000 dark:hover:bg-base-100 '
		: 'text-base-0 bg-base-200 dark:text-base-900 dark:bg-base-700 disabled'} transition rounded-full p-[0.3125rem] self-center"
	type="submit"
	{disabled}
>
	<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" fill="currentColor" class="size-5">
		<path
			fill-rule="evenodd"
			d="M8 14a.75.75 0 0 1-.75-.75V4.56L4.03 7.78a.75.75 0 0 1-1.06-1.06l4.5-4.5a.75.75 0 0 1 1.06 0l4.5 4.5a.75.75 0 0 1-1.06 1.06L8.75 4.56v8.69A.75.75 0 0 1 8 14Z"
			clip-rule="evenodd"
		/>
	</svg>
</button>
