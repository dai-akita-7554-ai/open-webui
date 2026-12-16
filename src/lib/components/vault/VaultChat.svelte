<script lang="ts">
	import { createEventDispatcher, getContext, onMount, onDestroy, tick } from 'svelte';
	import { getModels } from '$lib/apis';
	import {
		listRecords,
		readRecord,
		removeRecord,
		saveRecord,
		vaultRequest,
		type Entry
	} from '$lib/apis/vault';
	import { saveAttachment, readAttachment } from '$lib/encryption/attachment';
	import { encode, type Unlock } from '$lib/encryption/vault';
	import { extract, selectAttachment } from '$lib/encryption/knowledge';
	import Knowledge from './Knowledge.svelte';
	import GuideLinks from '$lib/components/common/GuideLinks.svelte';
	let knowledge: Knowledge;
	let selection: string[] = [];
	import { settings, user } from '$lib/stores';
	import { shouldSendChat } from '$lib/utils/chatSend';
	import { toast } from 'svelte-sonner';

	import Python from './Python.svelte';
	import Plot from './Plot.svelte';
	import { pythonBlock } from '$lib/encryption/python';
	let python: Python;
	let pythonMode = false;
	import WebConsent from './WebConsent.svelte';
	import {
		proposal,
		queriesFromReply,
		sourceContext,
		type Source,
		type WebState
	} from '$lib/encryption/web';
	let webUrls = '';
	let expand = false;
	let consent: WebConsent;
	let web: WebState = { enabled: false, remember: false };
	import Search from './Search.svelte';
	import { highlight } from '$lib/encryption/search';
	import { discard } from '$lib/encryption/cache';
	import type { Limits } from '$lib/encryption/limits';
	import { uploadLimit, within } from '$lib/encryption/operations';
	let task = new AbortController();
	let progress = '';
	onDestroy(() => task.abort());
	let limits: Limits;
	let focusId = '';
	let focusQuery = '';
	export let session: Unlock;
	const i18n: any = getContext('i18n');
	const dispatch = createEventDispatcher();
	let entries: Entry[] = [];
	let models: { id: string; name: string }[] = [];
	let model = '';
	let query = '';
	let current: Entry;
	type ChatMessage = {
		id: string;
		role: string;
		content: string;
		parentId: string | null;
		childrenIds: string[];
		files?: { id?: string; file?: { id?: string }; name?: string }[];
		model?: string;
		timestamp?: number;
		python?: string;
		research?: { queries: string[]; sources: Source[] };
	};
	type History = { currentId: string | null; messages: Record<string, ChatMessage> };
	let documentData: {
		vaultWeb?: WebState;
		vaultDocuments?: string[];
		title?: string;
		chat: { history: History; title?: string; models?: string[] };
	};
	let draft = '';
	let composing = false;
	let busy = false;
	let attached: Entry[] = [];
	let messagesPane: HTMLElement;
	let showList = false;
	let error = '';
	const button =
		'rounded-xl px-3 py-2 text-sm hover:bg-base-100 dark:hover:bg-base-800 disabled:opacity-50';
	$: history = documentData?.chat?.history;
	$: messages = branch(history);
	$: files = entries.filter((e) => e.kind === 'file');
	$: chats = entries.filter(
		(e) => e.kind === 'chat' && e.label.toLowerCase().includes(query.toLowerCase())
	);

	function branch(history: History) {
		const items: ChatMessage[] = [];
		const seen = new Set();
		let id = history?.currentId;
		while (id && history.messages[id] && !seen.has(id)) {
			seen.add(id);
			items.push(history.messages[id]);
			id = history.messages[id].parentId;
		}
		return items.reverse();
	}

	function newChat() {
		selection = [];
		pythonMode = false;
		webUrls = '';
		expand = false;
		web = { enabled: false, remember: false };
		focusId = focusQuery = '';
		current = { id: crypto.randomUUID(), kind: 'chat', label: '', revision: 0 };
		documentData = { chat: { history: { currentId: null, messages: {} } } };
		draft = '';
		attached = [];
		showList = false;
		error = '';
	}

	async function scroll() {
		await tick();
		if (messagesPane) messagesPane.scrollTop = messagesPane.scrollHeight;
	}

	async function run(action: () => Promise<void>) {
		if (busy) return;
		error = '';
		task = new AbortController();
		busy = true;
		try {
			await action();
		} catch (e) {
			if (task.signal.aborted) return;
			if (e instanceof DOMException && e.name === 'TimeoutError') {
				error = $i18n.t('vault.timeout');
				return;
			}
			error =
				e instanceof DOMException
					? $i18n.t('vault.invalid')
					: e instanceof Error
						? e.message
						: $i18n.t('vault.failed');
		} finally {
			busy = false;
			progress = '';
		}
	}

	onMount(() => {
		newChat();
		void run(async () => {
			limits = await vaultRequest<Limits>('limits');
			entries = await listRecords(session);
			const available: {
				id: string;
				name: string;
				pipe?: unknown;
				pipeline?: unknown;
				owned_by?: string;
			}[] = await getModels(localStorage.token, false, false, { machineId: null });
			models = available.filter((m) => !m.pipe && !m.pipeline && m.owned_by !== 'router');
			model = models[0]?.id ?? '';
		});
	});

	async function selectChat(entry: Entry, id = '', words = '') {
		const record = await readRecord(session, entry);
		newChat();
		current = { ...entry, revision: record.revision, label: record.label };
		documentData = record.value;
		selection = documentData.vaultDocuments ?? [];
		web = {
			enabled: documentData.vaultWeb?.enabled === true,
			remember: documentData.vaultWeb?.remember === true
		};
		if (id && documentData.chat.history.messages[id]) {
			if (!branch(documentData.chat.history).some((m) => m.id === id))
				documentData.chat.history.currentId = id;
			focusId = id;
			focusQuery = words;
		}
		const previous = documentData.chat.models?.[0];
		if (previous && models.some((m) => m.id === previous)) model = previous;
		if (focusId) {
			await tick();
			messagesPane.querySelector('[data-found]')?.scrollIntoView({ block: 'center' });
		} else await scroll();
	}

	async function storeFile(file: File, generated = false) {
		if (!limits) throw Error('Loading');
		const max = uploadLimit(file, limits);
		if (!generated && file.size > max * 1e6)
			throw new Error($i18n.t('vault.tooLarge') + ' ' + max + ' MB');
		const ref = { id: crypto.randomUUID(), kind: 'file' as const };
		const saved = await saveAttachment(
			session,
			ref,
			file,
			(percent) => {
				progress = file.name + ' · ' + percent + '%';
			},
			generated ? undefined : task.signal
		);
		const entry = { ...ref, label: file.name, revision: saved.revision };
		entries = [entry, ...entries];
		return entry;
	}
	async function attach(file: File) {
		const entry = await storeFile(file);
		attached = [...attached, entry];
	}

	async function loadFile(entry: Entry) {
		return readAttachment(session, entry);
	}

	async function download(entry: Entry) {
		const file = await loadFile(entry);
		const url = URL.createObjectURL(file);
		const link = document.createElement('a');
		link.download = file.name;
		link.href = url;
		link.click();
		setTimeout(() => URL.revokeObjectURL(url), 30000);
	}

	async function erase(entry: Entry) {
		if (!confirm($i18n.t('vault.delete') + ' ' + entry.label)) return;
		await removeRecord(session, entry);
		await discard(session, entry);
		entries = entries.filter((e) => e !== entry);
		attached = attached.filter((e) => e.id !== entry.id);
		if (current.id === entry.id) newChat();
	}

	async function append(
		role: string,
		content: string,
		references: Entry[] = [],
		research?: ChatMessage['research'],
		pythonCode?: string
	) {
		const id = crypto.randomUUID();
		const data = structuredClone(documentData);
		const h = data.chat.history;
		const parent = h.currentId ? h.messages[h.currentId] : null;
		h.messages[id] = {
			id,
			role,
			content,
			model,
			research,
			python: pythonCode,
			timestamp: Math.floor(Date.now() / 1000),
			parentId: h.currentId,
			childrenIds: [],
			files: references.map((e) => ({ id: e.id, name: e.label }))
		};
		if (parent) parent.childrenIds = [...(parent.childrenIds ?? []), id];
		h.currentId = id;
		data.chat.models = [model];
		data.title = data.chat.title = current.label || content.slice(0, 70);
		await persist(data);
		await scroll();
	}
	async function persist(data: typeof documentData) {
		data.vaultWeb = { ...web };
		data.vaultDocuments = [...selection];
		const saved = await saveRecord(
			session,
			current,
			current.revision,
			data.title ?? current.label,
			data
		);
		documentData = data;
		current = {
			...current,
			updated_at: Date.now(),
			label: data.title ?? current.label,
			revision: saved.revision
		};
		entries = [current, ...entries.filter((e) => e.id !== current.id || e.kind !== 'chat')];
	}
	async function webSetting(enabled: boolean) {
		web = { enabled, remember: false };
		if (current.revision) await persist(structuredClone(documentData));
	}
	async function research(): Promise<NonNullable<ChatMessage['research']>> {
		const urls = webUrls.trim().split(/\s+/).filter(Boolean);
		if (urls.length > limits.pages || urls.some((u) => !/^https?:\/\//i.test(u)))
			throw new Error($i18n.t('vault.invalidUrls') + ' ' + limits.pages);
		let queries: string[] = [];
		if (web.enabled) {
			progress = $i18n.t('vault.web');
			const plan = await vaultRequest<{ content: string }>(
				'infer',
				'POST',
				{
					proof: session.proof,
					model,
					purpose: 'web_queries',
					messages: [{ role: 'user', content: proposal(draft, limits) }]
				},
				task.signal
			);
			try {
				queries = queriesFromReply(plan.content, limits.queries);
			} catch {
				throw new Error($i18n.t('vault.badPlan'));
			}
			if (queries.length && !web.remember) {
				const decision = await consent.ask(queries);
				if (decision === 'cancel') return { queries: [], sources: [] };
				if (decision === 'thread') web = { ...web, remember: true };
			}
		}
		task.signal.throwIfAborted();
		if (!queries.length && !urls.length) return { queries, sources: [] };
		progress = $i18n.t('vault.web');
		const sources = await within(limits.webTotal, task.signal, (signal) =>
			vaultRequest<Source[]>(
				'web',
				'POST',
				{ proof: session.proof, queries, urls, expand: expand && queries.length > 0 },
				signal
			)
		);
		if (sources.some((s) => s.failed)) toast.warning($i18n.t('vault.pageFailed'));
		if (!sources.some((s) => s.text.trim()))
			throw new Error($i18n.t(urls.length ? 'vault.pageFailed' : 'vault.noWebResults'));
		return { queries, sources };
	}

	async function savePython(code: string, text: string, outputs: File[]) {
		const saved: Entry[] = [];
		for (const file of outputs) saved.push(await storeFile(file, true));
		await append('assistant', text || $i18n.t('vault.pythonDone'), saved, undefined, code);
		attached = [];
		pythonMode = false;
	}
	async function send() {
		if (!draft.trim() || !model) return;
		// Resolve help before external searches or opening selected private material.
		if (web.enabled || webUrls.trim() || selection.length || attached.length || pythonMode) {
			const { content } = await vaultRequest<{ content: string }>(
				'infer',
				'POST',
				{
					proof: session.proof,
					model,
					purpose: 'guide',
					messages: [{ role: 'user', content: draft }]
				},
				task.signal
			);
			if (content) {
				await append('user', draft);
				draft = '';
				await append('assistant', content);
				return;
			}
		}
		const parts: [
			{ type: 'text'; text: string },
			...{ type: 'image_url'; image_url: { url: string } }[]
		] = [{ type: 'text', text: draft }];
		if (pythonMode) {
			parts[0].text +=
				'\nWrite a single fenced python code block to perform the task in Pyodide. Inputs in /input: ' +
				JSON.stringify(attached.map((f) => f.label)) +
				'. Use numpy, scipy, pandas, matplotlib (Agg), openpyxl or standard library. Save outputs to /output. Show the code, do not claim to have run it.';
		}
		const documents: Source[] = [];
		for (const entry of pythonMode ? [] : attached) {
			const file = await loadFile(entry);
			if (['image/jpeg', 'image/png', 'image/webp', 'image/gif'].includes(file.type)) {
				parts.push({
					type: 'image_url',
					image_url: {
						url: 'data:' + file.type + ';base64,' + encode(new Uint8Array(await file.arrayBuffer()))
					}
				});
			} else {
				progress = file.name;
				const pages = await within(limits.extractSeconds, task.signal, (s) => extract(file, s));
				if (!pages.length) throw Error($i18n.t('vault.unsupported'));
				if (pages.length > 12 || pages.reduce((n, p) => n + p.text.length, 0) > 12000) {
					documents.push(...(await selectAttachment(pages, entry.label, draft, limits.topK)));
				} else {
					parts[0].text += '\n\n' + pages.map((p) => p.text).join('\n');
				}
			}
		}
		if (selection.length) {
			progress = $i18n.t('vault.knowledge');
			documents.push(...(await knowledge.lookup(draft, task.signal, (v) => (progress = v))));
		}
		const evidence = await research();
		evidence.sources = [...documents, ...evidence.sources];
		parts[0].text += sourceContext(evidence.sources, draft);
		const context: { role: string; content: string | typeof parts }[] = messages
			.filter((m) => ['user', 'assistant'].includes(m.role) && typeof m.content === 'string')
			.map(({ role, content }) => ({ role, content }));
		task.signal.throwIfAborted();
		progress = '';
		context.push({ role: 'user', content: parts.length === 1 ? parts[0].text : parts });
		await append('user', draft, attached, evidence);
		webUrls = '';
		draft = '';
		attached = [];
		const reply = await vaultRequest<{ content: string }>(
			'infer',
			'POST',
			{
				proof: session.proof,
				model,
				messages: context
			},
			task.signal
		);
		try {
			await append('assistant', reply.content);
		} catch (e) {
			toast.error($i18n.t('vault.unsaved'));
			draft = reply.content;
			throw e;
		}
	}
</script>

<WebConsent bind:this={consent} />
{#if limits}<Python
		bind:this={python}
		proof={session.proof}
		{limits}
		{files}
		{loadFile}
		save={savePython}
	/>{/if}
<aside
	class="{showList
		? 'flex absolute inset-y-0 left-0 z-20 shadow-xl'
		: 'hidden'} md:static md:flex w-64 flex-col p-3 gap-2 bg-base-50 dark:bg-base-950"
>
	<div class="flex items-center justify-between">
		<button class={button} disabled={busy} on:click={newChat}>＋ {$i18n.t('New Chat')}</button>
		<button class="md:hidden p-2" on:click={() => (showList = false)} aria-label={$i18n.t('Close')}
			>✕</button
		>
	</div>
	<input
		class="bg-transparent rounded-lg p-2 text-sm border border-base-200 dark:border-base-700"
		bind:value={query}
		placeholder={$i18n.t('vault.search')}
	/>
	{#if limits}
		{#key entries}
			<Search
				{session}
				chats={entries.filter((e) => e.kind === 'chat')}
				seconds={limits.searchSeconds}
				disabled={busy}
				jump={(entry, id, words) => run(() => selectChat(entry, id, words))}
			/>
		{/key}
	{/if}
	<div class="overflow-auto flex-1">
		{#each chats as entry}
			<div
				class="flex items-center rounded-xl {current?.id === entry.id
					? 'bg-base-200 dark:bg-base-800'
					: ''}"
			>
				<button
					class="{button} flex-1 text-left truncate"
					disabled={busy}
					title={entry.label}
					on:click={() => run(() => selectChat(entry))}>{entry.label}</button
				>
				<button
					class={button}
					aria-label={$i18n.t('Delete')}
					disabled={busy}
					on:click={() => run(() => erase(entry))}>×</button
				>
			</div>
		{/each}
		{#if files.length}
			<h2 class="text-xs text-base-500 mt-5 px-3">{$i18n.t('Files')}</h2>
			{#each files as entry}
				<div class="flex items-center">
					<button
						class="{button} flex-1 text-left truncate"
						title={entry.label}
						disabled={busy}
						on:click={() => run(() => download(entry))}>{entry.label}</button
					>
					<button
						class={button}
						aria-label={$i18n.t('vault.attach')}
						disabled={busy || attached.includes(entry)}
						on:click={() => {
							attached = [...attached, entry];
							showList = false;
						}}>＋</button
					>
					<button
						class={button}
						aria-label={$i18n.t('Delete')}
						disabled={busy}
						on:click={() => run(() => erase(entry))}>×</button
					>
				</div>
			{/each}
		{/if}
	</div>
	<button class="{button} text-left" disabled={busy} on:click={() => dispatch('rotate')}
		>{$i18n.t('vault.rotate')}</button
	>
	{#if $user?.role === 'admin'}
		<a href="/admin/users/overview" data-sveltekit-reload class="{button} text-left"
			>{$i18n.t('Admin Panel')}</a
		>
	{/if}
	<button class="{button} text-left" on:click={() => dispatch('settings')}
		>{$i18n.t('Settings')}</button
	>
	<button class="{button} text-left" on:click={() => dispatch('signout')}
		>{$i18n.t('Sign Out')} · {$user?.name}</button
	>
</aside>

<main class="min-w-0 flex-1 flex flex-col">
	<header class="flex p-3 gap-3 items-center">
		<button class="p-2 md:hidden" aria-label={$i18n.t('Chats')} on:click={() => (showList = true)}
			>☰</button
		>
		<select
			class="min-w-0 bg-transparent p-2 font-medium"
			aria-label={$i18n.t('Model')}
			disabled={busy}
			bind:value={model}
		>
			{#each models as m}<option value={m.id}>{m.name || m.id}</option>{/each}
		</select>
		<button class="{button} ml-auto" on:click={() => dispatch('lock')}
			>{$i18n.t('vault.lock')}</button
		>
	</header>
	<div class="flex-1 overflow-auto" bind:this={messagesPane}>
		<div class="max-w-3xl mx-auto p-5 space-y-6">
			{#if !messages.length}
				<h1 class="text-2xl font-semibold pt-16">{$i18n.t('vault.title')}</h1>
			{/if}
			{#each messages as message, mi}
				<div
					class={message.role === 'user'
						? 'ml-auto bg-base-100 dark:bg-base-800 rounded-2xl px-4 py-3 w-fit max-w-[90%]'
						: ''}
				>
					{#if message.research?.queries.length || message.research?.sources.length}
						<details class="text-sm py-2">
							<summary class="cursor-pointer"
								>{$i18n.t('vault.sources')} ({message.research.sources.length})</summary
							>
							<div class="py-2 break-words">{message.research.queries.join(' · ')}</div>
							{#each message.research.sources as source, i}
								<details class="pb-2 break-words">
									<summary
										>[{i + 1}] {source.title}
										{source.failed
											? $i18n.t('vault.pageFailed')
											: source.truncated
												? '…'
												: ''}</summary
									>
									{#if /^https?:\/\//i.test(source.url)}
										<a
											class="underline break-all"
											rel="noopener noreferrer"
											referrerpolicy="no-referrer"
											target="_blank"
											href={source.url}>{source.url}</a
										>
									{/if}
									<p class="whitespace-pre-line">{source.text}</p>
								</details>
							{/each}
						</details>
					{/if}
					{#if message.python}
						<details>
							<summary class="cursor-pointer">Python</summary>
							<pre class="overflow-x-auto">{message.python}</pre>
						</details>
					{/if}
					{#if message.role === 'assistant' && (message.python || (typeof message.content === 'string' && pythonBlock(message.content)))}
						<button
							class={button + ' underline'}
							disabled={busy}
							on:click={() =>
								python.open(
									message.python || pythonBlock(message.content),
									(messages[mi - 1]?.files ?? []).map((f) => f.id || f.file?.id || '')
								)}>{$i18n.t('vault.review')}</button
						>
					{/if}
					{#each message.files ?? [] as file}
						{@const entry = files.find((e) => e.id === (file.id ?? file.file?.id))}
						{#if entry && message.python && /\.png$/i.test(entry.label)}
							{#key entry.id}<Plot {entry} {loadFile} />{/key}
						{/if}
						{#if entry}<button
								class="underline text-sm block mb-2"
								on:click={() => run(() => download(entry))}>{entry.label}</button
							>{/if}
					{/each}
					<div
						data-found={focusId === message.id ? 'yes' : undefined}
						class="whitespace-pre-wrap break-words"
					>
						{#if focusId === message.id && typeof message.content === 'string'}
							{#each highlight(message.content, focusQuery) as part}{#if part.hit}<mark
										>{part.text}</mark
									>{:else}{part.text}{/if}{/each}
						{:else}
							{typeof message.content === 'string'
								? message.content
								: JSON.stringify(message.content)}{/if}
					</div>
					{#if message.role === 'assistant'}
						<GuideLinks content={message.content} />
					{/if}
				</div>
			{/each}
		</div>
	</div>
	<div class="w-full max-w-3xl mx-auto px-4 pb-5 space-y-2">
		<div class="flex items-center flex-wrap gap-3 text-sm">
			{#if limits}<Knowledge
					bind:this={knowledge}
					bind:selection
					{session}
					{limits}
					disabled={busy}
				/>{/if}
			<button
				class="underline"
				disabled={busy || !limits}
				on:click={() =>
					python.open(
						'',
						attached.map((f) => f.id)
					)}>Python</button
			>
			<label
				><input type="checkbox" disabled={busy} bind:checked={pythonMode} />
				{$i18n.t('vault.writeCode')}</label
			>
			{#if pythonMode}<p class="text-xs">{$i18n.t('vault.inputNames')}</p>{/if}
			<label
				><input
					type="checkbox"
					checked={web.enabled}
					disabled={busy}
					on:change={(e) => run(() => webSetting(!web.enabled))}
				/>
				{$i18n.t('vault.web')}</label
			>
			{#if web.enabled}<label
					><input type="checkbox" disabled={busy} bind:checked={expand} />
					{$i18n.t('vault.expand')}</label
				>{/if}
			<details class="min-w-0 flex-auto">
				<summary class="cursor-pointer">{$i18n.t('vault.urls')}{webUrls.trim() ? ' ✓' : ''}</summary
				>
				<input
					type="text"
					disabled={busy}
					class="w-full mt-2 bg-transparent p-2 rounded-lg border"
					bind:value={webUrls}
					placeholder={$i18n.t('vault.enterUrls')}
					autocomplete="off"
					spellcheck="false"
				/>
				<p class="text-xs my-1">{$i18n.t('vault.urlPrivacy')}</p>
			</details>
			{#if web.remember}<button
					class="underline"
					disabled={busy}
					on:click={() => run(() => webSetting(true))}>{$i18n.t('vault.askAgain')}</button
				>{/if}
		</div>
		{#if error}<p role="alert" class="text-red-500 text-sm">{error}</p>{/if}
		{#if busy}<p role="status" class="text-sm">
				{$i18n.t('vault.working')}
				{progress}
				{#if progress}<button class={button} on:click={() => task.abort()}
						>{$i18n.t('Cancel')}</button
					>{/if}
			</p>
		{:else if !model}<p class="text-sm">{$i18n.t('vault.noModel')}</p>{/if}
		<div class="rounded-2xl border border-base-200 dark:border-base-700 p-3 shadow-sm">
			{#each attached as entry}
				<button
					class={button}
					disabled={busy}
					on:click={() => (attached = attached.filter((e) => e !== entry))}>{entry.label} ×</button
				>
			{/each}
			<textarea
				class="w-full resize-none p-2 bg-transparent outline-hidden"
				placeholder={$i18n.t('Send a Message')}
				bind:value={draft}
				disabled={busy}
				on:compositionstart={() => (composing = true)}
				on:compositionend={() => (composing = false)}
				on:keydown={(e) => {
					if (!composing && shouldSendChat(e, $settings?.ctrlEnterToSend)) {
						e.preventDefault();
						run(send);
					}
				}}
			></textarea>
			<div class="flex justify-between">
				<label class={button}
					>{$i18n.t('vault.attach')}
					<input
						class="hidden"
						type="file"
						disabled={busy}
						on:change={(event) => {
							const file = event.currentTarget.files?.[0];
							event.currentTarget.value = '';
							if (file) run(() => attach(file));
						}}
					/>
				</label>
				<button
					class="rounded-xl px-4 py-2 bg-base-900 text-base-0 dark:bg-base-50 dark:text-base-900 disabled:opacity-40"
					disabled={busy || !model || !draft.trim()}
					on:click={() => run(send)}>{$i18n.t('Send')}</button
				>
			</div>
		</div>
		<p class="text-xs text-base-500">{$i18n.t('vault.inference')}</p>
	</div>
</main>
