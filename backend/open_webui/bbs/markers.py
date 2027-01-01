"""Keep model template delimiters out of generated fields and literal in untrusted board data."""

import json
import re
import unicodedata

_BRACKET = re.compile(
    r'\[\s*(?:/\s*)?(?:THINK|BEGIN_THINK|END_THINK|INST|SYSTEM_PROMPT|MODEL_SETTINGS|AVAILABLE_TOOLS|'
    r'TOOL_CALLS?|TOOL_RESULTS?|TOOL_CONTENT|ARGS|CALL_ID|IMG(?:_BREAK|_END)?|AUDIO|BEGIN_AUDIO|'
    r'PREFIX|MIDDLE|SUFFIX)\s*\]',
    re.I,
)
_ANGLE = re.compile(r'<\||</?\s*(?:think|analysis|reasoning|tool|function|system|assistant)\w*|</?s>', re.I)


def contains(text):
    normalized = unicodedata.normalize('NFKC', text)
    return bool(_BRACKET.search(normalized) or _ANGLE.search(normalized))


def prompt_data(data):
    # Escape the opening bracket of special tokens only. The JSON arrays must still parse.
    text = json.dumps(data, ensure_ascii=False, separators=(',', ':')).replace('<', r'\u003c')
    return _BRACKET.sub(lambda m: r'\u005b' + m[0][1:], text)
