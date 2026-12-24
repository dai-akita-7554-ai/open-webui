<script lang="ts">
	import { getContext } from 'svelte';
	import type { Source } from '$lib/encryption/web';

	const i18n = getContext<any>('i18n');
	export let source: Source;
	const labels = {
		full: 'vault.webFull',
		partial: 'vault.webPart',
		unavailable: 'vault.webUnavailable'
	};
</script>

{#if source.coverage}
	<span data-testid="vault-web-coverage" class="ml-1 text-xs font-medium">
		{$i18n.t(labels[source.coverage])}{source.reviewed ? ' · ' + $i18n.t('vault.webReviewed') : ''}
	</span>
{:else if source.failed}
	<span class="text-xs text-base-500">{$i18n.t('vault.pageFailed')}</span>
{/if}
