"""Click 立即投稿 on the edit page and handle a possible confirm dialog."""
from playwright.sync_api import sync_playwright

OUT = r'F:\Desktop\微信附件与聊天记录本地检索工具\video\out'

with sync_playwright() as p:
    b = p.chromium.connect_over_cdp('http://127.0.0.1:9223')
    ctx = b.contexts[0]
    pg = [x for x in ctx.pages if 'member.bilibili.com' in x.url][0]
    pg.bring_to_front()
    pg.get_by_text('立即投稿', exact=True).first.click(timeout=10000)
    pg.wait_for_timeout(4000)
    pg.screenshot(path=OUT + r'\pub-22-submit-edit.png', full_page=True)

    for label in ('确认', '确定', '继续投稿', '提交'):
        try:
            loc = pg.get_by_role('button', name=label)
            if loc.count() and loc.first.is_visible():
                loc.first.click(timeout=3000)
                print('confirmed via', label)
                pg.wait_for_timeout(4000)
                break
        except Exception as e:  # noqa: BLE001
            print('confirm fail', label, str(e)[:80])

    pg.wait_for_timeout(4000)
    pg.screenshot(path=OUT + r'\pub-23-after-edit.png', full_page=True)
    body = pg.inner_text('body')
    for line in body.split('\n'):
        s = line.strip()
        if s and ('成功' in s or '审核' in s or '修改' in s):
            print('|', s[:120])
    print('url:', pg.url)
