"""Speech to text with faster-whisper (GPU when available), word timestamps included."""
from __future__ import annotations

import glob
import os
import site
from pathlib import Path
from typing import Callable, Optional

from .proc import Cancelled, Progress, _noop


def _add_nvidia_dlls() -> None:
    """Windows: make pip-installed CUDA libs (nvidia-cublas-cu12, nvidia-cudnn-cu12) findable."""
    if os.name != "nt":
        return
    roots = site.getsitepackages() + [site.getusersitepackages()]
    for root in roots:
        for b in glob.glob(os.path.join(root, "nvidia", "*", "bin")):
            try:
                os.add_dll_directory(b)
            except OSError:
                pass
            os.environ["PATH"] = b + os.pathsep + os.environ.get("PATH", "")


def _transcribe_on(device, video, model_size, language, progress, cancel):
    from faster_whisper import WhisperModel
    compute = "float16" if device == "cuda" else "int8"
    model = WhisperModel(model_size, device=device, compute_type=compute)
    segments, info = model.transcribe(str(video), word_timestamps=True,
                                      language=language, vad_filter=True)
    out = []
    for seg in segments:
        if cancel():
            raise Cancelled()
        words = [{"w": w.word.strip(), "s": round(w.start, 2), "e": round(w.end, 2)}
                 for w in (seg.words or []) if w.word.strip()]
        out.append({"s": round(seg.start, 2), "e": round(seg.end, 2),
                    "text": seg.text.strip(), "words": words})
        progress(min(seg.end / max(info.duration, 1), 1.0), f"transcribing on {device}")
    return out, info.duration, info.language, device


def transcribe(video: Path, model_size: str = "small", language: Optional[str] = None,
               device: str = "auto", progress: Progress = _noop,
               cancel: Callable[[], bool] = lambda: False):
    """Returns (segments, duration_seconds, language, device_used)."""
    progress(0, f"loading whisper '{model_size}'")
    if device in ("auto", "cuda"):
        _add_nvidia_dlls()
        try:
            import ctranslate2
            if ctranslate2.get_cuda_device_count() > 0:
                return _transcribe_on("cuda", video, model_size, language, progress, cancel)
        except Cancelled:
            raise
        except Exception:
            if device == "cuda":
                raise
    return _transcribe_on("cpu", video, model_size, language, progress, cancel)


def transcript_lines(segs) -> str:
    return "\n".join(f"[{s['s']:.1f}-{s['e']:.1f}] {s['text']}" for s in segs)
