"""Private-by-location, public-by-design newspaper. No chat credentials or user IDs."""

import datetime as dt
import random
import sqlite3
import time
from contextlib import closing, contextmanager

JST = dt.timezone(dt.timedelta(hours=9))
CATEGORIES = ('社会', '経済', '政治', '科学', '文化', 'スポーツ', 'くらし', '異変')
PAGE = 12
_SCHEMA = """
CREATE TABLE issues (
    id INTEGER PRIMARY KEY, day TEXT NOT NULL UNIQUE,
    state TEXT NOT NULL CHECK(state IN ('draft','ready','public','deleted')),
    title TEXT, category TEXT, body TEXT, caption TEXT,
    prompt TEXT, picture BLOB, source BLOB, count INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE comments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    issue INTEGER NOT NULL REFERENCES issues ON DELETE CASCADE,
    no INTEGER NOT NULL, name TEXT, body TEXT, created INTEGER, deleted INTEGER DEFAULT 0,
    UNIQUE(issue, no)
);
CREATE TABLE settings (
    id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL,
    next_comment INTEGER, retry_issue INTEGER DEFAULT 0, retry_comment INTEGER DEFAULT 0, error TEXT DEFAULT ''
);
PRAGMA application_id=0x4d414b41;
PRAGMA user_version=1;
"""
# Regular editions keep their unique date. A locally requested extra uses its
# ISO request timestamp, sorting after the regular issue and before tomorrow.
_ARTICLE = 'id, substr(day,1,10) AS day, title, category, body, caption, count'
_COMMENT = 'id, no, name, body, created, deleted'


def now():
    return int(time.time())


def today(stamp):
    return dt.datetime.fromtimestamp(stamp, JST)


def draw_news():
    return bool(random.getrandbits(1))


def _edition(db, day):
    extra = db.execute("SELECT day FROM plans WHERE day GLOB ? AND mode='extra'", (day + 'T*',)).fetchone()
    return extra['day'] if extra else day


def _due(db, stamp):
    state = db.execute('SELECT * FROM settings').fetchone()
    if not state['enabled']:
        return
    moment = today(stamp)
    day = moment.date().isoformat()
    if moment.hour >= 6 and stamp >= state['retry_issue']:
        day = _edition(db, day)
        row = db.execute('SELECT id,state,prompt,category FROM issues WHERE day=?', (day,)).fetchone()
        if not row:
            return ('write', day, None)
        if row['state'] == 'draft':
            return ('illustrate', day, (row['prompt'], row['category']))
        if row['state'] == 'ready' and moment.hour >= 12:
            return ('publish', day, None)
    if state['next_comment'] and stamp >= max(state['next_comment'], state['retry_comment']):
        latest = db.execute("SELECT id FROM issues WHERE state='public' ORDER BY day DESC LIMIT 1").fetchone()
        if latest:
            return ('comment', day, latest['id'])


class Paper:
    def __init__(self, path, *, external=None):
        self.path = path
        self.external = external

    @contextmanager
    def connect(self, write=False):
        if self.external:
            self.external.check(self.path)
        with closing(sqlite3.connect(self.path.as_uri() + '?mode=rw', uri=True)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA foreign_keys=ON')
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield db

    def init(self, auto):
        # The parent is the BBS's checked, private, non-Git directory.
        if not self.external and not self.path.exists():
            self.path.touch(mode=0o600, exist_ok=False)
        if self.path.is_symlink():
            raise ValueError('Expected a private file')
        with self.connect(write=True) as db:
            app = db.execute('PRAGMA application_id').fetchone()[0]
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if not self.external and app == version == 0 and not db.execute('SELECT 1 FROM sqlite_master').fetchone():
                db.executescript('BEGIN IMMEDIATE;\n' + _SCHEMA)
                db.execute('INSERT INTO settings(id,enabled) VALUES (1,?)', (auto,))
            elif app != 0x4D414B41 or version != 1:
                raise ValueError('Unknown newspaper schema')
            # Additive to v1. Leave existing issues, comments and settings intact.
            db.execute(
                'CREATE TABLE IF NOT EXISTS plans (day TEXT PRIMARY KEY, '
                "mode TEXT NOT NULL CHECK(mode IN ('news','fiction','fallback','extra')))"
            )

    def choose_news(self, day):
        # Draw only when starting work, never during polling or commit checks.
        with self.connect(write=True) as db:
            plan = db.execute('SELECT mode FROM plans WHERE day=?', (day,)).fetchone()
            if plan:
                return plan['mode'] == 'news'
            news = draw_news()
            db.execute('INSERT INTO plans VALUES (?,?)', (day, 'news' if news else 'fiction'))
            return news

    def use_fiction(self, day):
        with self.connect(write=True) as db:
            db.execute("UPDATE plans SET mode='fallback' WHERE day=? AND mode='news'", (day,))

    def request_extra(self):
        """Local maintenance only. Queue one original story, never accept article content."""
        with self.connect(write=True) as db:
            moment = today(now())
            day = moment.date().isoformat()
            if not db.execute('SELECT enabled FROM settings').fetchone()[0] or _edition(db, day) != day:
                return False
            if not db.execute("SELECT 1 FROM issues WHERE day=? AND state='public'", (day,)).fetchone():
                return False
            db.execute("INSERT INTO plans VALUES (?, 'extra')", (moment.isoformat(),))
            return True

    def due(self):
        with self.connect() as db:
            return _due(db, now())

    def recent(self):
        with self.connect() as db:
            rows = db.execute(
                "SELECT title,body,source FROM issues WHERE state='public' ORDER BY day DESC LIMIT 14"
            ).fetchall()
            articles = [dict(title=row['title'], body=row['body'][:180]) for row in rows]
            return articles, {row['source'] for row in rows if row['source'] is not None}

    def search(self, month='', category='', q='', before=0):
        if category and category not in CATEGORIES:
            raise ValueError
        with self.connect() as db:
            rows = db.execute(
                f"SELECT {_ARTICLE} FROM issues WHERE state='public' "
                "AND (?='' OR substr(day,1,7)=?) AND (?='' OR category=?) "
                'AND (instr(title,?) OR instr(body,?)) AND (?=0 OR id<?) ORDER BY id DESC LIMIT ?',
                (month, month, category, category, q, q, before, before, PAGE + 1),
            ).fetchall()
            months = db.execute("SELECT DISTINCT substr(day,1,7) FROM issues WHERE state='public' ORDER BY 1 DESC")
            return dict(
                items=list(map(dict, rows[:PAGE])),
                months=[r[0] for r in months],
                categories=CATEGORIES,
                next=rows[PAGE - 1]['id'] if len(rows) > PAGE else None,
            )

    def article(self, article_id, *, for_ai=False):
        with self.connect() as db:
            article = db.execute(
                f"SELECT {_ARTICLE} FROM issues WHERE id=? AND state='public'", (article_id,)
            ).fetchone()
            if not article:
                raise LookupError
            clause = 'AND deleted=0 ORDER BY no DESC LIMIT 16' if for_ai else 'ORDER BY no'
            comments = db.execute(f'SELECT {_COMMENT} FROM comments WHERE issue=? {clause}', (article_id,))
            return dict(article, comments=[dict(r, deleted=bool(r['deleted'])) for r in comments])

    def picture(self, article_id):
        with self.connect() as db:
            row = db.execute("SELECT picture FROM issues WHERE id=? AND state='public'", (article_id,)).fetchone()
            if not row:
                raise LookupError
            return row[0]

    @staticmethod
    def _post(db, article_id, name, body, stamp):
        row = db.execute(
            "UPDATE issues SET count=count+1 WHERE id=? AND state='public' RETURNING count", (article_id,)
        ).fetchone()
        if not row:
            raise LookupError
        db.execute(
            'INSERT INTO comments(issue,no,name,body,created) VALUES(?,?,?,?,?)',
            (article_id, row[0], name or '名無しの悪魔', body, stamp),
        )
        return row[0]

    def post(self, article_id, name, body):
        with self.connect(write=True) as db:
            return self._post(db, article_id, name, body, now())

    def finish(self, job, revoked, *, result=None, error=''):
        # Cancellation of asyncio.to_thread alone cannot revoke a dispatched write.
        with self.connect(write=True) as db:
            stamp = now()
            if revoked.is_set() or job != _due(db, stamp):
                return
            action, day, arg = job
            if error:
                if action == 'comment':
                    db.execute('UPDATE settings SET retry_comment=?', (stamp + 300,))
                else:
                    db.execute('UPDATE settings SET retry_issue=?, error=?', (stamp + 600, error))
            elif action == 'comment':
                self._post(db, arg, result['name'], result['body'], stamp)
                db.execute('UPDATE settings SET next_comment=?,retry_comment=0', (stamp + random.randint(2700, 4500),))
            else:
                self._advance(db, action, day, result, stamp)
                db.execute("UPDATE settings SET retry_issue=0, error=''")
            if revoked.is_set():
                db.rollback()

    @staticmethod
    def _advance(db, action, day, result, stamp):
        if action == 'write':
            # No backfill. Remove abandoned private drafts after an outage.
            db.execute("DELETE FROM issues WHERE state IN ('draft','ready') AND day<?", (day,))
            db.execute(
                'INSERT INTO issues(day,state,title,category,body,caption,prompt,source) '
                "VALUES (:day,'draft',:title,:category,:body,:caption,:prompt,:source)",
                dict(result, day=day),
            )
        elif action == 'illustrate':
            db.execute("UPDATE issues SET picture=?,prompt=NULL,state='ready' WHERE day=?", (result, day))
        else:
            db.execute("UPDATE issues SET state='public' WHERE day=?", (day,))
            db.execute(
                'UPDATE settings SET next_comment=coalesce(next_comment,?)', (stamp + random.randint(2700, 4500),)
            )

    def status(self):
        with self.connect() as db:
            settings = db.execute('SELECT * FROM settings').fetchone()
            day = _edition(db, today(now()).date().isoformat())
            row = db.execute('SELECT state FROM issues WHERE day=?', (day,)).fetchone()
            stage = row['state'] if row else None
            status = {
                None: '次の記事の執筆を待っています。',
                'draft': '記事を執筆済み。画像の生成を待っています。',
                'ready': '本日の記事と画像ができました。公開を待っています。',
                'public': '本日の記事を公開しました。',
                'deleted': '本日の記事は削除されました。',
            }[stage]
            enabled = bool(settings['enabled'])
            return dict(
                enabled=enabled,
                next_comment=settings['next_comment'] if enabled else None,
                pending=stage in ('draft', 'ready'),
                status=(settings['error'] or status) if enabled else 'AIの活動を停止しています。',
            )

    def configure(self, enabled):
        with self.connect(write=True) as db:
            db.execute("UPDATE settings SET enabled=?,retry_issue=0,retry_comment=0,error=''", (enabled,))

    def delete_article(self, article_id):
        with self.connect(write=True) as db:
            # Keep the date reserved, even across restart. Do not issue a second edition.
            if not db.execute(
                "UPDATE issues SET state='deleted',title=NULL,category=NULL,body=NULL,caption=NULL,picture=NULL,"
                "source=NULL,count=0 WHERE id=? AND state='public'",
                (article_id,),
            ).rowcount:
                raise LookupError
            db.execute('DELETE FROM comments WHERE issue=?', (article_id,))
            if not db.execute("SELECT 1 FROM issues WHERE state='public'").fetchone():
                db.execute('UPDATE settings SET next_comment=NULL')

    def delete_comment(self, comment_id):
        with self.connect(write=True) as db:
            if not db.execute(
                "UPDATE comments SET name='',body='',deleted=1 WHERE id=? AND deleted=0", (comment_id,)
            ).rowcount:
                raise LookupError
