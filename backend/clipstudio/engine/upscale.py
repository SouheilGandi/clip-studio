"""Optional AI upscale of small sources with Real-ESRGAN (ncnn/Vulkan, downloaded once)."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable, Optional

from .. import reframe
from .layout import _clamp, _even
from .proc import Cancelled, _run, probe_fps


UPSCALER_RELEASE = "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/"


UPSCALER_ZIP = "realesrgan-ncnn-vulkan-20220424-" + ("windows.zip" if os.name == "nt" else "ubuntu.zip")


UPSCALE_MAX_H = 1100  # only sources smaller than this get upscaled


def upscaler_exe(folder: Path, download_ok: bool = True) -> Optional[Path]:
    """The Real-ESRGAN (ncnn/Vulkan, free) program, downloaded once into `folder` (~45 MB)."""
    name = "realesrgan-ncnn-vulkan" + (".exe" if os.name == "nt" else "")
    found = next(folder.rglob(name), None) if folder.exists() else None
    if found or not download_ok:
        return found
    import urllib.request
    import zipfile
    folder.mkdir(parents=True, exist_ok=True)
    z = folder / UPSCALER_ZIP
    urllib.request.urlretrieve(UPSCALER_RELEASE + UPSCALER_ZIP, z)
    with zipfile.ZipFile(z) as zf:
        zf.extractall(folder)
    z.unlink(missing_ok=True)
    found = next(folder.rglob(name), None)
    if found and os.name != "nt":
        found.chmod(0o755)
    return found


def upscale_video(video: Path, folder: Path, cancel: Callable[[], bool] = lambda: False) -> bool:
    """Double the resolution of `video` in place with Real-ESRGAN on the GPU (slow: a minute or
    more per clip). Only for small sources. Returns False, leaving the video as it was, when
    it doesn't apply or fails (no Vulkan GPU, download blocked...)."""
    _w, h = reframe.probe_size(video)
    if h >= UPSCALE_MAX_H:
        return False
    work = video.parent / f"{video.stem}_up"
    try:
        exe = upscaler_exe(folder)
        if not exe:
            return False
        src_dir, dst_dir = work / "in", work / "out"
        src_dir.mkdir(parents=True, exist_ok=True)
        dst_dir.mkdir(parents=True, exist_ok=True)
        fps = probe_fps(video) or 30.0
        _run(["ffmpeg", "-y", "-loglevel", "error", "-i", video, "-qscale:v", "2", src_dir / "%08d.jpg"], cancel)
        _run([exe, "-i", src_dir, "-o", dst_dir, "-n", "realesr-animevideov3", "-s", "2", "-f", "jpg"], cancel,
             cwd=exe.parent, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        up = video.parent / f"{video.stem}_upscaled.mp4"
        _run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", f"{fps:.3f}", "-i", dst_dir / "%08d.jpg",
              "-i", video, "-map", "0:v", "-map", "1:a?", "-c:v", "libx264", "-preset", "veryfast", "-crf", "12",
              "-pix_fmt", "yuv420p", "-c:a", "copy", "-shortest", up], cancel)
        up.replace(video)
        return True
    except Cancelled:
        raise
    except Exception as e:  # never lose the clip over the optional upscale
        print(f"upscale skipped: {e}", file=sys.stderr)
        return False
    finally:
        shutil.rmtree(work, ignore_errors=True)


def upscale_frame(src: Path, t: float, win: list[float], folder: Path, out_dir: Path) -> tuple[Path, Path]:
    """Before / after picture of AI upscale for one moment: the window (x, y, w, h fractions)
    of the source frame at t, as it is and through Real-ESRGAN x2. Raises with the reason
    when the upscaler can't run, so the app can say why."""
    out_dir.mkdir(parents=True, exist_ok=True)
    W, H = reframe.probe_size(src)
    x, y = int(_clamp(win[0], 0, 1) * W), int(_clamp(win[1], 0, 1) * H)
    w, h = _even(min(W - x, win[2] * W)), _even(min(H - y, win[3] * H))
    before, after = out_dir / "before.png", out_dir / "after.png"
    after.unlink(missing_ok=True)
    _run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{max(0.0, t):.2f}", "-i", src, "-frames:v", "1",
          "-vf", f"crop={w}:{h}:{x}:{y}", before])
    try:
        exe = upscaler_exe(folder)
    except Exception as e:
        raise RuntimeError(f"could not download Real-ESRGAN: {e}")
    if not exe:
        raise RuntimeError("Real-ESRGAN was not found after download")
    r = subprocess.run([str(exe), "-i", str(before), "-o", str(after), "-n", "realesr-animevideov3", "-s", "2"],
                       cwd=exe.parent, capture_output=True, text=True, errors="replace", timeout=120)
    if r.returncode != 0 or not after.exists():
        tail = " ".join((r.stderr or r.stdout or "").strip().splitlines()[-3:])
        raise RuntimeError(f"Real-ESRGAN could not run on this PC ({tail or 'exit ' + str(r.returncode)})")
    return before, after
