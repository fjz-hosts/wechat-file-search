"""Upload + fill + (optionally) submit a video on Bilibili through the logged-in Chrome.

usage:
  python bili_upload.py --project <dir> --video out/xxx.mp4 --cover out/cover43.png \
                        --meta out/bili.json [--port 9223] [--submit]

bili.json: { title, desc, tags: [], declaration: "含AI生成内容", partition_text: "科技数码" }

Every step is defensive: failures are logged + screenshotted, and submission only
happens when title / declaration / partition are actually set.
"""
import argparse
import json
import os
import time

from playwright.sync_api import sync_playwright

ap = argparse.ArgumentParser()
ap.add_argument('--project', default=os.getcwd())
ap.add_argument('--video', required=True)
ap.add_argument('--cover', default=None)
ap.add_argument('--meta', required=True)
ap.add_argument('--port', type=int, default=9223)
ap.add_argument('--submit', action='store_true')
args = ap.parse_args()

ROOT = os.path.abspath(args.project)
OUT = os.path.join(ROOT, 'out')
VIDEO = os.path.abspath(args.video)
COVER = os.path.abspath(args.cover) if args.cover else None
META = json.load(open(args.meta, encoding='utf-8'))
UPLOAD_URL = 'https://member.bilibili.com/platform/upload/video/frame'
LOG = os.path.join(OUT, 'publish.log')
CDP = f'http://127.0.0.1:{args.port}'


def log(msg):
    line = time.strftime('[%H:%M:%S] ') + str(msg)
    print(line, flush=True)
    open(LOG, 'a', encoding='utf-8').write(line + '\n')


def shot(pg, name):
    try:
        pg.screenshot(path=os.path.join(OUT, f'pub-{name}.png'), full_page=True)
    except Exception as exc:  # noqa: BLE001
        log(f'screenshot {name} failed: {exc}')


with sync_playwright() as p:
    b = p.chromium.connect_over_cdp(CDP)
    ctx = b.contexts[0]
    if 'DedeUserID' not in {c['name'] for c in ctx.cookies()}:
        raise SystemExit('not logged in - run bili_login.py first')

    pg = None
    for q in ctx.pages:
        if 'member.bilibili.com' in q.url:
            pg = q
            break
    if pg is None:
        pg = ctx.new_page()
    pg.goto(UPLOAD_URL, wait_until='domcontentloaded', timeout=90000)
    pg.wait_for_timeout(8000)
    shot(pg, '01-page')

    # ---- 0. risk-control SMS verification (requires a human) ----
    if '短信验证' in pg.inner_text('body'):
        log('SMS verification required: ask the user to enter the code in the browser window')
        print('ACTION_REQUIRED: 请在浏览器里完成短信验证', flush=True)
        for i in range(240):
            pg.wait_for_timeout(5000)
            try:
                if '短信验证' not in pg.inner_text('body'):
                    log('sms verified')
                    break
            except Exception:  # noqa: BLE001
                pass
        else:
            raise SystemExit('sms verification timeout')

    # ---- 1. pick the video file ----
    inputs = pg.query_selector_all('input[type=file]')
    log(f'file inputs: {len(inputs)}')
    target = None
    for inp in inputs:
        acc = inp.get_attribute('accept') or ''
        if 'video' in acc or '.mp4' in acc:
            target = inp
            break
    target = target or (inputs[0] if inputs else None)
    if target is None:
        raise SystemExit('no file input on upload page')
    target.set_input_files(VIDEO)
    log('video selected')

    # ---- 2. wait for upload / transcode ----
    ready = False
    for i in range(360):
        pg.wait_for_timeout(5000)
        try:
            txt = pg.inner_text('body')
        except Exception:  # noqa: BLE001
            continue
        if '上传完成' in txt or '转码完成' in txt:
            log('upload done')
            ready = True
            break
        if i % 12 == 0:
            shot(pg, '02-uploading')
            log(f'  uploading {i // 12} min')
    if not ready:
        log('upload did not finish in 30 min - continuing anyway')
    pg.wait_for_timeout(4000)

    # dismiss the "上传完成第一时间通知" promo modal if it is open
    try:
        loc = pg.get_by_text('知道了', exact=True)
        if loc.count():
            loc.first.click(timeout=3000)
            pg.wait_for_timeout(800)
    except Exception:  # noqa: BLE001
        pass
    shot(pg, '03-uploaded')

    # ---- 3. title ----
    title_ok = False
    try:
        inp = pg.locator('input[placeholder*="标题"]').first
        inp.click(timeout=8000)
        inp.fill(META['title'][:78])
        title_ok = True
        log('title set')
    except Exception as exc:  # noqa: BLE001
        log(f'title failed: {exc}')

    # ---- 4. declaration ----
    decl_ok = False
    decl = META.get('declaration', '含AI生成内容')
    try:
        pg.locator('div.bcc-select').first.click(timeout=6000)
        pg.wait_for_timeout(1000)
        pg.get_by_text(decl, exact=True).first.click(timeout=5000)
        decl_ok = True
        log(f'declaration: {decl}')
    except Exception as exc:  # noqa: BLE001
        log(f'declaration failed: {exc}')

    # ---- 5. partition (only touch it if it differs) ----
    part_ok = False
    want = META.get('partition_text')
    try:
        ctrl = pg.locator('div.select-controller').first
        cur = ctrl.inner_text(timeout=3000).strip()
        if not want or want in cur:
            part_ok = True
            log(f'partition already: {cur}')
        else:
            ctrl.click(timeout=6000)
            pg.wait_for_timeout(1200)
            shot(pg, '05-partition')
            pg.get_by_text(want, exact=True).first.click(timeout=5000)
            pg.wait_for_timeout(1200)
            part_ok = True
            log(f'partition -> {want}')
    except Exception as exc:  # noqa: BLE001
        log(f'partition failed: {exc}')

    # ---- 6. tags: clear defaults, then add ----
    try:
        for _ in range(12):
            removed = pg.evaluate("""() => {
              const c = document.querySelector('.tag-pre-wrp .label-item-v2-container');
              if (!c) return false;
              const s = c.querySelector('svg.close');
              if (s) { s.dispatchEvent(new MouseEvent('mouseover',{bubbles:true}));
                       s.dispatchEvent(new MouseEvent('click',{bubbles:true})); return true; }
              return false;
            }""")
            if not removed:
                break
            pg.wait_for_timeout(450)
        tin = pg.locator('input[placeholder*="Enter"]').first
        for tag in META.get('tags', [])[:10]:
            tin.click(timeout=4000)
            pg.keyboard.type(tag, delay=60)
            pg.keyboard.press('Enter')
            pg.wait_for_timeout(300)
        tags = pg.evaluate("""() => [...document.querySelectorAll('.tag-pre-wrp .label-item-v2-content')].map(e=>e.innerText)""")
        log(f'tags: {tags}')
    except Exception as exc:  # noqa: BLE001
        log(f'tags failed: {exc}')

    # ---- 7. description ----
    try:
        ed = pg.locator('div.ql-editor').first
        ed.click(timeout=6000)
        pg.keyboard.insert_text(META['desc'])
        log('desc set')
    except Exception as exc:  # noqa: BLE001
        log(f'desc failed: {exc}')

    # ---- 8. cover ----
    if COVER:
        try:
            if pg.get_by_text('添加封面', exact=True).count():
                pg.get_by_text('添加封面', exact=True).first.click(timeout=6000)
                pg.wait_for_timeout(2500)
            with pg.expect_file_chooser(timeout=8000) as fc:
                pg.get_by_text('拖拽图片或点击上传').first.click()
            fc.value.set_files(COVER)
            pg.wait_for_timeout(3500)
            shot(pg, '08-cover-dialog')
            try:
                pg.get_by_text('确认同步', exact=True).first.click(timeout=4000)
                pg.wait_for_timeout(1500)
            except Exception:  # noqa: BLE001
                pass
            pg.get_by_text('完成', exact=True).first.click(timeout=5000)
            pg.wait_for_timeout(2000)
            log('cover set')
        except Exception as exc:  # noqa: BLE001
            log(f'cover failed: {exc}')

    pg.wait_for_timeout(1500)
    shot(pg, '09-ready')
    log(f'check: title_ok={title_ok} declaration_ok={decl_ok} partition_ok={part_ok}')

    # ---- 9. submit ----
    if not args.submit:
        log('form filled; re-run with --submit to publish')
        raise SystemExit(0)
    if not (title_ok and decl_ok and part_ok):
        log('NOT submitting: required fields missing')
        raise SystemExit(2)

    pg.get_by_text('立即投稿', exact=True).first.click(timeout=10000)
    pg.wait_for_timeout(6000)
    shot(pg, '10-after-submit')
    txt = pg.inner_text('body')
    if '恭喜你上传第一个稿件' in txt or '投稿成功' in txt or '稿件投递成功' in txt:
        log('submitted OK')
    else:
        log('submit result unclear - check out/pub-10-after-submit.png')

    # ---- 10. find the BV id ----
    try:
        pg.goto('https://member.bilibili.com/platform/upload-manager/article',
                wait_until='domcontentloaded', timeout=60000)
        pg.wait_for_timeout(5000)
        href = pg.evaluate("""() => {
          const a = [...document.querySelectorAll('a')].find(x => (x.href||'').includes('bvid='));
          return a ? a.href : null;
        }""")
        shot(pg, '11-manager')
        if href:
            bv = href.split('bvid=')[1].split('&')[0]
            log(f'BV={bv}  https://www.bilibili.com/video/{bv}')
            print('BV=' + bv)
        else:
            log('BV not found yet (review pending?)')
    except Exception as exc:  # noqa: BLE001
        log(f'bv lookup failed: {exc}')
