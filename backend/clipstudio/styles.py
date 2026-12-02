"""Caption + hook title styles, caption text edits, and the .ass subtitle file they become.

A style is a flat dict (see DEFAULT_STYLE). Resolution order when rendering a clip:
preset "classic" < app settings < campaign style < the clip's own style.
The app's live preview draws the same dict with HTML, so keep both in sync.
"""
from __future__ import annotations

import re
import shutil
import struct
from pathlib import Path

OUT_W, OUT_H = 1080, 1920
BUNDLED_FONTS = Path(__file__).with_name("fonts")

DEFAULT_STYLE: dict = {
    "preset": "classic",
    # captions
    "font": "Archivo Black",
    "size": 86,
    "color": "#FFFFFF",
    "highlight": "#FFE500",     # colour of the word being spoken
    "highlight_mode": "color",  # color | none
    "outline_color": "#000000",
    "outline": 7,
    "shadow": 3,
    "box": False,               # translucent box behind each caption line
    "uppercase": True,
    "words": 3,                 # max words per caption line
    "position": 70,             # caption centre, % of the height from the top
    "animation": "pop",         # pop | none (spoken word pops in)
    # hook title
    "title_font": "Archivo Black",
    "title_size": 68,
    "title_color": "#000000",
    "title_bg": "#FFFFFF",
    "title_position": 14,       # % from the top
    "title_duration": 3.5,      # seconds
    # progress bar across the clip
    "progress": "none",         # none | top | bottom
    "progress_color": "#FFE500",
    "progress_height": 12,      # px on the 1080x1920 frame
}

PRESETS: dict[str, dict] = {
    "classic": {"label": "Classic"},
    "hormozi": {"label": "Hormozi", "font": "Poppins ExtraBold", "size": 92, "highlight": "#22E55E",
                "outline": 8, "shadow": 0, "words": 2, "position": 66},
    "beast": {"label": "Beast", "font": "Luckiest Guy", "size": 100, "highlight": "#FFE500",
              "outline": 10, "shadow": 4, "words": 2, "position": 62, "title_font": "Luckiest Guy"},
    "clean": {"label": "Clean", "font": "Poppins ExtraBold", "size": 76, "highlight_mode": "none",
              "uppercase": False, "outline": 0, "shadow": 6, "box": False, "words": 5, "position": 76,
              "animation": "none", "title_font": "Poppins ExtraBold"},
    "boxed": {"label": "Boxed", "font": "Poppins ExtraBold", "size": 76, "highlight": "#FFE500",
              "uppercase": False, "outline": 14, "outline_color": "#000000", "shadow": 0, "box": True,
              "words": 4, "position": 74, "animation": "none", "title_font": "Poppins ExtraBold"},
    "neon": {"label": "Neon", "font": "Bebas Neue", "size": 120, "highlight": "#22D3EE",
             "outline": 6, "shadow": 0, "words": 3, "position": 68, "title_font": "Bebas Neue",
             "title_size": 84},
    "comic": {"label": "Comic", "font": "Bangers", "size": 104, "color": "#FFE500", "highlight": "#FFFFFF",
              "outline": 9, "shadow": 5, "words": 3, "position": 66, "title_font": "Bangers"},
    "punchy": {"label": "Punchy", "font": "Anton", "size": 104, "highlight": "#F43F5E",
               "outline": 7, "shadow": 2, "words": 2, "position": 64, "title_font": "Anton"},
    "soft": {"label": "Soft", "font": "Lilita One", "size": 88, "highlight": "#F472B6",
             "uppercase": False, "outline": 7, "shadow": 2, "words": 3, "position": 70,
             "title_font": "Lilita One", "title_bg": "#F472B6", "title_color": "#FFFFFF"},
}

HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")


def preset_style(name: str) -> dict:
    p = {k: v for k, v in PRESETS.get(name, {}).items() if k != "label"}
    return {**DEFAULT_STYLE, **p, "preset": name if name in PRESETS else "classic"}


def clean_style(d: dict | None) -> dict:
    """Keep only known keys with sane values (a partial dict stays partial)."""
    out: dict = {}
    for k, v in (d or {}).items():
        if k not in DEFAULT_STYLE or v is None:
            continue
        base = DEFAULT_STYLE[k]
        try:
            if isinstance(base, bool):
                out[k] = bool(v)
            elif isinstance(base, int):
                lo, hi = {"size": (20, 220), "title_size": (20, 200), "outline": (0, 30), "shadow": (0, 20),
                          "words": (1, 8), "position": (5, 95), "title_position": (2, 60),
                          "progress_height": (4, 40)}.get(k, (0, 999))
                out[k] = max(lo, min(hi, int(round(float(v)))))
            elif isinstance(base, float):
                out[k] = max(0.0, min(30.0, float(v)))
            elif k in ("color", "highlight", "outline_color", "title_color", "title_bg", "progress_color"):
                if HEX.match(str(v)):
                    out[k] = str(v).upper()
            elif k == "highlight_mode":
                out[k] = v if v in ("color", "none") else "color"
            elif k == "progress":
                out[k] = v if v in ("none", "top", "bottom") else "none"
            elif k == "animation":
                out[k] = v if v in ("pop", "none") else "none"
            elif k == "preset":
                out[k] = v if v in PRESETS else "custom"
            else:
                out[k] = str(v)[:80]
        except (TypeError, ValueError):
            continue
    return out


def resolve_style(*layers: dict | None) -> dict:
    """Merge style layers, lowest first. A layer naming a preset restarts from that preset."""
    style = dict(DEFAULT_STYLE)
    for layer in layers:
        layer = clean_style(layer)
        if not layer:
            continue
        if layer.get("preset") in PRESETS and layer["preset"] != style.get("preset"):
            style = preset_style(layer["preset"])
        style.update(layer)
    return style


# ----------------------------------------------------------------- fonts
def _font_names(path: Path) -> tuple[str, str]:
    """(family, full name) from a TrueType/OpenType 'name' table, without extra libraries."""
    data = path.read_bytes()
    num = struct.unpack(">H", data[4:6])[0]
    for i in range(num):
        tag, _cs, off, _ln = struct.unpack(">4sIII", data[12 + 16 * i: 28 + 16 * i])
        if tag != b"name":
            continue
        _fmt, count, str_off = struct.unpack(">HHH", data[off:off + 6])
        names: dict[int, str] = {}
        for j in range(count):
            pid, eid, lid, nid, length, o = struct.unpack(">HHHHHH", data[off + 6 + 12 * j: off + 18 + 12 * j])
            if nid not in (1, 4, 16) or nid in names and pid != 3:
                continue
            raw = data[off + str_off + o: off + str_off + o + length]
            try:
                names[nid] = raw.decode("utf-16-be") if pid in (0, 3) else raw.decode("latin-1")
            except UnicodeDecodeError:
                continue
        family = names.get(16) or names.get(1) or path.stem
        return family, names.get(4) or family
    return path.stem, path.stem


def fonts_dir(home: Path) -> Path:
    """Folder handed to ffmpeg/libass: bundled fonts plus any the user dropped in."""
    d = home / "fonts"
    d.mkdir(parents=True, exist_ok=True)
    for f in BUNDLED_FONTS.glob("*.[ot]tf"):
        dest = d / f.name
        if not dest.exists() or dest.stat().st_size != f.stat().st_size:
            shutil.copy2(f, dest)
    return d


def list_fonts(home: Path) -> list[dict]:
    """[{name, file}] for the font picker. `name` is what goes in a style's font field."""
    out, seen = [], set()
    for f in sorted(fonts_dir(home).glob("*")):
        if f.suffix.lower() not in (".ttf", ".otf"):
            continue
        try:
            family, full = _font_names(f)
        except (OSError, struct.error):
            continue
        # libass matches the full name too; it's the only way to reach "Poppins ExtraBold"
        name = full if full != family and not full.endswith("Regular") else family
        if name not in seen:
            seen.add(name)
            out.append({"name": name, "file": f.name})
    return out


# ----------------------------------------------------------------- caption lines
def auto_chunks(segs, start: float, end: float, words_per_line: int) -> list[dict]:
    """Group the spoken words of [start, end] into caption lines: [{s, e, text, words}]."""
    words = [w for s in segs for w in s.get("words", []) if w["e"] > start and w["s"] < end]
    chunks, cur = [], []
    for i, w in enumerate(words):
        cur.append(w)
        gap = (words[i + 1]["s"] - w["e"]) if i + 1 < len(words) else 9
        if len(cur) >= words_per_line or re.search(r"[.?!,;:]$", w["w"]) or gap > 0.6:
            chunks.append(cur)
            cur = []
    if cur:
        chunks.append(cur)
    return [{"s": round(c[0]["s"], 2), "e": round(c[-1]["e"], 2), "text": " ".join(x["w"] for x in c),
             "words": [{"w": x["w"], "s": x["s"], "e": x["e"]} for x in c]} for c in chunks]


def _spread(text: str, s: float, e: float) -> list[dict]:
    parts = text.split()
    if not parts:
        return []
    step = max(0.05, (e - s) / len(parts))
    return [{"w": w, "s": round(s + i * step, 3), "e": round(s + (i + 1) * step, 3)} for i, w in enumerate(parts)]


def effective_chunks(segs, start: float, end: float, words_per_line: int,
                     edited: list[dict] | None) -> list[dict]:
    """Caption lines to show. Lines you edited win inside the span they cover; parts of the
    clip outside that span (after a trim) fall back to automatic lines."""
    auto = auto_chunks(segs, start, end, words_per_line)
    if not edited:
        return auto
    mine = []
    for c in edited:
        try:
            s, e, text = float(c["s"]), float(c["e"]), str(c.get("text", "")).strip()
        except (KeyError, TypeError, ValueError):
            continue
        if e <= start or s >= end or e <= s:
            continue
        # unchanged text keeps the real word timings, edited text is spread over the line
        same = next((a for a in auto if abs(a["s"] - s) < 0.05 and a["text"] == text), None)
        mine.append({"s": s, "e": e, "text": text, "words": same["words"] if same else _spread(text, s, e)})
    if not mine:
        return auto
    lo, hi = min(c["s"] for c in edited), max(c["e"] for c in edited)
    rest = [a for a in auto if (a["s"] + a["e"]) / 2 < lo or (a["s"] + a["e"]) / 2 > hi]
    return sorted([c for c in mine if c["text"]] + rest, key=lambda c: c["s"])


# ----------------------------------------------------------------- .ass output
def ass_color(hex_color: str, alpha: int = 0) -> str:
    h = hex_color.lstrip("#")
    return f"&H{alpha:02X}{h[4:6]}{h[2:4]}{h[0:2]}".upper()


def ass_t(sec: float) -> str:
    sec = max(0.0, sec)
    h, r = divmod(sec, 3600)
    m, s = divmod(r, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def ass_escape(t: str) -> str:
    return t.replace("\\", "").replace("{", "(").replace("}", ")")


def build_ass(chunks: list[dict], clip_start: float, clip_end: float, title: str, style: dict,
              captions: bool = True) -> str:
    st = style
    y = int(OUT_H * st["position"] / 100)
    ty = int(OUT_H * st["title_position"] / 100)
    border = 3 if st["box"] else 1
    back = ass_color(st["outline_color"], 0x60) if st["box"] else ass_color("#000000", 0x80)
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {OUT_W}
PlayResY: {OUT_H}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{st['font']},{st['size']},{ass_color(st['color'])},{ass_color(st['color'])},{ass_color(st['outline_color'], 0x60 if st['box'] else 0)},{back},0,0,0,0,100,100,0,0,{border},{st['outline']},{st['shadow']},5,60,60,0,1
Style: Hook,{st['title_font']},{st['title_size']},{ass_color(st['title_color'])},{ass_color(st['title_color'])},{ass_color(st['title_bg'])},{ass_color(st['title_bg'])},0,0,0,0,100,100,0,0,3,18,0,8,80,80,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    hl = ass_color(st["highlight"])
    base = ass_color(st["color"])
    pos = f"{{\\an5\\pos({OUT_W // 2},{y})}}"
    ev = []
    for c in (chunks if captions else []):
        ws = c["words"] or _spread(c["text"], c["s"], c["e"])
        for j, w in enumerate(ws):
            s = w["s"] - clip_start
            e = (ws[j + 1]["s"] if j + 1 < len(ws) else w["e"] + 0.15) - clip_start
            if e <= 0 or s >= clip_end - clip_start:
                continue
            parts = []
            for k, x in enumerate(ws):
                t = ass_escape(x["w"].upper() if st["uppercase"] else x["w"])
                if k == j and st["highlight_mode"] == "color":
                    pop = "\\fscx118\\fscy118\\t(0,90,\\fscx100\\fscy100)" if st["animation"] == "pop" else ""
                    parts.append(f"{{\\c{hl}{pop}}}{t}{{\\c{base}\\fscx100\\fscy100}}")
                else:
                    parts.append(t)
            ev.append(f"Dialogue: 0,{ass_t(s)},{ass_t(min(e, clip_end - clip_start))},Cap,,0,0,0,,{pos}{' '.join(parts)}")
    if title:
        ev.append(f"Dialogue: 1,{ass_t(0)},{ass_t(st['title_duration'])},Hook,,0,0,0,,"
                  f"{{\\an8\\pos({OUT_W // 2},{ty})}}{ass_escape(title)}")
    return header + "\n".join(ev) + "\n"
