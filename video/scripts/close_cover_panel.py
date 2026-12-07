"""Close the cover editor panel, then screenshot the filled form."""
from playwright.sync_api import sync_playwright

OUT = r'F:\Desktop\微信附件与聊天记录本地检索工具\video\out'

with sync_playwright() as p:
    b = p.chromium.connect_over_cdp('http://127.0.0.1:9223')
    ctx = b.contexts[0]
    pg = [x for x in ctx.pages if 'member.bilibili.com' in x.url][0]
    pg.bring_to_front()

    cands = pg.eval_on_selector_all(
        "[class*=close], [class*=Close]",
        "els => els.map(e => ({cls: e.className, txt: (e.innerText||'').slice(0,10),"
        " r: e.getBoundingClientRect().toJSON()}))",
    )
    for c in cands[:12]:
        print(c['cls'], c['txt'], round(c['r']['x']), round(c['r']['y']), round(c['r']['width']), round(c['r']['height']))

    clicked = False
    for c in cands:
        r = c['r']
        if r['width'] > 0 and r['height'] > 0 and r['y'] < 120 and r['x'] > 400:
            pg.mouse.click(r['x'] + r['width'] / 2, r['y'] + r['height'] / 2)
            clicked = True
            print('clicked close at', round(r['x']), round(r['y']))
            break
    if not clicked:
        print('no close candidate found')
    pg.wait_for_timeout(1500)
    pg.screenshot(path=OUT + r'\pub-11-top.png', clip={'x': 0, 'y': 0, 'width': 1280, 'height': 700})
    pg.screenshot(path=OUT + r'\pub-11-full.png', full_page=True)
    print('shots saved')
