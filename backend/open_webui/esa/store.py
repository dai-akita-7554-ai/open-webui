"""Immutable snapshots. A query keeps the same inode across a concurrent refresh."""

import hashlib
import json
import os
import re
import sqlite3
import time
import unicodedata
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import numpy as np

SCHEMA = """
CREATE TABLE info (data TEXT NOT NULL);
CREATE TABLE documents (
    id TEXT PRIMARY KEY, post INTEGER, kind TEXT, wip INTEGER, archived INTEGER,
    author TEXT, editor TEXT, created TEXT, updated TEXT, title TEXT, body TEXT, url TEXT
);
CREATE TABLE vectors (digest TEXT PRIMARY KEY, embedding BLOB NOT NULL);
CREATE TABLE chunks (doc TEXT, digest TEXT, passage TEXT);
CREATE VIRTUAL TABLE keywords USING fts5(heading, body, content='');
"""
SNAPSHOT = 'esa-index.sqlite3'
STALE = 72 * 3600


def private_path(value):
    path = Path(value).expanduser().resolve()
    if path.is_relative_to(Path(__file__).resolve().parents[3]):
        raise ValueError('Use a private location outside the source tree')
    if not value or any((parent / '.git').exists() for parent in (path, *path.parents)):
        raise ValueError('Use a private location outside Git')
    return path


def directory():
    return private_path(os.environ['ESA_DIR'])


def enabled():
    return os.environ.get('ESA_ENABLED', '').lower() == 'true'


def normalize(text):
    return unicodedata.normalize('NFKC', text).casefold()


def terms(text):
    # Overlapping bigrams work for terms embedded in unsegmented Japanese sentences.
    for word in re.findall(r'[a-z0-9]+|[ぁ-ヿ一-鿿々]+', normalize(text)):
        if word.isascii() or len(word) == 1:
            yield word
        else:
            for i in range(len(word) - 1):
                yield word[i : i + 2]


def passage_spans(body):
    """Keep offsets so adjacent search hits can share context without repeating text."""
    offset = len(body) - len(body.lstrip())
    for block in re.split(r'(?m)(?=^#{1,6} )', body.strip()):
        for pos in range(0, len(block), 850):
            chunk = block[pos : pos + 950]
            if chunk.strip():
                yield offset + pos + len(chunk) - len(chunk.lstrip()), offset + pos + len(chunk.rstrip())
        offset += len(block)


def passages(body):
    for start, end in passage_spans(body):
        yield body[start:end]


def reader(root):
    db = sqlite3.connect((root / SNAPSHOT).as_uri() + '?mode=ro&immutable=1', uri=True)
    db.row_factory = sqlite3.Row
    return closing(db)


def info(db):
    return json.loads(db.execute('SELECT data FROM info').fetchone()[0])


def status(root, admin=False, now=None):
    now = time.time() if now is None else now
    result = dict(label='esa', ready=False, stale=False)
    if (root / SNAPSHOT).exists():
        with reader(root) as db:
            summary = info(db)
            result.update(summary, ready=True, stale=now - summary['success'] >= STALE)
            result.pop('model')
    try:
        state = json.loads((root / 'esa-sync.json').read_text())
    except FileNotFoundError:
        state = {}
    result['running'] = bool(state.get('running'))
    if admin:
        result.update(error=state.get('error'), next=state.get('next'), pending=(root / 'esa-sync.request').exists())
    return result


class Encoder:
    """One OpenAI-compatible loopback model shared by ingestion and retrieval."""

    def __init__(self):
        self.model = os.environ['ESA_EMBED_MODEL']
        self.url = os.environ['ESA_EMBED_URL']
        url = urlsplit(self.url)
        if (
            url.scheme not in ('http', 'https')
            or url.hostname not in ('localhost', '127.0.0.1', '::1')
            or url.username is not None
            or url.query
            or url.fragment
            or '\\' in self.url
        ):
            raise ValueError('Local embeddings required')

    def __call__(self, texts):
        with httpx.Client(timeout=60, trust_env=False, follow_redirects=False) as client:
            response = client.post(self.url, json={'model': self.model, 'input': texts})
            response.raise_for_status()
            rows = sorted(response.json()['data'], key=lambda row: row['index'])
        if [r['index'] for r in rows] != list(range(len(texts))):
            raise ValueError('Incomplete embedding batch')
        return [unit(row['embedding']) for row in rows]


def unit(values):
    vector = np.asarray(values, dtype='<f4')
    norm = np.linalg.norm(vector)
    if vector.ndim != 1 or not 0 < vector.size <= 16384 or not np.isfinite(norm) or norm <= 0:
        raise ValueError('Invalid embedding')
    return vector / norm


def person(user):
    return f'{user["name"]} (@{user["screen_name"]})' if user else '不明'


def document(team, post, comment=None):
    number = int(post['number'])
    category = post['category'] or ''
    archived = category.split('/')[0].lower() == 'archived'
    tags = ' '.join('#' + t for t in post['tags'])
    title = ' / '.join(filter(None, (category, post['name'], tags)))
    item = comment if comment is not None else post
    kind = 'comment' if comment is not None else 'post'
    author = person(item['created_by'])
    editor = person(item.get('updated_by')) if kind == 'post' else ''
    suffix = f'#comment-{int(item["id"])}' if kind == 'comment' else ''
    if type(post['wip']) is not bool or number <= 0:
        raise ValueError('Invalid post')
    return (
        str(number) + suffix,
        number,
        kind,
        post['wip'],
        archived,
        author,
        editor,
        item['created_at'],
        item['updated_at'],
        title,
        item['body_md'],
        f'https://{team}.esa.io/posts/{number}{suffix}',
    )


def populate(db, team, posts, encoder, old):
    batch = VectorBatch(db, encoder, old)
    for digest, text in index_chunks(db, team, posts):
        batch.add(digest, text)
    batch.flush()


class VectorBatch:
    def __init__(self, db, encoder, old):
        self.db, self.encoder, self.old = db, encoder, old
        self.dimension = None
        self.pending = {}

    def insert(self, digest, blob):
        if self.dimension is None:
            self.dimension = len(blob)
        if self.dimension != len(blob):
            raise ValueError('Embedding dimensions changed')
        self.db.execute('INSERT INTO vectors VALUES (?, ?)', (digest, blob))

    def flush(self):
        if self.pending:
            vectors = self.encoder(list(self.pending.values()))
            for key, vector in zip(self.pending, vectors, strict=True):
                self.insert(key, vector.astype('<f4').tobytes())
            self.pending.clear()

    def add(self, digest, text):
        if digest in self.pending or self.db.execute('SELECT 1 FROM vectors WHERE digest=?', (digest,)).fetchone():
            return
        hit = self.old and self.old.execute('SELECT embedding FROM vectors WHERE digest=?', (digest,)).fetchone()
        if hit:
            self.insert(digest, hit[0])
        else:
            self.pending[digest] = text
            if len(self.pending) == 8:
                self.flush()


def index_chunks(db, team, posts):
    for post in posts:
        for comment in [None, *post['comments']]:
            row = document(team, post, comment)
            db.execute('INSERT INTO documents VALUES (?,?,?,?,?,?,?,?,?,?,?,?)', row)
            heading = ' '.join((row[9], row[5], row[6]))
            for part in list(passages(row[10])) or ['']:
                text = row[9][:180] + '\n' + part
                digest = hashlib.sha256(text.encode()).hexdigest()
                key = db.execute('INSERT INTO chunks VALUES (?,?,?)', (row[0], digest, part)).lastrowid
                db.execute(
                    'INSERT INTO keywords(rowid,heading,body) VALUES (?,?,?)',
                    (key, ' '.join(terms(heading)), ' '.join(terms(part))),
                )
                yield digest, text


def build(path, team, posts, encoder, old=None):
    """Build from a complete crawl. Reuse only matching content/model vectors."""
    with closing(sqlite3.connect(path)) as db:
        db.executescript(SCHEMA)
        if old and info(old)['model'] != encoder.model:
            old = None
        populate(db, team, posts, encoder, old)
        count, wip, archived = db.execute(
            "SELECT count(*),coalesce(sum(wip),0),coalesce(sum(archived),0) FROM documents WHERE kind='post'"
        ).fetchone()
        comments = db.execute("SELECT count(*) FROM documents WHERE kind='comment'").fetchone()[0]
        summary = dict(
            label=team + '.esa.io',
            success=int(time.time()),
            model=encoder.model,
            posts=count,
            comments=comments,
            wip=wip,
            archived=archived,
        )
        db.execute('INSERT INTO info VALUES (?)', (json.dumps(summary),))
        db.commit()
        if db.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
            raise ValueError('Invalid snapshot')
