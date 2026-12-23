import { describe, expect, it } from 'vitest';
import { analysisSamples, examples, validateProfiles, writingHistory } from './styles';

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
	it('sends only recent text turns, excluding tools, references and metadata', () => {
		const messages = writingHistory([
			{ role: 'assistant', content: 'old'.repeat(12000) },
			{ role: 'system', content: 'hidden' },
			{ role: 'tool', content: 'hidden' },
			{ role: 'user', content: [{ type: 'image_url' }] },
			{ role: 'assistant', content: '文案' },
			{ ...{ role: 'user', content: 'もっと短く', files: ['private'] } }
		]);
		expect(messages).toEqual([
			{ role: 'assistant', content: '文案' },
			{ role: 'user', content: 'もっと短く' }
		]);
		expect(() => writingHistory([{ role: 'user', content: 'x'.repeat(32001) }])).toThrow();
	});
});
