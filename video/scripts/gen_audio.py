#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TTS + timeline builder for the dsh-go-remote intro video."""
import asyncio
import hashlib
import json
import os
import sys
import re
import subprocess

import numpy as np
import soundfile as sf

ROOT = os.path.abspath(sys.argv[1]) if (len(sys.argv) > 1 and os.path.isdir(sys.argv[1])) else os.getcwd()
SR = 48000
GAP_IN_LINE = 0.05
GAP_LINE = 0.16
GAP_SCENE = 0.62
LEAD = 1.15
TAIL = 2.4
MAX_CHUNK = 26


def split_line(text):
    text = text.strip()
    if len(text) <= MAX_CHUNK:
        return [text]
    parts = re.findall(r'[^，。！？；：、]+[，。！？；：、]?', text)
    parts = [p for p in parts if p]
    out, cur = [], ''
    for p in parts:
        if not cur:
            cur = p
        elif len(cur) + len(p) <= MAX_CHUNK:
            cur += p
        else:
            out.append(cur)
            cur = p
    if cur:
        out.append(cur)
    final = []
    for c in out:
        while len(c) > MAX_CHUNK + 6:
            cut = MAX_CHUNK
            seg = c[:cut]
            for sep in '，、；：':
                idx = seg.rfind(sep)
                if idx >= 10:
                    cut = idx + 1
                    break
            final.append(c[:cut])
            c = c[cut:]
        if c:
            final.append(c)
    return [f.strip() for f in final if f.strip()]


def wav_dur(path):
    return float(sf.info(path).duration)


async def synth(text, voice, rate, pitch, out_mp3):
    import edge_tts
    last = None
    for attempt in range(4):
        try:
            com = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch)
            await com.save(out_mp3)
            if os.path.getsize(out_mp3) > 2000:
                return
        except Exception as exc:  # noqa: BLE001
            last = exc
            await asyncio.sleep(1.2 * (attempt + 1))
    raise RuntimeError(f'TTS failed for {text!r}: {last}')


def to_wav(src, dst):
    subprocess.run(['ffmpeg', '-y', '-v', 'error', '-i', src, '-ac', '1', '-ar', str(SR), dst],
                   check=True)


async def main():
    spec = json.load(open(os.path.join(ROOT, 'script.json'), encoding='utf-8'))
    voice = spec['meta']['voice']
    rate = spec['meta'].get('rate', '+0%')
    pitch = spec['meta'].get('pitch', '+0Hz')

    audio_dir = os.path.join(ROOT, 'audio')
    chunks = []
    idx = 0
    for scene in spec['scenes']:
        for li, line in enumerate(scene['lines']):
            for ci, piece in enumerate(split_line(line)):
                idx += 1
                key = hashlib.sha1(f'{voice}|{rate}|{piece}'.encode('utf-8')).hexdigest()[:16]
                mp3 = os.path.join(audio_dir, f'{idx:03d}-{key}.mp3')
                wav = os.path.join(audio_dir, f'{idx:03d}-{key}.wav')
                if not (os.path.exists(wav) and os.path.getsize(wav) > 3000):
                    await synth(piece, voice, rate, pitch, mp3)
                    to_wav(mp3, wav)
                chunks.append({
                    'i': idx, 'scene': scene['id'], 'line': li, 'piece': ci,
                    'text': piece, 'wav': wav, 'dur': wav_dur(wav),
                })
            print(f'  [{idx:03d}] {line}', flush=True)

    # ---- build timeline -------------------------------------------------
    t = LEAD
    prev_scene = None
    prev_line = None
    for c in chunks:
        if prev_scene is None:
            gap = 0.0
        elif c['scene'] != prev_scene:
            gap = GAP_SCENE
        elif c['line'] != prev_line:
            gap = GAP_LINE
        else:
            gap = GAP_IN_LINE
        t += gap
        c['start'] = round(t, 3)
        t += c['dur']
        c['end'] = round(t, 3)
        prev_scene, prev_line = c['scene'], c['line']

    total = round(t + TAIL, 3)

    scenes = []
    for s in spec['scenes']:
        members = [c for c in chunks if c['scene'] == s['id']]
        scenes.append({
            'id': s['id'], 'label': s['label'], 'chapter': s.get('chapter', ''),
            'start': round(members[0]['start'] - 0.45, 3),
            'end': round(members[-1]['end'] + (GAP_SCENE - 0.45), 3),
            'lines': [c['text'] for c in members],
        })
    scenes[0]['start'] = 0.0
    scenes[-1]['end'] = total
    for i in range(len(scenes) - 1):
        scenes[i]['end'] = round((scenes[i]['end'] + scenes[i + 1]['start']) / 2, 3)
        scenes[i + 1]['start'] = scenes[i]['end']

    tl = {'total': total, 'lead': LEAD, 'chunks': chunks, 'scenes': scenes}
    with open(os.path.join(ROOT, 'timeline.json'), 'w', encoding='utf-8') as f:
        json.dump(tl, f, ensure_ascii=False, indent=1)
    with open(os.path.join(ROOT, 'timeline.js'), 'w', encoding='utf-8') as f:
        f.write('window.TL = ')
        json.dump(tl, f, ensure_ascii=False)
        f.write(';\n')

    # ---- concat voice track --------------------------------------------
    buf = np.zeros(int(total * SR), dtype=np.float32)
    for c in chunks:
        data, sr = sf.read(c['wav'], dtype='float32')
        if sr != SR:
            raise RuntimeError('sample rate mismatch')
        if data.ndim > 1:
            data = data.mean(axis=1)
        start = int(c['start'] * SR)
        buf[start:start + len(data)] += data
    peak = float(np.max(np.abs(buf))) or 1.0
    buf = buf / peak * 0.89
    sf.write(os.path.join(ROOT, 'voice_raw.wav'), buf, SR, subtype='PCM_16')

    # ---- subtitles ------------------------------------------------------
    def ts(sec):
        sec = max(0.0, sec)
        h = int(sec // 3600)
        m = int(sec % 3600 // 60)
        s = sec % 60
        return f'{h}:{m:02d}:{s:05.2f}'

    header = """[Script Info]
Title: dsh-go-remote intro
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Sub,HarmonyOS Sans SC,50,&H00FFFFFF,&H00FFFFFF,&HA0000000,&H64000000,-1,0,0,0,100,100,0.6,0,1,2.6,0.8,2,240,240,64,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = []
    for c in chunks:
        lines.append(f"Dialogue: 0,{ts(c['start'])},{ts(c['end'] + 0.12)},Sub,,0,0,0,,{{\\fad(140,140)}}{c['text']}")
    with open(os.path.join(ROOT, 'subs.ass'), 'w', encoding='utf-8') as f:
        f.write(header + '\n'.join(lines) + '\n')

    print(f'\nchunks={len(chunks)} voice_end={chunks[-1]["end"]:.1f}s total={total:.1f}s '
          f'({int(total // 60)}:{total % 60:04.1f})')
    for s in scenes:
        print(f"  {s['label']:<18} {s['start']:6.1f} -> {s['end']:6.1f}  ({s['end'] - s['start']:5.1f}s)")


if __name__ == '__main__':
    asyncio.run(main())
