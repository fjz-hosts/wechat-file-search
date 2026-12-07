"""Click 立即投稿 and capture the result."""
import time

from playwright.sync_api import sync_playwright

OUT = r'F:\Desktop\微信附件与聊天记录本地检索工具\video\out'

with sync_playwright() as p:
    b = p.chromium.connect_over_cdp('http://127.0.0.1:9223')
    ctx = b.contexts[0]
    pg = [x for x in ctx.pages if 'member.bilibili.com' in x.url][0]
    pg.bring_to_front()
    pg.wait_for_timeout(600)
    print('before:', pg.url)

    btn = pg.get_by_text('立即投稿', exact=True)
    print('btn count', btn.count())
    btn.first.click(timeout=10000)
    print('clicked')
    for i in range(12):
        pg.wait_for_timeout(5000)
        txt = pg.inner_text('body')
        pg.screenshot(path=OUT + rf'\pub-14-submit-{i}.png', full_page=True)
        if '投稿成功' in txt or '投递成功' in txt or '恭喜你上传第一个稿件' in txt:
            print('SUCCESS at', i, pg.url)
            break
        if '审核' in txt and '稿件' in txt and i >= 4:
            print('maybe submitted at', i, pg.url)
    print('after:', pg.url)
    body = pg.inner_text('body')
    for line in body.split('\n'):
        s = line.strip()
        if s and ('BV' in s or '审核' in s or '成功' in s or '投稿' in s):
            print('|', s[:120])
