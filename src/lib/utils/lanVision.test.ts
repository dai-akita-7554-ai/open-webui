import { expect, it } from 'vitest';
import { branch, type ChatMessage } from '../encryption/history';
import { priorImages, imageName, maxImages } from './lanVision';

it('replays only the last available images on the selected path, preserving order and text', () => {
	const turn = (id: string, parentId: string | null, role = 'user'): ChatMessage => ({
		id,
		parentId,
		role,
		content: id,
		childrenIds: [],
		files: [{ id }]
	});
	const messages = {
		a: turn('a', null),
		b: turn('b', 'a'),
		c: turn('c', 'b', 'assistant'),
		d: turn('d', 'b'),
		e: turn('e', 'c'),
		f: { ...turn('f', 'e'), pythonMode: true }
	};
	const chain = branch({ messages, currentId: 'f' });
	const files = Object.keys(messages).map((id) => ({ id, label: id + '.PNG' }));
	const selected = (n: number) => priorImages(chain, files, n).map((x) => x.id);
	expect(selected(4)).toEqual(['a', 'b', 'e']);
	expect(selected(2)).toEqual(['b', 'e']);
	expect(selected(0)).toEqual([]);
	files.pop();
	files.pop();
	expect(selected(3)).toEqual(['a', 'b']);
	expect(imageName('photo.jpeg.txt')).toBe(false);
});

it('uses only spare slots from the 32-image request for history', () => {
	expect(maxImages).toBe(32);
	const files = Array.from({ length: 33 }, (_, i) => ({ id: String(i), label: i + '.jpg' }));
	const message: ChatMessage = {
		id: 'question',
		role: 'user',
		content: 'look',
		parentId: null,
		childrenIds: [],
		files
	};
	expect(priorImages([message], files, maxImages - 1).map((ref) => ref.id)).toEqual(
		files.slice(2).map((file) => file.id)
	);
});
