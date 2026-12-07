"""Synthesize a soft ambient/tech bed (royalty-free, generated from scratch)."""
import json
import os
import sys

import numpy as np
import soundfile as sf

ROOT = os.path.abspath(sys.argv[1]) if (len(sys.argv) > 1 and os.path.isdir(sys.argv[1])) else os.getcwd()
SR = 48000
tl = json.load(open(os.path.join(ROOT, 'timeline.json'), encoding='utf-8'))
TOTAL = tl['total'] + 1.0
N = int(TOTAL * SR)

rng = np.random.default_rng(7)

# A minor progression: Am9, Fmaj7, Cmaj7, G6  (freqs in Hz)
CHORDS = [
    [110.00, 164.81, 220.00, 261.63, 329.63],   # A2 C3 A3 C4 E4
    [87.31, 130.81, 174.61, 220.00, 261.63],    # F2 C3 F3 A3 C4
    [130.81, 196.00, 261.63, 329.63, 392.00],   # C3 G3 C4 E4 G4
    [98.00, 146.83, 196.00, 246.94, 293.66],    # G2 D3 G3 B3 D4
]
BAR = 60.0 / 74 * 4          # 4 beats at 74 bpm
CHORD_LEN = BAR * 2

t = np.arange(N) / SR
out_l = np.zeros(N)
out_r = np.zeros(N)


def env(n, attack_s, release_s):
    a = int(attack_s * SR)
    r = int(release_s * SR)
    e = np.ones(n)
    a = min(a, n)
    r = min(r, n)
    if a > 0:
        e[:a] = np.linspace(0, 1, a) ** 1.5
    if r > 0:
        e[-r:] *= np.linspace(1, 0, r) ** 1.2
    return e


def bandnoise(n, lo, hi):
    w = rng.normal(0, 1, n)
    spec = np.fft.rfft(w)
    freqs = np.fft.rfftfreq(n, 1 / SR)
    spec[(freqs < lo) | (freqs > hi)] *= 0.02
    y = np.fft.irfft(spec, n)
    return y / (np.max(np.abs(y)) + 1e-9)


# ---- pad ----
pos = 0.0
ci = 0
while pos < TOTAL:
    chord = CHORDS[ci % len(CHORDS)]
    n = int(min(CHORD_LEN, TOTAL - pos) * SR)
    if n <= 0:
        break
    seg = np.zeros(n)
    det = np.linspace(0, 1, n)
    for k, f in enumerate(chord):
        for d, amp in ((1.0, 1.0), (1.004, 0.5), (0.996, 0.5)):
            ph = rng.uniform(0, 6.28)
            vib = 1 + 0.0012 * np.sin(2 * np.pi * (0.13 + 0.07 * k) * t[:n] + ph)
            seg += amp * np.sin(2 * np.pi * f * d * det * 0 + 2 * np.pi * f * d * t[:n] * vib + ph)
    seg /= len(chord) * 2.0
    seg *= env(n, 1.6, 1.8)
    seg *= 0.30
    s = int(pos * SR)
    out_l[s:s + n] += seg * (0.55 + 0.12 * np.sin(2 * np.pi * 0.05 * t[:n]))
    out_r[s:s + n] += seg * (0.55 + 0.12 * np.sin(2 * np.pi * 0.05 * t[:n] + 1.7))
    pos += CHORD_LEN
    ci += 1

# ---- sub bass ----
pos = 0.0
while pos < TOTAL:
    f = CHORDS[int(pos / CHORD_LEN) % len(CHORDS)][0] / 2
    n = int(min(CHORD_LEN, TOTAL - pos) * SR)
    seg = np.sin(2 * np.pi * f * t[:n]) * env(n, 0.9, 1.4) * 0.16
    s = int(pos * SR)
    out_l[s:s + n] += seg
    out_r[s:s + n] += seg
    pos += CHORD_LEN

# ---- soft arpeggio (sparse) ----
step = BAR / 2
pos = 0.0
i = 0
while pos < TOTAL:
    chord = CHORDS[int(pos / CHORD_LEN) % len(CHORDS)]
    f = chord[(i * 2 + 1) % len(chord)] * 2
    n = int(min(2.6, TOTAL - pos) * SR)
    if n > 10:
        seg = np.sin(2 * np.pi * f * t[:n]) + 0.35 * np.sin(4 * np.pi * f * t[:n])
        seg *= np.exp(-t[:n] * 2.6) * 0.05
        s = int(pos * SR)
        pan = 0.5 + 0.35 * np.sin(i * 1.3)
        out_l[s:s + n] += seg * (1 - pan)
        out_r[s:s + n] += seg * pan
    pos += step
    i += 1

# ---- air ----
air = bandnoise(N, 300, 5200) * 0.012
air *= 0.6 + 0.4 * np.sin(2 * np.pi * 0.03 * t)[:N]
out_l += air
out_r += np.roll(air, 977)

# ---- gentle low pulse every bar ----
pos = 0.0
while pos < TOTAL:
    n = int(min(1.2, TOTAL - pos) * SR)
    f = 58.0
    seg = np.sin(2 * np.pi * f * t[:n] + 0.4 * np.sin(2 * np.pi * 3 * t[:n]))
    seg *= np.exp(-t[:n] * 7) * 0.10
    s = int(pos * SR)
    out_l[s:s + n] += seg
    out_r[s:s + n] += seg
    pos += BAR * 2

# ---- master ----
mix = np.stack([out_l, out_r], axis=1)
mix = np.tanh(mix * 1.15) * 0.85
peak = np.max(np.abs(mix))
mix = mix / peak * 0.62
# fade in / out
f_in = int(2.0 * SR)
f_out = int(2.5 * SR)
mix[:f_in] *= np.linspace(0, 1, f_in)[:, None] ** 1.4
mix[-f_out:] *= np.linspace(1, 0, f_out)[:, None] ** 1.2
sf.write(os.path.join(ROOT, 'bgm.wav'), mix, SR, subtype='PCM_16')
print('bgm.wav', mix.shape, f'{TOTAL:.1f}s')
