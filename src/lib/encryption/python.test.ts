import { it, expect } from 'vitest';
import { checkOutput, pythonBlock, validName } from './python';
import type { Limits } from './limits';
it('keeps executable output as data and checks filenames, output size and plots', () => {
	const limits = { plots: 1, stdoutMB: 1, pythonOutputMB: 1 } as Limits;
	expect(validName('../file')).toBe(false);
	const file = { name: 'chart.png', bytes: new ArrayBuffer(10) };
	const output = { text: 'ok', files: [file], overflow: false };
	expect(checkOutput(output, limits)).toBe(output);
	expect(() => checkOutput({ ...output, files: [file, file] }, limits)).toThrow();
	expect(() =>
		checkOutput({ ...output, files: [{ ...file, bytes: new ArrayBuffer(1000001) }] }, limits)
	).toThrow();
	expect(pythonBlock('run\n```python\nprint(1)\n```')).toContain('print(1)');
});
