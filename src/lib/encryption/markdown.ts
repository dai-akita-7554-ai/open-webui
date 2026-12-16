import { Marked, type Token } from 'marked';
import katex from '$lib/utils/marked/katex-extension';

// Isolate this lexer from global extensions (embeds, tools, mentions and note lookups).
const lexer = new Marked({ breaks: true, gfm: true }, katex());
const allowed = new Set([
	'space',
	'hr',
	'heading',
	'paragraph',
	'text',
	'escape',
	'br',
	'list',
	'list_item',
	'blockquote',
	'strong',
	'em',
	'del',
	'table',
	'codespan',
	'code',
	'inlineKatex',
	'blockKatex',
	'link'
]);

export function localTokens(content: string): Token[] {
	try {
		const tokens = lexer.lexer(content);
		lexer.walkTokens(tokens, (token) => {
			if (
				!allowed.has(token.type) ||
				(token.type === 'link' && !/^https?:\/\//i.test(token.href))
			) {
				// Treat even nested images and raw HTML as literal text.
				Object.assign(token, { type: 'text', text: token.raw, tokens: undefined, literal: true });
			}
		});
		return tokens;
	} catch {
		return [{ type: 'text', text: content, raw: content }];
	}
}
