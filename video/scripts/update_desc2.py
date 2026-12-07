"""Replace the Quill 简介 with the version that carries download links, then save."""
import json

from playwright.sync_api import sync_playwright

OUT = r'F:\Desktop\微信附件与聊天记录本地检索工具\video\out'
desc = json.load(open(OUT + r'\bili.json', encoding='utf-8'))['desc']

with sync_playwright() as p:
    b = p.chromium.connect_over_cdp('http://127.0.0.1:9223')
    ctx = b.contexts[0]
    pg = [x for x in ctx.pages if 'member.bilibili.com' in x.url][0]
    pg.bring_to_front()
    print('url:', pg.url)

    ed = pg.locator('.desc-container .ql-editor').first
    print('editor visible:', ed.is_visible(), 'len', len(ed.inner_text()))
    box = ed.bounding_box()
    pg.mouse.click(box['x'] + 40, box['y'] + 20)
    pg.wait_for_timeout(300)
    pg.keyboard.press('Control+A')
    pg.keyboard.press('Delete')
    pg.wait_for_timeout(300)
    pg.keyboard.press('Control+V')
    pg.wait_for_timeout(1200)

    now = ed.inner_text()
    print('after len', len(now))
    print('has github:', 'github.com' in now, 'has quark:', 'pan.quark.cn' in now)
    pg.screenshot(path=OUT + r'\pub-21-desc.png', full_page=True)
    if not ('github.com' in now and 'pan.quark.cn' in now):
        raise SystemExit('paste failed')
