"""Check whether the controlled Chrome (CDP 9223) is logged in to Bilibili."""
import json

from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    b = p.chromium.connect_over_cdp('http://127.0.0.1:9223')
    ctx = b.contexts[0]
    pages = [x for x in ctx.pages if 'bilibili.com' in x.url] or ctx.pages
    print('pages:', [x.url for x in ctx.pages][:5])
    pg = pages[0]
    txt = pg.evaluate(
        "() => fetch('https://api.bilibili.com/x/web-interface/nav',"
        "{credentials:'include'}).then(r=>r.text())"
    )
    print(txt[:300])
    try:
        d = json.loads(txt)
        if d.get('data', {}).get('isLogin'):
            print('LOGIN=YES', d['data'].get('uname'), d['data'].get('mid'))
        else:
            print('LOGIN=NO')
    except Exception as e:  # noqa: BLE001
        print('PARSE_FAIL', e)
