<script lang="ts">
	import { onMount, tick } from 'svelte';
	import { beforeNavigate, goto } from '$app/navigation';
	import { page } from '$app/stores';
	import { WEBUI_NAME } from '$lib/stores';
	import { BoardError, LostSession } from '$lib/apis/bbs';
	import { newsRequest, type Archive, type Issue, type NewsAdmin } from '$lib/apis/makai';
	import { postParts, positiveId } from '$lib/utils/bbs';
	import { commentThreads } from '$lib/utils/makai';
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
	let view: 'admin' | 'archive' | 'article' | 'home' = 'home';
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
		view =
			section === 'admin' || section === 'archive' ? section : requestedId ? 'article' : 'home';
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
			const params = view === 'archive' ? { ...search, before } : { before };
			const result = await newsRequest<Archive>('', '/articles/search', signal, params);
			if (signal.aborted) return;
			if (before && archive) result.items = archive.items.concat(result.items);
			archive = result;
			if (view === 'article') await read(signal, requestedId, location.hash.slice(1));
		});
	}

	function find(reset = false, month = '') {
		if (pending) return;
		search = reset ? { ...emptyFilter, month } : { ...filter, q: filter.q.trim() };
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
			const posted = await newsRequest<{ no?: number }>(
				'',
				'/articles/' + id + '/comments',
				signal,
				{
					name: name.trim(),
					body: body.trim(),
					plaintext: true
				}
			);
			if (signal.aborted) return;
			body = '';
			await read(signal, id, posted.no ? 'c' + posted.no : 'comment-form');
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
			void goto('/makai');
		}
	}
</script>

<svelte:head>
	<title>{issue ? issue.title + ' ｜ ' : ''}魔界ブログ</title>
	<meta name="robots" content="noindex,nofollow" />
	<meta name="referrer" content="no-referrer" />
</svelte:head>
<svelte:window on:pagehide={leave} />

<main id="main-content" lang="ja" dir="ltr" bind:this={main}>
	<header>
		<div class="wrap">
			<h1><a href="/makai">魔界ブログ</a></h1>
			<nav aria-label="魔界ブログ">
				{#if allowed}
					<a
						href="/makai"
						on:click={() => {
							if (!route && !pending) refresh();
						}}>トップ</a
					>
					<a href={archiveUrl}>過去記事</a>
					<a href="/makai?view=admin" data-testid="makai-admin">管理</a>
					{#if admin}<button disabled={!!pending} on:click={logout}>管理を終了</button>{/if}
				{/if}
				<a href="/" data-sveltekit-reload>{chatName || $WEBUI_NAME} に戻る</a>
			</nav>
		</div>
	</header>

	<div class="wrap page">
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
					{#if !error}<p>現在、魔界ブログは利用できません。</p>{/if}
					<button class="primary" on:click={check}>再試行</button>
				</section>
			{/if}
		{:else if view === 'admin'}
			<section class="management">
				<h2>魔界ブログの管理</h2>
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
							><input type="checkbox" bind:checked={enabled} disabled={!!pending} /> 記事とコメントの自動投稿を有効にする</label
						>
						<p>
							定期記事は1日1本です。ニュースを基に書くか、完全創作にするかを毎日50%ずつの確率で選びます。
							ニュースの取得許可がないとき、取得に失敗したとき、使える候補がないときは完全創作に切り替えます。完全創作ではニュースを取得しません。
						</p>
						<p>最新記事に約1時間おきにコメントします。チャットの利用中は処理を延期します。</p>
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
							<select aria-label="年月" bind:value={filter.month}>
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
					{:else if view === 'home'}
						{#each archive?.items ?? [] as article (article.id)}
							<article class="preview">
								<Illustration
									article={article.id}
									caption={article.caption}
									href={link(article.id)}
								/>
								<div>
									<h2><a href={link(article.id)}>{article.title}</a></h2>
									<div class="byline">
										<time datetime={article.day}>{calendar(article.day)}</time>
										<span>{article.category}</span>
									</div>
									<p class="excerpt">{article.body}</p>
									<div class="actions">
										<a href={link(article.id)}>続きを読む</a>
										<a href={link(article.id) + '#comments'}>コメント（{article.count}件）</a>
									</div>
								</div>
							</article>
						{:else}
							{#if !pending && !error}
								<p class="notice">まだ記事はありません。</p>
							{/if}
						{/each}
						{#if archive?.next}
							<button
								class="primary"
								disabled={!!pending}
								on:click={() => refresh(archive?.next ?? 0)}>以前の記事を読み込む</button
							>
						{/if}
					{:else if issue}
						{@const article = issue}
						<article class="post">
							<h2><a href={link(article.id)}>{article.title}</a></h2>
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
							{#each commentThreads(article.comments) as { entry, depth } (entry.id)}
								<div
									class="comment"
									class:reply={depth > 0}
									style:--level={Math.min(depth, 2)}
									id={'c' + entry.no}
								>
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
					{/if}
				</div>
				{#if view === 'home' || view === 'article'}
					<aside>
						<h3>記事検索</h3>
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
						<h3>最新記事</h3>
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
						{#if archive?.months.length}
							<h3>月別アーカイブ</h3>
							{#each archive.months as month}
								<button class="month" disabled={!!pending} on:click={() => find(true, month)}>
									{month.replace('-', '年')}月
								</button>
							{/each}
						{/if}
					</aside>
				{/if}
			</div>
		{/if}
	</div>
</main>

<style>
	main {
		--line: #e4e7ea;
		--muted: #646d75;
		--ink: #303439;
		--link: #006db9;
		height: 100dvh;
		overflow: auto;
		overflow-wrap: anywhere;
		color-scheme: light;
		background: #fff;
		color: var(--ink);
		font:
			1rem/1.85 'Hiragino Kaku Gothic ProN',
			'Yu Gothic',
			'Noto Sans CJK JP',
			sans-serif;
	}
	.wrap {
		width: min(69rem, 92%);
		margin: auto;
	}
	header {
		background: #0577c9;
		color: white;
	}
	header .wrap,
	nav,
	.byline,
	.actions,
	[role='search'] {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.5rem 1.1rem;
	}
	header .wrap {
		justify-content: space-between;
		padding: 2.45rem 0;
	}
	h1,
	h2,
	h3 {
		line-height: 1.5;
		font-weight: 700;
	}
	h1 {
		font-size: 1.875rem;
		letter-spacing: 0.045em;
	}
	nav,
	.actions,
	.byline,
	label {
		font-size: 0.875rem;
	}
	a,
	button {
		color: var(--link);
	}
	header a,
	header button,
	h2 a,
	.recent {
		color: inherit;
	}
	a:hover,
	button:enabled:hover {
		text-decoration: underline;
		text-underline-offset: 0.22em;
	}
	button:disabled {
		opacity: 0.55;
		cursor: default;
	}
	:focus-visible {
		outline: 2px solid currentColor;
		outline-offset: 3px;
	}
	.page {
		padding: 3rem 0 5rem;
	}
	.layout:has(aside) {
		display: grid;
		grid-template-columns: minmax(0, 1fr) 28%;
		gap: 4%;
		align-items: start;
	}
	h2 {
		font-size: clamp(1.3rem, 2.1vw, 1.55rem);
		text-wrap: balance;
	}
	h3 {
		font-size: 1.08rem;
	}
	.preview {
		display: grid;
		grid-template-columns: 33% minmax(0, 1fr);
		column-gap: 4.3%;
		align-items: start;
		padding-bottom: 2.6rem;
	}
	.preview + .preview {
		padding-top: 2.6rem;
		border-top: 1px solid var(--line);
	}
	.byline {
		color: var(--muted);
		margin: 0.5rem 0 1.1rem;
		font-size: 0.82rem;
	}
	.excerpt,
	.result p {
		display: -webkit-box;
		-webkit-box-orient: vertical;
		-webkit-line-clamp: 4;
		line-clamp: 4;
		overflow: hidden;
		font-size: 0.95rem;
	}
	.preview .actions {
		margin-top: 1rem;
	}
	.post h2 {
		font-size: clamp(1.4rem, 2.4vw, 1.8rem);
	}
	.report {
		line-height: 2;
		white-space: pre-line;
	}
	aside {
		padding: 1.8rem;
		background: #f6f7f8;
		border-radius: 0.45rem;
		font-size: 0.9rem;
	}
	aside h3 {
		margin: 2rem 0 0.75rem;
	}
	aside h3:first-child {
		margin-top: 0;
	}
	.recent,
	.month {
		display: block;
		padding: 0.6rem 0;
		line-height: 1.65;
		text-align: left;
	}
	.recent + .recent,
	.month + .month {
		border-top: 1px solid var(--line);
	}
	.month {
		width: 100%;
	}
	small {
		display: block;
		color: var(--muted);
		font-size: 0.8rem;
	}
	.result {
		display: block;
		padding: 1.35rem 0;
		border-bottom: 1px solid var(--line);
	}
	.result h3 {
		margin: 0.25rem 0;
	}
	.result p {
		-webkit-line-clamp: 2;
		line-clamp: 2;
		color: var(--ink);
	}
	.result + button {
		margin-top: 1rem;
	}
	#comments {
		border-top: 1px solid var(--line);
		padding-top: 1.35rem;
		margin-top: 2.5rem;
	}
	.comment,
	.no-comments {
		padding: 1rem 0;
		border-bottom: 1px solid var(--line);
		scroll-margin-top: 0.75rem;
	}
	.comment.reply {
		margin-inline-start: calc(var(--level) * clamp(0.9rem, 4vw, 2rem));
		border-inline-start: 2px solid var(--line);
		padding-inline-start: 0.8rem;
	}
	.comment:target {
		background: #eff8ff;
	}
	.comment p {
		margin-top: 0.25rem;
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
		margin: auto;
	}
	dl {
		display: grid;
		grid-template-columns: auto 1fr;
		gap: 0.7rem 1.5rem;
	}
	dt,
	.no-comments,
	.progress,
	.notice p {
		color: var(--muted);
	}
	input:not([type='checkbox']),
	textarea,
	select {
		display: block;
		color: var(--ink);
		background: white;
		border: 1px solid #abb6bf;
		border-radius: 0.2rem;
		padding: 0.5rem 0.65rem;
		margin-top: 0.4rem;
		width: 100%;
		min-width: 0;
		font: 1rem/1.5 sans-serif;
	}
	input[type='checkbox'] {
		accent-color: var(--link);
	}
	textarea {
		resize: vertical;
	}
	[role='search'] {
		gap: 0.5rem;
	}
	[role='search'] input[type='search'] {
		margin: 0;
		flex: 1;
	}
	.search {
		margin: 1.25rem 0 0.6rem;
	}
	.search select {
		width: auto;
		margin: 0;
	}
	.primary {
		color: white;
		background: var(--link);
		border-radius: 0.2rem;
		padding: 0.62rem 0.95rem;
		font: 0.9rem/1.5 sans-serif;
	}
	.primary:enabled:hover {
		background: #005991;
		text-decoration: none;
	}
	.delete,
	[role='alert'] {
		color: #ad2632;
	}
	[role='alert'] {
		margin-bottom: 1rem;
	}
	.notice,
	.progress {
		text-align: center;
	}
	.notice p {
		margin-bottom: 1rem;
	}
	@media (max-width: 56rem) {
		.layout:has(aside) {
			display: block;
		}
		aside {
			padding: 1.4rem;
			margin-top: 2rem;
		}
	}
	@media (max-width: 40rem) {
		header .wrap {
			flex-direction: column;
			align-items: start;
			padding: 1.2rem 0;
		}
		h1 {
			font-size: 1.5rem;
		}
		nav,
		.byline,
		.actions {
			font-size: 0.82rem;
			gap: 0.4rem 0.8rem;
		}
		.page {
			padding-top: 1.65rem;
		}
		.preview {
			display: flow-root;
			padding-bottom: 1.6rem;
		}
		.preview + .preview {
			padding-top: 1.6rem;
		}
		.preview h2 {
			font-size: 1.13rem;
		}
		.excerpt {
			clear: both;
			padding-top: 0.85rem;
			-webkit-line-clamp: 3;
			line-clamp: 3;
		}
		.preview .byline {
			margin-bottom: 0;
		}
		.search input[type='search'] {
			flex-basis: 100%;
		}
		.search select {
			max-width: 100%;
		}
	}
</style>
