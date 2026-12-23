"""Apply a personal style to a finished, ordinary chat reply. Never to a tool request."""

import asyncio
import json
import math
import unicodedata
from collections import Counter

import regex
from open_webui.internal.db import get_async_db_context
from open_webui.utils.auth import get_human_user
from open_webui.utils.chat_id import is_temporary_chat_id
from open_webui.utils.web_advice import OFF, UNAVAILABLE


async def select_style(request, user, selected, metadata, existing_chat, new_chat):
    """Keep the selector local to a human's own interactive turn, outside model/tool metadata."""
    if (
        not isinstance(selected, str)
        or not regex.fullmatch(r'[a-zA-Z0-9_-]{1,64}', selected)
        or user.encrypted_storage
        or user.role not in ('user', 'admin')
        or not metadata.get('session_id')
        or any(metadata.get(key) for key in ('internal', 'automation_id', 'subagent'))
        or not (
            new_chat
            or is_temporary_chat_id(metadata.get('chat_id'))
            or (existing_chat and existing_chat.user_id == user.id)
        )
    ):
        return None
    await get_human_user(request, user)
    return selected


def _terms(text):
    words = regex.findall(
        r'[a-z0-9_]+|[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}]+',
        unicodedata.normalize('NFKC', text.lower()),
    )
    return {
        token
        for word in words
        for token in ([word] if word.isascii() or len(word) <= 2 else (word[i : i + 2] for i in range(len(word) - 1)))
    }


def examples(samples, answer):
    """Match the encrypted composer's local ranking, using the answer as the query."""
    query = _terms(answer)
    rows = []
    frequency = Counter()
    for sample in samples:
        words = _terms(sample)
        matches = words & query
        frequency.update(matches)
        rows.append((sample, len(words), matches))

    def score(row):
        _, size, matches = row
        return sum(math.log1p(len(rows) / frequency[w]) for w in matches) / math.sqrt(50 + size)

    return [
        text if len(text) <= 1600 else text[:798] + '\n…\n' + text[-798:]
        for text, _, _ in sorted(rows, key=score, reverse=True)[:3]
    ]


async def style_output(ctx, output, finish_reason):
    """Change just the final assistant text part, after all tool loops, before persistence."""
    # This flag belongs only on the owner's completion event, never in the reply or model context.
    ctx.pop('writing_fallback', None)

    def original():
        ctx['writing_fallback'] = 'full'
        return False

    selected = ctx.get('writing_id')
    if not selected or not output or finish_reason not in (None, 'stop', 'completed'):
        return False
    try:
        item = output[-1]
        if (
            item.get('type') != 'message'
            or item.get('role', 'assistant') != 'assistant'
            or item.get('status') not in (None, 'completed')
            or item.get('hidden')
        ):
            return False
        if len(item['content']) != 1:
            return original()
        part = item['content'][0]
        answer = part.get('text')
        if (
            part.get('type') != 'output_text'
            or not isinstance(answer, str)
            or answer.strip() in ('', OFF, UNAVAILABLE)
        ):
            return False
        if (
            part.get('annotations')
            or len(answer) > 32000
            or regex.search(r'</?(?:details|think|tool_call|tool_response)\b', answer, regex.I)
        ):
            return original()

        from open_webui.routers import vault, writing

        request, user, metadata = ctx['request'], ctx['user'], ctx['metadata']
        async with get_async_db_context() as db:
            await vault.Chats.require_chat_creation_permission(user.id, db=db)
            book = await vault.read_styles(vault.StyleRead(), user, db)
        profile = next(p for p in json.loads(book['payload'] or '[]') if p['id'] == selected)
        use_samples = profile.get('useSamples') is True
        samples = await asyncio.to_thread(examples, profile['samples'], answer) if use_samples else []
        if not profile['rules'].strip() and not samples:
            return False
        form = writing.Restyle(
            owner=user.id,
            model=metadata['model_id'],
            answer_id=metadata['message_id'],
            answer=answer,
            rules=profile['rules'],
            use_samples=use_samples,
            samples=samples,
        )
        target = await writing.local_target(request, form.model, user)
        result = await writing.rewrite(request, user, target, form, background=True)
        if result['content'] == answer:
            return original()
        if result.get('partial'):
            ctx['writing_fallback'] = 'partial'
        part['text'] = result['content']
        return True
    except Exception:
        # Never log model output or profile data. Cancellation still propagates.
        return original()
