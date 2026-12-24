import { describe, expect, it } from 'vitest';
import { researchFiles } from './researchFiles';

const file = (id: string) => ({ id, url: id, type: 'file', status: 'uploaded' });
const turn = (id: string) => ({ role: 'user', user_id: 'owner', files: [file(id)] });
const question = { role: 'user' };

describe('ordinary chat research inputs', () => {
	it('respects removals, branch, author and role, keeping the new attachment once', () => {
		const turns = [
			turn('removed'),
			turn('active'),
			{ ...turn('foreign'), user_id: 'someone' },
			{ ...turn('result'), role: 'assistant' },
			turn('active'),
			turn('current')
		];
		const controls = ['other-branch', 'active', 'foreign', 'result'].map(file);
		expect(researchFiles(turns, controls, 'owner').ids).toEqual(['active', 'current']);
	});

	it('uses processed URL text locally and ignores knowledge, failed uploads and image bytes', () => {
		const page = {
			status: 'uploaded',
			type: 'text',
			url: 'https://example.org/article',
			file: { data: { content: 'Page text' } }
		};
		const files = [
			page,
			{ ...file('knowledge-file'), status: 'processed' },
			{ ...file('collection'), type: 'collection' },
			{ ...file('picture'), content_type: 'image/png' },
			{ ...file('failed'), status: 'error' }
		];
		const turns = [{ role: 'user', files }, question];
		expect(researchFiles(turns, files, 'owner')).toEqual({
			ids: [],
			pages: ['Page text'],
			images: 1
		});
		expect(researchFiles(turns, [file('other')], 'owner').pages).toEqual([]);
	});
});

it('accepts a reselected own upload and temporary text while excluding knowledge and foreign files', () => {
	const files = [
		{ type: 'file', status: 'processed', user_id: 'owner', url: 'old', id: 'old' },
		{ type: 'file', status: 'processed', user_id: 'someone', url: 'foreign', id: 'foreign' },
		{ type: 'file', status: 'processed', user_id: 'owner', id: 'knowledge' },
		{ type: 'text', status: 'uploaded', itemId: 'tmp', url: '', id: 'local', content: 'local test' }
	];
	expect(researchFiles([{ role: 'user', files }], [], 'owner')).toEqual({
		ids: ['old'],
		pages: ['local test'],
		images: 0
	});
});
