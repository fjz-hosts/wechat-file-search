import argparse
import json
import os
import subprocess
import time

from playwright.sync_api import sync_playwright

ap = argparse.ArgumentParser()
ap.add_argument('--project', default=os.getcwd(), help='项目目录（含 index.html / timeline.json）')
ap.add_argument('--start', type=float, default=0.0)
ap.add_argument('--end', type=float, default=None)
ap.add_argument('--fps', type=int, default=30)
ap.add_argument('--out', default=None)
ap.add_argument('--crf', type=int, default=17)
args = ap.parse_args()

ROOT = os.path.abspath(args.project)
FPS = args.fps
tl = json.load(open(os.path.join(ROOT, 'timeline.json'), encoding='utf-8'))
TOTAL = tl['total']
start = args.start
end = args.end if args.end is not None else TOTAL
out = args.out or os.path.join(ROOT, 'build', 'video_silent.mp4')
os.makedirs(os.path.dirname(out), exist_ok=True)

n_frames = int(round((end - start) * FPS))

ff = subprocess.Popen(
    ['ffmpeg', '-y', '-v', 'error',
     '-f', 'image2pipe', '-framerate', str(FPS), '-i', '-',
     '-c:v', 'libx264', '-preset', 'medium', '-crf', str(args.crf),
     '-pix_fmt', 'yuv420p', '-movflags', '+faststart', out],
    stdin=subprocess.PIPE)

with sync_playwright() as p:
    b = p.chromium.launch(args=['--force-device-scale-factor=1', '--font-render-hinting=none',
                                '--disable-lcd-text', '--hide-scrollbars'])
    pg = b.new_page(viewport={'width': 1920, 'height': 1080}, device_scale_factor=1)
    pg.goto('file:///' + os.path.join(ROOT, 'index.html').replace('\\', '/'))
    pg.wait_for_function('window.TL !== undefined && document.readyState === "complete"')
    pg.wait_for_timeout(500)

    t0 = time.time()
    for i in range(n_frames):
        t = start + i / FPS
        pg.evaluate(f'render({round(t, 4)})')
        buf = pg.screenshot(type='jpeg', quality=93, animations='disabled')
        ff.stdin.write(buf)
        if i % 300 == 0 and i:
            el = time.time() - t0
            rate = (i + 1) / el
            print(f'{i}/{n_frames}  {rate:.1f} fps  eta {(n_frames - i - 1) / rate / 60:.1f} min', flush=True)
    ff.stdin.close()
    ff.wait()
    b.close()

print(f'done {n_frames} frames in {(time.time() - t0) / 60:.1f} min -> {out}')
