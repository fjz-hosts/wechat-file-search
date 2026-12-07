"""Render a cover HTML to PNG at an exact size.

usage: python make_cover.py --html cover-4x3.html --out out/cover43.png [--w 1200 --h 900]
       python make_cover.py --html cover.html --out out/cover.png --w 1146 --h 717
"""
import argparse
import os

from playwright.sync_api import sync_playwright

ap = argparse.ArgumentParser()
ap.add_argument('--html', required=True)
ap.add_argument('--out', required=True)
ap.add_argument('--w', type=int, default=1200)
ap.add_argument('--h', type=int, default=900)
args = ap.parse_args()

html_path = os.path.abspath(args.html)
out_path = os.path.abspath(args.out)
os.makedirs(os.path.dirname(out_path), exist_ok=True)

with sync_playwright() as p:
    b = p.chromium.launch(args=['--force-device-scale-factor=1'])
    pg = b.new_page(viewport={'width': args.w, 'height': args.h}, device_scale_factor=1)
    pg.goto('file:///' + html_path.replace('\\', '/'))
    pg.wait_for_timeout(900)
    pg.wait_for_timeout(300)
    pg.screenshot(path=out_path)
    b.close()
print('ok', out_path)
