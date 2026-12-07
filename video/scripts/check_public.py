"""Open the public page of the new video and screenshot it."""
from playwright.sync_api import sync_playwright

OUT = r'F:\Desktop\微信附件与聊天记录本地检索工具\video\out'
URL = 'https://www.bilibili.com/video/BV1s5CAzkEiJ/'

with sync_playwright() as p:
    b = p.chromium.connect_over_cdp('http://127.0.0.1:9223')
    ctx = b.contexts[0]
    pg = ctx.new_page()
    pg.set_viewport_size({'width': 1440, 'height': 900})
    pg.goto(URL, wait_until='domcontentloaded')
    pg.wait_for_timeout(6000)
    title = pg.title()
    print('title:', title)
    body = pg.inner_text('body')[:400]
    print(body.replace('\n', ' | ')[:300])
    pg.screenshot(path=OUT + r'\pub-17-public.png')
    print('shot ok')
