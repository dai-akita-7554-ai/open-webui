<script lang="ts">
	import { onMount } from 'svelte';
	import { captureSession } from '$lib/stores/session';
	import type { WritingContext } from '$lib/writing/inference';
	import { analyzeStyle } from '$lib/writing/inference';
	import { loadProfiles, saveProfiles } from '$lib/writing/storage';
	import type { StyleProfile } from '$lib/writing/styles';
	import WritingStyle from './WritingStyle.svelte';

	export let context: WritingContext;
	export let selected: string;
	export let disabled: boolean;
	export let choose: (id: string) => void;
	let profiles: StyleProfile[] = [];
	let revision = 0;
	let loading = true;
	let error = '';
	let disposed = false;
	const sameSession = captureSession();

	onMount(() => {
		void reload();
		return () => {
			disposed = true;
		};
	});

	async function reload() {
		loading = true;
		try {
			const result = await loadProfiles(context.session);
			if (disposed || !sameSession() || result.owner !== context.owner) throw Error();
			({ profiles, revision } = result);
			error = '';
		} catch {
			error = '文体を読み込めませんでした。';
		} finally {
			loading = false;
		}
	}

	async function save(next: StyleProfile[], id: string) {
		if (disposed || !sameSession()) throw Error('ログインし直してください。');
		revision = await saveProfiles(next, revision, context.owner, context.session);
		if (disposed || !sameSession()) return;
		profiles = next;
		choose(id);
	}
</script>

<WritingStyle
	{profiles}
	{selected}
	disabled={disabled || loading}
	encrypted={!!context.session}
	{error}
	{reload}
	{choose}
	{save}
	analyze={(samples, signal) => analyzeStyle(context, samples, signal)}
/>
