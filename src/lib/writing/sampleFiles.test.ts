import { expect, it } from 'vitest';
import { readSampleFiles } from './sampleFiles';
import { LIMITS } from './styles';

it('imports UTF-8 files as separate samples, preserving order and indentation', async () => {
	const samples = await readSampleFiles(
		[new File(['\uFEFF　ご連絡です．\n'], 'a.txt'), new File(['次の例'], 'B.TXT')],
		2
	);
	expect(samples).toEqual(['　ご連絡です．\n', '次の例']);
});

it('rejects a whole batch when any sample is unreadable, invalid or over the limit', async () => {
	const first = new File(['sample'], 'first.txt');
	for (const invalid of [
		new File([' '], 'blank.txt'),
		new File([new Uint8Array([255])], 'encoding.txt'),
		new File(['a\0'], 'binary.txt'),
		new File(['text'], 'other.html'),
		new File(['a'.repeat(LIMITS.sample + 1)], 'long.txt'),
		new File([new Uint8Array(LIMITS.bytes)], 'large.txt')
	]) {
		await expect(readSampleFiles([first, invalid], 2)).rejects.toThrow();
	}
	await expect(readSampleFiles([first], 0)).rejects.toThrow();
});
