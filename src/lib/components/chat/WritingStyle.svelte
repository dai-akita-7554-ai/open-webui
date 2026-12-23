<script lang="ts">
	import { onDestroy, tick } from 'svelte';
	import { v4 as uuid } from 'uuid';
	import { captureSession } from '$lib/stores/session';
	import { LIMITS, validateProfiles, type StyleProfile } from '$lib/writing/styles';
	import { readSampleFiles } from '$lib/writing/sampleFiles';
	import ArrowPath from '../icons/ArrowPath.svelte';
	import Check from '../icons/Check.svelte';
	import ChevronDown from '../icons/ChevronDown.svelte';
	import DocumentArrowUp from '../icons/DocumentArrowUp.svelte';
	import Pencil from '../icons/Pencil.svelte';
	import Plus from '../icons/Plus.svelte';
	import Sparkles from '../icons/Sparkles.svelte';
	import Trash from '../icons/Trash.svelte';
	import XMark from '../icons/XMark.svelte';

	export let profiles: StyleProfile[];
	export let selected: string;
	export let disabled = false;
	export let encrypted = false;
	export let error = '';
	export let reload: () => Promise<void>;
	export let choose: (id: string) => void;
	export let save: (profiles: StyleProfile[], selectedId: string) => Promise<void>;
	export let analyze: (samples: string[], signal: AbortSignal) => Promise<string>;

	const sameSession = captureSession();
	const action =
		'inline-flex items-center justify-center gap-1.5 rounded-lg px-2.5 py-2 text-sm font-medium hover:bg-base-100 dark:hover:bg-base-800 disabled:opacity-50';
	const field =
		'mt-1 w-full block rounded-xl bg-base-50 dark:bg-base-800 px-3 py-2 font-normal text-base sm:text-sm focus:ring-2 focus:ring-sky-500';
	const hint = 'text-xs leading-relaxed text-base-600 dark:text-base-300';

	let dialog: HTMLDialogElement;
	let picker: HTMLInputElement;
	let rulesField: HTMLTextAreaElement;
	const empty = (): StyleProfile => ({
		id: '',
		name: '',
		description: '',
		samples: [''],
		rules: '',
		useSamples: false
	});
	let draft = empty();
	let editing = false;
	let existing = false;
	let original = '';
	// A saved reminder doesn't require keeping a second copy of the original samples.
	let analyzed: string[] | undefined;
	let before: { rules: string; analyzed: string[] | undefined } | undefined;
	let issue = '';
	let busy = false;
	let controller: AbortController | undefined;
	$: active = profiles.find((profile) => profile.id === selected);
	$: label = active?.name ?? (selected ? '文体を再選択' : '標準');
	$: samples = editing ? draft.samples.filter((text) => text.trim()) : [];
	$: pending =
		editing &&
		(analyzed === undefined ||
			samples.length !== analyzed.length ||
			samples.some((text, i) => text !== analyzed?.[i]));
	$: tooLong = draft.samples.findIndex((text) => text.length > LIMITS.sample);

	// Keep Enter, pasted files and drag events away from both chat composers' forms.
	function portal(node: HTMLDialogElement) {
		document.body.appendChild(node);
		return { destroy: () => node.remove() };
	}
	onDestroy(() => controller?.abort());

	function dismiss() {
		controller?.abort();
		draft = empty();
		editing = false;
		analyzed = undefined;
		before = undefined;
		original = issue = '';
		dialog.close();
	}

	function close() {
		if (busy) return;
		if (editing && JSON.stringify(draft) !== original && !confirm('保存せずに編集を終了しますか？'))
			return;
		dismiss();
	}

	async function edit(profile?: StyleProfile) {
		if (busy || disabled || !sameSession()) return;
		existing = !!profile;
		draft = profile ? structuredClone(profile) : { ...empty(), id: uuid() };
		analyzed = draft.analysisPending ? undefined : draft.samples.filter((text) => text.trim());
		original = JSON.stringify(draft);
		before = undefined;
		issue = '';
		editing = true;
		await tick();
		dialog.querySelector('input')?.focus();
	}

	async function perform(task: () => Promise<void>) {
		if (busy || controller || disabled || !sameSession()) return;
		busy = true;
		issue = '';
		try {
			await task();
		} catch (e) {
			issue =
				e instanceof Error && !(e instanceof TypeError)
					? e.message
					: '処理できませんでした。接続を確認してください。';
		} finally {
			busy = false;
		}
	}

	async function commit(remove = false) {
		if (remove && !confirm('この文体と文章サンプルをすべて削除しますか？ 元に戻せません。')) return;
		await perform(async () => {
			const index = profiles.findIndex((p) => p.id === draft.id);
			if (existing && (index < 0 || JSON.stringify(profiles[index]) !== original))
				throw Error('この文体は変更されています。開き直してから編集してください。');
			const next = [...profiles];
			if (remove) {
				next.splice(index, 1);
			} else {
				const profile = {
					...draft,
					name: draft.name.trim(),
					samples,
					analysisPending: samples.length > 0 && pending
				};
				if (index < 0) next.push(profile);
				else next[index] = profile;
			}
			validateProfiles(next);
			await save(next, remove ? (selected === draft.id ? '' : selected) : draft.id);
			dismiss();
		});
	}

	async function addSamples(texts: string[]) {
		const index = draft.samples.length;
		draft.samples = [...draft.samples, ...texts];
		await tick();
		dialog.querySelectorAll('textarea')[index]?.focus();
	}

	function importFiles() {
		const files = Array.from(picker.files ?? []);
		picker.value = '';
		if (!files.length) return;
		void perform(async () => {
			const texts = await readSampleFiles(files, LIMITS.samples - samples.length);
			draft.samples = samples;
			await addSamples(texts);
		});
	}

	async function analyzeStyle() {
		if (!samples.length || busy || controller || disabled || !sameSession()) return;
		issue = '';
		controller = new AbortController();
		const signal = controller.signal;
		try {
			if (tooLong !== -1) throw Error(`文章サンプルは1件${LIMITS.sample}文字以内にしてください。`);
			const result = await analyze(samples, signal);
			signal.throwIfAborted();
			if (!sameSession()) return;
			if (!result.trim() || result.length > LIMITS.rules)
				throw Error('分析結果を反映できません。文章を調整して再試行してください。');
			before = { rules: draft.rules, analyzed };
			draft.rules = result;
			analyzed = samples;
			await tick();
			rulesField?.scrollIntoView({ block: 'nearest' });
		} catch (e) {
			if (!signal.aborted)
				issue =
					e instanceof Error && !(e instanceof TypeError)
						? e.message
						: '文体を分析できませんでした。';
		} finally {
			controller = undefined;
		}
	}
</script>

<button
	type="button"
	aria-label="文体を選択"
	title={'文体：' + label}
	aria-haspopup="dialog"
	class="flex h-8 shrink-0 items-center gap-1 rounded-full px-2 text-[0.8125rem] disabled:opacity-50 {selected
		? 'bg-sky-50 text-sky-700 dark:bg-sky-400/10 dark:text-sky-300'
		: 'text-base-600 hover:bg-base-100 dark:text-base-300 dark:hover:bg-base-800'}"
	{disabled}
	on:click={() => dialog.showModal()}
>
	<Pencil />
	<span class="hidden max-w-24 truncate sm:block">{selected ? label : '文体'}</span>
	<ChevronDown className="hidden size-3 sm:block" />
</button>

<dialog
	use:portal
	bind:this={dialog}
	aria-label={editing ? '文体プロファイル' : '文体を選択'}
	class="m-auto max-w-[94vw] rounded-2xl bg-base-0 p-0 text-sm text-base-900 shadow-xl backdrop:bg-black/45 dark:bg-base-900 dark:text-base-100 {editing
		? 'w-[38rem]'
		: 'w-[25rem]'}"
	on:cancel|preventDefault={close}
	on:keydown|stopPropagation
>
	<div class="flex max-h-[90dvh] flex-col">
		<header class="flex items-center justify-between gap-2 px-5 pt-4 pb-2">
			<h2 class="flex items-center gap-2 text-base font-semibold">
				<Pencil className="size-5" />
				{editing ? (existing ? '文体を編集' : '新しい文体を作成') : '文体を選択'}
			</h2>
			<button type="button" class={action} aria-label="閉じる" disabled={busy} on:click={close}
				><XMark className="size-4" /></button
			>
		</header>

		<div class="min-h-0 overflow-y-auto overscroll-contain px-5 pb-3">
			{#if editing}
				<fieldset class="min-w-0 space-y-4" disabled={busy || !!controller}>
					<div class="grid gap-3 sm:grid-cols-2">
						<label class="font-medium"
							>文体名
							<input
								class={field}
								bind:value={draft.name}
								maxlength={LIMITS.name}
								placeholder="社外メール"
								autocomplete="off"
								spellcheck="false"
							/>
						</label>
						<label class="font-medium"
							>説明
							<input
								class={field}
								bind:value={draft.description}
								maxlength={LIMITS.description}
								placeholder="取引先への連絡用（任意）"
								autocomplete="off"
								spellcheck="false"
							/>
						</label>
					</div>

					<section>
						<h3 class="font-medium">
							文章サンプル <span class={hint}>{samples.length} / {LIMITS.samples} 件</span>
						</h3>
						<p class="{hint} mt-1">
							自分で書いた文章を1件ずつ貼り付けます。署名、返信の引用、個人情報は先に除いてください。
						</p>
						<div class="max-h-[32dvh] space-y-2 overflow-y-auto p-1">
							{#each draft.samples as _, i}
								<div class="flex items-start gap-1">
									<textarea
										aria-label={'文章サンプル ' + (i + 1)}
										class={field}
										rows="3"
										bind:value={draft.samples[i]}
										placeholder={'文章サンプル ' + (i + 1) + '（最大' + LIMITS.sample + '文字）'}
										spellcheck="false"
										autocomplete="off"
									></textarea>
									<button
										type="button"
										class="{action} mt-1 text-base-500"
										aria-label={'文章サンプル ' + (i + 1) + 'を削除'}
										on:click={() => (draft.samples = draft.samples.filter((_, j) => j !== i))}
										><Trash /></button
									>
								</div>
							{/each}
						</div>
						<div class="flex flex-wrap gap-1">
							<button
								type="button"
								class={action}
								disabled={draft.samples.length >= LIMITS.samples}
								on:click={() => addSamples([''])}><Plus />文章を追加</button
							>
							<input
								class="hidden"
								type="file"
								accept=".txt"
								multiple
								aria-label="ファイルから追加"
								bind:this={picker}
								on:change={importFiles}
							/>
							<button
								type="button"
								class={action}
								disabled={samples.length >= LIMITS.samples}
								on:click={() => picker.click()}><DocumentArrowUp />ファイルから追加</button
							>
						</div>
						<p class={hint}>UTF-8の .txt ファイルを複数選べます。1ファイルが1件になります。</p>
					</section>
					<section class="border-t border-base-200 pt-3 dark:border-base-700">
						<div class="flex flex-wrap items-center justify-between gap-1">
							<h3 class="font-medium">文体の特徴</h3>
							<button
								type="button"
								class="{action} text-sky-700 dark:text-sky-300"
								disabled={!samples.length || tooLong !== -1}
								on:click={analyzeStyle}><Sparkles />AIで文体を分析</button
							>
						</div>
						<textarea
							bind:this={rulesField}
							aria-label="文体の特徴"
							class={field}
							rows="4"
							bind:value={draft.rules}
							spellcheck="false"
							autocomplete="off"
							placeholder="手入力もできます。例：用件から書き、句読点には「，」「．」を使う。"
						></textarea>
						{#if before !== undefined}
							<button
								class="my-1 text-xs underline"
								type="button"
								on:click={() => {
									if (!before) return;
									draft.rules = before.rules;
									analyzed = before.analyzed;
									before = undefined;
								}}>分析前に戻す</button
							>
						{/if}
						<p class="{hint} mt-1">
							分析結果は編集できます。個人名や不要な指示を除いてから保存してください。
						</p>
					</section>
					<section class="space-y-1 border-t border-base-200 pt-3 dark:border-base-700">
						<label class="flex items-center gap-2 font-medium">
							<input
								type="checkbox"
								class="rounded"
								checked={draft.useSamples === true}
								on:change={(event) => (draft.useSamples = event.currentTarget.checked)}
							/>
							回答の仕上げに文章サンプルも使う
						</label>
						{#if draft.useSamples}
							<p class="text-xs leading-relaxed text-amber-800 dark:text-amber-300">
								分析の有無にかかわらず、原文を最大3件（各1600文字まで）参照します。個人名や案件名などが回答に混ざる可能性があります。
							</p>
						{:else}
							<p class={hint}>
								オフ（推奨）では「文体の特徴」だけで回答を整えます。文章サンプルは分析に使えます。
							</p>
							{#if samples.length && !draft.rules.trim()}
								<p class="text-xs leading-relaxed text-amber-800 dark:text-amber-300">
									文体の特徴が空のため、このまま保存すると元の回答を表示します。分析するか、特徴を手入力してください。
								</p>
							{/if}
						{/if}
					</section>
					<p class={hint}>
						{encrypted
							? 'ブラウザーで暗号化して保存します。'
							: '通常アカウントでは暗号化せずに保存します。'}分析・生成に必要な文章はローカルサーバーで平文で処理します。
					</p>
				</fieldset>
			{:else}
				<p class="{hint} mb-3">
					質問に答えたあと、ローカルモデルが回答の表現を整えます。検索や添付も通常どおり使えます。文体を適用できないときは元の回答を表示します。
				</p>
				<button
					type="button"
					aria-pressed={!selected}
					disabled={busy}
					aria-label="標準"
					class="{action} w-full !justify-start"
					on:click={() => {
						choose('');
						close();
					}}
				>
					<Check className={selected ? 'invisible size-4' : 'size-4'} />標準
				</button>
				{#each profiles as profile (profile.id)}
					<div class="flex items-center gap-1">
						<button
							type="button"
							aria-pressed={selected === profile.id}
							aria-label={profile.name}
							class="{action} min-w-0 flex-1 !justify-start text-left"
							disabled={busy || !!error}
							on:click={() => {
								choose(profile.id);
								close();
							}}
						>
							<Check
								className={selected === profile.id
									? 'size-4 shrink-0'
									: 'invisible size-4 shrink-0'}
							/>
							<span class="min-w-0">
								<span class="block break-all">{profile.name}</span>
								<span class="block truncate font-normal {hint}"
									>{profile.useSamples && profile.samples.length
										? 'サンプルも使用'
										: profile.rules.trim()
											? '特徴のみ'
											: '特徴が空のため元の回答を表示'} · {profile.samples
										.length}件{profile.description ? ' · ' + profile.description : ''}</span
								>
							</span>
						</button>
						<button
							type="button"
							class={action}
							aria-label={profile.name + 'を編集'}
							disabled={busy || !!error}
							on:click={() => edit(profile)}><Pencil /></button
						>
					</div>
				{/each}
			{/if}
		</div>

		{#if tooLong !== -1}
			<p role="alert" class="px-5 py-2 text-sm text-red-700 dark:text-red-300">
				文章サンプル {tooLong + 1} を{LIMITS.sample}文字以内にしてください。
			</p>
		{:else if issue || error}<p
				role="alert"
				class="px-5 py-2 text-sm text-red-700 dark:text-red-300"
			>
				{issue || error}
				{#if editing}
					<button
						type="button"
						class="underline"
						disabled={busy || !!controller}
						on:click={() => perform(reload)}>文体一覧を再読み込み</button
					>
				{/if}
			</p>{/if}
		<footer
			class="flex flex-wrap items-center gap-1 border-t border-base-200 px-3 py-3 dark:border-base-700"
		>
			{#if controller}
				<span class="mx-2 flex-1" role="status">文体を分析中…</span>
				<button type="button" class={action} on:click={() => controller?.abort()}>分析を停止</button
				>
			{:else if editing}
				{#if pending}
					<p
						role="status"
						class="w-full rounded-lg bg-sky-50 px-3 py-2 text-xs leading-relaxed text-sky-800 dark:bg-sky-400/10 dark:text-sky-200"
					>
						文章サンプルを変更しました。{samples.length
							? '「AIで文体を分析」を押し、結果を確認してから保存すると、変更を特徴に反映できます。'
							: 'すべて削除しても「文体の特徴」は残ります。内容を確認してください。'}
					</p>
				{/if}
				{#if existing}
					<button
						type="button"
						class="{action} text-red-700 dark:text-red-300"
						disabled={busy || !!error}
						aria-label="プロファイルを削除"
						on:click={() => commit(true)}
						><Trash /><span class="hidden sm:inline">プロファイルを削除</span></button
					>
				{/if}
				<button type="button" class="{action} ml-auto" disabled={busy} on:click={close}
					>キャンセル</button
				>
				<button
					type="button"
					class="rounded-xl bg-base-900 px-5 py-2 font-medium text-base-0 disabled:opacity-50 dark:bg-base-50 dark:text-base-900"
					disabled={busy ||
						!!error ||
						tooLong !== -1 ||
						!draft.name.trim() ||
						(!samples.length && !draft.rules.trim())}
					on:click={() => commit()}>保存</button
				>
			{:else}
				{#if !error}
					<button
						type="button"
						class="{action} text-sky-700 dark:text-sky-300"
						disabled={busy || profiles.length >= LIMITS.profiles}
						on:click={() => edit()}><Plus />新しい文体を作成</button
					>
				{/if}
				<button
					type="button"
					class="{action} ml-auto"
					disabled={busy}
					on:click={() => perform(reload)}
				>
					<ArrowPath />再読み込み
				</button>
			{/if}
		</footer>
	</div>
</dialog>
