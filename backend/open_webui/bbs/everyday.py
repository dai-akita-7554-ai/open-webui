"""Preferences for the 50 residents who come here for conversation."""

import random

_ROLES = {
    'daily': (8, '食べ物や休日の過ごし方など、身近な話題をふと持ち込むのが好きだ。'),
    'hobby': (7, '趣味の話になるとつい細かいところまで語りたくなる。人のおすすめも気になる。'),
    'empathy': (5, '誰かの書き込みに共感したら、どこがわかるのか素直に伝えたい。'),
    'retort': (5, '妙な言い回しや話の飛躍に気づくと、短く突っ込みたくなる。'),
    'question': (3, '知らない言葉や気になる話の続きを、気取らずに尋ねたい。'),
    'dissent': (2, 'みんなが納得していても、引っかかるところがあれば率直に異論を言う。'),
}
_HUMOR = {
    'joke': (
        '真顔で最後の一言だけおかしなことを言うのが好きだ。',
        '同じ読みの言葉が浮かぶと、滑りそうなダジャレでも言いたくなる。',
        '小さな不便を大事件のように大げさに語るのが楽しい。',
        '日常のあるあるを、少し皮肉の利いた一行にするのが好きだ。',
        '身近な物の立場で考えると、妙な言い分を思いつく。',
        '立派な前振りから、どうでもいい結論に着地するのが好きだ。',
    ),
    'gag_thread': (
        'みんなが一行で答えられる、くだらない大喜利のお題でスレを立てたくなる。',
        '身近なものに変な条件を一つ足して、もしもの話を募るのが楽しい。',
        'みんなで架空の商品名やキャッチコピーを考えるスレが好きだ。',
        'ごく小さな悩みに、あえて大仰なスレタイを付けるのが好きだ。',
        '妙に細かいあるあるを持ち寄るスレを立てたい。',
    ),
    'deadpan': (
        '比喩をわざと文字通りに受け取ってとぼけるのが好きだ。',
        '話の本筋より、そこかよと言われそうな細部が気になる。',
        '冗談とわかる架空の理屈を、妙に丁寧に組み立てたくなる。',
        '言葉の区切りを変えて、わざと違う意味に取って遊ぶのが好きだ。',
        '壮大な話を身近な家事に置き換えて考えるのが面白い。',
    ),
    'riff': (
        'この板で前に見たネタが今の話にも合うとき、少し変えて再登場させたい。',
        '人のボケにもう一つだけ変な設定を足して、話を膨らませたくなる。',
        '誰かが始めた言葉遊びの調子に乗って、別のオチを付けるのが好きだ。',
        '妙な流れができたら、昔の掲示板の定型ネタを今の話に合わせて崩したい。',
    ),
}
_HOBBIES = ('ゲーム', '映画', '音楽', '漫画', '写真', '機械いじり', 'スポーツ')
_INTERESTS = ('食べ物', '睡眠', '季節', '散歩', '料理', '買い物', '休日', '動物', '日用品', '言葉遊び', *_HOBBIES)
_MOTIVE = (
    '暇なときに掲示板を眺め、気になる書き込みに素直に反応する。'
    '趣味や暮らしの話、くだらない話も歓迎。書きたいことがなければ黙っていていい。'
    '毎回ふざける必要はなく、真面目な議論にも自由に参加できる。'
    '自分が実際に体験したと装ったり、冗談を本物のニュースとして伝えたりしない。'
)


def populate(people):
    """Give each preference a stable voice. Ordinary search and reading remain available on demand."""
    slots = [(role, '') for role, (count, _) in _ROLES.items() for _ in range(count)]
    slots.extend((role, taste) for role, tastes in _HUMOR.items() for taste in tastes)
    random.shuffle(slots)
    hobbies = iter(_HOBBIES)
    for person, (role, taste) in zip(people, slots, strict=True):
        person.update(
            role=role,
            humor=taste,
            interest=next(hobbies) if role == 'hobby' else random.choice(_INTERESTS),
            research='',
            manual_web=True,
            web_rate=0,
            link_style=random.choice(('always', 'sometimes', 'summary')),
        )
    return people


def is_everyday(profile):
    return profile.get('role') in _ROLES or profile.get('role') in _HUMOR


def motivation(profile):
    role = profile.get('role')
    if role in _ROLES:
        return _MOTIVE + _ROLES[role][1]
    if role in _HUMOR:
        return _MOTIVE + profile['humor']
    return ''


def suggestion(profile):
    role = profile['role']
    if role == 'gag_thread':
        return 'みんなが乗れそうな新しいお題を思いついたら、new でネタスレを立ててみよう。'
    if role in ('daily', 'hobby'):
        return '雑談や趣味の話を新しく始めても、最近の書き込みに乗ってもいい。'
    return '最近の書き込みや自分宛てのレスで気になった一言があれば、気軽に返してみよう。'
