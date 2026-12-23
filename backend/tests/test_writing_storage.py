"""Private style storage, version conflicts, account upgrades and interrupted migration."""

import base64
import json
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException, Response
from open_webui.models.vault import Chat, File
from open_webui.routers import vault
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

SAMPLE = {'id': 'letter', 'name': '手紙', 'description': '', 'rules': '', 'samples': ['見本です．']}
PLAIN = json.dumps([SAMPLE], ensure_ascii=False)


def packet(size):
    return base64.b64encode(bytes(size)).decode()


class StyleStorageTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        engine = create_async_engine('sqlite+aiosqlite:///:memory:')
        self.addAsyncCleanup(engine.dispose)
        async with engine.begin() as conn:
            for table in (vault.User, vault.VaultKey, vault.VaultRecord, vault.WritingStyles, Chat, File):
                await conn.run_sync(table.__table__.create)
        self.db = AsyncSession(engine, expire_on_commit=False)
        self.addAsyncCleanup(self.db.close)
        self.user = SimpleNamespace(id='owner', role='user')
        self.other = SimpleNamespace(id='other', role='admin')
        self.proof = vault.Proof(proof='a' * 64)
        for user in [self.user, self.other]:
            self.db.add(vault.User(id=user.id, name='Synthetic', role=user.role))
        await self.db.commit()
        self.allowed = AsyncMock()
        for mock in [
            patch.object(vault.Chats, 'require_chat_creation_permission', self.allowed),
            patch.object(vault, 'check_setup', AsyncMock()),
            patch.object(vault, 'check_migration', AsyncMock()),
        ]:
            mock.start()
            self.addCleanup(mock.stop)

    async def denied(self, status, operation):
        with self.assertRaises(HTTPException) as err:
            await operation
        self.assertEqual(err.exception.status_code, status)
        await self.db.rollback()

    def read(self, proof=None, user=None):
        return vault.read_styles(vault.StyleRead(proof=proof), user or self.user, self.db)

    def write(self, revision, payload, proof=None, user=None):
        form = vault.StyleWrite(owner=self.user.id, revision=revision, payload=payload, proof=proof)
        return vault.write_styles(form, user or self.user, self.db)

    async def setup_vault(self):
        form = vault.KeyForm(
            owner=self.user.id,
            version=0,
            proof=self.proof.proof,
            envelope=vault.Envelope(format=1, salt=packet(16), password=packet(60), recovery=packet(60)),
        )
        await vault.save_key(form, self.user, self.db)

    async def test_plain_ownership_limits_conflicts_and_revoked_permission(self):
        await self.denied(403, vault.owner(Response(), SimpleNamespace(role='pending')))
        self.assertEqual((await self.read())['revision'], 0)
        await self.denied(403, self.write(0, PLAIN, user=self.other))
        await self.denied(403, self.write(0, packet(80), self.proof.proof))
        for invalid in [
            '{}', 'wrong', json.dumps([SAMPLE] * 2),
            json.dumps([{**SAMPLE, 'samples': ['x' * 8001]}]),
            json.dumps([{**SAMPLE, 'samples': [], 'rules': '　'}]),
            json.dumps([{**SAMPLE, 'samples': [' ']}]),
            json.dumps([{**SAMPLE, 'useSamples': 'true'}]),
            json.dumps([{**SAMPLE, 'useSamples': 1}]),
            json.dumps([{**SAMPLE, 'analysisPending': None}]),
            json.dumps([{**SAMPLE, 'name': 'Ａ'}, {**SAMPLE, 'id': 'two', 'name': 'a'}]),
            json.dumps([{**SAMPLE, 'name': '標準'}]),
        ]:
            await self.denied(422, self.write(0, invalid))
        await self.denied(413, self.write(0, 'あ' * 700000))
        self.assertEqual((await self.write(0, PLAIN))['revision'], 1)
        self.assertIsNone((await self.read(user=self.other))['payload'])
        await self.denied(409, self.write(0, PLAIN))
        await self.denied(409, self.write(2, PLAIN))
        self.assertEqual((await self.read())['payload'], PLAIN)
        self.allowed.side_effect = HTTPException(403)
        await self.denied(403, self.write(1, PLAIN))
        self.assertEqual((await self.write(1, None))['revision'], 2)
        self.assertEqual((await self.read())['payload'], '[]')

    async def test_plain_profile_preserves_sample_preferences_without_analyzing(self):
        payload = json.dumps([dict(SAMPLE, useSamples=True, analysisPending=True)])
        await self.write(0, payload)
        self.assertEqual((await self.read())['payload'], payload)

    async def test_encrypted_requires_proof_and_ciphertext(self):
        await self.setup_vault()
        proof = self.proof.proof
        await self.denied(403, self.write(0, PLAIN))  # A stale tab still has normal UI.
        await self.denied(403, self.read())
        await self.denied(403, self.read('b' * 64))
        await self.denied(403, self.write(0, packet(80), 'b' * 64))
        await self.denied(403, self.read(proof, self.other))
        await self.denied(422, self.write(0, PLAIN, proof))
        await self.denied(422, self.write(0, packet(29), proof))
        with self.assertRaises(ValueError):
            self.write(0, packet(vault.STYLE_BYTES + 29), proof)
        self.assertEqual((await self.write(0, packet(80), proof))['revision'], 1)
        self.assertEqual((await self.read(proof))['payload'], packet(80))
        self.assertIsNone(await self.db.get(vault.WritingStyles, self.user.id))
        self.assertEqual(await vault.records(self.user, self.db), [])
        await self.denied(404, vault.read_record('styles', 'book', self.user, self.db))
        form = vault.RecordForm(proof=proof, revision=1, label=packet(40), payload=packet(80))
        await self.denied(403, vault.save_record('styles', 'book', form, self.user, self.db))
        await self.denied(409, self.write(0, packet(80), proof))
        self.allowed.side_effect = HTTPException(403)
        await self.write(1, None, proof)
        self.assertIsNone((await self.read(proof))['payload'])

    async def test_migration_with_only_styles_is_resumable_and_never_reopens_plaintext(self):
        await self.write(0, PLAIN)
        await self.setup_vault()
        self.assertEqual(await vault.pending(self.user, self.db), [{'kind': 'styles', 'id': 'book'}])
        await self.denied(403, self.read())
        await self.denied(409, self.read(self.proof.proof))
        await self.denied(403, self.write(1, PLAIN))
        await self.denied(409, vault.finish(self.proof, self.user, self.db))
        source = await vault.source('styles', 'book', self.proof, self.user, self.db)
        self.assertEqual(source['value'], [SAMPLE])
        form = vault.RecordForm(
            proof=self.proof.proof, revision=0, label=packet(36), payload=packet(85), source_hash='0' * 64
        )
        await self.denied(409, vault.save_record('styles', 'book', form, self.user, self.db))
        form.source_hash = source['source_hash']
        await vault.save_record('styles', 'book', form, self.user, self.db)
        self.assertEqual((await vault.records(self.user, self.db))[0]['source_hash'], form.source_hash)
        self.assertEqual((await vault.read_record('styles', 'book', self.user, self.db))['payload'], form.payload)
        confirm = vault.Revision(proof=self.proof.proof, revision=0)
        await self.denied(409, vault.confirm(None, 'styles', 'book', confirm, self.user, self.db))
        self.assertIsNotNone(await self.db.get(vault.WritingStyles, self.user.id))
        confirm.revision = 1
        await vault.confirm(None, 'styles', 'book', confirm, self.user, self.db)
        self.assertIsNone(await self.db.get(vault.WritingStyles, self.user.id))
        self.assertEqual(await vault.records(self.user, self.db), [])
        await vault.finish(self.proof, self.user, self.db)
        self.assertEqual((await self.read(self.proof.proof))['payload'], form.payload)
        await self.denied(403, self.write(0, PLAIN))
