<script lang="ts">
	import { getContext, onMount } from 'svelte';
	import { vaultRequest } from '$lib/apis/vault';
	import { toast } from 'svelte-sonner';
	const i18n: any = getContext('i18n');
	let limits: Record<string, number> = {};
	let schema: Record<string, { minimum: number; maximum?: number; default: number }> = {};
	let busy = true;
	let error = false;
	onMount(() => {
		load();
	});
	async function load() {
		try {
			[limits, schema] = await Promise.all([
				vaultRequest<typeof limits>('limits'),
				vaultRequest<typeof schema>('limits/schema')
			]);
		} catch {
			error = true;
		} finally {
			busy = false;
		}
	}
	async function save() {
		busy = true;
		try {
			limits = await vaultRequest<typeof limits>('limits', 'PUT', limits);
			toast.success($i18n.t('vault.savedLimits'));
		} catch {
			toast.error($i18n.t('vault.failed'));
		} finally {
			busy = false;
		}
	}
</script>

<details class="py-4 border-t border-base-200 dark:border-base-800 text-sm">
	<summary class="cursor-pointer font-medium">{$i18n.t('vault.admin')}</summary>
	{#if error}<p role="alert">{$i18n.t('vault.failed')}</p>
	{:else}
		<div class="grid gap-2 py-3 lg:grid-cols-2">
			{#each Object.keys(schema) as key}
				<label class="flex gap-3 items-center justify-between"
					>{$i18n.t('vault.limit.' + key)}
					{#if key === 'pythonExtend'}
						<select class="p-2 rounded-lg bg-base-100 dark:bg-base-800" bind:value={limits[key]}
							><option value={1}>ON</option><option value={0}>OFF</option></select
						>
					{:else}
						<input
							class="w-24 p-2 bg-base-100 dark:bg-base-800 rounded-lg"
							type="number"
							min={schema[key].minimum}
							max={schema[key].maximum}
							step="1"
							bind:value={limits[key]}
							on:keydown={(e) => {
								if (e.key === 'Enter') e.preventDefault();
							}}
						/>
					{/if}</label
				>
			{/each}
		</div>
		<button
			type="button"
			class="rounded-xl px-4 py-2 bg-base-900 text-base-0 dark:bg-base-50 dark:text-base-900"
			disabled={busy}
			on:click={save}>{$i18n.t('vault.saveLimits')}</button
		>
	{/if}
</details>
