"""Try several strategies to replace the Quill 简介 text."""
import json

from playwright.sync_api import sync_playwright

OUT = r'F:\Desktop\微信附件与聊天记录本地检索工具\video\out'
desc = json.load(open(OUT + r'\bili.json', encoding='utf-8'))['desc']

with sync_playwright() as p:
    b = p.chromium.connect_over_cdp('http://127.0.0.1:9223')
    ctx = b.contexts[0]
    pg = [x for x in ctx.pages if 'member.bilibili.com' in x.url][0]
    pg.bring_to_front()
    ed = pg.locator('.desc-container .ql-editor').first

    # strategy 1: Playwright fill on contenteditable
    try:
        ed.fill(desc)
        pg.wait_for_timeout(800)
        t = ed.inner_text()
        print('fill ->', len(t), 'github' in t if False else ('github.com' in t))
        if 'github.com' in t:
            print('FILL OK', len(t))
            pg.screenshot(path=OUT + r'\pub-21-desc.png', full_page=True)
            raise SystemExit(0)
    except SystemExit:
        raise
    except Exception as e:  # noqa: BLE001
        print('fill fail', str(e)[:200])

    # strategy 2: execCommand
    ok = pg.evaluate(
        """(text) => {
            const ed = document.querySelector('.desc-container .ql-editor');
            ed.focus();
            const sel = window.getSelection();
            const range = document.createRange();
            range.selectNodeContents(ed);
            sel.removeAllRanges(); sel.addRange(range);
            const done = document.execCommand('insertText', false, text);
            return {done, len: ed.innerText.length};
        }""",
        desc,
    )
    print('execCommand ->', ok)
    pg.wait_for_timeout(800)
    t = ed.inner_text()
    print('now len', len(t), 'github.com' in t, 'pan.quark.cn' in t)
    pg.screenshot(path=OUT + r'\pub-21-desc.png', full_page=True)
