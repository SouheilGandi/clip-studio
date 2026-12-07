"""Finishing touches on one clip: speed and volume of a piece, freeze frames, text boxes,
colour, and the original sound (mute, voice clean-up).

Per-clip settings live in the clip layout (they belong to that clip only):
    speeds   [{t, k}]   the piece (between split points) holding source time t plays k times as fast (0.5-2)
    volumes  [{t, k}]   that piece's original sound at k (0-2, 1 = as recorded)
    freezes  [{t, d}]   the picture holds still for d seconds at source time t
    mute     bool       no original sound (music and sound effects stay)
    texts    [{text, x, y, size, color, bg, font, s, e}]  text boxes; x, y = centre (0-1),
             s / e = seconds from the clip start (like images), None = the whole clip
    broll    [{file, s, e, mode, x, y, w, from}]  b-roll: a video or picture from the app's assets
             over the clip from s to e (seconds from the clip start); mode "full" fills the frame,
             "window" is a small box with centre x, y and width w (0-1); `from` = where the
             b-roll video starts. Its own sound is not used; it gets the clip's colour.
Campaign-wide settings live in the caption style (styles.DEFAULT_STYLE): brightness, contrast,
saturation (-100..100), color_filter, voice_clean.

The app's live preview mirrors the colour maths (lib/finishing.ts): keep them in sync.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

FILTERS = ("none", "warm", "cool", "bw", "vivid", "vintage")
SPEED_MIN, SPEED_MAX = 0.5, 2.0
VOL_MAX = 2.0
FREEZE_MAX = 5.0
TEXT_MAX = 12
BROLL_MAX = 12
VIDEO_TYPES = {".mp4": "video/mp4", ".mov": "video/quicktime", ".m4v": "video/mp4", ".webm": "video/webm",
               ".mkv": "video/x-matroska"}


def _num(v, lo: float, hi: float, default: float) -> float:
    try:
        return min(hi, max(lo, float(v)))
    except (TypeError, ValueError):
        return default


def clean(d: dict) -> dict:
    """The finishing keys of a layout dict from the app, checked (only the ones present)."""
    out: dict = {}
    for key, lo, hi in (("speeds", SPEED_MIN, SPEED_MAX), ("volumes", 0.0, VOL_MAX)):
        if isinstance(d.get(key), list):
            items = {}
            for x in d[key][:200]:
                if isinstance(x, dict) and x.get("t") is not None:
                    t = round(_num(x["t"], 0, 1e7, 0), 3)
                    items[t] = round(_num(x.get("k"), lo, hi, 1.0), 2)
            out[key] = [{"t": t, "k": k} for t, k in sorted(items.items()) if k != 1.0]
    if isinstance(d.get("freezes"), list):
        fr = {}
        for x in d["freezes"][:50]:
            if isinstance(x, dict) and x.get("t") is not None:
                fr[round(_num(x["t"], 0, 1e7, 0), 3)] = round(_num(x.get("d"), 0.2, FREEZE_MAX, 1.0), 2)
        out["freezes"] = [{"t": t, "d": dd} for t, dd in sorted(fr.items())]
    if d.get("mute") is not None:
        out["mute"] = bool(d["mute"])
    if isinstance(d.get("texts"), list):
        texts = []
        for x in d["texts"][:TEXT_MAX]:
            if not isinstance(x, dict) or not str(x.get("text") or "").strip():
                continue
            t = {"text": str(x["text"]).strip()[:200],
                 "x": round(_num(x.get("x"), 0, 1, 0.5), 4), "y": round(_num(x.get("y"), 0, 1, 0.5), 4),
                 "size": int(_num(x.get("size"), 20, 200, 64)),
                 "color": _hex(x.get("color"), "#FFFFFF"), "bg": _hex(x.get("bg"), "") if x.get("bg") else "",
                 "font": str(x.get("font") or "")[:80],
                 "s": None if x.get("s") in (None, "") else round(_num(x["s"], 0, 1e6, 0), 2),
                 "e": None if x.get("e") in (None, "") else round(_num(x["e"], 0, 1e6, 0), 2)}
            texts.append(t)
        out["texts"] = texts
    if isinstance(d.get("broll"), list):
        out["broll"] = clean_broll(d["broll"])
    return out


def clean_broll(items: list) -> list[dict]:
    out = []
    for x in items[:BROLL_MAX]:
        if not isinstance(x, dict) or not x.get("file"):
            continue
        s = round(_num(x.get("s"), 0, 1e6, 0), 2)
        e = round(_num(x.get("e"), 0, 1e6, s + 3), 2)
        if e - s < 0.2:
            continue
        out.append({"file": Path(str(x["file"])).name, "s": s, "e": e,
                    "mode": "window" if x.get("mode") == "window" else "full",
                    "x": round(_num(x.get("x"), 0, 1, 0.5), 4), "y": round(_num(x.get("y"), 0, 1, 0.3), 4),
                    "w": round(_num(x.get("w"), 0.15, 1, 0.45), 4),
                    "from": round(_num(x.get("from"), 0, 1e6, 0), 2)})
    return sorted(out, key=lambda b: b["s"])


def is_video(path) -> bool:
    return Path(str(path)).suffix.lower() in VIDEO_TYPES


def broll_chain(top: str, items: list[dict], to_out: Callable[[float], float], dur: float, first_input: int,
                colour: str, size: tuple[int, int], origin: tuple[int, int] = (0, 0)) -> tuple[list[str], str, str]:
    """ffmpeg inputs and filter_complex text that lay each b-roll (with "path") over [top].
    Returns (input args, chain, new top). A short b-roll video loops to fill its time."""
    fw, fh = size
    ox, oy = origin   # where the video area starts in the frame (the X version has a headline bar)
    args: list[str] = []
    parts: list[str] = []
    cur, n = top, first_input
    for i, b in enumerate(items):
        p = b.get("path")
        if not p or not Path(p).exists():
            continue
        a, z = max(0.0, to_out(float(b["s"]))), min(dur, to_out(float(b["e"])))
        if z - a < 0.1:
            continue
        ln = z - a
        if is_video(p):
            args += ["-stream_loop", "-1", "-ss", f"{float(b.get('from') or 0):.3f}", "-t", f"{ln:.3f}", "-i", str(p)]
        else:
            args += ["-loop", "1", "-t", f"{ln:.3f}", "-i", str(p)]
        if b.get("mode") == "window":
            w = max(16, int(fw * float(b["w"]))) // 2 * 2
            fit = f"scale={w}:-2"
            x, y = f"{ox + float(b['x']) * fw:.0f}-w/2", f"{oy + float(b['y']) * fh:.0f}-h/2"
        else:
            fit = f"scale={fw}:{fh}:force_original_aspect_ratio=increase,crop={fw}:{fh}"
            x, y = str(ox), str(oy)
        col = f",{colour}" if colour else ""
        parts.append(f"[{n}:v]{fit},setsar=1{col},format=yuv420p,setpts=PTS-STARTPTS+{a:.3f}/TB[br{i}]")
        parts.append(f"[{cur}][br{i}]overlay=x={x}:y={y}:eof_action=pass:enable='between(t,{a:.3f},{z:.3f})'[bo{i}]")
        cur, n = f"bo{i}", n + 1
    return args, ";".join(parts), cur


def _hex(v, default: str) -> str:
    s = str(v or "")
    return s.upper() if len(s) == 7 and s.startswith("#") and all(c in "0123456789abcdefABCDEF" for c in s[1:]) else default


# ----------------------------------------------------------------- timeline
def pieces(start: float, end: float, splits: Optional[list]) -> list[tuple[float, float]]:
    pts = [start, *sorted(float(t) for t in (splits or []) if start + 0.05 < float(t) < end - 0.05), end]
    return list(zip(pts[:-1], pts[1:]))


def piece_values(start: float, end: float, splits: Optional[list], items: Optional[list]) -> list[tuple[float, float, float]]:
    """[(a, b, k)] for each piece that has a value (speeds / volumes), in source seconds."""
    out = []
    for a, b in pieces(start, end, splits):
        hit = next((x for x in items or [] if a <= float(x["t"]) <= b), None)
        if hit and float(hit["k"]) != 1.0:
            out.append((a, b, float(hit["k"])))
    return out


def out_ranges(a: float, b: float, keeps: Optional[list], s: float, local: Callable[[float], float]) -> list[tuple[float, float]]:
    """Source range [a, b] on the output timeline (it can be split by cut parts)."""
    spans = keeps or [(s, 1e9)]
    out = []
    for ka, kb in spans:
        x, y = max(a, ka), min(b, kb)
        if y - x > 0.01:
            out.append((local(x), local(y)))
    return out


# ----------------------------------------------------------------- colour
def color_filter(style: dict) -> str:
    """ffmpeg filters for the style's colour settings ("" = none)."""
    b = int(style.get("brightness") or 0)
    c = int(style.get("contrast") or 0)
    sat = int(style.get("saturation") or 0)
    parts = []
    if b or c or sat:
        parts.append(f"eq=brightness={b / 100 * 0.25:.3f}:contrast={1 + c / 100 * 0.5:.3f}:saturation={1 + sat / 100:.3f}")
    f = style.get("color_filter") or "none"
    parts.append({"warm": "colorbalance=rs=0.08:gs=0.02:bs=-0.08:rm=0.05:bm=-0.05",
                  "cool": "colorbalance=rs=-0.06:bs=0.08:rm=-0.04:bm=0.06",
                  "bw": "hue=s=0",
                  "vivid": "eq=saturation=1.35:contrast=1.08",
                  "vintage": "curves=preset=vintage",
                  "none": ""}.get(f, ""))
    return ",".join(p for p in parts if p)


# ----------------------------------------------------------------- sound
def audio_filter(layout: dict, style: dict, vols_out: list[tuple[float, float, float]]) -> str:
    """ffmpeg audio filters for the clip's original sound ("" = as it is)."""
    if layout.get("mute"):
        return "volume=0"
    parts = []
    if style.get("voice_clean"):
        parts.append("highpass=f=80,afftdn=nf=-25,dynaudnorm=f=150:g=15")
    if vols_out:
        expr = "+".join(f"between(t,{a:.3f},{b:.3f})*{k - 1:.3f}" for a, b, k in vols_out)
        parts.append(f"volume='1+{expr}':eval=frame")
    return ",".join(parts)


# ----------------------------------------------------------------- text boxes
def add_texts(ass: str, texts: list[dict], to_out: Callable[[float], float], dur: float, size: tuple[int, int],
              default_font: str) -> str:
    """Add the clip's text boxes to its .ass file."""
    from .styles import ass_color, ass_escape, ass_t
    if not texts:
        return ass
    fw, fh = size
    styles_, lines = [], []
    for i, t in enumerate(texts):
        font = t.get("font") or default_font
        boxed = bool(t.get("bg"))
        back = ass_color(t["bg"]) if boxed else "&H00000000"
        outline = ass_color(t["bg"]) if boxed else "&H00000000"
        styles_.append(f"Style: Tx{i},{font},{int(t['size'])},{ass_color(t['color'])},{ass_color(t['color'])},"
                       f"{outline},{back},0,0,0,0,100,100,0,0,{3 if boxed else 1},{14 if boxed else 4},"
                       f"{0 if boxed else 2},5,40,40,0,1")
        a = 0.0 if t.get("s") is None else max(0.0, to_out(float(t["s"])))
        b = dur if t.get("e") is None else min(dur, to_out(float(t["e"])))
        if b - a < 0.05:
            continue
        pos = r"{\an5\pos(%d,%d)}" % (round(t["x"] * fw), round(t["y"] * fh))
        lines.append(f"Dialogue: 4,{ass_t(a)},{ass_t(b)},Tx{i},,0,0,0,,{pos}{ass_escape(t['text'])}")
    ass = ass.replace("\n\n[Events]", "\n" + "\n".join(styles_) + "\n\n[Events]", 1)
    return ass.rstrip("\n") + "\n" + "\n".join(lines) + "\n"


# ----------------------------------------------------------------- speed + freeze pass
def retime(video: Path, out: Path, speeds: list[tuple[float, float, float]], freezes: list[tuple[float, float]],
           encoder: list[str], run: Callable, fps: float, audio: bool) -> None:
    """Play stretches [(a, b, k)] (output seconds) k times as fast and hold the picture for d
    seconds at each freeze (t, d), as one last pass over the finished clip (captions and
    images move with the picture)."""
    from .engine.proc import probe_duration
    dur = probe_duration(video)
    cuts = sorted({0.0, dur, *[x for a, b, _k in speeds for x in (a, b)], *[t for t, _d in freezes]})
    cuts = [c for c in cuts if 0 <= c <= dur]
    segs: list[tuple[str, float, float, float]] = []   # (kind, a, b or d, k)
    for a, b in zip(cuts[:-1], cuts[1:]):
        for t, d in freezes:
            if abs(t - a) < 1e-6:
                segs.append(("hold", a, d, 1.0))
        if b - a > 0.02:
            k = next((kk for x, y, kk in speeds if x <= a + 1e-6 and b <= y + 1e-6), 1.0)
            segs.append(("play", a, b, k))
    for t, d in freezes:
        if abs(t - dur) < 1e-6:
            segs.append(("hold", max(0.0, dur - 1 / fps), d, 1.0))
    g, labels = [], []
    for i, (kind, a, b, k) in enumerate(segs):
        if kind == "play":
            g.append(f"[0:v]trim=start={a:.3f}:end={b:.3f},setpts=(PTS-STARTPTS)/{k:.4f},fps={fps:.4f}[v{i}]")
            if audio:
                g.append(f"[0:a]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS,atempo={k:.4f},"
                         f"aresample=48000,aformat=channel_layouts=stereo[a{i}]")
        else:
            g.append(f"[0:v]trim=start={a:.3f}:end={a + 1 / fps:.4f},setpts=PTS-STARTPTS,"
                     f"tpad=stop_mode=clone:stop_duration={b:.3f},fps={fps:.4f}[v{i}]")
            if audio:
                g.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={b + 1 / fps:.4f}[a{i}]")
        labels.append(f"[v{i}]" + (f"[a{i}]" if audio else ""))
    g.append("".join(labels) + f"concat=n={len(segs)}:v=1:a={1 if audio else 0}[v]" + ("[a]" if audio else ""))
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(video), "-filter_complex", ";".join(g), "-map", "[v]",
         *(["-map", "[a]", "-c:a", "aac", "-b:a", "192k"] if audio else []), *encoder,
         "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)])
