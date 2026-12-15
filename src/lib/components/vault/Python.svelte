<script lang="ts">
	import { getContext, onDestroy, tick } from 'svelte';
	import type { Limits } from '$lib/encryption/limits';
	import { vaultRequest, type Entry } from '$lib/apis/vault';
	import { executePython } from '$lib/encryption/python';
	export let limits: Limits;
	export let proof: string;
	export let files: Entry[];
	export let loadFile: (entry: Entry) => Promise<File>;
	export let save: (code: string, text: string, outputs: File[]) => Promise<void>;
	const i18n: any = getContext('i18n');
	let dialog: HTMLDialogElement;
	let code = '';
	let chosen: string[] = [];
	let active = false;
	let error = '';
	let extra = false;
	let minutes = 0;
	let status = '';
	let stop: AbortController | undefined;
	let expiry: ReturnType<typeof setTimeout>;
	let heartbeat: ReturnType<typeof setInterval>;
	const style =
		'px-3 py-2 rounded-xl border border-base-200 dark:border-base-700 disabled:opacity-50';
	export async function open(source: string, ids: string[]) {
		if (active) return;
		error = '';
		code = source;
		chosen = ids;
		await tick();
		dialog.showModal();
	}
	function close() {
		stop?.abort();
		code = '';
		chosen = [];
		dialog.close();
	}
	onDestroy(() => {
		stop?.abort();
		clearTimeout(expiry);
		clearInterval(heartbeat);
	});
	function arm(seconds: number) {
		clearTimeout(expiry);
		extra = false;
		minutes = seconds / 60;
		expiry = setTimeout(() => {
			if (!limits.pythonExtend) {
				stop?.abort(new DOMException('Time limit reached', 'TimeoutError'));
				return;
			}
			extra = true;
			expiry = setTimeout(() => stop?.abort(), 60000);
		}, seconds * 1000);
	}
	async function execute() {
		if (active || !code.trim()) return;
		active = true;
		error = '';
		extra = false;
		const job = new AbortController();
		stop = job;
		const run = crypto.randomUUID();
		const lease = (release = false) =>
			vaultRequest('python', 'POST', { proof, run, release }, AbortSignal.timeout(15000));
		try {
			status = $i18n.t('vault.startPython');
			await lease();
			heartbeat = setInterval(
				() => lease().catch(() => job.abort(new Error('Python session expired'))),
				25000
			);
			const data: File[] = [];
			let size = 0;
			for (const entry of files.filter((f) => chosen.includes(f.id))) {
				job.signal.throwIfAborted();
				const file = await loadFile(entry);
				size += file.size;
				if (size > limits.pythonInputMB * 1e6)
					throw Error($i18n.t('vault.tooLarge') + ' ' + limits.pythonInputMB + ' MB');
				data.push(file);
			}
			const result = await executePython(code, data, limits, job.signal, () => {
				status = $i18n.t('vault.running');
				arm(limits.pythonSeconds);
			});
			job.signal.throwIfAborted();
			clearTimeout(expiry);
			extra = false;
			const outputs = result.files.map(
				(f) =>
					new File([f.bytes], f.name, {
						type: /\.png$/i.test(f.name) ? 'image/png' : 'application/octet-stream'
					})
			);
			status = $i18n.t('vault.saving');
			stop = undefined;
			await save(
				code,
				result.text + (result.overflow ? '\n… ' + $i18n.t('vault.clipped') : ''),
				outputs
			);
			close();
		} catch (e) {
			if (e instanceof DOMException && e.name === 'AbortError') error = $i18n.t('vault.stopped');
			else error = e instanceof Error ? e.message : $i18n.t('vault.failed');
		} finally {
			clearTimeout(expiry);
			clearInterval(heartbeat);
			await lease(true).catch(() => {});
			active = false;
			extra = false;
			stop = undefined;
		}
	}
</script>

<dialog
	bind:this={dialog}
	class="m-auto w-[95vw] max-w-2xl max-h-[90vh] p-5 rounded-2xl bg-base-0 text-base-900 dark:bg-base-900 dark:text-base-50 backdrop:bg-black/50"
	on:cancel|preventDefault={() => (active ? stop?.abort() : close())}
>
	<h2 class="text-xl font-semibold mb-3">Python · Pyodide</h2>
	<p class="text-sm mb-3">{$i18n.t('vault.pythonNote')}</p>
	<textarea
		aria-label="Python"
		class="w-full p-3 bg-base-100 dark:bg-base-950 font-mono text-sm rounded-xl"
		rows="10"
		bind:value={code}
		disabled={active}
		spellcheck="false"
	></textarea>
	<details class="my-3" open={chosen.length > 0}>
		<summary class="cursor-pointer">/input ({chosen.length})</summary>
		<div class="max-h-36 overflow-auto">
			{#each files as entry}
				<label class="block break-all"
					><input type="checkbox" disabled={active} value={entry.id} bind:group={chosen} />
					{entry.label}</label
				>
			{/each}
		</div>
	</details>
	{#if error}<p role="alert" class="text-sm text-red-500">{error}</p>{/if}
	{#if active}
		<p role="status">{status}</p>
		{#if extra}<p>
				{$i18n.t('vault.extension', { minutes: Math.round(minutes * 100) / 100 })}
			</p>{/if}
		<div class="flex gap-2 mt-3">
			<button class={style} disabled={!stop} on:click={() => stop?.abort()}
				>{$i18n.t('vault.stop')}</button
			>
			{#if extra}
				<button class={style} on:click={() => arm(300)}>{$i18n.t('vault.plus5')}</button>
				<button class={style} on:click={() => arm(1800)}>{$i18n.t('vault.plus30')}</button>
			{/if}
		</div>
	{:else}
		<div class="flex gap-2 justify-end">
			<button class={style} on:click={close}>{$i18n.t('Cancel')}</button>
			<button class={style + ' bg-blue-600 text-white'} disabled={!code.trim()} on:click={execute}
				>{$i18n.t('vault.execute')}</button
			>
		</div>
	{/if}
</dialog>
