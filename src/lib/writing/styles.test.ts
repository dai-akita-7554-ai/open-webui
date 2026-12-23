import { describe, expect, it } from 'vitest';
import { analysisSamples, examples, validateProfiles } from './styles';

describe('writing profiles', () => {
	it('rejects duplicates, blank data and excessive payloads, permits manually specified rules', () => {
		const p = { id: '1', name: 'Ａ', description: '', samples: [], rules: '簡潔に' };
		validateProfiles([p]);
		expect(() => validateProfiles([p, { ...p, id: '2', name: ' a ' }])).toThrow();
		expect(() => validateProfiles([{ ...p, name: '標準' }])).toThrow();
		expect(() => validateProfiles([{ ...p, rules: ' ' }])).toThrow();
		expect(() =>
			validateProfiles([{ ...p, samples: Array(100).fill('字'.repeat(8000)) }])
		).toThrow();
	});
	it('allows legacy profiles and only boolean sample preferences', () => {
		const saved = { id: '1', name: '文体', description: '', samples: ['見本'], rules: '' };
		validateProfiles([saved]);
		validateProfiles([{ ...saved, useSamples: true, analysisPending: false }]);
		for (const invalid of [{ useSamples: 'true' }, { useSamples: 1 }, { analysisPending: null }]) {
			expect(() =>
				validateProfiles([JSON.parse(JSON.stringify({ ...saved, ...invalid }))])
			).toThrow();
		}
	});
	it('ranks Japanese samples from the selected collection, with bounded excerpts', () => {
		const samples = [
			'出張のご連絡です．',
			'お見積りのご依頼',
			'ご来場のお礼',
			'納期の延期をご相談します．'
		];
		const chosen = examples(samples, '納期の延期をお願いするメール');
		expect(chosen).toHaveLength(3);
		expect(chosen[0]).toBe(samples[3]);
		const long = '冒頭' + '😀'.repeat(3000) + '結び';
		const short = analysisSamples(Array(150).fill(long));
		expect(short.join('').length).toBeLessThanOrEqual(24000);
		expect(short[0]).toMatch(/^冒頭.*\n…\n.*結び$/);
		expect(decodeURIComponent(encodeURIComponent(short[0]))).toBe(short[0]);
		expect(examples([long], '')[0].length).toBeLessThanOrEqual(1600);
	});
});
