"""Explicit plaintext board for verified, interactive accounts only."""

import asyncio
import logging
import os
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from open_webui.bbs import web
from open_webui.bbs.local import Local
from open_webui.bbs.runtime import Board
from open_webui.bbs.store import Store
from open_webui.env import DATA_DIR, UVICORN_WORKERS
from open_webui.models.users import Users
from open_webui.utils.answer_queue import answers
from open_webui.utils.auth import get_human_user
from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

log = logging.getLogger(__name__)


async def start(authenticated):
    if (
        not authenticated
        or UVICORN_WORKERS != 1
        or answers.slots < 1
        or os.getenv('LAN_CHAT_BBS', os.getenv('LAN_CHAT_LOCAL_GPU', 'false')) != 'true'
    ):
        return None
    local = None
    try:
        store = Store(DATA_DIR / 'matrix' / 'bbs.sqlite3')
        local = Local(os.getenv('LAN_CHAT_BBS_MODEL_PORT', '18081'), os.getenv('LAN_CHAT_BBS_EMBED_PORT', '18082'))
        board = Board(store, answers, local, web)
        await board.start()
        return board
    except Exception:
        if local:
            await local.close()
        log.error('BBS unavailable. Check the private data directory and local settings.')
        return None


class PrivateRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request):
            try:
                return await handler(request)
            except HTTPException:
                raise
            except (RequestValidationError, ValueError):
                raise HTTPException(422, '入力内容、返信先またはスレッドの状態を確認してください。') from None
            except LookupError:
                raise HTTPException(404, '指定した投稿またはスレッドがありません。') from None
            except Exception:
                raise HTTPException(503, '掲示板を利用できません。しばらくして再度お試しください。') from None

        return handle


router = APIRouter(route_class=PrivateRoute)
Number = Annotated[int, Path(ge=1, le=2**53 - 1)]


async def member(request: Request, response: Response, user=Depends(get_human_user)):
    if user.role not in ('user', 'admin') or not request.headers.get('authorization', '').startswith('Bearer '):
        raise HTTPException(403)
    board = getattr(request.app.state, 'bbs', None)
    if board is None:
        raise HTTPException(404, '掲示板は現在利用できません。')
    response.headers['Cache-Control'] = 'no-store'
    return board


async def admin(board=Depends(member), user=Depends(get_human_user)):
    if user.role != 'admin':
        raise HTTPException(403)
    return board


class Form(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, str_strip_whitespace=True)


class Publication(Form):
    thread_id: int | None = Field(default=None, ge=1, le=2**53 - 1)
    title: str = Field(default='', max_length=120)
    name: str = Field(default='', max_length=40)
    body: str = Field(min_length=1, max_length=4000)
    plaintext: StrictBool
    confirm_plaintext: StrictBool = False

    @model_validator(mode='after')
    def explicit(self):
        if not self.plaintext or bool(self.title) != (self.thread_id is None):
            raise ValueError
        return self


class Search(Form):
    query: str = Field(min_length=1, max_length=200)
    semantic: bool = False


class Settings(Form):
    enabled: bool
    web: bool
    interval: int = Field(ge=0, le=86400)


@router.get('/threads')
async def threads(archive: bool = False, before: int = Query(0, ge=0, le=2**53 - 1), board=Depends(member)):
    return await asyncio.to_thread(board.store.threads, archive, before)


@router.get('/threads/{thread_id}')
async def thread(thread_id: Number, board=Depends(member)):
    return await asyncio.to_thread(board.store.thread, thread_id)


def needs_notice(user) -> bool:
    return user.encrypted_storage and not (user.settings and user.settings.bbs_plaintext_ack_v1)


@router.get('/notice', dependencies=[Depends(member)])
async def notice(user=Depends(get_human_user)):
    return {'required': needs_notice(user)}


@router.post('/posts')
async def post(form: Publication, board=Depends(member), user=Depends(get_human_user)):
    if needs_notice(user):
        if not form.confirm_plaintext:
            raise HTTPException(409, '画面を再読み込みし、投稿前の確認を行ってください。')
        # Remember only the acknowledgement, independent of any post ID, content or timestamp.
        if not await Users.update_user_settings_by_id(user.id, {'bbs_plaintext_ack_v1': True}):
            raise HTTPException(503, '確認を保存できませんでした。もう一度お試しください。')
    # Never forward account identifiers to the store, model, or embedding service.
    return await board.publish(thread_id=form.thread_id, title=form.title, name=form.name, body=form.body)


@router.post('/search')
async def search(form: Search, board=Depends(member)):
    return {'items': await board.search(form.query, form.semantic)}


@router.get('/admin')
async def status(board=Depends(admin)):
    return await board.status()


@router.put('/admin')
async def configure(form: Settings, board=Depends(admin)):
    await board.configure(**form.model_dump())
    return await board.status()


@router.post('/admin/posts/{post_id}/delete')
async def delete(post_id: Number, board=Depends(admin)):
    await board.moderate(board.store.delete, post_id)
    return {'ok': True}


@router.post('/admin/threads/{thread_id}/close')
async def close(thread_id: Number, board=Depends(admin)):
    await board.moderate(board.store.close, thread_id)
    return {'ok': True}
