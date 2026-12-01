"""Media engine: download, transcribe, caption and render 9:16 clips.

Ported from the v1 clipper.py (clipping-workflow). Same behaviour, but as plain
functions with progress callbacks and cancel checks so the job queue can drive them.
"""
from __future__ import annotations

import glob
import json
import os
import re
import shutil
import site
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

OUT_W, OUT_H = 1080, 1920

Progress = Callable[[float, str], None]  # (fraction 0..1, message)


class Cancelled(Exception):
    """Raised when the user cancels a job mid-step."""


def _noop(_f: float, _m: str) -> None:
    pass


# ----------------------------------------------------------------- helpers
def have(binary: str) -> bool:
    return shutil.which(binary) is not None


def slug(text: str, n: int = 40) -> str:
    s = re.sub(r"[^\w\- ]+", "", text, flags=re.UNICODE).strip().replace(" ", "_")
    return s[:n] or "video"


def to_sec(v) -> float:
    """Accept 83.5, "83.5", "1:23.5", "01:01:23"."""
    if isinstance(v, (int, float)):
        return float(v)
    sec = 0.0
    for p in str(v).strip().split(":"):
        sec = sec * 60 + float(p)
    return sec


def fmt_ts(sec: float) -> str:
    m, s = divmod(sec, 60)
    return f"{int(m):02d}:{s:04.1f}"


def _run(cmd, cancel: Callable[[], bool] = lambda: False, **kw) -> None:
    """Run a command, killing it if the job gets cancelled."""
    p = subprocess.Popen([str(c) for c in cmd], **kw)
    while True:
        try:
            rc = p.wait(timeout=0.5)
            break
        except subprocess.TimeoutExpired:
            if cancel():
                p.kill()
                p.wait()
                raise Cancelled()
    if rc != 0:
        raise RuntimeError(f"{Path(str(cmd[0])).name} failed (exit {rc})")


# ----------------------------------------------------------------- DOWNLOAD
def download(url: str, dest_dir: Path, progress: Progress = _noop,
             cancel: Callable[[], bool] = lambda: False) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "-m", "yt_dlp",
           "-f", "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/b[height<=1080]/b",
           "--merge-output-format", "mp4", "--newline", "--no-playlist",
           "-o", str(dest_dir / "%(title).60s.%(ext)s"),
           "--print", "after_move:filepath", url]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                         encoding="utf-8", errors="replace")
    path, tail = None, []
    assert p.stdout is not None
    for line in p.stdout:
        if cancel():
            p.kill()
            raise Cancelled()
        line = line.strip()
        tail = (tail + [line])[-15:]
        m = re.search(r"\[download\]\s+([\d.]+)%", line)
        if m:
            progress(float(m.group(1)) / 100, "downloading")
        elif line and not line.startswith("[") and Path(line).suffix:
            path = Path(line)
    if p.wait() != 0 or not path or not path.exists():
        raise RuntimeError("download failed: " + " | ".join(tail[-4:]))
    return path


# ----------------------------------------------------------------- TRANSCRIBE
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


# ----------------------------------------------------------------- CAPTIONS (.ass)
def ass_header(font: str, size: int) -> str:
    return f"""[Script Info]
ScriptType: v4.00+
PlayResX: {OUT_W}
PlayResY: {OUT_H}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{font},{size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,1,0,0,0,100,100,0,0,1,7,3,2,60,60,560,1
Style: Hook,{font},{int(size*0.8)},&H00000000,&H00000000,&H00FFFFFF,&H00FFFFFF,1,0,0,0,100,100,0,0,3,18,0,8,80,80,260,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def ass_t(sec: float) -> str:
    sec = max(0.0, sec)
    h, r = divmod(sec, 3600)
    m, s = divmod(r, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def ass_escape(t: str) -> str:
    return t.replace("\\", "").replace("{", "(").replace("}", ")")


def build_captions(segs, start, end, title, path, font, size, words_per_line, highlight) -> None:
    words = [w for s in segs for w in s["words"] if w["e"] > start and w["s"] < end]
    chunks, cur = [], []
    for i, w in enumerate(words):
        cur.append(w)
        gap = (words[i + 1]["s"] - w["e"]) if i + 1 < len(words) else 9
        if len(cur) >= words_per_line or re.search(r"[.?!,;:]$", w["w"]) or gap > 0.6:
            chunks.append(cur)
            cur = []
    if cur:
        chunks.append(cur)
    hl = "&H0000E5FF&"  # yellow-ish (BGR)
    ev = []
    for c in chunks:
        for j, w in enumerate(c):
            s = w["s"] - start
            e = (c[j + 1]["s"] if j + 1 < len(c) else w["e"] + 0.15) - start
            parts = []
            for k, x in enumerate(c):
                t = ass_escape(x["w"].upper())
                parts.append(f"{{\\c{hl}}}{t}{{\\c&HFFFFFF&}}" if (k == j and highlight) else t)
            ev.append(f"Dialogue: 0,{ass_t(s)},{ass_t(min(e, end - start))},Cap,,0,0,0,,{' '.join(parts)}")
    if title:
        ev.append(f"Dialogue: 1,{ass_t(0)},{ass_t(3.5)},Hook,,0,0,0,,{ass_escape(title)}")
    Path(path).write_text(ass_header(font, size) + "\n".join(ev) + "\n", encoding="utf-8")


# ----------------------------------------------------------------- FACE-FOLLOW CROP
def face_track_frames(clip_path, out_w, out_h):
    """Yield 9:16 cropped frames that follow the biggest face, smoothed."""
    import cv2
    cap = cv2.VideoCapture(str(clip_path))
    W = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    H = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    crop_w = min(W, int(H * 9 / 16)) // 2 * 2
    casc = None
    if hasattr(cv2, "CascadeClassifier"):
        casc = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    scale = 360 / H
    cx = W / 2
    target = W / 2
    i = 0
    found = False
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        if casc is not None and i % 5 == 0:
            small = cv2.resize(frame, (int(W * scale), 360))
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
            faces = casc.detectMultiScale(gray, 1.1, 5, minSize=(24, 24))
            if len(faces):
                x, y, w, h = max(faces, key=lambda f: f[2] * f[3])
                fx = (x + w / 2) / scale
                if not found:
                    cx = target = fx
                    found = True
                elif abs(fx - target) > crop_w * 0.12:
                    target = fx
        cx += (target - cx) * 0.08
        left = int(min(max(cx - crop_w / 2, 0), W - crop_w))
        crop = frame[:, left:left + crop_w]
        yield cv2.resize(crop, (out_w, out_h), interpolation=cv2.INTER_LINEAR)
        i += 1
    cap.release()


def probe_fps(path) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                        "stream=r_frame_rate", "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True).stdout.strip()
    n, d = (r.split("/") + ["1"])[:2]
    return float(n) / float(d or 1)


def probe_duration(path) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                        "-of", "csv=p=0", str(path)], capture_output=True, text=True).stdout.strip()
    try:
        return float(r)
    except ValueError:
        return 0.0


# ----------------------------------------------------------------- RENDER
@dataclass
class RenderOptions:
    mode: str = "face"            # face | blur | center
    font: str = "Arial Black" if os.name == "nt" else "DejaVu Sans"
    font_size: int = 86
    words: int = 3                # max words per caption line
    pad: float = 0.15             # seconds added before/after each pick
    preset: str = "medium"        # x264 speed
    title: bool = True            # hook text box at the top
    captions: bool = True
    highlight: bool = True        # highlight the spoken word
    logo: str = ""                # image file shown on top of the clip ("" = none)
    logo_pos: str = "tr"          # tl | tr | bl | br
    logo_scale: float = 0.12      # logo width as a fraction of the frame width
    logo_opacity: float = 1.0

    @classmethod
    def from_dict(cls, d: Optional[dict]) -> "RenderOptions":
        d = d or {}
        known = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        return cls(**known)


LOGO_MARGIN = 48


def logo_filter(base: str, logo_input: int, opts: RenderOptions) -> str:
    """filter_complex part that puts the logo (input #logo_input) over stream [base] -> [v]."""
    w = max(16, int(OUT_W * opts.logo_scale)) // 2 * 2
    m = LOGO_MARGIN
    x = f"{m}" if opts.logo_pos in ("tl", "bl") else f"W-w-{m}"
    # bottom logos sit above the caption zone's lower margin, top logos above the hook title
    y = f"{m}" if opts.logo_pos in ("tl", "tr") else f"H-h-{m + 120}"
    alpha = f",colorchannelmixer=aa={opts.logo_opacity:.2f}" if opts.logo_opacity < 0.999 else ""
    return (f"[{logo_input}:v]scale={w}:-1,format=rgba{alpha}[lg];"
            f"[{base}][lg]overlay=x={x}:y={y}:format=auto[v]")


def render_clip(src: Path, segs, start: float, end: float, title: str, out_path: Path,
                opts: RenderOptions, cancel: Callable[[], bool] = lambda: False) -> Path:
    """Cut [start, end] from src into a 1080x1920 captioned clip at out_path."""
    out = out_path.parent
    out.mkdir(parents=True, exist_ok=True)
    s = max(0.0, start - opts.pad)
    e = end + opts.pad
    dur = e - s
    stem = out_path.stem
    tmp = out / f"_{stem}_cut.mp4"
    ass_name = f"_{stem}.ass"
    enc = ["-c:v", "libx264", "-preset", opts.preset, "-crf", "20", "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart"]
    try:
        _run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{s:.2f}", "-i", src, "-t", f"{dur:.2f}",
              "-c:v", "libx264", "-preset", "ultrafast", "-crf", "16", "-c:a", "aac", tmp], cancel)
        build_captions(segs, s, e, title if opts.title else "", out / ass_name,
                       opts.font, opts.font_size, opts.words, opts.highlight)
        subs = f"ass={ass_name}" if opts.captions else "null"
        final = out_path.name
        logo = Path(opts.logo) if opts.logo else None
        if logo and not logo.exists():
            logo = None
        if opts.mode == "face":
            fps = probe_fps(tmp)
            if logo:
                video = ["-filter_complex", f"[0:v]{subs}[s];" + logo_filter("s", 2, opts), "-map", "[v]"]
                extra = ["-i", str(logo)]
            else:
                video, extra = ["-map", "0:v", "-vf", subs], []
            ff = subprocess.Popen(
                ["ffmpeg", "-y", "-loglevel", "error",
                 "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{OUT_W}x{OUT_H}", "-r", f"{fps:.3f}", "-i", "-",
                 "-i", tmp.name, *extra, *video, "-map", "1:a?", "-shortest", *enc, final],
                stdin=subprocess.PIPE, cwd=out)
            assert ff.stdin is not None
            try:
                for fr in face_track_frames(tmp, OUT_W, OUT_H):
                    if cancel():
                        ff.kill()
                        raise Cancelled()
                    ff.stdin.write(fr.tobytes())
            finally:
                try:
                    ff.stdin.close()
                except OSError:
                    pass
            if ff.wait() != 0:
                raise RuntimeError("ffmpeg failed")
        else:
            if opts.mode == "blur":
                vf = (f"[0:v]scale={OUT_W}:{OUT_H}:force_original_aspect_ratio=increase,crop={OUT_W}:{OUT_H},"
                      f"boxblur=25:2,eq=brightness=-0.08[bg];[0:v]scale={OUT_W}:-2[fg];"
                      f"[bg][fg]overlay=(W-w)/2:(H-h)/2,{subs}[s]")
            else:
                vf = f"[0:v]crop=ih*9/16:ih,scale={OUT_W}:{OUT_H},{subs}[s]"
            vf += (";" + logo_filter("s", 1, opts)) if logo else ";[s]null[v]"
            extra = ["-i", str(logo)] if logo else []
            _run(["ffmpeg", "-y", "-loglevel", "error", "-i", tmp.name, *extra, "-filter_complex", vf,
                  "-map", "[v]", "-map", "0:a?", *enc, final], cancel, cwd=out)
    finally:
        tmp.unlink(missing_ok=True)
        (out / ass_name).unlink(missing_ok=True)
    return out_path


def parse_picks(raw: str):
    """Extract the JSON array of picks from an AI answer, tolerating text around it."""
    start, end = raw.find("["), raw.rfind("]")
    if start < 0 or end <= start:
        raise ValueError("no JSON array found in the AI answer")
    picks = json.loads(raw[start:end + 1])
    clean = []
    for p in picks:
        try:
            s, e = to_sec(p["start"]), to_sec(p["end"])
        except (KeyError, ValueError, TypeError):
            continue
        if e > s:
            try:
                score = max(0, min(100, int(round(float(p["score"])))))
            except (KeyError, ValueError, TypeError):
                score = None
            clean.append({"start": s, "end": e, "title": str(p.get("title", "")).strip(),
                          "why": str(p.get("why", "")).strip(), "score": score})
    if not clean:
        raise ValueError("the AI answer had no usable picks")
    return clean
