"""Client-encrypted records and the one-way handoff of legacy local data."""

import asyncio
import base64
import hashlib
import json
from pathlib import Path

from fastapi import HTTPException
from open_webui.config import STORAGE_PROVIDER, UPLOAD_DIR
from open_webui.internal.db import Base
from open_webui.models.access_grants import AccessGrant
from open_webui.models.automations import Automation, AutomationRun
from open_webui.models.channels import ChannelFile
from open_webui.models.chat_messages import ChatMessage
from open_webui.models.chat_views import ChatViewState
from open_webui.models.chats import Chat, ChatFile, Chats
from open_webui.models.comments import Comment
from open_webui.models.files import File, FileModel
from open_webui.models.knowledge import KnowledgeFile
from open_webui.models.models import Models
from open_webui.models.notes import Notes
from open_webui.models.shared_chats import SharedChat
from open_webui.models.tags import delete_resource_tags
from open_webui.retrieval.vector.async_client import ASYNC_VECTOR_DB_CLIENT
from sqlalchemy import JSON, BigInteger, Boolean, Column, ForeignKey, Integer, String, Text, delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession


class WritingStyles(Base):
    # Keep samples out of user settings, shared chats and all search indexes.
    __tablename__ = 'writing_styles'
    user_id = Column(String, ForeignKey('user.id', ondelete='CASCADE'), primary_key=True)
    revision = Column(Integer, nullable=False)
    payload = Column(Text, nullable=False)


class VaultKey(Base):
    __tablename__ = 'vault_key'
    user_id = Column(String, ForeignKey('user.id', ondelete='CASCADE'), primary_key=True)
    envelope = Column(JSON, nullable=False)
    proof_hash = Column(String(64), nullable=False)
    version = Column(Integer, nullable=False)
    migrating = Column(Boolean, nullable=False)
    python_run = Column(String(36))
    python_until = Column(BigInteger)


class VaultRecord(Base):
    __tablename__ = 'vault_record'
    user_id = Column(String, ForeignKey('vault_key.user_id', ondelete='CASCADE'), primary_key=True)
    kind = Column(String(8), primary_key=True)
    id = Column(String, primary_key=True)
    revision = Column(Integer, nullable=False)
    label = Column(Text, nullable=False)
    payload = Column(Text, nullable=False)
    source_hash = Column(String(64))
    cleaning = Column(Boolean, nullable=False, default=False)
    updated_at = Column(BigInteger, nullable=False)


def local_path(file: File) -> Path:
    path = Path(file.path)
    if STORAGE_PROVIDER != 'local' or path.is_symlink() or path.resolve().parent != UPLOAD_DIR.resolve():
        raise HTTPException(409, 'Migration requires a local, private upload.')
    return path


async def check_migration(db: AsyncSession, uid: str):
    """Reject dependencies rather than silently breaking other people's resources."""
    chats = select(Chat.id).where(Chat.user_id == uid)
    files = select(File.id).where(File.user_id == uid)
    conflicts = [
        (select(Automation.id).filter_by(user_id=uid, is_active=True), 'Pause scheduled automations first.'),
        (select(SharedChat.id).where(SharedChat.chat_id.in_(chats)), 'Remove chat share links first.'),
        (
            select(Comment.id).filter_by(resource_type='chat').where(Comment.resource_id.in_(chats)),
            'Resolve chats with comments first.',
        ),
        (select(KnowledgeFile.id).where(KnowledgeFile.file_id.in_(files)), 'Detach knowledge files first.'),
        (select(ChannelFile.id).where(ChannelFile.file_id.in_(files)), 'Detach channel files first.'),
        (
            select(ChatFile.id).where(ChatFile.file_id.in_(files), ChatFile.chat_id.not_in(chats)),
            'A file is used by another account.',
        ),
        (select(Chat.id).where(Chat.user_id == uid, Chat.timer_at.is_not(None)), 'Stop active timers first.'),
    ]
    for kind, ids in [('file', files), ('chat', chats), ('folder', select(Chat.folder_id).filter_by(user_id=uid))]:
        conflicts.append(
            (
                select(AccessGrant.id).filter_by(resource_type=kind).where(AccessGrant.resource_id.in_(ids)),
                f'Remove {kind} sharing first.',
            )
        )
    for query, detail in conflicts:
        if await db.scalar(query.limit(1)):
            raise HTTPException(409, detail)


async def check_upload(db, file):
    if file.path and not local_path(file).is_file():
        raise HTTPException(409, 'Restore missing uploads before migration.')
    if (file.data or {}).get('status') in ('processing', 'pending'):
        raise HTTPException(409, 'Wait for document processing to finish.')
    if await Models.get_model_owner_ids_by_file_id(file.id, db=db, include_background=True):
        raise HTTPException(409, 'Detach model files before migration.')
    if await Notes.get_note_ids_by_file_id(file.id, file.user_id, db=db):
        raise HTTPException(409, 'Detach note files before migration.')


async def check_setup(db, uid):
    await check_migration(db, uid)
    for file in await db.scalars(select(File).filter_by(user_id=uid)):
        await check_upload(db, file)


async def legacy_list(db, uid):
    items = []
    for kind, table in [('chat', Chat), ('file', File)]:
        ids = await db.scalars(select(table.id).filter_by(user_id=uid).order_by(table.id))
        items.extend({'kind': kind, 'id': key} for key in ids)
    if await db.scalar(select(WritingStyles.revision).filter_by(user_id=uid)):
        items.append({'kind': 'styles', 'id': 'book'})
    return items


async def legacy_snapshot(db, uid, kind, item_id):
    if kind == 'styles':
        row = await db.get(WritingStyles, uid, with_for_update=True) if item_id == 'book' else None
    else:
        table = Chat if kind == 'chat' else File
        row = await db.scalar(select(table).filter_by(id=item_id, user_id=uid).with_for_update())
    if not row:
        raise HTTPException(404, 'Source missing')
    if kind == 'styles':
        value = json.loads(row.payload)
    elif kind == 'chat':
        hydrated = await Chats._with_history(row, db)
        Chats._repair_chat_current_id(hydrated.chat)
        value = hydrated.model_dump()
    else:
        await check_upload(db, row)
        value = FileModel.model_validate(row).model_dump(exclude={'path'})
        if row.path:
            try:
                raw = await asyncio.to_thread(local_path(row).read_bytes)
            except OSError:
                raise HTTPException(409, 'Cannot read the original upload.') from None
            value['bytes'] = base64.b64encode(raw).decode()
        else:
            value['bytes'] = base64.b64encode(((row.data or {}).get('content') or '').encode()).decode()
    digest = hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()
    return {'source_hash': digest, 'value': value}


async def retire_chat(db, item_id):
    await db.execute(update(AutomationRun).filter_by(chat_id=item_id).values(chat_id=None))
    await delete_resource_tags('chat', [item_id], db)
    for table in (ChatMessage, ChatViewState, ChatFile):
        await db.execute(delete(table).filter_by(chat_id=item_id))
    await db.execute(delete(Chat).filter_by(id=item_id))


async def retire_file(db, record):
    """A crash after unlink is retried from the persisted, verified cleaning state."""
    file = await db.scalar(select(File).filter_by(id=record.id, user_id=record.user_id).with_for_update())
    if not file:
        raise HTTPException(409, 'Original file entry missing.')
    collection = f'file-{file.id}'
    if await ASYNC_VECTOR_DB_CLIENT.has_collection(collection):
        await ASYNC_VECTOR_DB_CLIENT.delete_collection(collection)
        if await ASYNC_VECTOR_DB_CLIENT.has_collection(collection):
            raise HTTPException(409, 'File index removal failed.')
    if file.path:
        await asyncio.to_thread(local_path(file).unlink, missing_ok=True)
    await db.execute(delete(ChatFile).filter_by(file_id=file.id))
    await db.delete(file)
