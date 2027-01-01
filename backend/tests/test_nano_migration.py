"""Exercise the release snapshot's model migration on an isolated SQLite database."""

import io
import json
import shutil
import sqlite3
import tempfile
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path
from runpy import run_path
from unittest import TestCase

from open_webui.models.access_grants import AccessGrant
from open_webui.models.chat_messages import ChatMessage
from open_webui.models.chats import Chat
from open_webui.models.config import Config
from open_webui.models.files import File
from open_webui.models.model_history import ModelHistory, model_snapshot
from open_webui.models.models import Model
from open_webui.models.users import User
from open_webui.models.vault import VaultKey, VaultRecord
from open_webui.utils.lan_models import NANO_MODEL as NEW, QWEN_MODEL as OLD
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

# release-lan-chat.sh runs tests from a clean archive with no .git or external deployment files.
migrate = run_path(str(Path(__file__).resolve().parents[2] / 'deploy/lan-chat/nano_model.py'))['migrate']
PRIOR = '00000000-0000-4000-8000-000000000001'
VERSION = '00000000-0000-4000-8000-000000000002'
OPTIONS = dict(prior=PRIOR, version=VERSION, stamp=100)
PRIVATE = 'synthetic-private-marker'


def dump(path):
    with closing(sqlite3.connect(path)) as db:
        return tuple(db.iterdump())


def retained(db):
    return {
        'schema': db.execute('SELECT * FROM sqlite_schema ORDER BY name').fetchall(),
        'settings': db.execute("SELECT * FROM config WHERE key != 'ui.default_models' ORDER BY key").fetchall(),
        'history': db.execute('SELECT * FROM model_history WHERE model_id=? ORDER BY id', (OLD,)).fetchall(),
        'registration': db.execute(
            'SELECT user_id,base_model_id,is_active,params,meta,created_at,updated_at FROM model'
        ).fetchall(),
        **{
            name: db.execute(f'SELECT * FROM {name} ORDER BY rowid').fetchall()
            for name in ('user', 'chat', 'chat_message', 'file', 'vault_key', 'vault_record')
        },
    }


class NanoMigrationTests(TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'fixture #1.db'
        engine = create_engine('sqlite:///' + str(self.path))
        try:
            for table in (
                Model,
                ModelHistory,
                AccessGrant,
                Config,
                User,
                Chat,
                ChatMessage,
                File,
                VaultKey,
                VaultRecord,
            ):
                table.__table__.create(engine)
            model = Model(
                id=OLD,
                name=OLD,
                user_id='owner',
                version_id=PRIOR,
                created_at=4,
                updated_at=9,
                params={'system': '短く回答してください。', 'function_calling': 'native'},
                meta={'hidden': False, 'chat_variables_schema': [{'name': 'topic'}], 'capabilities': {'vision': True}},
            )
            self.snapshot = model_snapshot(model)
            with Session(engine) as session:
                session.add_all(
                    [
                        model,
                        ModelHistory(id='initial', model_id=OLD, snapshot={}, user_id='owner', created_at=4),
                        ModelHistory(
                            id=PRIOR,
                            model_id=OLD,
                            parent_id='initial',
                            snapshot=self.snapshot,
                            user_id='owner',
                            created_at=9,
                        ),
                        Config(key='ui.default_models', value=OLD, updated_at=9),
                        Config(key='rag.embedding_model', value='Qwen3-Embedding-0.6B'),
                        Config(key='system_model.params', value={'temperature': 0.25}),
                        User(id='owner', role='admin', name='Test', settings={'models': [OLD]}),
                        User(id='vault', role='user', name='Test', encrypted_storage=True),
                        Chat(id='original', user_id='owner', chat={'models': [OLD]}),
                        ChatMessage(id='first', chat_id='original', role='assistant', model_id=OLD, content=PRIVATE),
                        File(id='file', user_id='owner', filename='sample.txt', data={'content': PRIVATE}),
                        VaultKey(user_id='vault', envelope={}, proof_hash='x' * 64, version=1, migrating=False),
                        VaultRecord(
                            user_id='vault',
                            kind='chat',
                            id='opaque',
                            revision=1,
                            label='encoded',
                            payload='synthetic-ciphertext',
                            updated_at=3,
                        ),
                    ]
                )
                for kind, principal, key, permission in (
                    ('model', 'user', 'owner', 'write'),
                    ('model', 'group', 'readers', 'read'),
                    ('file', 'user', 'owner', 'read'),
                ):
                    session.add(
                        AccessGrant(
                            id=kind + key,
                            resource_type=kind,
                            resource_id=OLD,
                            principal_type=principal,
                            principal_id=key,
                            permission=permission,
                            created_at=5,
                        )
                    )
                session.commit()
        finally:
            engine.dispose()

    def test_switch_and_rollback_change_only_registration_grants_and_default(self):
        original = dump(self.path)
        with closing(sqlite3.connect(self.path)) as db:
            before = retained(db)
            grants = db.execute('SELECT * FROM access_grant ORDER BY id').fetchall()
            output = io.StringIO()
            with redirect_stdout(output), redirect_stderr(output):
                migrate(self.path, **OPTIONS)
            self.assertEqual(output.getvalue(), '')
            self.assertEqual(retained(db), before)
            self.assertEqual(db.execute('SELECT id,name,version_id FROM model').fetchall(), [(NEW, NEW, VERSION)])
            [default] = db.execute("SELECT value FROM config WHERE key='ui.default_models'").fetchone()
            self.assertEqual(json.loads(default), NEW)
            moved = [(key, kind, NEW if kind == 'model' else ref, *rest) for key, kind, ref, *rest in grants]
            self.assertEqual(db.execute('SELECT * FROM access_grant ORDER BY id').fetchall(), moved)
            [row] = db.execute(
                'SELECT id,parent_id,user_id,created_at,snapshot FROM model_history WHERE model_id=?', (NEW,)
            ).fetchall()
            self.assertEqual(row[:4], (VERSION, None, 'owner', OPTIONS['stamp']))
            self.assertEqual(json.loads(row[4]), dict(self.snapshot, name=NEW))
            self.assertNotIn(PRIVATE, row[4])
            self.assertIsNone(db.execute('PRAGMA foreign_key_check').fetchone())
        migrate(self.path, **OPTIONS, reverse=True)
        self.assertEqual(dump(self.path), original)

    def test_rollback_preserves_intervening_chat_and_vault_writes(self):
        migrate(self.path, **OPTIONS)
        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            db.execute(
                "INSERT INTO chat(id, user_id, chat) VALUES ('later', 'owner', ?)", (json.dumps({'model': NEW}),)
            )
            db.execute(
                "INSERT INTO chat_message(id, chat_id, role, model_id) VALUES ('reply', 'later', 'assistant', ?)",
                (NEW,),
            )
            db.execute("UPDATE vault_record SET revision=2, payload='updated-ciphertext'")
            before = retained(db)
            migrate(self.path, **OPTIONS, reverse=True)
            self.assertEqual(retained(db), before)

    def rejected(self, sql='', *, error=ValueError, **overrides):
        # Each drift scenario begins from an independent copy of the same synthetic state.
        clone = self.path.with_name('drift.db')
        shutil.copyfile(self.path, clone)
        with closing(sqlite3.connect(clone)) as db:
            db.executescript(sql)
        before = dump(clone)
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output), self.assertRaises(error) as exc:
            migrate(clone, **{**OPTIONS, **overrides})
        self.assertNotIn(PRIVATE, str(exc.exception) + output.getvalue())
        self.assertEqual(dump(clone), before)

    def test_rejects_drift_and_malformed_registrations_without_partial_writes(self):
        self.rejected(prior='stale')
        for sql in (
            "UPDATE model SET is_active=0",
            "UPDATE model SET base_model_id='indirect'",
            "UPDATE model SET name='unexpected'",
            "INSERT INTO model(id) VALUES ('other')",
            "UPDATE model SET params='{}'",
            "UPDATE model SET meta='{'",
            "UPDATE config SET value='null' WHERE key='ui.default_models'",
            "DELETE FROM access_grant WHERE resource_type='model'",
            f"UPDATE access_grant SET resource_id='{NEW}' WHERE principal_type='group'",
            f"UPDATE model_history SET model_id='{NEW}' WHERE id='initial'",
            f"DELETE FROM model_history WHERE id='{PRIOR}'",
            "DELETE FROM vault_key",
        ):
            with self.subTest(sql=sql):
                self.rejected(sql)
        self.rejected('DROP TABLE config', error=sqlite3.OperationalError)
        self.rejected(
            "CREATE TRIGGER reject_default BEFORE UPDATE ON config BEGIN SELECT RAISE(ABORT,'test'); END;",
            error=sqlite3.IntegrityError,
        )

    def test_rejects_stale_rollback_and_preserves_admin_edits(self):
        migrate(self.path, **OPTIONS)
        self.rejected()
        self.rejected(reverse=True, version='unexpected')
        self.rejected(reverse=True, prior='initial')
        self.rejected("UPDATE model SET params='{}'", reverse=True)
        self.rejected(f"UPDATE model_history SET snapshot='{{}}' WHERE id='{PRIOR}'", reverse=True)

    def test_rollback_cannot_orphan_history_after_reselecting_the_first_version(self):
        migrate(self.path, **OPTIONS)
        # The selected version can still be ours even when a later edit exists.
        self.rejected(
            "INSERT INTO model_history(id,model_id,parent_id,snapshot,user_id,created_at) "
            f"VALUES('later','{NEW}','{VERSION}','{{}}','owner',101)",
            reverse=True,
        )
        self.rejected(f"UPDATE model_history SET parent_id='{VERSION}' WHERE id='initial'", reverse=True)

    def test_missing_database_is_never_created(self):
        missing = self.path.with_name('absent.db')
        with self.assertRaises(FileNotFoundError):
            migrate(missing, **OPTIONS)
        self.assertFalse(missing.exists())
