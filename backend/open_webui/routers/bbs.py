"""Public plaintext board with a separate, per-tab moderator login."""

import asyncio
import hashlib
import logging
import os
import secrets
from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from open_webui.bbs import storage, web
from open_webui.bbs.local import Local
from open_webui.bbs.runtime import Board
from open_webui.bbs.store import Store
from open_webui.config import ENABLE_PASSWORD_AUTH
from open_webui.env import DATA_DIR, FRONTEND_BUILD_DIR, STATIC_DIR, UVICORN_WORKERS, WEBUI_AUTH_TRUSTED_EMAIL_HEADER
from open_webui.models.auths import Auths
from open_webui.models.users import Users
from open_webui.routers.auths import signin_rate_limiter
from open_webui.utils.answer_queue import answers
from open_webui.utils.auth import verify_password
from open_webui.utils.local_accounts import LoginName, local_address
from open_webui.utils.mfa import get_mfa_config
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StrictBool, model_validator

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
        directory, external = storage.location(DATA_DIR, (STATIC_DIR, FRONTEND_BUILD_DIR))
        store = Store(directory / 'bbs.sqlite3', external=external)
        local = Local(os.getenv('LAN_CHAT_BBS_MODEL_PORT', '18081'), os.getenv('LAN_CHAT_BBS_EMBED_PORT', '18082'))
        board = Board(store, answers, local, web)
        await board.start(newspaper=True)
        return board
    except Exception:
        if local:
            await local.close()
        log.error('BBS unavailable. Check the private data directory and local settings.')
        return None


async def check_request(request: Request):
    # Do not let unrelated sites use a visitor's browser to reach a LAN-only board.
    origin = request.headers.get('origin')
    if request.headers.get('sec-fetch-site') in ('cross-site', 'same-site') or (
        origin is not None and origin != str(request.base_url).rstrip('/')
    ):
        raise HTTPException(403, '同じサイトから操作してください。')
    if request.method != 'GET':
        if request.headers.get('content-type', '').partition(';')[0].strip().lower() != 'application/json':
            raise HTTPException(415, 'JSON 形式で送信してください。')
        # Limit the body before the JSON decoder sees it, including chunked requests.
        size = 0
        chunks = []
        async for chunk in request.stream():
            size += len(chunk)
            if size > 64 * 1024:
                raise HTTPException(413, '送信内容が大きすぎます。')
            chunks.append(chunk)
        request._body = b''.join(chunks)


class BoardRoute(APIRoute):
    invalid = '入力内容、返信先またはスレッドの状態を確認してください。'
    missing = '指定した投稿またはスレッドがありません。'
    unavailable = '掲示板を利用できません。しばらくして再度お試しください。'

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request):
            try:
                await check_request(request)
                return await handler(request)
            except HTTPException:
                raise
            except (RequestValidationError, ValueError):
                raise HTTPException(422, self.invalid) from None
            except LookupError:
                raise HTTPException(404, self.missing) from None
            except Exception:
                raise HTTPException(503, self.unavailable) from None

        return handle


router = APIRouter(route_class=BoardRoute)
Number = Annotated[int, Path(ge=1, le=2**53 - 1)]


@router.get('/status')
async def availability(request: Request, response: Response):
    # Independent of chat credentials, account settings and AI resident activity.
    response.headers['Cache-Control'] = 'no-store'
    state = request.app.state
    return {'enabled': getattr(state, 'bbs', None) is not None, 'name': state.WEBUI_NAME}


async def public_board(request: Request, response: Response):
    board = getattr(request.app.state, 'bbs', None)
    if board is None:
        raise HTTPException(404, '掲示板は現在利用できません。')
    response.headers['Cache-Control'] = 'no-store'
    return board


class Login(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    username: LoginName
    password: SecretStr = Field(min_length=1, max_length=4096)


@dataclass(frozen=True)
class AdminSession:
    user_id: str
    stamp: str | None


MAX_SESSIONS_PER_ADMIN = 32


def digest(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


async def password_login_enabled():
    # This endpoint cannot satisfy an additional factor or an identity proxy.
    return ENABLE_PASSWORD_AUTH and not WEBUI_AUTH_TRUSTED_EMAIL_HEADER and not (await get_mfa_config()).ENABLE_MFA


@router.post('/admin/login')
async def login(form: Login, request: Request, board=Depends(public_board)):
    if not await password_login_enabled():
        raise HTTPException(403, '現在の認証設定では掲示板の管理にログインできません。')
    address = local_address(form.username)
    if await signin_rate_limiter.is_limited(request.app.state.redis, address):
        raise HTTPException(429, 'しばらく待ってから再度ログインしてください。')
    result = await Auths.authenticate_user(
        address, lambda hashed: verify_password(form.password.get_secret_value(), hashed)
    )
    if not result or result[0].role != 'admin' or result[0].archived_at is not None:
        raise HTTPException(403, '管理者のユーザー名とパスワードを確認してください。')
    user, auth = result
    # The board runs in a single worker. Neither the key nor the session is written to disk.
    sessions = board.admin_sessions
    # A browser crash can skip pagehide. Bound abandoned sessions without imposing a time limit.
    own = [key for key, session in sessions.items() if session.user_id == user.id]
    if len(own) >= MAX_SESSIONS_PER_ADMIN:
        del sessions[own[0]]
    token = secrets.token_urlsafe(32)
    sessions[digest(token)] = AdminSession(user.id, auth.session_stamp)
    return {'token': token}


async def admin(request: Request, board=Depends(public_board)):
    key = digest(request.headers.get('x-bbs-admin', ''))
    session = board.admin_sessions.get(key)
    if session and await password_login_enabled():
        user = await Users.get_user_by_id(session.user_id)
        auth = await Auths.get_auth_by_id(session.user_id)
        if (
            user
            and user.role == 'admin'
            and auth
            and user.archived_at is None
            and auth.session_stamp == session.stamp
            and board.admin_sessions.get(key) is session
        ):
            return board
    board.admin_sessions.pop(key, None)
    raise HTTPException(401, '掲示板の管理にログインしてください。')


@router.post('/admin/logout')
async def logout(request: Request, board=Depends(admin)):
    board.admin_sessions.pop(digest(request.headers['x-bbs-admin']), None)
    return {'ok': True}


class Form(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, str_strip_whitespace=True)


class Publication(Form):
    thread_id: int | None = Field(default=None, ge=1, le=2**53 - 1)
    title: str = Field(default='', max_length=120)
    name: str = Field(default='', max_length=40)
    body: str = Field(min_length=1, max_length=4000)
    plaintext: StrictBool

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
async def threads(archive: bool = False, before: int = Query(0, ge=0, le=2**53 - 1), board=Depends(public_board)):
    return await asyncio.to_thread(board.store.threads, archive, before)


@router.get('/threads/{thread_id}')
async def thread(thread_id: Number, board=Depends(public_board)):
    return await asyncio.to_thread(board.store.thread, thread_id)


@router.post('/posts')
async def post(form: Publication, board=Depends(public_board)):
    # Never forward account identifiers to the store, model, or embedding service.
    return await board.publish(thread_id=form.thread_id, title=form.title, name=form.name, body=form.body)


@router.post('/search')
async def search(form: Search, board=Depends(public_board)):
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
