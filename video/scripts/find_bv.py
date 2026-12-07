"""List the newest submissions in 稿件管理 to find our BV id."""
import re

from playwright.sync_api import sync_playwright

OUT = r'F:\Desktop\微信附件与聊天记录本地检索工具\video\out'

with sync_playwright() as p:
    b = p.chromium.connect_over_cdp('http://127.0.0.1:9223')
    ctx = b.contexts[0]
    pg = [x for x in ctx.pages if 'member.bilibili.com' in x.url][0]
    pg.bring_to_front()
    pg.goto('https://member.bilibili.com/platform/upload-manager/article', wait_until='domcontentloaded')
    pg.wait_for_timeout(7000)
    q = pg.get_by_placeholder('请输入关键字')
    if q.count():
        q.first.fill('WeSeek')
        pg.keyboard.press('Enter')
        pg.wait_for_timeout(3000)
        print('searched WeSeek')
    pg.screenshot(path=OUT + r'\pub-16-articles.png', full_page=True)
    html = pg.content()
    print('BVs:', sorted(set(re.findall(r'BV[0-9A-Za-z]{10}', html))))
    body = pg.inner_text('body')
    idx = body.find('WeSeek')
    print('ctx:', body[max(0, idx - 200): idx + 400] if idx > -1 else 'not found')
