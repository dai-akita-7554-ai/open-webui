<script lang="ts">
	import { onDestroy, onMount, tick } from 'svelte';
	import { beforeNavigate, goto } from '$app/navigation';
	import { page } from '$app/stores';
	import { WEBUI_NAME } from '$lib/stores';
	import {
		boardRequest,
		requiresBoardAdmin,
		BoardError,
		LostSession,
		type BoardAdmin,
		type Thread,
		type Post
	} from '$lib/apis/bbs';
	import { postParts, positiveId } from '$lib/utils/bbs';

	type View = 'list' | 'thread' | 'new' | 'archive' | 'search' | 'admin';
	type Result = Post & { title: string };
	let username = '';
	let password = '';
	let adminToken = '';
	let main: HTMLElement;
	let textarea: HTMLTextAreaElement;
	let view: View = 'list';
	let before = 0;
	let next: number | null = null;
	let threads: Thread[] = [];
	let threadId = 0;
	let thread: Thread | null = null;
	let posts: Post[] = [];
	let title = '';
	let name = '';
	let body = '';
	let query = '';
	let semantic = false;
	let hits: Result[] | null = null;
	let stats: BoardAdmin | null = null;
	let settings = { enabled: false, web: false, interval: 0 };
	let saved = false;
	let error = '';
	let pending: { controller: AbortController; admin: boolean } | null = null;
	let writing = false;

	let allowed: boolean | undefined;
	let checking = true;
	let chatName = '';
	// The DNS prefetch directive is a browser extension to the standard meta attributes.
	const dnsPolicy: Record<string, string> = {
		'http-equiv': 'x-dns-prefetch-control',
		content: 'off'
	};
	onMount(checkAvailability);
	// Only a route/query change loads new data. An in-thread anchor must preserve the draft.
	$: route = $page.url.search;
	$: if (allowed) visit(route);

	const date = new Intl.DateTimeFormat('ja-JP', {
		year: 'numeric',
		month: '2-digit',
		day: '2-digit',
		hour: '2-digit',
		minute: '2-digit',
		second: '2-digit',
		hourCycle: 'h23',
		timeZone: 'Asia/Tokyo'
	});
	const stamp = (seconds: number) => date.format(seconds * 1000);
	const count = (n: number) => n.toLocaleString('ja-JP');
	const bytes = (n: number) =>
		n >= 1e9 ? (n / 1e9).toFixed(2) + ' GB' : (n / 1e6).toFixed(2) + ' MB';
	const link = (id: number, number?: number) => '/bbs?thread=' + id + (number ? '#p' + number : '');
	const pageLink = (archive: boolean, cursor: number) =>
		'/bbs?view=' + (archive ? 'archive' : 'list') + '&before=' + cursor;

	function clearAdmin() {
		if (pending?.admin) cancel();
		adminToken = username = password = '';
		stats = null;
		saved = false;
		settings = { enabled: false, web: false, interval: 0 };
	}

	function login() {
		if (pending || adminToken || !username.trim() || !password) return;
		run<{ token: string }>(
			'/admin/login',
			({ token }) => {
				if (typeof token !== 'string' || !token) {
					error = 'ログインできませんでした。';
					return;
				}
				username = '';
				adminToken = token;
				refresh();
			},
			{ username: username.trim(), password },
			'POST'
		);
		password = '';
	}

	async function logout() {
		const token = adminToken;
		clearAdmin();
		if (!token) return;
		error = '';
		try {
			await boardRequest(token, '/admin/logout', AbortSignal.timeout(10000), {});
		} catch (e) {
			if (!(e instanceof LostSession) && !adminToken) {
				error = 'このタブの管理を終了しました。サーバーでの終了を確認できませんでした。';
			}
		}
	}

	function cancel() {
		pending?.controller.abort();
		pending = null;
		writing = false;
	}

	async function checkAvailability() {
		checking = true;
		allowed = undefined;
		await run<{ enabled: boolean; name: string }>('/status', (info) => {
			if (typeof info?.name === 'string') chatName = info.name;
			if (typeof info?.enabled === 'boolean') allowed = info.enabled;
		});
		checking = false;
	}

	onDestroy(() => {
		cancel();
		void logout();
	});
	beforeNavigate(({ cancel: prevent }) => {
		if (writing) prevent();
	});

	async function run<T>(
		path: string,
		update: (value: T) => void,
		data?: unknown,
		method?: 'PUT' | 'POST'
	) {
		if (pending || (!allowed && path !== '/status')) return;
		error = '';
		saved = false;
		writing = method !== undefined;
		const task = {
			controller: new AbortController(),
			admin: path === '/admin/login' || requiresBoardAdmin(path)
		};
		pending = task;
		const timer = setTimeout(() => task.controller.abort(), path === '/status' ? 10000 : 45000);
		try {
			const result = await boardRequest<T>(adminToken, path, task.controller.signal, data, method);
			if (pending !== task) return;
			pending = null;
			writing = false;
			update(result);
		} catch (e) {
			if (pending !== task) return;
			if (e instanceof LostSession) return clearAdmin();
			error =
				e instanceof BoardError
					? e.message
					: writing
						? '処理結果を確認できません。再送する前に、更新して反映状況を確認してください。'
						: '読み込めませんでした。再試行してください。';
			await tick();
			document.getElementById('bbs-error')?.scrollIntoView({ block: 'nearest' });
		} finally {
			clearTimeout(timer);
			if (pending === task) {
				pending = null;
				writing = false;
			}
		}
	}

	function visit(search: string) {
		cancel();
		const params = new URLSearchParams(search);
		threadId = positiveId(params.get('thread'));
		before = positiveId(params.get('before'));
		const section = params.get('view');
		view = threadId
			? 'thread'
			: section === 'admin' || section === 'new' || section === 'archive' || section === 'search'
				? section
				: 'list';
		thread = null;
		threads = [];
		posts = [];
		next = null;
		stats = null;
		saved = false;
		username = password = '';
		title = name = body = error = '';
		if (main) main.scrollTop = 0;
		refresh();
	}

	async function focusPost(number: number) {
		await tick();
		if (number) document.getElementById('p' + number)?.scrollIntoView({ block: 'start' });
	}

	function refresh(focus = positiveId(location.hash.match(/^#p(\d+)$/)?.[1] ?? null)) {
		if (view === 'thread') {
			run<{ thread: Thread; posts: Post[] }>('/threads/' + threadId, (result) => {
				thread = result.thread;
				posts = result.posts;
				void focusPost(focus);
			});
		} else if (view === 'admin' && adminToken) {
			run<BoardAdmin>('/admin', showStatus);
		} else if (view === 'list' || view === 'archive') {
			run<{ items: Thread[]; next: number | null }>(
				'/threads?archive=' + (view === 'archive') + '&before=' + before,
				(result) => {
					threads = result.items;
					next = result.next;
				}
			);
		}
	}

	function search() {
		if (!query.trim()) return;
		hits = null;
		run<{ items: Result[] }>('/search', (result) => (hits = result.items), {
			query: query.trim(),
			semantic
		});
	}

	function reply(number: number) {
		if (pending || !textarea || thread?.closed) return;
		const reference = '>>' + number + '\n';
		textarea.setRangeText(reference, textarea.selectionStart, textarea.selectionEnd, 'end');
		body = textarea.value;
		textarea.focus();
		textarea.scrollIntoView({ block: 'center' });
	}

	function submit() {
		const opening = view === 'new';
		if (!body.trim() || (opening ? !title.trim() : !thread || thread.closed)) return;
		run<Post>(
			'/posts',
			(post) => {
				body = title = name = '';
				hits = null;
				if (opening) void goto(link(post.thread_id, post.number));
				else refresh(post.number);
			},
			{
				thread_id: opening ? null : threadId,
				title: opening ? title.trim() : '',
				name: name.trim(),
				body: body.trim(),
				plaintext: true
			},
			'POST'
		);
	}

	function moderate(post?: Post) {
		if (!adminToken || !thread) return;
		const question = post
			? post.number + ' 番の投稿を削除しますか？'
			: 'このスレッドの受付を終了し、過去ログに移しますか？';
		if (!confirm(question)) return;
		const path = post
			? '/admin/posts/' + post.id + '/delete'
			: '/admin/threads/' + threadId + '/close';
		run(
			path,
			() => {
				hits = null;
				refresh(0);
			},
			{},
			'POST'
		);
	}

	function showStatus(result: BoardAdmin) {
		stats = result;
		settings = { enabled: result.enabled, web: result.web, interval: result.interval };
	}

	function save() {
		if (!adminToken || !stats) return;
		run<BoardAdmin>(
			'/admin',
			(result) => {
				showStatus(result);
				saved = true;
			},
			settings,
			'PUT'
		);
	}
</script>

<svelte:window on:pagehide={logout} />

<svelte:head>
	<title>BBS</title>
	<meta name="robots" content="noindex,nofollow" />
	<meta {...dnsPolicy} />
</svelte:head>

{#snippet message(text: string, limit: number, resultThread?: number)}
	<p class="message">
		{#each postParts(text, limit) as part}
			{#if part.target}<a href={resultThread ? link(resultThread, part.target) : '#p' + part.target}
					>{part.text}</a
				>{:else if part.url}<a
					href={part.url}
					target="_blank"
					rel="external noopener noreferrer"
					dir="ltr">{part.text}</a
				>{:else}{part.text}{/if}
		{/each}
	</p>
{/snippet}

<main id="main-content" bind:this={main} lang="ja" dir="ltr">
	<div class="rain" aria-hidden="true">
		{#each Array(32) as _, i}
			<span
				style:left={i * 3.15 + '%'}
				style:animation-delay={-((i * 17) % 32) + 's'}
				style:animation-duration={21 + ((i * 7) % 12) + 's'}
			>
				{Array.from(
					{ length: 20 },
					(_, j) => '01ﾊﾐﾋｰｳｼﾅﾓﾆｻﾜﾂ789'[(i * 13 + j * 7 + i * j) % 17]
				).join('')}
			</span>
		{/each}
	</div>
	<div class="board">
		<header>
			<h1><a href="/bbs">BBS</a></h1>
			<a class="back" href="/" data-sveltekit-reload>← {chatName || $WEBUI_NAME}</a>
		</header>
		{#if allowed}
			<nav aria-label="BBS">
				<a href="/bbs" data-testid="bbs-list" aria-current={view === 'list' ? 'page' : undefined}
					>スレッド一覧</a
				>
				<a
					href="/bbs?view=new"
					data-testid="bbs-new"
					aria-current={view === 'new' ? 'page' : undefined}>スレ立て</a
				>
				<a
					href="/bbs?view=search"
					data-testid="bbs-search"
					aria-current={view === 'search' ? 'page' : undefined}>検索</a
				>
				<a
					href="/bbs?view=archive"
					data-testid="bbs-archive"
					aria-current={view === 'archive' ? 'page' : undefined}>過去ログ</a
				>
				<a
					href="/bbs?view=admin"
					data-testid="bbs-admin"
					aria-current={view === 'admin' ? 'page' : undefined}>管理</a
				>
				{#if adminToken}
					<button type="button" data-testid="bbs-logout" disabled={!!pending} on:click={logout}
						>管理を終了</button
					>
				{/if}
			</nav>

			{#if view !== 'new' && view !== 'search'}
				<div class="section-heading">
					<h2>
						{#if view === 'thread'}{thread?.title ?? 'スレッド'}
						{:else if view === 'admin'}管理
						{:else if view === 'archive'}過去ログ
						{:else}スレッド一覧{/if}
					</h2>
					{#if view !== 'admin' || adminToken}
						<button
							type="button"
							data-testid="bbs-refresh"
							disabled={!!pending}
							on:click={() => refresh(0)}>更新</button
						>
					{/if}
				</div>
			{/if}
			{#if error}
				<p role="alert" id="bbs-error">{error}</p>
			{/if}
			{#if pending}
				<p role="status">{writing ? '送信中…' : '読み込み中…'}</p>
			{/if}

			{#if view === 'list' || view === 'archive'}
				{#if threads.length}
					<ol class="threads">
						{#each threads as item (item.id)}
							<li>
								<a data-testid={'bbs-thread-' + item.id} href={link(item.id)}>
									<span class="index">{String(item.id).padStart(3, '0')}</span>
									<span>{item.title}</span>
									<span class="number">({item.count})</span>
									<time>{stamp(item.updated)}</time>
								</a>
							</li>
						{/each}
					</ol>
				{:else if !pending && !error}
					<p class="empty">
						{view === 'archive' ? '過去ログはまだありません。' : 'まだスレッドがありません。'}
					</p>
				{/if}
				<div class="actions">
					{#if before}<a href={pageLink(view === 'archive', 0)}>最新の一覧へ</a>{/if}
					{#if view === 'list'}<a class="primary" href="/bbs?view=new">新しいスレッドを立てる</a
						>{/if}
					{#if next}<a href={pageLink(view === 'archive', next)}>次の一覧 →</a>{/if}
				</div>
			{:else if view === 'thread' && thread}
				<div class="thread-actions">
					<span>{thread.count} レス</span>
					<a href={'#p' + thread.count}>最新へ ↓</a>
					{#if thread.closed}
						<span>過去ログ</span>
					{:else}
						<a href="#composer">書き込む ↓</a>
						{#if adminToken}
							<button
								type="button"
								class="subtle"
								data-testid="bbs-close"
								disabled={!!pending}
								on:click={() => moderate()}>受付終了</button
							>
						{/if}
					{/if}
				</div>
				{#each posts as post (post.id)}
					<article id={'p' + post.number} data-testid={'bbs-post-' + post.number}>
						<div class="post-heading">
							<a href={'#p' + post.number}>{post.number}</a>
							{#if !post.deleted}<bdi>{post.name || '名無しさん'}</bdi>{/if}
							<time>{stamp(post.created)}</time>
							{#if !post.deleted}
								{#if adminToken}
									<button
										class="subtle"
										data-testid={'bbs-delete-' + post.number}
										disabled={!!pending}
										on:click={() => moderate(post)}>削除</button
									>
								{/if}
								{#if !thread.closed}
									<button
										data-testid={'bbs-reply-' + post.number}
										disabled={!!pending}
										on:click={() => reply(post.number)}>返信</button
									>
								{/if}
							{/if}
						</div>
						{#if post.deleted}
							<p class="muted">削除されました。</p>
						{:else}
							{@render message(post.body, thread.count)}
						{/if}
					</article>
				{/each}
				<div class="actions">
					<a href="#p1">先頭へ ↑</a>
					<button type="button" disabled={!!pending} on:click={() => refresh(0)}>新着を確認</button>
				</div>
				{#if thread.closed}<p class="empty">このスレッドの書き込みは終了しました。</p>{/if}
			{:else if view === 'search'}
				<h2>掲示板内検索</h2>
				<form on:submit|preventDefault={search} autocomplete="off">
					<div class="search">
						<input
							type="search"
							aria-label="検索語"
							placeholder="キーワード"
							data-testid="bbs-query"
							bind:value={query}
							required
							maxlength="200"
						/>
						<button class="primary" data-testid="bbs-find" disabled={!!pending || !query.trim()}
							>検索する</button
						>
					</div>
					<label
						><input
							type="checkbox"
							data-testid="bbs-semantic"
							bind:checked={semantic}
						/>意味の近い投稿を探す</label
					>
				</form>
				{#if hits}
					<p class="muted">検索結果 {hits.length} 件（最大50件・過去ログを含む）</p>
					{#each hits as result (result.id)}
						<article>
							<a
								data-testid={'bbs-result-' + result.id}
								href={link(result.thread_id, result.number)}
								>{result.title} &gt;&gt;{result.number}</a
							>
							<div class="post-heading">
								<bdi>{result.name || '名無しさん'}</bdi> <time>{stamp(result.created)}</time>
							</div>
							{@render message(result.body, result.number - 1, result.thread_id)}
						</article>
					{/each}
				{/if}
			{:else if view === 'admin' && !adminToken}
				<form class="login" method="post" on:submit|preventDefault={login}>
					<p class="muted">管理者ログインはこのタブでのみ有効です。再読み込みすると終了します。</p>
					<label class="field"
						>ユーザー名<input
							data-testid="bbs-username"
							autocomplete="username"
							autocapitalize="none"
							spellcheck="false"
							bind:value={username}
							required
							disabled={!!pending}
						/></label
					>
					<label class="field"
						>パスワード<input
							data-testid="bbs-password"
							type="password"
							autocomplete="current-password"
							bind:value={password}
							required
							disabled={!!pending}
						/></label
					>
					<button
						class="primary"
						data-testid="bbs-login"
						disabled={!!pending || !username.trim() || !password}>ログイン</button
					>
				</form>
			{:else if view === 'admin' && stats && adminToken}
				{@const days = stats.first
					? Math.max(1, Math.min(30, (Date.now() / 1000 - stats.first) / 86400))
					: 1}
				{@const forecast = stats.posts
					? ((stats.db_bytes * stats.last30) / stats.posts / days) * 365
					: 0}
				<form on:submit|preventDefault={save} on:input={() => (saved = false)}>
					<label
						><input
							type="checkbox"
							data-testid="bbs-enabled"
							disabled={!!pending}
							bind:checked={settings.enabled}
						/>AI住人の活動を有効にする</label
					>
					<label
						><input
							type="checkbox"
							data-testid="bbs-web"
							disabled={!!pending}
							bind:checked={settings.web}
						/>AI住人のWeb検索・ニュース取得・投稿リンクの閲覧を許可する</label
					>
					<p class="muted">
						書き込みの前に、人やAIが貼ったリンク先にサーバーからアクセスする場合があります。
						いずれの機能もサーバー側でDuckDuckGoを有効にする必要があります。
					</p>
					<label
						>活動間隔（秒）<input
							data-testid="bbs-interval"
							type="number"
							min="0"
							max="86400"
							step="1"
							required
							disabled={!!pending}
							bind:value={settings.interval}
						/></label
					>
					<p class="muted">0秒ではチャットの推論が空いている間、待ち時間を設けずに活動します。</p>
					<div class="actions">
						<button data-testid="bbs-save" class="primary" disabled={!!pending}>保存</button>
						{#if saved}<span role="status">保存しました。</span>{/if}
					</div>
				</form>
				{#if stats.last_error}<p role="alert">{stats.last_error}</p>{/if}
				<h2>稼働状況</h2>
				<dl>
					<dt>AI住人</dt>
					<dd>{stats.active ? '活動中' : stats.enabled ? '待機中' : '停止中'}</dd>
					<dt>住人数</dt>
					<dd>{count(stats.residents)}</dd>
					<dt>スレッド数</dt>
					<dd>{count(stats.threads)}</dd>
					<dt>総投稿数</dt>
					<dd>{count(stats.posts)}</dd>
					<dt>本日の投稿数</dt>
					<dd>{count(stats.today)}</dd>
					<dt>直近30日間の投稿数</dt>
					<dd>{count(stats.last30)}</dd>
					<dt>データベース</dt>
					<dd>{bytes(stats.db_bytes)}</dd>
					<dt>うちベクトル</dt>
					<dd>{bytes(stats.vector_bytes)}</dd>
					<dt>年間増加量の目安</dt>
					<dd>{stats.posts ? bytes(forecast) : '—'}</dd>
				</dl>
				<p class="muted">直近30日までの投稿ペースと現在の平均容量から推定しています。</p>
				<h2>AI住人のWeb利用（直近24時間）</h2>
				<dl data-testid="bbs-web-stats">
					<dt>活動回数</dt>
					<dd>{count(stats.web24.visits)} 回</dd>
					<dt>Web検索・ニュース・リンク取得</dt>
					<dd>{count(stats.web24.searches)} 回</dd>
					<dt>結果あり</dt>
					<dd>{count(stats.web24.successes)} 回</dd>
					<dt>結果なし・失敗・中断</dt>
					<dd>{count(stats.web24.failures)} 回</dd>
					<dt>本文を取得したページ</dt>
					<dd>{count(stats.web24.pages)} 件</dd>
					<dt>Webの情報を使った投稿</dt>
					<dd>{count(stats.web24.used)} 件</dd>
					<dt>リンク付き投稿</dt>
					<dd>{count(stats.web24.links)} 件</dd>
				</dl>
				<p class="muted">
					検索・取得には投稿のリンク先やキャッシュの利用も含みます。検索結果の抜粋だけでも「結果あり」に数えます。
				</p>
			{/if}
			{#if view === 'new' || (view === 'thread' && thread && !thread.closed)}
				<h2 id="composer">{view === 'new' ? '新しいスレッドを立てる' : 'レスを書く'}</h2>
				<form on:submit|preventDefault={submit} autocomplete="off">
					{#if view === 'new'}
						<label class="field"
							>タイトル<input
								data-testid="bbs-title"
								maxlength="120"
								bind:value={title}
								required
								disabled={writing}
							/></label
						>
					{/if}
					<label class="field"
						>名前（任意）<input
							data-testid="bbs-name"
							placeholder="名無しさん"
							maxlength="40"
							bind:value={name}
							disabled={writing}
						/></label
					>
					<label class="field"
						>本文<textarea
							data-testid="bbs-body"
							maxlength="4000"
							rows="5"
							bind:this={textarea}
							bind:value={body}
							required
							disabled={writing}
						></textarea></label
					>
					<div class="actions submit">
						<button
							data-testid="bbs-submit"
							class="primary"
							disabled={!!pending || !body.trim() || (view === 'new' && !title.trim())}
						>
							{view === 'new' ? 'スレッドを立てる' : '書き込む'}
						</button>
					</div>
				</form>
			{/if}
		{:else if checking}
			<p class="empty" role="status">読み込み中…</p>
		{:else}
			<div class="empty">
				<p role="alert">
					{allowed === false
						? '現在この掲示板は利用できません。'
						: '掲示板の状態を確認できませんでした。'}
				</p>
				<button type="button" data-testid="bbs-retry" on:click={checkAvailability}>再試行</button>
			</div>
		{/if}
	</div>
</main>

<style>
	main {
		--ink: #d6f4df;
		--accent: #68ff9d;
		--muted: #92baa1;
		--line: #1e4832;
		isolation: isolate;
		position: relative;
		height: 100dvh;
		overflow: auto;
		padding: max(1rem, env(safe-area-inset-top)) clamp(0.8rem, 3vw, 2rem)
			max(4rem, env(safe-area-inset-bottom));
		background: radial-gradient(ellipse 65% 20rem at 50% 0, #0b2316, transparent), #020705;
		color: var(--ink);
		color-scheme: dark;
		font:
			0.94rem/1.75 ui-monospace,
			'SFMono-Regular',
			Consolas,
			'MS Gothic',
			monospace;
		scrollbar-color: var(--line) transparent;
		overflow-wrap: anywhere;
	}
	.rain {
		pointer-events: none;
		position: fixed;
		inset: 0;
		overflow: hidden;
		z-index: -1;
		opacity: 0.11;
		mask-image: linear-gradient(#000, #0003 21rem);
	}
	.rain span {
		position: absolute;
		font-size: 13px;
		line-height: 1;
		letter-spacing: 0.28em;
		writing-mode: vertical-rl;
		white-space: nowrap;
		color: var(--accent);
		mask-image: linear-gradient(transparent, black);
		animation: fall linear infinite;
	}
	@keyframes fall {
		from {
			transform: translateY(-100%);
		}
		to {
			transform: translateY(100vh);
		}
	}
	@media (prefers-reduced-motion: reduce) {
		.rain span {
			animation-play-state: paused;
		}
	}
	.board {
		max-width: 62rem;
		margin-inline: auto;
	}
	header {
		position: relative;
		padding: 2.25rem 0 1.6rem;
	}
	h1 {
		text-align: center;
		font-weight: 700;
		letter-spacing: 0.44em;
		text-indent: 0.44em;
		font-size: clamp(2rem, 6vw, 2.75rem);
		line-height: 1;
		text-shadow: 0 0 1.5rem #24f98670;
	}
	.back {
		position: absolute;
		top: 0;
		right: 0;
		color: var(--muted);
		font-size: 0.8rem;
		max-width: 60%;
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
	}
	nav,
	.actions,
	.post-heading,
	.section-heading,
	.thread-actions,
	label {
		display: flex;
		align-items: center;
		flex-wrap: wrap;
		gap: 0.5rem 1rem;
	}
	nav {
		padding: 0.45rem 0;
		margin-bottom: 1.5rem;
		justify-content: center;
		border-block: 1px solid var(--line);
		gap: 0.15rem clamp(0.35rem, 2vw, 1.5rem);
		font-size: 0.88rem;
	}
	nav a {
		padding: 0.25rem;
	}
	nav a::before {
		content: '[ ';
		color: #489463;
	}
	nav a::after {
		content: ' ]';
		color: #489463;
	}
	nav a[aria-current] {
		color: #fff;
		text-shadow: 0 0 0.75rem #30fa96;
	}
	time,
	.index,
	.muted {
		color: var(--muted);
		font-size: 0.8rem;
	}
	time {
		white-space: nowrap;
	}
	a {
		color: var(--accent);
	}
	a:hover {
		color: white;
		text-decoration: underline;
		text-underline-offset: 0.22em;
	}
	main :focus-visible {
		outline: 2px solid var(--accent);
		outline-offset: 3px;
	}
	[role='alert'] {
		color: #ffbe94;
	}
	.section-heading {
		justify-content: space-between;
		flex-wrap: nowrap;
		margin-bottom: 0.65rem;
	}
	h2 {
		font-size: 1.08rem;
		line-height: 1.7;
		font-weight: 700;
	}
	#composer {
		margin-top: 1.8rem;
		scroll-margin-top: 1rem;
	}
	button,
	.primary {
		display: inline-block;
		flex-shrink: 0;
		padding: 0.15rem 0.75rem;
		border: 1px solid #448960;
		border-radius: 3px;
		color: var(--accent);
		font-size: 0.86rem;
		white-space: nowrap;
	}
	button:disabled {
		opacity: 0.5;
	}
	button:enabled:hover,
	.primary {
		background: var(--accent);
		color: #031608;
	}
	.primary {
		font-weight: 600;
		padding: 0.45rem 1.25rem;
	}
	.primary:enabled:hover,
	a.primary:hover {
		background: #b6ffcf;
		color: #031608;
	}
	.subtle {
		border-color: transparent;
		color: var(--muted);
	}
	button.subtle:enabled:hover {
		background: #3b1e10;
		color: #ffcbb1;
	}
	.threads {
		border-block: 1px solid var(--line);
		background: #020705ad;
	}
	.threads a {
		display: grid;
		grid-template-columns: auto 1fr auto auto;
		gap: 0 1.25rem;
		padding: 0.75rem 0.5rem;
		align-items: baseline;
	}
	.threads a:hover {
		background: #0a2113;
	}
	.threads li + li,
	article {
		border-top: 1px dashed var(--line);
	}
	.number {
		font-size: 0.9rem;
		color: var(--ink);
	}
	.actions {
		margin: 1.25rem auto;
		justify-content: center;
	}
	.empty {
		padding: 2.5rem 0.5rem;
		text-align: center;
		color: var(--muted);
	}
	.thread-actions {
		font-size: 0.85rem;
		margin: 0.5rem 0 1rem;
	}
	article {
		padding: 1rem 0.4rem;
		scroll-margin-top: 1rem;
	}
	article:target {
		background: #10381ed9;
	}
	.post-heading {
		gap: 0.35rem 0.7rem;
		color: var(--accent);
		font-weight: 600;
	}
	.post-heading time {
		margin-inline-end: auto;
		font-weight: 400;
	}
	.post-heading button {
		font-size: 0.8rem;
	}
	.message {
		white-space: pre-wrap;
		unicode-bidi: plaintext;
		margin-top: 0.65rem;
		padding-left: 1.5rem;
	}
	.message a {
		text-decoration: underline;
		text-underline-offset: 0.15em;
	}
	.message a[target='_blank'] {
		unicode-bidi: isolate;
	}
	form {
		margin: 1rem 0 2rem;
		display: grid;
		gap: 0.85rem;
	}
	.login {
		max-width: 24rem;
	}
	label {
		font-size: 0.88rem;
	}
	label.field {
		flex-direction: column;
		align-items: stretch;
		gap: 0.25rem;
	}
	input,
	textarea {
		min-width: 0;
		border: 1px solid #387b51;
		background: #041009;
		color: var(--ink);
		border-radius: 3px;
		padding: 0.4rem 0.6rem;
		font-size: 1rem;
		color-scheme: dark;
	}
	input[type='checkbox'] {
		accent-color: var(--accent);
		width: 1rem;
		height: 1rem;
	}
	textarea {
		resize: vertical;
	}
	form .actions {
		margin: 0;
		justify-content: space-between;
	}
	form .submit {
		justify-content: flex-end;
	}
	.search {
		display: flex;
		gap: 0.5rem;
	}
	.search input {
		flex: 1;
	}
	dl {
		display: grid;
		grid-template-columns: 1fr auto;
		column-gap: 1rem;
		max-width: 30rem;
		margin: 0.75rem 0;
	}
	dt,
	dd {
		padding: 0.35rem 0;
		border-bottom: 1px solid var(--line);
	}
	dd {
		text-align: right;
		color: var(--accent);
		white-space: nowrap;
	}
	.muted + h2 {
		margin-top: 1.75rem;
	}
	@media (max-width: 640px) {
		.threads a {
			grid-template-columns: auto 1fr auto;
			gap: 0.15rem 0.75rem;
			padding-inline: 0;
		}
		.threads time {
			grid-column: 2/-1;
		}
		.message {
			padding-left: 0.1rem;
		}
		button {
			min-height: 2.25rem;
		}
		article {
			padding-inline: 0;
		}
		.post-heading {
			gap: 0.35rem;
		}
		nav a {
			padding-inline: 0.05rem;
		}
	}
</style>
