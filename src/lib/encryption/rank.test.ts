import { it, expect } from 'vitest';
import { quantize, keywords, similarity, split } from './rank';
it('indexes overlapping excerpts with page attribution', () => {
	const chunks = split('a'.repeat(2500), 4);
	expect(chunks.map((c) => c.text.length)).toEqual([1200, 1200, 340]);
	expect(chunks.every((c) => c.page === 4)).toBe(true);
});
it('uses signed quantized cosine similarity plus Japanese and English terms', () => {
	const q = [1, -2, 3],
		words = keywords('文献 CUDA');
	const row = { v: quantize(q), terms: keywords('関連文献とcuda') };
	expect(similarity(q, words, row)).toBeCloseTo(1, 3);
	expect(similarity(q, words, row)).toBeGreaterThan(similarity(q, words, { ...row, terms: [] }));
	expect(() => similarity([1], words, row)).toThrow();
});
