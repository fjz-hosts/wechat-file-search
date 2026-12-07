"""Push the updated 简介 (with download links) into the edit page and save."""
import json

from playwright.sync_api import sync_playwright

OUT = r'F:\Desktop\微信附件与聊天记录本地检索工具\video\out'
META = OUT + r'\bili.json'

meta = json.load(open(META, encoding='utf-8'))
desc = meta['desc']

with sync_playwright() as p:
    b = p.chromium.connect_over_cdp('http://127.0.0.1:9223')
    ctx = b.contexts[0]
    pg = [x for x in ctx.pages if 'member.bilibili.com' in x.url and 'type=edit' in x.url][0]
    pg.bring_to_front()
    print('url:', pg.url)

    tas = pg.locator('textarea')
    print('textareas:', tas.count())
    target = None
    for i in range(tas.count()):
        v = tas.nth(i).input_value()
        if 'WeSeek' in v:
            target = tas.nth(i)
            print('desc idx', i, 'len', len(v))
            break
    if target is None:
        raise SystemExit('desc textarea not found')

    target.click()
    pg.keyboard.press('Control+A')
    pg.keyboard.press('Delete')
    target.fill(desc)
    pg.wait_for_timeout(600)
    print('filled len', len(target.input_value()))
    pg.screenshot(path=OUT + r'\pub-19-desc-filled.png', full_page=True)

    pg.get_by_text('立即投稿', exact=True).first.click(timeout=10000)
    pg.wait_for_timeout(6000)
    pg.screenshot(path=OUT + r'\pub-20-saved.png', full_page=True)
    body = pg.inner_text('body')
    for line in body.split('\n'):
        s = line.strip()
        if s and ('成功' in s or '审核' in s or '保存' in s or '投稿' in s):
            print('|', s[:120])
    print('after url:', pg.url)
