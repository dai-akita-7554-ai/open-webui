<script lang="ts">
	import { showSettings, user } from '$lib/stores';

	export let content: unknown;

	// Never navigate to an arbitrary URL or run an action supplied by a message.
	const style =
		'inline-flex items-center rounded-lg border border-base-300 dark:border-base-700 px-3 py-2 text-sm font-medium hover:bg-base-100 dark:hover:bg-base-800';
	$: guide = typeof content === 'string' && content.startsWith('【操作ガイド】') ? content : '';
	$: links = [
		{ key: 'data_controls', title: 'データコントロール', visible: !$user?.encrypted_storage },
		{
			key: 'general',
			title: '環境設定',
			alias: guide.includes('「デフォルトのインターフェース設定」') ? '' : 'インターフェース',
			visible: $user?.role === 'admin' || ($user?.permissions?.settings?.interface ?? true)
		},
		{ key: 'account', title: 'プロフィール', alias: 'アカウント', visible: true },
		{
			key: 'admin:interface',
			title: 'デフォルトのインターフェース設定',
			visible: $user?.role === 'admin'
		},
		{ key: 'admin:general', title: '一般', visible: $user?.role === 'admin' }
	].filter(
		(item) =>
			item.visible &&
			(guide.includes('「' + item.title + '」') ||
				(item.alias && guide.includes('「' + item.alias + '」')))
	);
	$: users =
		$user?.role === 'admin' &&
		(guide.includes('「管理者パネル」→「ユーザー」') || guide.includes('「ユーザー管理」'));
</script>

{#if guide && (links.length || users)}
	<div class="mt-3 flex flex-wrap gap-2" data-testid="guide-links">
		{#each links as link}
			<button type="button" class={style} on:click={() => showSettings.set(link.key)}>
				{link.key === 'admin:general' ? '管理者の一般設定' : link.title}を開く
			</button>
		{/each}
		{#if users}
			<button type="button" class={style} on:click={() => showSettings.set('admin:users')}>
				ユーザー管理を開く
			</button>
		{/if}
	</div>
{/if}
