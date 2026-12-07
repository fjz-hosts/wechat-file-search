"""Open a controllable Chrome at the Bilibili login page and keep the QR fresh.

usage: python bili_login.py --project <dir> [--port 9223] [--timeout 6]

Prints LOGGED_IN when the scan completes so the caller can continue.
Uses a dedicated Chrome profile under <project>/out/.bili-profile, so the first
run always needs a QR scan; later runs reuse the cookies.
"""
import argparse
import json
import os
import subprocess
import time

from playwright.sync_api import sync_playwright

ap = argparse.ArgumentParser()
ap.add_argument('--project', default=os.getcwd())
ap.add_argument('--port', type=int, default=9223)
ap.add_argument('--timeout', type=float, default=6.0, help='hours to wait for the scan')
args = ap.parse_args()

ROOT = os.path.abspath(args.project)
OUT = os.path.join(ROOT, 'out')
os.makedirs(OUT, exist_ok=True)
PROFILE = os.path.join(OUT, '.bili-profile')
LOG = os.path.join(OUT, 'login.log')
CDP = f'http://127.0.0.1:{args.port}'

CHROME_CANDIDATES = [
    r'C:\Program Files\Google\Chrome\Application\chrome.exe',
    r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe',
    os.path.expandvars(r'%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe'),
]


def log(msg):
    line = time.strftime('[%H:%M:%S] ') + msg
    print(line, flush=True)
    open(LOG, 'a', encoding='utf-8').write(line + '\n')


def cdp_alive():
    import urllib.request
    try:
        urllib.request.urlopen(CDP + '/json/version', timeout=3).read()
        return True
    except Exception:  # noqa: BLE001
        return False


def launch_chrome():
    exe = next((p for p in CHROME_CANDIDATES if os.path.exists(p)), None)
    if exe is None:
        raise SystemExit('Chrome not found; adjust CHROME_CANDIDATES or pass a profile you control')
    subprocess.Popen([
        exe,
        f'--remote-debugging-port={args.port}',
        f'--user-data-dir={PROFILE}',
        '--no-first-run', '--no-default-browser-check',
        '--window-size=1400,900', '--start-maximized',
        'https://passport.bilibili.com/login',
    ])
    log('chrome launched')
    for _ in range(20):
        time.sleep(1)
        if cdp_alive():
            return
    raise SystemExit('CDP endpoint did not come up')


if not cdp_alive():
    launch_chrome()

deadline = time.time() + args.timeout * 3600
with sync_playwright() as p:
    while time.time() < deadline:
        try:
            b = p.chromium.connect_over_cdp(CDP)
            ctx = b.contexts[0]
            names = {c['name'] for c in ctx.cookies()}
            if 'DedeUserID' in names:
                log('LOGGED_IN')
                print('LOGGED_IN')
                break
            pg = None
            for q in ctx.pages:
                if 'passport.bilibili.com' in q.url:
                    pg = q
                    break
            if pg is None:
                pg = ctx.new_page()
                pg.goto('https://passport.bilibili.com/login', wait_until='domcontentloaded')
                time.sleep(6)
                continue
            try:
                txt = pg.inner_text('body')
            except Exception:  # noqa: BLE001
                txt = ''
            if '失效' in txt:
                pg.reload(wait_until='domcontentloaded')
                log('qr expired -> reloaded')
                time.sleep(6)
                continue
        except Exception as exc:  # noqa: BLE001
            log(f'waiting: {exc}')
        time.sleep(10)
    else:
        log('TIMEOUT waiting for scan')
        raise SystemExit('timeout')
