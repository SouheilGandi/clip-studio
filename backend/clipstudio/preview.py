"""Light preview copies for the clip editor.

The editor used to play the original download (often 4K, sometimes hours long) and draw it on a
canvas 60 times a second, which made the screen lag and the sound drift. It now plays a small
720p copy of just the clip's range plus some padding, with a keyframe every half second so
seeking is instant. The export still uses the original."""
from __future__ import annotations

import math
import re
import subprocess
import threading
from pathlib import Path

from . import engine

PAD_S = 20.0        # seconds kept before and after the clip, so small trims need no new copy
STEP_S = 10.0       # range edges are rounded to this, so nearby clips share copies
MAX_H = 720
KEEP = 12           # copies kept per project (oldest go first)
NAME = re.compile(r"^\d+_\d+\.mp4$")

_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def _lock(key: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(key, threading.Lock())


def span(start: float, end: float, duration: float | None) -> tuple[int, int]:
    a = max(0, int(math.floor((start - PAD_S) / STEP_S) * STEP_S))
    b = int(math.ceil((end + PAD_S) / STEP_S) * STEP_S)
    if duration:
        b = min(b, int(math.ceil(duration)))
    return a, max(b, a + 1)


def _cmd(src: Path, a: int, b: int, out: Path, gpu: bool) -> list[str]:
    enc = (["-c:v", "h264_nvenc", "-preset", "p1", "-rc", "vbr", "-cq", "27", "-b:v", "0"] if gpu
           else ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "25", "-tune", "fastdecode"])
    return ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            *(["-hwaccel", "auto"] if gpu else []),
            "-ss", str(a), "-i", str(src), "-t", str(b - a),
            "-map", "0:v:0", "-map", "0:a:0?",
            "-vf", f"scale=-2:'min({MAX_H},ih)'", *enc, "-g", "15", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k", "-ac", "2", "-movflags", "+faststart", str(out)]


def make(workdir: Path, src: Path, start: float, end: float, duration: float | None) -> tuple[Path, int, int]:
    """The preview copy covering [start, end] (made once, then reused). Returns (file, from, to)."""
    a, b = span(start, end, duration)
    folder = workdir / "preview"
    folder.mkdir(exist_ok=True)
    out = folder / f"{a}_{b}.mp4"
    with _lock(str(out)):
        if out.exists() and out.stat().st_size > 0:
            return out, a, b
        # a copy that already covers the range does as well
        for f in folder.glob("*.mp4"):
            if NAME.match(f.name):
                fa, fb = (int(x) for x in f.stem.split("_"))
                if fa <= max(0, start - 2) and fb >= min(end + 2, duration or end + 2) and f.stat().st_size > 0:
                    return f, fa, fb
        tmp = folder / f"{a}_{b}.part.mp4"
        err = ""
        for gpu in ([True, False] if engine.nvenc_available() else [False]):
            r = subprocess.run(_cmd(src, a, b, tmp, gpu), capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=600)
            if r.returncode == 0 and tmp.exists() and tmp.stat().st_size > 0:
                tmp.replace(out)
                _trim(folder)
                return out, a, b
            err = (r.stderr or "").strip()[-300:]
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"could not make the preview copy: {err}")


def _trim(folder: Path) -> None:
    files = sorted((f for f in folder.glob("*.mp4") if NAME.match(f.name)), key=lambda f: f.stat().st_mtime)
    for f in files[:-KEEP]:
        try:
            f.unlink(missing_ok=True)
        except OSError:  # Windows: still open in the editor, removed on a later trim
            pass
