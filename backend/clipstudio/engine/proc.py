"""Running the tools (ffmpeg, ffprobe, yt-dlp...) with cancel and quit-time cleanup, probes and small helpers."""
from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import threading
from pathlib import Path
from typing import Callable

from .. import reframe


OUT_W, OUT_H = 1080, 1920


Progress = Callable[[float, str], None]  # (fraction 0..1, message)


Cancelled = reframe.Cancelled  # raised when the user cancels a job mid-step


def _noop(_f: float, _m: str) -> None:
    pass


def have(binary: str) -> bool:
    return shutil.which(binary) is not None


def slug(text: str, n: int = 40) -> str:
    s = re.sub(r"[^\w\- ]+", "", text, flags=re.UNICODE).strip().replace(" ", "_")
    return s[:n] or "video"


_live: set = set()  # tools running right now (yt-dlp, ffmpeg...), stopped when the app quits


_live_lock = threading.Lock()


def _track(p: subprocess.Popen) -> subprocess.Popen:
    with _live_lock:
        _live.add(p)
    return p


def _untrack(p: subprocess.Popen) -> None:
    with _live_lock:
        _live.discard(p)


def kill_all() -> None:
    """Stop every tool still running (called before the backend exits, so downloads don't
    keep going in the background after the app is closed)."""
    with _live_lock:
        procs = list(_live)
    for p in procs:
        try:
            kill_tree(p)
        except OSError:
            pass


def own_group() -> dict:
    """Popen arguments that give a tool its own process group on Linux/macOS, so kill_tree can
    stop its children too (yt-dlp's ffmpeg). Windows uses taskkill /T instead."""
    return {} if os.name == "nt" else {"start_new_session": True}


def kill_tree(p: subprocess.Popen) -> None:
    """Stop a process and everything it started (yt-dlp runs ffmpeg for long downloads)."""
    if p.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True)
    else:
        try:  # tools started with own_group() lead their process group: stop the whole group
            if os.getpgid(p.pid) == p.pid:
                os.killpg(p.pid, signal.SIGKILL)
            else:
                p.kill()
        except (ProcessLookupError, PermissionError):
            p.kill()
    try:
        p.wait(timeout=10)
    except subprocess.TimeoutExpired:
        p.kill()


def _run(cmd, cancel: Callable[[], bool] = lambda: False, **kw) -> None:
    """Run a command, killing it if the job gets cancelled."""
    p = _track(subprocess.Popen([str(c) for c in cmd], **kw))
    try:
        while True:
            try:
                rc = p.wait(timeout=0.5)
                break
            except subprocess.TimeoutExpired:
                if cancel():
                    kill_tree(p)
                    raise Cancelled()
    finally:
        _untrack(p)
    if rc != 0:
        raise RuntimeError(f"{Path(str(cmd[0])).name} failed (exit {rc})")


def probe_fps(path) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                        "stream=r_frame_rate", "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True).stdout.strip()
    return parse_rate(r)


def parse_rate(r: str) -> float:
    """ffprobe frame rate ("30000/1001", "25", "0/0", "") -> fps; 0.0 when unknown, so callers'
    `or 30.0` fallbacks apply."""
    n, d = (r.strip().split("/") + ["1"])[:2]
    try:
        n_f, d_f = float(n), float(d or 1)
    except ValueError:
        return 0.0
    return n_f / d_f if d_f else 0.0


def probe_duration(path) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                        "-of", "csv=p=0", str(path)], capture_output=True, text=True).stdout.strip()
    try:
        return float(r)
    except ValueError:
        return 0.0


def has_audio(path: Path) -> bool:
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
                        "-of", "csv=p=0", str(path)], capture_output=True, text=True)
    return bool(r.stdout.strip())
