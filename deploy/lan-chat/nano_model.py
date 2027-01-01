"""Migrate a single registered local model with the application stopped.

Run on a restored copy first. The caller supplies a fresh version ID and a
timestamp so the restored copy can be compared directly with the live result.
The previous model snapshots and all chat data remain immutable.
"""

import json
import sqlite3
from pathlib import Path

OLD = 'Qwen3.5-122B-A10B'
NEW = 'Mistral-5-Nano-Preview'


def require(condition):
    if not condition:
        raise ValueError('Unexpected local model registration or permissions')


def migrate(database: Path, *, version: str, prior: str, stamp: int, reverse=False):
    source, target = (NEW, OLD) if reverse else (OLD, NEW)
    db = sqlite3.connect(database.resolve(strict=True).as_uri() + '?mode=rw', uri=True)
    try:
        with db:
            db.execute('PRAGMA foreign_keys=ON')
            db.execute('BEGIN IMMEDIATE')
            rows = db.execute(
                'SELECT id,name,user_id,base_model_id,is_active,params,meta,version_id FROM model'
            ).fetchall()
            require(len(rows) == 1)
            alias, name, owner, base, active, params, meta, previous = rows[0]
            require(alias == name == source and base is None and active == 1)
            default = db.execute("SELECT value FROM config WHERE key='ui.default_models'").fetchone()
            require(default and json.loads(default[0]) == source)
            grants = db.execute(
                "SELECT resource_id FROM access_grant WHERE resource_type='model' AND resource_id IN (?,?)",
                (source, target),
            ).fetchall()
            require(grants and all(row == (source,) for row in grants))
            snapshot = dict(name=source, base_model_id=base, params=json.loads(params), meta=json.loads(meta))
            for key in ('hidden', 'chat_variables_schema'):
                snapshot['meta'].pop(key, None)
            history = db.execute(
                'SELECT snapshot FROM model_history WHERE model_id=? AND id=?', (source, previous)
            ).fetchone()
            require(history and json.loads(history[0]) == snapshot)
            snapshot['name'] = target
            if reverse:
                # Only undo our own switch, never roll back subsequent admin edits.
                require(previous == version)
                require(not db.execute(
                    "SELECT 1 FROM model_history WHERE (model_id=? AND id<>?) OR parent_id=?", (NEW, version, version)
                ).fetchone())
                old = db.execute(
                    'SELECT snapshot FROM model_history WHERE model_id=? AND id=?', (OLD, prior)
                ).fetchone()
                require(old and json.loads(old[0]) == snapshot)
                new_version = prior
            else:
                require(previous == prior)
                require(not db.execute('SELECT 1 FROM model_history WHERE model_id=?', (NEW,)).fetchone())
                new_version = version
                db.execute(
                    'INSERT INTO model_history(id,model_id,parent_id,snapshot,user_id,commit_message,created_at) '
                    'VALUES(?,?,NULL,?,?,?,?)',
                    (version, NEW, json.dumps(snapshot), owner, 'Switch local chat model', stamp),
                )
            db.execute('UPDATE model SET id=?,name=?,version_id=? WHERE id=?', (target, target, new_version, source))
            db.execute(
                "UPDATE access_grant SET resource_id=? WHERE resource_type='model' AND resource_id=?", (target, source)
            )
            db.execute("UPDATE config SET value=? WHERE key='ui.default_models'", (json.dumps(target),))
            if reverse:
                db.execute('DELETE FROM model_history WHERE model_id=? AND id=?', (NEW, version))
            require(not db.execute('PRAGMA foreign_key_check').fetchone())
    finally:
        db.close()
