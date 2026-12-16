import { expect, it } from 'vitest';
import { shouldSendChat } from './chatSend';

const enter = {
	key: 'Enter',
	keyCode: 13,
	ctrlKey: false,
	metaKey: false,
	shiftKey: false,
	isComposing: false
};

it('uses the effective preference for plain Enter', () => {
	expect(shouldSendChat(enter, true)).toBe(false);
	expect(shouldSendChat(enter, false)).toBe(true);
});

for (const preference of [true, false]) {
	it('supports Ctrl and Command and preserves Shift+Enter with preference ' + preference, () => {
		expect(shouldSendChat({ ...enter, ctrlKey: true }, preference)).toBe(true);
		expect(shouldSendChat({ ...enter, metaKey: true }, preference)).toBe(true);
		expect(shouldSendChat({ ...enter, shiftKey: true }, preference)).toBe(false);
		expect(shouldSendChat({ ...enter, shiftKey: true, ctrlKey: true }, preference)).toBe(false);
		expect(shouldSendChat({ ...enter, key: 'a', keyCode: 65, ctrlKey: true }, preference)).toBe(
			false
		);
	});
	it('ignores IME confirmation with preference ' + preference, () => {
		expect(shouldSendChat({ ...enter, isComposing: true, ctrlKey: true }, preference)).toBe(false);
		expect(shouldSendChat({ ...enter, keyCode: 229, metaKey: true }, preference)).toBe(false);
	});
}
