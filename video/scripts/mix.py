"""Mix picture + voice + BGM + burned subtitles into the final deliverable.

usage: python mix.py [<项目目录>] [--out out/final.mp4]
"""
import json
import os
import subprocess
import sys

ROOT = os.path.abspath(sys.argv[1]) if (len(sys.argv) > 1 and os.path.isdir(sys.argv[1])) else os.getcwd()
out_rel = 'out/final.mp4'
if '--out' in sys.argv:
    out_rel = sys.argv[sys.argv.index('--out') + 1]

tl = json.load(open(os.path.join(ROOT, 'timeline.json'), encoding='utf-8'))
TOTAL = tl['total']

src = os.path.join(ROOT, 'build', 'video_silent.mp4')
voice = os.path.join(ROOT, 'voice_raw.wav')
bgm = os.path.join(ROOT, 'bgm.wav')
out = os.path.join(ROOT, out_rel)
os.makedirs(os.path.dirname(out), exist_ok=True)

fc = (
    "[0:v]ass=subs.ass,scale=in_range=full:out_range=tv,format=yuv420p[v];"
    "[1:a]loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000,asplit=2[v1][v2];"
    "[2:a]aresample=48000,volume=0.15[b];"
    "[b][v2]sidechaincompress=threshold=0.05:ratio=6:attack=15:release=420[bd];"
    "[v1][bd]amix=inputs=2:duration=first:weights=1 1:normalize=0,"
    "aformat=sample_fmts=fltp:channel_layouts=stereo,alimiter=limit=0.95[a]"
)

cmd = [
    'ffmpeg', '-y', '-v', 'error',
    '-i', src, '-i', voice, '-i', bgm,
    '-filter_complex', fc,
    '-map', '[v]', '-map', '[a]',
    '-c:v', 'libx264', '-preset', 'medium', '-crf', '18',
    '-pix_fmt', 'yuv420p', '-color_range', 'tv',
    '-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709',
    '-c:a', 'aac', '-b:a', '192k', '-ar', '48000',
    '-t', f'{TOTAL:.3f}', '-movflags', '+faststart', out,
]
print(' '.join(cmd))
subprocess.run(cmd, check=True, cwd=ROOT)
print('done ->', out, round(os.path.getsize(out) / 1e6, 1), 'MB')
