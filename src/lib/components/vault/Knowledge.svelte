<script lang="ts">
	import { getContext, onDestroy, onMount } from 'svelte';
	import type { Unlock } from '$lib/encryption/vault';
	import type { Limits } from '$lib/encryption/limits';
	import { within, uploadLimit } from '$lib/encryption/operations';
	import {
		listDocuments,
		register,
		retrieve,
		removeDocument,
		original,
		type DocumentEntry
	} from '$lib/encryption/knowledge';
	export let session: Unlock;
	export let limits: Limits;
	export let selection: string[] = [];
	export let disabled: boolean;
	const i18n: any = getContext('i18n');
	let docs: DocumentEntry[] = [];
	let library = '';
	let status = '';
	let issue = '';
	let controller: AbortController | undefined;
	let panel: HTMLDialogElement;
	let input: HTMLInputElement;
	const small =
		'text-sm py-1.5 px-3 rounded-lg border border-base-200 dark:border-base-700 disabled:opacity-50';
	let list: File[] = [];
	$: groups = Array.from(new Set(docs.map((d) => d.library)));
	$: names = docs.filter((d) => selection.includes(d.id) && d.ready).map((d) => d.name);
	$: size = list.reduce((s, f) => s + f.size, 0);
	async function refresh() {
		docs = await listDocuments(session);
	}
	function error(e: unknown) {
		if (e instanceof DOMException)
			return $i18n.t(
				e.name === 'TimeoutError'
					? 'vault.timeout'
					: e.name === 'AbortError'
						? 'vault.stopped'
						: 'vault.invalid'
			);
		return e instanceof Error ? e.message : $i18n.t('vault.failed');
	}
	onMount(() => {
		refresh().catch((e) => (issue = error(e)));
	});
	onDestroy(() => controller?.abort());
	async function perform(action: (signal: AbortSignal) => Promise<void>) {
		if (controller) return;
		controller = new AbortController();
		issue = '';
		status = $i18n.t('vault.working');
		try {
			await action(controller.signal);
		} catch (e) {
			issue = error(e);
		} finally {
			try {
				await refresh();
			} catch (e) {
				issue = error(e);
			}
			status = '';
			controller = undefined;
		}
	}
	function context(signal: AbortSignal) {
		return { session, limits, signal, progress: (s: string) => (status = s) };
	}
	async function process(files: File[], name: string, signal: AbortSignal) {
		if (!name || files.reduce((n, f) => n + f.size, 0) > limits.batchMB * 1e6)
			throw Error($i18n.t('vault.batchLimit'));
		for (const file of files) {
			signal.throwIfAborted();
			const max = Math.min(limits.documentMB, uploadLimit(file, limits));
			if (file.size > max * 1e6) throw Error($i18n.t('vault.tooLarge') + ' ' + max + ' MB');
			status = file.name;
			await within(limits.indexSeconds, signal, (s) => register(context(s), name, docs, file));
			await refresh();
		}
		list = [];
		input.value = '';
	}
	function resume(doc: DocumentEntry) {
		return perform(async (signal) => {
			const file = await original(context(signal), doc);
			await process([file], doc.library, signal);
		});
	}
	function download(doc: DocumentEntry) {
		return perform(async (signal) => {
			const file = await original(context(signal), doc);
			const link = document.createElement('a');
			link.href = URL.createObjectURL(file);
			link.download = doc.name;
			link.click();
			setTimeout(() => URL.revokeObjectURL(link.href), 30000);
		});
	}
	function toggleGroup(group: string, include: boolean) {
		const ids = docs.filter((d) => d.library === group && d.ready).map((d) => d.id);
		selection = include
			? [...new Set([...selection, ...ids])]
			: selection.filter((id) => !ids.includes(id));
	}
	export async function lookup(
		question: string,
		parent: AbortSignal,
		progress: (v: string) => void
	) {
		if (!selection.length) return [];
		return within(limits.retrieveSeconds, parent, async (signal) => {
			const available = (await listDocuments(session)).filter(
				(doc) => selection.includes(doc.id) && doc.ready
			);
			if (available.length !== selection.length) throw Error($i18n.t('vault.missingDoc'));
			return retrieve({ session, limits, signal, progress }, available, question);
		});
	}
	function forget(d: DocumentEntry) {
		if (!confirm($i18n.t('vault.delete') + ' ' + d.name)) return;
		return perform(async () => {
			await removeDocument(session, d);
			selection = selection.filter((id) => id !== d.id);
		});
	}
</script>

<button
	class="underline"
	{disabled}
	title={names.join(', ')}
	on:click={() => {
		panel.showModal();
		void perform(async () => {});
	}}>{$i18n.t('vault.knowledge')} ({selection.length})</button
>
<dialog
	bind:this={panel}
	class="m-auto max-h-[90vh] w-[95vw] max-w-2xl rounded-2xl p-5 dark:bg-base-900 dark:text-base-50 backdrop:bg-black/50"
	on:cancel|preventDefault={() => {
		if (controller) controller.abort();
		else panel.close();
	}}
>
	<div class="flex justify-between items-center mb-3">
		<h2 class="text-xl font-semibold">{$i18n.t('vault.knowledge')}</h2>
		<button class={small} disabled={!!controller} on:click={() => panel.close()}
			>{$i18n.t('Close')}</button
		>
	</div>
	<p class="text-sm mb-3">{$i18n.t('vault.knowledgeNotice')}</p>
	<fieldset disabled={!!controller} class="space-y-3">
		<input
			class="p-2 rounded-xl w-full bg-transparent border"
			list="library-names"
			maxlength="100"
			bind:value={library}
			placeholder={$i18n.t('vault.library')}
		/>
		<datalist id="library-names"
			>{#each groups as group}<option value={group}></option>{/each}</datalist
		>
		<input
			class="block w-full text-sm"
			type="file"
			multiple
			bind:this={input}
			accept=".pdf,.txt,.md,.docx,.csv,.tsv,.xls,.xlsx,.ods,.json,.odt"
			on:change={(e) => (list = Array.from(e.currentTarget.files ?? []))}
		/>
		<button
			class={small}
			disabled={!library.trim() || !list.length || size > limits.batchMB * 1e6}
			on:click={() => perform((s) => process(list, library.trim(), s))}
			>{$i18n.t('vault.register')}</button
		>
		<span class="text-xs">{(size / 1e6).toFixed(1)} / {limits.batchMB} MB</span>
	</fieldset>
	{#if issue}<p role="alert" class="text-sm text-red-500 my-2">{issue}</p>{/if}
	{#if controller}<p role="status" class="text-sm my-2 break-all">
			{status}
			<button class={small} on:click={() => controller?.abort()}>{$i18n.t('vault.stop')}</button>
		</p>{/if}
	<hr class="my-4" />
	<div class="flex justify-between items-center">
		<h3>{$i18n.t('vault.useDocs')}</h3>
		<button class={small} on:click={() => (selection = [])}>{$i18n.t('vault.clear')}</button>
	</div>
	{#each groups as group}
		{@const members = docs.filter((d) => d.library === group)}
		{@const ready = members.filter((d) => d.ready)}
		<div class="my-4">
			<label class="font-medium"
				><input
					type="checkbox"
					checked={!!ready.length && ready.every((d) => selection.includes(d.id))}
					disabled={!ready.length}
					on:change={(e) => toggleGroup(group, e.currentTarget.checked)}
				/>
				{group}</label
			>
			{#each members as doc}
				<div class="ml-3 flex flex-wrap items-center gap-2 py-2 text-sm">
					<label class="flex-1 break-all"
						><input type="checkbox" bind:group={selection} value={doc.id} disabled={!doc.ready} />
						{doc.name} · {doc.chunks}/{doc.total}</label
					>
					{#if doc.uploaded === doc.size}
						<button class={small} disabled={!!controller} on:click={() => download(doc)}
							>{$i18n.t('Download')}</button
						>
						{#if !doc.ready}<button
								class={small}
								disabled={!!controller}
								on:click={() => resume(doc)}>{$i18n.t('vault.continue')}</button
							>{/if}
					{:else}<span>{$i18n.t('vault.reselect')}</span>{/if}
					<button class={small} disabled={!!controller} on:click={() => forget(doc)}
						>{$i18n.t('Delete')}</button
					>
				</div>
			{/each}
		</div>
	{/each}
</dialog>
