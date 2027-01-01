"""Title policy for saved chats. Never use private reasoning as a title."""

import json
import os

from open_webui.utils import lan_models
from open_webui.utils.skills import replace_skill_mentions_with_labels

FAST_TEMPLATE = """次の会話の内容を表す短い日本語のタイトルを付けてください。
質問には答えず、記号だけのタイトルや説明文は避けてください。
出力は {"title":"日本語のタイトル"} 形式のJSONオブジェクト1個だけにしてください。
<chat_history>
{{MESSAGES:END:2}}
</chat_history>"""


def fast_model(model_id):
    default = lan_models.MAIN_MODEL if os.environ.get('LAN_CHAT_LOCAL_GPU') == 'true' else None
    return bool(model_id) and model_id == os.environ.get('LAN_CHAT_FAST_TITLE_MODEL', default)


def configure_fast_title(payload):
    # Only the selected local provider supports this chat template option.
    options = payload.get('chat_template_kwargs') or {}
    payload['chat_template_kwargs'] = {**options, 'enable_thinking': False}
    # Nano counts reasoning against the same budget as the final title.
    nano = payload.get('model') == lan_models.NANO_MODEL
    if nano:
        payload['chat_template_kwargs']['reasoning_effort'] = 'low'
    cap = 256 if nano else 96
    for key in ('max_tokens', 'max_completion_tokens'):
        limit = payload.get(key)
        if isinstance(limit, int) and limit > 0:
            cap = min(limit, cap)
    payload['max_tokens'] = cap
    # The OpenAI adapter gives this alias precedence when both are set.
    if 'max_completion_tokens' in payload:
        payload['max_completion_tokens'] = cap


def clean(value):
    if not isinstance(value, str) or not any(c.isalnum() for c in value):
        return ''
    return ' '.join(value.split())


def first_question(messages, limit=30):
    for message in messages:
        if message.get('role') != 'user':
            continue
        text = message.get('content')
        if isinstance(text, list):
            text = ' '.join(
                item['text']
                for item in text
                if isinstance(item, dict) and item.get('type') == 'text' and isinstance(item.get('text'), str)
            )
        if isinstance(text, str):
            text = ' '.join(replace_skill_mentions_with_labels(text).split())
            return clean(text[:limit]) or '新しいチャット'
        break
    return '新しいチャット'


def generated_title(response):
    if not isinstance(response, dict):
        return ''
    try:
        (choice,) = response['choices']
        if choice.get('finish_reason') in ('length', 'content_filter'):
            return ''
        text = choice['message']['content']
        if not isinstance(text, str):
            return ''
        obj = json.loads(text[text.index('{') : text.rindex('}') + 1])
        return clean(obj.get('title'))
    except (AttributeError, KeyError, TypeError, ValueError, RecursionError):
        return ''
