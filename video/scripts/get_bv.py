"""Open the video manager and pull the BV id + review status."""
import re

from playwright.sync_api import sync_playwright

OUT = r'F:\Desktop\微信附件与聊天记录本地检索工具\video\out'

with sync_playwright() as p:
    b = p.chromium.connect_over_cdp('http://127.0.0.1:9223')
    ctx = b.contexts[0]
    pg = [x for x in ctx.pages if 'member.bilibili.com' in x.url][0]
    pg.bring_to_front()
    pg.goto('https://member.bilibili.com/platform/upload-manager/video', wait_until='domcontentloaded')
    pg.wait_for_timeout(6000)
    html = pg.content()
    bvs = sorted(set(re.findall(r'BV[0-9A-Za-z]{10}', html)))
    print('BV candidates:', bvs)
    pg.screenshot(path=OUT + r'\pub-15-manager.png', full_page=True)
    body = pg.inner_text('body')
    for line in body.split('\n')[:60]:
        s = line.strip()
        if s:
            print('|', s[:100])
