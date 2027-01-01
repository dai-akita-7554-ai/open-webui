export type ChatProfile = { id: string; vision: boolean; previous: string[] };

type ListedModel = {
	id: string;
	owned_by?: string;
	info?: { meta?: { hidden?: boolean }; base_model_id?: string | null };
	owner_id?: string;
	pipe?: unknown;
	pipeline?: unknown;
};

// Resolve a saved selection against this user's live catalog. Never rewrite a saved message.
export function restoreChatModel(
	previous: string,
	models: ListedModel[],
	profile?: ChatProfile
): string {
	if (!previous) return '';
	const original = models.find((m) => m.id === previous);
	if (original) return original.info?.meta?.hidden ? '' : previous;
	if (!profile?.previous.includes(previous)) return '';
	const current = models.find((m) => m.id === profile.id);
	if (
		!current ||
		current.owned_by !== 'openai' ||
		current.owner_id ||
		current.pipe ||
		current.pipeline ||
		current.info?.base_model_id ||
		current.info?.meta?.hidden
	)
		return '';
	return current.id;
}
