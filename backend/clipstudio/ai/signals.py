"""Free "where are the good parts" hints shown to the AI next to the transcript.

- replay: YouTube's "most replayed" heatmap (yt-dlp reads it from the watch page).
- chat:   Twitch VOD chat replay, messages per 10 s (spikes = chat reacting). Best effort:
          Twitch may refuse it, and Kick keeps no chat after a stream, so it is often empty.
- loud:   audio loudness per second of the video itself (shouts, laughs, hype), always there.

Everything is cached in <workdir>/signals.json, and every source can fail on its own: the
picker works with whatever came back (even nothing).
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Callable

import numpy as np

CHAT_BIN = 10.0     # seconds per chat bucket
LOUD_HOP = 1.0      # seconds per loudness value
HEAT_HOT = 0.55     # replay heat (0..1, 1 = most replayed part) worth pointing out
CHAT_HOT = 2.5      # chat rate this many times the local normal = a spike
LOUD_HOT = 7.0      # dB above the local normal = a loud moment

TWITCH_GQL = "https://gql.twitch.tv/gql"
TWITCH_CLIENT = "kd1unb4b3q4t58fwlpcbzcbnm76a8fp"   # public client id used by chat downloaders
TWITCH_COMMENTS_HASH = "b70a3591ff0f4e0313d126c6a1502d79a1c02baebb288227c582044aa76adf6a"

Log = Callable[[str], None]


# ----------------------------------------------------------------- sources
def youtube_heatmap(url: str, timeout: int = 90) -> list[list[float]]:
    """[[start, end, heat 0..1], ...] from YouTube's most-replayed graph, [] if none."""
    if not re.search(r"(youtube\.com|youtu\.be)/", url or ""):
        return []
    r = subprocess.run([sys.executable, "-m", "yt_dlp", "-J", "--skip-download", "--no-playlist",
                        "--no-warnings", url], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=timeout)
    if r.returncode != 0:
        return []
    return parse_heatmap(json.loads(r.stdout or "{}"))


def parse_heatmap(info: dict) -> list[list[float]]:
    out = []
    for h in info.get("heatmap") or []:
        try:
            out.append([float(h["start_time"]), float(h["end_time"]), float(h["value"])])
        except (KeyError, TypeError, ValueError):
            continue
    top = max((v for _s, _e, v in out), default=0)
    return [[s, e, round(v / top, 3)] for s, e, v in out] if top > 0 else []


def twitch_video_id(url: str) -> str | None:
    m = re.search(r"twitch\.tv/(?:[^/]+/)?videos?/(\d+)", url or "")
    return m.group(1) if m else None


def twitch_chat(url: str, duration: float, cancel: Callable[[], bool] = lambda: False,
                timeout: int = 20, max_pages: int = 4000) -> list[float]:
    """Seconds into the VOD of every chat message, [] if Twitch refuses."""
    vid = twitch_video_id(url)
    if not vid:
        return []
    times: list[float] = []
    cursor = None
    for _ in range(max_pages):
        if cancel():
            break
        variables: dict = {"videoID": vid}
        if cursor:
            variables["cursor"] = cursor
        else:
            variables["contentOffsetSeconds"] = 0
        body = json.dumps([{"operationName": "VideoCommentsByOffsetOrCursor", "variables": variables,
                            "extensions": {"persistedQuery": {"version": 1,
                                                              "sha256Hash": TWITCH_COMMENTS_HASH}}}]).encode()
        req = urllib.request.Request(TWITCH_GQL, data=body, method="POST",
                                     headers={"Client-Id": TWITCH_CLIENT, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = json.loads(r.read().decode())
        except Exception:
            break
        comments = (((data[0] if isinstance(data, list) and data else {}).get("data") or {})
                    .get("video") or {}).get("comments") or {}
        edges = comments.get("edges") or []
        for e in edges:
            off = (e.get("node") or {}).get("contentOffsetSeconds")
            if isinstance(off, (int, float)):
                times.append(float(off))
        if not edges or not (comments.get("pageInfo") or {}).get("hasNextPage"):
            break
        cursor = edges[-1].get("cursor")
        if not cursor:
            break
    return times


def chat_bins(times: list[float], duration: float) -> list[int]:
    n = max(1, int(duration // CHAT_BIN) + 1)
    counts = np.zeros(n, dtype=int)
    for t in times:
        if 0 <= t < n * CHAT_BIN:
            counts[int(t // CHAT_BIN)] += 1
    return counts.tolist()


def loudness_track(src: Path, cancel: Callable[[], bool] = lambda: False) -> list[float]:
    """Loudness (dB) per second of the whole file, streamed so 8 h videos fit in memory."""
    sr = 8000
    step = int(sr * LOUD_HOP) * 2  # bytes of s16 mono per hop
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-i", str(src), "-vn", "-ac", "1", "-ar", str(sr),
                          "-f", "s16le", "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    out: list[float] = []
    buf = b""
    try:
        assert p.stdout is not None
        while True:
            if cancel():
                break
            chunk = p.stdout.read(step * 30)
            if not chunk:
                break
            buf += chunk
            usable = len(buf) // step * step
            if usable:
                x = np.frombuffer(buf[:usable], dtype=np.int16).astype(np.float32) / 32768.0
                x = x.reshape(-1, step // 2)
                out += (20 * np.log10(np.sqrt((x ** 2).mean(axis=1)) + 1e-5)).round(1).tolist()
                buf = buf[usable:]
    finally:
        if p.poll() is None:
            p.kill()
        p.wait()
    return out


def collect(workdir: Path, src: Path | None, source_url: str, duration: float,
            log: Log = lambda m: None, cancel: Callable[[], bool] = lambda: False) -> dict:
    """All signals for one video, cached in signals.json."""
    path = workdir / "signals.json"
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass
    sig: dict = {"heat": [], "chat": [], "loud": [], "sources": []}
    try:
        log("reading YouTube's most replayed parts")
        sig["heat"] = youtube_heatmap(source_url)
    except Exception:
        pass
    try:
        if twitch_video_id(source_url):
            log("reading the Twitch chat replay")
            times = twitch_chat(source_url, duration, cancel)
            if times:
                sig["chat"] = chat_bins(times, duration)
    except Exception:
        pass
    try:
        if src is not None and src.exists():
            log("measuring loud moments in the audio")
            sig["loud"] = loudness_track(src, cancel)
    except Exception:
        pass
    sig["sources"] = [k for k in ("heat", "chat", "loud") if sig[k]]
    if not cancel():
        try:
            path.write_text(json.dumps(sig), encoding="utf-8")
        except OSError:
            pass
    return sig


# ----------------------------------------------------------------- reading them
def _local_baseline(v: np.ndarray, k: int) -> np.ndarray:
    """Rolling median (k values wide), the "normal" level around each point."""
    if len(v) == 0:
        return v
    k = max(3, min(k | 1, len(v) | 1))
    pad = k // 2
    p = np.pad(v, pad, mode="edge")
    win = np.lib.stride_tricks.sliding_window_view(p, k)
    return np.median(win, axis=1)[: len(v)]


class Signals:
    """Per-second hotness from the raw signals, for tagging transcript lines and scoring."""

    def __init__(self, sig: dict | None, duration: float):
        sig = sig or {}
        n = max(1, int(duration) + 1)
        self.n = n
        self.heat = np.zeros(n, dtype=np.float32)
        for s, e, v in sig.get("heat") or []:
            self.heat[max(0, int(s)): max(0, min(n, int(np.ceil(e))))] = v
        self.chat = np.zeros(n, dtype=np.float32)  # chat rate / local normal
        bins = np.asarray(sig.get("chat") or [], dtype=np.float32)
        if bins.sum() >= 50:
            base = np.maximum(_local_baseline(bins, int(600 / CHAT_BIN)), max(1.0, float(np.mean(bins)) * 0.5))
            ratio = bins / base
            for i, r in enumerate(ratio):
                self.chat[int(i * CHAT_BIN): min(n, int((i + 1) * CHAT_BIN))] = r
        self.loud = np.zeros(n, dtype=np.float32)  # dB above local normal
        db = np.asarray(sig.get("loud") or [], dtype=np.float32)
        if len(db) > 10:
            spoken = db > -50
            base = _local_baseline(np.where(spoken, db, np.median(db[spoken]) if spoken.any() else db), 61)
            above = np.clip(db - base, 0, None)
            self.loud[: min(n, len(above))] = above[: n]
        self.has = {"replay": bool(self.heat.any()), "chat": bool(self.chat.any()), "loud": bool(self.loud.any())}

    def any(self) -> bool:
        return any(self.has.values())

    def window(self, s: float, e: float) -> dict:
        """Peak of each signal in [s, e], scaled 0..1 (1 = clearly hot)."""
        a, b = max(0, int(s)), max(int(s) + 1, min(self.n, int(np.ceil(e))))
        out = {}
        if self.has["replay"]:
            out["replay"] = round(float(self.heat[a:b].max(initial=0)), 2)
        if self.has["chat"]:
            out["chat"] = round(min(1.0, float(self.chat[a:b].max(initial=0)) / (CHAT_HOT * 1.6)), 2)
        if self.has["loud"]:
            out["loud"] = round(min(1.0, float(self.loud[a:b].max(initial=0)) / (LOUD_HOT * 1.6)), 2)
        return out

    def strength(self, s: float, e: float) -> float:
        w = self.window(s, e)
        return max(w.values()) if w else 0.0

    def tag(self, s: float, e: float) -> str:
        """Short marker for one transcript line, '' when nothing stands out."""
        a, b = max(0, int(s)), max(int(s) + 1, min(self.n, int(np.ceil(e))))
        bits = []
        if self.has["replay"]:
            h = float(self.heat[a:b].max(initial=0))
            if h >= HEAT_HOT:
                bits.append(f"replayed {int(h * 100)}%")
        if self.has["chat"]:
            c = float(self.chat[a:b].max(initial=0))
            if c >= CHAT_HOT:
                bits.append(f"chat x{c:.0f}")
        if self.has["loud"] and float(self.loud[a:b].max(initial=0)) >= LOUD_HOT:
            bits.append("loud")
        return f"  <<{' | '.join(bits)}>>" if bits else ""

    def hotspots(self, s: float, e: float, top: int = 8) -> list[tuple[float, str]]:
        """The hottest moments in [s, e] at least 30 s apart, as (second, why)."""
        a, b = max(0, int(s)), min(self.n, int(np.ceil(e)))
        if b <= a or not self.any():
            return []
        score = np.zeros(b - a, dtype=np.float32)
        if self.has["replay"]:
            score = np.maximum(score, np.where(self.heat[a:b] >= HEAT_HOT, self.heat[a:b], 0))
        if self.has["chat"]:
            score = np.maximum(score, np.where(self.chat[a:b] >= CHAT_HOT, np.minimum(1, self.chat[a:b] / 6), 0))
        if self.has["loud"]:
            score = np.maximum(score, np.where(self.loud[a:b] >= LOUD_HOT,
                                               np.minimum(1, self.loud[a:b] / 18) * 0.8, 0))
        out: list[tuple[float, str]] = []
        for i in np.argsort(-score, kind="stable"):
            if score[i] <= 0 or len(out) >= top:
                break
            t = float(a + i)
            if all(abs(t - o) >= 30 for o, _ in out):
                out.append((t, self.tag(t, t + 1).strip(" <>")))
        return sorted(out)


def tagged_lines(segs: list[dict], sig: Signals | None, s: float = 0, e: float = 1e12) -> str:
    """Transcript lines in [s, e] with hot markers at the end of the lines where they happen."""
    rows = []
    for g in segs:
        if g["e"] < s or g["s"] > e:
            continue
        rows.append(f"[{g['s']:.1f}-{g['e']:.1f}] {g['text']}" + (sig.tag(g["s"], g["e"]) if sig else ""))
    return "\n".join(rows)
