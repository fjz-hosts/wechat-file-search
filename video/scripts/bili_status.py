"""Check the status of submitted drafts/videos in the Bilibili creator studio.

usage: python bili_status.py [--project DIR] [--port 9223] [--watch minutes]
"""
import argparse
import os
import time

from playwright.sync_api import sync_playwright

ap = argparse.ArgumentParser()
ap.add_argument('--project', default=os.getcwd())
ap.add_argument('--port', type=int, default=9223)
ap.add_argument('--watch', type=float, default=0, help='minutes to keep polling')
args = ap.parse_args()

ROOT = os.path.abspath(args.project)
OUT = os.path.join(ROOT, 'out')
CDP = f'http://127.0.0.1:{args.port}'


def read(pg):
    pg.goto('https://member.bilibili.com/platform/upload-manager/article',
            wait_until='domcontentloaded', timeout=60000)
    pg.wait_for_timeout(4500)
    txt = pg.inner_text('body')
    lines = [l.strip() for l in txt.split('\n') if l.strip()]
    summary = [l for l in lines if ('进行中' in l or '已发布' in l or '未通过' in l or '草稿' in l)][:6]
    bv = pg.evaluate("""() => {
      const a = [...document.querySelectorAll('a')].find(x => (x.href||'').includes('bvid='));
      return a ? a.href.split('bvid=')[1].split('&')[0] : null;
    }""")
    return summary, bv


with sync_playwright() as p:
    b = p.chromium.connect_over_cdp(CDP)
    ctx = b.contexts[0]
    pg = ctx.new_page()
    end = time.time() + args.watch * 60
    while True:
        summary, bv = read(pg)
        print(time.strftime('[%H:%M:%S]'), ' '.join(summary), 'BV=' + (bv or '?'))
        if args.watch <= 0 or time.time() >= end:
            break
        time.sleep(90)
    try:
        pg.screenshot(path=os.path.join(OUT, 'status.png'), full_page=True)
    except Exception:  # noqa: BLE001
        pass
