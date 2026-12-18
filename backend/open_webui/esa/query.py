"""Deterministic Japanese calendar and metadata queries for the local esa snapshot."""

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from open_webui.utils import local_service

from .store import normalize

JST = ZoneInfo('Asia/Tokyo')
DAY = timedelta(days=1)
OPERATOR = re.compile(r'(?<![a-z0-9_])(author|editor|after|before|title|page):([^\s、。?]+)')
DAY_SPEC = r'(?:(?:20\d\d年)?\d{1,2}月\d{1,2}日|20\d\d[-/]\d{1,2}[-/]\d{1,2})'
PERIOD = re.compile(
    rf'(?P<first>{DAY_SPEC})(?:\s*(?:から|[~〜–])\s*(?P<last>{DAY_SPEC}|\d{{1,2}}日)(?:まで)?)?'
    r'|(?P<day>一昨日|おととい|昨日|きのう|本日|今日|きょう|前日)'
    r'|(?P<days>(?:直近|過去|最近の?)\s*\d{1,4}\s*日間?)'
    r'|(?P<week>今週|先週|先々週)|(?P<month>今月|先月|先々月|(?:20\d\d年)?\d{1,2}月)'
    r'|(?P<year>(?:20\d\d|昨|今|先)年度?)|(?P<recent>最近|直近)'
)


def calendar_day(value, base):
    parts = [int(s) for s in re.findall(r'\d+', value)]
    return date(*([base.year, base.month][: 3 - len(parts)] + parts))


def bounds(match, today):
    """Return [first day, day after last). The current week begins on Monday."""
    tomorrow = today + DAY
    if value := match['first']:
        first = calendar_day(value, today)
        last = calendar_day(match['last'], first) if match['last'] else first
        if last < first:
            raise ValueError
        return first, last + DAY
    if value := match['day']:
        offset = 2 if value in ('一昨日', 'おととい') else int(value in ('昨日', 'きのう', '前日'))
        first = today - offset * DAY
        return first, first + DAY
    if value := match['week']:
        first = today - (today.weekday() + (2 if value == '先々週' else int(value == '先週')) * 7) * DAY
        return first, min(first + 7 * DAY, tomorrow)
    if value := match['month']:
        nums = [int(s) for s in re.findall(r'\d+', value)]
        if nums:
            first = date(nums[0] if len(nums) == 2 else today.year, nums[-1], 1)
        else:
            first = today.replace(day=1)
            for _ in range(2 if value == '先々月' else int(value == '先月')):
                first = (first - DAY).replace(day=1)
        end = (first + 32 * DAY).replace(day=1)
        return first, tomorrow if value == '今月' else end
    if value := match['year']:
        month = 4 if value.endswith('年度') else 1
        year = int(value[:4]) if value[0].isdigit() else today.year - int(today.month < month) - int(value[0] != '今')
        return date(year, month, 1), tomorrow if value.startswith('今') else date(year + 1, month, 1)
    length = int(re.search(r'\d+', match['days'])[0]) if match['days'] else 7
    if not length:
        raise ValueError
    return tomorrow - length * DAY, tomorrow


@dataclass
class Query:
    where: str
    args: list
    scope: str
    order: str = 'created'
    page: int = 1
    listing: bool = False
    grouped: bool = False
    topic: str = ''
    error: str = ''
    comment_where: str = ''


# Only a question entirely accounted for by these words can bypass the answer model.
# Unknown subject matter and requests to summarize, compare or explain stay in retrieval.
LIST_WORDS = re.compile(
    r'esa(?:\.io)?|エサ|記事|コメント|投稿|ポスト|書き込み|作成|追加|公開|更新|編集|修正|書かれ|書い|'
    r'新しく|新しい|新規|新着|最新|最終|アーカイブ|archived|wip|下書き|書きかけ|'
    r'付い|つい|付け|寄せられ|あっ|あれ|ありました|あります|ありません|ある|'
    r'件数|何件|いくつ|列挙|リストアップ|一覧|リスト|全て|すべて|全部|どんな|どのような|何か|なにか|'
    r'誰|だれ|者|タイトル|日時|日付|名前|だけ|教え|見せ|表示|出し|調べ|探し|検索|'
    r'して|した|され|ください|下さい|お願い|します|です|ました|ます|いる|います|いまし|いて|'
    r'から|まで|について|など|あれば|を|は|の|に|が|で|と|も|か|た|れ|て|し|さ|る|な|[\s,.、。?!「」【】()]'
)
ACTION = re.compile(r'作成|更新|編集|修正|追加|投稿|書い|書かれ|新着|新規|公開')
PERSON = re.compile(r'@([a-z0-9_-]+)|([一-鿿々ぁ-んァ-ヿa-z0-9_-]{1,30}?)(?:さん|氏)(?=が|の|は|による|から)')
GROUP = re.compile(r'コメント(?:が|の|を)(?:付|つ|あ|寄せ|もら|受け|さ|した|追加|投稿).{0,40}記事')


def parse(question, today=None):
    today = today or datetime.now(JST).date()
    q = normalize(question)
    operators = OPERATOR.findall(q)
    plain = OPERATOR.sub(' ', q)
    if len(operators) > 64:
        return Query('0', [], '', listing=True, error='検索条件を64個以内に減らしてください。')
    period = PERIOD.search(plain)
    update = bool(re.search('更新|編集|修正', plain))
    grouped = bool(GROUP.search(plain))
    if grouped:
        kind, update = 'comment', False
    elif re.search('記事とコメント|記事・コメント|記事およびコメント', plain):
        kind = ''
    elif 'コメント' in plain:
        kind = 'comment'
    elif '記事' in plain or 'ポスト' in plain or (period and ACTION.search(plain)):
        kind = 'post'
    else:
        kind = ''
    order = 'updated' if update else 'created'
    clauses, args, labels = [], [], []
    labels.append(
        'コメントが付いた記事' if grouped else {'post': '記事', 'comment': 'コメント', '': '記事・コメント'}[kind]
    )
    if kind:
        clauses.append(f"kind='{kind}'")
    for column, pattern, label in [
        ('wip', r'(?<![a-z])wip(?![a-z])|書きかけ|下書き', 'WIP'),
        ('archived', r'アーカイブ|archived', 'アーカイブ'),
    ]:
        if re.search(pattern, plain):
            clauses.append(f'{column}=1')
            labels.append(label)

    page = 1
    try:
        if period:
            first, end = bounds(period, today)
            if PERIOD.search(plain, period.end()):
                return Query('0', [], '', listing=True, error='期間を1つに絞ってください。例「今月の記事一覧」')
            # SQLite converts ISO offsets to UTC before applying the JST offset.
            clauses += [f"date({order},'+9 hours') >= ?", f"date({order},'+9 hours') < ?"]
            args += [first.isoformat(), end.isoformat()]
            span = str(first) if end == first + DAY else f'{first}〜{end - DAY}'
            labels.append(('コメント投稿日' if grouped else '最終更新日' if update else '作成日') + ' ' + span)
            plain = plain[: period.start()] + ' ' + plain[period.end() :]
        for key, value in operators:
            if key == 'page':
                if not re.fullmatch(r'[1-9]\d{0,5}', value):
                    raise ValueError
                page = int(value)
            elif key in ('author', 'editor', 'title'):
                clauses.append(f'instr(norm({key}),?)>0')
                args.append(value)
                labels.append({'author': '投稿者指定', 'editor': '最終更新者指定', 'title': 'タイトル指定'}[key])
            else:
                day = date.fromisoformat(value)
                op = '>=' if key == 'after' else '<'
                clauses.append(f"date(created,'+9 hours') {op} ?")
                args.append(day.isoformat())
                labels.append(f'作成日 {op} {day}')
    except (ValueError, OverflowError):
        return Query('0', [], '', listing=True, error='日付の範囲やページ番号を確認してください。')

    who = PERSON.search(plain)
    if who and not any(k in ('author', 'editor') for k, _ in operators):
        name = who[1] or re.sub(r'^(?:esa[でのに]|[にで])', '', who[2])
        if name:
            column = 'editor' if update and kind != 'comment' else 'author'
            clauses.append(f'instr(norm({column}),?)>0')
            args.append('@' + name + ')' if who[1] else name)
            labels.append('最終更新者指定' if column == 'editor' else '投稿者指定')
            plain = plain[: who.start()] + ' ' + plain[who.end() :]

    residual = LIST_WORDS.sub('', plain)
    if '一覧' in plain and not period and not clauses and (service := local_service.for_question(question)):
        # An explicit service list stays a title lookup, including draft and archived posts.
        clauses.append("kind='post' AND instr(norm(title),?)>0")
        args.append(normalize(service))
        labels = ['サービス名を含む記事']
        residual = ''
    requested = bool(operators or '一覧' in q or '件数' in q or '何件' in q or ((period or who) and kind))
    listing = requested and not residual and len(question) <= 500
    # Keep topic words intact for embedding. Remove only structural phrases at the edges.
    topic = ''
    if period and not listing and len(question) <= 500:
        topic = re.sub(r'^(?:\s|esa|の|に|で|は|新規|新しく|(?:更新|編集|作成|追加|投稿)(?:された|した))*', '', plain)
        topic = re.sub(
            r'(?:に関する|についての|関連の|の)?(?:記事|コメント)(?:一覧|を教えて|は|の一覧|がありますか|がある|ですか|はありますか|を探して|を検索して|[?。\s])*$',
            '',
            topic,
        )
        topic = topic.strip()
    matching = ''
    if grouped:
        # Apply the period and person to comments, then return each parent once.
        matching = ' AND '.join(clauses)
        clauses = [f"kind='post' AND post IN (SELECT post FROM documents WHERE {matching})"]
    return Query(
        ' AND '.join(clauses) or '1',
        args,
        '、'.join(labels),
        order,
        page,
        listing,
        grouped,
        topic,
        comment_where=matching,
    )
