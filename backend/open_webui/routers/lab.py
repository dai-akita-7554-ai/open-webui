"""Read-only public archive. Only an operator's published manifest can name a report file."""

import asyncio
import os
import re
import stat
from contextlib import ExitStack, contextmanager
from datetime import date
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

SLUG = re.compile(r'[a-z0-9][a-z0-9-]{0,95}')
HEADERS = {
    'Cache-Control': 'no-store',
    'Referrer-Policy': 'no-referrer',
    'X-Content-Type-Options': 'nosniff',
    'Cross-Origin-Resource-Policy': 'same-origin',
}
# The interactive comparisons use inline JS. Isolate even a direct visit from the chat origin.
HTML_POLICY = (
    "sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
    "img-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
Label = Annotated[str, Field(max_length=64)]


class Document(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, str_min_length=1, str_strip_whitespace=True)
    name: str = Field(pattern=r'^[a-z0-9][a-z0-9.-]*\.(html|pdf)$', max_length=128)
    label: Label


class Report(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, str_min_length=1, str_strip_whitespace=True)
    published: bool
    date: date
    title: str = Field(max_length=120)
    summary: str = Field(max_length=400)
    category: str = Field(max_length=32)
    models: list[Label] = Field(max_length=32)
    tags: list[Label] = Field(max_length=32)
    files: list[Document] = Field(min_length=1, max_length=32)
    revision: str | None = Field(default=None, max_length=120)


def _root():
    value = os.getenv('LAN_CHAT_LAB_DIR')
    path = Path(value) if value is not None else Path.home() / 'lan-chat-lab' / 'reports'
    if not path.is_absolute() or path.resolve(strict=True) != path:
        raise ValueError
    if any(os.path.lexists(p / '.git') for p in (path, *path.parents)):
        raise ValueError
    return path


@contextmanager
def _directory(name, parent=None):
    fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


@contextmanager
def _file(directory, name, limit=32 * 1024 * 1024):
    # Use the same descriptor for checks and reads. A replaced path must not redirect the response.
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not 0 < info.st_size <= limit:
            raise ValueError
        with os.fdopen(fd, 'rb', closefd=False) as file:
            if name.endswith('.pdf') and file.peek(5)[:5] != b'%PDF-':
                raise ValueError
            yield file, info.st_size
    finally:
        os.close(fd)


def _metadata(directory):
    try:
        os.stat('.git', dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        pass
    else:
        raise ValueError
    with _file(directory, 'metadata.json', 65536) as (file, size):
        report = Report.model_validate_json(file.read(size))
    if not report.published or len({doc.name for doc in report.files}) != len(report.files):
        raise ValueError
    # Also hide incomplete reports during an update.
    for doc in report.files:
        with _file(directory, doc.name):
            pass
    return report


def _catalog(first_only=False):
    items = []
    try:
        with _directory(_root()) as root:
            for slug in sorted(os.listdir(root)):
                if not SLUG.fullmatch(slug):
                    continue
                try:
                    with _directory(slug, root) as directory:
                        report = _metadata(directory)
                except (ValueError, OSError):
                    continue
                items.append({'id': slug, **report.model_dump(mode='json', exclude_none=True)})
                if first_only:
                    break
    except (ValueError, OSError, RuntimeError):
        return []
    return sorted(items, key=lambda item: item['date'], reverse=True)


async def enabled():
    return bool(await asyncio.to_thread(_catalog, first_only=True))


async def _local(request: Request):
    # A link from a sandboxed comparison may navigate from an opaque origin.
    # Do not allow cross-site scripts to read the archive with the browser's LAN access.
    origin = request.headers.get('origin')
    foreign = request.headers.get('sec-fetch-site') in ('cross-site', 'same-site')
    navigation = (
        'name' in request.path_params
        and request.headers.get('sec-fetch-mode') == 'navigate'
        and request.headers.get('sec-fetch-dest') == 'document'
    )
    if (origin is not None and origin != str(request.base_url).rstrip('/')) or (foreign and not navigation):
        raise HTTPException(403, '同じサイトから操作してください。', headers=HEADERS)


router = APIRouter(dependencies=[Depends(_local)])


@router.get('')
def index():
    return JSONResponse(_catalog(), headers=HEADERS)


def _open_document(slug: str, name: str):
    # Keep only the checked document open until FastAPI finishes streaming it.
    with ExitStack() as stack:
        try:
            if not SLUG.fullmatch(slug):
                raise ValueError
            with _directory(_root()) as root, _directory(slug, root) as directory:
                report = _metadata(directory)
                if name not in {doc.name for doc in report.files}:
                    raise ValueError
                opened = stack.enter_context(_file(directory, name))
        except (ValueError, OSError, RuntimeError):
            raise HTTPException(404, '指定した資料がありません。', headers=HEADERS) from None
        yield opened


def _chunks(file, remaining):
    while remaining:
        chunk = file.read(min(65536, remaining))
        if not chunk:
            break
        yield chunk
        remaining -= len(chunk)


@router.get('/{slug}/{name}')
def document(name: str, opened=Depends(_open_document)):
    file, size = opened
    html = name.endswith('.html')
    return StreamingResponse(
        _chunks(file, size),
        media_type='text/html' if html else 'application/pdf',
        headers={
            **HEADERS,
            'Content-Length': str(size),
            'Content-Disposition': f'inline; filename="{name}"',
            'Content-Security-Policy': HTML_POLICY if html else "frame-ancestors 'none'",
        },
    )
