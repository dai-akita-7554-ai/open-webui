"""Check actual SQLite transaction boundaries with synthetic encrypted packets."""

import base64
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi import HTTPException
from open_webui.routers import vault
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine


def packet(length):
    return base64.b64encode(bytes(28 + length)).decode()


class AttachmentTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        engine = create_async_engine('sqlite+aiosqlite:///:memory:')
        self.addAsyncCleanup(engine.dispose)
        async with engine.begin() as connection:
            for table in [vault.VaultKey.__table__, vault.VaultRecord.__table__]:
                await connection.run_sync(table.create)
        self.db = AsyncSession(engine)
        self.addAsyncCleanup(self.db.close)
        self.user = SimpleNamespace(role='admin', id='owner')
        self.file = uuid4()
        self.proof = vault.Proof(proof='f' * 64)
        self.db.add(
            vault.VaultKey(
                user_id=self.user.id, proof_hash=self.proof.digest(), envelope={}, version=1, migrating=False
            )
        )
        await self.db.commit()
        for ctx in [
            patch.object(vault, 'CHUNK_BYTES', 4),
            patch.object(vault, 'attachment_limit', AsyncMock(return_value=8)),
            patch.object(vault.Chats, 'require_chat_creation_permission', AsyncMock()),
        ]:
            ctx.start()
            self.addCleanup(ctx.stop)

    async def put(self, i, size=7):
        last = i == 1
        chunk = vault.AttachmentChunk(
            position=i,
            proof=self.proof.proof,
            size=size,
            ciphertext=packet(size - 4 if last else 4),
            label=packet(1) if last else None,
            manifest=packet(2) if last else None,
        )
        await vault.store_chunk(self.file, chunk, self.user, self.db)

    async def test_atomic_publish_and_delete(self):
        await self.put(0)
        self.assertEqual(await vault.records(self.user, self.db), [])
        with self.assertRaises(HTTPException) as exc:
            await vault.read_chunk(self.file, 0, self.user, self.db)
        self.assertEqual(exc.exception.status_code, 404)
        await self.put(1)
        self.assertEqual(len(await vault.records(self.user, self.db)), 1)
        self.assertEqual(await vault.read_chunk(self.file, 0, self.user, self.db), packet(4))
        with self.assertRaises(HTTPException) as exc:
            await vault.read_chunk(self.file, 0, SimpleNamespace(id='other'), self.db)
        self.assertEqual(exc.exception.status_code, 404)
        rev = vault.Revision(proof=self.proof.proof, revision=1)
        await vault.remove_record('file', str(self.file), rev, self.user, self.db)
        self.assertIsNone(await self.db.scalar(vault.select(vault.VaultRecord)))

    async def test_limits_and_abandoned_parts(self):
        with self.assertRaises(HTTPException) as exc:
            await self.put(0, size=9)
        self.assertEqual(exc.exception.status_code, 413)
        await self.put(0)
        await vault.abandon_upload(self.file, self.proof, self.user, self.db)
        self.assertIsNone(await self.db.scalar(vault.select(vault.VaultRecord)))
        with self.assertRaises(HTTPException) as exc:
            await self.put(1)
        self.assertEqual(exc.exception.status_code, 409)
