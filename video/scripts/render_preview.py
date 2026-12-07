"""Render a handful of PNG frames for fast visual review.

usage: python render_preview.py [--project DIR] [--times 5 22 48 ...]
"""
import argparse
import json
import os

from playwright.sync_api import sync_playwright

ap = argparse.ArgumentParser()
ap.add_argument('--project', default=os.getcwd())
ap.add_argument('--times', nargs='*', type=float, default=None)
args = ap.parse_args()

ROOT = os.path.abspath(args.project)
tl = json.load(open(os.path.join(ROOT, 'timeline.json'), encoding='utf-8'))
times = args.times
if not times:
    times = [s['start'] + (s['end'] - s['start']) * 0.45 for s in tl['scenes']]

outdir = os.path.join(ROOT, 'build', 'preview')
os.makedirs(outdir, exist_ok=True)

with sync_playwright() as p:
    b = p.chromium.launch(args=['--force-device-scale-factor=1', '--font-render-hinting=none'])
    pg = b.new_page(viewport={'width': 1920, 'height': 1080}, device_scale_factor=1)
    pg.goto('file:///' + os.path.join(ROOT, 'index.html').replace('\\', '/'))
    pg.wait_for_function('window.TL !== undefined && document.readyState === "complete"')
    pg.wait_for_timeout(400)
    for i, t in enumerate(times):
        pg.evaluate(f'render({t})')
        pg.wait_for_timeout(60)
        name = f'{i:02d}-t{t:.0f}.png'
        pg.screenshot(path=os.path.join(outdir, name))
        print(name)
    b.close()
