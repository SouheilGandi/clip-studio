"""Downloading a video from any site yt-dlp supports, with progress and cancel."""
from __future__ import annotations

import queue
import re
import subprocess
import sys
import threading
from pathlib import Path
from typing import Callable, Optional

from .proc import Cancelled, Progress, _noop, _track, _untrack, kill_tree, own_group


def download(url: str, dest_dir: Path, progress: Progress = _noop,
             cancel: Callable[[], bool] = lambda: False, info: Optional[dict] = None,
             max_height: int = 2160) -> Path:
    """Download with yt-dlp. `info`, if given, receives {"channel": ...} (used to remember
    each streamer's webcam position). Takes the sharpest version up to `max_height`, since
    a 9:16 crop of a 1080p video has to be stretched almost 2x."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "-m", "yt_dlp",
           "-f", "bv*+ba/b", "-S", f"res:{int(max_height)},fps,vcodec:h264,acodec:m4a",
           "--merge-output-format", "mp4", "--newline", "--no-playlist",
           "-o", str(dest_dir / "%(title).60s.%(ext)s"),
           "--print", "after_move:CHANNEL=%(channel,uploader,uploader_id)s",
           "--print", "after_move:filepath", url]
    p = _track(subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                encoding="utf-8", errors="replace", **own_group()))
    try:
        return _follow_download(p, progress, cancel, info)
    finally:
        _untrack(p)


def _follow_download(p: subprocess.Popen, progress: Progress, cancel: Callable[[], bool],
                     info: Optional[dict]) -> Path:
    path, tail = None, []
    assert p.stdout is not None
    # read the output in a thread, so Cancel works at once even while yt-dlp prints nothing
    # (looking up formats, merging, a stalled connection)
    lines: "queue.Queue[str | None]" = queue.Queue()

    def pump() -> None:
        for ln in p.stdout:  # type: ignore[union-attr]
            lines.put(ln)
        lines.put(None)
    threading.Thread(target=pump, daemon=True).start()
    while True:
        if cancel():
            kill_tree(p)
            raise Cancelled()
        try:
            line = lines.get(timeout=0.5)
        except queue.Empty:
            continue
        if line is None:
            break
        line = line.strip()
        tail = (tail + [line])[-15:]
        m = re.search(r"\[download\]\s+([\d.]+)%", line)
        if line.startswith("CHANNEL="):
            if info is not None and line[8:] not in ("", "NA"):
                info["channel"] = line[8:][:120]
        elif m:
            progress(float(m.group(1)) / 100, "downloading")
        elif line and not line.startswith("[") and Path(line).suffix:
            path = Path(line)
    if p.wait() != 0 or not path or not path.exists():
        raise RuntimeError("download failed: " + " | ".join(tail[-4:]))
    return path
