import { expect, it } from 'vitest';
import { searchIntent } from './webAdvice';
it('offers public research while respecting explicit refusals and writing tasks', () => {
	for (const q of [
		'青葉工業という会社について詳しく調べてください。',
		'今日のニュースを教えてください',
		'最新の研究論文を教えてください',
		'この製品の現在の価格を教えてください'
	])
		expect(searchIntent(q)).toBe('offer');
	for (const q of [
		'この文章を英訳してください',
		'量子力学について説明してください',
		'このチャットでWeb検索を有効にする方法は？',
		'添付資料を要約して',
		'今日のニュースを英訳してください'
	])
		expect(searchIntent(q)).toBe('skip');
	for (const q of [
		'Web検索せずに最新の論文を教えて',
		'検索はしないで調べて',
		'検索を使わずに教えて',
		'Without searching, tell me the current price'
	])
		expect(searchIntent(q)).toBe('never');
	expect(searchIntent('これについて調べて', true)).toBe('skip');
	expect(searchIntent('このお店の営業時間は？')).toBe('ask-model');
});
