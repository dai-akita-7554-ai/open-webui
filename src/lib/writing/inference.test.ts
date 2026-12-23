import { beforeEach, expect, it, vi } from 'vitest';
import { vaultRequest } from '$lib/apis/vault';
import type { Unlock } from '$lib/encryption/vault';
import { styleAnswer } from './inference';
import { loadProfiles } from './storage';

vi.mock('$lib/apis/vault', () => ({ vaultRequest: vi.fn() }));
vi.mock('$lib/stores/session', () => ({ captureSession: () => () => true }));
vi.mock('./storage', () => ({ loadProfiles: vi.fn() }));

const profile = { id: 'one', name: '文体', description: '', rules: '丁寧に', samples: ['例文です．'] };
const session = { owner: 'test', proof: 'synthetic' } as Unlock;
const context = { owner: session.owner, model: 'local', session };
const answer = '90分です。';
const run = (signal = new AbortController().signal) =>
	styleAnswer(context, profile.id, answer, 'reply', signal);

beforeEach(() => {
	vi.resetAllMocks();
	vi.mocked(loadProfiles).mockResolvedValue({ owner: session.owner, profiles: [profile], revision: 1 });
});

it('sends the completed answer and references without conversation history', async () => {
	vi.mocked(vaultRequest).mockResolvedValue({ content: '90分です．' });
	expect(await run()).toBe('90分です．');
	expect(vaultRequest).toHaveBeenCalledWith(
		'writing/restyle',
		'POST',
		{
			owner: session.owner,
			proof: session.proof,
			model: 'local',
			answer_id: 'reply',
			answer,
			rules: profile.rules,
			samples: profile.samples
		},
		expect.any(AbortSignal)
	);
});

it('skips standard, internal markup, overlong replies, missing profiles and changed owners', async () => {
	for (const [id, text] of [
		['', answer],
		['one', '<details type="reasoning">hidden</details>' + answer],
		['one', '長'.repeat(32001)]
	]) {
		expect(await styleAnswer(context, id, text, 'reply', new AbortController().signal)).toBe(text);
	}
	expect(loadProfiles).not.toHaveBeenCalled();
	vi.mocked(loadProfiles).mockResolvedValueOnce({ owner: 'other', profiles: [profile], revision: 1 });
	expect(await run()).toBe(answer);
	vi.mocked(loadProfiles).mockResolvedValueOnce({ owner: session.owner, profiles: [], revision: 2 });
	expect(await run()).toBe(answer);
	expect(vaultRequest).not.toHaveBeenCalled();
});

it('keeps the original on failure and propagates an explicit cancellation', async () => {
	vi.mocked(loadProfiles).mockRejectedValueOnce(new Error('unavailable'));
	expect(await run()).toBe(answer);
	vi.mocked(vaultRequest).mockRejectedValueOnce(new Error('timeout'));
	expect(await run()).toBe(answer);
	const stop = new AbortController();
	vi.mocked(vaultRequest).mockImplementationOnce(async () => {
		stop.abort();
		throw new Error('interrupted');
	});
	await expect(run(stop.signal)).rejects.toMatchObject({ name: 'AbortError' });
});
