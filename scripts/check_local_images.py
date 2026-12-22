"""Stub the GPU result only. Exercise normal and encrypted persistence in the staging app."""

import base64

from playwright.sync_api import expect

PNG = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='
)
PROMPT = '青い星と森の灯台'


def mock_local_images(page, url, encrypted):
    endpoint = url + '/api/v1/vault/local-images'
    submitted = []
    paused = []
    unexpected = []

    def mock(route):
        if route.request.method == 'GET':
            route.fulfill(json=dict(models=['z-image', 'flux'], sizes=[512, 768, 1024]))
            return
        data = route.request.post_data_json
        assert bool(data.pop('proof', None)) == encrypted
        if data['model'] == 'auto':
            paused.append(route)
            return
        submitted.append(data)
        if len(submitted) == 1:
            route.fulfill(status=503, json=dict(detail='画像生成を一時停止中です。'))
            return
        route.fulfill(body=PNG, content_type='image/png', headers={'X-Image-Model': data['model']})

    def track(request):
        if request.method == 'GET' or request.url == endpoint:
            return
        if request.url.endswith(('/chat/completions', '/vault/infer', '/vault/ocr', '/vault/web/search')):
            unexpected.append('tool')
        if encrypted:
            body = request.post_data_buffer or b''
            if '/api/v1/files/' in request.url or PROMPT.encode() in body or PNG in body:
                unexpected.append('plaintext')

    page.route(endpoint, mock)

    def check():
        page.on('request', track)
        page.get_by_role('button', name='画像を生成', exact=True).first.click()
        dialog = page.get_by_role('dialog', name='画像生成', exact=True)
        prompt = dialog.locator('textarea')
        model, size = (dialog.get_by_role('combobox').nth(i) for i in (0, 1))
        submit = dialog.get_by_role('button', name='生成する', exact=True)
        expect(submit).to_be_disabled()
        prompt.fill(PROMPT)
        with page.expect_request(endpoint):
            submit.click()
        dialog.get_by_role('button', name='停止', exact=True).click()
        expect(dialog.get_by_role('alert')).to_have_text('画像生成を停止しました。')
        paused.pop().abort()
        expect(prompt).to_have_value(PROMPT)
        model.select_option('flux')
        size.select_option('768')
        submit.click()
        expect(dialog.get_by_role('alert')).to_have_text('画像生成を一時停止中です。')
        expect(prompt).to_have_value(PROMPT)
        submit.click()
        expect(dialog).not_to_be_visible(timeout=12000)

        def check_image(key):
            image = page.locator(f'img[data-cy=image][alt^="{key}-"]').first
            expect(image).to_be_visible(timeout=10000)
            expect(image).to_have_js_property('naturalWidth', 1)
            src = image.get_attribute('src')
            assert src.startswith('blob:') if encrypted else '/api/v1/files/' in src
            return image

        check_image('flux')
        expect(page.locator('body')).to_contain_text('画像を生成しました（FLUX.2 Klein 4B・768×768）')
        question = page.locator('[data-role=user]' if encrypted else '.user-message').first
        question.hover()
        question.get_by_role('button', name='編集', exact=True).click()
        expect(prompt).to_have_value(PROMPT)
        prompt.fill('赤い月と海辺の灯台')
        dialog.get_by_role('button', name='キャンセル', exact=True).click()
        expect(question).to_contain_text(PROMPT)
        page.get_by_role('button', name='再生成', exact=True).last.click()
        expect(prompt).to_have_value(PROMPT)
        expect(model).to_have_value('flux')
        expect(size).to_have_value('768')
        model.select_option('z-image')
        dialog.get_by_role('button', name='もう一度生成').click()
        expect(dialog).not_to_be_visible(timeout=12000)
        check_image('z-image').click()
        preview = page.locator('[role=dialog][aria-label^="z-image-"]')
        with page.expect_download(timeout=5000) as download:
            preview.get_by_role('button', name='ダウンロード', exact=True).click()
        assert download.value.path().read_bytes() == PNG
        download.value.delete()
        page.keyboard.press('Escape')
        expect(preview).not_to_be_visible()
        assert submitted == [dict(model=m, prompt=PROMPT, size=768) for m in ('flux', 'flux', 'z-image')]
        assert not unexpected
        page.remove_listener('request', track)
        page.unroute(endpoint, mock)
        if encrypted:
            new = page.locator('aside').get_by_text('新しいチャット', exact=True)
            new.click()
            page.locator('aside').get_by_text(PROMPT, exact=True).first.click()
            check_image('z-image')
            new.click()
        else:
            page.reload(wait_until='domcontentloaded')
            check_image('z-image')
            expect(page.get_by_role('button', name='画像を生成', exact=True)).to_have_count(0)
            page.goto(url, wait_until='domcontentloaded')
            page.locator('#chat-input').first.wait_for()
        print('PASS: local image cancellation, retry, regeneration, download and stored PNG', encrypted, flush=True)

    return check
