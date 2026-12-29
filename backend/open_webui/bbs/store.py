"""Private SQLite store for BBS threads, residents and both search indexes.

No dependency on the chat ORM. All identities in this file belong to synthetic
residents. Public posts are selected explicitly, never serialized with author rows.
"""

import hashlib
import json
import math
import random
import re
import sqlite3
import time
import unicodedata
import zlib
from contextlib import closing, contextmanager
from functools import lru_cache
from itertools import islice
from pathlib import Path
from urllib.parse import urlsplit

import numpy as np

from open_webui.bbs import news

PAGE = 40
CAP = 1000
THREAD_LIMIT = 1000
THREAD_KEEP = 900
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
# Additive indexes and counters only. Older v1 readers can still read/write the
# board. The deletion trigger also clears derived data during a rollback.
NEWS_SCHEMA = """
CREATE TABLE IF NOT EXISTS news_links (
    post INTEGER REFERENCES posts, source BLOB, headline BLOB, created INTEGER, opening INTEGER,
    PRIMARY KEY(post,source)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS news_source ON news_links(source);
CREATE INDEX IF NOT EXISTS news_time ON news_links(created,post) WHERE opening=1;
CREATE TRIGGER IF NOT EXISTS forget_links AFTER UPDATE OF deleted ON posts WHEN new.deleted=1
BEGIN
    DELETE FROM news_links WHERE post=new.id;
END;
CREATE TABLE IF NOT EXISTS web_minutes (
    minute INTEGER PRIMARY KEY,
    visits INTEGER, searches INTEGER, successes INTEGER, failures INTEGER, pages INTEGER, used INTEGER, links INTEGER
);
"""
WEB_COUNTS = ('visits', 'searches', 'successes', 'failures', 'pages', 'used', 'links')
DAY = 86400
POST = 'p.id, p.thread_id, p.number, p.name, p.body, p.created, p.deleted'
THREAD = 't.id, t.title, t.updated, t.count, t.closed'
MINE = 'EXISTS (SELECT 1 FROM authors a WHERE a.post=p.id AND a.resident=?) AS mine'
RECENT_COMMENTS = (
    'FROM threads t JOIN posts p ON p.id=t.bump LEFT JOIN authors a ON a.post=p.id '
    'WHERE t.closed=0 AND p.deleted=0 ORDER BY t.bump DESC LIMIT 5'
)
# JavaScript's word boundaries are ASCII even in Japanese prose.
POST_URL = re.compile(r'(?a:\bhttps?)://[^\s\ufeff<>"「」『』【】（）、。！？]+', re.I)


class DuplicateNews(ValueError):
    """An article is already on the board. The resident can pass this turn."""


def _count_web(db, now, increments):
    if increments.keys() - set(WEB_COUNTS) or any(type(n) is not int or n < 0 for n in increments.values()):
        raise ValueError('Invalid web counters')
    minute = now // 60
    db.execute('DELETE FROM web_minutes WHERE minute<=?', (minute - 1440,))
    db.execute(
        'INSERT INTO web_minutes VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(minute) DO UPDATE SET '
        + ','.join(f'{key}={key}+excluded.{key}' for key in WEB_COUNTS),
        (minute, *(increments.get(key, 0) for key in WEB_COUNTS)),
    )


def _web24(db):
    minute = int(time.time()) // 60
    totals = ','.join(f'COALESCE(SUM({key}),0) AS {key}' for key in WEB_COUNTS)
    return dict(
        db.execute(f'SELECT {totals} FROM web_minutes WHERE minute>? AND minute<=?', (minute - 1440, minute)).fetchone()
    )


def post_links(body):
    """Mirror the BBS renderer's boundaries. The Web reader still checks destinations."""
    for match in POST_URL.finditer(body):
        url = match.group()
        standalone = (match.start() == 0 or body[match.start() - 1] == '\n') and (
            match.end() == len(body) or body[match.end()] == '\n'
        )
        if not standalone:
            url = url.rstrip(".,!?'”’")
            if url.endswith(')') and '(' not in url:
                url = url[:-1]
        if news.valid_url(url):
            yield url


def _source_key(value):
    # Local comparison only. Fetches must use the actual post body.
    try:
        url = urlsplit(value)
        if url.scheme not in ('http', 'https') or not url.hostname or url.username is not None:
            return None
        port = url.port
    except ValueError:
        return None
    query = sorted(
        param for param in url.query.split('&') if param and not param.lower().startswith(('utm_', 'fbclid=', 'gclid='))
    )
    key = [url.hostname, port if port not in (80, 443) else None, url.path.rstrip('/'), query]
    return hashlib.sha256(json.dumps(key).encode()).digest()


def _headline(title):
    # Compare character bigrams without retaining an unpublished headline.
    text = re.sub(r'[\W_]', '', unicodedata.normalize('NFKC', title).casefold())
    bits = 0
    for i in range(len(text) - 1):
        bits |= 1 << (zlib.crc32(text[i : i + 2].encode()) % 1024)
    return bits.to_bytes(128, 'little')


def _similar(one, two):
    left, right = int.from_bytes(one, 'little'), int.from_bytes(two, 'little')
    size = left.bit_count() + right.bit_count()
    return size >= 20 and 2 * (left & right).bit_count() >= 0.82 * size


def _index_links(db, post, body, created, opening, source_url=None, headline=None):
    if source_url:
        keys = {_source_key(source_url)}
    else:
        keys = {_source_key(url) for url in islice(post_links(body), 5)}
    db.executemany(
        'INSERT INTO news_links VALUES(?,?,?,?,?)',
        [(post, key, headline, created, opening) for key in keys if key],
    )


def _check_source(db, source_url, source_title, title, body, resident_id, now):
    if not source_url:
        return None
    key = _source_key(source_url)
    if not key or resident_id is None or source_url not in body:
        raise ValueError('Invalid source')
    if not title:
        return None
    if db.execute('SELECT 1 FROM news_links WHERE source=? LIMIT 1', (key,)).fetchone():
        raise DuplicateNews('Repeated source')
    headline = _headline(source_title or title)
    recent = db.execute(
        'SELECT n.headline,t.title FROM news_links n JOIN posts p ON p.id=n.post JOIN threads t ON t.id=p.thread_id '
        'WHERE n.opening=1 AND n.created>=? ORDER BY n.created DESC LIMIT 200',
        (now - DAY,),
    )
    if any(_similar(headline, row[0] or _headline(row[1])) for row in recent):
        raise DuplicateNews('Repeated news')
    return headline


def _followup_titles(db, *, earlier=False):
    now = int(time.time())
    start, end, limit = (now - 7 * DAY, now - DAY, 1) if earlier else (now - DAY, now + 1, 5)
    # Bound the candidate set even if many stories have been closed.
    rows = db.execute(
        'SELECT t.title FROM posts p JOIN threads t ON t.id=p.thread_id '
        'WHERE p.id IN (SELECT post FROM news_links '
        'WHERE opening=1 AND created>=? AND created<? ORDER BY created DESC,post DESC LIMIT 100) '
        'AND p.deleted=0 AND t.closed=0 ORDER BY p.id DESC LIMIT ?',
        (start, end, limit),
    )
    return [row[0] for row in rows]


def _interested(db, rows):
    # Use the same recent posts as the residents see. A URL alone isn't a topic.
    comments = [
        (author, POST_URL.sub(' ', title + '\n' + body).casefold())
        for author, title, body in db.execute(f'SELECT a.resident,t.title,p.body {RECENT_COMMENTS}')
    ]
    interested = set()
    if not comments:
        return interested
    for row in rows:
        profile = json.loads(row['profile'])
        topics = profile.get('interest', '').casefold().split('・')
        for author, comment in comments:
            if author != row['id'] and any(t and t in comment for t in topics):
                interested.add(row['id'])
                break
    return interested


def _news_weight(db):
    # Use linked openings as a proxy. Bias only the general draw, never require a story.
    total, linked = db.execute(
        'SELECT COUNT(*),COUNT(n.post) FROM (SELECT id FROM threads ORDER BY id DESC LIMIT 30) t '
        'JOIN posts p ON p.thread_id=t.id AND p.number=1 AND p.deleted=0 '
        'JOIN authors a ON a.post=p.id LEFT JOIN news_links n ON n.post=p.id AND n.headline IS NOT NULL'
    ).fetchone()
    share = linked / total if total else 0
    return max(0.5, 1 + 6 * (0.3 - share))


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


def _init_residents(db, profiles):
    # Only upgrade known populations. The surrounding transaction commits the
    # role changes and new residents together, so a restart cannot repeat them.
    profiles = list(profiles)
    existing = db.execute('SELECT id,profile FROM residents ORDER BY id').fetchall()
    if len(existing) == 100 and len(profiles) in (150, 200):
        for (resident_id, saved), defaults in zip(existing, profiles):
            profile = {**defaults, **json.loads(saved)}
            db.execute(
                'UPDATE residents SET profile=? WHERE id=?',
                (json.dumps(profile, ensure_ascii=False), resident_id),
            )
    elif len(existing) == 150 and len(profiles) == 200:
        people = [json.loads(saved) for _, saved in existing]
        for i, profile in news.chat_updates(people):
            db.execute(
                'UPDATE residents SET profile=? WHERE id=?',
                (json.dumps(profile, ensure_ascii=False), existing[i][0]),
            )
    elif existing:
        return
    profiles = profiles[len(existing) :]
    db.executemany(
        'INSERT INTO residents(profile,frequency) VALUES (?,?)',
        [(json.dumps(p, ensure_ascii=False), _frequency(p)) for p in profiles],
    )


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


def _archive_old_threads(db):
    count = db.execute('SELECT COUNT(*) FROM threads WHERE closed=0').fetchone()[0]
    if count >= THREAD_LIMIT:
        # bump is the latest post ID, preserving posting order even within one second.
        db.execute(
            'UPDATE threads SET closed=1 WHERE id IN '
            '(SELECT id FROM threads WHERE closed=0 ORDER BY bump ASC LIMIT ?)',
            (count - THREAD_KEEP,),
        )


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
    def __init__(self, path: Path, *, external=None):
        self.external = external
        if external:
            external.check(path)
        self.path = Path(path).resolve()
        source = Path(__file__).resolve().parents[3]
        if self.path.is_relative_to(source) or any((d / '.git').exists() for d in self.path.parents):
            raise ValueError('Use private storage outside Git')

    @contextmanager
    def _session(self, write=False):
        if self.external:
            self.external.check(self.path)
        with closing(sqlite3.connect(self.path.as_uri() + '?mode=rw', uri=True)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA foreign_keys=ON')
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield db

    def init(self, profiles):
        if self.external:
            self.external.check(self.path)
        else:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            if not self.path.exists():
                self.path.touch(mode=0o600, exist_ok=False)
        with closing(sqlite3.connect(self.path.as_uri() + '?mode=rw', uri=True)) as db, db:
            version = db.execute('PRAGMA user_version').fetchone()[0]
            application = db.execute('PRAGMA application_id').fetchone()[0]
            if not self.external and version == 0 and not application:
                if db.execute('SELECT 1 FROM sqlite_master LIMIT 1').fetchone():
                    raise ValueError('Expected an empty database')
            elif version != 1 or application != 0x42425331:
                raise ValueError('Unknown BBS schema')
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript('BEGIN IMMEDIATE;\n' + (SCHEMA if version == 0 else '') + NEWS_SCHEMA)
            _init_residents(db, profiles)
            _archive_old_threads(db)
            # Also cover posts written by the old version during a rollback.
            start = db.execute('SELECT COALESCE(MAX(post),0) FROM news_links').fetchone()[0]
            for post, body, created, opening in db.execute(
                'SELECT id,body,created,number=1 FROM posts WHERE id>? AND deleted=0 '
                "AND (body LIKE '%http://%' OR body LIKE '%https://%')",
                (start,),
            ):
                _index_links(db, post, body, created, opening)
        if self.external:
            self.external.remember()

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

    def post_link(self, thread_id: int, number: int) -> str | None:
        """Resolve an existing post, never a URL copied from a prompt or a truncated excerpt."""
        if type(thread_id) is not int or not 0 < thread_id < 2**63:
            return None
        if type(number) is not int or not 0 < number <= CAP:
            return None
        with self._session() as db:
            row = db.execute(
                'SELECT p.body FROM posts p JOIN threads t ON t.id=p.thread_id '
                'WHERE p.thread_id=? AND p.number=? AND p.deleted=0 AND t.closed=0',
                (thread_id, number),
            ).fetchone()
        return next(post_links(row['body']), None) if row else None

    def read(self, thread_id, resident_id, after=0):
        with self._session() as db:
            thread = _thread(db, thread_id)
            rows = db.execute(
                f'SELECT {POST},{MINE} FROM posts p WHERE thread_id=? AND number>? '
                f'ORDER BY number {"ASC" if after else "DESC"} LIMIT 15',
                (resident_id, thread_id, after),
            )
            posts = _records(rows)
            opening = []
            if not any(p['number'] == 1 for p in posts):
                opening = _records(
                    db.execute(
                        f'SELECT {POST},t.title,{MINE} FROM posts p JOIN threads t ON t.id=p.thread_id '
                        'WHERE p.thread_id=? AND p.number=1 AND p.deleted=0',
                        (resident_id, thread_id),
                    )
                )
            return {
                'thread': thread,
                'posts': posts if after else posts[::-1],
                'opening': opening[0] if opening else None,
            }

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

    def known_sources(self, urls):
        with self._session() as db:
            return {
                url
                for url in urls
                if db.execute('SELECT 1 FROM news_links WHERE source=? LIMIT 1', (_source_key(url),)).fetchone()
            }

    def post(
        self,
        thread_id,
        title,
        name,
        body,
        vector,
        resident_id=None,
        guard=None,
        mark=None,
        *,
        used_web=False,
        source_url=None,
        source_title=None,
    ):
        title = _field(title, 120)
        name = _field(name, 40) or '名無しさん'
        body = _field(body, 4000, multiline=True)
        if not body or (thread_id is None) != bool(title):
            raise ValueError('Specify a title for new threads only')
        with self._session(write=True) as db:
            dims = db.execute('SELECT dimensions FROM settings').fetchone()[0]
            values = _vector(vector, dims)
            now = int(time.time())
            headline = _check_source(db, source_url, source_title, title, body, resident_id, now)
            if resident_id is not None:
                _reject_repeat(db, thread_id, title, body)
            if not dims:
                db.execute('UPDATE settings SET dimensions=?', (values.size,))
            targets = _anchors(db, thread_id, body)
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
            if number == 1:
                _archive_old_threads(db)
            if resident_id is not None:
                db.execute('INSERT INTO authors VALUES(?,?)', (post, resident_id))
                if used_web or source_url:
                    _count_web(db, now, {'used': 1, 'links': int(bool(source_url))})
            _index_links(db, post, body, now, number == 1, source_url, headline)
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

    def choose(self, web=False):
        with self._session() as db:
            rows = db.execute('SELECT id,frequency,turn,profile FROM residents ORDER BY turn,id').fetchall()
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
            interested = _interested(db, rows)
            # Only the general draw (None) adjusts the frequency of news discovery.
            groups = [(waiting, 40), (active, 20), (interested, 15), (None, 15), (quiet, 10)]
            choices = [
                (sorted(pool.keys() & keys) if keys is not None else None, weight)
                for keys, weight in groups
                if keys is None or pool.keys() & keys
            ]
            options, weights = zip(*choices, strict=True)
            group = random.choices(options, weights=weights)[0]
            if web and group is None:
                weight = _news_weight(db)
                for row in rows:
                    if row['id'] in pool and json.loads(row['profile']).get('role') == 'news':
                        pool[row['id']] *= weight
            members = sorted(pool) if group is None else group
            return random.choices(members, weights=[pool[key] for key in members])[0]

    def resident_roles(self):
        with self._session() as db:
            return {
                row['id']: json.loads(row['profile']).get('role')
                for row in db.execute('SELECT id,profile FROM residents')
            }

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
            comments = _records(
                db.execute(f'SELECT {POST},t.title,a.resident IS ? AS mine {RECENT_COMMENTS}', (resident_id,))
            )
            followup_titles = []
            if profile.get('role') in ('news', 'verify'):
                followup_titles = _followup_titles(db) + _followup_titles(db, earlier=True)
            return dict(
                profile=profile,
                comments=comments,
                followup_titles=followup_titles,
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

    def count_web(self, **increments):
        with self._session(write=True) as db:
            _count_web(db, int(time.time()), increments)

    def stats(self):
        with self._session() as db:
            result = self._counts(db)
            dims = db.execute('SELECT COALESCE(dimensions,0) FROM settings').fetchone()[0]
            return dict(
                result,
                web24=_web24(db),
                db_bytes=db.execute('PRAGMA page_count').fetchone()[0] * db.execute('PRAGMA page_size').fetchone()[0],
                vector_bytes=result['posts'] * dims * 4,
                residents=db.execute('SELECT COUNT(*) FROM residents').fetchone()[0],
                last30=db.execute(
                    'SELECT COALESCE(SUM(posts),0) FROM hours WHERE hour>?', (int(time.time()) - 30 * 86400,)
                ).fetchone()[0],
            )
