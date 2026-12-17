"""Run separately from WebUI. No API credentials in arguments, snapshots or status."""

import argparse
import datetime as dt
import fcntl
import getpass
import json
import os
import re
import tempfile
import time
from contextlib import nullcontext
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from .store import SNAPSHOT, Encoder, build, directory, private_path, reader

JST = ZoneInfo('Asia/Tokyo')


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
            count = post['comments_count']
            comments = post.get('comments') or []
            if len(comments) != count:
                comments = list(self.pages(f'posts/{int(post["number"])}/comments', 'comments'))
            if len(comments) != count or len({c['id'] for c in comments}) != count:
                raise ValueError('Incomplete comments')
            post['comments'] = comments
            yield post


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


def refresh(root):
    team = team_name()
    path = token_path()
    if path.stat().st_mode & 0o077:
        raise ValueError('Private token file required')
    token = path.read_text().strip()
    if not token:
        raise ValueError('Empty credential')
    with client_for(token) as client:
        publish(root, team, Api(client, team).posts(), Encoder())


def tomorrow(now):
    hour, minute = map(int, os.environ.get('ESA_SYNC_TIME', '03:00').split(':'))
    due = dt.datetime.fromtimestamp(now, JST).replace(hour=hour, minute=minute, second=0, microsecond=0)
    return (due if due.timestamp() > now else due + dt.timedelta(days=1)).timestamp()


def tick(root, force=False):
    state = root / 'esa-sync.json'
    request = root / 'esa-sync.request'
    previous = json.loads(state.read_text()) if state.exists() else {}
    if not force and not request.exists() and time.time() < previous.get('next', 0):
        return True
    request.unlink(missing_ok=True)
    atomic(state, json.dumps({'running': True}))
    error = None
    try:
        refresh(root)
    except httpx.HTTPStatusError as exc:
        error = f'HTTP {exc.response.status_code}'
    except httpx.RequestError:
        error = 'connection'
    except Exception:
        # API errors and validation exceptions can contain private data.
        error = 'configuration, data or index'
    now = time.time()
    due = now + 3600 if error else tomorrow(now)
    atomic(state, json.dumps({'error': error, 'next': due, 'running': False}))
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
                for name in (SNAPSHOT, 'esa-sync.json', 'esa-sync.request'):
                    (root / name).unlink(missing_ok=True)
            return
        if cmd == 'once':
            raise SystemExit(0 if tick(root, True) else 1)
        tomorrow(time.time())
        while True:
            tick(root)
            time.sleep(15)


if __name__ == '__main__':
    main()
