"""Fit one BBS request to the temporary 4B model, without changing the resident's view."""

import json

from open_webui.bbs import minds

CONTEXT = 24576
_MARGIN = 32


def _excerpt(text, limit):
    return text if len(text) <= limit else text[: limit - 1] + '…'


def _shorten(view, general, personal):
    target = view.get('投稿先', {})
    for post in minds._visible_posts(view):
        same_thread = post['thread_id'] == target.get('thread_id')
        if same_thread and post['number'] == target.get('number'):
            continue
        priority = same_thread or post['mine'] or post in view['自分への新着返信']
        post['body'] = _excerpt(post['body'], personal if priority else general)
    # Keep every source in place. The schema and the server use the original numbers.
    for item in view['資料']:
        for source in item.get('sources', []):
            source['text'] = _excerpt(source['text'], 2 * general)


async def fit(messages, max_tokens, count):
    """Count the rendered chat template each time. Never slice a tokenized JSON document."""
    if type(max_tokens) is not int or not 0 < max_tokens < CONTEXT - _MARGIN:
        raise ValueError('Invalid output budget')
    available = CONTEXT - _MARGIN - max_tokens

    async def fits(candidate):
        size = await count(candidate)
        if type(size) is not int or size <= 0:
            raise ValueError('Invalid prompt token count')
        return size <= available

    system, user = messages
    if system['role'] != 'system' or user['role'] != 'user':
        raise ValueError('Unexpected BBS prompt')
    view = json.loads(user['content'])
    if not isinstance(view, dict):
        raise ValueError('Unexpected BBS data')
    if await fits(messages):
        return messages

    if '資料' in view:
        for general, personal in ((240, 600), (96, 320), (48, 144), (18, 48)):
            _shorten(view, general, personal)
            # Match the escaping in minds._messages, including untrusted template delimiters.
            content = json.dumps(view, ensure_ascii=False, separators=(',', ':')).replace('<', r'\u003c')
            candidate = [system, dict(user, content=content)]
            if await fits(candidate):
                return candidate
    raise ValueError('BBS context exceeds the model limit')
