"""Colour emojis as images, for the hook title (libass draws text only, without colour emojis).

Drawn with Pillow from the colour emoji font the computer already has (Segoe UI Emoji on
Windows, Noto Color Emoji on Linux, Apple Color Emoji on macOS). No downloads."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

FONT_CANDIDATES = [
    Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "seguiemj.ttf",
    Path("/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf"),
    Path("/usr/share/fonts/noto/NotoColorEmoji.ttf"),
    Path("/usr/share/fonts/google-noto-emoji/NotoColorEmoji.ttf"),
    Path("/System/Library/Fonts/Apple Color Emoji.ttc"),
]
# bitmap emoji fonts only come in one size: draw at it, then scale
BITMAP_SIZES = (109, 160, 136, 96, 64)


def font_path() -> Optional[Path]:
    return next((p for p in FONT_CANDIDATES if p.exists()), None)


def _font(path: Path, size: int):
    from PIL import ImageFont
    for s in (size, *BITMAP_SIZES):
        try:
            return ImageFont.truetype(str(path), s), s
        except OSError:
            continue
    return None, 0


def render_row(emojis: list[str], height: int, out: Path) -> Optional[Path]:
    """Draw the emojis side by side, `height` px tall, into a transparent PNG at `out`.
    None when there is no emoji font or Pillow (the hook then shows only its words)."""
    if not emojis:
        return None
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return None
    path = font_path()
    if path is None:
        return None
    font, size = _font(path, height)
    if font is None:
        return None
    tiles = []
    for e in emojis:
        im = Image.new("RGBA", (size * 3, size * 2), (0, 0, 0, 0))
        try:
            ImageDraw.Draw(im).text((size // 2, size // 3), e, font=font, embedded_color=True)
        except (OSError, ValueError):
            continue
        box = im.getbbox()
        if box:
            tile = im.crop(box)
            k = height / tile.height
            tiles.append(tile.resize((max(1, round(tile.width * k)), height), Image.LANCZOS))
    if not tiles:
        return None
    gap = height // 6
    row = Image.new("RGBA", (sum(t.width for t in tiles) + gap * (len(tiles) - 1), height), (0, 0, 0, 0))
    x = 0
    for t in tiles:
        row.paste(t, (x, 0), t)
        x += t.width + gap
    out.parent.mkdir(parents=True, exist_ok=True)
    row.save(out)
    return out
