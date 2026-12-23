import { LIMITS } from './styles';

// Decode in the editor. Even the file names stay out of the chat and upload APIs.
export async function readSampleFiles(files: File[], remaining: number) {
	if (files.length > remaining) {
		throw Error(`文章サンプルは1つの文体につき${LIMITS.samples}件までです。`);
	}
	if (files.reduce((size, file) => size + file.size, 0) > LIMITS.bytes) {
		throw Error('一度に選ぶファイルの合計を2 MB以内にしてください。');
	}
	const texts: string[] = [];
	for (const file of files) {
		if (!/\.txt$/i.test(file.name)) throw Error('拡張子が .txt のファイルを選んでください。');
		let text: string;
		try {
			text = new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer());
		} catch {
			throw Error('ファイルを読み取れません。UTF-8で保存してからお試しください。');
		}
		if (!text.trim() || text.includes('\0') || text.length > LIMITS.sample)
			throw Error(`ファイルには1件につき1〜${LIMITS.sample}文字の文章を入れてください。`);
		texts.push(text);
	}
	return texts;
}
