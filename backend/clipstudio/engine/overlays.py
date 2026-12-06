"""Things drawn on top of the video: logo, images, progress bar, hook emojis, watermark."""
from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

from .. import emoji, styles
from .layout import RenderOptions, _clamp
from .proc import OUT_H, OUT_W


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
