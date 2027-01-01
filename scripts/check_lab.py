"""Exercise the anonymous Lab with synthetic documents in the isolated browser fixture."""

import json
from pathlib import Path

from playwright.sync_api import expect


def seed_lab(home):
    root = Path(home) / 'lan-chat-lab' / 'reports'
    for day, category in enumerate(('翻訳', '要約'), start=1):
        folder = root / f'example-{day}'
        folder.mkdir(parents=True)
        report = {
            'published': True, 'date': f'2026-01-0{day}', 'category': category,
            'title': f'架空の{category}実験', 'summary': '例文で比較しています。',
            'models': [f'Model-{day}'], 'tags': ['練習'],
            'files': [{'label': '本文', 'name': 'report.html'}, {'label': '比較', 'name': 'compare.html'}],
        }
        (folder / 'metadata.json').write_text(json.dumps(report))
        (folder / 'report.html').write_text('<a href="compare.html#example">比較へ</a>')
        (folder / 'compare.html').write_text("""<!doctype html>
            <button onclick="document.title='動作中'">切替</button>
            <script>
                try { localStorage.getItem('token'); }
                catch { document.title = '分離済み'; }
            </script>""")


def check_lab(page, encrypted=None):
    guest = encrypted is None
    link = page.get_by_test_id('lab-login-link' if guest else 'lab-link').filter(visible=True)
    expect(link).to_have_text('Local LLM Lab')
    expect(link).to_have_attribute('href', '/lab')
    expect(link).to_be_in_viewport(ratio=1)
    requests = []

    def watch(request):
        if request.url.endswith('/api/v1/lab'):
            requests.append(set(request.all_headers()) & {'cookie', 'authorization', 'referer'})
        elif any(part in request.url for part in ('/api/v1/auths/', '/api/v1/users/', '/ws/socket.io')):
            if request.frame != page.main_frame:
                requests.append({'chat session'})

    page.context.on('request', watch)
    try:
        with page.context.expect_page() as tab:
            link.click()
        lab = tab.value
        expect(lab.locator('h1')).to_have_text('Local LLM Lab')
        expect(lab.locator('article h2')).to_have_text(['架空の要約実験', '架空の翻訳実験'])
        assert lab.evaluate("window.opener === null && document.referrer === ''")
        assert requests == [set()], requests
    finally:
        page.context.remove_listener('request', watch)
    assert lab.locator('main').evaluate('el => el.scrollWidth <= el.clientWidth')
    lab.get_by_label('検証日の並び順').select_option('oldest')
    expect(lab.locator('article h2').first).to_have_text('架空の翻訳実験')
    lab.get_by_role('button', name='要約').click()
    expect(lab.locator('article')).to_have_count(1)
    query = lab.get_by_role('searchbox')
    query.fill('練習 ｍＯＤＥＬ-1')
    expect(lab.locator('article')).to_have_count(0)
    lab.get_by_role('button', name='すべて').click()
    expect(lab.locator('article h2')).to_have_text('架空の翻訳実験')
    assert lab.url.endswith('/lab')
    with lab.context.expect_page() as tab:
        lab.get_by_role('link', name='本文').click()
    report = tab.value
    report.get_by_text('比較へ').click()
    expect(report).to_have_title('分離済み')
    assert report.evaluate("window.origin === 'null' && window.opener === null && !document.referrer")
    report.get_by_role('button').click()
    expect(report).to_have_title('動作中')
    report.close()
    lab.get_by_role('button', name='絞り込みを解除').click()
    expect(lab.locator('article')).to_have_count(2)
    if guest:
        lab.route('**/api/v1/lab', lambda route: route.abort(), times=1)
        lab.reload(wait_until='domcontentloaded')
        expect(lab.get_by_role('status')).to_contain_text('取得できませんでした')
        lab.route('**/api/v1/lab', lambda route: route.fulfill(json=[]), times=1)
        lab.get_by_role('button', name='再読み込み').click()
        expect(lab.get_by_role('status')).to_contain_text('公開中のレポートはありません')
        lab.get_by_role('button', name='再読み込み').click()
        expect(lab.locator('article')).to_have_count(2)
    lab.close()
    print('PASS: public lab, local filters, isolated interactive reports', 'guest' if guest else encrypted, flush=True)
