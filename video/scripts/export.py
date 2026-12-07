"""Export deliverables from timeline.json + script.json:
  out/subs.srt        字幕（可单独上传）
  out/narration.md    纯配音稿
  out/视频文案.md       分镜 + 逐句稿（带时间码）

usage: python export.py [--project DIR]
"""
import argparse
import json
import os

ap = argparse.ArgumentParser()
ap.add_argument('--project', default=os.getcwd())
args = ap.parse_args()
ROOT = os.path.abspath(args.project)
OUT = os.path.join(ROOT, 'out')
os.makedirs(OUT, exist_ok=True)

tl = json.load(open(os.path.join(ROOT, 'timeline.json'), encoding='utf-8'))
spec = json.load(open(os.path.join(ROOT, 'script.json'), encoding='utf-8'))
VIS = {s['id']: s.get('visual', '') for s in spec['scenes']}


def srt_ts(sec):
    h = int(sec // 3600)
    m = int(sec % 3600 // 60)
    s = int(sec % 60)
    ms = int(round((sec - int(sec)) * 1000))
    return f'{h:02d}:{m:02d}:{s:02d},{ms:03d}'


def mmss(x):
    return f'{int(x // 60):02d}:{int(x % 60):02d}'


cues = []
for c in tl['chunks']:
    cues.append(f"{c['i']}\n{srt_ts(c['start'])} --> {srt_ts(c['end'])}\n{c['text']}\n")
open(os.path.join(OUT, 'subs.srt'), 'w', encoding='utf-8').write('\n'.join(cues))

lines = ['# 视频文案与分镜', '',
         f"总时长 {mmss(tl['total'])}（{tl['total']:.1f}s）", '']
for s in tl['scenes']:
    lines.append(f"## {s['label']}　`{mmss(s['start'])} - {mmss(s['end'])}`")
    lines.append('')
    if VIS.get(s['id']):
        lines.append(f"**画面**：{VIS[s['id']]}")
        lines.append('')
    lines.append('**配音**：')
    for c in tl['chunks']:
        if c['scene'] == s['id']:
            lines.append(f"- `{mmss(c['start'])}` {c['text']}")
    lines.append('')
open(os.path.join(OUT, '视频文案.md'), 'w', encoding='utf-8').write('\n'.join(lines))

narr = ['# 配音稿', '', f"总时长 {mmss(tl['total'])} · 字数 {sum(len(c['text']) for c in tl['chunks'])}", '']
for s in tl['scenes']:
    narr.append(f"## {s['label']}")
    for c in tl['chunks']:
        if c['scene'] == s['id']:
            narr.append(f"- {c['text']}")
    narr.append('')
open(os.path.join(OUT, 'narration.md'), 'w', encoding='utf-8').write('\n'.join(narr))

# 章节表，直接粘进 B 站简介
print('章节（可贴简介）：')
for s in tl['scenes']:
    print(f"{mmss(s['start'])} {s['label']}")
print(f"\nok: {len(cues)} cues")
