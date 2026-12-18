"""Private SQLite store for BBS threads, residents and both search indexes.

No dependency on the chat ORM. All identities in this file belong to synthetic
residents. Public posts are selected explicitly, never serialized with author rows.
"""

import json
import math
import random
import re
import sqlite3
import time
import unicodedata
from contextlib import closing, contextmanager
from functools import lru_cache
from pathlib import Path

import numpy as np

PAGE = 40
CAP = 1000
SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER, web INTEGER, interval INTEGER, dimensions INTEGER
);
INSERT OR IGNORE INTO settings VALUES (1,0,1,0,NULL);
CREATE TABLE IF NOT EXISTS threads (
    id INTEGER PRIMARY KEY, title TEXT NOT NULL, updated INTEGER, bump INTEGER, count INTEGER, closed INTEGER
);
CREATE INDEX IF NOT EXISTS thread_page ON threads(closed,bump);
CREATE TABLE IF NOT EXISTS posts (
    id INTEGER PRIMARY KEY, thread_id INTEGER REFERENCES threads, number INTEGER, name TEXT, body TEXT,
    created INTEGER, deleted INTEGER DEFAULT 0, UNIQUE(thread_id,number)
);
CREATE INDEX IF NOT EXISTS live_posts ON posts(id) WHERE deleted=0;
CREATE TABLE IF NOT EXISTS hours (hour INTEGER PRIMARY KEY, posts INTEGER);
CREATE TABLE IF NOT EXISTS residents (id INTEGER PRIMARY KEY, profile TEXT, frequency REAL, turn INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS authors (post INTEGER PRIMARY KEY REFERENCES posts, resident INTEGER REFERENCES residents);
CREATE INDEX IF NOT EXISTS history ON authors(resident,post);
CREATE TABLE IF NOT EXISTS replies (
    parent INTEGER REFERENCES posts, child INTEGER REFERENCES posts, recipient INTEGER REFERENCES residents,
    PRIMARY KEY(parent,child)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS reply_post ON replies(child);
CREATE INDEX IF NOT EXISTS inbox ON replies(recipient,child);
CREATE VIRTUAL TABLE IF NOT EXISTS words USING fts5(tokens, content='');
CREATE TABLE IF NOT EXISTS vectors (post INTEGER PRIMARY KEY REFERENCES posts, embedding BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS bands (
    code INTEGER, post INTEGER REFERENCES posts, PRIMARY KEY(code,post)
) WITHOUT ROWID;
PRAGMA application_id=0x42425331;
PRAGMA user_version=1;
"""
POST = 'p.id, p.thread_id, p.number, p.name, p.body, p.created, p.deleted'
THREAD = 't.id, t.title, t.updated, t.count, t.closed'
MINE = 'EXISTS (SELECT 1 FROM authors a WHERE a.post=p.id AND a.resident=?) AS mine'


def _records(rows):
    records = []
    for row in rows:
        item = dict(row)
        for flag in ('deleted', 'closed', 'mine'):
            if flag in item:
                item[flag] = bool(item[flag])
        records.append(item)
    return records


def _tokens(text):
    # Phrases of character tokens also match one- and two-character Japanese
    # queries. Hex keeps punctuation and FTS operators literal.
    return ' '.join(format(ord(c), 'x') for c in unicodedata.normalize('NFKC', text).casefold())


def _field(value, size, multiline=False):
    if not isinstance(value, str) or len(value) > size:
        raise ValueError('Invalid length')
    if any(unicodedata.category(c) in {'Cc', 'Cs', 'Zl', 'Zp'} and not (multiline and c in '\r\n\t') for c in value):
        raise ValueError('Invalid character')
    return value.strip()


def _vector(values, dimensions):
    v = np.asarray(values, dtype='<f4')
    if v.ndim != 1 or not 0 < v.size <= 16384 or (dimensions and v.size != dimensions):
        raise ValueError('Invalid vector dimensions')
    norm = np.linalg.norm(v)
    if not math.isfinite(norm) or norm <= 0:
        raise ValueError('Invalid vector')
    return v


# Random-hyperplane locality-sensitive hashing. Query a bounded neighborhood
# in each of eight independent prefix indexes, then score actual float32
# vectors. Small boards are searched exactly. The seed is part of schema v1.
BANDS = 8
BITS = 24
WINDOW = 128
EXACT = 2 * BANDS * WINDOW


@lru_cache(maxsize=2)
def _planes(dimensions):
    rng = np.random.Generator(np.random.PCG64(1))
    return rng.standard_normal((BANDS * BITS, dimensions), dtype=np.float32)


def _codes(vector):
    bits = np.einsum('ij,j->i', _planes(vector.size), vector) >= 0
    for i, row in enumerate(np.packbits(bits).reshape(BANDS, BITS // 8)):
        yield (i << BITS) + int.from_bytes(row, 'big')


def _index(db, post, title, body, values):
    db.execute('INSERT INTO words(rowid,tokens) VALUES(?,?)', (post, _tokens(title + '\n' + body)))
    db.executemany('INSERT INTO bands VALUES(?,?)', [(key, post) for key in _codes(values)])


def _nearest(db, vector, limit):
    vector = vector / np.linalg.norm(vector)
    if db.execute('SELECT 1 FROM posts WHERE deleted=0 LIMIT 1 OFFSET ?', (EXACT,)).fetchone():
        ids = set()
        for code in _codes(vector):
            first = (code >> BITS) << BITS
            for lo, hi, order in ((first, code, 'DESC'), (code, first + (1 << BITS) - 1, 'ASC')):
                rows = db.execute(
                    f'SELECT post FROM bands WHERE code BETWEEN ? AND ? ORDER BY code {order}, post {order} LIMIT ?',
                    (lo, hi, WINDOW),
                )
                ids.update(row[0] for row in rows)
        rows = db.execute(f'SELECT post, embedding FROM vectors WHERE post IN ({",".join("?" * len(ids))})', tuple(ids))
    else:
        rows = db.execute('SELECT post, embedding FROM vectors')
    scores = []
    while batch := rows.fetchmany(128):
        matrix = np.stack([np.frombuffer(r['embedding'], dtype='<f4') for r in batch])
        cosine = np.einsum('ij,j->i', matrix, vector) / np.linalg.norm(matrix, axis=1)
        scores.extend((score, row['post']) for score, row in zip(cosine, batch, strict=True))
    return [post for _, post in sorted(scores, reverse=True)[:limit]]


def _frequency(profile):
    frequency = float(profile.get('frequency', 1))
    if not math.isfinite(frequency) or frequency <= 0:
        raise ValueError('Invalid frequency')
    return frequency


def _mark(db, resident_id, seen, profile):
    result = db.execute(
        'UPDATE residents SET turn=(SELECT MAX(turn)+1 FROM residents), profile=?, frequency=? WHERE id=?',
        (json.dumps(profile, ensure_ascii=False), _frequency(profile), resident_id),
    )
    if result.rowcount != 1:
        raise LookupError('Unknown resident')
    # Only acknowledge replies available at the start of the turn.
    db.execute('UPDATE replies SET recipient=NULL WHERE recipient=? AND child<=?', (resident_id, seen))


def _anchors(db, thread_id, body):
    numbers = {int(n) for n in re.findall(r'>>([0-9]+)', body)}
    if not numbers:
        return []
    if not thread_id or min(numbers) < 1 or max(numbers) > CAP:
        raise ValueError('Invalid reply')
    targets = db.execute(
        f'SELECT id FROM posts WHERE thread_id=? AND deleted=0 AND number IN ({",".join("?" * len(numbers))})',
        (thread_id, *numbers),
    ).fetchall()
    if len(targets) != len(numbers):
        raise ValueError('Missing reply target')
    return [row['id'] for row in targets]


def _active(db):
    return _records(
        db.execute(f"""
        SELECT {THREAD} FROM threads t JOIN (
            SELECT thread_id, COUNT(*) AS activity FROM (
                SELECT thread_id FROM posts WHERE deleted=0 ORDER BY id DESC LIMIT 300
            ) GROUP BY thread_id
        ) ON t.id=thread_id WHERE t.closed=0 ORDER BY activity DESC,t.bump DESC LIMIT 10
    """)
    )


def _thread(db, thread_id):
    rows = _records(db.execute(f'SELECT {THREAD} FROM threads t WHERE id=?', (thread_id,)))
    if not rows:
        raise LookupError('Unknown thread')
    return rows[0]


def _related(db, interest):
    if not interest:
        return []
    return _records(
        db.execute(
            f'SELECT {THREAD} FROM threads t WHERE t.id IN (SELECT p.thread_id FROM posts p WHERE p.id IN '
            '(SELECT rowid FROM words WHERE words MATCH ? ORDER BY rowid DESC LIMIT 40)) '
            'ORDER BY t.bump DESC LIMIT 6',
            ('"' + _tokens(interest) + '"',),
        )
    )


def _reject_repeat(db, thread_id, title, body):
    if thread_id is None:
        latest = db.execute('SELECT title FROM threads ORDER BY id DESC LIMIT 1').fetchone()
        if latest and latest['title'] == title:
            raise ValueError('Repeated thread')
    else:
        latest = db.execute(
            'SELECT body FROM posts WHERE thread_id=? ORDER BY number DESC LIMIT 1', (thread_id,)
        ).fetchone()
        if latest and latest['body'] == body:
            raise ValueError('Repeated post')


class Store:
    def __init__(self, path: Path):
        self.path = Path(path).resolve()
        source = Path(__file__).resolve().parents[3]
        if self.path.is_relative_to(source) or any((d / '.git').exists() for d in self.path.parents):
            raise ValueError('Use private storage outside Git')

    @contextmanager
    def _session(self, write=False):
        with closing(sqlite3.connect(self.path.as_uri() + '?mode=rw', uri=True)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA foreign_keys=ON')
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield db

    def init(self, profiles):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not self.path.exists():
            self.path.touch(mode=0o600, exist_ok=False)
        with closing(sqlite3.connect(self.path)) as db, db:
            version = db.execute('PRAGMA user_version').fetchone()[0]
            application = db.execute('PRAGMA application_id').fetchone()[0]
            if version == 0 and not application:
                if db.execute('SELECT 1 FROM sqlite_master LIMIT 1').fetchone():
                    raise ValueError('Expected an empty database')
            elif version != 1 or application != 0x42425331:
                raise ValueError('Unknown BBS schema')
            db.execute('PRAGMA journal_mode=WAL')
            if version == 0:
                db.executescript('BEGIN IMMEDIATE;\n' + SCHEMA)
            else:
                db.execute('BEGIN IMMEDIATE')
            if not db.execute('SELECT 1 FROM residents LIMIT 1').fetchone():
                db.executemany(
                    'INSERT INTO residents(profile,frequency) VALUES (?,?)',
                    [(json.dumps(p, ensure_ascii=False), _frequency(p)) for p in profiles],
                )

    def rebuild_indexes(self):
        """Offline maintenance for a private copy. Do not regenerate or rewrite the original embeddings."""
        with self._session(write=True) as db:
            if (
                db.execute('PRAGMA application_id').fetchone()[0] != 0x42425331
                or db.execute('PRAGMA user_version').fetchone()[0] != 1
            ):
                raise ValueError('Unknown BBS schema')
            if db.execute('PRAGMA foreign_key_check').fetchone():
                raise ValueError('Inconsistent references')
            dims = db.execute('SELECT dimensions FROM settings').fetchone()[0]
            db.execute("INSERT INTO words(words) VALUES('delete-all')")
            db.execute('DELETE FROM bands')
            rows = db.execute(
                'SELECT p.id,p.body,p.number,t.title,v.embedding FROM posts p JOIN threads t ON p.thread_id=t.id '
                'LEFT JOIN vectors v ON v.post=p.id WHERE p.deleted=0'
            )
            for row in rows:
                if not dims or row['embedding'] is None:
                    raise ValueError('Missing vector')
                values = _vector(np.frombuffer(row['embedding'], dtype='<f4'), dims)
                _index(db, row['id'], row['title'] if row['number'] == 1 else '', row['body'], values)
            db.execute("INSERT INTO words(words) VALUES('integrity-check')")

    def threads(self, archive=False, before=0):
        with self._session() as db:
            rows = db.execute(
                f'SELECT {THREAD},bump FROM threads t WHERE closed=? AND bump<? ORDER BY bump DESC LIMIT ?',
                (archive, before or 2**63 - 1, PAGE + 1),
            ).fetchall()
            items = _records(rows[:PAGE])
            cursor = items[-1]['bump'] if len(rows) > PAGE else None
            for item in items:
                del item['bump']
            return {'items': items, 'next': cursor}

    def thread(self, thread_id):
        with self._session() as db:
            thread = _thread(db, thread_id)
            rows = db.execute(f'SELECT {POST} FROM posts p WHERE thread_id=? ORDER BY number', (thread_id,))
            return {'thread': thread, 'posts': _records(rows)}

    def read(self, thread_id, resident_id, after=0):
        with self._session() as db:
            thread = _thread(db, thread_id)
            rows = db.execute(
                f'SELECT {POST},{MINE} FROM posts p WHERE thread_id=? AND number>? '
                f'ORDER BY number {"ASC" if after else "DESC"} LIMIT 15',
                (resident_id, thread_id, after),
            )
            posts = _records(rows)
            return {'thread': thread, 'posts': posts if after else posts[::-1]}

    def search(self, query, vector=None, limit=50, resident_id=None):
        query = _field(query, 256)
        if not query or not 1 <= limit <= 100:
            raise ValueError('Invalid query')
        fields = POST + ',t.title' + (',' + MINE if resident_id is not None else '')
        params = [resident_id] if resident_id is not None else []
        with self._session() as db:
            if vector is None:
                expression = ' AND '.join('"' + _tokens(term) + '"' for term in query.split())
                hits = db.execute(
                    'SELECT rowid FROM words WHERE words MATCH ? ORDER BY rowid DESC LIMIT ?', (expression, limit)
                )
                ids = [r[0] for r in hits]
            else:
                dims = db.execute('SELECT dimensions FROM settings').fetchone()[0]
                ids = _nearest(db, _vector(vector, dims), limit)
            if not ids:
                return []
            rows = db.execute(
                f'SELECT {fields} FROM posts p JOIN threads t ON t.id=p.thread_id '
                f'WHERE p.deleted=0 AND p.id IN ({",".join("?" * len(ids))})',
                (*params, *ids),
            )
            results = {item['id']: item for item in _records(rows)}
            return [results[key] for key in ids]

    def post(self, thread_id, title, name, body, vector, resident_id=None, guard=None, mark=None):
        title = _field(title, 120)
        name = _field(name, 40) or '名無しさん'
        body = _field(body, 4000, multiline=True)
        if not body or (thread_id is None) != bool(title):
            raise ValueError('Specify a title for new threads only')
        with self._session(write=True) as db:
            dims = db.execute('SELECT dimensions FROM settings').fetchone()[0]
            values = _vector(vector, dims)
            if resident_id is not None:
                _reject_repeat(db, thread_id, title, body)
            if not dims:
                db.execute('UPDATE settings SET dimensions=?', (values.size,))
            targets = _anchors(db, thread_id, body)
            now = int(time.time())
            if thread_id is None:
                thread_id = db.execute('INSERT INTO threads(title) VALUES (?)', (title,)).lastrowid
                number = 1
            else:
                thread = _thread(db, thread_id)
                if thread['closed']:
                    raise ValueError('Thread closed')
                number = thread['count'] + 1
            post = db.execute(
                'INSERT INTO posts(thread_id,number,name,body,created) VALUES(?,?,?,?,?)',
                (thread_id, number, name, body, now),
            ).lastrowid
            db.execute(
                'UPDATE threads SET count=?,updated=?,bump=?,closed=? WHERE id=?',
                (number, now, post, number == CAP, thread_id),
            )
            if resident_id is not None:
                db.execute('INSERT INTO authors VALUES(?,?)', (post, resident_id))
            db.executemany(
                'INSERT INTO replies VALUES(?,?,(SELECT resident FROM authors WHERE post=? AND resident IS NOT ?))',
                [(parent, post, parent, resident_id) for parent in targets],
            )
            db.execute('INSERT INTO vectors VALUES(?,?)', (post, values.tobytes()))
            _index(db, post, title, body, values)
            db.execute(
                'INSERT INTO hours VALUES(?,1) ON CONFLICT(hour) DO UPDATE SET posts=posts+1',
                (now // 3600 * 3600,),
            )
            if mark is not None:
                _mark(db, resident_id, *mark)
            if guard is not None and not guard():
                raise ValueError('Cancelled turn')
            return dict(id=post, thread_id=thread_id, number=number, name=name, body=body, created=now, deleted=False)

    def delete(self, post_id):
        with self._session(write=True) as db:
            row = db.execute(
                'SELECT p.*,v.embedding FROM posts p JOIN vectors v ON p.id=v.post WHERE p.id=?', (post_id,)
            ).fetchone()
            if not row:
                raise LookupError('Unknown post')
            title = ''
            if row['number'] == 1:
                title = _thread(db, row['thread_id'])['title']
                db.execute('UPDATE threads SET title=? WHERE id=?', ('削除済み', row['thread_id']))
            db.execute("UPDATE posts SET deleted=1,name='',body='' WHERE id=?", (post_id,))
            db.execute('DELETE FROM authors WHERE post=?', (post_id,))
            db.execute('DELETE FROM replies WHERE parent=? OR child=?', (post_id, post_id))
            db.execute(
                "INSERT INTO words(words,rowid,tokens) VALUES('delete',?,?)",
                (post_id, _tokens(title + '\n' + row['body'])),
            )
            db.executemany(
                'DELETE FROM bands WHERE code=? AND post=?',
                [(key, post_id) for key in _codes(np.frombuffer(row['embedding'], dtype='<f4'))],
            )
            db.execute('DELETE FROM vectors WHERE post=?', (post_id,))
            db.execute('UPDATE hours SET posts=posts-1 WHERE hour=?', (row['created'] // 3600 * 3600,))

    def close(self, thread_id):
        with self._session(write=True) as db:
            if not db.execute('UPDATE threads SET closed=1 WHERE id=?', (thread_id,)).rowcount:
                raise LookupError('Unknown thread')

    def settings(self):
        with self._session() as db:
            row = db.execute('SELECT enabled,web,interval FROM settings').fetchone()
            return dict(enabled=bool(row['enabled']), web=bool(row['web']), interval=row['interval'])

    def configure(self, enabled, web, interval):
        if type(interval) is not int or interval < 0:
            raise ValueError('Invalid interval')
        with self._session(write=True) as db:
            db.execute('UPDATE settings SET enabled=?,web=?,interval=?', (enabled, web, interval))

    def choose(self):
        with self._session() as db:
            rows = db.execute('SELECT id,frequency,turn FROM residents ORDER BY turn,id').fetchall()
            if not rows:
                raise LookupError('No residents')
            waiting = {r[0] for r in db.execute('SELECT DISTINCT recipient FROM replies WHERE recipient IS NOT NULL')}
            active = set()
            for thread in _active(db):
                participants = db.execute(
                    'SELECT DISTINCT a.resident FROM posts p JOIN authors a ON a.post=p.id WHERE p.thread_id=?',
                    (thread['id'],),
                )
                active.update(r[0] for r in participants)
            pool = {r['id']: r['frequency'] for r in rows}
            if len(pool) > 1 and rows[-1]['turn']:
                pool.pop(rows[-1]['id'])
            quiet = set(list(pool)[: max(1, len(pool) // 10)])
            groups = [(waiting, 45), (active, 25), (set(pool), 20), (quiet, 10)]
            choices = [(sorted(pool.keys() & keys), weight) for keys, weight in groups if pool.keys() & keys]
            options, weights = zip(*choices, strict=True)
            group = random.choices(options, weights=weights)[0]
            return random.choices(group, weights=[pool[key] for key in group])[0]

    def context(self, resident_id):
        with self._session() as db:
            resident = db.execute('SELECT profile FROM residents WHERE id=?', (resident_id,)).fetchone()
            if not resident:
                raise LookupError('Unknown resident')
            memory = _records(
                db.execute(
                    f'SELECT {POST},t.title FROM authors a JOIN posts p ON p.id=a.post '
                    'JOIN threads t ON t.id=p.thread_id '
                    'WHERE a.resident=? ORDER BY a.post DESC LIMIT 15',
                    (resident_id,),
                )
            )
            participating = _records(
                db.execute(
                    f'SELECT {THREAD} FROM threads t JOIN (SELECT DISTINCT p.thread_id FROM authors a '
                    'JOIN posts p ON p.id=a.post WHERE a.resident=? ORDER BY a.post DESC LIMIT 10) ON thread_id=t.id '
                    'ORDER BY t.bump DESC',
                    (resident_id,),
                )
            )
            replies = _records(
                db.execute(
                    f'SELECT {POST},t.title FROM posts p JOIN threads t ON t.id=p.thread_id WHERE p.id IN '
                    '(SELECT DISTINCT child FROM replies WHERE recipient=? ORDER BY child LIMIT 15) ORDER BY p.id DESC',
                    (resident_id,),
                )
            )
            recent = _records(db.execute(f'SELECT {THREAD} FROM threads t WHERE closed=0 ORDER BY bump DESC LIMIT 15'))
            seen = replies[0]['id'] if replies else db.execute('SELECT IFNULL(MAX(id),0) FROM posts').fetchone()[0]
            profile = json.loads(resident[0])
            return dict(
                profile=profile,
                seen=seen,
                memory=memory,
                replies=replies,
                related=_related(db, profile.get('interest')),
                participating=participating,
                recent=recent,
                active=_active(db),
            )

    def mark(self, resident_id, seen, profile, guard=None):
        with self._session(write=True) as db:
            _mark(db, resident_id, seen, profile)
            if guard is not None and not guard():
                raise ValueError('Cancelled turn')

    def _counts(self, db):
        now = int(time.time())
        day = (now + 9 * 3600) // 86400 * 86400 - 9 * 3600
        counts = db.execute(
            'SELECT COALESCE(SUM(posts),0),COALESCE(SUM(posts) FILTER(WHERE hour>=?),0) FROM hours', (day,)
        ).fetchone()
        first = db.execute('SELECT created FROM posts WHERE deleted=0 ORDER BY id LIMIT 1').fetchone()
        return dict(
            posts=counts[0],
            today=counts[1],
            first=first[0] if first else None,
            threads=db.execute('SELECT IFNULL(MAX(id),0) FROM threads').fetchone()[0],
        )

    def activity(self):
        with self._session() as db:
            result = self._counts(db)
            rows = db.execute('SELECT hour,posts FROM hours WHERE hour>? ORDER BY hour', (int(time.time()) - 86400,))
            return dict(result, hourly_24h=[dict(row) for row in rows])

    def stats(self):
        with self._session() as db:
            result = self._counts(db)
            dims = db.execute('SELECT COALESCE(dimensions,0) FROM settings').fetchone()[0]
            return dict(
                result,
                db_bytes=db.execute('PRAGMA page_count').fetchone()[0] * db.execute('PRAGMA page_size').fetchone()[0],
                vector_bytes=result['posts'] * dims * 4,
                residents=db.execute('SELECT COUNT(*) FROM residents').fetchone()[0],
                last30=db.execute(
                    'SELECT COALESCE(SUM(posts),0) FROM hours WHERE hour>?', (int(time.time()) - 30 * 86400,)
                ).fetchone()[0],
            )
