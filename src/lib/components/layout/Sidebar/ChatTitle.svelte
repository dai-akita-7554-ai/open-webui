<script lang="ts">
	export let title: string;
	export let unread = false;
	export let inset = false;
</script>

<div class="flex self-center flex-1 w-full min-w-0">
	<div
		dir="auto"
		class="text-left self-center overflow-hidden w-full h-5 truncate {unread
			? 'font-normal text-base-800 dark:text-base-200'
			: ''} {inset ? 'pr-12' : ''}"
	>
		{title}
	</div>
</div>
