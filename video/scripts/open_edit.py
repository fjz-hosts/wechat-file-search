"""Open the editor for our published video and report the URL/DOM of the desc box."""
from playwright.sync_api import sync_playwright

OUT = r'F:\Desktop\微信附件与聊天记录本地检索工具\video\out'
BV = 'BV1s5CAzkEiJ'

with sync_playwright() as p:
    b = p.chromium.connect_over_cdp('http://127.0.0.1:9223')
    ctx = b.contexts[0]
    pg = [x for x in ctx.pages if 'member.bilibili.com' in x.url][0]
    pg.bring_to_front()
    pg.goto('https://member.bilibili.com/platform/upload-manager/article', wait_until='domcontentloaded')
    pg.wait_for_timeout(6000)

    links = pg.eval_on_selector_all(
        "a[href*='BV']", "els => els.map(e => e.getAttribute('href'))"
    )
    print([x for x in links if BV in x][:5])

    # click the 编辑 link inside the card that contains our BV
    card = pg.locator(f"xpath=//*[contains(@href,'{BV}')]/ancestor::*[contains(@class,'card')][1]")
    print('card count', card.count())
    if card.count():
        card.first.get_by_text('编辑', exact=True).first.click(timeout=6000)
    else:
        pg.get_by_text('编辑', exact=True).first.click(timeout=6000)
    pg.wait_for_timeout(6000)
    print('url:', pg.url)
    pg.screenshot(path=OUT + r'\pub-18-edit.png', full_page=True)
