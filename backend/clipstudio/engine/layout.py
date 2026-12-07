"""How a clip fills the 9:16 frame: render options, layouts, shot planning and the moving camera."""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Optional

from .. import motion, reframe
from .proc import OUT_H, OUT_W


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
    broll: list = field(default_factory=list)     # b-roll over the clip: finishing.clean_broll items + "path"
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
        pip = d["pip"]
        out["pip"] = {"shape": pip.get("shape") if pip.get("shape") in PIP_SHAPES else "rounded",
                      "pos": pip.get("pos") if pip.get("pos") in PIP_POS else "tr",
                      "size": _unit(pip.get("size") or 0.38, 0.2, 0.6)}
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
        # cutting: parts deleted by hand [[a, b]], split points, automatic cuts restored (a time in each)
        if isinstance(d.get("cuts"), list):
            cuts = []
            for c in d["cuts"][:300]:
                if isinstance(c, (list, tuple)) and len(c) == 2:
                    a, b = round(max(0.0, float(c[0])), 3), round(max(0.0, float(c[1])), 3)
                    if b - a >= 0.05:
                        cuts.append([a, b])
            out["cuts"] = sorted(cuts)
        if isinstance(d.get("joins"), list):
            from ..transitions import clean_joins
            out["joins"] = clean_joins(d["joins"])
        from ..finishing import clean as clean_finishing
        out.update(clean_finishing(d))
        for k in ("splits", "keep"):
            if isinstance(d.get(k), list):
                out[k] = sorted({round(max(0.0, float(x)), 3) for x in d[k][:300] if isinstance(x, (int, float))})
        sub = d.get("subject")
        if isinstance(sub, dict) and sub.get("t") is not None:
            out["subject"] = {"t": round(float(sub["t"]), 2), "x": _unit(sub.get("x", 0.5)), "y": _unit(sub.get("y", 0.5))}
    except (TypeError, ValueError):
        pass
    return out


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
        pip = {"shape": "rounded", "pos": "tr", "size": 0.38, **(opts.pip or {})}
        cam = opts.cam
        cxp, cyp = _clamp(float(cam["x"]), 0, 0.98), _clamp(float(cam["y"]), 0, 0.98)
        cw, ch = min(float(cam["w"]), 1 - cxp) * W, min(float(cam["h"]), 1 - cyp) * H
        bubble_w = _even(OUT_W * _clamp(float(pip["size"]), 0.2, 0.6))
        if pip["shape"] == "circle":
            side = min(cw, ch)
            ccx, ccy = cxp * W + (cw - side) / 2, cyp * H + (ch - side) / 2
            cw = ch = side
            bubble_h = bubble_w
            alpha = "if(lte(hypot(X-W/2\\,Y-H/2)\\,W/2-2)\\,255\\,0)"
        else:
            ccx, ccy = cxp * W, cyp * H
            bubble_h = _even(bubble_w * ch / cw)
            r = int(bubble_w * 0.08)
            alpha = (f"if(gt(abs(X-W/2)\\,W/2-{r})*gt(abs(Y-H/2)\\,H/2-{r})*"
                     f"gt(hypot(abs(X-W/2)-(W/2-{r})\\,abs(Y-H/2)-(H/2-{r}))\\,{r})\\,0\\,255)")
        m = 44
        ox = m if pip["pos"] in ("tl", "bl") else OUT_W - bubble_w - m
        oy = 200 if pip["pos"] in ("tl", "tr") else OUT_H - bubble_h - 420
        return (f"[{inp}]split=2[m{k}][w{k}];"
                f"[m{k}]crop={pw}:{ph}:{x}:{y},scale={OUT_W}:{OUT_H}:flags=lanczos{_sharpen(ph)},setsar=1[main{k}];"
                f"[w{k}]crop={_even(cw)}:{_even(ch)}:{int(ccx)}:{int(ccy)},scale={bubble_w}:{bubble_h}:flags=lanczos,"
                f"format=yuva420p,geq=lum='lum(X,Y)':cb='cb(X,Y)':cr='cr(X,Y)':a='{alpha}',setsar=1[bub{k}];"
                f"[main{k}][bub{k}]overlay={ox}:{oy}:format=auto,format=yuv420p[{out}]")
    if _follows(spec) and cmd_file:
        cw, ch = reframe.crop_size(an, _clamp(float(f.get("zoom") or 1.0), 1.0, 4.0))
        pw, ph = _even(cw * W), _even(ch * H)
        return (f"[{inp}]sendcmd=f={cmd_file},crop@cam{k}=w={pw}:h={ph}:x=0:y={int(bars['y'] * H)},"
                f"scale={OUT_W}:{OUT_H}:flags=lanczos{_sharpen(ph)},setsar=1[{out}]")
    x, y, pw, ph = fill_window(an, f)
    return f"[{inp}]crop={pw}:{ph}:{x}:{y},scale={OUT_W}:{OUT_H}:flags=lanczos{_sharpen(ph)},setsar=1[{out}]"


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
