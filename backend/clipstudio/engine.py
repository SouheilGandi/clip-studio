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

from . import styles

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
             cancel: Callable[[], bool] = lambda: False, info: Optional[dict] = None) -> Path:
    """Download with yt-dlp. `info`, if given, receives {"channel": ...} (used to remember
    each streamer's webcam position)."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "-m", "yt_dlp",
           "-f", "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/b[height<=1080]/b",
           "--merge-output-format", "mp4", "--newline", "--no-playlist",
           "-o", str(dest_dir / "%(title).60s.%(ext)s"),
           "--print", "after_move:CHANNEL=%(channel,uploader,uploader_id)s",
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
# Styles, caption lines and the .ass writer live in styles.py.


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


def detect_cam(src: Path, start: float, end: float, samples: int = 10) -> Optional[dict]:
    """Guess the streamer's webcam box: the median face over a few frames, grown to a
    webcam-sized rectangle. Returns {x, y, w, h} as 0-1 fractions of the frame, or None."""
    import cv2
    if not hasattr(cv2, "CascadeClassifier"):
        return None
    casc = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    cap = cv2.VideoCapture(str(src))
    W = cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 1
    H = cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 1
    boxes = []
    for i in range(samples):
        cap.set(cv2.CAP_PROP_POS_MSEC, (start + (end - start) * (i + 0.5) / samples) * 1000)
        ok, frame = cap.read()
        if not ok:
            continue
        scale = 540 / H
        gray = cv2.cvtColor(cv2.resize(frame, (int(W * scale), 540)), cv2.COLOR_BGR2GRAY)
        faces = casc.detectMultiScale(gray, 1.1, 5, minSize=(20, 20))
        if len(faces):
            x, y, w, h = max(faces, key=lambda f: f[2] * f[3])
            boxes.append((x / scale, y / scale, w / scale, h / scale))
    cap.release()
    if len(boxes) < max(2, samples // 4):
        return None
    boxes.sort(key=lambda b: b[0])
    x, y, w, h = boxes[len(boxes) // 2]
    cx, cy = x + w / 2, y + h / 2
    bw, bh = min(W, w * 3.4), min(H, h * 2.8)
    bx = min(max(0, cx - bw / 2), W - bw)
    by = min(max(0, cy - bh * 0.45), H - bh)
    return {"x": round(bx / W, 4), "y": round(by / H, 4), "w": round(bw / W, 4), "h": round(bh / H, 4)}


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
    mode: str = "face"            # face | blur | center | split (streamer cam on top)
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
    cam: Optional[dict] = None    # split mode: webcam box in the source, {x, y, w, h} as 0-1 fractions
    split: float = 0.4            # split mode: share of the height given to the webcam
    overlays: list = field(default_factory=list)  # images: {path, x, y (centre 0-1), w (0-1), opacity, s, e}

    @classmethod
    def from_dict(cls, d: Optional[dict]) -> "RenderOptions":
        d = d or {}
        known = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        return cls(**known)


LOGO_MARGIN = 48


def image_specs(opts: RenderOptions) -> list[dict]:
    """Every image to burn in (campaign logo first, then the clip's overlays) as overlay specs."""
    out = []
    m = LOGO_MARGIN
    if opts.logo and Path(opts.logo).exists():
        out.append({"path": opts.logo, "w": opts.logo_scale, "opacity": opts.logo_opacity,
                    "x": f"{m}" if opts.logo_pos in ("tl", "bl") else f"W-w-{m}",
                    # bottom logos sit a bit higher, top logos above the hook title
                    "y": f"{m}" if opts.logo_pos in ("tl", "tr") else f"H-h-{m + 120}"})
    for o in opts.overlays or []:
        p = o.get("path")
        if not p or not Path(p).exists():
            continue
        cx, cy = float(o.get("x", 0.5)), float(o.get("y", 0.5))
        spec = {"path": p, "w": float(o.get("w", 0.3)), "opacity": float(o.get("opacity", 1.0)),
                "x": f"{cx * OUT_W:.0f}-w/2", "y": f"{cy * OUT_H:.0f}-h/2"}
        if o.get("s") is not None or o.get("e") is not None:
            s0 = float(o.get("s") or 0) + opts.pad
            e0 = float(o["e"]) + opts.pad if o.get("e") is not None else 1e6
            spec["enable"] = f"between(t,{s0:.2f},{e0:.2f})"
        out.append(spec)
    return out


def image_chain(base: str, specs: list[dict], first_input: int) -> tuple[str, str]:
    """filter_complex text that stacks the images (inputs first_input...) over [base]."""
    parts, cur = [], base
    for i, sp in enumerate(specs):
        w = max(8, int(OUT_W * max(0.02, min(1.0, sp["w"])))) // 2 * 2
        alpha = f",colorchannelmixer=aa={sp['opacity']:.2f}" if sp["opacity"] < 0.999 else ""
        enable = f":enable='{sp['enable']}'" if sp.get("enable") else ""
        parts.append(f"[{first_input + i}:v]scale={w}:-1,format=rgba{alpha}[im{i}]")
        parts.append(f"[{cur}][im{i}]overlay=x={sp['x']}:y={sp['y']}:format=auto{enable}[ov{i}]")
        cur = f"ov{i}"
    return ";".join(parts), cur


def base_filter(opts: RenderOptions) -> str:
    """filter_complex text that turns input 0 (the cut) into the 1080x1920 frame [base]."""
    if opts.mode == "blur":
        return (f"[0:v]split=2[b0][f0];[b0]scale={OUT_W}:{OUT_H}:force_original_aspect_ratio=increase,"
                f"crop={OUT_W}:{OUT_H},boxblur=25:2,eq=brightness=-0.08[bg];[f0]scale={OUT_W}:-2[fg];"
                f"[bg][fg]overlay=(W-w)/2:(H-h)/2[base]")
    if opts.mode == "split":
        cam = opts.cam or {"x": 0.0, "y": 0.0, "w": 0.3, "h": 0.3}
        cam_h = int(OUT_H * max(0.2, min(0.7, opts.split))) // 2 * 2
        game_h = OUT_H - cam_h
        ar = OUT_W / game_h
        cx, cy = (max(0.0, min(0.98, float(cam[k]))) for k in ("x", "y"))
        cw, ch = (max(0.02, min(1.0, float(cam[k]))) for k in ("w", "h"))
        return (f"[0:v]split=2[c0][g0];"
                f"[c0]crop=iw*{min(cw, 1 - cx):.4f}:ih*{min(ch, 1 - cy):.4f}:iw*{cx:.4f}:ih*{cy:.4f},"
                f"scale={OUT_W}:{cam_h}:force_original_aspect_ratio=increase,crop={OUT_W}:{cam_h},setsar=1[cam];"
                f"[g0]crop='min(iw,ih*{ar:.5f})':'min(iw,ih*{ar:.5f})/{ar:.5f}',"
                f"scale={OUT_W}:{game_h},setsar=1[game];[cam][game]vstack=2[base]")
    return f"[0:v]crop=ih*9/16:ih,scale={OUT_W}:{OUT_H},setsar=1[base]"


def _filter_path(p: Path, cwd: Path) -> str:
    """A path ffmpeg's filter parser accepts: relative if possible (no drive colon), else escaped."""
    try:
        rel = os.path.relpath(p, cwd)
        return rel.replace("\\", "/")
    except ValueError:  # different drive on Windows
        return str(p).replace("\\", "/").replace(":", "\\:")


def thumbnail(video: Path, out: Path, at: float = 1.0, width: int = 360) -> Path:
    """One JPEG frame of a rendered clip (for the clip grid)."""
    at = max(0.0, min(at, probe_duration(video) / 2)) if video.exists() else at
    _run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{at:.2f}", "-i", str(video),
          "-frames:v", "1", "-vf", f"scale={width}:-2", "-q:v", "4", str(out)])
    return out


def progress_chain(top: str, style: dict, dur: float) -> tuple[str, str]:
    """filter_complex text for a bar that fills from left to right over the clip, on top of [top]."""
    where = style.get("progress", "none")
    if where not in ("top", "bottom") or dur <= 0:
        return "", top
    h = max(4, min(40, int(style.get("progress_height") or 12))) // 2 * 2
    color = "0x" + str(style.get("progress_color") or "#FFE500").lstrip("#")
    y = 0 if where == "top" else OUT_H - h
    return (f"color=c={color}:s={OUT_W}x{h}:d={dur:.2f}[pbar];"
            f"[{top}][pbar]overlay=x='-w+w*t/{dur:.2f}':y={y}:shortest=1[pbv]"), "pbv"


def has_audio(path: Path) -> bool:
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
                        "-of", "csv=p=0", str(path)], capture_output=True, text=True)
    return bool(r.stdout.strip())


def apply_cuts(cut: Path, keeps: list[tuple[float, float]], out: Path, cancel: Callable[[], bool]) -> None:
    """Keep only `keeps` (seconds from the start of `cut`) and join them: the clean-up cuts."""
    audio = has_audio(cut)
    parts, labels = [], []
    for i, (a, b) in enumerate(keeps):
        parts.append(f"[0:v]trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS[v{i}]")
        labels.append(f"[v{i}]")
        if audio:
            parts.append(f"[0:a]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS[a{i}]")
            labels.append(f"[a{i}]")
    graph = ";".join(parts) + f";{''.join(labels)}concat=n={len(keeps)}:v=1:a={1 if audio else 0}[v]" + ("[a]" if audio else "")
    _run(["ffmpeg", "-y", "-loglevel", "error", "-i", cut, "-filter_complex", graph, "-map", "[v]",
          *(["-map", "[a]", "-c:a", "aac"] if audio else []),
          "-c:v", "libx264", "-preset", "ultrafast", "-crf", "16", out], cancel)


def render_clip(src: Path, segs, start: float, end: float, title: str, out_path: Path,
                opts: RenderOptions, cancel: Callable[[], bool] = lambda: False,
                style: Optional[dict] = None, captions: Optional[list] = None,
                fonts: Optional[Path] = None) -> Path:
    """Cut [start, end] from src into a 1080x1920 captioned clip at out_path.

    `style` is a resolved caption style (styles.resolve_style), `captions` the user's edited
    caption lines (None = automatic), `fonts` a folder of font files for libass."""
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
        if style is None:  # old callers: build a style from the render options
            style = styles.resolve_style({"size": opts.font_size, "words": opts.words,
                                          "highlight_mode": "color" if opts.highlight else "none"})
        chunks = styles.effective_chunks(segs, s, e, style["words"], captions)
        # clean-up: cut filler words / long pauses, then move the captions onto the shorter clip
        words = [w for seg in segs for w in seg.get("words", [])]
        cuts = styles.cut_ranges(words, s, e, bool(style.get("cut_silence")), bool(style.get("cut_fillers")))
        if cuts:
            keeps = styles.keep_ranges(s, e, cuts)
            joined = out / f"_{stem}_joined.mp4"
            apply_cuts(tmp, [(a - s, b - s) for a, b in keeps], joined, cancel)
            joined.replace(tmp)
            chunks = styles.remap_chunks(chunks, s, keeps, bool(style.get("cut_fillers")))
            e = s + sum(b - a for a, b in keeps)
            dur = e - s
        (out / ass_name).write_text(styles.build_ass(chunks, s, e, title if opts.title else "", style, opts.captions),
                                    encoding="utf-8")
        fontsdir = f":fontsdir={_filter_path(fonts, out)}" if fonts else ""
        subs = f"ass={ass_name}{fontsdir}" if (opts.captions or (title and opts.title)) else "null"
        final = out_path.name
        specs = image_specs(opts)
        images = [x for sp in specs for x in ("-loop", "1", "-i", str(sp["path"]))]
        if opts.mode == "face":
            fps = probe_fps(tmp)
            chain, top = image_chain("0:v", specs, 2)
            pchain, top = progress_chain(top, style, dur)
            graph = "".join(x + ";" for x in (chain, pchain) if x) + f"[{top}]{subs}[v]"
            ff = subprocess.Popen(
                ["ffmpeg", "-y", "-loglevel", "error",
                 "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{OUT_W}x{OUT_H}", "-r", f"{fps:.3f}", "-i", "-",
                 "-i", tmp.name, *images, "-filter_complex", graph, "-map", "[v]", "-map", "1:a?",
                 "-shortest", *enc, final],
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
            chain, top = image_chain("base", specs, 1)
            pchain, top = progress_chain(top, style, dur)
            graph = base_filter(opts) + "".join(";" + x for x in (chain, pchain) if x) + f";[{top}]{subs}[v]"
            _run(["ffmpeg", "-y", "-loglevel", "error", "-i", tmp.name, *images, "-filter_complex", graph,
                  "-map", "[v]", "-map", "0:a?", "-shortest", *enc, final], cancel, cwd=out)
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
