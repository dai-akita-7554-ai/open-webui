<script lang="ts">
	import { onMount, tick } from 'svelte';
	import { beforeNavigate, goto } from '$app/navigation';
	import { page } from '$app/stores';
	import { WEBUI_NAME } from '$lib/stores';
	import { BoardError, LostSession } from '$lib/apis/bbs';
	import { newsRequest, type Archive, type Issue, type NewsAdmin } from '$lib/apis/makai';
	import { postParts, positiveId } from '$lib/utils/bbs';
	import Illustration from './Illustration.svelte';

	const clock = new Intl.DateTimeFormat('ja-JP', {
		year: 'numeric',
		month: '2-digit',
		day: '2-digit',
		hour: '2-digit',
		minute: '2-digit',
		timeZone: 'Asia/Tokyo',
		hourCycle: 'h23'
	});
	const stamp = (seconds: number) => clock.format(seconds * 1000);
	const calendar = (day: string) => day.replace('-', '年').replace('-', '月') + '日';
	const link = (id: number) => '/makai?article=' + id;
	const archiveUrl = '/makai?view=archive';
	const emptyFilter = { q: '', month: '', category: '' };

	let main: HTMLElement;
	let textarea: HTMLTextAreaElement;
	let allowed: boolean | undefined;
	let chatName = '';
	let view: 'admin' | 'archive' | 'article' = 'article';
	let requestedId = 0;
	let archive: Archive | null = null;
	let issue: Issue | null = null;
	let filter = { ...emptyFilter };
	let search = { ...emptyFilter };
	let name = '';
	let body = '';
	let username = '';
	let password = '';
	let admin = '';
	let status: NewsAdmin | null = null;
	let enabled = false;
	let saved = false;
	let error = '';
	let pending: AbortController | null = null;
	let writing = false;

	$: route = $page.url.search;
	$: if (allowed) visit(route);

	onMount(() => {
		void check();
		return leave;
	});
	beforeNavigate(({ cancel }) => {
		if (writing) cancel();
	});

	function clearAdmin() {
		admin = username = password = '';
		status = null;
		saved = enabled = false;
	}

	async function logout() {
		const token = admin;
		clearAdmin();
		if (!token) return;
		try {
			await newsRequest(token, '/admin/logout', AbortSignal.timeout(10000), {});
		} catch (e) {
			if (!(e instanceof LostSession) && !admin)
				error = 'サーバー側で管理の終了を確認できませんでした。';
		}
	}

	function leave() {
		pending?.abort();
		pending = null;
		writing = false;
		void logout();
	}

	async function run(work: (signal: AbortSignal) => Promise<void>, write = false) {
		if (pending) return;
		const controller = new AbortController();
		pending = controller;
		writing = write;
		error = '';
		saved = false;
		const timer = setTimeout(() => controller.abort(), write ? 45000 : 20000);
		try {
			await work(controller.signal);
		} catch (e) {
			if (controller !== pending) return;
			if (e instanceof LostSession) {
				clearAdmin();
				error = '管理に再ログインしてください。';
			} else {
				error =
					e instanceof BoardError
						? e.message
						: write
							? '送信結果を確認できません。更新してから再度お試しください。'
							: '読み込めませんでした。接続を確認してください。';
			}
			await tick();
			document.getElementById('makai-error')?.scrollIntoView({ block: 'nearest' });
		} finally {
			clearTimeout(timer);
			if (controller === pending) {
				pending = null;
				writing = false;
			}
		}
	}

	async function check() {
		allowed = undefined;
		let available = false;
		await run(async (signal) => {
			const info = await newsRequest<{ enabled: boolean; name: string }>('', '/status', signal);
			chatName = info.name;
			available = info.enabled;
		});
		allowed = available;
	}

	function visit(route: string) {
		pending?.abort();
		pending = null;
		const params = new URLSearchParams(route);
		requestedId = positiveId(params.get('article'));
		const section = params.get('view');
		view = section === 'admin' || section === 'archive' ? section : 'article';
		issue = null;
		status = null;
		archive = null;
		body = name = username = password = '';
		filter = { ...(view === 'archive' ? search : emptyFilter) };
		main.scrollTop = 0;
		refresh();
	}

	async function read(signal: AbortSignal, id: number, focus = '') {
		const result = await newsRequest<Issue>('', '/articles/' + id, signal);
		if (signal.aborted) return;
		issue = result;
		if (focus) {
			await tick();
			document.getElementById(focus)?.scrollIntoView({ block: 'start' });
		}
	}

	function refresh(before = 0) {
		void run(async (signal) => {
			if (view === 'admin') {
				if (admin) await getSettings(signal);
				return;
			}
			const params = view === 'archive' ? { ...search, before } : {};
			const result = await newsRequest<Archive>('', '/articles/search', signal, params);
			if (signal.aborted) return;
			if (before && archive) result.items = archive.items.concat(result.items);
			archive = result;
			const id = requestedId || result.items[0]?.id;
			if (view === 'article' && id) await read(signal, id, location.hash.slice(1));
		});
	}

	function find(reset = false) {
		if (pending) return;
		search = reset ? { ...emptyFilter } : { ...filter, q: filter.q.trim() };
		filter = { ...search };
		if (view === 'archive') {
			archive = null;
			refresh();
		} else void goto(archiveUrl);
	}

	function reply(no: number) {
		textarea.setRangeText('>>' + no + '\n', textarea.selectionStart, textarea.selectionEnd, 'end');
		body = textarea.value;
		textarea.focus();
		textarea.scrollIntoView({ block: 'center' });
	}

	function submit() {
		if (!issue || !body.trim()) return;
		const id = issue.id;
		void run(async (signal) => {
			await newsRequest('', '/articles/' + id + '/comments', signal, {
				name: name.trim(),
				body: body.trim(),
				plaintext: true
			});
			if (signal.aborted) return;
			body = '';
			await read(signal, id, 'comment-form');
		}, true);
	}

	async function getSettings(signal: AbortSignal, save = false) {
		const result = await newsRequest<NewsAdmin>(
			admin,
			'/admin',
			signal,
			save ? { enabled } : undefined,
			save ? 'PUT' : undefined
		);
		if (signal.aborted) return;
		status = result;
		enabled = result.enabled;
		saved = save;
	}

	function login() {
		if (pending || !username.trim() || !password) return;
		const credentials = { username: username.trim(), password };
		password = '';
		void run(async (signal) => {
			const session = await newsRequest<{ token: string }>('', '/admin/login', signal, credentials);
			if (signal.aborted) return;
			username = '';
			admin = session.token;
			await getSettings(signal);
		}, true);
	}

	async function remove(article: Issue, comment?: number) {
		if (
			!admin ||
			pending ||
			!confirm((comment ? 'コメント' : '記事とコメント全件') + 'を削除しますか？元に戻せません。')
		)
			return;
		let deleted = false;
		await run(async (signal) => {
			const target = comment ? '/comments/' + comment : '/articles/' + article.id;
			await newsRequest(admin, '/admin' + target + '/delete', signal, {});
			if (signal.aborted) return;
			if (comment) await read(signal, article.id);
			else deleted = true;
		}, true);
		if (deleted) {
			issue = null;
			archive = null;
			if (route) void goto('/makai');
			else refresh();
		}
	}
</script>

<svelte:head>
	<title>{issue ? issue.title + ' ｜ ' : ''}魔界日報</title>
	<meta name="robots" content="noindex,nofollow" />
	<meta name="referrer" content="no-referrer" />
</svelte:head>
<svelte:window on:pagehide={leave} />

<main id="main-content" lang="ja" dir="ltr" bind:this={main}>
	<div class="sheet">
		<nav aria-label="魔界日報">
			<a href="/" data-sveltekit-reload>← {chatName || $WEBUI_NAME}</a>
			{#if allowed}
				<a
					href="/makai"
					on:click={() => {
						if (!route && !pending && !body) refresh();
					}}>最新号</a
				>
				<a href={archiveUrl}>過去記事</a>
				<a href="/makai?view=admin" data-testid="makai-admin">管理</a>
				{#if admin}<button disabled={!!pending} on:click={logout}>管理を終了</button>{/if}
			{/if}
		</nav>

		<header>
			<h1>
				<a href="/makai">
					<svg viewBox="0 0 140 110" aria-hidden="true" fill="none" stroke="currentColor">
						<circle cx="70" cy="55" r="43" stroke-dasharray="1 3" stroke-width="7" />
						<circle cx="70" cy="55" r="37" />
						<path
							fill="currentColor"
							d="M70 0l4 34-4 8-4-8zM70 110l4-34-4-8-4 8zM11 8Q12 39 51 40Q40 46 37 50Q5 43 11 8ZM129 8Q128 39 89 40Q100 46 103 50Q135 43 129 8Z"
						/>
						<path d="M0 55h31q39-42 78 0h31-31q-39 42-78 0z" stroke-width="2" />
						<circle cx="70" cy="55" r="16" fill="var(--venom)" stroke="none" />
						<path d="M70 40q-11 15 0 30 11-15 0-30" fill="#130b1b" stroke="none" />
						<path d="m21 89 22-20m76 20L97 69M70 11 47 38m23-27 23 27" />
					</svg>
					<span>魔界日報</span>
				</a>
			</h1>
			<p>魔界中央通信社発行　◆　毎日正午刊行</p>
		</header>
		{#if error}
			<p id="makai-error" role="alert">
				{error}
				{#if allowed && !issue && (view !== 'admin' || admin)}<button
						disabled={!!pending}
						on:click={() => refresh()}>再試行</button
					>{/if}
			</p>
		{/if}
		{#if pending}<p class="progress" role="status">{writing ? '送信中…' : '読み込み中…'}</p>{/if}

		{#if !allowed}
			{#if !pending}
				<section class="notice">
					{#if !error}<p>現在、魔界日報は休刊中です。</p>{/if}
					<button class="primary" on:click={check}>再試行</button>
				</section>
			{/if}
		{:else if view === 'admin'}
			<section class="management">
				<h2>魔界日報の管理</h2>
				{#if !admin}
					<form on:submit|preventDefault={login}>
						<p>
							{chatName || $WEBUI_NAME} の管理者アカウントでログインしてください。管理はこのタブでのみ有効です。
						</p>
						<label>ユーザー名<input required autocomplete="username" bind:value={username} /></label
						>
						<label
							>パスワード<input
								required
								type="password"
								autocomplete="current-password"
								bind:value={password}
							/></label
						>
						<button class="primary" disabled={!!pending}>ログイン</button>
					</form>
				{:else if status}
					<form on:submit|preventDefault={() => run((signal) => getSettings(signal, true), true)}>
						<label
							><input type="checkbox" bind:checked={enabled} disabled={!!pending} /> 自動発行・コメントを有効にする</label
						>
						<p>
							毎日正午に1本を公開し、最新記事に約1時間おきにコメントします。チャットの利用中は処理を延期します。
						</p>
						<dl>
							<dt>現在の状態</dt>
							<dd>{status.status}</dd>
							<dt>未公開の原稿</dt>
							<dd>{status.pending ? 'あり' : 'なし'}</dd>
							<dt>次回コメント</dt>
							<dd>{status.next_comment ? stamp(status.next_comment) : '未定'}</dd>
							<dt>ニュース取得</dt>
							<dd>{status.web ? '許可' : '停止'}</dd>
						</dl>
						<p>
							ニュースの取得許可は <a
								href="/bbs?view=admin"
								target="_blank"
								rel="noopener noreferrer">BBS の管理</a
							> から変更できます。削除は各記事のページで行えます。
						</p>
						<div class="actions">
							<button class="primary" disabled={!!pending}>保存</button>
							<button type="button" disabled={!!pending} on:click={() => refresh()}>更新</button>
							{#if saved}<span role="status">保存しました。</span>{/if}
						</div>
					</form>
				{/if}
			</section>
		{:else}
			<div class="layout">
				<div class="content">
					{#if view === 'archive'}
						<h2>過去記事</h2>
						<form class="search" role="search" on:submit|preventDefault={() => find()}>
							<input
								aria-label="記事を検索"
								type="search"
								placeholder="記事を検索"
								maxlength="200"
								bind:value={filter.q}
							/>
							<select aria-label="分類" bind:value={filter.category}>
								<option value="">全分類</option>
								{#each archive?.categories ?? [] as c}<option>{c}</option>{/each}
							</select>
							<select aria-label="発行月" bind:value={filter.month}>
								<option value="">全期間</option>
								{#each archive?.months ?? [] as month}<option value={month}
										>{month.replace('-', '年')}月</option
									>{/each}
							</select>
							<button class="primary" disabled={!!pending}>検索</button>
							<button type="button" disabled={!!pending} on:click={() => find(true)}>解除</button>
						</form>
						{#each archive?.items ?? [] as article (article.id)}
							<a class="result" href={link(article.id)}>
								<small>{calendar(article.day)} {article.category}　コメント {article.count}件</small
								>
								<h3>{article.title}</h3>
								<p>{article.body}</p>
							</a>
						{:else}
							{#if !pending && !error}<p>該当する記事はありません。</p>{/if}
						{/each}
						{#if archive?.next}
							<button
								class="primary"
								disabled={!!pending}
								on:click={() => refresh(archive?.next ?? 0)}>さらに読み込む</button
							>
						{/if}
					{:else if issue}
						{@const article = issue}
						<article>
							<div class="byline">
								<span>{article.category}</span>
								<time datetime={article.day}>{calendar(article.day)}</time>
								<a href="#comments">コメント {article.count}件</a>
								{#if admin}<button
										class="delete"
										disabled={!!pending}
										on:click={() => remove(article)}>記事を削除</button
									>{/if}
							</div>
							<h2><a href={link(article.id)}>{article.title}</a></h2>
							{#key article.id}
								<Illustration article={article.id} caption={article.caption} />
							{/key}
							<p class="report">{article.body}</p>
						</article>
						<section id="comments">
							<div class="actions">
								<h3>コメント欄</h3>
								<button
									disabled={!!pending}
									on:click={() => run((signal) => read(signal, article.id))}>新着を確認</button
								>
								<a href="#comment-form">書き込む ↓</a>
							</div>
							{#each article.comments as entry (entry.id)}
								<div class="comment" id={'c' + entry.no}>
									<div class="actions">
										<strong>{entry.no}. {entry.deleted ? '削除済み' : entry.name}</strong>
										<small>{stamp(entry.created)}</small>
										{#if !entry.deleted}
											<button on:click={() => reply(entry.no)} disabled={!!pending}>返信</button>
											{#if admin}<button
													class="delete"
													disabled={!!pending}
													on:click={() => remove(article, entry.id)}>削除</button
												>{/if}
										{/if}
									</div>
									{#if !entry.deleted}
										<p>
											{#each postParts(entry.body, article.comments.length) as part}{#if part.target}<a
														href={'#c' + part.target}>{part.text}</a
													>{:else}{part.text}{/if}{/each}
										</p>
									{/if}
								</div>
							{:else}
								<p class="no-comments">まだコメントはありません。</p>
							{/each}
							<form id="comment-form" on:submit|preventDefault={submit}>
								<label
									>名前（任意）<input
										maxlength="40"
										placeholder="名無しの悪魔"
										disabled={writing}
										bind:value={name}
									/></label
								>
								<label
									>コメント<textarea
										rows="4"
										maxlength="1000"
										required
										disabled={writing}
										bind:this={textarea}
										bind:value={body}
									></textarea></label
								>
								<div class="actions">
									<button class="primary" disabled={!!pending || !body.trim() || body.length > 1000}
										>書き込む</button
									>
									<small
										>コメントは平文で保存され、閲覧者全員に公開されます。削除は管理者のみ行えます。</small
									>
								</div>
							</form>
						</section>
					{:else if !pending && !error}
						<section class="notice">
							<h2>創刊準備中</h2>
							<p>最初の一報をお待ちください。</p>
							<button class="primary" on:click={() => refresh()}>更新</button>
						</section>
					{/if}
				</div>
				{#if view === 'article'}
					<aside>
						<form role="search" on:submit|preventDefault={() => find()}>
							<input
								aria-label="記事を検索"
								type="search"
								maxlength="200"
								placeholder="記事を検索"
								bind:value={filter.q}
							/>
							<button class="primary" disabled={!!pending}>検索</button>
						</form>
						<h3>直近の紙面</h3>
						{#each archive?.items.slice(0, 6) ?? [] as recent}
							<a
								class="recent"
								href={link(recent.id)}
								aria-current={issue?.id === recent.id ? 'page' : undefined}
							>
								<small>{recent.day.replaceAll('-', '.')} {recent.category}</small>
								{recent.title}
							</a>
						{/each}
						<a class="more" href={archiveUrl}>過去記事を探す →</a>
					</aside>
				{/if}
			</div>
		{/if}
	</div>
</main>

<style>
	main {
		--line: #544068;
		--muted: #bfb1ce;
		--venom: #b4f393;
		--ink: #f4eefa;
		--amethyst: #d7a4ff;
		--mincho: 'Hiragino Mincho ProN', 'Yu Mincho', 'Noto Serif CJK JP', serif;
		background:
			radial-gradient(ellipse at 50% -5rem, #44205c9c, transparent 28rem),
			repeating-linear-gradient(122deg, #884bbb08 0 1px, transparent 1px 5px), #0e0a13;
		background-attachment: local;
		color-scheme: dark;
		color: var(--ink);
		height: 100dvh;
		overflow: auto;
		overflow-wrap: anywhere;
		font:
			1rem/1.8 system-ui,
			sans-serif;
	}

	.sheet {
		margin: auto;
		width: min(71rem, 93%);
		padding-bottom: 5rem;
	}
	nav,
	.actions,
	.byline,
	.search,
	aside form {
		display: flex;
		flex-wrap: wrap;
		gap: 0.4rem 1rem;
		align-items: center;
		font-size: 0.88rem;
	}
	nav {
		padding: 0.85rem 0;
		color: var(--muted);
		border-bottom: 1px solid var(--line);
	}
	nav a:first-child,
	.actions h3 {
		margin-right: auto;
	}
	a,
	button {
		color: var(--amethyst);
		cursor: pointer;
		text-underline-offset: 0.25em;
	}
	button:disabled {
		opacity: 0.55;
		cursor: default;
	}
	a:hover,
	button:enabled:hover {
		color: var(--venom);
		text-decoration: underline;
	}
	:focus-visible {
		outline: 2px solid var(--venom);
		outline-offset: 3px;
	}

	header {
		position: relative;
		text-align: center;
		margin-bottom: 2rem;
		padding: 1.2rem 0 1.45rem;
		border-bottom: 4px double var(--line);
	}
	h1,
	h2,
	h3 {
		font-family: var(--mincho);
		font-weight: 800;
		line-height: 1.4;
	}
	h1 a {
		display: inline-flex;
		align-items: center;
		gap: 0.15em;
		font-size: clamp(2.35rem, 8vw, 4.7rem);
		letter-spacing: 0.16em;
		color: var(--ink);
		text-shadow:
			0 2px #8249ad,
			0 0 32px #aa61ed40;
	}
	svg {
		width: 1.45em;
		color: var(--amethyst);
	}
	header p {
		font: 0.77rem var(--mincho);
		letter-spacing: 0.24em;
		color: var(--amethyst);
	}
	.layout:has(aside) {
		display: grid;
		grid-template-columns: minmax(0, 1fr) 17rem;
		gap: 2.15rem;
	}
	h2 {
		font-size: clamp(1.6rem, 3.2vw, 2.45rem);
		margin: 0.8rem 0 1.25rem;
		text-wrap: pretty;
	}
	h2 a,
	.recent,
	.result {
		color: var(--ink);
	}
	h3 {
		font-size: 1.3rem;
		letter-spacing: 0.05em;
	}
	article {
		display: flow-root;
	}
	.byline {
		color: var(--muted);
	}
	.byline span {
		background: var(--venom);
		color: #182217;
		letter-spacing: 0.1em;
		padding: 0 0.7em;
		font-weight: bold;
	}
	.report {
		font: 1.1rem/2.12 var(--mincho);
		letter-spacing: 0.025em;
		white-space: pre-line;
	}
	aside {
		border-left: 1px solid var(--line);
		padding-left: 1.5rem;
	}
	aside h3 {
		margin-top: 2rem;
		padding: 0.55rem 0;
		border-block: 1px solid var(--line);
	}
	.recent,
	.result {
		display: block;
		padding: 1rem 0;
		border-bottom: 1px dotted var(--line);
	}
	.recent[aria-current] {
		color: var(--venom);
	}
	.recent {
		font: bold 1rem/1.65 var(--mincho);
	}
	.more {
		display: block;
		margin-top: 1rem;
		font-size: 0.9rem;
	}
	small {
		display: block;
		color: var(--muted);
		font:
			0.8rem/1.8 system-ui,
			sans-serif;
	}
	.result h3 {
		margin: 0.35rem 0;
	}
	.result p {
		display: -webkit-box;
		-webkit-box-orient: vertical;
		-webkit-line-clamp: 2;
		line-clamp: 2;
		overflow: hidden;
		color: var(--muted);
	}
	.result + button {
		margin-top: 1rem;
	}
	#comments {
		border-top: 4px double var(--line);
		padding-top: 1rem;
		margin-top: 2rem;
	}
	.comment,
	.no-comments {
		padding: 1.25rem 0;
		border-bottom: 1px dotted var(--line);
	}
	.comment:target {
		background: #2c1c3e;
	}
	.comment strong {
		color: var(--venom);
	}
	.comment p {
		margin-top: 0.5rem;
		white-space: pre-wrap;
	}
	.comment a,
	.management a {
		text-decoration: underline;
	}
	#comment-form,
	.management form {
		display: grid;
		gap: 1rem;
		margin-top: 1.5rem;
	}
	.management {
		max-width: 36rem;
		margin: 0 auto;
	}
	dl {
		display: grid;
		grid-template-columns: auto 1fr;
		gap: 0.7rem 1.5rem;
	}
	dt {
		color: var(--muted);
	}
	label {
		font-size: 0.9rem;
	}
	input:not([type='checkbox']),
	textarea,
	select {
		display: block;
		color: var(--ink);
		background: #160f20;
		border: 1px solid #765996;
		padding: 0.55rem 0.65rem;
		margin-top: 0.4rem;
		width: 100%;
		min-width: 0;
		font:
			1rem/1.5 system-ui,
			sans-serif;
	}
	input[type='checkbox'] {
		accent-color: var(--venom);
	}
	textarea {
		resize: vertical;
	}
	[role='search'] {
		gap: 0.6rem;
	}
	[role='search'] input[type='search'] {
		margin: 0;
		flex: 1;
	}
	.search select {
		width: auto;
		margin: 0;
	}
	.primary {
		color: #170c22;
		background: var(--amethyst);
		font:
			bold 0.9rem/1.5 system-ui,
			sans-serif;
		padding: 0.7rem 1rem;
	}
	.primary:enabled:hover {
		background: var(--venom);
		color: #182217;
		text-decoration: none;
	}
	.delete,
	[role='alert'] {
		color: #ff9bb0;
	}
	[role='alert'] {
		margin-bottom: 1rem;
	}
	.notice {
		margin: 3rem 0;
		text-align: center;
	}
	.notice p {
		margin: 0 0 1.2rem;
		color: var(--muted);
	}
	.progress {
		text-align: center;
		color: var(--muted);
	}
	@media (max-width: 54rem) {
		.layout:has(aside) {
			display: block;
		}
		aside {
			border: none;
			padding: 0;
			margin-top: 2rem;
		}
	}
	@media (max-width: 40rem) {
		.sheet {
			width: 90%;
		}
		header {
			margin-bottom: 1.3rem;
		}
		header p {
			font-size: 0.68rem;
			letter-spacing: 0.13em;
		}
		nav,
		.byline,
		.actions {
			font-size: 0.8rem;
			gap: 0.45rem 0.75rem;
		}
		.report {
			font-size: 1.02rem;
			line-height: 1.95;
		}
		.search input[type='search'] {
			flex-basis: 100%;
		}
		.search select {
			max-width: 100%;
		}
	}
</style>
