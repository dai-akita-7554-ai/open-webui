// A fallback reply is never parsed into a query. Only the original question can start a new plan.
export const searchFallback = 'Web検索はオフです。外部情報を確認していません。';
export type Choice = 'offline' | 'once' | 'thread' | 'skip';

export function searchIntent(question: string, privateInput = false) {
	const q = question.normalize('NFKC').toLowerCase().trim();
	const compact = q.replace(/\s+/g, '');
	if (
		/検索(?:は|を|に|も)?(?:しな|せず|なし|不要|禁止|オフ|使わ|利用しな|やめ)|(?:ウェブ|ネット|web|外部情報)(?:は|を|に|も)?(?:使わ|見ず|参照せず|利用せず|不要|禁止|なし|オフ)|手元の知識だけ/.test(
			compact
		) ||
		/\b(?:without (?:a )?(?:web |internet )?search(?:ing)?|(?:do not|don't|never) (?:search|browse|use the web)|no (?:web )?search)\b/.test(
			q
		)
	)
		return 'never';
	if (
		!q ||
		q.startsWith('/') ||
		/翻訳|英訳|和訳|推敲|校正|添削|言い換え|訳して|要約|例文|正規表現|コードを書|json|search_web|fetch_url|検索の提案|検索の確認|検索をオンにする方法|地球アイコン|検索の使い方|(?:この|ここの)(?:画面|チャット|システム|サービス)|(?:添付|この資料|この文章|以下の文)|^esa/.test(
			compact
		) ||
		/\b(translate|summarize|proofread|rewrite)\b/.test(q)
	)
		return 'skip';
	if (
		/(?:web|ウェブ|ネット|インターネット)(?:で|を)?検索して|(?:web|ネット|ウェブ)で調べ/.test(
			compact
		)
	)
		return 'offer';
	if (privateInput) return 'skip';
	if (
		/(?:最新|直近|最近|今年|今月|今週|本日|今日|現在|明日).{0,25}(?:ニュース|研究|論文|価格|値段|相場|株価|為替|天気|天候|気温|発表|情報|動向|状況|バージョン|発売)|(?:会社|企業|法人|商事|メーカー|株式会社).{0,50}(?:調べ|調査|詳しく|概要|代表|所在地)|(?:調べて|調査して|リサーチして|出典付き|情報源を確認|公式サイトを確認)/.test(
			compact
		) ||
		/\b(?:latest (?:papers|research|news)|today.s (?:news|weather)|current price|search the web|look up)\b/.test(
			q
		)
	)
		return 'offer';
	if (
		/(?:最新|現時点|現行|現在|価格|値段|ニュース|企業|株式会社|会社|天気|いつ発売|出典|公式サイト|営業時間|論文|公開日|最寄り|事実確認|本当ですか|今の|直近)/.test(
			compact
		) ||
		/\b(?:current|recent|research|price|news|weather|latest)\b/.test(q)
	)
		return 'ask-model';
	return 'skip';
}
