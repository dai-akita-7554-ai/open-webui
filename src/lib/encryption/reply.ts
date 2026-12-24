import type { Entry } from '$lib/apis/vault';
import type { ChatMessage, History } from './history';
import type { WebState } from './web';

export type ChatDocument = {
	vaultWeb?: WebState;
	esaEnabled?: boolean;
	vaultDocuments?: string[];
	title?: string;
	chat: {
		writingId?: string;
		history: History;
		title?: string;
		models?: string[];
		files?: ChatMessage['files'];
	};
};

export function withMessage(
	document: ChatDocument,
	entry: Entry,
	message: ChatMessage,
	model: string
) {
	const data = structuredClone(document);
	const history = data.chat.history;
	const parent = message.parentId ? history.messages[message.parentId] : null;
	history.messages[message.id] = message;
	if (parent) parent.childrenIds = [...(parent.childrenIds ?? []), message.id];
	history.currentId = message.id;
	data.chat.models = [model];
	data.title = data.chat.title = entry.label || message.content.slice(0, 70);
	return data;
}

// Lives only in the unlocked tab. Keep the question's revision even when another
// tab edits the chat so that the server can reject a conflicting write.
export class VaultReply {
	readonly task = new AbortController();
	styleTask?: AbortController;
	answerId = crypto.randomUUID();
	partial = '';
	phase: 'answer' | 'waiting' | 'search' | 'saving' = 'answer';
	resume?: () => void;

	constructor(
		public entry: Entry,
		public document: ChatDocument,
		readonly target: string,
		readonly model: string,
		readonly analyzing: boolean
	) {}

	withAnswer(content: string) {
		return withMessage(
			this.document,
			this.entry,
			{
				id: crypto.randomUUID(),
				role: 'assistant',
				content,
				model: this.model,
				parentId: this.target,
				timestamp: Math.floor(Date.now() / 1000),
				childrenIds: [],
				files: []
			},
			this.model
		);
	}

	// A late search offer must never open over a different chat.
	async waitForChat() {
		const { signal } = this.task;
		signal.throwIfAborted();
		this.phase = 'waiting';
		await new Promise<void>((resolve) => {
			const resolveWait = () => {
				signal.removeEventListener('abort', resolveWait);
				this.resume = undefined;
				resolve();
			};
			this.resume = resolveWait;
			signal.addEventListener('abort', resolveWait, { once: true });
		});
		signal.throwIfAborted();
		this.phase = 'search';
	}
}
