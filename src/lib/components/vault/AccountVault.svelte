<script lang="ts">
	import { getContext, onMount } from 'svelte';
	import { user, showSettings } from '$lib/stores';
	import { getLogoutRedirectUrl, userSignOut } from '$lib/apis/auths';
	import { prepareKeys, unlock, type Unlock } from '$lib/encryption/vault';
	import { migrate, vaultRequest, type VaultStatus } from '$lib/apis/vault';
	import VaultChat from './VaultChat.svelte';

	export let owner: string;
	const i18n: any = getContext('i18n');
	let status: VaultStatus;
	let session: Unlock | undefined;
	let prepared: Awaited<ReturnType<typeof prepareKeys>> | undefined;
	let mode: 'unlock' | 'setup' | 'rotate' | 'recover' | 'migrate' | 'chat' = 'unlock';
	let secret = '';
	let password = '';
	let confirmPassword = '';
	let backedUp = false;
	let busy = false;
	let error = '';
	let progress = '';
	const input =
		'w-full rounded-xl border border-base-200 dark:border-base-700 bg-transparent p-3 text-sm';
	const primary =
		'w-full rounded-xl bg-base-900 dark:bg-base-50 text-base-0 dark:text-base-950 text-sm font-medium py-3 disabled:opacity-50';

	function reset() {
		secret = password = confirmPassword = error = '';
		prepared = undefined;
		backedUp = false;
	}

	async function signOut() {
		session = undefined;
		reset();
		const res = await userSignOut().catch(() => null);
		localStorage.removeItem('token');
		location.href = getLogoutRedirectUrl(res?.redirect_url);
	}

	onMount(() => {
		if (!window.isSecureContext || !crypto.subtle) {
			error = $i18n.t('vault.https');
			return;
		}
		vaultRequest<VaultStatus>('status')
			.then((value) => {
				status = value;
				mode = value.version ? 'unlock' : 'setup';
			})
			.catch((e) => (error = e.message));
	});

	function enter() {
		reset();
		mode = status.migrating ? 'migrate' : 'chat';
	}

	async function submit() {
		if (busy) return;
		error = '';
		busy = true;
		try {
			if (mode === 'migrate') {
				await migrate(session!, (done, total) => (progress = done + ' / ' + total));
				status.migrating = false;
				enter();
			} else if (mode === 'unlock') {
				session = await unlock(owner, status.envelope!, secret);
				enter();
			} else if (!prepared) {
				if (password !== confirmPassword) throw new Error($i18n.t('vault.mismatch'));
				const previous = status.envelope
					? { envelope: status.envelope, secret, recovery: mode === 'recover' }
					: undefined;
				prepared = await prepareKeys(owner, password, previous);
				secret = password = confirmPassword = '';
			} else if (backedUp) {
				await vaultRequest('key', 'PUT', {
					owner,
					version: status.version,
					envelope: prepared.envelope,
					proof: prepared.session.proof
				});
				session = prepared.session;
				status = await vaultRequest<VaultStatus>('status');
				if ($user) $user.encrypted_storage = true;
				history.replaceState(history.state, '', '/');
				enter();
			}
		} catch (e) {
			error =
				e instanceof DOMException
					? $i18n.t('vault.invalid')
					: e instanceof Error
						? e.message
						: $i18n.t('vault.failed');
		} finally {
			busy = false;
		}
	}
</script>

<svelte:window
	on:storage={(event) => {
		if (event.key === 'token') location.reload();
	}}
/>

{#if mode === 'chat' && session}
	<VaultChat
		{session}
		on:rotate={() => {
			reset();
			mode = 'rotate';
		}}
		on:lock={() => location.reload()}
		on:signout={signOut}
		on:settings={() => showSettings.set(true)}
	/>
{:else}
	<div class="w-full flex flex-col overflow-y-auto p-6">
		<div class="flex items-center justify-end gap-3 text-sm">
			<span>{$user?.name}</span>
			<button on:click={signOut} disabled={busy}>{$i18n.t('Sign Out')}</button>
		</div>
		<form class="mx-auto my-auto max-w-md w-full space-y-4 py-8" on:submit|preventDefault={submit}>
			<h1 class="text-xl font-semibold">{$i18n.t('vault.' + mode)}</h1>
			{#if status}
				{#if prepared}
					<p class="text-sm">{$i18n.t('vault.backup')}</p>
					<code
						data-testid="recovery-key"
						class="block select-all break-all rounded-xl bg-base-100 p-4 dark:bg-base-800"
						>{prepared.recovery}</code
					>
					<label class="flex gap-2 items-center text-sm">
						<input type="checkbox" required bind:checked={backedUp} />
						{$i18n.t('vault.saved')}
					</label>
				{:else if mode === 'migrate'}
					<p class="text-sm">{$i18n.t('vault.resume')}</p>
					<p aria-live="polite">{progress}</p>
				{:else}
					{#if mode === 'setup'}
						<p class="text-sm">{$i18n.t('vault.scope')}</p>
						<p class="text-sm">{$i18n.t('vault.limits')}</p>
					{:else}
						<label class="block text-sm">
							{mode === 'recover' ? $i18n.t('vault.recovery') : $i18n.t('vault.passphrase')}
							<input
								class={input}
								type="password"
								required
								autocomplete="off"
								bind:value={secret}
							/>
						</label>
					{/if}
					{#if mode !== 'unlock'}
						<label class="block text-sm"
							>{$i18n.t('vault.new')}
							<input
								class={input}
								type="password"
								required
								aria-describedby="vault-passphrase-hint"
								autocomplete="new-password"
								bind:value={password}
							/>
						</label>
						<p id="vault-passphrase-hint" class="text-sm text-base-600 dark:text-base-300">
							{$i18n.t('vault.passphraseHint')}
						</p>
						<label class="block text-sm"
							>{$i18n.t('vault.repeat')}
							<input
								class={input}
								type="password"
								required
								autocomplete="new-password"
								bind:value={confirmPassword}
							/>
						</label>
					{/if}
				{/if}
				<button class={primary} disabled={busy || (!!prepared && !backedUp)} type="submit">
					{busy ? $i18n.t('vault.working') : prepared ? $i18n.t('Save') : $i18n.t('Continue')}
				</button>
				{#if mode === 'unlock'}
					<button
						type="button"
						class="text-sm underline"
						disabled={busy}
						on:click={() => {
							reset();
							mode = 'recover';
						}}
					>
						{$i18n.t('vault.recover')}
					</button>
				{:else if mode === 'rotate' || mode === 'recover' || (mode === 'setup' && !status.required)}
					<button
						type="button"
						class="text-sm"
						disabled={busy}
						on:click={() => {
							reset();
							if (mode === 'setup') location.assign('/');
							else mode = session ? 'chat' : 'unlock';
						}}>{$i18n.t('Cancel')}</button
					>
				{/if}
			{/if}
			{#if error}<p role="alert" class="text-sm text-red-600 dark:text-red-400">{error}</p>{/if}
		</form>
	</div>
{/if}
