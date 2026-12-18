"""Render verified snapshot counts without making a model count ranked excerpts."""

import html
import re
from dataclasses import dataclass
from datetime import datetime

from .query import JST
from .store import STALE

PAGE_SIZE = 20


@dataclass
class Result:
    items: list
    summary: str
    answer: str = ''


def stamp(success):
    value = datetime.fromtimestamp(success, JST)
    stale = (datetime.now(JST) - value).total_seconds() >= STALE
    return f'最終同期 {value:%Y-%m-%d %H:%M:%S}（日本時間）' + (
        '。同期から72時間以上経過しています。' if stale else '。'
    )


def safe(value):
    # Titles, tags and names are untrusted text, even in answers that bypass inference.
    text = html.escape(' '.join(value.split()), quote=False)
    return re.sub(r'([\\`*_{}\[\]()#+.!|~$-])', r'\\\1', text)


def link(row):
    url = row['url']
    title = safe(row['title']) or '無題'
    if re.fullmatch(r'https://[a-z0-9-]+\.esa\.io/posts/\d+(?:#comment-\d+)?', url):
        return f'[{title}]({url})'
    return title


def local_time(value):
    return datetime.fromisoformat(value).astimezone(JST).strftime('%Y-%m-%d %H:%M')


def line(row, plan):
    flags = (' WIP' if row['wip'] else '') + (' アーカイブ' if row['archived'] else '')
    kind = 'コメント' if row['kind'] == 'comment' else '記事'
    author = safe(row['author'])
    if plan.grouped:
        detail = f"コメント{row['matches']}件、最終コメント {local_time(row['activity'])}、記事作成者 {author}"
    elif plan.order == 'updated':
        editor = safe(row['editor']) or '不明'
        detail = f"最終更新 {local_time(row['updated'])}、最終更新者 {editor}、作成者 {author}"
    else:
        detail = f"作成 {local_time(row['created'])}、投稿者 {author}"
    return f'- {kind}{flags} #{row["post"]} {link(row)} — {detail}'


def listing(db, plan, count, success, source):
    offset = (plan.page - 1) * PAGE_SIZE
    if plan.grouped:
        sql = f"""
            SELECT d.*, a.activity, a.matches FROM documents d JOIN (
                SELECT post, MAX(datetime(created)) || 'Z' AS activity, count(*) AS matches
                FROM documents WHERE {plan.comment_where} GROUP BY post
            ) a ON a.post=d.post WHERE d.kind='post' ORDER BY a.activity DESC, d.id"""
    else:
        sql = f'SELECT * FROM documents WHERE {plan.where} ORDER BY julianday({plan.order}) DESC, id'
    rows = db.execute(sql + ' LIMIT ? OFFSET ?', [*plan.args, PAGE_SIZE, offset]).fetchall()
    summary = f'同期済みのesa（{plan.scope}）は全{count}件です。'
    if count and not rows:
        summary += f'{plan.page}ページ目は範囲外です。最終ページは{(count-1)//PAGE_SIZE+1}です。'
    elif len(rows) < count:
        summary += f'{plan.page}ページ目、{offset+1}〜{offset+len(rows)}件目を表示しています。'
        if offset + len(rows) < count:
            summary += f'続きは同じ質問に page:{plan.page+1} を付けてください。'
    elif count:
        summary += '全件を表示しています。'
    if plan.order == 'updated':
        summary += '最終更新日時で集計しています。過去の編集履歴は含みません。'
    summary += '\n\n' + stamp(success)
    lines = [line(row, plan) for row in rows]
    items = [source(row, row['body'][:240], summary) for row in rows]
    return Result(items, summary, summary + ('\n\n' + '\n'.join(lines) if lines else ''))
