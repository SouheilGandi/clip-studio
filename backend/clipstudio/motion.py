"""Motion & sound: zoom punches on the big moments, sound effects, background music.

Settings live in the caption style dict (styles.DEFAULT_STYLE: motion, sfx, sfx_volume, music,
music_volume, music_duck), so they follow the same campaign < clip layering and "apply to all".
The punch times of one clip live in its layout (layout.punches, None = automatic).

Everything here is free: sound effects are synthesised (no downloads, no licences) and music
comes from the user's own folder (<home>/music). The app's live preview mirrors the timing
constants below, so keep app/src/renderer/src/lib/motion.ts (MOTION) in sync.
"""
from __future__ import annotations

import math
import subprocess
import wave
from pathlib import Path
from typing import Optional

import numpy as np

SR = 44100
MOTIONS = ("off", "subtle", "strong")
SFX_NAMES = ("off", "whoosh", "impact", "pop")
MUSIC_TYPES = {".mp3": "audio/mpeg", ".wav": "audio/wav", ".m4a": "audio/mp4", ".aac": "audio/aac",
               ".ogg": "audio/ogg", ".flac": "audio/flac"}

# zoom amount, min gap between punches (s), how long a punch holds (s), ramp in, ramp out, one per N seconds
ZOOM = {
    "subtle": {"amount": 0.08, "gap": 3.5, "hold": 0.9, "in": 0.12, "out": 0.3, "every": 6.0},
    "strong": {"amount": 0.16, "gap": 2.2, "hold": 1.1, "in": 0.05, "out": 0.25, "every": 3.5},
}
# a sound effect starts this long before its punch (the whoosh peaks on the zoom)
SFX_LEAD = {"whoosh": 0.27, "impact": 0.0, "pop": 0.0}
DUCK = 0.35          # music level while someone talks (fraction of its normal level)
MUSIC_GAIN = 0.6     # music_volume 100 -> this linear gain
SFX_GAIN = 0.8       # sfx_volume 100 -> this linear gain
ZOOM_Y = 0.45        # zoom centre, fraction of the height (faces sit a bit above the middle)


# ----------------------------------------------------------------- big moments
def loudness(src: Path, s: float, e: float, hop: float = 0.05) -> np.ndarray:
    """Loudness (dB) of [s, e] of src, one value per `hop` seconds. Empty without audio."""
    sr = 8000
    r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{max(0.0, s):.2f}", "-t", f"{max(0.1, e - s):.2f}",
                        "-i", str(src), "-vn", "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"],
                       capture_output=True)
    x = np.frombuffer(r.stdout, dtype=np.int16).astype(np.float32) / 32768.0
    n = int(sr * hop)
    if len(x) < n * 4:
        return np.zeros(0, dtype=np.float32)
    x = x[: len(x) // n * n].reshape(-1, n)
    return 20 * np.log10(np.sqrt((x ** 2).mean(axis=1)) + 1e-5)


def loud_grid(src: Path, a: float, b: float, hop: float = 0.05) -> dict:
    """Loudness envelope of [a, b] of src on a grid of `hop` seconds counted from the start of
    the video (so two envelopes of the same video line up), rounded to 0.1 dB:
    {t0, hop, db}. The clean-up cuts use it to check a pause is really quiet."""
    t0 = max(0.0, math.floor(a / hop) * hop)
    db = loudness(src, t0, b, hop) if b > t0 else np.zeros(0)
    return {"t0": round(t0, 3), "hop": hop, "db": [round(float(x), 1) for x in db]}


def _rolling_median(v: np.ndarray, k: int) -> np.ndarray:
    pad = k // 2
    p = np.pad(v, pad, mode="edge")
    win = np.lib.stride_tricks.sliding_window_view(p, k)
    return np.median(win, axis=1)[: len(v)]


def auto_punches(db: np.ndarray, s: float, e: float, words: list[dict], mode: str,
                 hop: float = 0.05) -> list[float]:
    """Source times for zoom punches: sudden loud moments (shouts, laughs, hits), snapped to
    the start of the word there; topped up with sentence starts when the audio is flat."""
    if mode not in ZOOM:
        return []
    z = ZOOM[mode]
    dur = e - s
    lo, hi = s + 0.5, e - z["hold"] - 0.3
    want = max(1, int(round(dur / z["every"])))
    picked: list[float] = []

    def free(t: float) -> bool:
        return lo <= t <= hi and all(abs(t - p) >= z["gap"] for p in picked)

    if len(db) > 10:
        base = _rolling_median(db, max(3, int(3.0 / hop) | 1))
        excess = db - base
        floor = np.percentile(db, 35)
        thr = 4.5 if mode == "strong" else 6.0
        w = 5
        cands = []
        for i in range(len(db)):
            if excess[i] < thr or db[i] < floor:
                continue
            if excess[i] < excess[max(0, i - w): i + w + 1].max():
                continue
            cands.append((float(excess[i]), s + i * hop))
        for _score, t in sorted(cands, reverse=True):
            t = _snap(t, words)
            if len(picked) < want and free(t):
                picked.append(t)
    if len(picked) < want:
        ws = sorted((x for x in words if s <= x["s"] < e), key=lambda x: x["s"])
        prev_end, prev_word = -1e9, ""
        for x in ws:
            starts = x["s"] - prev_end > 0.35 or prev_word.rstrip().endswith((".", "!", "?"))
            prev_end, prev_word = x["e"], x["w"]
            if starts and len(picked) < want and free(x["s"]):
                picked.append(x["s"])
    return sorted(round(t, 2) for t in picked)


def _snap(t: float, words: list[dict]) -> float:
    """Start of the word being said at t (or starting just before it)."""
    best = None
    for w in words:
        if w["s"] <= t + 0.05 and t - w["s"] <= 0.35 and (best is None or w["s"] > best):
            best = w["s"]
    return best if best is not None else t


def clean_punches(v) -> Optional[list[float]]:
    if v is None or not isinstance(v, list):
        return None
    out = []
    for x in v[:80]:
        try:
            out.append(round(max(0.0, float(x)), 2))
        except (TypeError, ValueError):
            continue
    return sorted(set(out))


def zoom_chain(top: str, punches: list[float], mode: str, fps: float, out_w: int, out_h: int,
               steps: Optional[list] = None) -> tuple[str, str]:
    """filter_complex text that punches in on the [top] picture at `punches` (seconds from the
    start of the clip), and holds a slight zoom over `steps` [(a, b)] (jump cuts, see
    transitions.zoom_steps). Captions and images go on afterwards, so they don't move."""
    from .transitions import JUMP_ZOOM
    punches = punches if mode in ZOOM else []
    steps = steps or []
    if not punches and not steps:
        return "", top
    fps = fps or 30.0
    expr = "1"
    if punches:
        z = ZOOM[mode]
        terms = []
        for p in punches:
            a, b = p, p + z["in"] + z["hold"] + z["out"]
            terms.append(f"clip(min((T-{a:.3f})/{z['in']:.3f},({b:.3f}-T)/{z['out']:.3f}),0,1)")
        expr += f"+{z['amount']:.3f}*({'+'.join(terms)})"
    if steps:
        expr += f"+{JUMP_ZOOM:.3f}*({'+'.join(f'between(T,{a:.3f},{b - 0.001:.3f})' for a, b in steps)})"
    expr = expr.replace("T", f"(in/{fps:.4f})")
    chain = (f"[{top}]zoompan=z='{expr}':x='(iw-iw/zoom)/2':y='(ih-ih/zoom)*{ZOOM_Y}'"
             f":d=1:s={out_w}x{out_h}:fps={fps:.4f}[zoomed]")
    return chain, "zoomed"


# ----------------------------------------------------------------- sound effects
def _norm(x: np.ndarray, peak: float = 0.9) -> np.ndarray:
    m = float(np.abs(x).max()) or 1.0
    return (x / m * peak).astype(np.float32)


def _bandpass(x: np.ndarray, fc: np.ndarray, q: float) -> np.ndarray:
    """Biquad band-pass with a centre frequency that moves sample by sample."""
    y = np.zeros_like(x)
    x1 = x2 = y1 = y2 = 0.0
    for i in range(len(x)):
        w0 = 2 * np.pi * fc[i] / SR
        alpha = np.sin(w0) / (2 * q)
        a0 = 1 + alpha
        b0, b2 = alpha / a0, -alpha / a0
        a1, a2 = -2 * np.cos(w0) / a0, (1 - alpha) / a0
        yi = b0 * x[i] + b2 * x2 - a1 * y1 - a2 * y2
        x2, x1, y2, y1 = x1, x[i], y1, yi
        y[i] = yi
    return y


def synth(name: str) -> np.ndarray:
    rng = np.random.default_rng(7)
    if name == "whoosh":
        n = int(0.55 * SR)
        t = np.linspace(0, 1, n)
        fc = 350 + 2600 * np.sin(np.pi * np.clip(t / 0.85, 0, 1)) ** 2
        x = _bandpass(rng.standard_normal(n), fc, 1.4)
        env = np.where(t < 0.5, (t / 0.5) ** 2, np.exp(-(t - 0.5) * 9))
        return _norm(x * env)
    if name == "impact":
        n = int(0.9 * SR)
        t = np.arange(n) / SR
        f = 40 + 90 * np.exp(-t / 0.06)
        body = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t / 0.28)
        click = rng.standard_normal(n) * np.exp(-t / 0.012) * 0.6
        return _norm(np.tanh(2.2 * (body + click)))
    if name == "pop":
        n = int(0.14 * SR)
        t = np.arange(n) / SR
        f = 350 + 650 * np.exp(-t / 0.02)
        x = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t / 0.035)
        return _norm(x * np.minimum(1, t / 0.002), 0.8)
    raise KeyError(name)


def write_wav(path: Path, x: np.ndarray, sr: int = SR) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = (np.clip(x, -1, 1) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())
    return path


def sfx_file(folder: Path, name: str) -> Path:
    """The effect as a WAV (made once, kept in `folder`) for the editor's preview."""
    if name not in SFX_NAMES[1:]:
        raise KeyError(name)
    p = folder / f"{name}.wav"
    if not p.exists():
        write_wav(p, synth(name))
    return p


# ----------------------------------------------------------------- music
def music_files(folder: Path) -> list[str]:
    if not folder.is_dir():
        return []
    return sorted((f.name for f in folder.iterdir() if f.is_file() and f.suffix.lower() in MUSIC_TYPES),
                  key=str.lower)


def pick_music(choice: str, folder: Path, seed: int) -> Optional[str]:
    """File name for a style's music choice: "" = none, "random" = one per clip (always the
    same one for the same clip), else that file if it still exists."""
    files = music_files(folder)
    if not choice or not files:
        return None
    if choice == "random":
        return files[abs(int(seed)) % len(files)]  # the editor's preview picks the same way
    return choice if choice in files else None


def decode(path: Path, dur: float) -> np.ndarray:
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-t", f"{dur + 1:.2f}", "-vn", "-ac", "1",
                        "-ar", str(SR), "-f", "f32le", "-"], capture_output=True)
    return np.frombuffer(r.stdout, dtype=np.float32)


def speech_spans(words: list[dict], pad: float = 0.2) -> list[tuple[float, float]]:
    out: list[list[float]] = []
    for w in sorted(words, key=lambda w: w["s"]):
        a, b = w["s"] - pad, w["e"] + pad
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def duck_gain(n: int, spans: list[tuple[float, float]], rate: int = 100) -> np.ndarray:
    """Music gain per sample: 1 between sentences, DUCK while someone talks (smooth)."""
    m = int(n / SR * rate) + 2
    target = np.ones(m)
    for a, b in spans:
        target[max(0, int(a * rate)): max(0, int(b * rate))] = DUCK
    g = np.empty(m)
    cur = 1.0
    down, up = 1 - np.exp(-1 / (0.08 * rate)), 1 - np.exp(-1 / (0.4 * rate))
    for i in range(m):
        cur += (target[i] - cur) * (down if target[i] < cur else up)
        g[i] = cur
    return np.interp(np.arange(n) / SR * rate, np.arange(m), g)


def bed_track(dur: float, style: dict, punches: list[float], words: list[dict],
              music: Optional[Path]) -> Optional[np.ndarray]:
    """Sound effects + background music for a clip, as one mono track to mix under its audio.
    `punches` and `words` are on the clip's own timeline (seconds from its start)."""
    n = int(dur * SR)
    if n <= 0:
        return None
    bed = np.zeros(n, dtype=np.float32)
    used = False
    name = style.get("sfx", "off")
    if name in SFX_LEAD and punches and style.get("motion", "off") in ZOOM:
        fx = synth(name) * (float(style.get("sfx_volume", 60)) / 100 * SFX_GAIN)
        for p in punches:
            i = int((p - SFX_LEAD[name]) * SR)
            a, b = max(0, i), min(n, i + len(fx))
            if b > a:
                bed[a:b] += fx[a - i: b - i]
                used = True
    if music is not None and music.exists():
        x = decode(music, dur)
        if len(x):
            x = np.tile(x, int(np.ceil(n / len(x))))[:n]
            g = float(style.get("music_volume", 25)) / 100 * MUSIC_GAIN
            env = np.ones(n, dtype=np.float32)
            fi, fo = min(n, int(0.4 * SR)), min(n, int(1.0 * SR))
            env[:fi] = np.linspace(0, 1, fi)
            env[n - fo:] = np.minimum(env[n - fo:], np.linspace(1, 0, fo))
            if style.get("music_duck", True):
                env *= duck_gain(n, speech_spans(words)).astype(np.float32)
            bed += x * env * g
            used = True
    return bed if used else None
