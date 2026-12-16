"""Change the existing LAN Chat default with the Web UI stopped and backed up."""
import argparse
import json
from pathlib import Path
import sqlite3

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('root', type=Path)
parser.add_argument('--rollback', action='store_true')
args = parser.parse_args()
old, new = 'Qwen3-32B', 'Qwen3.5-122B-A10B'
if args.rollback:
    old, new = new, old
env = args.root / 'web.env'
lines = env.read_text().splitlines(keepends=True)
keys = [i for i, line in enumerate(lines) if line.startswith('DEFAULT_MODELS=')]
if len(keys) != 1 or lines[keys[0]].strip().split('=', 1)[1] not in (old, new):
    raise SystemExit('Unexpected DEFAULT_MODELS configuration')
lines[keys[0]] = f'DEFAULT_MODELS={new}\n'
pending = env.with_suffix('.pending')
with sqlite3.connect((args.root / 'web-data/webui.db').resolve().as_uri() + '?mode=rw', uri=True) as db:
    db.execute('BEGIN IMMEDIATE')
    row = db.execute("SELECT value FROM config WHERE key='ui.default_models'").fetchone()
    if not row or json.loads(row[0]) not in (old, new):
        raise SystemExit('Unexpected ui.default_models configuration')
    db.execute("UPDATE config SET value=?, updated_at=unixepoch() WHERE key='ui.default_models'",
               (json.dumps(new),))
    with pending.open('x') as stream:
        pending.chmod(0o600)
        stream.writelines(lines)
    pending.replace(env)
