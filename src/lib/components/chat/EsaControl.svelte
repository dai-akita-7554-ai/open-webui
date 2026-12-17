<script lang="ts">
	import { onMount } from 'svelte';
	import { vaultRequest } from '$lib/apis/vault';
	import { user } from '$lib/stores';

	export let checked: boolean;
	export let disabled = false;
	export let change: (checked: boolean) => void;

	type State = {
		enabled: boolean;
		label: string;
		ready: boolean;
		running: boolean;
		stale: boolean;
		success?: number;
		next?: number;
		error?: string;
		pending?: boolean;
		posts: number;
		comments: number;
		wip: number;
		archived: number;
	};

	let state: State | undefined;
	let dialog: HTMLDialogElement;
	let error = '';
	let requesting = false;
	const date = (seconds?: number) =>
		seconds ? new Date(seconds * 1000).toLocaleString('ja-JP', { timeZone: 'Asia/Tokyo' }) : '—';

	async function refresh() {
		try {
			state = await vaultRequest<State>('esa/status');
			error = '';
		} catch {
			error = '同期状態を確認できません。';
		}
	}

	async function requestSync() {
		requesting = true;
		try {
			await vaultRequest('esa/sync', 'POST');
			await refresh();
		} catch {
			error = '同期を依頼できませんでした。';
		} finally {
			requesting = false;
		}
	}

	onMount(() => {
		void refresh();
		const timer = setInterval(() => {
			if (!document.hidden && state?.enabled !== false) void refresh();
		}, 60000);
		return () => clearInterval(timer);
	});
	$: summary = state?.stale
		? '3日以上未更新'
		: state?.running
			? '同期中'
			: state?.ready
				? '同期済み'
				: '初回同期待ち';
</script>

{#if state?.enabled}
	<div class="mx-2 flex items-center gap-1 text-xs flex-wrap" data-testid="esa-control">
		<label class="flex items-center gap-1.5 py-1 cursor-pointer">
			<input
				type="checkbox"
				class="rounded accent-blue-600"
				{checked}
				disabled={disabled || (!state.ready && !checked)}
				on:change={(event) => change(event.currentTarget.checked)}
			/>
			<span class="truncate max-w-[48vw] font-medium">{state.label}</span>
		</label>
		<button
			type="button"
			class="rounded-full px-2 py-1 hover:bg-base-100 dark:hover:bg-base-700 flex items-center gap-1.5"
			aria-label="esaの同期状態"
			title="esaの同期状態"
			on:click={() => {
				dialog.showModal();
				void refresh();
			}}
		>
			<span
				class="size-2 rounded-full {state.stale
					? 'bg-amber-500'
					: state.running
						? 'bg-blue-500'
						: state.ready
							? 'bg-emerald-500'
							: 'bg-base-400'}"
			></span>
			<span class={state.stale ? 'text-amber-700 dark:text-amber-300' : 'text-base-500'}
				>{summary}</span
			>
		</button>
		<dialog
			bind:this={dialog}
			aria-label="esaの同期情報"
			class="m-auto bg-base-0 dark:bg-base-850 text-base-900 dark:text-base-100 rounded-2xl shadow-xl p-5 w-96 max-w-[94vw] text-sm backdrop:bg-black/40"
		>
			<div class="flex justify-between items-center gap-3">
				<strong class="break-all">{state.label}</strong>
				<button
					type="button"
					class="rounded-lg px-3 py-1 bg-base-100 dark:bg-base-700 shrink-0"
					on:click={() => dialog.close()}>閉じる</button
				>
			</div>
			<p class="my-3">{summary}{state.running && state.stale ? '（同期中）' : ''}</p>
			{#if state.stale}<p class="mb-2 text-amber-700 dark:text-amber-300">
					3日以上更新されていません。前回の同期データで検索します。
				</p>{/if}
			<dl class="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5">
				<dt>最終同期成功</dt>
				<dd>{date(state.success)}（日本時間）</dd>
				{#if state.ready}
					<dt>記事</dt>
					<dd>{state.posts} 件</dd>
					<dt>うち WIP</dt>
					<dd>{state.wip} 件</dd>
					<dt>うちアーカイブ</dt>
					<dd>{state.archived} 件</dd>
					<dt>コメント</dt>
					<dd>{state.comments} 件</dd>
				{/if}
				{#if state.next}<dt>次回試行</dt>
					<dd>{date(state.next)}（日本時間）</dd>{/if}
			</dl>
			<p class="mt-3 text-xs">
				全ユーザー共通の資料です。チェックを外すと新規検索を停止します。過去の回答や出典は残ります。
			</p>
			{#if $user?.role === 'admin'}
				{#if state.error}<p class="mt-2">前回の試行結果　{state.error}</p>{/if}
				<button
					type="button"
					class="mt-3 rounded-lg px-3 py-1.5 bg-base-100 dark:bg-base-700 disabled:opacity-50"
					disabled={requesting || state.running || state.pending}
					on:click={requestSync}
				>
					{state.pending ? '同期を依頼しました' : '今すぐ同期'}
				</button>
			{/if}
			{#if error}<p role="alert">{error}</p>{/if}
		</dialog>
	</div>
{:else if checked && (error || state?.enabled === false)}
	<label class="mx-2 flex items-center gap-2 text-xs">
		<input type="checkbox" {checked} {disabled} on:change={() => change(false)} />
		esa検索を利用できません。チェックを外して送信してください。
	</label>
{/if}
