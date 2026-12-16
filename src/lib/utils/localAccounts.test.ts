import { describe, expect, it } from 'vitest';
import { accountError, loginName, validPassword } from './localAccounts';

describe('local accounts', () => {
	it('uses the login name separately from the display name', () => {
		expect(loginName('member@chat.lan')).toBe('member');
		expect(accountError('A.b-1_', '表示名', '!')).toBeNull();
		expect(accountError('a'.repeat(32), '名'.repeat(64))).toBeNull();
		for (const name of ['aa', 'a'.repeat(33), '表示名', 'a b', 'abc@example.com']) {
			expect(accountError(name, '表示名')).toBe('local.usernameHint');
		}
		for (const name of ['', '  ', '名'.repeat(65)]) {
			expect(accountError('abc', name)).toBe('local.displayHint');
		}
	});
	it('counts password code points without trimming or truncating', () => {
		for (const password of [' ', '!', '!@#$%^&*'.repeat(16), '🔑'.repeat(256)]) {
			expect(validPassword(password)).toBe(true);
		}
		for (const password of ['', '🔑'.repeat(257)]) {
			expect(validPassword(password)).toBe(false);
		}
	});
});
