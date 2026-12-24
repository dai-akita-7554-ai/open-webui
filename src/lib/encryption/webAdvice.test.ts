import { expect, it } from 'vitest';
import { searchIntent, supportsWeb } from './webAdvice';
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

it('offers DOI retrieval before the local summary or private-input shortcuts', () => {
	for (const q of [
		'10.9999/example の論文を要約してください',
		'https://doi.org/10.9999/example をまとめて',
		'What does DOI 10.9999/example report?',
		'添付論文の引用文献を取得してください',
		'参考文献の原著と本文の記述に齟齬がないか確認してください',
		'添付論文の参考文献のうち、VRに関する研究を取得してまとめてください',
		'このWebページで紹介されている論文の原著を読んで、詳しく説明してください',
		'Compare DOI:10.9999/demo with doi:10.9999/second'
	]) {
		expect(searchIntent(q)).toBe('offer');
		expect(searchIntent(q, true)).toBe('offer');
	}
	for (const q of [
		'添付PDFを要約してください',
		'添付した原著を要約してください',
		'参考文献のうち本文中で引用されていないものを調べてください',
		'DOIとは何ですか？',
		'What does DOI mean?',
		'添付PDFのDOIを抽出して一覧にしてください',
		'この文章を英訳してください。 DOI:10.9999/example'
	])
		expect(searchIntent(q, true)).toBe('skip');
	expect(searchIntent('Web検索せずに 10.9999/example を要約', true)).toBe('never');
});

it('checks both model Web switches before offering a request', () => {
	expect(supportsWeb()).toBe(true);
	expect(supportsWeb({ capabilities: { web_search: true } })).toBe(true);
	expect(supportsWeb({ builtinTools: { web_search: false } })).toBe(false);
	expect(
		supportsWeb({ capabilities: { web_search: false }, builtinTools: { web_search: true } })
	).toBe(false);
});
it('keeps product help, identifier formatting and unrelated summaries separate from retrieval', () => {
	for (const q of [
		'このチャットでDOIから論文を取得するにはどうすればいいですか？',
		'DOIを使って原著を取得できますか？',
		'DOIで文献を検索する方法は？',
		'DOIの送信確認画面では何を確認できますか？',
		'DOIの取得方法は？',
		'添付PDFのDOIを抽出してください',
		'DOIを一覧にしてください',
		'参考文献のうち本文中で引用されていないものを調べてください'
	])
		expect(searchIntent(q)).toBe('skip');
	expect(searchIntent('このチャットで添付したPDFのDOIを使って原著を比較してください。', true)).toBe(
		'offer'
	);
	expect(searchIntent('添付のDOIを抽出し、論文を取得してください', true)).toBe('offer');
});
