"""Caption + hook title styles, caption text edits, and the .ass subtitle file they become.

A style is a flat dict (see DEFAULT_STYLE). Resolution order when rendering a clip:
preset "classic" < app settings < campaign style < the clip's own style.
The app's live preview draws the same dict with HTML, so keep both in sync.
"""
from __future__ import annotations

import math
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
    # clean-up cuts (made on export, skipped in the live preview)
    "cut_silence": False,       # cut pauses longer than SILENCE_GAP
    "cut_fillers": False,       # cut um / uh / euh...
    "silence_strength": "gentle",
    # joins (transitions.py): how pause / filler cuts look, and the transition on parts you deleted
    "jump_style": "zoom",          # zoom (switch zoom at each jump cut) | cut | fade
    "join_transition": "cut",      # transitions.NAMES
    # colour and sound of the picture (finishing.py)
    "brightness": 0,               # -100..100
    "contrast": 0,                 # -100..100
    "saturation": 0,               # -100..100
    "color_filter": "none",        # finishing.FILTERS
    "voice_clean": False,          # take out hum / background noise and even out the voice  # which pauses count: gentle (over 1 s) | normal (0.6 s) | tight (0.4 s)
    # motion & sound (motion.py), made on export, played live in the preview
    "motion": "off",            # zoom punches on the big moments: off | subtle | strong
    "sfx": "whoosh",            # sound on each zoom punch: off | whoosh | impact | pop
    "sfx_volume": 60,           # 0-100
    "music": "",                # background music: "" none | "random" | a file in <home>/music
    "music_volume": 20,         # 0-100 (about level 2 of 10: under the voices)
    "music_duck": True,         # music gets quieter while someone talks
}

# silence_strength -> (a pause longer than this is cut, breathing room kept on each side of the cut)
SILENCE = {"gentle": (1.0, 0.25), "normal": (0.6, 0.2), "tight": (0.4, 0.15)}
SILENCE_GAP, CUT_MARGIN = SILENCE["normal"]
LOUD_HOP = 0.05     # loudness envelope step (s) used to check that a pause is really quiet
FILLERS = {"um", "umm", "uh", "uhh", "uhm", "erm", "er", "hmm", "hm", "mm", "mhm", "euh", "heu", "ehh"}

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
                          "progress_height": (4, 40), "sfx_volume": (0, 100),
                          "music_volume": (0, 100), "brightness": (-100, 100), "contrast": (-100, 100),
                          "saturation": (-100, 100)}.get(k, (0, 999))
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
            elif k == "color_filter":
                from .finishing import FILTERS
                out[k] = v if v in FILTERS else "none"
            elif k == "jump_style":
                out[k] = v if v in ("zoom", "cut", "fade") else "zoom"
            elif k == "join_transition":
                from .transitions import NAMES
                out[k] = v if v in NAMES else "cut"
            elif k == "silence_strength":
                out[k] = v if v in SILENCE else "gentle"
            elif k == "motion":
                out[k] = v if v in ("off", "subtle", "strong") else "off"
            elif k == "sfx":
                out[k] = v if v in ("off", "whoosh", "impact", "pop") else "off"
            elif k == "music":
                out[k] = Path(str(v)).name[:200] if v else ""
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


def ass_scale(path: Path) -> float:
    """Font size in the app's preview (CSS px, the em) per point of .ass font size. libass makes
    a font's whole line (OS/2 winAscent + winDescent, else hhea) as tall as the .ass size, so
    text there is smaller than a CSS font of the same size: by 0.74 for Archivo Black."""
    data = path.read_bytes()
    num = struct.unpack(">H", data[4:6])[0]
    tables = {}
    for i in range(num):
        tag, _cs, off, _ln = struct.unpack(">4sIII", data[12 + 16 * i: 28 + 16 * i])
        tables[tag] = off
    upm = struct.unpack(">H", data[tables[b"head"] + 18: tables[b"head"] + 20])[0]
    line = 0
    if b"OS/2" in tables:
        o = tables[b"OS/2"]
        line = sum(struct.unpack(">HH", data[o + 74: o + 78]))
    if not line and b"hhea" in tables:
        h = tables[b"hhea"]
        asc, desc = struct.unpack(">hh", data[h + 4: h + 8])
        line = asc - desc
    return round(upm / line, 4) if upm and line > 0 else 1.0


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
            try:
                scale = ass_scale(f)
            except (OSError, struct.error, KeyError):
                scale = 1.0
            out.append({"name": name, "file": f.name, "scale": scale})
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


# ----------------------------------------------------------------- clean-up cuts
def is_filler(word: str) -> bool:
    return re.sub(r"[^\w]", "", word.lower()) in FILLERS


def percentile(v: list[float], p: float) -> float:
    """numpy's default (linear) percentile, written out so the app's preview computes the same."""
    xs = sorted(v)
    k = (len(xs) - 1) * p / 100
    f = int(k)
    c = min(f + 1, len(xs) - 1)
    return xs[f] + (xs[c] - xs[f]) * (k - f)


def quiet_level(loud: dict | None, start: float, end: float) -> float | None:
    """Loudness (dB) under which the audio of [start, end] counts as a pause, from its envelope
    {t0, hop, db} (motion.loud_grid). None when the audio can't tell speech from pauses (flat
    music, noise, too short): then only the words decide."""
    if not loud or not loud.get("db"):
        return None
    t0, hop, db = float(loud["t0"]), float(loud["hop"]), loud["db"]
    i0 = max(0, math.ceil(round((start - t0) / hop, 6)))
    i1 = min(len(db), math.floor(round((end - t0) / hop, 6)))
    frames = db[i0:i1]
    if len(frames) < 10:
        return None
    lo, hi = percentile(frames, 10), percentile(frames, 95)
    if hi - lo < 12:
        return None
    return lo + 0.35 * (hi - lo)


def quiet_runs(loud: dict, a: float, b: float, thr: float) -> list[tuple[float, float]]:
    """The stretches of [a, b] where the audio really is quiet (below thr). A sound of 0.1 s or
    less inside a pause (a click, a breath) doesn't break it; anything longer (a laugh, a word
    the transcript missed) does, so it is kept."""
    t0, hop, db = float(loud["t0"]), float(loud["hop"]), loud["db"]
    i0 = max(0, math.ceil(round((a - t0) / hop, 6)))
    i1 = min(len(db), math.floor(round((b - t0) / hop, 6)))
    if i1 <= i0:
        return []
    quiet = [db[i] < thr for i in range(i0, i1)]
    n = len(quiet)
    i = 0
    while i < n:  # fill short loud blips between quiet frames
        if not quiet[i]:
            j = i
            while j < n and not quiet[j]:
                j += 1
            if 0 < i and j < n and j - i <= 2:
                for k in range(i, j):
                    quiet[k] = True
            i = j
        else:
            i += 1
    runs, i = [], 0
    while i < n:
        if quiet[i]:
            j = i
            while j < n and quiet[j]:
                j += 1
            runs.append((t0 + (i0 + i) * hop, t0 + (i0 + j) * hop))
            i = j
        else:
            i += 1
    return runs


def _merge(cuts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    merged: list[tuple[float, float]] = []
    for a, b in sorted(cuts):
        if merged and a <= merged[-1][1] + 0.05:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


def cut_ranges(words: list[dict], start: float, end: float, silence: bool, fillers: bool,
               strength: str = "gentle", loud: dict | None = None) -> list[tuple[float, float]]:
    """Parts of [start, end] to remove: filler words and/or long pauses (with some breathing
    room kept around speech). With the audio's loudness envelope `loud`, a pause is only cut
    where the audio is really quiet: transcripts often end a word before its sound does, and
    miss laughs. The app's live preview computes the same thing (lib/captions.ts)."""
    if not (silence or fillers):
        return []
    ws = sorted((w for w in words if w["e"] > start and w["s"] < end), key=lambda w: w["s"])
    cuts: list[tuple[float, float]] = []
    if fillers:
        cuts += [(w["s"], w["e"]) for w in ws if is_filler(w["w"])]
        ws = [w for w in ws if not is_filler(w["w"])]
    if silence:
        gap, margin = SILENCE.get(strength) or SILENCE["gentle"]
        thr = quiet_level(loud, start, end)
        prev_end = start
        for w in ws + [{"s": end, "e": end}]:
            gap_s, gap_e = prev_end, w["s"]
            if gap_e - gap_s > gap:
                runs = quiet_runs(loud, gap_s, gap_e, thr) if thr is not None else [(gap_s, gap_e)]
                for a, b in runs:
                    if b - a <= gap:
                        continue
                    lead = 0 if gap_s == start and a <= start + LOUD_HOP else margin  # no room needed at the clip edges
                    trail = 0 if gap_e == end and b >= end - LOUD_HOP else margin
                    cuts.append((a + lead, b - trail))
            prev_end = max(prev_end, w["e"])
    clipped = ((max(start, a), min(end, b)) for a, b in cuts)
    merged = _merge([(a, b) for a, b in clipped if b - a >= 0.08])  # clamp first, then drop slivers (as the preview)
    # never cut the whole clip
    if sum(b - a for a, b in merged) > (end - start) - 1:
        return []
    return [(round(a, 3), round(b, 3)) for a, b in merged]


def clip_cuts(words: list[dict], start: float, end: float, style: dict, loud: dict | None = None,
              manual: list | None = None, keep: list | None = None) -> list[tuple[float, float]]:
    """Everything cut out of [start, end]: the automatic clean-up cuts (minus the ones you
    restored: `keep` holds a time inside each) and the parts you deleted yourself (`manual`)."""
    auto = cut_ranges(words, start, end, bool(style.get("cut_silence")), bool(style.get("cut_fillers")),
                      style.get("silence_strength") or "gentle", loud)
    if keep:
        auto = [(a, b) for a, b in auto if not any(a - 0.05 <= float(t) <= b + 0.05 for t in keep)]
    man = [(max(start, float(a)), min(end, float(b))) for a, b in (manual or [])]
    man = [(a, b) for a, b in man if b - a >= 0.05]
    merged = _merge(auto + man)
    if sum(b - a for a, b in merged) > (end - start) - 1:
        merged = _merge(man)  # too much: your own cuts win
        if sum(b - a for a, b in merged) > (end - start) - 1:
            return []
    return [(round(a, 3), round(b, 3)) for a, b in merged]


def keep_ranges(start: float, end: float, cuts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    out, cur = [], start
    for a, b in cuts:
        if a > cur:
            out.append((cur, a))
        cur = max(cur, b)
    if end > cur:
        out.append((cur, end))
    return out


def remap_time(t: float, start: float, keeps: list[tuple[float, float]]) -> float:
    """Where source time t lands in the cut clip (as an absolute time from `start`). A time
    inside a cut snaps to the cut point."""
    acc = 0.0
    for a, b in keeps:
        if t < a:
            return start + acc
        if t <= b:
            return start + acc + (t - a)
        acc += b - a
    return start + acc


def remap_chunks(chunks: list[dict], start: float, keeps: list[tuple[float, float]], drop_fillers: bool) -> list[dict]:
    """Caption lines moved onto the cut clip's timeline; cut filler words and words in a part
    you deleted disappear."""
    out = []

    gaps = [(keeps[i][1], keeps[i + 1][0]) for i in range(len(keeps) - 1)]
    if keeps and keeps[0][0] > start + 0.01:
        gaps.append((start, keeps[0][0]))

    def shown(w: dict) -> bool:
        mid = (w["s"] + w["e"]) / 2
        return not any(a < mid < b for a, b in gaps)

    for c in chunks:
        ws = c.get("words") or _spread(c["text"], c["s"], c["e"])
        kept = [w for w in ws if not (drop_fillers and is_filler(w["w"])) and shown(w)]
        if not kept:
            continue
        nw = [{"w": w["w"], "s": remap_time(w["s"], start, keeps), "e": remap_time(w["e"], start, keeps)} for w in kept]
        text = c["text"] if len(kept) == len(ws) else " ".join(w["w"] for w in kept)
        out.append({"s": nw[0]["s"], "e": max(nw[-1]["e"], nw[0]["s"] + 0.05), "text": text, "words": nw})
    return out


# ----------------------------------------------------------------- hook emojis
# libass can't draw colour emojis, so the hook title's emojis are drawn as an image (emoji.py)
# in a row above the hook box, and the box itself shows only the words.
def _is_emoji_base(cp: int) -> bool:
    return (0x1F000 <= cp <= 0x1FAFF or 0x2600 <= cp <= 0x27BF or 0x2B00 <= cp <= 0x2BFF
            or 0x2300 <= cp <= 0x23FF or cp in (0x00A9, 0x00AE, 0x203C, 0x2049, 0x2122, 0x2139, 0x3030, 0x303D))


def split_hook(title: str) -> tuple[list[str], str]:
    """(emojis, words) of a hook title: "🦐⭐ Fitness" -> (["🦐", "⭐"], "Fitness")."""
    emojis, rest, i, t = [], [], 0, title or ""
    while i < len(t):
        cp = ord(t[i])
        if not _is_emoji_base(cp):
            rest.append(t[i])
            i += 1
            continue
        j = i + 1
        while j < len(t):
            c = ord(t[j])
            if c in (0xFE0F, 0x20E3) or 0x1F3FB <= c <= 0x1F3FF or 0xE0020 <= c <= 0xE007F:
                j += 1
            elif c == 0x200D and j + 1 < len(t):
                j += 2
            elif 0x1F1E6 <= cp <= 0x1F1FF and 0x1F1E6 <= c <= 0x1F1FF and j == i + 1:
                j += 1  # flag: two regional letters
            else:
                break
        emojis.append(t[i:j])
        i = j
    return emojis, re.sub(r"\s+", " ", "".join(rest)).strip()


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
    """Text safe inside one ASS event line: no override tags, no line breaks."""
    t = " ".join(t.splitlines())
    return t.replace("\\", "").replace("{", "(").replace("}", ")")


def build_ass(chunks: list[dict], clip_start: float, clip_end: float, title: str, style: dict,
              captions: bool = True, size: tuple[int, int] = (OUT_W, OUT_H)) -> str:
    st = style
    fw, fh = size
    y = int(fh * st["position"] / 100)
    ty = int(fh * st["title_position"] / 100)
    border = 3 if st["box"] else 1
    back = ass_color(st["outline_color"], 0x60) if st["box"] else ass_color("#000000", 0x80)
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {fw}
PlayResY: {fh}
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
    pos = f"{{\\an5\\pos({fw // 2},{y})}}"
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
                  f"{{\\an8\\pos({fw // 2},{ty})}}{ass_escape(title)}")
    return header + "\n".join(ev) + "\n"


def add_watermark(ass: str, text: str, opacity: float = 0.35, size: float = 0.022, position: str = "bottom",
                  frame: tuple[int, int] = (OUT_W, OUT_H), font: str = "Arial") -> str:
    """Add a small text watermark (shown the whole clip) to an .ass file. `size` is the text
    height as a fraction of the frame height, `position` bottom | top (centred)."""
    text = (text or "").strip()
    if not text:
        return ass
    fw, fh = frame
    px = max(14, int(fh * size))
    alpha = max(0, min(255, round((1 - max(0.05, min(1.0, opacity))) * 255)))
    y = int(fh * (0.86 if position != "top" else 0.045))
    style = (f"Style: Wm,{font},{px},&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,1,0,1,"
             f"{max(1, px // 14)},0,5,40,40,0,1")
    ass = ass.replace("\n\n[Events]", f"\n{style}\n\n[Events]", 1)
    return ass.rstrip("\n") + (f"\nDialogue: 2,{ass_t(0)},9:59:59.00,Wm,,0,0,0,,"
                                f"{{\\an5\\pos({fw // 2},{y})\\alpha&H{alpha:02X}&}}{ass_escape(text)}\n")


# ----------------------------------------------------------------- X "headline post" (.ass)
X_TEXT_W = 960        # usable width of the headline bar (1080 minus margins)
X_CHAR_W = 0.6        # average character width of the bold title fonts, in font sizes


def x_headline_size(headline: str) -> int:
    n = len((headline or "").strip())
    return 66 if n <= 32 else 58 if n <= 64 else 50


def x_headline_lines(headline: str, size: int) -> int:
    """How many lines the headline wraps to (greedy, like libass), so the bar fits it."""
    per_line = max(8, int(X_TEXT_W / (size * X_CHAR_W)))
    lines, cur = 1, 0
    for w in (headline or "").split():
        need = len(w) if cur == 0 else cur + 1 + len(w)
        if need > per_line and cur:
            lines, cur = lines + 1, len(w)
        else:
            cur = need
    return lines


def build_x_ass(chunks: list[dict], clip_start: float, clip_end: float, headline: str, style: dict,
                lay: dict, captions: bool = True) -> str:
    """Subtitles for the 1080x1350 X frame: captions centred at lay["cap_y"] (a bit smaller
    than on the vertical clip) and the headline, shown the whole clip, in the bar on top."""
    w, h = 1080, 1350
    cap = {**style, "size": max(40, int(style["size"] * 0.8)), "position": lay["cap_y"] / h * 100}
    body = build_ass(chunks, clip_start, clip_end, "", cap, captions, size=(w, h))
    if not headline.strip() or not lay["head"]:
        return body
    head_style = (f"Style: Head,{style['title_font']},{lay['head_size']},{ass_color(style['title_color'])},"
                  f"{ass_color(style['title_color'])},{ass_color(style['title_bg'])},{ass_color(style['title_bg'])},"
                  f"0,0,0,0,100,100,0,0,1,0,0,5,60,60,0,1\n")
    body = body.replace("\n[Events]", head_style + "\n[Events]", 1)
    text = ass_escape(headline.strip())
    return body + (f"Dialogue: 1,{ass_t(0)},{ass_t(clip_end - clip_start + 1)},Head,,0,0,0,,"
                   f"{{\\an5\\pos({w // 2},{lay['head'] // 2})}}{text}\n")
