"""Remove only the retired chat model registration after validating the replacement."""

import argparse
import json
from pathlib import Path
import sqlite3

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('database', type=Path)
args = parser.parse_args()
previous, current = 'Qwen3-32B', 'Qwen3.5-122B-A10B'
with sqlite3.connect(args.database.resolve().as_uri() + '?mode=rw', uri=True) as db:
    db.execute('BEGIN IMMEDIATE')
    row = db.execute("SELECT value FROM config WHERE key='ui.default_models'").fetchone()
    if not row or json.loads(row[0]) != current:
        raise SystemExit('Set the new default first')
    if not db.execute('SELECT 1 FROM model WHERE id=? AND is_active=1', (current,)).fetchone():
        raise SystemExit('Replacement model unavailable')
    if db.execute('SELECT 1 FROM model WHERE base_model_id=?', (previous,)).fetchone():
        raise SystemExit('A custom model still needs the retired model')
    db.execute("DELETE FROM access_grant WHERE resource_type='model' AND resource_id=?", (previous,))
    db.execute('DELETE FROM model WHERE id=?', (previous,))
    if db.execute('PRAGMA foreign_key_check').fetchone():
        raise SystemExit('Database integrity check failed')
