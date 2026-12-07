"""Re-attach the cover to the current draft and confirm syncing."""
from playwright.sync_api import sync_playwright

OUT = r'F:\Desktop\微信附件与聊天记录本地检索工具\video\out'
COVER = OUT + r'\cover43.png'

with sync_playwright() as p:
    b = p.chromium.connect_over_cdp('http://127.0.0.1:9223')
    ctx = b.contexts[0]
    pg = [x for x in ctx.pages if 'member.bilibili.com' in x.url][0]
    pg.bring_to_front()
    pg.wait_for_timeout(800)

    if pg.get_by_text('添加封面', exact=True).count():
        pg.get_by_text('添加封面', exact=True).first.click(timeout=8000)
        pg.wait_for_timeout(2500)
        print('opened cover dialog')
    with pg.expect_file_chooser(timeout=10000) as fc:
        pg.get_by_text('拖拽图片或点击上传').first.click()
    fc.value.set_files(COVER)
    pg.wait_for_timeout(4000)
    pg.screenshot(path=OUT + r'\pub-12-cover-uploaded.png', full_page=True)

    if pg.get_by_text('确认同步', exact=True).count():
        pg.get_by_text('确认同步', exact=True).first.click(timeout=6000)
        pg.wait_for_timeout(2000)
        print('confirmed sync')
    done = pg.get_by_text('完成', exact=True)
    for i in range(done.count()):
        try:
            done.nth(i).click(timeout=4000, force=True)
            print('clicked 完成 #', i)
            break
        except Exception as e:  # noqa: BLE001
            print('完成 click fail', i, str(e)[:120])
    pg.wait_for_timeout(2500)
    pg.screenshot(path=OUT + r'\pub-13-after-cover.png', full_page=True)
    print('done')
