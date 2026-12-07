"""Confirm the 16:9 cover sync dialog and close the cover editor."""
import sys

from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    b = p.chromium.connect_over_cdp('http://127.0.0.1:9223')
    ctx = b.contexts[0]
    pg = None
    for x in ctx.pages:
        if 'member.bilibili.com' in x.url and 'upload' in x.url:
            pg = x
            break
    if pg is None:
        pg = [x for x in ctx.pages if 'member.bilibili.com' in x.url][0]
    pg.bring_to_front()
    print('page:', pg.url)

    def click_text(txt, timeout=4000):
        try:
            loc = pg.get_by_role('button', name=txt)
            if loc.count():
                loc.first.click(timeout=timeout)
                print('clicked role=button', txt)
                return True
        except Exception as e:  # noqa: BLE001
            print('role fail', txt, e)
        try:
            loc = pg.locator(f'text={txt}')
            if loc.count():
                loc.first.click(timeout=timeout)
                print('clicked text', txt)
                return True
        except Exception as e:  # noqa: BLE001
            print('text fail', txt, e)
        return False

    if click_text('确认同步'):
        pg.wait_for_timeout(2500)
    if click_text('完成'):
        pg.wait_for_timeout(1500)
    pg.wait_for_timeout(1200)
    pg.screenshot(path=r'F:\Desktop\微信附件与聊天记录本地检索工具\video\out\pub-10-form.png', full_page=True)
    print('shot saved')
