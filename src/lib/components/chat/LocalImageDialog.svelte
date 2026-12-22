<script lang="ts">
	import { onMount, onDestroy, tick } from 'svelte';
	import { toast } from 'svelte-sonner';
	import { captureSession } from '$lib/stores/session';
	import { vaultRequest } from '$lib/apis/vault';
	import {
		generateLocalImage,
		imageLabels,
		isImageModel,
		type ImageModel,
		type ImageQuestion,
		type ImageResult
	} from '$lib/apis/localImages';
	import Sparkles from '../icons/Sparkles.svelte';
	import XMark from '../icons/XMark.svelte';

	export let available = false;
	export let disabled = false;
	export let context: string;
	export let proof: string | undefined = undefined;
	export let save: (result: ImageResult) => Promise<void>;

	let dialog: HTMLDialogElement;
	let field: HTMLTextAreaElement;
	let options: ImageModel[] = [];
	let sizes: number[] = [];
	let model: ImageModel = 'auto';
	let size = 512;
	let prompt = '';
	let questionId: string | undefined;
	let error = '';
	let controller: AbortController | undefined;
	let saving = false;
	let origin = '';
	const sameSession = captureSession();
	$: valid =
		prompt.trim() && prompt.length <= 2000 && sizes.includes(size) && options.includes(model);
	$: if (dialog?.open && context !== origin && !saving) dismiss();

	onMount(() => {
		const request = new AbortController();
		vaultRequest<{ models: string[]; sizes: number[] }>(
			'local-images',
			'GET',
			undefined,
			request.signal
		)
			.then((config) => {
				const installed = config.models.filter(isImageModel);
				options = installed.some((key) => key !== 'anima') ? ['auto', ...installed] : installed;
				sizes = config.sizes.filter((n) => [512, 768, 1024].includes(n));
				available = options.length > 0 && sizes.length > 0;
			})
			.catch(() => (available = false));
		return () => request.abort();
	});
	onDestroy(() => controller?.abort());

	export async function open(question?: ImageQuestion, edited?: string) {
		if (!available || disabled || !sameSession()) {
			toast.error('現在、画像生成を利用できません。');
			return;
		}
		if (dialog.open) return;
		origin = context;
		questionId = question?.id;
		prompt = edited ?? question?.content ?? '';
		model = question?.localImage?.model ?? options[0];
		size = question?.localImage?.size ?? sizes[0];
		error = '';
		if (!options.includes(model) || !sizes.includes(size)) {
			model = options[0];
			size = sizes[0];
			error = '前回の設定は利用できません。モデルとサイズを選び直してください。';
		}
		dialog.showModal();
		await tick();
		field.focus();
	}

	function dismiss() {
		if (saving) return;
		controller?.abort();
		dialog.close();
		prompt = error = '';
	}

	async function generate() {
		if (!valid || controller || saving || disabled || !sameSession()) return;
		error = '';
		controller = new AbortController();
		const signal = controller.signal;
		try {
			const result = await generateLocalImage(
				{ prompt: prompt.trim(), model, size, questionId },
				signal,
				proof
			);
			signal.throwIfAborted();
			if (origin !== context || !sameSession())
				throw Error('チャットが変更されました。');
			saving = true;
			await save(result);
			prompt = '';
			dialog.close();
		} catch (e) {
			if (signal.aborted) {
				error = '画像生成を停止しました。';
			} else if (saving) {
				error = '画像を保存できませんでした。チャットとファイル一覧を確認してください。';
			} else {
				error =
					e instanceof Error && !(e instanceof TypeError)
						? e.message
						: '通信に失敗しました。接続を確認して再試行してください。';
			}
		} finally {
			controller = undefined;
			saving = false;
		}
	}
</script>

<dialog
	bind:this={dialog}
	aria-label="画像生成"
	class="m-auto w-[30rem] max-w-[94vw] rounded-2xl bg-base-0 p-5 text-sm text-base-900 shadow-xl backdrop:bg-black/40 dark:bg-base-850 dark:text-base-100"
	on:cancel|preventDefault={dismiss}
>
	<form class="space-y-4" on:submit|preventDefault={generate}>
		<div class="flex items-center justify-between">
			<h2 class="flex items-center gap-2 text-base font-semibold">
				<Sparkles className="size-5" />画像生成
			</h2>
			<button
				type="button"
				class="rounded-lg p-1 hover:bg-base-100 dark:hover:bg-base-700"
				aria-label="閉じる"
				disabled={saving}
				on:click={dismiss}><XMark /></button
			>
		</div>
		<fieldset disabled={!!controller} class="space-y-3">
			<label class="block">
				描きたい画像
				<textarea
					bind:this={field}
					bind:value={prompt}
					class="mt-1 w-full rounded-xl bg-base-50 p-3 dark:bg-base-800"
					placeholder="例：月明かりの下、石畳を歩く白い猫。水彩画風で。"
					rows="4"
					maxlength="2000"
					spellcheck="false"
					autocomplete="off"
				></textarea>
			</label>
			<div class="grid grid-cols-[minmax(0,1fr)_auto] gap-3">
				<label>
					モデル
					<select
						class="mt-1 block w-full rounded-lg bg-base-50 p-2 dark:bg-base-800"
						bind:value={model}
					>
						{#each options as option}<option value={option}>{imageLabels[option]}</option>{/each}
					</select>
				</label>
				<label>
					サイズ
					<select
						class="mt-1 block w-full rounded-lg bg-base-50 p-2 dark:bg-base-800"
						bind:value={size}
					>
						{#each sizes as side}<option value={side}>{side} × {side}</option>{/each}
					</select>
				</label>
			</div>
			{#if model === 'anima'}
				<p class="text-xs leading-relaxed text-amber-800 dark:text-amber-300">
					Anima Turbo は管理者本人の趣味・試用専用です。第三者への提供や業務には使えません。
				</p>
			{/if}
			<p class="text-xs leading-relaxed text-base-500 dark:text-base-400">
				この指示だけを使い、サーバー内で1枚生成します。会話の履歴や添付ファイルは使いません。
			</p>
		</fieldset>
		{#if error}<p role="alert" class="text-red-600 dark:text-red-400">{error}</p>{/if}
		<div class="flex items-center justify-end gap-3">
			{#if controller}
				<span role="status" class="mr-auto text-base-500">
					{saving ? '画像を保存中…' : '画像生成をリクエストしました…'}
				</span>
				<button
					type="button"
					class="rounded-full px-4 py-2 bg-base-100 dark:bg-base-700"
					disabled={saving}
					on:click={() => controller?.abort()}>停止</button
				>
			{:else}
				<button type="button" class="px-2 py-2" on:click={dismiss}>キャンセル</button>
				<button
					type="submit"
					disabled={!valid || disabled}
					class="rounded-full bg-base-900 px-5 py-2 text-base-0 disabled:opacity-40 dark:bg-base-50 dark:text-base-900"
					>{questionId ? 'もう一度生成' : '生成する'}</button
				>
			{/if}
		</div>
	</form>
</dialog>
