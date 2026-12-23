"""Validate style edits against the original Markdown, never against an earlier model edit."""

import re

from markdown_it import MarkdownIt

# List indentation belongs to the original layout. Only a real code block is
# immutable in its entirety. Keep each number together with its sign and unit.
PREFIX = re.compile(r'[ \t]*(?:(?:[-*+]|\d+[.)]|#{1,6})[ \t]+)?')
PROTECTED = re.compile(
    r'`+[^`\n]*`+|[|]|\*\*'
    r'|!?\[[^\[\]\n]*\](?:\((?:[^()\n]|\([^()\n]*\))*\)|:[^\n]*)?|【[^【】\n]*】'
    r'|「[^「」]*」|『[^『』]*』|“[^“”]*”|"[^"\n]*"'
    r'|<[^<>\n]*>|(?:https?://|www\.)[^\s<>"、。！？]+'
    r'|(?<![a-z0-9.+_-])[a-z0-9.+_-]+@[a-z0-9.-]+\.[a-z]+'
    r'|\$\$(?s:.*?)\$\$|\$[^$\n]+\$|\\\((?s:(?!\\[()]).)*\\\)|\\\[(?s:(?!\\[\[\]]).)*\\\]'
    r'|(?:\d{2,4}年)?\d{1,2}月\d{1,2}日|\d{1,2}時\d{1,2}分(?:\d{1,2}秒)?'
    r'|(?:[+＋\-－−±▲△▼▽¥￥$€][ \t　]*)?\d+(?:[.,:/，．：〜～~–-]\d+)*'
    r'(?:[ \t　]*(?:[%％](?:高|安)?|[℃°]|時間|ポイント|セント|[年月日時分秒]|[十百千万億兆]*(?:円|ドル|ユーロ|人|件|個|回|倍|株)|[十百千万億兆]+|[a-z]+))?',
    re.I,
)


def layout(answer: str):
    """Allow paragraph text, including nested lists. Keep quotes, code and HTML intact."""
    rows = set()
    structure = []
    quoted = 0
    for token in MarkdownIt().parse(answer):
        # Inline code, HTML and link targets can cross line boundaries.
        literals = [
            (child.type, child.attrs, child.content)
            for child in token.children or ()
            if child.type in ('code_inline', 'link_open', 'image', 'html_inline')
        ]
        structure.append((token.type, token.map, literals))
        if token.type in ('blockquote_open', 'blockquote_close'):
            quoted += token.nesting
        elif not quoted and token.type == 'inline' and token.map:
            rows.update(range(*token.map))
    # Never edit just one half of a multiline literal.
    for match in PROTECTED.finditer(answer):
        if '\n' in match[0]:
            start = answer.count('\n', 0, match.start())
            rows.difference_update(range(start, start + match[0].count('\n') + 1))
    return rows, structure


def protected(text):
    return [match[0] for match in PROTECTED.finditer(text)]


def prose(body):
    return any(ch.isalpha() for ch in PROTECTED.sub('', body))


def split_line(line):
    prefix = PREFIX.match(line)[0]
    return prefix, line[len(prefix):].rstrip()


class WritingEdits:
    """Keep the original line breaks and markers, and retry only unresolved rows."""

    def __init__(self, answer: str):
        parts = re.split(r'(\r\n?|\n)', answer)
        self.lines = parts[::2]
        self.endings = parts[1::2] + ['']
        rows, self.structure = layout('\n'.join(self.lines))
        self.pending = set()
        for i in rows:
            _, body = split_line(self.lines[i])
            if re.fullmatch(r'\*\*[^*]+\*\*', body):
                continue  # standalone bold headings
            if prose(body):
                self.pending.add(i)

    def retry_text(self):
        return '\n'.join(self.lines[i] for i in sorted(self.pending))

    def accept(self, text: str, *, retry: bool):
        indices = sorted(self.pending) if retry else [i for i, line in enumerate(self.lines) if line.strip()]
        proposed = [line for line in re.split(r'\r\n?|\n', text) if line.strip()]
        if len(indices) != len(proposed):
            # A merged or split answer cannot be safely paired by position.
            return
        staged = {}
        for i, candidate in zip(indices, proposed):
            original = self.lines[i]
            prefix, body = split_line(original)
            marker, edit = split_line(candidate)
            if i not in self.pending:
                if marker.strip() != prefix.strip():
                    return  # a fixed row is out of place
                if re.fullmatch(r'\*\*[^*]+\*\*', body) and edit != body:
                    return
                continue
            if marker.strip() != prefix.strip() or edit == body or not prose(edit):
                continue
            if edit.startswith(('>', '```', '~~~')) or protected(body) != protected(edit):
                continue
            staged[i] = prefix + edit + original[len(prefix) + len(body):]
        if staged:
            merged = [staged.get(i, line) for i, line in enumerate(self.lines)]
            if layout('\n'.join(merged))[1] == self.structure:
                self.lines = merged
                self.pending.difference_update(staged)

    def result(self):
        return ''.join(line + ending for line, ending in zip(self.lines, self.endings))
