<script lang="ts">
	import { getContext, onDestroy } from 'svelte';
	import { cached } from '$lib/encryption/cache';
	import { match, indexChat, highlight, type SearchRow } from '$lib/encryption/search';
	import type { Unlock } from '$lib/encryption/vault';
	import { readRecord, type Entry } from '$lib/apis/vault';
	export let session: Unlock;
	export let chats: Entry[];
	export let seconds: number;
	export let jump: (entry: Entry, id: string, query: string) => void;
	export let disabled: boolean;
	const i18n: any = getContext('i18n');
	let filter = { query: '', title: true, user: true, assistant: true, from: '', until: '' };
	let results: (SearchRow & { entry: Entry })[] = [];
	let controller: AbortController | undefined;
	let info = '';
	let active = false;
	let used = '';
	let shown = 50;
	$: revisions = new Map(chats.map((chat) => [chat.id, chat.revision]));
	$: visible = results.filter(({ entry }) => revisions.get(entry.id) === entry.revision);
	onDestroy(() => controller?.abort());
	function close() {
		controller?.abort();
		active = false;
		info = '';
		results = [];
		shown = 50;
	}
	async function search() {
		close();
		const op = new AbortController();
		controller = op;
		active = true;
		// Background replies can reorder the sidebar while the workers are running.
		const snapshot = chats;
		const filters = { ...filter };
		used = filters.query;
		const timer = setTimeout(() => op.abort('timeout'), seconds * 1000);
		let cursor = 0,
			done = 0;
		const work = async () => {
			while (cursor < snapshot.length) {
				const entry = snapshot[cursor++];
				if (revisions.get(entry.id) !== entry.revision) {
					info = ++done + ' / ' + snapshot.length;
					continue;
				}
				const rows =
					filters.user || filters.assistant
						? await cached(
								session,
								entry,
								async () => {
									const copy = await readRecord(session, entry, op.signal);
									if (copy.revision !== entry.revision) throw new Error();
									return indexChat(copy.value);
								},
								op.signal
							)
						: [];
				op.signal.throwIfAborted();
				const found = match(
					[{ role: 'title', id: '', time: entry.updated_at ?? 0, text: entry.label }, ...rows],
					filters
				);
				if (found.length) results = [...results, ...found.map((r) => ({ ...r, entry }))];
				info = ++done + ' / ' + snapshot.length;
			}
		};
		try {
			await Promise.all(Array.from({ length: 4 }, work));
		} catch {
			if (controller === op && active)
				info = $i18n.t(op.signal.reason === 'timeout' ? 'vault.timeout' : 'vault.failed');
			op.abort();
		} finally {
			clearTimeout(timer);
			if (controller === op) controller = undefined;
		}
	}
</script>

<details
	class="text-sm overflow-auto max-h-[55vh] shrink-0"
	on:toggle={(e) => {
		if (!e.currentTarget.open) close();
	}}
>
	<summary class="px-4 py-1.5 cursor-pointer hover:bg-base-100 dark:hover:bg-base-850 rounded-xl"
		>{$i18n.t('vault.fullSearch')}</summary
	>
	<form class="space-y-2 p-2" on:submit|preventDefault={search}>
		<input
			class="w-full p-2 rounded-lg bg-transparent border"
			placeholder={$i18n.t('vault.keywords')}
			required
			maxlength="256"
			autocomplete="off"
			spellcheck={false}
			bind:value={filter.query}
		/>
		<div class="flex gap-2 flex-wrap">
			<label><input type="checkbox" bind:checked={filter.title} /> {$i18n.t('vault.subject')}</label
			>
			<label
				><input type="checkbox" bind:checked={filter.user} /> {$i18n.t('vault.questions')}</label
			>
			<label
				><input type="checkbox" bind:checked={filter.assistant} /> {$i18n.t('vault.answers')}</label
			>
		</div>
		<label class="flex justify-between"
			>{$i18n.t('vault.from')}
			<input class="bg-transparent" type="date" bind:value={filter.from} /></label
		>
		<label class="flex justify-between"
			>{$i18n.t('vault.until')}
			<input class="bg-transparent" type="date" bind:value={filter.until} /></label
		>
		<button
			class="underline"
			disabled={!!controller || disabled || !filter.query.trim()}
			type="submit">{$i18n.t('Search')}</button
		>
		{#if active}<button type="button" class="ml-3" on:click={close}>{$i18n.t('Cancel')}</button>
			<p role="status">{info} · {$i18n.t('vault.hits')} {visible.length}</p>{/if}
	</form>
	{#each visible.slice(0, shown) as row}
		<button
			class="block text-left w-full p-2 break-words rounded-lg hover:bg-base-200 dark:hover:bg-base-800"
			{disabled}
			on:click={(e) => {
				close();
				e.currentTarget.closest('details')?.removeAttribute('open');
				jump(row.entry, row.id, used);
			}}
		>
			<strong class="block truncate">{row.entry.label}</strong>
			{#each highlight(row.text, used) as part}{#if part.hit}<mark>{part.text}</mark
					>{:else}{part.text}{/if}{/each}
		</button>
	{/each}
	{#if visible.length > shown}<button class="underline" on:click={() => (shown += 50)}
			>{$i18n.t('Show more')}</button
		>{/if}
</details>
