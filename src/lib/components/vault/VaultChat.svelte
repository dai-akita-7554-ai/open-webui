<script lang="ts">
	import { VaultReply, withMessage, type ChatDocument } from '$lib/encryption/reply';
	import WebCoverage from './WebCoverage.svelte';
	import WritingControls from '../chat/WritingControls.svelte';
	import { styleAnswer } from '$lib/writing/inference';
	import { notifyWritingFallback, type WritingFallback } from '$lib/writing/notice';
	import ServerStatus from '../common/ServerStatus.svelte';
	import { createEventDispatcher, getContext, onMount, onDestroy, tick } from 'svelte';
	import { getModels } from '$lib/apis';
	import { restoreChatModel } from '$lib/utils/lanModels';
	import { captureSession, getAccessToken } from '$lib/stores/session';
	import {
		streamAnswer,
		listRecords,
		readRecord,
		removeRecord,
		saveRecord,
		vaultRequest,
		type Entry
	} from '$lib/apis/vault';
	import { saveAttachment, readAttachment } from '$lib/encryption/attachment';
	import { encode, type Unlock } from '$lib/encryption/vault';
	import { extract, extractPdfPages, selectAttachment } from '$lib/encryption/knowledge';
	import type { ResearchInput } from '$lib/encryption/research';
	import { priorPdfs, fitPdfs, type Paper } from '$lib/encryption/pdf';
	import Knowledge from './Knowledge.svelte';
	import AnswerWait from '$lib/components/common/AnswerWait.svelte';
	import GuideLinks from '$lib/components/common/GuideLinks.svelte';
	let knowledge: Knowledge;
	let selection: string[] = [];
	import RecentChats from '../chat/RecentChats.svelte';
	import Suggestions from '../chat/Suggestions.svelte';
	import { firstNameOf, getGreeting } from '$lib/utils/greeting';
	import { resolveLocalizedPromptSuggestions } from '$lib/utils/localizedContent';
	import Magnifier from '../icons/Search.svelte';
	import { settings, user, config, WEBUI_NAME, showSettings } from '$lib/stores';
	import { WEBUI_BASE_URL } from '$lib/constants';
	import { shouldSendChat } from '$lib/utils/chatSend';
	import { toast } from 'svelte-sonner';

	import Python from './Python.svelte';
	import Plot from './Plot.svelte';
	import { pythonBlock } from '$lib/encryption/python';
	let python: Python;
	let pythonMode = false;
	import WebOffer from '../common/WebOffer.svelte';
	import { offlineIntent, searchFallback, type Choice } from '$lib/encryption/webAdvice';
	import { doiUrl, explicitDois } from '$lib/encryption/documentResearch';
	import { sourceContext, type Source, type WebState } from '$lib/encryption/web';
	let webUrls = '';
	let offer: WebOffer;
	let web: WebState = { enabled: false, remember: false };
	import Search from './Search.svelte';
	import { highlight } from '$lib/encryption/search';
	import { discard } from '$lib/encryption/cache';
	import type { Limits } from '$lib/encryption/limits';
	import { uploadLimit, within } from '$lib/encryption/operations';
	const lifetime = new AbortController();
	let task = new AbortController();
	let progress = '';
	function cancelAll() {
		lifetime.abort();
		task.abort();
		for (const turn of replies.values()) turn.task.abort();
	}
	onDestroy(cancelAll);
	let limits: Limits;
	let focusId = '';
	let focusQuery = '';
	export let session: Unlock;
	const i18n: any = getContext('i18n');
	const dispatch = createEventDispatcher();
	let entries: Entry[] = [];
	let models: { id: string; name: string; owned_by?: string }[] = [];
	let model = '';
	let query = '';
	let current: Entry;
	import { branch, branches, leafOf, type ChatMessage } from '$lib/encryption/history';
	import ImageTokenTip from '../chat/ImageTokenTip.svelte';
	import EsaControl from '../chat/EsaControl.svelte';
	let esaEnabled = false;
	import ImagePicker from '../chat/ImagePicker.svelte';
	import LocalImageButton from '../chat/LocalImageButton.svelte';
	import LocalImageDialog from '../chat/LocalImageDialog.svelte';
	import { imageTurn, type ImageResult } from '$lib/apis/localImages';
	let imageDialog: LocalImageDialog;
	let localImages = false;
	import PrivateImage from './PrivateImage.svelte';
	import {
		checkImage,
		imageName,
		imageTypes,
		inlineImage,
		priorImages
	} from '$lib/utils/lanVision';
	import { normalizeImageFile, copyToClipboard } from '$lib/utils';
	import { answerSources, webAddress } from '$lib/encryption/citations';
	import Answer from './Answer.svelte';
	import Textarea from '../common/Textarea.svelte';
	import Selector from '../common/Selector.svelte';
	import SendButton from '../chat/MessageInput/SendButton.svelte';
	import Dropdown from '../common/Dropdown.svelte';
	import DropdownMenu from '../common/DropdownMenu.svelte';
	import ChatTitle from '../layout/Sidebar/ChatTitle.svelte';
	import SearchInput from '../layout/Sidebar/SearchInput.svelte';
	import Section from '../layout/Sidebar/Section.svelte';
	import PencilSquare from '../icons/PencilSquare.svelte';
	import Sidebar from '../icons/Sidebar.svelte';
	import LockClosed from '../icons/LockClosed.svelte';
	import EllipsisHorizontal from '../icons/EllipsisHorizontal.svelte';
	import Pencil from '../icons/Pencil.svelte';
	import Trash from '../icons/Trash.svelte';
	import Plus from '../icons/Plus.svelte';
	import GlobeAlt from '../icons/GlobeAlt.svelte';
	import AdjustmentsHorizontal from '../icons/AdjustmentsHorizontal.svelte';
	import Clipboard from '../icons/Clipboard.svelte';
	import ArrowPath from '../icons/ArrowPath.svelte';
	import ChevronLeft from '../icons/ChevronLeft.svelte';
	import ChevronRight from '../icons/ChevronRight.svelte';
	import XMark from '../icons/XMark.svelte';
	import Settings from '../icons/Settings.svelte';
	import Stop from '../icons/Stop.svelte';
	let documentData: ChatDocument;
	let draft = '';
	let editing: ChatMessage | undefined;
	let editText = '';
	let renaming = '';
	let newTitle = '';
	let collapsed = false;
	let toolsOpen = false;
	// Preparation, dialogs and edits use the foreground. Once the question is
	// saved, each reply owns its stream, cancellation and encrypted write.
	let working = false;
	let replies = new Map<string, VaultReply>();
	type Notice = { error?: string; unsaved?: string; fallback?: WritingFallback };
	let notices = new Map<string, Notice>();
	$: reply = replies.get(current?.id);
	$: busy = working || !!reply;
	$: navigationLocked = working || reply?.phase === 'search';
	$: if (!working && reply?.resume) reply.resume();
	$: generating = reply?.phase === 'answer';
	$: unsaved = notices.get(current?.id)?.unsaved;
	let stopped = false;
	let canStop = false;
	let filePicker: HTMLInputElement;
	$: groups = branches(history);
	let attached: Entry[] = [];
	$: canAttach = $user?.role === 'admin' || ($user?.permissions?.chat?.file_upload ?? true);
	$: attachedImages = attached.filter((e) => imageName(e.label)).length;
	$: hasImages = attachedImages > 0;

	function checkCount(count: number) {
		if (count > limits.imageCount)
			throw Error($i18n.t('vision.count', { count: limits.imageCount }));
	}

	function addEntry(entry: Entry) {
		checkCount([...attached, entry].filter((e) => imageName(e.label)).length);
		attached = [...attached, entry];
	}
	let messagesPane: HTMLElement;
	let toolsPanel: HTMLElement;
	let dragging = false;
	$: recent = entries
		.filter((e) => e.kind === 'chat')
		.slice(0, 5)
		.map((e) => ({
			id: e.id,
			title: e.label,
			updated_at: e.updated_at ? Math.floor(e.updated_at / 1000) : undefined,
			last_read_at: e.updated_at ? Math.floor(e.updated_at / 1000) : 0
		}));
	$: suggestions = resolveLocalizedPromptSuggestions(
		$config?.default_prompt_suggestions,
		$config?.default_prompt_suggestions_i18n ?? {},
		$i18n.language,
		(key) => $i18n.t(key)
	);
	async function openSearch() {
		collapsed = false;
		if (!window.matchMedia('(min-width: 768px)').matches) showList = true;
		await tick();
		document.getElementById('search-input')?.focus();
	}
	function attachMany(list: FileList | null) {
		if (!canAttach) {
			error = $i18n.t('You do not have permission to upload files.');
			return;
		}
		const items = Array.from(list ?? []);
		if (items.length)
			void run(async () => {
				const normalized = await Promise.all(items.map(normalizeImageFile));
				checkCount(
					attached.filter((e) => imageName(e.label)).length +
						normalized.filter((file) => imageName(file.name) || file.type.startsWith('image/'))
							.length
				);
				for (const file of normalized) await attach(file);
			});
	}
	let showList = false;
	let error = '';
	const icon =
		'inline-flex shrink-0 items-center justify-center rounded-lg size-8 hover:bg-base-1000/5 dark:hover:bg-base-0/5 text-base-500 hover:text-base-800 dark:hover:text-base-100 disabled:opacity-40';
	const button =
		'rounded-xl px-3 py-2 text-sm hover:bg-base-100 dark:hover:bg-base-800 disabled:opacity-50';
	$: history = documentData?.chat?.history;
	$: messages = branch(history);
	$: files = entries.filter((e) => e.kind === 'file');
	$: inheritedPdfs = pythonMode
		? []
		: priorPdfs(messages, files, attached, documentData?.chat.files);
	$: chats = entries.filter(
		(e) => e.kind === 'chat' && e.label.toLowerCase().includes(query.toLowerCase())
	);

	async function rename(entry: Entry) {
		const title = newTitle.trim();
		if (!title || replies.has(entry.id)) return;
		if (current.id === entry.id) {
			const data = structuredClone(documentData);
			data.title = data.chat.title = title;
			await persist(data);
		} else {
			const row = await readRecord(session, entry);
			row.value.title = row.value.chat.title = title;
			const saved = await saveRecord(session, entry, row.revision, title, row.value);
			entries = entries.map((e) =>
				e === entry ? { ...entry, label: title, revision: saved.revision } : e
			);
		}
		renaming = '';
		query = '';
	}

	async function navigate(id: string) {
		const data = structuredClone(documentData);
		data.chat.history.currentId = leafOf(groups, id);
		await persist(data);
		focusId = '';
		editing = undefined;
		editText = '';
	}

	async function copy(text: string) {
		if (await copyToClipboard(text)) toast.success($i18n.t('Copied to clipboard'));
	}

	function newChat() {
		if (!model) model = models[0]?.id ?? '';
		editing = editParent = undefined;
		editText = renaming = newTitle = '';
		toolsOpen = stopped = false;
		esaEnabled = false;
		selection = [];
		pythonMode = false;
		webUrls = '';
		web = { enabled: false, remember: false };
		focusId = focusQuery = '';
		current = { id: crypto.randomUUID(), kind: 'chat', label: '', revision: 0 };
		documentData = { chat: { history: { currentId: null, messages: {} } } };
		draft = '';
		attached = [];
		showList = false;
		error = '';
	}

	async function scroll(id = current.id) {
		await tick();
		if (current.id === id && messagesPane) messagesPane.scrollTop = messagesPane.scrollHeight;
	}

	function errorText(e: unknown): string {
		if (e instanceof DOMException)
			return $i18n.t(e.name === 'TimeoutError' ? 'vault.timeout' : 'vault.invalid');
		return e instanceof Error ? e.message : $i18n.t('vault.failed');
	}

	async function focusInput() {
		await tick();
		if (
			!busy &&
			!showList &&
			!editing &&
			!toolsOpen &&
			window.matchMedia('(pointer: fine)').matches &&
			!document.querySelector('dialog[open]')
		) {
			document.getElementById('chat-input')?.focus({ preventScroll: true });
		}
	}

	async function run(action: () => Promise<void>, switching = false) {
		const active = replies.get(current.id);
		if (working || (active && (!switching || active.phase === 'search'))) return;
		error = '';
		task = new AbortController();
		working = true;
		stopped = false;
		try {
			await action();
		} catch (e) {
			if (!task.signal.aborted) error = errorText(e);
		} finally {
			working = canStop = false;
			if (switching) showNotice(current.id);
			progress = '';
			await focusInput();
		}
	}

	function showNotice(id: string) {
		const notice = notices.get(id);
		if (!notice) return;
		error = notice.error ?? '';
		if (notice.fallback) notifyWritingFallback(notice.fallback);
		if (!notice.unsaved) dismissNotice(id);
	}

	function dismissNotice(id: string) {
		notices.delete(id);
		notices = notices;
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
			}[] = await getModels(getAccessToken(), false, false, { machineId: null });
			models = available.filter((m) => !m.pipe && !m.pipeline && m.owned_by !== 'router');
			const preferred = $settings?.models?.[0];
			model = restoreChatModel(preferred ?? '', models, $config?.lan_chat_model) || models[0]?.id || '';
		});
	});

	function openChat(entry: Entry, id = '', words = '') {
		return run(() => selectChat(entry, id, words), true);
	}

	async function selectChat(entry: Entry, id: string, words: string) {
		const active = replies.get(entry.id);
		const record = active
			? { ...active.entry, value: active.document }
			: await readRecord(session, entry, task.signal);
		task.signal.throwIfAborted();
		newChat();
		current = { ...entry, revision: record.revision, label: record.label };
		documentData = record.value;
		esaEnabled = documentData.esaEnabled === true;
		selection = documentData.vaultDocuments ?? [];
		web = {
			enabled: documentData.vaultWeb?.enabled === true,
			remember:
				documentData.vaultWeb?.remember === true &&
				!!documentData.vaultWeb?.tavily === !!$config?.features?.tavily_fallback,
			tavily: !!$config?.features?.tavily_fallback
		};
		if (!active && id && documentData.chat.history.messages[id]) {
			if (!branch(documentData.chat.history).some((m) => m.id === id))
				documentData.chat.history.currentId = id;
			focusId = id;
			focusQuery = words;
		}
		const saved = documentData.chat;
		const previous = active?.model ?? saved.models?.[0] ??
			saved.history.messages[saved.history.currentId ?? '']?.model;
		if (previous) model = restoreChatModel(previous, models, $config?.lan_chat_model);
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
		canStop = true;
		if (imageName(file.name) || file.type.startsWith('image/')) {
			progress = $i18n.t('vision.loading');
			await checkImage(file, limits.imageMB, (key) => $i18n.t(key));
			if (!imageName(file.name)) {
				file = new File([file], file.name + '.' + file.type.split('/')[1], { type: file.type });
			}
		}
		addEntry(await storeFile(file));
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
		if (replies.has(entry.id)) return;
		if (!confirm($i18n.t('vault.delete') + ' ' + entry.label)) return;
		await removeRecord(session, entry);
		dismissNotice(entry.id);
		await discard(session, entry);
		entries = entries.filter((e) => e !== entry);
		attached = attached.filter((e) => e.id !== entry.id);
		if (current.id === entry.id) newChat();
	}

	async function stopReferencing(entry: Entry) {
		const data = structuredClone(documentData);
		const h = data.chat.history;
		if (!h.currentId) return;
		const leaf = h.messages[h.currentId];
		leaf.removedPdfs = [...(leaf.removedPdfs ?? []), entry.id];
		await persist(data);
	}

	async function append(
		role: string,
		content: string,
		references: Entry[] = [],
		research?: ChatMessage['research'],
		pythonCode?: string,
		parentId = documentData.chat.history.currentId,
		original?: ChatMessage
	) {
		const id = crypto.randomUUID();
		const edited = original ?? (role === 'user' ? editParent : undefined);
		const message: ChatMessage = {
			id,
			role,
			content,
			model,
			research,
			python: pythonCode,
			timestamp: Math.floor(Date.now() / 1000),
			parentId,
			...(role === 'user' ? { pythonMode, urls: webUrls } : {}),
			// Keep legacy drafts plain text when edited. New replies use the normal citation renderer.
			...(original?.writingDraft ? { writingDraft: true } : {}),
			...(original ? { model: original.model, localImage: original.localImage } : {}),
			...(edited?.removedPdfs ? { removedPdfs: edited.removedPdfs } : {}),
			childrenIds: [],
			files:
				edited?.files ??
				references.map((e) => ({
					id: e.id,
					name: e.label,
					...(role === 'user' && !attached.includes(e) ? { automatic: true } : {})
				}))
		};
		await persist(withMessage(documentData, current, message, model));
		await scroll();
	}
	async function persist(data: ChatDocument) {
		data.esaEnabled = esaEnabled;
		data.vaultWeb = { ...web };
		data.vaultDocuments = [...selection];
		await saveChat(current, data, lifetime.signal);
	}

	async function saveChat(entry: Entry, data: ChatDocument, signal: AbortSignal) {
		signal.throwIfAborted();
		const label = data.title ?? entry.label;
		const saved = await saveRecord(session, entry, entry.revision, label, data, undefined, signal);
		signal.throwIfAborted();
		const updated = { ...entry, updated_at: Date.now(), label, revision: saved.revision };
		entries = [updated, ...entries.filter((e) => e.id !== entry.id || e.kind !== 'chat')];
		if (current.id === entry.id) {
			documentData = data;
			current = updated;
		}
		return updated;
	}

	function chooseWriting(id: string) {
		void run(async () => {
			toolsOpen = false;
			const data = structuredClone(documentData);
			data.chat.writingId = id;
			if (current.revision) await persist(data);
			else documentData = data;
		});
	}

	async function webSetting(enabled: boolean) {
		web = { enabled, remember: false };
		if (current.revision) await persist(structuredClone(documentData));
	}
	async function research(
		question: string,
		choice: Choice,
		input: ResearchInput,
		signal: AbortSignal
	) {
		const urls = choice === 'offline' ? [] : webUrls.trim().split(/\s+/).filter(Boolean);
		if (urls.length > limits.pages || urls.some((u) => !/^https?:\/\//i.test(u)))
			throw new Error($i18n.t('vault.invalidUrls') + ' ' + limits.pages);
		if (choice === 'thread') web = { enabled: true, remember: false };
		return offer.collect(
			question,
			model,
			signal,
			choice === 'once' || (choice !== 'offline' && web.enabled),
			choice === 'once',
			web.remember,
			() => {
				web = { ...web, remember: true, tavily: !!$config?.features?.tavily_fallback };
			},
			urls,
			limits,
			(label) => (progress = label),
			input
		);
	}

	async function saveLocalImage(result: ImageResult) {
		if (busy || !limits || editing || result.file.size > limits.imageMB * 1e6) throw Error();
		const source = current;
		const sameSession = captureSession();
		if (!sameSession()) throw Error();
		const entry = await storeFile(result.file, true);
		if (source !== current || !sameSession()) throw Error();
		const data = { ...documentData, chat: { ...documentData.chat } };
		data.chat.history = imageTurn(
			history, result, { id: entry.id, name: entry.label }, model
		);
		data.chat.models = [model];
		data.title = data.chat.title = current.label || result.prompt.slice(0, 70);
		await persist(data);
		await scroll();
	}

	async function savePython(code: string, text: string, outputs: File[]) {
		const saved: Entry[] = [];
		for (const file of outputs) saved.push(await storeFile(file, true));
		await append('assistant', text || $i18n.t('vault.pythonDone'), saved, undefined, code);
		attached = [];
		pythonMode = false;
	}
	async function saveEdit(message: ChatMessage) {
		if (!editText.trim()) return;
		if (message.role === 'user') {
			if (draft.trim() || attached.length || webUrls.trim())
				throw Error($i18n.t('vault.draftBusy'));
			attached = references(message);
			draft = editText;
			webUrls = message.urls ?? '';
			pythonMode = message.pythonMode ?? false;
			editing = undefined;
			editText = '';
			editParent = message;
			try {
				await send();
			} finally {
				if (editParent) {
					// A failed attachment or cancelled preparation must not redirect the next send.
					editing = editParent;
					editText = draft;
					draft = webUrls = '';
					attached = [];
					editParent = undefined;
				}
			}
		} else {
			await append('assistant', editText, [], undefined, undefined, message.parentId, message);
			editing = undefined;
			editText = '';
		}
	}

	function references(message: ChatMessage) {
		return (message.files ?? []).map((ref) => {
			const entry = files.find((e) => e.id === (ref.id ?? ref.file?.id));
			if (!entry) throw Error($i18n.t('vault.missingFile'));
			return entry;
		});
	}

	let editParent: ChatMessage | undefined;
	async function imagePart(file: File) {
		if (!imageTypes.includes(file.type) || file.size > limits.imageMB * 1e6)
			throw Error($i18n.t('vision.invalid'));
		progress = $i18n.t('vision.loading');
		if (file.size > 8_000_000) progress = $i18n.t('vision.reading');
		const image = await inlineImage(file, session.proof, task.signal);
		const data = encode(new Uint8Array(await image.arrayBuffer()));
		task.signal.throwIfAborted();
		return {
			type: 'image_url' as const,
			image_url: { url: 'data:' + image.type + ';base64,' + data }
		};
	}

	async function send(retry?: ChatMessage) {
		if (retry?.localImage || notices.get(current.id)?.unsaved) return;
		let question = retry?.content ?? draft;
		if (typeof question !== 'string') throw Error($i18n.t('vault.invalid'));
		if (!model) return;
		// Edited and regenerated questions already have the original inputs, including
		// the PDFs referenced at that point. Never inherit files from later turns.
		const inputs = retry
			? references(retry)
			: editParent
				? attached
				: [...attached, ...inheritedPdfs];
		const codeMode = retry ? retry.pythonMode : pythonMode;
		if (!question.trim()) {
			if (codeMode || !inputs.some((e) => imageName(e.label))) return;
			question = $i18n.t('vision.describe');
		}
		if (!codeMode) checkCount(inputs.filter((e) => imageName(e.label)).length);
		const parentId = retry ? retry.parentId : editParent ? editParent.parentId : history.currentId;
		const previous = branch(history, parentId);
		focusId = '';
		canStop = true;
		toolsOpen = false;
		async function saveQuestion(evidence?: ChatMessage['research']) {
			task.signal.throwIfAborted();
			if (retry) return;
			canStop = false;
			await append('user', question, evidence ? inputs : attached, evidence, undefined, parentId);
			editParent = undefined;
			webUrls = draft = '';
			attached = [];
		}
		const style = documentData.chat.writingId;
		const sameSession = captureSession();
		// Only signal presence. Keep names and file contents out of guide classification.
		const hasAttachments = inputs.length > 0;
		// Resolve help before external searches or opening selected private material.
		if (
			(!retry || (!retry.research && hasAttachments)) &&
			(esaEnabled || web.enabled || webUrls.trim() || selection.length || inputs.length || codeMode)
		) {
			const { content } = await vaultRequest<{ content: string }>(
				'infer',
				'POST',
				{
					proof: session.proof,
					model,
					purpose: 'guide',
					has_attachments: hasAttachments,
					messages: [{ role: 'user', content: question }]
				},
				task.signal
			);
			if (content) {
				await saveQuestion();
				await append('assistant', content, [], undefined, undefined, retry?.id);
				return;
			}
		}
		if (hasAttachments && !canAttach)
			throw Error($i18n.t('You do not have permission to upload files.'));
		let choice: Choice = 'skip';
		const privateInput =
			esaEnabled || !!(hasAttachments || selection.length || webUrls.trim() || codeMode);
		if (!retry) {
			if (offlineIntent(question)) choice = 'offline';
			else if (!web.enabled && !codeMode) {
				const doiUrls = webUrls.trim().split(/\s+/).some(doiUrl);
				if (!webUrls.trim() || doiUrls || explicitDois(question).length) {
					choice = await offer.decide(
						doiUrls ? question + '\n' + webUrls : question,
						model,
						privateInput,
						task.signal
					);
					task.signal.throwIfAborted();
				}
			}
		}
		const parts: [
			{ type: 'text'; text: string },
			...{ type: 'image_url'; image_url: { url: string } }[]
		] = [{ type: 'text', text: question }];
		if (codeMode) {
			parts[0].text +=
				'\nWrite a single fenced python code block to perform the task in Pyodide. Inputs in /input: ' +
				JSON.stringify(inputs.map((f) => f.label)) +
				'. Use numpy, scipy, pandas, matplotlib (Agg), openpyxl or standard library. Save outputs to /output. Show the code, do not claim to have run it.';
		}
		const documents: Source[] = [];
		const papers: Paper[] = [];
		const researchInput: ResearchInput = {
			documents: [],
			history: previous.map((m) => m.content).filter((c) => typeof c === 'string')
		};
		let hasPdf = false;
		const fullAttachments = new Map<string, string>();
		for (const entry of codeMode ? [] : inputs) {
			const file = await readAttachment(session, entry, task.signal);
			task.signal.throwIfAborted();
			if (imageTypes.includes(file.type)) {
				parts.push(await imagePart(file));
			} else {
				progress = file.name;
				const saved = retry?.research?.sources.find((s) => s.pdf && s.attachmentId === entry.id);
				const isPdf = file.type === 'application/pdf' || /\.pdf$/i.test(file.name);
				hasPdf ||= isPdf || !!saved;
				// Legacy regenerations keep the previous chunking, sources and numbering.
				if (saved || (!retry && isPdf)) {
					const pages = await within(limits.extractSeconds, task.signal, (s) =>
						extractPdfPages(file, s)
					);
					if (!pages.some(Boolean)) throw Error($i18n.t('vault.unsupported'));
					const source = saved ?? {
						title: entry.label,
						url: '',
						text: '',
						attachmentId: entry.id,
						pdf: { partial: true }
					};
					papers.push({ source, pages });
					if (!retry)
						researchInput.documents.push({
							text: pages.join('\n'),
							truncated: pages.some((p) => !p)
						});
					if (!retry) documents.push(source);
					continue;
				}
				const pages = await within(limits.extractSeconds, task.signal, (s) => extract(file, s));
				if (!pages.length) throw Error($i18n.t('vault.unsupported'));
				if (!retry) researchInput.documents.push({ text: pages.map((p) => p.text).join('\n') });
				if (pages.length > 12 || pages.reduce((n, p) => n + p.text.length, 0) > 12000) {
					if (!retry)
						documents.push(...(await selectAttachment(pages, entry.label, question, limits.topK)));
				} else {
					const text = pages.map((p) => p.text).join('\n');
					if (retry && !retry.research?.sources.some((s) => s.attachmentId === entry.id)) {
						// Older chats sent short files without numbering. Preserve their source order.
						parts[0].text += '\n\n' + text;
					} else {
						fullAttachments.set(entry.id, text);
						if (!retry)
							documents.push({
								url: '',
								title: entry.label,
								attachmentId: entry.id,
								text: text.slice(0, 1200),
								truncated: text.length > 1200
							});
					}
				}
			}
		}
		if (!retry && selection.length) {
			progress = $i18n.t('vault.knowledge');
			documents.push(...(await knowledge.lookup(question, task.signal, (v) => (progress = v))));
		}
		const prior = codeMode
			? []
			: priorImages(previous, files, limits.imageCount - (parts.length - 1));
		researchInput.images = prior.length + parts.length - 1;
		// Account for other private evidence without giving it to the search planner.
		if (selection.length)
			researchInput.history.push(
				sourceContext(
					documents.filter((d) => !d.attachmentId),
					question
				)
			);
		let evidence: NonNullable<ChatMessage['research']> = retry
			? (retry.research ?? { queries: [], sources: [] })
			: await research(question, choice, researchInput, task.signal);
		if (!retry) {
			// Plan and authorize external searches before obtaining shared evidence.
			if (esaEnabled) {
				progress = 'esa';
				const result = await vaultRequest<{ items: Source[]; summary: string; answer: string }>(
					'esa/search',
					'POST',
					{
						proof: session.proof,
						details: true,
						question: question.slice(0, 65536)
					},
					task.signal
				);
				evidence.esaSummary = result.summary;
				if (
					result.answer &&
					!web.enabled &&
					choice !== 'once' &&
					!webUrls.trim() &&
					!selection.length &&
					!hasAttachments &&
					!codeMode
				) {
					evidence.esaAnswer = result.answer;
				} else {
					documents.push(...result.items);
				}
			}
			evidence.sources = [...documents, ...evidence.sources];
		}
		// Regeneration replays the encrypted snapshot, including an empty listing.
		if (evidence.esaAnswer) {
			progress = '';
			await saveQuestion(evidence);
			await append('assistant', evidence.esaAnswer, [], undefined, undefined, retry?.id);
			return;
		}
		if (evidence.esaSummary) parts[0].text += '\n' + evidence.esaSummary;
		if (evidence.sources.some((s) => s.esa))
			parts[0].text +=
				'\nesaのコメントは記事本文と区別し、WIP・アーカイブは明示してください。根拠不足の場合は推測で補わないでください。';
		const baseQuestion = parts[0].text;
		const context: { role: string; content: string | typeof parts }[] = [];
		const analyzing = parts.length > 1 || prior.length > 0;
		for (const message of previous) {
			const { role, content } = message;
			if (!['user', 'assistant'].includes(role) || typeof content !== 'string') continue;
			const images = prior.filter((item) => item.message === message);
			if (!images.length) {
				context.push({ role, content });
				continue;
			}
			const replay: typeof parts = [{ type: 'text', text: content }];
			for (const { id } of images) {
				task.signal.throwIfAborted();
				const entry = files.find((e) => e.id === id);
				if (entry) replay.push(await imagePart(await loadFile(entry)));
			}
			context.push({ role, content: replay });
		}
		task.signal.throwIfAborted();
		async function prepareQuestion(signal: AbortSignal) {
			if (papers.length) {
				progress = $i18n.t('vault.pdfMeasuring');
				for (const { source } of papers) fullAttachments.set(source.attachmentId!, '');
				const other = sourceContext(evidence.sources, question, fullAttachments);
				const texts = await fitPdfs(
					papers,
					question,
					[
						...context.map(({ content }) =>
							typeof content === 'string' ? content : content[0].text
						),
						baseQuestion + other
					],
					prior.length + parts.length - 1,
					(text) =>
						vaultRequest('context-size', 'POST', { proof: session.proof, model, text }, signal),
					!!retry,
					$i18n.t('vault.pdfNoRoom')
				);
				for (const [id, text] of texts) fullAttachments.set(id, text);
			}
			signal.throwIfAborted();
			progress = '';
			parts[0].text =
				baseQuestion +
				(evidence.incomplete || evidence.declined
					? '\nWeb調査を一部またはすべて中止しました。未確認の範囲を明記してください。'
					: '') +
				sourceContext(evidence.sources, question, fullAttachments);
			context.push({ role: 'user', content: parts.length === 1 ? parts[0].text : parts });
		}
		await prepareQuestion(task.signal);
		await saveQuestion(evidence);
		const target = retry?.id ?? documentData.chat.history.currentId;
		if (!target) throw Error($i18n.t('vault.invalid'));
		task.signal.throwIfAborted();
		const turn = new VaultReply(current, documentData, target, model, analyzing);
		replies.set(current.id, turn);
		replies = replies;
		void scroll();
		void finishReply(turn, answer, sameSession);

		async function answer() {
			const { signal } = turn.task;
			const generate = () =>
				streamAnswer(
					{
						answer_id: turn.answerId,
						proof: session.proof,
						model: turn.model,
						messages: context,
						guide_question: question,
						web_mode: evidence.sources.some((s) => s.url && !s.esa && s.coverage !== 'unavailable')
							? 'sources'
							: choice === 'once' ||
								  choice === 'thread' ||
								  (choice !== 'offline' && turn.document.vaultWeb?.enabled)
								? 'empty'
								: 'off',
						has_attachments: hasAttachments,
						has_pdf: hasPdf
					},
					signal,
					(text) => {
						if (style || signal.aborted) return;
						turn.partial = text;
						if (current.id !== turn.entry.id) return;
						replies = replies;
						if (
							messagesPane &&
							messagesPane.scrollHeight - messagesPane.clientHeight - messagesPane.scrollTop < 96
						)
							void scroll(turn.entry.id);
					}
				);
			let content = await generate();
			signal.throwIfAborted();
			if (
				content.trim() === searchFallback &&
				!evidence.declined &&
				!retry &&
				choice === 'skip' &&
				!turn.document.vaultWeb?.enabled &&
				!evidence.sources.some((s) => s.url && !s.esa) &&
				!codeMode &&
				offer.available()
			) {
				turn.partial = '';
				const ready = turn.waitForChat();
				replies = replies;
				await ready;
				replies = replies;
				if (current.id !== turn.entry.id || !sameSession()) throw Error($i18n.t('vault.failed'));
				// Navigation stays locked while the current chat owns the consent dialog.
				choice = await offer.decide(question, turn.model, privateInput, signal, true);
				signal.throwIfAborted();
				if (choice === 'once' || choice === 'thread') {
					const added = await research(question, choice, researchInput, signal);
					evidence = structuredClone(evidence);
					evidence.declined = added.declined;
					evidence.incomplete = added.incomplete;
					evidence.sources.push(...added.sources);
					evidence.queries.push(...added.queries);
					context.pop();
					await prepareQuestion(signal);
					const data = structuredClone(turn.document);
					data.chat.history.messages[turn.target].research = evidence;
					data.vaultWeb = { ...web };
					// Finish the revision update even if Stop is pressed during the write.
					turn.entry = await saveChat(turn.entry, data, lifetime.signal);
					turn.document = data;
					signal.throwIfAborted();
					turn.answerId = crypto.randomUUID();
					turn.phase = 'answer';
					replies = replies;
					content = await generate();
				}
			}
			return content;
		}
	}

	async function finishReply(
		turn: VaultReply,
		generate: () => Promise<string>,
		sameSession: () => boolean
	) {
		const { id } = turn.entry;
		const { signal } = turn.task;
		const style = turn.document.chat.writingId;
		let content = '';
		let fallback: WritingFallback | undefined;
		try {
			content = await generate();
			if (signal.aborted || !sameSession()) return;
			if (style && !content.startsWith('【操作ガイド】') && content.trim() !== searchFallback) {
				// Stopping just the rewrite keeps the completed answer. Locking cancels the entire turn.
				const rewrite = new AbortController();
				turn.styleTask = rewrite;
				turn.answerId = crypto.randomUUID();
				replies = replies;
				try {
					const result = await styleAnswer(
						{ owner: session.owner, model: turn.model, session },
						style,
						content,
						turn.answerId,
						AbortSignal.any([signal, rewrite.signal])
					);
					content = result.content;
					fallback = result.fallback;
				} catch (e) {
					if (!rewrite.signal.aborted) throw e;
				}
				if (signal.aborted || !sameSession()) return;
			}
			turn.phase = 'saving';
			replies = replies;
			await saveChat(turn.entry, turn.withAnswer(content), signal);
			if (fallback) notices.set(id, { fallback });
			if (current.id === id) await scroll(id);
		} catch (e) {
			if (signal.aborted || !sameSession()) return;
			const unsaved = turn.phase === 'saving' ? content : undefined;
			notices.set(id, { error: errorText(e), unsaved });
		} finally {
			replies.delete(id);
			replies = replies;
			notices = notices;
			if (current.id === id && !lifetime.signal.aborted && sameSession()) {
				if (turn.phase === 'search') progress = '';
				if (!working && !signal.aborted) showNotice(id);
				await focusInput();
			}
		}
	}
</script>

<svelte:window
	on:pointerdown={(e) => {
		if (
			toolsOpen &&
			!toolsPanel?.contains(e.target as Node) &&
			!(e.target as HTMLElement)?.closest('[aria-controls="vault-tools"]') &&
			!document.querySelector('dialog[open]')
		)
			toolsOpen = false;
	}}
	on:keydown={(e) => {
		if (
			!navigationLocked &&
			!document.querySelector('dialog[open],[role=dialog]') &&
			(e.ctrlKey || e.metaKey) &&
			e.key.toLowerCase() === 'k'
		) {
			e.preventDefault();
			void openSearch();
		}
		if (e.key === 'Escape' && !document.querySelector('dialog[open]')) {
			toolsOpen = false;
			showList = false;
		}
	}}
/>
<LocalImageDialog
	bind:this={imageDialog}
	bind:available={localImages}
	context={JSON.stringify([session.owner, current?.id, history?.currentId])}
	disabled={busy || !!editing || !limits || !model}
	proof={session.proof}
	save={saveLocalImage}
/>
<WebOffer bind:this={offer} proof={session.proof} />
{#if limits}<Python
		bind:this={python}
		proof={session.proof}
		{limits}
		{files}
		{loadFile}
		save={savePython}
	/>{/if}
{#if showList}
	<button
		aria-label={$i18n.t('Close')}
		class="absolute inset-0 z-20 bg-black/30 md:hidden"
		on:click={() => (showList = false)}
	></button>
{/if}
{#if collapsed}
	<nav
		class="hidden md:flex shrink-0 w-[2.625rem] flex-col items-center gap-1 border-e border-base-100 dark:border-base-850 py-1 bg-base-50 dark:bg-base-950"
	>
		<button
			class={icon}
			aria-label={$i18n.t('Open Sidebar')}
			title={$i18n.t('Open Sidebar')}
			on:click={() => (collapsed = false)}><Sidebar /></button
		>
		<button
			class={icon}
			aria-label={$i18n.t('New Chat')}
			title={$i18n.t('New Chat')}
			disabled={navigationLocked}
			on:click={newChat}><PencilSquare /></button
		>
		<button
			class={icon}
			aria-label={$i18n.t('Search')}
			title={$i18n.t('Search')}
			on:click={openSearch}><Magnifier /></button
		>
		<button
			class="{icon} mt-auto"
			aria-label={$i18n.t('Settings')}
			title={$i18n.t('Settings')}
			on:click={() => dispatch('settings')}><Settings /></button
		>
	</nav>
{/if}
<aside
	class="h-full shrink-0 flex-col bg-base-50 dark:bg-base-950 border-e border-base-200/50 dark:border-base-800 w-64 max-w-[88vw] {showList
		? 'flex absolute inset-y-0 left-0 z-30 shadow-xl'
		: 'hidden'} md:static md:shadow-none {collapsed ? 'md:hidden' : 'md:flex'}"
>
	<div class="flex items-center justify-between px-3 pt-3 pb-2">
		<div class="flex min-w-0 items-center gap-2 px-1">
			<img src="{WEBUI_BASE_URL}/static/favicon.png" class="size-5 shrink-0 rounded-full" alt="" />
			<span class="truncate font-semibold" title={$WEBUI_NAME}>{$WEBUI_NAME}</span>
		</div>
		<button
			class={icon}
			aria-label={$i18n.t('Close')}
			on:click={() => {
				showList = false;
				if (window.matchMedia('(min-width: 768px)').matches) collapsed = true;
			}}><Sidebar className="size-5" /></button
		>
	</div>
	<div class="px-2">
		<button
			class="{button} flex items-center gap-2.5 w-full"
			disabled={navigationLocked}
			on:click={newChat}><PencilSquare className="size-4" />{$i18n.t('New Chat')}</button
		>
		<div class="px-2">
			<SearchInput
				localOnly
				showClearButton
				bind:value={query}
				placeholder={$i18n.t('vault.search')}
			/>
		</div>
	</div>
	{#if limits}
		<Search
			{session}
			chats={entries.filter((e) => e.kind === 'chat')}
			seconds={limits.searchSeconds}
			disabled={navigationLocked}
			jump={openChat}
		/>
	{/if}
	<div class="overflow-y-auto flex-1 min-h-0 px-1.5 text-sm">
		<Section id="vault-chats" name={$i18n.t('Chats')} dragAndDrop={false}>
			{#each chats as entry (entry.id)}
				{@const running = replies.get(entry.id)}
				{@const notice = notices.get(entry.id)}
				<div
					class="flex w-full items-center rounded-xl px-2 py-0.5 hover:bg-base-200/60 dark:hover:bg-base-800/60 {current?.id ===
					entry.id
						? 'bg-base-200/80 dark:bg-base-800'
						: ''}"
				>
					{#if renaming === entry.id}
						<form
							class="flex gap-1 min-w-0"
							on:submit|preventDefault={() => run(() => rename(entry))}
						>
							<input
								class="min-w-0 flex-1 bg-transparent"
								autocomplete="off"
								spellcheck={false}
								aria-label={$i18n.t('Rename')}
								maxlength="160"
								bind:value={newTitle}
								on:keydown={(e) => {
									if (e.key === 'Escape') renaming = '';
								}}
							/>
							<button class="text-xs" disabled={busy || !newTitle.trim()}>{$i18n.t('Save')}</button>
							<button type="button" aria-label={$i18n.t('Cancel')} on:click={() => (renaming = '')}
								><XMark /></button
							>
						</form>
					{:else}
						<button
							class="flex min-w-0 flex-1 items-center gap-1.5 py-1.5"
							disabled={navigationLocked}
							title={entry.label}
							on:click={() => openChat(entry)}
						>
							<ChatTitle title={entry.label} />
							{#if running?.phase === 'waiting'}
								<span
									data-testid="vault-awaiting"
									class="shrink-0 text-xs text-amber-700 dark:text-amber-400"
								>
									{$i18n.t('Waiting for you')}
								</span>
							{:else if running}
								<span
									data-testid="vault-generating"
									class="flex shrink-0 items-center gap-1 text-xs text-teal-700 dark:text-teal-400"
								>
									<span class="size-1.5 rounded-full bg-current motion-safe:animate-pulse"></span>
									{$i18n.t('Generating')}
								</span>
							{:else if notice}
								<span class="shrink-0 text-xs text-amber-700 dark:text-amber-400">
									{$i18n.t(notice.error ? 'Error' : 'Warning')}
								</span>
							{/if}
						</button>
						<Dropdown align="end" closeOnSelect>
							<button
								class={icon}
								disabled={busy || !!running || !!notice?.unsaved}
								aria-label={$i18n.t('More')}><EllipsisHorizontal /></button
							>
							<DropdownMenu slot="content" className="min-w-36">
								<button
									disabled={busy || !!running || !!notice?.unsaved}
									on:click={async () => {
										renaming = entry.id;
										newTitle = entry.label;
										await tick();
										document
											.querySelector<HTMLInputElement>('aside form input[maxlength="160"]')
											?.select();
									}}><Pencil />{$i18n.t('Rename')}</button
								>
								<button
									class="text-red-500"
									disabled={busy || !!running || !!notice?.unsaved}
									on:click={() => run(() => erase(entry))}><Trash />{$i18n.t('Delete')}</button
								>
							</DropdownMenu>
						</Dropdown>
					{/if}
				</div>
			{/each}
		</Section>
		{#if files.length}
			<Section id="vault-files" name={$i18n.t('Files')} dragAndDrop={false}>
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
							disabled={busy ||
								!canAttach ||
								attached.includes(entry) ||
								inheritedPdfs.includes(entry)}
							on:click={() => {
								void run(async () => {
									addEntry(entry);
									showList = false;
								});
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
			</Section>
		{/if}
	</div>
	<div class="p-2 border-t border-base-200/60 dark:border-base-800">
		<Dropdown side="top" closeOnSelect>
			<button
				class="flex items-center gap-2.5 rounded-xl p-2 hover:bg-base-200/70 dark:hover:bg-base-800 w-full text-sm"
			>
				<span class="flex size-7 items-center justify-center rounded-full bg-teal-700 text-white"
					>{Array.from($user?.name ?? '?')[0]}</span
				>
				<span class="truncate flex-1 text-start">{$user?.name}</span><EllipsisHorizontal />
			</button>
			<DropdownMenu slot="content" className="min-w-52">
				<button disabled={busy || replies.size > 0} on:click={() => dispatch('rotate')}
					><LockClosed />{$i18n.t('vault.rotate')}</button
				>
				{#if $user?.role === 'admin'}
					<button on:click={() => showSettings.set('admin:users')}>
						{$i18n.t('User Management')}
					</button>
				{/if}
				<button on:click={() => dispatch('settings')}><Settings />{$i18n.t('Settings')}</button>
				<hr />
				<button
					on:click={() => {
						cancelAll();
						dispatch('signout');
					}}>{$i18n.t('Sign Out')}</button
				>
			</DropdownMenu>
		</Dropdown>
	</div>
</aside>

<main
	class="min-w-0 flex-1 flex flex-col h-full relative"
	on:dragover={(e) => {
		if (e.dataTransfer?.types.includes('Files')) {
			e.preventDefault();
			dragging = !busy;
		}
	}}
	on:dragleave={(e) => {
		if (!(e.relatedTarget instanceof Node) || !e.currentTarget.contains(e.relatedTarget))
			dragging = false;
	}}
	on:drop|preventDefault={(e) => {
		dragging = false;
		if (!busy) attachMany(e.dataTransfer?.files ?? null);
	}}
>
	{#if dragging}<div
			class="pointer-events-none absolute inset-3 z-30 grid place-items-center border-2 border-dashed rounded-3xl bg-base-100/90 dark:bg-base-900/90"
		>
			{$i18n.t('vault.attach')}
		</div>{/if}
	<header class="flex flex-wrap items-center justify-end px-3 py-2 gap-2">
		<div class="flex items-center gap-1 md:hidden">
			<button
				class={icon}
				aria-label={$i18n.t('Chats')}
				on:click={() => {
					if (window.matchMedia('(min-width: 768px)').matches) collapsed = false;
					else showList = true;
				}}><Sidebar className="size-5" /></button
			>
			<button
				class={icon}
				disabled={navigationLocked}
				aria-label={$i18n.t('New Chat')}
				on:click={newChat}><PencilSquare className="size-5" /></button
			>
		</div>
		<div
			class="flex-1 max-w-max lg:min-w-16 truncate text-sm text-base-600 dark:text-base-300 bg-base-50 dark:bg-base-850 px-3 py-1.5 rounded-lg"
		>
			{current?.label || $i18n.t('New Chat')}
		</div>
		<div class="ml-auto flex items-center gap-1 shrink-0">
			{#if $user}
				<ServerStatus owner={$user.id} />
			{/if}
		</div>
		<button
			class="{button} shrink-0 inline-flex items-center gap-1.5 text-base-500 whitespace-nowrap"
			title={$i18n.t('vault.title')}
			aria-label={$i18n.t('vault.lock')}
			on:click={() => {
				cancelAll();
				dispatch('lock');
			}}
			><LockClosed /><span class="hidden sm:inline text-xs"
				>{$i18n.t('vault.title')} ·
			</span>{$i18n.t('vault.lock')}</button
		>
	</header>
	<div
		class="{messages.length ? 'flex-1' : 'hidden'} min-h-0 overflow-y-auto"
		bind:this={messagesPane}
	>
		<div class="max-w-3xl mx-auto px-4 py-5 space-y-6">
			{#each messages as message, mi (message.id)}
				{@const mine = message.role === 'user'}
				{@const siblings = groups.get(message.parentId ?? null) ?? []}
				{@const index = siblings.indexOf(message.id)}
				{@const text =
					typeof message.content === 'string' ? message.content : JSON.stringify(message.content)}
				<article class="group" data-role={message.role}>
					{#if !mine}<div class="font-medium text-sm mb-2">
							{models.find((m) => m.id === message.model)?.name || message.model || model}
						</div>{/if}
					<div
						class={mine
							? 'ml-auto bg-base-100 dark:bg-base-800 rounded-3xl px-4 py-2.5 w-fit max-w-[90%]'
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
											>{#if webAddress(source.url)}
												<a
													href={webAddress(source.url)}
													class="underline"
													rel="noopener noreferrer nofollow"
													target="_blank"
													referrerpolicy="no-referrer"
													data-sveltekit-preload-data="off"
													data-sveltekit-preload-code="off"
													title={[source.title, source.url].join('\n')}
													>[{i + 1}] {source.title || source.url}</a
												>
											{:else}[{i + 1}] {source.title}{/if}
											<WebCoverage {source} />
											{!source.coverage && !source.failed && source.truncated ? '…' : ''}</summary
										>
										{#if webAddress(source.url)}
											<a
												class="underline break-all"
												rel="noopener noreferrer"
												referrerpolicy="no-referrer"
												target="_blank"
												href={webAddress(source.url)}
												data-sveltekit-preload-data="off"
												data-sveltekit-preload-code="off">{source.url}</a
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
										(messages[mi - 1]?.files ?? [])
											.filter((f) => !f.automatic)
											.map((f) => f.id || f.file?.id || '')
									)}>{$i18n.t('vault.review')}</button
							>
						{/if}
						{#each message.files ?? [] as file}
							{@const entry = files.find((e) => e.id === (file.id ?? file.file?.id))}
							{@const coverage = message.research?.sources.find(
								(s) => s.pdf && s.attachmentId === (file.id ?? file.file?.id)
							)?.pdf}
							{#if entry && (message.role === 'user' || message.localImage) && imageName(entry.label)}
								{#key entry.id}<PrivateImage {entry} {loadFile} proof={session.proof} />{/key}
							{:else if entry && message.python && /\.png$/i.test(entry.label)}
								{#key entry.id}<Plot {entry} {loadFile} />{/key}
							{/if}
							{#if coverage}
								<div class="flex items-center gap-2 mb-2 text-sm">
									<button
										class="truncate underline"
										disabled={!entry}
										on:click={() => entry && run(() => download(entry))}
										>{entry?.label ?? file.name}</button
									>
									<span
										data-testid="vault-pdf-status"
										class="shrink-0 text-xs font-medium {coverage.partial
											? 'text-amber-700 dark:text-amber-300'
											: 'text-base-600 dark:text-base-300'}"
										title={$i18n.t(coverage.partial ? 'vault.pdfPartialHint' : 'vault.pdfFullHint')}
										>{$i18n.t(coverage.partial ? 'vault.pdfPartial' : 'vault.pdfFull')}</span
									>
								</div>
							{:else if entry}<button
									class="underline text-sm block mb-2"
									on:click={() => run(() => download(entry))}>{entry.label}</button
								>{/if}
						{/each}
						<div data-found={focusId === message.id ? 'yes' : undefined} class="break-words">
							{#if editing?.id === message.id}
								<Textarea
									bind:value={editText}
									autocomplete="off"
									spellcheck={false}
									maxSize={340}
									ariaLabel={$i18n.t('Edit')}
									className="resize-none w-full rounded-xl p-3 bg-base-50 dark:bg-base-850 min-w-[min(16rem,55vw)]"
								/>
								<div class="flex justify-end gap-2">
									<button
										class={button}
										disabled={busy}
										on:click={() => {
											editing = undefined;
											editText = '';
										}}>{$i18n.t('Cancel')}</button
									>
									<button
										class="{button} font-semibold"
										disabled={busy || !!unsaved || !editText.trim()}
										on:click={() => run(() => saveEdit(message))}
										>{$i18n.t(mine ? 'vault.saveSend' : 'Save')}</button
									>
								</div>
							{:else if focusId === message.id}
								<div class="whitespace-pre-wrap">
									{#each highlight(text, focusQuery) as part}{#if part.hit}<mark>{part.text}</mark
											>{:else}{part.text}{/if}{/each}
								</div>
								<button class="text-xs underline" on:click={() => (focusId = '')}
									>{$i18n.t('Close')}</button
								>
							{:else if !mine && !message.writingDraft}
								<Answer
									id={message.id}
									content={text}
									sources={answerSources(message, history)}
									markdown={$settings?.renderMarkdownInAssistantMessages ?? true}
								/>
							{:else}
								<div dir="auto" class="whitespace-pre-wrap">{text}</div>
							{/if}
						</div>
						{#if !mine}<GuideLinks content={message.content} />{/if}
					</div>
					<div class="flex items-center mt-1 {mine ? 'justify-end' : ''}">
						{#if siblings.length > 1}
							<button
								class={icon}
								disabled={busy || index <= 0}
								aria-label={$i18n.t('Previous')}
								on:click={() => run(() => navigate(siblings[index - 1]))}><ChevronLeft /></button
							>
							<span class="text-xs text-base-500">{index + 1} / {siblings.length}</span>
							<button
								class={icon}
								disabled={busy || index >= siblings.length - 1}
								aria-label={$i18n.t('Next')}
								on:click={() => run(() => navigate(siblings[index + 1]))}><ChevronRight /></button
							>
						{/if}
						<button
							class={icon}
							title={$i18n.t('Copy')}
							aria-label={$i18n.t('Copy')}
							on:click={() => copy(text)}><Clipboard /></button
						>
						{#if typeof message.content === 'string'}
							<button
								class={icon}
								disabled={busy || !!unsaved}
								title={$i18n.t('Edit')}
								aria-label={$i18n.t('Edit')}
								on:click={() => {
									if (mine && message.localImage) {
										void imageDialog.open(message);
										return;
									}
									editing = message;
									editText = text;
								}}><Pencil /></button
							>
						{/if}
						{#if (!mine && messages[mi - 1]?.role === 'user') || (mine && mi === messages.length - 1 && !generating)}
							<button
								class={icon}
								disabled={busy || !!unsaved || !model || !!editing}
								title={$i18n.t('Regenerate')}
								aria-label={$i18n.t('Regenerate')}
								on:click={() => {
									const question = mine ? message : messages[mi - 1];
									if (question.localImage) {
										void imageDialog.open({
											...question,
											localImage: message.localImage ?? question.localImage
										});
									} else void run(() => send(question));
								}}
								><ArrowPath /></button
							>
						{/if}
					</div>
				</article>
			{/each}
			{#if reply && generating}
				<div class="font-medium text-sm">{models.find((m) => m.id === model)?.name || model}</div>
				<div data-testid="vault-stream" class="whitespace-pre-wrap break-words">
					{#if !reply.partial}
						{#key reply.answerId}
							<AnswerWait answerId={reply.answerId}>
								{#if reply.styleTask}<span role="status" class="text-sm text-base-500"
										>文体を適用中…</span
									>
								{:else if reply.analyzing}<span role="status" class="text-sm text-base-500"
										>{$i18n.t('vision.analyzing')}</span
									>
								{:else}<span role="status" class="text-sm text-base-500"
										>{$i18n.t('vault.writing')}</span
									>{/if}
								<span class="inline-block size-2 rounded-full bg-current animate-pulse"></span>
							</AnswerWait>
						{/key}
					{:else}{reply.partial}<span
							class="inline-block size-2 rounded-full bg-current animate-pulse"
						></span>{/if}
				</div>
			{/if}
		</div>
	</div>
	<div
		class="w-full max-w-3xl mx-auto px-3 pb-3 space-y-2 {messages.length
			? 'shrink-0'
			: 'my-auto min-h-0'}"
	>
		{#if !messages.length}
			<h2 class="px-5 mx-auto max-w-xl mb-7 text-xl sm:text-2xl line-clamp-1 text-center">
				{getGreeting((key, options) => $i18n.t(key, options), firstNameOf($user?.name))}
			</h2>
		{/if}
		{#if unsaved}<div
				data-testid="vault-unsaved"
				class="max-h-36 overflow-auto break-words text-sm"
			>
				<p class="font-medium">{$i18n.t('Unsaved changes')}</p>
				<p>{$i18n.t('vault.unsaved')}</p>
				<div class="whitespace-pre-wrap">{unsaved}</div>
				<button class={button} on:click={() => copy(unsaved ?? '')}>{$i18n.t('Copy')}</button>
				<button
					class={button}
					on:click={() => {
						dismissNotice(current.id);
						error = '';
					}}>{$i18n.t('Close')}</button
				>
			</div>{/if}
		{#if error}<p role="alert" class="text-red-500 text-sm">{error}</p>
		{:else if stopped}<p role="status" class="text-sm">{$i18n.t('vault.stopped')}</p>
		{:else if busy && !generating}<p role="status" class="text-sm">
				{$i18n.t('vault.working')}
				{progress}
			</p>
		{:else if !model && !busy}
			<p class="text-sm">{$i18n.t(models.length ? 'Select a model' : 'vault.noModel')}</p>
		{/if}
		<div
			class="relative rounded-[1.65rem] border border-base-200 dark:border-base-700 bg-base-0 dark:bg-base-850 shadow-[0_4px_18px_rgba(0,0,0,0.065)] px-2 py-2"
		>
			<div
				class="{toolsOpen ? 'flex' : 'hidden'} absolute {messages.length
					? 'bottom-full mb-2 max-h-[45dvh]'
					: 'top-full mt-1 max-h-[38dvh]'} start-0 z-10 flex-col gap-3 w-80 max-w-full overflow-y-auto bg-base-0 dark:bg-base-850 rounded-2xl shadow-lg border border-base-200 dark:border-base-700 text-sm p-4 items-start"
				id="vault-tools"
				bind:this={toolsPanel}
				data-testid="vault-tools"
			>
				<button
					class="absolute top-2 end-2"
					aria-label={$i18n.t('Close')}
					on:click={() => (toolsOpen = false)}><XMark /></button
				>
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
					{$i18n.t('vault.webWithPages')}</label
				>
				<details class="min-w-0 flex-auto">
					<summary class="cursor-pointer"
						>{$i18n.t('vault.urls')}{webUrls.trim() ? ' ✓' : ''}</summary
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
			{#key current?.id + '/' + history?.currentId}
				<ImageTokenTip newChat={!messages.length} count={pythonMode ? 0 : attachedImages} />
			{/key}
			{#if inheritedPdfs.length}
				<div class="flex items-center gap-2 overflow-x-auto px-2 pt-2 text-xs">
					<span class="shrink-0 text-base-500">{$i18n.t('vault.pdfAuto')}</span>
					{#each inheritedPdfs as entry (entry.id)}
						<button
							data-testid="vault-pdf-remove"
							class="flex items-center gap-1 shrink-0 max-w-[75%] rounded-xl bg-base-100 dark:bg-base-800 px-2 py-1.5"
							disabled={busy || !!editing}
							aria-label={$i18n.t('vault.pdfRemove', { name: entry.label })}
							title={$i18n.t('vault.pdfRemove', { name: entry.label })}
							on:click={() => run(() => stopReferencing(entry))}
							><span class="truncate">{entry.label}</span><span aria-hidden="true">×</span></button
						>
					{/each}
				</div>
			{/if}
			{#if attached.length}
				<div class="flex items-center gap-2 overflow-x-auto px-2 pt-2">
					{#each attached as entry (entry.id)}
						{#if imageName(entry.label)}
							<div class="relative shrink-0">
								<PrivateImage {entry} {loadFile} proof={session.proof} compact />
								<button
									type="button"
									class="absolute -right-1 -top-1 size-5 rounded-full bg-base-900 text-white text-sm"
									disabled={busy}
									aria-label={$i18n.t('Remove image')}
									title={entry.label}
									on:click={() => (attached = attached.filter((e) => e.id !== entry.id))}>×</button
								>
							</div>
						{:else}
							<button
								class="{button} max-w-full truncate"
								disabled={busy}
								on:click={() => (attached = attached.filter((e) => e !== entry))}
								>{entry.label} ×</button
							>
						{/if}
					{/each}
				</div>
			{/if}
			<form
				on:paste={(e) => {
					if (e.clipboardData?.files.length && !busy) {
						e.preventDefault();
						attachMany(e.clipboardData.files);
					}
				}}
				on:submit|preventDefault={() => run(() => send())}
			>
				{#key current?.id}
					<Textarea
						id="chat-input"
						className="w-full block resize-none p-2 bg-transparent outline-hidden"
						placeholder={$i18n.t(messages.length ? 'Send a Message' : 'How can I help you today?')}
						autocomplete="off"
						spellcheck={false}
						bind:value={draft}
						maxSize={180}
						disabled={busy || !!unsaved || !!editing}
						onKeydown={(e) => {
							if (shouldSendChat(e, $settings?.ctrlEnterToSend)) {
								e.preventDefault();
								void run(() => send());
							}
						}}
					/>
				{/key}
				{#if documentData?.chat.writingId}
					<p class="mx-2 text-xs text-base-500">回答を作成してから、選んだ文体で仕上げます。</p>
				{/if}
				<EsaControl
					checked={esaEnabled}
					disabled={busy}
					change={(value) =>
						run(async () => {
							esaEnabled = value;
							if (current.revision) await persist(structuredClone(documentData));
						})}
				/>
				<div class="flex items-center gap-1.5">
					<input
						class="hidden"
						type="file"
						multiple
						bind:this={filePicker}
						disabled={busy || !canAttach}
						on:change={(event) => {
							attachMany(event.currentTarget.files);
							event.currentTarget.value = '';
						}}
					/>
					<button
						type="button"
						class={icon}
						aria-label={$i18n.t('vault.attach')}
						title={$i18n.t('vault.attach')}
						disabled={busy || !canAttach}
						on:click={() => filePicker.click()}><Plus className="size-5" /></button
					>
					<ImagePicker disabled={busy || !canAttach} pick={attachMany} />
					{#if localImages}
						<LocalImageButton disabled={busy || !!editing || !limits || !model} open={() => imageDialog.open()} />
					{/if}
					<button
						type="button"
						disabled={busy}
						class="flex items-center gap-1.5 rounded-full p-1.5 text-xs {web.enabled
							? 'text-blue-600 dark:text-blue-300 bg-blue-50 dark:bg-blue-900/40'
							: 'text-base-500'}"
						aria-label={$i18n.t('vault.webWithPages')}
						title={$i18n.t('vault.webWithPages')}
						aria-pressed={web.enabled}
						on:click={() => run(() => webSetting(!web.enabled))}
					>
						<GlobeAlt className="size-4" />{#if web.enabled}<span class="hidden sm:inline"
								>{$i18n.t('vault.web')}</span
							>{/if}
					</button>
					{#if pythonMode || selection.length || webUrls.trim()}
						<button
							class="min-w-0 truncate text-xs text-blue-600 dark:text-blue-300"
							type="button"
							on:click={() => (toolsOpen = true)}
						>
							{[
								pythonMode ? 'Python' : '',
								selection.length ? $i18n.t('vault.knowledge') + ' ' + selection.length : '',
								webUrls.trim() ? 'URL' : ''
							]
								.filter(Boolean)
								.join(' · ')}
						</button>
					{/if}
					{#if documentData && !($user?.role !== 'admin' && $user?.permissions?.chat?.temporary && $user?.permissions?.chat?.temporary_enforced)}
						<WritingControls context={{owner: session.owner, model, session}}
							selected={documentData.chat.writingId ?? ''} choose={chooseWriting} disabled={busy} />
					{/if}
					{#if models.length > 1 || (!model && models.length)}
						<fieldset
							class="ml-auto min-w-0 max-w-[10rem] sm:max-w-[13rem]"
							disabled={busy}
							aria-label={$i18n.t('Model')}
						>
							<Selector
								compact
								bind:value={model}
								items={models.map((m) => ({ value: m.id, label: m.name || m.id }))}
							/>
						</fieldset>
					{:else}<div class="ml-auto"></div>{/if}
					<button
						type="button"
						class="{icon} {toolsOpen ? 'bg-base-100 dark:bg-base-700' : ''}"
						title={$i18n.t('Tools')}
						aria-label={$i18n.t('Tools')}
						aria-expanded={toolsOpen}
						aria-controls="vault-tools"
						disabled={busy}
						on:click={() => (toolsOpen = !toolsOpen)}
						><AdjustmentsHorizontal className="size-5" /></button
					>
					<div class="flex items-center">
						{#if busy}
							<button
								type="button"
								disabled={reply ? reply.phase === 'saving' || working : !canStop}
								class="bg-base-900 dark:bg-base-50 text-base-0 dark:text-base-900 rounded-full p-2 disabled:opacity-40"
								aria-label={$i18n.t('vault.stop')}
								title={$i18n.t('vault.stop')}
								on:click={() => {
									(reply?.styleTask ?? reply?.task ?? task).abort();
									stopped = true;
								}}><Stop /></button
							>
						{:else}
							<SendButton
								disabled={!!unsaved ||
									!model ||
									(!draft.trim() && (!hasImages || pythonMode)) ||
									!!editing}
							/>
						{/if}
					</div>
				</div>
			</form>
		</div>
		{#if !messages.length}
			<div class="mx-auto max-w-2xl px-5 pt-5 min-h-44 max-h-48 overflow-auto max-[40rem]:min-h-0">
				{#if recent.length}
					<RecentChats
						chats={recent}
						onOpen={(id) => {
							const entry = entries.find((e) => e.kind === 'chat' && e.id === id);
							if (entry) void openChat(entry);
						}}
					/>
				{:else if !busy}
					<Suggestions
						suggestionPrompts={suggestions}
						inputValue={draft}
						onSelect={(event) => {
							draft = event.data;
							tick().then(() => document.getElementById('chat-input')?.focus());
						}}
					/>
				{/if}
			</div>
		{/if}
		<p class="text-xs text-center text-base-500">{$i18n.t('vault.inference')}</p>
	</div>
</main>
