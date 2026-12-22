import { afterEach, expect, it, vi } from 'vitest';
import { generateLocalImage, imageTurn, type ImageRequest } from './localImages';
import { branch, type History } from '../encryption/history';

vi.mock('$lib/constants', () => ({ WEBUI_API_BASE_URL: '/api/v1' }));
const request: ImageRequest = { model: 'auto', size: 512, prompt: '森の灯台' };

afterEach(() => {
	vi.unstubAllGlobals();
});

it.each([undefined, 'proof'])(
	'sends only the explicit request with the current proof %s',
	async (proof) => {
		const signal = new AbortController().signal;
		const send = vi.fn(
			async () =>
				new Response('image', {
					headers: { 'Content-Type': 'image/png', 'X-Image-Model': 'flux' }
				})
		);
		vi.stubGlobal('fetch', send);
		vi.stubGlobal('localStorage', { token: 'test' });
		const result = await generateLocalImage({ ...request, questionId: 'private' }, signal, proof);
		expect(result.model).toBe('flux');
		expect(result.file.type).toBe('image/png');
		expect(send).toHaveBeenCalledWith('/api/v1/vault/local-images', {
			method: 'POST',
			credentials: 'same-origin',
			headers: { 'Content-Type': 'application/json' },
			signal,
			cache: 'no-store',
			redirect: 'error',
			body: JSON.stringify({ ...request, proof })
		});
	}
);

it('rejects denied, malformed and cancelled results before storage', async () => {
	vi.stubGlobal('localStorage', { token: 'test' });
	const task = new AbortController();
	vi.stubGlobal('fetch', async () =>
		Response.json({ detail: '権限がありません。' }, { status: 403 })
	);
	await expect(generateLocalImage(request, task.signal)).rejects.toThrow('権限がありません。');
	vi.stubGlobal('fetch', async () => Response.json({}));
	await expect(generateLocalImage(request, task.signal)).rejects.toThrow('生成結果');
	task.abort();
	await expect(generateLocalImage(request, task.signal)).rejects.toMatchObject({
		name: 'AbortError'
	});
});

it('keeps earlier images and branches through retries and edited prompts', () => {
	const source: History = { messages: {}, currentId: null };
	const file = { id: 'test', name: 'generated.png' };
	const turn = { ...request, model: 'flux' as const };
	const first = imageTurn(source, turn, file, 'chat');
	const questionId = branch(first)[0].id;
	const alternate = imageTurn(first, { ...turn, questionId, model: 'anima' }, file, 'chat');
	const edited = imageTurn(alternate, { ...turn, questionId, prompt: '海辺の灯台' }, file, 'chat');
	expect(source.messages).toEqual({});
	expect(first.messages[questionId].childrenIds).toEqual([first.currentId]);
	expect(edited.messages[questionId].childrenIds).toEqual([first.currentId, alternate.currentId]);
	expect(branch(edited)[0].content).toBe('海辺の灯台');
	expect(branch(edited, alternate.currentId)[1].localImage?.model).toBe('anima');
	expect(branch(edited, first.currentId)[1].files).toEqual([file]);
	expect(branch(edited, first.currentId)[1].content).toContain('FLUX.2 Klein 4B');
	expect(() => imageTurn(source, { ...turn, questionId }, file, 'chat')).toThrow();
});
