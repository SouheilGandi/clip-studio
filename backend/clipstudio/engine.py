"""Media engine: download, transcribe, caption and render 9:16 clips.

Ported from the v1 clipper.py (clipping-workflow). Same behaviour, but as plain
functions with progress callbacks and cancel checks so the job queue can drive them.
"""
from __future__ import annotations

import glob
import json
import os
import queue
import re
import shutil
import site
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from . import emoji, motion, reframe, styles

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


def kill_tree(p: subprocess.Popen) -> None:
    """Stop a process and everything it started (yt-dlp runs ffmpeg for long downloads)."""
    if p.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True)
    else:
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
    p = _track(subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                encoding="utf-8", errors="replace"))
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


# ----------------------------------------------------------------- RENDER
@dataclass
class RenderOptions:
    # auto (picks per shot) | face (follow the speaker) | center | blur (fit) | split (cam on top)
    # | duo (two speakers stacked) | pip (gameplay + webcam bubble) | action (follows the action)
    mode: str = "auto"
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
    logo_x: Optional[float] = None  # logo centre, 0-1 of the frame width (dragged by hand); None = logo_pos
    logo_y: Optional[float] = None  # logo centre, 0-1 of the frame height
    watermark: str = ""           # small text burned on the whole clip ("" = none)
    watermark_opacity: float = 0.35
    watermark_size: float = 0.022  # text height as a fraction of the frame height
    watermark_pos: str = "bottom"  # bottom | top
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
    seam: bool = True             # split / duo: captions sit on the line between the panels
    shots: dict = field(default_factory=dict)  # per shot id (reframe.shots): {mode?, frame?} set by the user
    pip: dict = field(default_factory=dict)    # pip mode: {shape: rounded|circle, pos: tl|tr|bl|br, size: 0.2-0.6}
    upscale: bool = False         # AI upscale (Real-ESRGAN) for sources under 1100 px tall

    @classmethod
    def from_dict(cls, d: Optional[dict]) -> "RenderOptions":
        d = d or {}
        known = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        return cls(**known)


LAYOUT_MODES = ("auto", "face", "center", "blur", "split", "duo", "pip", "action")
SHOT_MODES = LAYOUT_MODES[1:]
PIP_SHAPES = ("rounded", "circle")
PIP_POS = ("tl", "tr", "bl", "br")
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
    if isinstance(d.get("pip"), dict):
        pp = d["pip"]
        out["pip"] = {"shape": pp.get("shape") if pp.get("shape") in PIP_SHAPES else "rounded",
                      "pos": pp.get("pos") if pp.get("pos") in PIP_POS else "tr",
                      "size": _unit(pp.get("size") or 0.38, 0.2, 0.6)}
    if d.get("upscale") is not None:
        out["upscale"] = bool(d["upscale"])
    if not per_clip:
        return out
    def frame(f):
        return {"x": None if f.get("x") is None else _unit(f["x"]),
                "y": None if f.get("y") is None else _unit(f["y"]),
                "zoom": _unit(f.get("zoom") or 1, 0.5, 4)}
    try:
        if isinstance(d.get("shots"), dict):
            shots = {}
            for k, v in list(d["shots"].items())[:200]:
                if not isinstance(v, dict) or not re.fullmatch(r"\d+(\.\d+)?", str(k)):
                    continue
                o = {}
                if v.get("mode") in SHOT_MODES:
                    o["mode"] = v["mode"]
                if isinstance(v.get("frame"), dict):
                    o["frame"] = frame(v["frame"])
                if o:
                    shots[str(k)] = o
            out["shots"] = shots
        if isinstance(d.get("cam"), dict):
            cam = {k: _unit(d["cam"].get(k, 0)) for k in ("x", "y", "w", "h")}
            if cam["w"] >= 0.02 and cam["h"] >= 0.02:  # an empty box would divide by zero later
                out["cam"] = cam
        if isinstance(d.get("frame"), dict):
            out["frame"] = frame(d["frame"])
        if d.get("punches") is not None:
            out["punches"] = motion.clean_punches(d["punches"])
        sub = d.get("subject")
        if isinstance(sub, dict) and sub.get("t") is not None:
            out["subject"] = {"t": round(float(sub["t"]), 2), "x": _unit(sub.get("x", 0.5)), "y": _unit(sub.get("y", 0.5))}
    except (TypeError, ValueError):
        pass
    return out


LOGO_MARGIN = 48


def logo_spec(opts: RenderOptions) -> Optional[dict]:
    """The campaign logo as an overlay spec. Placed by hand (centre logo_x/logo_y as fractions of
    the frame, so it lands in the same spot on the 9:16 and the 4:5 X frame) or in a corner."""
    if not opts.logo or not Path(opts.logo).exists():
        return None
    m = LOGO_MARGIN
    if opts.logo_x is not None and opts.logo_y is not None:
        cx, cy = _clamp(float(opts.logo_x), 0, 1), _clamp(float(opts.logo_y), 0, 1)
        # centre on the spot, never past the frame edges
        x, y = f"max(0\\,min(W-w\\,W*{cx:.4f}-w/2))", f"max(0\\,min(H-h\\,H*{cy:.4f}-h/2))"
    else:
        x = f"{m}" if opts.logo_pos in ("tl", "bl") else f"W-w-{m}"
        # bottom logos sit a bit higher, top logos above the hook title
        y = f"{m}" if opts.logo_pos in ("tl", "tr") else f"H-h-{m + 120}"
    return {"path": opts.logo, "w": opts.logo_scale, "opacity": opts.logo_opacity, "x": x, "y": y}


def image_specs(opts: RenderOptions, to_out: Optional[Callable[[float], float]] = None) -> list[dict]:
    """Every image to burn in (campaign logo first, then the clip's overlays) as overlay specs.
    `to_out` maps an overlay time (seconds from the clip start) to output seconds, so timed
    overlays follow clean-up cuts; without it the fixed `pad` lead is assumed."""
    to_out = to_out or (lambda t: t + opts.pad)
    out = []
    logo = logo_spec(opts)
    if logo:
        out.append(logo)
    for o in opts.overlays or []:
        p = o.get("path")
        if not p or not Path(p).exists():
            continue
        cx, cy = float(o.get("x", 0.5)), float(o.get("y", 0.5))
        spec = {"path": p, "w": float(o.get("w", 0.3)), "opacity": float(o.get("opacity", 1.0)),
                "x": f"{cx * OUT_W:.0f}-w/2", "y": f"{cy * OUT_H:.0f}-h/2"}
        if o.get("s") is not None or o.get("e") is not None:
            s0 = max(0.0, to_out(float(o.get("s") or 0)))
            e0 = to_out(float(o["e"])) if o.get("e") is not None else 1e6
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


def _px(an: dict, win) -> tuple[int, int, int, int]:
    """A fractional window (x, y, w, h) in pixels, even sizes, inside the frame."""
    W, H = an["W"], an["H"]
    pw, ph = _even(min(W, win[2] * W)), _even(min(H, win[3] * H))
    return int(_clamp(win[0] * W, 0, W - pw)), int(_clamp(win[1] * H, 0, H - ph)), pw, ph


def _follows(spec: dict) -> bool:
    """Does this shot use a moving camera (sendcmd), rather than a fixed window?"""
    f = spec.get("frame") or {}
    return spec["mode"] in ("face", "action") and f.get("x") is None and f.get("y") is None


def seg_chain(spec: dict, opts: RenderOptions, an: dict, inp: str, out: str, k: int = 0,
              cmd_file: Optional[str] = None) -> str:
    """filter_complex text turning [inp] (the cut, same size as the source) into the 1080x1920
    frame [out] for one stretch with one layout. Black bars are cropped away in every layout.
    Labels get the suffix k so several stretches can share a graph."""
    W, H, bars = an["W"], an["H"], an["bars"]
    bx, by = int(bars["x"] * W) // 2 * 2, int(bars["y"] * H) // 2 * 2
    bw, bh = _even(min(W - bx, bars["w"] * W)), _even(min(H - by, bars["h"] * H))
    f = spec.get("frame") or {}
    mode = spec["mode"]
    if mode == "blur":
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
            bg = (f"[b{k}]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,gblur=sigma=12,"
                  f"scale={OUT_W}:{OUT_H}:flags=bicubic,eq=brightness=-0.1:saturation=1.15,setsar=1[bg{k}]")
        else:
            color = "0x" + (opts.bg_color.lstrip("#") if opts.bg == "color" else "000000")
            bg = f"[b{k}]scale={OUT_W}:{OUT_H},setsar=1,drawbox=c={color}:t=fill[bg{k}]"
        return (f"[{inp}]crop={bw}:{bh}:{bx}:{by},split=2[b{k}][f{k}];{bg};"
                f"[f{k}]scale={fw}:{fh}:flags=lanczos,crop={vw}:{vh}:{cx}:{cy}{_sharpen(OUT_H * bw / fw)},setsar=1[fg{k}];"
                f"[bg{k}][fg{k}]overlay=(W-w)/2:{oy}[{out}]")
    if mode == "split" and opts.cam:
        cam = opts.cam
        cam_h = int(OUT_H * _clamp(opts.split, 0.2, 0.7)) // 2 * 2
        game_h = OUT_H - cam_h
        cxp, cyp = (_clamp(float(cam[q]), 0.0, 0.98) for q in ("x", "y"))
        cwp, chp = (_clamp(float(cam[q]), 0.02, 1.0) for q in ("w", "h"))
        cw, ch = _even(min(cwp, 1 - cxp) * W), _even(min(chp, 1 - cyp) * H)
        ar = OUT_W / game_h
        gw = min(bw, bh * ar) / _clamp(float(f.get("zoom") or 1.0), 1.0, 4.0)
        gh = gw / ar
        gcx = float(f["x"]) * W if f.get("x") is not None else bx + bw / 2
        gcy = float(f["y"]) * H if f.get("y") is not None else by + bh / 2
        gx = int(_clamp(gcx - gw / 2, bx, bx + bw - gw))
        gy = int(_clamp(gcy - gh / 2, by, by + bh - gh))
        return (f"[{inp}]split=2[c{k}][g{k}];"
                f"[c{k}]crop={cw}:{ch}:{int(cxp * W)}:{int(cyp * H)},"
                f"scale={OUT_W}:{cam_h}:force_original_aspect_ratio=increase:flags=lanczos,crop={OUT_W}:{cam_h}"
                f"{_sharpen(ch * OUT_H / cam_h)},setsar=1[cam{k}];"
                f"[g{k}]crop={_even(gw)}:{_even(gh)}:{gx}:{gy},scale={OUT_W}:{game_h}:flags=lanczos"
                f"{_sharpen(gh * OUT_H / game_h)},setsar=1[game{k}];[cam{k}][game{k}]vstack=2[{out}]")
    if mode == "duo" and spec.get("duo"):
        parts = [f"[{inp}]split=2[d{k}a][d{k}b]"]
        for j, win in zip("ab", spec["duo"]):
            x, y, pw, ph = _px(an, win)
            parts.append(f"[d{k}{j}]crop={pw}:{ph}:{x}:{y},scale={OUT_W}:{OUT_H // 2}:flags=lanczos"
                         f"{_sharpen(ph * 2)},setsar=1[p{k}{j}]")
        parts.append(f"[p{k}a][p{k}b]vstack=2[{out}]")
        return ";".join(parts)
    if mode == "pip" and opts.cam:
        x, y, pw, ph = fill_window(an, f)
        pp = {"shape": "rounded", "pos": "tr", "size": 0.38, **(opts.pip or {})}
        cam = opts.cam
        cxp, cyp = _clamp(float(cam["x"]), 0, 0.98), _clamp(float(cam["y"]), 0, 0.98)
        cw, ch = min(float(cam["w"]), 1 - cxp) * W, min(float(cam["h"]), 1 - cyp) * H
        bw_ = _even(OUT_W * _clamp(float(pp["size"]), 0.2, 0.6))
        if pp["shape"] == "circle":
            side = min(cw, ch)
            ccx, ccy = cxp * W + (cw - side) / 2, cyp * H + (ch - side) / 2
            cw = ch = side
            bh_ = bw_
            alpha = "if(lte(hypot(X-W/2\\,Y-H/2)\\,W/2-2)\\,255\\,0)"
        else:
            ccx, ccy = cxp * W, cyp * H
            bh_ = _even(bw_ * ch / cw)
            r = int(bw_ * 0.08)
            alpha = (f"if(gt(abs(X-W/2)\\,W/2-{r})*gt(abs(Y-H/2)\\,H/2-{r})*"
                     f"gt(hypot(abs(X-W/2)-(W/2-{r})\\,abs(Y-H/2)-(H/2-{r}))\\,{r})\\,0\\,255)")
        m = 44
        ox = m if pp["pos"] in ("tl", "bl") else OUT_W - bw_ - m
        oy = 200 if pp["pos"] in ("tl", "tr") else OUT_H - bh_ - 420
        return (f"[{inp}]split=2[m{k}][w{k}];"
                f"[m{k}]crop={pw}:{ph}:{x}:{y},scale={OUT_W}:{OUT_H}:flags=lanczos{_sharpen(ph)},setsar=1[main{k}];"
                f"[w{k}]crop={_even(cw)}:{_even(ch)}:{int(ccx)}:{int(ccy)},scale={bw_}:{bh_}:flags=lanczos,"
                f"format=yuva420p,geq=lum='lum(X,Y)':cb='cb(X,Y)':cr='cr(X,Y)':a='{alpha}',setsar=1[bub{k}];"
                f"[main{k}][bub{k}]overlay={ox}:{oy}:format=auto,format=yuv420p[{out}]")
    if _follows(spec) and cmd_file:
        cw, ch = reframe.crop_size(an, _clamp(float(f.get("zoom") or 1.0), 1.0, 4.0))
        pw, ph = _even(cw * W), _even(ch * H)
        return (f"[{inp}]sendcmd=f={cmd_file},crop@cam{k}=w={pw}:h={ph}:x=0:y={int(bars['y'] * H)},"
                f"scale={OUT_W}:{OUT_H}:flags=lanczos{_sharpen(ph)},setsar=1[{out}]")
    x, y, pw, ph = fill_window(an, f)
    return f"[{inp}]crop={pw}:{ph}:{x}:{y},scale={OUT_W}:{OUT_H}:flags=lanczos{_sharpen(ph)},setsar=1[{out}]"


def layout_filter(opts: RenderOptions, an: dict, cmd_file: Optional[str] = None) -> str:
    """One layout for the whole clip (kept for callers that don't plan shots)."""
    spec = {"mode": "face" if opts.mode == "auto" else opts.mode, "frame": opts.frame}
    return seg_chain(spec, opts, an, "0:v", "base", 0, cmd_file)


def plan_shots(opts: RenderOptions, an: dict, s: float, e: float) -> list[dict]:
    """The layout of every shot in [s, e] (source seconds): [{id, a, b, mode, frame, duo}].
    Auto picks per shot; the user's per-shot choices win; layouts that can't work fall back to
    face follow (split / pip with no webcam, duo without two people)."""
    shots = reframe.shots(an) if an.get("n") else [{"id": "0", "a": s, "b": e}]
    has_cam = bool(opts.cam)
    out = []
    for i, sh in enumerate(shots):
        a = s if i == 0 else max(sh["a"], s)
        b = e if i == len(shots) - 1 else min(sh["b"], e)
        if b - a <= 0.01:
            continue
        ov = (opts.shots or {}).get(sh["id"]) or {}
        mode = ov.get("mode") or opts.mode
        if mode == "auto":
            mode = reframe.auto_mode(an, sh["a"], sh["b"], opts.cam) if an.get("n") else ("split" if has_cam else "face")
        if mode in ("split", "pip") and not has_cam:
            mode = "face"
        duo = reframe.duo_windows(an, sh["a"], sh["b"]) if mode == "duo" and an.get("n") else None
        if mode == "duo" and not duo:
            mode = "face"
        if ov.get("frame") is not None:
            frame = ov["frame"]
        elif opts.mode != "auto" and mode not in ("duo",):
            frame = opts.frame
        else:
            frame = None
        out.append({"id": sh["id"], "a": a, "b": b, "mode": mode, "frame": frame, "duo": duo})
    return out


def _out_segments(plan: list[dict], s: float, keeps: Optional[list[tuple[float, float]]]) -> list[dict]:
    """Shots moved onto the output timeline (after clean-up cuts), neighbours with the same
    layout merged: [{oa, ob, spans: [(src a, src b)], spec}]."""
    spans_keep = keeps or [(plan[0]["a"], plan[-1]["b"])] if plan else []
    pieces = []
    off = 0.0
    for ka, kb in spans_keep:
        for sp in plan:
            a, b = max(sp["a"], ka), min(sp["b"], kb)
            if b - a > 0.005:
                pieces.append({"oa": off + a - ka, "ob": off + b - ka, "spans": [(a, b)], "spec": sp})
        off += kb - ka
    merged: list[dict] = []
    key = lambda sp: (sp["mode"], json.dumps(sp["frame"], sort_keys=True), json.dumps(sp["duo"]))  # noqa: E731
    for p in pieces:
        if merged and key(merged[-1]["spec"]) == key(p["spec"]) and abs(merged[-1]["ob"] - p["oa"]) < 0.01:
            merged[-1]["ob"] = p["ob"]
            merged[-1]["spans"] += p["spans"]
        else:
            merged.append(p)
    return merged


def camera_commands(an: dict, path: list, s: float, dur: float, fps: float,
                    keeps: Optional[list[tuple[float, float]]] = None, zoom: float = 1.0,
                    target: str = "crop@cam0") -> str:
    """sendcmd text moving the follow window, one line per output frame where it moves.
    The output starts at `s` in the source; `keeps` are the source parts left after clean-up
    cuts (output time runs through them back to back)."""
    W, H = an["W"], an["H"]
    cw, ch = reframe.crop_size(an, zoom)
    pw, ph = _even(cw * W), _even(ch * H)
    spans = keeps or [(s, s + dur)]
    lines, last, base = [], None, 0.0
    step = 1.0 / max(1.0, fps)
    for a, b in spans:
        k = 0
        while (t := a + k * step) < b:
            x, y, _, _ = reframe.window_at(an, path, t, zoom)
            px = int(_clamp(x * W, 0, W - pw)) // 2 * 2
            py = int(_clamp(y * H, 0, H - ph)) // 2 * 2
            if (px, py) != last:
                lines.append(f"{base + (t - a):.4f} {target} x {px}, {target} y {py};")
                last = (px, py)
            k += 1
        base += b - a  # output time of the next span: exact, not rounded up to whole frames
    return "\n".join(lines) + "\n"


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


def hook_emoji_spec(emojis: list[str], style: dict, png: Path, has_words: bool) -> Optional[dict]:
    """Overlay spec for the hook title's emojis: a row centred just above the hook box (or in its
    place when the title is only emojis), shown as long as the hook title."""
    if not emojis:
        return None
    h = int(style["title_size"] * 1.35)
    if emoji.render_row(emojis, h, png) is None:
        return None
    from PIL import Image
    with Image.open(png) as im:
        w = im.width
    ty = int(OUT_H * style["title_position"] / 100)
    y = max(24, ty - h - 18) if has_words else ty
    return {"path": str(png), "w": w / OUT_W, "opacity": 1.0, "x": "(W-w)/2", "y": str(y),
            "enable": f"between(t,0,{float(style['title_duration']):.2f})"}


def with_watermark(ass: str, opts: RenderOptions, frame: tuple[int, int], style: Optional[dict] = None) -> str:
    """The .ass text with the campaign's text watermark added (when it has one)."""
    if not opts.watermark:
        return ass
    return styles.add_watermark(ass, opts.watermark, opts.watermark_opacity, opts.watermark_size,
                                opts.watermark_pos, frame, (style or {}).get("font") or opts.font)


def _encode(cmd: list, audio: list, opts: RenderOptions, out_path: Path, cancel: Callable[[], bool]) -> None:
    """Final encode (run in out_path's folder) into a temp file that replaces `out_path` only once
    it is complete, so a failed or cancelled re-render keeps the last good video. NVENC first,
    x264 when the GPU encoder fails (GPU busy, old driver)."""
    out = out_path.parent
    part = f"_{out_path.stem}_new.mp4"
    try:
        try:
            _run([*cmd, *video_encoder(opts), *audio, part], cancel, cwd=out)
        except RuntimeError:
            if video_encoder(opts)[1] != "h264_nvenc":
                raise
            _run([*cmd, *video_encoder(opts, allow_gpu=False), *audio, part], cancel, cwd=out)
        (out / part).replace(out_path)
    finally:
        (out / part).unlink(missing_ok=True)


def render_clip(src: Path, segs, start: float, end: float, title: str, out_path: Path,
                opts: RenderOptions, cancel: Callable[[], bool] = lambda: False,
                style: Optional[dict] = None, captions: Optional[list] = None,
                fonts: Optional[Path] = None, analysis: Optional[dict] = None,
                upscaler: Optional[Path] = None, punches: Optional[list] = None,
                music: Optional[Path] = None, cards: Optional[list] = None) -> Path:
    """Cut [start, end] from src into a 1080x1920 captioned clip at out_path.

    `style` is a resolved caption style (styles.resolve_style), `captions` the user's edited
    caption lines (None = automatic), `fonts` a folder of font files for libass, `analysis`
    the framing analysis (reframe.analyse) of a stretch covering the clip, made here if missing,
    `upscaler` the folder for the Real-ESRGAN tool (opts.upscale), `punches` the zoom punch
    times (source seconds, style["motion"]) and `music` the background music file.
    `cards` are an edit's number cards [{t, text}] (edits.cards, source seconds)."""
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
    bed_name = f"_{stem}_bed.wav"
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
        # webcam layouts with no box: the detected one (else those shots follow the face)
        if not opts.cam and an.get("cam") and an.get("cam_kind") == "cam":
            opts = replace(opts, cam=an["cam"])
        plan = plan_shots(opts, an, s, e)
        # captions on the seam when most of the clip has two panels
        two = sum(p["b"] - p["a"] for p in plan if p["mode"] in ("split", "duo"))
        if opts.seam and two > (e - s) / 2:
            duo = sum(p["b"] - p["a"] for p in plan if p["mode"] == "duo") > two / 2
            style = {**style, "position": 50.0 if duo else round(_clamp(opts.split, 0.2, 0.7) * 100, 1)}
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
        # motion & sound on the clip's own timeline (after the clean-up cuts)
        def inside(t: float) -> bool:
            return s <= t <= e if keeps is None else any(a <= t <= b for a, b in keeps)
        def local(t: float) -> float:
            return (styles.remap_time(t, s, keeps) if keeps else t) - s
        dur_out = e - s
        pts = [local(p) for p in (punches or []) if inside(p)] if style.get("motion", "off") in motion.ZOOM else []
        pts = [p for p in pts if 0 <= p < dur_out - 0.2]
        spoken = [{"s": local(w["s"]), "e": local(w["e"])} for w in words if w["e"] > s and w["s"] < e]
        bed = motion.bed_track(dur_out, style, pts, spoken, music)
        if bed is not None:
            motion.write_wav(out / bed_name, bed)
        hook_emojis, hook_words = styles.split_hook(title) if opts.title else ([], "")
        ass = with_watermark(styles.build_ass(chunks, s, e, hook_words, style, opts.captions),
                             opts, (OUT_W, OUT_H), style)
        if cards:
            from . import edits
            ass = edits.add_cards(ass, [{**c, "t": local(c["t"]) + s} for c in cards if inside(c["t"])], s,
                                  font=style.get("title_font") or opts.font)
        (out / ass_name).write_text(ass, encoding="utf-8")
        if opts.upscale and upscaler is not None:
            if upscale_video(tmp, upscaler, cancel):  # the picture is now twice as big: same fractions, more pixels
                an = {**an, "W": an["W"] * 2, "H": an["H"] * 2}
        # one chain per stretch of the same layout, joined back together
        segments = _out_segments(plan, s, keeps)
        fps = probe_fps(tmp) or 30.0
        paths: dict = {}
        chains = []
        n = len(segments)
        for k, sg in enumerate(segments):
            spec = sg["spec"]
            cmd_file = None
            if _follows(spec):
                if cancel():
                    raise Cancelled()
                kind = spec["mode"]
                if kind not in paths:
                    paths[kind] = (reframe.camera_path(an, opts.subject, ignore_faces=kind == "action")["path"]
                                   if an.get("n") else [])
                zoom = _clamp(float((spec.get("frame") or {}).get("zoom") or 1.0), 1.0, 4.0)
                cmd_file = f"{cmd_name[:-4]}{k}.txt"
                (out / cmd_file).write_text(camera_commands(an, paths[kind], 0, 0, fps, sg["spans"], zoom,
                                                            f"crop@cam{k}"), encoding="utf-8")
            inp = "0:v" if n == 1 else f"i{k}"
            chains.append(seg_chain(spec, opts, an, inp, "base" if n == 1 else f"l{k}", k, cmd_file))
        if n > 1:
            split = f"[0:v]split={n}" + "".join(f"[s{k}]" for k in range(n))
            trims = [f"[s{k}]trim=start={sg['oa']:.4f}:end={sg['ob']:.4f},setpts=PTS-STARTPTS[i{k}]"
                     for k, sg in enumerate(segments)]
            join = "".join(f"[l{k}]" for k in range(n)) + f"concat=n={n}:v=1:a=0[base]"
            layout = ";".join([split, *trims, *chains, join])
        else:
            layout = chains[0]
        fontsdir = f":fontsdir={_filter_path(fonts, out)}" if fonts else ""
        subs = f"ass={ass_name}{fontsdir}" if (opts.captions or (title and opts.title) or opts.watermark or cards) else "null"
        specs = image_specs(opts, lambda rel: local(start + rel))
        spec = hook_emoji_spec(hook_emojis, style, out / f"_{stem}_emoji.png", bool(hook_words))
        if spec:
            specs.append(spec)
        images = [x for sp in specs for x in ("-loop", "1", "-i", str(sp["path"]))]
        zchain, top = motion.zoom_chain("base", pts, style.get("motion", "off"), fps, OUT_W, OUT_H)
        chain, top = image_chain(top, specs, 1)
        pchain, top = progress_chain(top, style, dur)
        graph = layout + "".join(";" + x for x in (zchain, chain, pchain) if x) + f";[{top}]{subs}[v]"
        amap = ["-map", "0:a?"]
        extra = []
        if bed is not None:
            k = 1 + len(specs)
            extra = ["-i", bed_name]
            graph += (f";[0:a][{k}:a]amix=inputs=2:duration=first:dropout_transition=0,volume=2[aout]"
                      if has_audio(tmp) else f";[{k}:a]anull[aout]")
            amap = ["-map", "[aout]"]
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", tmp.name, *images, *extra, "-filter_complex", graph,
               "-map", "[v]", *amap, "-shortest"]
        _encode(cmd, audio, opts, out_path, cancel)
    finally:
        tmp.unlink(missing_ok=True)
        (out / ass_name).unlink(missing_ok=True)
        (out / bed_name).unlink(missing_ok=True)
        (out / f"_{stem}_emoji.png").unlink(missing_ok=True)
        for f in out.glob(f"{cmd_name[:-4]}*.txt"):
            f.unlink(missing_ok=True)
    return out_path


# ----------------------------------------------------------------- X "headline post" version
X_W, X_H = 1080, 1350   # 4:5, the tallest shape X's feed shows in full


def x_layout(src_w: int, src_h: int, headline: str, style: dict) -> dict:
    """Where everything goes on the 1080x1350 X frame: the headline bar on top, the whole
    (bar-free) video under it, and the captions in the space left below (or over the video)."""
    size = styles.x_headline_size(headline)
    lines = styles.x_headline_lines(headline, size) if headline.strip() else 0
    head = _even(min(460, lines * size * 1.22 + 96)) if lines else 0
    zone_h = X_H - head
    k = min(X_W / src_w, zone_h / src_h)
    vw, vh = _even(src_w * k), _even(src_h * k)
    landscape = src_w >= src_h
    vy = head if landscape else head + (zone_h - vh) // 2
    band = X_H - (vy + vh)
    cap_y = vy + vh + band // 2 if band >= 200 else int(X_H - max(170, zone_h * 0.18))
    return {"head": head, "head_size": size, "vw": vw, "vh": vh, "vx": (X_W - vw) // 2, "vy": vy, "cap_y": cap_y}


def render_x_clip(src: Path, segs, start: float, end: float, headline: str, out_path: Path,
                  opts: RenderOptions, cancel: Callable[[], bool] = lambda: False,
                  style: Optional[dict] = None, captions: Optional[list] = None,
                  fonts: Optional[Path] = None, analysis: Optional[dict] = None) -> Path:
    """The X version of a clip: a 4:5 "headline post". The hook title sits in a bar on top
    (the campaign's hook title colours), the full uncropped video below it, the captions in the
    space under the video. Same cut, same captions and same clean-up cuts as the vertical clip."""
    out = out_path.parent
    out.mkdir(parents=True, exist_ok=True)
    style = style or styles.resolve_style()
    headline = styles.split_hook(headline)[1]  # the bar shows words only (no colour emojis in libass)
    s, e = max(0.0, start - opts.pad), end + opts.pad
    stem = out_path.stem
    tmp, ass_name = out / f"_{stem}_xcut.mp4", f"_{stem}_x.ass"
    fast = "ultrafast" if opts.preset == "ultrafast" else "veryfast"
    try:
        _run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{s:.2f}", "-i", src, "-t", f"{e - s:.2f}",
              "-c:v", "libx264", "-preset", fast, "-crf", "12", "-c:a", "aac", "-b:a", "256k", tmp], cancel)
        chunks = styles.effective_chunks(segs, s, e, style["words"], captions)
        words = [w for seg in segs for w in seg.get("words", [])]
        cuts = styles.cut_ranges(words, s, e, bool(style.get("cut_silence")), bool(style.get("cut_fillers")))
        if cuts:
            keeps = styles.keep_ranges(s, e, cuts)
            joined = out / f"_{stem}_xjoined.mp4"
            apply_cuts(tmp, [(a - s, b - s) for a, b in keeps], joined, cancel)
            joined.replace(tmp)
            chunks = styles.remap_chunks(chunks, s, keeps, bool(style.get("cut_fillers")))
            e = s + sum(b - a for a, b in keeps)
        W, H = reframe.probe_size(tmp)
        bars = (analysis or {}).get("bars") or {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}
        bx, by = int(bars["x"] * W) // 2 * 2, int(bars["y"] * H) // 2 * 2
        bw, bh = _even(min(W - bx, bars["w"] * W)), _even(min(H - by, bars["h"] * H))
        lay = x_layout(bw, bh, headline, style)
        (out / ass_name).write_text(with_watermark(styles.build_x_ass(chunks, s, e, headline, style, lay, opts.captions),
                                                   opts, (X_W, X_H), style), encoding="utf-8")
        bar = "0x" + str(style.get("title_bg") or "#FFFFFF").lstrip("#")
        graph = (f"[0:v]crop={bw}:{bh}:{bx}:{by},split[a][b];"
                 f"[a]scale=270:338:force_original_aspect_ratio=increase,crop=270:338,gblur=sigma=14,"
                 f"eq=brightness=-0.18,scale={X_W}:{X_H}[bg];"
                 f"[b]scale={lay['vw']}:{lay['vh']}:flags=lanczos[fg];"
                 f"[bg][fg]overlay={lay['vx']}:{lay['vy']},format=yuv420p[base]")
        top = "base"
        if lay["head"]:
            graph += f";[base]drawbox=x=0:y=0:w={X_W}:h={lay['head']}:color={bar}:t=fill[hd]"
            top = "hd"
        logo = logo_spec(opts)
        images = ["-loop", "1", "-i", str(logo["path"])] if logo else []
        if logo:
            lchain, top = image_chain(top, [logo], 1)
            graph += ";" + lchain
        fontsdir = f":fontsdir={_filter_path(fonts, out)}" if fonts else ""
        graph += f";[{top}]ass={ass_name}{fontsdir},setsar=1[v]"
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", tmp.name, *images, "-filter_complex", graph,
               "-map", "[v]", "-map", "0:a?", *(["-shortest"] if logo else [])]
        audio = ["-c:a", "aac", "-b:a", "192k", "-pix_fmt", "yuv420p", "-movflags", "+faststart"]
        _encode(cmd, audio, opts, out_path, cancel)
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
