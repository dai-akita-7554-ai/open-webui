"""Private preferences and public sources for one BBS visit. No network or database access."""

import datetime as dt
import random
import re
import unicodedata
from urllib.parse import urlsplit

from open_webui.bbs import DraftError

_TOPICS = (
    '国内政治・社会',
    '事件・地域の話題',
    '国際情勢',
    '海外の暮らし',
    '科学技術・AI',
    '宇宙・研究',
    '経済・企業',
    '芸能・スポーツ',
    'ゲーム・ネット',
    '珍事件・動物',
)
_ROLES = {
    'news': '新しい記事を探して、気になった出来事をスレに持ち込むのが好きだ。',
    'reaction': '面白い記事につい一言、感想やツッコミ、素朴な疑問を書きたくなる。',
    'verify': '記事の元情報や別の報道、後日の続報が気になる。根拠が曖昧なら出典を尋ねたい。',
    'chat': '人の話やニュースから、身近な雑談や意外な連想に脱線するのが好きだ。',
    'ordinary': '',
}
_HEADLINES = (
    '見出しを端的に言い換える',
    'たまに【朗報】【悲報】などを付ける',
    '少し大げさな題にする',
    '自分の感想をスレタイにする',
    '淡々と出来事を伝える',
)
_LINKS = {
    'always': '調べたことには出典を添える。',
    'sometimes': '面白い記事にはリンクを添えることもある。',
    'summary': '調べたら要点だけ伝えたい。',
    'bare': '記事を紹介するときは、気になった点を一言添えるのが好きだ。',
    'ask': '「ソースは？」と聞きたくなる。',
}
MODES = ('rss', 'news', 'popular', 'follow')


def chat_updates(people):
    """Keep identities and interests unchanged when reducing the original news roles."""
    reporters = [i for i, person in enumerate(people) if person.get('role') == 'news']
    verifiers = [i for i, person in enumerate(people) if person.get('role') == 'verify']
    if (len(reporters), len(verifiers)) != (10, 5):
        return
    # News interests were assigned in _TOPICS order. Retain one from each pair.
    for i in reporters[1::2] + verifiers[::2]:
        # Keep relative Web preferences within the ordinary 5–20% range.
        rate = 0.05 + 0.15 * people[i]['web_rate']
        yield i, dict(people[i], role='chat', headline='', web_rate=rate)


def populate(people):
    """The first 100 are also templates for upgrading the original population."""
    roles = ['news'] * 10 + ['reaction'] * 15 + ['verify'] * 5 + ['chat'] * 10 + ['ordinary'] * 10
    random.shuffle(roles)
    # Reuse the original distribution before applying the same change as an existing board.
    other = [(0.6, 0.9)] * 5 + [(0.2, 0.6)] * 25 + [(0.05, 0.2)] * 60 + [(0, 0.05)] * 30 + [(0, 0)] * 15
    random.shuffle(other)
    topics = iter(_TOPICS)
    styles = list(_LINKS) * 2
    headlines = list(_HEADLINES) * 2
    random.shuffle(styles)
    random.shuffle(headlines)
    for person, role in zip(people, ['ordinary'] * 100 + roles, strict=True):
        if role == 'news':
            person['interest'] = next(topics)
            bounds = (0.6, 0.9)
        elif role == 'verify':
            bounds = (0.2, 0.6)
        else:
            bounds = other.pop()
        if role in ('reaction', 'verify'):
            person['interest'] = random.choice(_TOPICS)
        person.update(
            role=role,
            web_rate=random.uniform(*bounds),
            link_style=styles.pop() if role == 'news' else random.choice(tuple(_LINKS)),
            headline=headlines.pop() if role == 'news' else '',
            # A modest individual bias around RSS / own search / trending / follow-up.
            route=[weight * random.uniform(0.8, 1.2) for weight in (40, 30, 20, 10)],
        )
    for i, updated in chat_updates(people):
        people[i] = updated
    return people


def suggestion(profile, view):
    instruction = ''
    for item in view['資料']:
        if not item.get('sources'):
            continue
        if item['action'] == 'follow':
            instruction += f'\n続報に新しい事実があればスレ{item["thread_id"]}へ。無関係なら見送ろう。'
        elif item['action'] in MODES:
            instruction += '\n面白い新着記事があれば出典付きで new を選んでみよう。同じ話題なら元のスレへ。'
    if view['記事のあるスレ'] and profile.get('role') in ('reaction', 'verify', 'chat'):
        instruction += '\n「記事のあるスレ」に気になる話があれば、スレを読むか、感想・疑問を返そう。'
    return instruction


def preferences(profile):
    role = _ROLES.get(profile.get('role'), '')
    style = _LINKS.get(profile.get('link_style'), '')
    return '。'.join(filter(None, (role.rstrip('。'), profile.get('headline', ''), style)))


def consider(profile):
    return random.random() < profile.get('web_rate', 0)


def discovery(profile, view):
    """Choose an opportunity, not a post or a deadline. Use only public BBS material."""
    role = profile.get('role')
    stories = view['記事のあるスレ']
    if role == 'verify' and stories and random.random() < 0.5:
        mode = 'follow'
    elif role == 'news':
        weights = list(profile['route'])
        if not stories:
            weights[-1] = 0
        mode = random.choices(MODES, weights=weights)[0]
    else:
        return 'web', None
    if mode == 'follow':
        return mode, random.choice(stories)
    return mode, None


def query_request(profile, mode, story):
    """A small separate prompt prevents accidentally copying the entire board into a query."""
    topic = profile['interest']
    data = {'関心': topic, '今日': dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).date().isoformat()}
    if story:
        data['以前の話題'] = story['title'][:120]
        task = '以前の話題に進展があったか、新たな報道を探したい。'
    elif mode == 'news':
        task = '最近24時間のニュースを探したい。'
    else:
        task = '外の世界で気になっていることを一つ調べたい。'
    instruction = (
        task + '外部へ送ってよい一般的な検索キーワードのみをqueryに160文字以内で返す。'
        '人名や個人情報、URL、投稿の引用や内部情報を含めない。調べる気がなければ空文字にする。'
    )
    return instruction, data


def model_link(text):
    return re.search(r'(?i)(?:h?ttps?\s*[:：]|www\.|\w+://)', unicodedata.normalize('NFKC', text))


def valid_url(value):
    if not isinstance(value, str) or not 0 < len(value) <= 2048 or not value.isprintable():
        return False
    if re.search(r'[\s<>"\\]', value):
        return False
    try:
        url = urlsplit(value)
        return bool(
            url.scheme in ('https', 'http')
            and url.hostname
            and url.username is None
            and url.password is None
            and url.port in (None, 80, 443)
        )
    except ValueError:
        return False


def evidence(result):
    """Retain exact URLs out of band, never ask the model to transcribe one."""
    sources = []
    for item in result.get('items', [])[:5]:
        if not item.get('text') or not valid_url(item.get('url')):
            continue
        sources.append(
            dict(
                title=item['title'][:160],
                text=item['text'][:800],
                url=item['url'],
                published=item.get('published') or '',
                full=item.get('full') is True,
            )
        )
    return sources


def cited_sources(view):
    return [source for data in view['資料'] for source in data.get('sources', [])]


def present(view):
    """Number only server-supplied results still in this visit. Never parse instructions or IDs from a page."""
    data = []
    offset = 0
    for item in view['資料']:
        if 'sources' in item:
            rows = [
                dict(
                    source=i,
                    title=s['title'],
                    site=urlsplit(s['url']).hostname,
                    text=s['text'],
                    published=s['published'],
                    本文取得=s['full'],
                )
                for i, s in enumerate(item['sources'], offset + 1)
            ]
            offset += len(rows)
            item = dict(item, sources=rows)
        data.append(item)
    return dict(view, 資料=data)


def cite(draft, profile, source, fresh):
    # A snippet can inform an ordinary post but never supply a verified link.
    draft['used_web'] = True
    style = profile.get('link_style')
    if fresh and not (source['full'] and source['published']):
        raise DraftError('Unverified news')
    if not source['full'] or not (
        fresh or style in ('always', 'bare') or (style == 'sometimes' and random.random() < 0.5)
    ):
        return
    url = source['url']
    # Reserve link-only bodies for occasional news openings. Keep all replies intact.
    if style == 'bare' and fresh and draft['thread_id'] is None and random.random() < 0.1:
        draft['body'] = url
    else:
        date = f'（{source["published"]}）' if source['published'] else ''
        draft['body'] += f'\n\n出典{date}\n{url}'
    if len(draft['body']) > 4000:
        raise DraftError('Article too long')
    draft.update(source_url=url, source_title=source['title'])
