"""从正在运行的 WeSeek 门禁窗口（CDP 9333）抓登录页截图。"""
import os
import sys

from playwright.sync_api import sync_playwright

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'assets', 'shots')
os.makedirs(OUT, exist_ok=True)


def main():
    with sync_playwright() as p:
        b = p.chromium.connect_over_cdp('http://127.0.0.1:9333')
        ctx = b.contexts[0]
        pg = ctx.pages[0]
        print('page:', pg.title(), pg.url)
        pg.set_viewport_size({'width': 900, 'height': 600})
        pg.wait_for_timeout(1200)
        pg.screenshot(path=os.path.join(OUT, '10-login.png'))
        print('saved 10-login.png')

        # 注册页（同一窗口切 tab）
        try:
            pg.click('#tabReg')
            pg.wait_for_timeout(900)
            pg.screenshot(path=os.path.join(OUT, '11-register.png'))
            print('saved 11-register.png')
            pg.click('#tabLogin')
        except Exception as exc:  # noqa: BLE001
            print('register tab failed:', exc)


if __name__ == '__main__':
    main()
