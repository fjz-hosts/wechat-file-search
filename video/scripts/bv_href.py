"""Find the BV id of the newest video in the manager list."""
from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    b = p.chromium.connect_over_cdp('http://127.0.0.1:9223')
    ctx = b.contexts[0]
    pg = [x for x in ctx.pages if 'member.bilibili.com' in x.url][0]
    pg.bring_to_front()
    rows = pg.eval_on_selector_all(
        "a[href*='BV']",
        "els => els.slice(0,8).map(e => ({href: e.getAttribute('href'), txt: (e.innerText||'').slice(0,40)}))",
    )
    for r in rows:
        print(r)
    # also the first card title link
    t = pg.eval_on_selector_all(
        "div[class*=title], span[class*=title]",
        "els => els.slice(0,6).map(e => (e.innerText||'').slice(0,50))",
    )
    print('titles:', t)
