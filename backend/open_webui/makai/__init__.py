"""Daily edition and roughly hourly replies, inside the board's cancellable idle ticket."""

import asyncio
import logging
import os

from open_webui.bbs import runtime
from open_webui.makai import editor
from open_webui.makai.store import Paper

log = logging.getLogger(__name__)


async def start(board):
    board.makai = None
    if os.getenv('LAN_CHAT_MAKAI', 'true') != 'true':
        return
    try:
        from open_webui.utils.local_images import models

        paper = Paper(board.store.path.with_name('makai.sqlite3'))
        settings = await asyncio.to_thread(board.store.settings)
        auto = (
            settings['enabled']
            and settings['web']
            and os.getenv('LAN_CHAT_MAKAI_AUTO', 'true') == 'true'
            and 'z-image' in models()
        )
        await asyncio.to_thread(paper.init, auto)
        board.makai = paper
    except Exception:
        log.error('魔界ブログを開始できません。保存先とモデルの設定を確認してください。')


async def web_allowed(board):
    return (await asyncio.to_thread(board.store.settings))['web'] and bool(await board.web.policy())


async def enabled(board):
    if not getattr(board, 'makai', None):
        return False
    try:
        return await asyncio.to_thread(board.makai.due) is not None
    except Exception:
        # A newspaper storage outage must not stop the existing board.
        return False


async def _run(board, job):
    action, day, arg = job
    if action == 'write':
        return await editor.write(board, day, web_allowed)
    if action == 'illustrate':
        from open_webui.utils.local_images import render

        prompt, category = arg
        if not await board.local.idle():
            raise runtime.Busy
        image = await render(
            'z-image',
            'Eerie press photo from the demon realm, deep shadows, green rim light and violet haze, '
            'grainy film, no text. ' + prompt,
            512,
        )
        return await asyncio.to_thread(editor.develop, image, category)
    if action == 'comment':
        article = await asyncio.to_thread(board.makai.article, arg, for_ai=True)
        return await editor.react(board, article)


async def tick(board):
    """Run one resumable stage. No untrusted model output selects an operation or a target URL."""
    if not getattr(board, 'makai', None):
        return False
    job = await asyncio.to_thread(board.makai.due)
    if not job:
        return False
    revoked = board.cancelled
    try:
        async with asyncio.timeout(165):
            result = await _run(board, job)
    except runtime.Busy:
        raise
    except Exception as exc:
        if job[0] == 'write' and isinstance(exc, PermissionError):
            error = 'ニュースの取得にはBBSとサーバーのWeb検索の許可が必要です。'
        elif job[0] == 'illustrate':
            error = '挿絵を生成できません。Z-Image-Turboの設定を確認してください。10分後に再試行します。'
        else:
            error = '取材または執筆を完了できませんでした。10分後に再試行します。'
        await asyncio.to_thread(board.makai.finish, job, revoked, error=error)
    else:
        if not await board.local.idle():
            raise runtime.Busy
        await asyncio.to_thread(board.makai.finish, job, revoked, result=result)
    return True
