<script lang="ts">
	import { getContext } from 'svelte';
	import { doiLabels, type Source } from '$lib/encryption/web';

	const i18n = getContext<any>('i18n');
	export let source: Pick<Source, 'access' | 'coverage' | 'reviewed' | 'failed'>;
	export let testId = 'vault-web-coverage';
	const labels = {
		full: 'vault.webFull',
		partial: 'vault.webPart',
		unavailable: 'vault.webUnavailable'
	};
</script>

{#if source?.coverage}
	<span data-testid={testId} class="ml-1 text-xs font-medium">
		{#if source.access && source.access !== 'unavailable' && Object.prototype.hasOwnProperty.call(doiLabels, source.access)}
			{$i18n.t(doiLabels[source.access])} ·
		{/if}
		{$i18n.t(labels[source.coverage])}{source.reviewed ? ' · ' + $i18n.t('vault.webReviewed') : ''}
	</span>
{:else if source?.failed}
	<span class="text-xs text-base-500">{$i18n.t('vault.pageFailed')}</span>
{/if}
