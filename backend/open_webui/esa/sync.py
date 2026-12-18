"""Run separately from WebUI. No API credentials in arguments, snapshots or status."""

import argparse
import datetime as dt
import fcntl
import getpass
import json
import os
import re
import sqlite3
import tempfile
import time
from contextlib import closing, nullcontext
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from .store import SNAPSHOT, Encoder, build, directory, info, private_path, reader, sync_state, update_posts

JST = ZoneInfo('Asia/Tokyo')
INTERVAL = 300


def team_name():
    value = os.environ['ESA_TEAM']
    if not re.fullmatch('[a-z0-9][a-z0-9-]{0,62}', value):
        raise ValueError('Invalid team')
    return value


def token_path():
    return private_path(os.environ['ESA_TOKEN_FILE'])


def atomic(path, text):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode='w', delete=False) as tmp:
        tmp.write(text)
    os.replace(tmp.name, path)


class Api:
    def __init__(self, client, team):
        self.client = client
        self.prefix = f'https://api.esa.io/v1/teams/{team}/'
        self.resume = 0

    def fetch(self, path, page, params):
        if self.resume > time.time():
            time.sleep(max(0, self.resume - time.time()))
        response = self.client.get(self.prefix + path, params={'page': page, 'per_page': 100, **params})
        response.raise_for_status()
        if response.headers.get('x-ratelimit-remaining') == '0':
            self.resume = int(response.headers['x-ratelimit-reset']) + 1
        return response.json()

    def pages(self, path, key, **params):
        page = 1
        total = None
        seen = set()
        while True:
            data = self.fetch(path, page, params)
            if total is None:
                total = data['total_count']
            if data['page'] != page or total != data['total_count']:
                raise ValueError('Collection changed during sync')
            for row in data[key]:
                ident = row['number' if key == 'posts' else 'id']
                if ident in seen:
                    raise ValueError('Repeated item')
                seen.add(ident)
                yield row
            if data['next_page'] is None:
                if len(seen) != total:
                    raise ValueError('Incomplete collection')
                return
            if not data[key] or data['next_page'] != page + 1:
                raise ValueError('Invalid pagination')
            page += 1

    def posts(self):
        for post in self.pages('posts', 'posts', include='comments', sort='number', order='asc'):
            yield self.with_comments(post)

    def with_comments(self, post):
        count = post['comments_count']
        comments = post.get('comments') or []
        if len(comments) != count:
            comments = list(self.pages(f'posts/{int(post["number"])}/comments', 'comments'))
        if len(comments) != count or len({c['id'] for c in comments}) != count:
            raise ValueError('Incomplete comments')
        post['comments'] = comments
        return post

    def recent(self, key, field, since, **params):
        # A one-row probe avoids downloading a whole page on every idle poll.
        latest = next(self.pages(key, key, per_page=1, **params), None)
        if latest is None or dt.datetime.fromisoformat(latest[field]).timestamp() < since:
            return
        for row in self.pages(key, key, per_page=5, **params):
            if dt.datetime.fromisoformat(row[field]).timestamp() < since:
                break
            yield row

    def changes(self, since):
        posts = {
            int(row['number']): self.with_comments(row)
            for row in self.recent('posts', 'updated_at', since, sort='updated', order='desc', include='comments')
        }
        # Team comments are ordered by creation, even when the parent post is years old.
        for comment in self.recent('comments', 'created_at', since):
            number = int(comment['post_number'])
            if number not in posts:
                post = self.fetch(f'posts/{number}', 1, {'include': 'comments'})
                if int(post['number']) != number:
                    raise ValueError('Wrong parent')
                posts[number] = self.with_comments(post)
        return list(posts.values())


def publish(root, team, posts, encoder):
    current = root / SNAPSHOT
    # Same filesystem for atomic rename. Never edit the live file, even on retry.
    with tempfile.TemporaryDirectory(dir=root) as scratch:
        path = Path(scratch) / SNAPSHOT
        with reader(root) if current.exists() else nullcontext() as old:
            build(path, team, posts, encoder, old)
        os.chmod(path, 0o600)
        os.replace(path, current)


def client_for(token):
    return httpx.Client(
        headers={'Authorization': 'Bearer ' + token}, timeout=60, follow_redirects=False, trust_env=False
    )


def refresh(root, since=None):
    team = team_name()
    path = token_path()
    if path.stat().st_mode & 0o077:
        raise ValueError('Private token file required')
    token = path.read_text().strip()
    if not token:
        raise ValueError('Empty credential')
    with client_for(token) as client:
        api = Api(client, team)
        encoder = Encoder()
        current = root / SNAPSHOT
        if current.exists():
            # A read-write connection can recover a hot rollback journal after a crash.
            with closing(sqlite3.connect(current)) as db:
                previous = info(db)
            if since is not None and previous['label'] == team + '.esa.io' and previous['model'] == encoder.model:
                update_posts(current, team, api.changes(since), encoder)
                return
        publish(root, team, api.posts(), encoder)


def tomorrow(now):
    hour, minute = map(int, os.environ.get('ESA_SYNC_TIME', '03:00').split(':'))
    due = dt.datetime.fromtimestamp(now, JST).replace(hour=hour, minute=minute, second=0, microsecond=0)
    return (due if due.timestamp() > now else due + dt.timedelta(days=1)).timestamp()


def tick(root, force=False):
    state = root / 'esa-sync.json'
    request = root / 'esa-sync.request'
    previous = sync_state(root)
    start = time.time()
    manual = force or request.exists()
    # Migrate daily-only state and recover interrupted runs with a complete crawl.
    initialized = 'full_due' in previous and not previous.get('running')
    exists = (root / SNAPSHOT).exists()
    if not manual and initialized and start < previous['next'] and (previous.get('error') or exists):
        return True
    full_due = previous.get('full_due', 0)
    full = manual or not initialized or start >= full_due or 'since' not in previous or not exists
    request.unlink(missing_ok=True)
    atomic(state, json.dumps({**previous, 'running': True}))
    error = None
    try:
        refresh(root, None if full else previous['since'])
    except httpx.HTTPStatusError as exc:
        error = f'HTTP {exc.response.status_code}'
    except httpx.RequestError:
        error = 'connection'
    except Exception:
        # API errors and validation exceptions can contain private data.
        error = 'configuration, data or index'
    now = time.time()
    if error:
        if full:
            previous.pop('since', None)
            full_due = 0
        retry = 3600 if error in ('HTTP 401', 'HTTP 403', 'HTTP 429') else INTERVAL
        due = min(now + retry, full_due) if full_due else now + retry
    else:
        if full:
            full_due = tomorrow(now)
        # Include updates made while crawling and overlap timestamp precision / clock skew.
        previous.update(since=int(start) - 60, checked=int(now))
        due = min(start + INTERVAL, full_due)
    previous.update(error=error, next=due, full_due=full_due, running=False)
    atomic(state, json.dumps(previous))
    return not error


def configure():
    import sys

    if not sys.stdin.isatty():
        raise ValueError('Use a terminal')
    token = getpass.getpass('esa PAT (hidden): ').strip()
    if not token:
        raise ValueError('Empty credential')
    path = token_path()
    try:
        with client_for(token) as client:
            api = Api(client, team_name())
            posts = api.fetch('posts', 1, {'include': 'comments', 'per_page': 1})['posts']
            api.fetch('comments', 1, {'per_page': 1})['comments']
            if posts:
                api.fetch(f'posts/{int(posts[0]["number"])}/comments', 1, {'per_page': 1})['comments']
    except Exception:
        raise SystemExit('Read check failed. Credential unchanged.') from None
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    atomic(path, token + '\n')
    print('Read check passed. Credential saved.' if posts else 'No visible posts. Credential saved.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['configure', 'once', 'serve', 'purge'])
    cmd = parser.parse_args().command
    os.umask(0o077)
    if cmd == 'configure':
        return configure()
    root = directory()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    if root.stat().st_mode & 0o077:
        raise ValueError('Private sync directory required')
    with (root / 'esa-sync.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if cmd == 'purge':
            if input('Remove the shared esa index and sync state? Type PURGE: ') == 'PURGE':
                for name in (SNAPSHOT, SNAPSHOT + '-journal', 'esa-sync.json', 'esa-sync.request'):
                    (root / name).unlink(missing_ok=True)
            return
        if cmd == 'once':
            raise SystemExit(0 if tick(root, True) else 1)
        tomorrow(time.time())
        while True:
            tick(root)
            due = sync_state(root)['next']
            time.sleep(max(1, min(15, due - time.time())))


if __name__ == '__main__':
    main()
