import { beforeEach, expect, it, vi } from 'vitest';
import { vaultRequest } from '$lib/apis/vault';
import type { Unlock } from '$lib/encryption/vault';
import { styleAnswer } from './inference';
import { loadProfiles } from './storage';

vi.mock('$lib/apis/vault', () => ({ vaultRequest: vi.fn() }));
vi.mock('$lib/stores/session', () => ({ captureSession: () => () => true }));
vi.mock('./storage', () => ({ loadProfiles: vi.fn() }));

const profile = {
	id: 'one',
	name: '文体',
	description: '',
	rules: '丁寧に',
	samples: ['例文です．']
};
const session = { owner: 'test', proof: 'synthetic' } as Unlock;
const context = { owner: session.owner, model: 'local', session };
const answer = '90分です。';
const original = { content: answer, fallback: 'full' };
const run = (signal = new AbortController().signal) =>
	styleAnswer(context, profile.id, answer, 'reply', signal);

beforeEach(() => {
	vi.resetAllMocks();
	vi.mocked(loadProfiles).mockResolvedValue({
		owner: session.owner,
		profiles: [profile],
		revision: 1
	});
});

it('sends only the completed answer and rules for existing profiles by default', async () => {
	vi.mocked(vaultRequest).mockResolvedValue({ content: '90分です．' });
	expect(await run()).toEqual({ content: '90分です．' });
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
			use_samples: false,
			samples: []
		},
		expect.any(AbortSignal)
	);
});

it('supports saving samples before analysis and only uses them with explicit consent', async () => {
	const saved = { ...profile, rules: ' ', analysisPending: true };
	for (const flag of [{}, { useSamples: false }]) {
		vi.mocked(loadProfiles).mockResolvedValueOnce({
			owner: session.owner,
			profiles: [{ ...saved, ...flag }],
			revision: 2
		});
		expect(await run()).toEqual({ content: answer });
	}
	expect(vaultRequest).not.toHaveBeenCalled();
	vi.mocked(loadProfiles).mockResolvedValueOnce({
		owner: session.owner,
		profiles: [{ ...saved, useSamples: true }],
		revision: 3
	});
	vi.mocked(vaultRequest).mockResolvedValue({ content: '90分です．' });
	expect(await run()).toEqual({ content: '90分です．' });
	expect(vi.mocked(vaultRequest).mock.calls[0][2]).toMatchObject({
		use_samples: true,
		samples: profile.samples
	});
});

it('distinguishes an unchanged answer from a partial rewrite without modifying the text', async () => {
	vi.mocked(vaultRequest).mockResolvedValueOnce({ content: answer });
	expect(await run()).toEqual(original);
	vi.mocked(vaultRequest).mockResolvedValueOnce({ content: '90分です．', partial: true });
	expect(await run()).toEqual({ content: '90分です．', fallback: 'partial' });
});

it('skips standard, internal markup, overlong replies, missing profiles and changed owners', async () => {
	for (const [id, text] of [
		['', answer],
		['one', '<details type="reasoning">hidden</details>' + answer],
		['one', '長'.repeat(32001)]
	]) {
		expect(await styleAnswer(context, id, text, 'reply', new AbortController().signal)).toEqual({
			content: text,
			fallback: id ? 'full' : undefined
		});
	}
	expect(loadProfiles).not.toHaveBeenCalled();
	vi.mocked(loadProfiles).mockResolvedValueOnce({
		owner: 'other',
		profiles: [profile],
		revision: 1
	});
	expect(await run()).toEqual(original);
	vi.mocked(loadProfiles).mockResolvedValueOnce({
		owner: session.owner,
		profiles: [],
		revision: 2
	});
	expect(await run()).toEqual(original);
	expect(vaultRequest).not.toHaveBeenCalled();
});

it('keeps the original on failure and propagates an explicit cancellation', async () => {
	vi.mocked(loadProfiles).mockRejectedValueOnce(new Error('unavailable'));
	expect(await run()).toEqual(original);
	vi.mocked(vaultRequest).mockRejectedValueOnce(new Error('timeout'));
	expect(await run()).toEqual(original);
	const stop = new AbortController();
	vi.mocked(vaultRequest).mockImplementationOnce(async () => {
		stop.abort();
		throw new Error('interrupted');
	});
	await expect(run(stop.signal)).rejects.toMatchObject({ name: 'AbortError' });
});
