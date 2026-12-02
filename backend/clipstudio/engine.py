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

from . import reframe, styles

OUT_W, OUT_H = 1080, 1920

Progress = Callable[[float, str], None]  # (fraction 0..1, message)


Cancelled = reframe.Cancelled  # raised when the user cancels a job mid-step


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
    mode: str = "face"            # face (follow the speaker) | center | blur (fit) | split (streamer cam on top)
    font: str = "Arial Black" if os.name == "nt" else "DejaVu Sans"
    font_size: int = 86
    words: int = 3                # max words per caption line
    pad: float = 0.15             # seconds added before/after each pick
    preset: str = "medium"        # x264 speed
    encoder: str = "auto"         # auto (NVIDIA NVENC when there is one) | nvenc | x264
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
    # manual framing from the preview, None = automatic. face/center: centre of the 9:16 window
    # in the source (0-1) + zoom; blur: x = part of the video shown, y = its height on screen,
    # zoom = its width (1 = full width); split: the gameplay panel's window
    frame: Optional[dict] = None
    subject: Optional[dict] = None  # face mode: {t, x, y} the person the user clicked to follow
    bg: str = "blur"              # blur mode background: blur | color | black
    bg_color: str = "#101014"
    seam: bool = True             # split mode: captions sit on the line between the panels

    @classmethod
    def from_dict(cls, d: Optional[dict]) -> "RenderOptions":
        d = d or {}
        known = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        return cls(**known)


LAYOUT_MODES = ("face", "center", "blur", "split")
BG_MODES = ("blur", "color", "black")


def _unit(v, lo: float = 0.0, hi: float = 1.0) -> float:
    return round(max(lo, min(hi, float(v))), 4)


def clean_layout(d: Optional[dict], per_clip: bool = True) -> Optional[dict]:
    """A layout dict from the app, checked: {mode, bg, bg_color, seam, split, cam, frame, subject}.
    `per_clip=False` keeps only what makes sense as a campaign default (no boxes or frames)."""
    if not isinstance(d, dict) or d.get("mode") not in LAYOUT_MODES:
        return None
    out: dict = {"mode": d["mode"]}
    if d.get("bg") in BG_MODES:
        out["bg"] = d["bg"]
    if isinstance(d.get("bg_color"), str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", d["bg_color"]):
        out["bg_color"] = d["bg_color"].upper()
    if d.get("seam") is not None:
        out["seam"] = bool(d["seam"])
    if d.get("split") is not None:
        out["split"] = _unit(d["split"], 0.2, 0.7)
    if not per_clip:
        return out
    try:
        if isinstance(d.get("cam"), dict):
            out["cam"] = {k: _unit(d["cam"].get(k, 0)) for k in ("x", "y", "w", "h")}
        f = d.get("frame")
        if isinstance(f, dict):
            out["frame"] = {"x": None if f.get("x") is None else _unit(f["x"]),
                            "y": None if f.get("y") is None else _unit(f["y"]),
                            "zoom": _unit(f.get("zoom") or 1, 0.5, 4)}
        sub = d.get("subject")
        if isinstance(sub, dict) and sub.get("t") is not None:
            out["subject"] = {"t": round(float(sub["t"]), 2), "x": _unit(sub.get("x", 0.5)), "y": _unit(sub.get("y", 0.5))}
    except (TypeError, ValueError):
        pass
    return out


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


FIT_ZOOM = 1.3  # blur mode: the video is a bit wider than the screen by default, so it fills more


def _even(v: float) -> int:
    return max(2, int(round(v)) // 2 * 2)


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _sharpen(src_h: float) -> str:
    """Light sharpening when the picture is stretched up (a crop of a smaller video)."""
    return ",unsharp=5:5:0.5:5:5:0" if OUT_H / max(1.0, src_h) > 1.15 else ""


def fill_window(an: dict, frame: Optional[dict]) -> tuple[int, int, int, int]:
    """Static 9:16 window (pixels) for center mode or a manual frame."""
    W, H, bars = an["W"], an["H"], an["bars"]
    f = frame or {}
    zoom = _clamp(float(f.get("zoom") or 1.0), 1.0, 4.0)
    cw, ch = reframe.crop_size(an, zoom)
    cx = float(f["x"]) if f.get("x") is not None else bars["x"] + bars["w"] / 2
    cy = float(f["y"]) if f.get("y") is not None else bars["y"] + bars["h"] / 2
    x = _clamp(cx - cw / 2, bars["x"], bars["x"] + bars["w"] - cw)
    y = _clamp(cy - ch / 2, bars["y"], bars["y"] + bars["h"] - ch)
    pw, ph = _even(cw * W), _even(ch * H)
    return int(_clamp(x * W, 0, W - pw)), int(_clamp(y * H, 0, H - ph)), pw, ph


def layout_filter(opts: RenderOptions, an: dict, cmd_file: Optional[str] = None) -> str:
    """filter_complex text that turns input 0 (the cut, same size as the source) into the
    1080x1920 frame [base]. Black bars are cropped away first in every layout.
    For face mode `cmd_file` holds the camera moves (crop x/y over time, see camera_commands)."""
    W, H, bars = an["W"], an["H"], an["bars"]
    bx, by = int(bars["x"] * W) // 2 * 2, int(bars["y"] * H) // 2 * 2
    bw, bh = _even(min(W - bx, bars["w"] * W)), _even(min(H - by, bars["h"] * H))
    f = opts.frame or {}
    if opts.mode == "blur":
        zoom = _clamp(float(f.get("zoom") or FIT_ZOOM), 0.5, 3.0)
        fw = _even(OUT_W * zoom)
        fh = _even(fw * bh / bw)
        vw, vh = min(fw, OUT_W), min(fh, OUT_H)
        px = _clamp(float(f["x"]) if f.get("x") is not None else 0.5, 0, 1)
        cx = int((fw - vw) * px)
        cy = int((fh - vh) / 2)
        oy = int(_clamp(float(f["y"]) if f.get("y") is not None else 0.5, 0, 1) * OUT_H - vh / 2)
        oy = int(_clamp(oy, 0, OUT_H - vh))
        if opts.bg == "blur":
            bg = (f"[b0]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,gblur=sigma=12,"
                  f"scale={OUT_W}:{OUT_H}:flags=bicubic,eq=brightness=-0.1:saturation=1.15,setsar=1[bg]")
        else:
            color = "0x" + (opts.bg_color.lstrip("#") if opts.bg == "color" else "000000")
            bg = f"[b0]scale={OUT_W}:{OUT_H},setsar=1,drawbox=c={color}:t=fill[bg]"
        return (f"[0:v]crop={bw}:{bh}:{bx}:{by},split=2[b0][f0];{bg};"
                f"[f0]scale={fw}:{fh}:flags=lanczos,crop={vw}:{vh}:{cx}:{cy}{_sharpen(OUT_H * bw / fw)},setsar=1[fg];"
                f"[bg][fg]overlay=(W-w)/2:{oy}[base]")
    if opts.mode == "split" and opts.cam:
        cam = opts.cam
        cam_h = int(OUT_H * _clamp(opts.split, 0.2, 0.7)) // 2 * 2
        game_h = OUT_H - cam_h
        cxp, cyp = (_clamp(float(cam[k]), 0.0, 0.98) for k in ("x", "y"))
        cwp, chp = (_clamp(float(cam[k]), 0.02, 1.0) for k in ("w", "h"))
        cw, ch = _even(min(cwp, 1 - cxp) * W), _even(min(chp, 1 - cyp) * H)
        # the gameplay window: the bottom panel's shape, inside the bars, moved / zoomed by the frame
        ar = OUT_W / game_h
        gw = min(bw, bh * ar) / _clamp(float(f.get("zoom") or 1.0), 1.0, 4.0)
        gh = gw / ar
        gcx = float(f["x"]) * W if f.get("x") is not None else bx + bw / 2
        gcy = float(f["y"]) * H if f.get("y") is not None else by + bh / 2
        gx = int(_clamp(gcx - gw / 2, bx, bx + bw - gw))
        gy = int(_clamp(gcy - gh / 2, by, by + bh - gh))
        return (f"[0:v]split=2[c0][g0];"
                f"[c0]crop={cw}:{ch}:{int(cxp * W)}:{int(cyp * H)},"
                f"scale={OUT_W}:{cam_h}:force_original_aspect_ratio=increase:flags=lanczos,crop={OUT_W}:{cam_h}"
                f"{_sharpen(ch * OUT_H / cam_h)},setsar=1[cam];"
                f"[g0]crop={_even(gw)}:{_even(gh)}:{gx}:{gy},scale={OUT_W}:{game_h}:flags=lanczos"
                f"{_sharpen(gh * OUT_H / game_h)},setsar=1[game];[cam][game]vstack=2[base]")
    if opts.mode == "face" and cmd_file and not opts.frame:
        cw, ch = reframe.crop_size(an)
        pw, ph = _even(cw * W), _even(ch * H)
        return (f"[0:v]sendcmd=f={cmd_file},crop@cam=w={pw}:h={ph}:x=0:y={int(bars['y'] * H)},"
                f"scale={OUT_W}:{OUT_H}:flags=lanczos{_sharpen(ph)},setsar=1[base]")
    x, y, pw, ph = fill_window(an, opts.frame)
    return f"[0:v]crop={pw}:{ph}:{x}:{y},scale={OUT_W}:{OUT_H}:flags=lanczos{_sharpen(ph)},setsar=1[base]"


def camera_commands(an: dict, path: list, s: float, dur: float, fps: float,
                    keeps: Optional[list[tuple[float, float]]] = None) -> str:
    """sendcmd text moving the face-follow window, one line per output frame where it moves.
    `s` is where the cut starts in the source; `keeps` the parts left after clean-up cuts."""
    W, H = an["W"], an["H"]
    cw, ch = reframe.crop_size(an)
    pw, ph = _even(cw * W), _even(ch * H)
    spans = keeps or [(s, s + dur)]
    lines, last, out_t = [], None, 0.0
    step = 1.0 / max(1.0, fps)
    for a, b in spans:
        t = a
        while t < b:
            x, y, _, _ = reframe.window_at(an, path, t)
            px = int(_clamp(x * W, 0, W - pw)) // 2 * 2
            py = int(_clamp(y * H, 0, H - ph)) // 2 * 2
            if (px, py) != last:
                lines.append(f"{out_t:.4f} crop@cam x {px}, crop@cam y {py};")
                last = (px, py)
            t += step
            out_t += step
    return "\n".join(lines) + "\n"


_NVENC: Optional[bool] = None


def nvenc_available() -> bool:
    global _NVENC
    if _NVENC is None:
        try:
            r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                                "color=s=256x256:d=0.2", "-c:v", "h264_nvenc", "-f", "null", "-"],
                               capture_output=True, timeout=20)
            _NVENC = r.returncode == 0
        except (OSError, subprocess.SubprocessError):
            _NVENC = False
    return _NVENC


def video_encoder(opts: RenderOptions, allow_gpu: bool = True) -> list[str]:
    """One high-quality encode: NVENC on an NVIDIA GPU (fast), else x264 at CRF 18."""
    if allow_gpu and opts.encoder in ("auto", "nvenc") and nvenc_available():
        return ["-c:v", "h264_nvenc", "-preset", "p6", "-tune", "hq", "-rc", "vbr", "-cq", "19", "-b:v", "0",
                "-maxrate", "30M", "-bufsize", "60M", "-profile:v", "high"]
    return ["-c:v", "libx264", "-preset", opts.preset, "-crf", "18"]


def blank_analysis(path) -> dict:
    """Framing info for a video nobody analysed: its size, no bars, nothing tracked."""
    w, h = reframe.probe_size(path)
    return {"v": reframe.VERSION, "a": 0.0, "b": 0.0, "W": w, "H": h, "fps": reframe.SAMPLE_FPS, "n": 0,
            "bars": {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}, "cuts": [], "tracks": [], "motion": [],
            "cam": None, "cam_kind": "none"}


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
          *(["-map", "[a]", "-c:a", "aac", "-b:a", "256k"] if audio else []),
          "-c:v", "libx264", "-preset", "veryfast", "-crf", "12", out], cancel)


def render_clip(src: Path, segs, start: float, end: float, title: str, out_path: Path,
                opts: RenderOptions, cancel: Callable[[], bool] = lambda: False,
                style: Optional[dict] = None, captions: Optional[list] = None,
                fonts: Optional[Path] = None, analysis: Optional[dict] = None) -> Path:
    """Cut [start, end] from src into a 1080x1920 captioned clip at out_path.

    `style` is a resolved caption style (styles.resolve_style), `captions` the user's edited
    caption lines (None = automatic), `fonts` a folder of font files for libass, `analysis`
    the framing analysis (reframe.analyse) of a stretch covering the clip, made here if missing."""
    from dataclasses import replace
    out = out_path.parent
    out.mkdir(parents=True, exist_ok=True)
    s = max(0.0, start - opts.pad)
    e = end + opts.pad
    dur = e - s
    stem = out_path.stem
    tmp = out / f"_{stem}_cut.mp4"
    ass_name = f"_{stem}.ass"
    cmd_name = f"_{stem}_cam.txt"
    audio = ["-c:a", "aac", "-b:a", "192k", "-pix_fmt", "yuv420p", "-movflags", "+faststart"]
    fast = "ultrafast" if opts.preset == "ultrafast" else "veryfast"
    try:
        # near-lossless working copy, so the final encode is the only one that costs quality
        _run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{s:.2f}", "-i", src, "-t", f"{dur:.2f}",
              "-c:v", "libx264", "-preset", fast, "-crf", "12", "-c:a", "aac", "-b:a", "256k", tmp], cancel)
        if style is None:  # old callers: build a style from the render options
            style = styles.resolve_style({"size": opts.font_size, "words": opts.words,
                                          "highlight_mode": "color" if opts.highlight else "none"})
        an = analysis
        if an is None or not an.get("n"):
            an = reframe.analyse(src, s, e, cancel)
        # split screen with no webcam box: the detected one, or follow the face instead
        if opts.mode == "split" and not opts.cam:
            opts = replace(opts, cam=an.get("cam")) if an.get("cam") else replace(opts, mode="face", frame=None)
        if opts.mode == "split" and opts.seam:
            style = {**style, "position": round(_clamp(opts.split, 0.2, 0.7) * 100, 1)}
        chunks = styles.effective_chunks(segs, s, e, style["words"], captions)
        # clean-up: cut filler words / long pauses, then move the captions onto the shorter clip
        words = [w for seg in segs for w in seg.get("words", [])]
        cuts = styles.cut_ranges(words, s, e, bool(style.get("cut_silence")), bool(style.get("cut_fillers")))
        keeps = None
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
        cmd_file = None
        if opts.mode == "face" and not opts.frame:
            if cancel():
                raise Cancelled()
            path = reframe.camera_path(an, opts.subject)["path"] if an.get("n") else []
            (out / cmd_name).write_text(camera_commands(an, path, s, dur, probe_fps(tmp), keeps), encoding="utf-8")
            cmd_file = cmd_name
        fontsdir = f":fontsdir={_filter_path(fonts, out)}" if fonts else ""
        subs = f"ass={ass_name}{fontsdir}" if (opts.captions or (title and opts.title)) else "null"
        final = out_path.name
        specs = image_specs(opts)
        images = [x for sp in specs for x in ("-loop", "1", "-i", str(sp["path"]))]
        chain, top = image_chain("base", specs, 1)
        pchain, top = progress_chain(top, style, dur)
        graph = layout_filter(opts, an, cmd_file) + "".join(";" + x for x in (chain, pchain) if x) + f";[{top}]{subs}[v]"
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", tmp.name, *images, "-filter_complex", graph,
               "-map", "[v]", "-map", "0:a?", "-shortest"]
        try:
            _run([*cmd, *video_encoder(opts), *audio, final], cancel, cwd=out)
        except RuntimeError:
            if video_encoder(opts)[1] != "h264_nvenc":
                raise
            _run([*cmd, *video_encoder(opts, allow_gpu=False), *audio, final], cancel, cwd=out)  # GPU busy / old driver
    finally:
        tmp.unlink(missing_ok=True)
        (out / ass_name).unlink(missing_ok=True)
        (out / cmd_name).unlink(missing_ok=True)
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
