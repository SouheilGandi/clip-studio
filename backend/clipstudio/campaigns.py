"""Campaign rules: read them from pasted text or a PDF, turn them into settings with the AI,
and merge them into each job's options at run time.

A campaign's `rules` dict is the checklist the user confirms in the app. Every key is
optional: None (or missing) means "the campaign says nothing, use the app settings".
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

LOGO_POSITIONS = ("tl", "tr", "bl", "br")
PLATFORMS = ("tiktok", "instagram", "youtube", "x")
STRICTNESS = ("relaxed", "normal", "strict")   # strict = must be safe for work / brand safe
WATERMARK_POSITIONS = ("bottom", "top")
PLATFORM_RULE_KEYS = ("mentions", "hashtags", "banned", "notes")

DEFAULT_RULES: dict = {
    "summary": "",            # one or two lines, shown on the campaign card
    "min_len": None,          # seconds
    "max_len": None,
    "num_picks": None,        # clips per video
    "language": None,         # "en", "fr" ... (captions / post captions)
    "captions": None,         # True/False: burned-in captions required / forbidden
    "hook_title": None,       # True/False: on-screen hook title at the top
    "logo_required": False,
    "logo_position": "tr",
    "logo_scale": 0.12,       # fraction of the 1080 px frame width
    "logo_opacity": 1.0,
    "logo_x": None,           # logo centre as 0-1 of the frame width, set by dragging (None = logo_position)
    "logo_y": None,           # logo centre as 0-1 of the frame height
    "required_mentions": [],  # @handles, brand names, links that must appear
    "hashtags": [],
    "banned": [],             # words / topics / content that must not appear
    "picking_guidance": "",   # what kind of moments to pick, for the AI picker
    "other_rules": [],        # anything else worth keeping in front of the user
    "style": {},              # caption / hook title style for every clip (styles.py), partial
    "layout": None,           # default layout for the campaign's clips: {mode, bg, bg_color, seam, split, pip, upscale}
    "transition": None,       # default transition between an edit's moments (edits.TRANSITIONS), None = fade
    "x_style": "vertical",    # what goes to X: "vertical" (the 9:16 clip) | "headline" (4:5, hook title bar on top)
    "platforms": [],          # where the campaign's clips go ([] = all platforms)
    # extra rules per platform, on top of the ones above:
    # {platform: {mentions, hashtags, banned, notes, strictness}}
    "platform_rules": {},
    "key_names": False,       # post texts must name the people / show in the video (project key names)
    "watermark_text": "",     # text burned on every clip ("" = none)
    "watermark_opacity": 0.35,
    "watermark_size": 0.022,  # text height as a fraction of the frame height
    "watermark_position": "bottom",
    "hook_emoji": None,       # True: hook titles start with 1-2 emojis + a short topic ("🦐⭐ Fitness")
    "music_volume": None,     # 0-100: background music level the rules ask for (None = app style)
    "dynamic": None,          # True: rules ask for dynamic / creative editing (zoom punches + sound effects)
}
X_STYLES = ("headline", "vertical")

EXTRACT_PROMPT = """You read the rules of a short-form video clipping campaign (content rewards /
clipping programs) and turn them into settings for my clipping app.

Reply with ONLY one JSON object, no text around it, with exactly these keys:
{{
  "summary": "one short sentence describing the campaign",
  "min_len": minimum clip length in seconds or null,
  "max_len": maximum clip length in seconds or null,
  "num_picks": clips per source video if the rules say so, else null,
  "language": "en"/"fr"/... if a language is required, else null,
  "captions": true if captions/subtitles are required, false if forbidden, else null,
  "hook_title": true if an on-screen title/hook text is required, false if forbidden, else null,
  "logo_required": true if an image logo / brand mark must be shown on the clip (a text watermark goes in
                   "watermark_text" instead),
  "logo_position": one of "tl","tr","bl","br" if the rules say where (top-left, top-right,
                   bottom-left, bottom-right), else "tr",
  "required_mentions": ["@handles, brand names or links that must be mentioned or tagged"],
  "hashtags": ["#required", "#hashtags"],
  "banned": ["things that must NOT appear: words, topics, competitor names, content types"],
  "picking_guidance": "what kind of moments the clips must focus on, written as an
                       instruction for the person picking moments from the video",
  "other_rules": ["every other rule worth remembering (posting, formatting, deadlines, platforms)"],
  "x_style": "headline" if the rules ask for a 4:5 / square / headline-style post on X (Twitter), else "vertical",
  "platforms": ["the platforms the clips are for, from: tiktok, instagram, youtube, x"] or [] if not said,
  "platform_rules": {{
     "<platform>": {{
        "mentions": ["@handles or names that must be tagged in the caption on THIS platform only"],
        "hashtags": ["#hashtags required on THIS platform only"],
        "banned": ["words to avoid in the caption on THIS platform (e.g. words the platform flags)"],
        "notes": ["other rules for THIS platform only"],
        "strictness": "strict" if content on this platform must be safe for work / brand safe,
                      "relaxed" if the rules say edgier content is fine there, else "normal"
     }}
  }} (only platforms the rules say something specific about; put rules for every platform in the
      top-level keys instead),
  "key_names": true if captions must include the name of the guest / person / show in the video,
  "watermark_text": "text that must be overlaid on the video as a watermark (exactly as written, without
                     an @ unless the rules ask for one)" or "",
  "watermark_opacity": the watermark opacity from 0.1 to 1 if the rules say (e.g. 35% -> 0.35), else 0.35,
  "watermark_position": "top" if the watermark must be at the top, else "bottom",
  "hook_emoji": true if the rules suggest an on-screen text hook with emojis in the first seconds, else null,
  "music_volume": the background music / trending audio volume as 0-100 if the rules give one
                  (a level out of 10 x 10, e.g. "level 2-5, usually 2" -> 20), 20 if they ask for
                  music without a level, else null,
  "dynamic": true if the rules ask for dynamic cuts, creative editing, sound effects or zooms, else null
}}
Text that must appear in every caption on every platform (a show name, a brand) goes in
"required_mentions". Use null or [] when the rules say nothing. Do not invent rules.

CAMPAIGN RULES:
"""


def pdf_text(path: Path) -> str:
    """Text of a PDF. Needs pypdf (pure Python, in requirements.txt)."""
    try:
        from pypdf import PdfReader
    except ImportError as e:  # pragma: no cover - depends on the env
        raise RuntimeError("reading PDFs needs pypdf: run `pip install pypdf` in the clip env") from e
    reader = PdfReader(str(path))
    text = "\n".join((page.extract_text() or "") for page in reader.pages).strip()
    if not text:
        raise RuntimeError("this PDF has no selectable text (scanned image?). Paste the rules instead.")
    return text


def _as_list(v) -> list[str]:
    if v is None:
        return []
    if isinstance(v, str):
        v = [v]
    return [str(x).strip() for x in v if str(x).strip()]


def _as_int(v, lo: int, hi: int):
    try:
        n = int(round(float(v)))
    except (TypeError, ValueError):
        return None
    return max(lo, min(hi, n))


def _as_bool(v):
    if v is None or isinstance(v, bool):
        return v
    if isinstance(v, str):
        return {"true": True, "yes": True, "false": False, "no": False}.get(v.strip().lower())
    return bool(v)


def normalize_rules(d: dict | None) -> dict:
    """Clean a rules dict (from the AI or from the app) into the DEFAULT_RULES shape."""
    d = d or {}
    out = dict(DEFAULT_RULES)
    out["summary"] = str(d.get("summary") or "").strip()[:300]
    out["min_len"] = _as_int(d.get("min_len"), 3, 600)
    out["max_len"] = _as_int(d.get("max_len"), 3, 600)
    if out["min_len"] and out["max_len"] and out["min_len"] > out["max_len"]:
        out["min_len"], out["max_len"] = out["max_len"], out["min_len"]
    out["num_picks"] = _as_int(d.get("num_picks"), 1, 30)
    lang = d.get("language")
    out["language"] = str(lang).strip().lower()[:5] if lang else None
    out["captions"] = _as_bool(d.get("captions"))
    out["hook_title"] = _as_bool(d.get("hook_title"))
    out["logo_required"] = bool(_as_bool(d.get("logo_required")))
    pos = str(d.get("logo_position") or "tr").lower()
    out["logo_position"] = pos if pos in LOGO_POSITIONS else "tr"
    try:
        out["logo_scale"] = max(0.03, min(0.6, float(d.get("logo_scale") or 0.12)))
    except (TypeError, ValueError):
        out["logo_scale"] = 0.12
    for k in ("logo_x", "logo_y"):
        try:
            out[k] = None if d.get(k) is None else round(max(0.0, min(1.0, float(d[k]))), 4)
        except (TypeError, ValueError):
            out[k] = None
    try:
        op = d.get("logo_opacity")
        out["logo_opacity"] = max(0.1, min(1.0, float(1.0 if op is None else op)))
    except (TypeError, ValueError):
        out["logo_opacity"] = 1.0
    for k in ("required_mentions", "hashtags", "banned", "other_rules"):
        out[k] = _as_list(d.get(k))
    out["picking_guidance"] = str(d.get("picking_guidance") or "").strip()[:2000]
    from .styles import clean_style
    out["style"] = clean_style(d.get("style") if isinstance(d.get("style"), dict) else {})
    from .engine import clean_layout
    out["layout"] = clean_layout(d.get("layout"), per_clip=False)
    from .edits import TRANSITIONS
    out["transition"] = d.get("transition") if d.get("transition") in TRANSITIONS else None
    xs = str(d.get("x_style") or "vertical").lower()
    out["x_style"] = xs if xs in X_STYLES else "vertical"
    named = {_platform(x) for x in _as_list(d.get("platforms"))}
    out["platforms"] = [p for p in PLATFORMS if p in named]
    out["platform_rules"] = clean_platform_rules(d.get("platform_rules"))
    out["key_names"] = bool(_as_bool(d.get("key_names")))
    out["watermark_text"] = str(d.get("watermark_text") or "").strip()[:80]
    out["watermark_opacity"] = _as_float(d.get("watermark_opacity"), 0.35, 0.1, 1.0)
    out["watermark_size"] = _as_float(d.get("watermark_size"), 0.022, 0.01, 0.08)
    out["hook_emoji"] = _as_bool(d.get("hook_emoji"))
    out["music_volume"] = _as_int(d.get("music_volume"), 0, 100)
    out["dynamic"] = _as_bool(d.get("dynamic"))
    wp = str(d.get("watermark_position") or "bottom").lower()
    out["watermark_position"] = wp if wp in WATERMARK_POSITIONS else "bottom"
    return out


def _as_float(v, default: float, lo: float, hi: float) -> float:
    try:
        x = float(default if v is None or v == "" else v)
    except (TypeError, ValueError):
        x = default
    if x > 1.5 and hi <= 1.0:  # "35" meaning 35 %
        x /= 100
    return max(lo, min(hi, x))


ALIASES = {"twitter": "x", "twitter/x": "x", "x/twitter": "x", "ig": "instagram", "instagram reels": "instagram",
           "reels": "instagram", "yt": "youtube", "youtube shorts": "youtube", "shorts": "youtube", "tik tok": "tiktok"}


def _platform(name) -> str:
    n = str(name).strip().lower()
    return ALIASES.get(n, n)


# Instagram holds back clips the AI calls not safe for work unless the rules say otherwise
DEFAULT_STRICTNESS = {"instagram": "strict"}


def clean_platform_rules(d) -> dict:
    """{platform: {mentions, hashtags, banned, notes, strictness}} for every platform."""
    d = {_platform(k): v for k, v in d.items()} if isinstance(d, dict) else {}
    out = {}
    for p in PLATFORMS:
        r = d.get(p) if isinstance(d.get(p), dict) else {}
        default = DEFAULT_STRICTNESS.get(p, "normal")
        st = str(r.get("strictness") or default).lower()
        out[p] = {**{k: _as_list(r.get(k)) for k in PLATFORM_RULE_KEYS},
                  "strictness": st if st in STRICTNESS else default}
    return out


def style_defaults(rules: dict) -> dict:
    """Caption-style keys the rules imply (motion & sound), under the campaign's own style."""
    r = normalize_rules(rules)
    out: dict = {}
    if r["dynamic"]:
        out.update(motion="subtle", sfx="whoosh")
    if r["music_volume"] is not None:
        out.update(music="random", music_volume=r["music_volume"], music_duck=True)
    return out


def targets(rules: dict) -> list[str]:
    """The platforms a campaign's clips go to (all of them when the campaign doesn't say)."""
    return list(normalize_rules(rules)["platforms"] or PLATFORMS)


def parse_rules_answer(raw: str) -> dict:
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object found in the AI answer")
    return normalize_rules(json.loads(raw[start:end + 1]))


def extract_rules(text: str, settings: dict, ask: Callable[[str, dict], tuple[str, str]]) -> dict:
    """Ask the AI to turn rules text into settings. `ask(prompt, settings)` -> (raw, provider)."""
    text = text.strip()
    if not text:
        raise ValueError("no rules text to read")
    raw, _provider = ask(EXTRACT_PROMPT + text[:60000], settings)
    return parse_rules_answer(raw)


def guidance_for_prompt(rules: dict) -> str:
    """Campaign rules written as extra instructions for the clip picker."""
    lines = []
    if rules.get("summary"):
        lines.append(f"- Campaign: {rules['summary']}")
    if rules.get("picking_guidance"):
        lines.append(f"- Focus: {rules['picking_guidance']}")
    if rules.get("banned"):
        lines.append("- NEVER pick moments containing: " + "; ".join(rules["banned"]))
    if rules.get("required_mentions"):
        lines.append("- Prefer moments that mention: " + "; ".join(rules["required_mentions"]))
    for r in rules.get("other_rules") or []:
        lines.append(f"- {r}")
    if rules.get("hook_emoji"):
        lines.append("- Hook titles: start with 1-2 emojis that match the topic, then a short punchy topic "
                     "of 1-5 words (e.g. \"🦐⭐ Fitness routine\")")
    pr = clean_platform_rules(rules.get("platform_rules"))
    plats = rules.get("platforms") or list(PLATFORMS)
    strict = [p for p in plats if pr[p]["strictness"] == "strict"]
    if strict:
        loose = [p for p in plats if p not in strict]
        lines.append(f"- Clips for {', '.join(strict)} must be safe for work"
                     + (f"; edgier moments are fine for {', '.join(loose)} only, so mix both kinds" if loose else ""))
    if not lines:
        return ""
    return "\nCAMPAIGN RULES (follow strictly, they decide whether my clips get paid):\n" + "\n".join(lines) + "\n"


def apply_campaign(opts: dict, render: dict, campaign: dict | None,
                   job_keys: set[str] | frozenset = frozenset()) -> tuple[dict, dict, str]:
    """Merge a campaign into (job options, render options). Returns them plus picker guidance.

    Order of precedence: per-job options set at upload > campaign rules > app settings.
    `opts` already holds settings merged with the job options; `job_keys` are the keys the
    job set explicitly, which the campaign does not override.
    """
    if not campaign:
        return opts, render, ""
    rules = normalize_rules(campaign.get("rules"))
    opts = dict(opts)
    for k in ("min_len", "max_len", "num_picks", "language"):
        if rules.get(k) is not None and k not in job_keys:
            opts[k] = rules[k]
    render = dict(render)
    if rules.get("captions") is not None:
        render["captions"] = rules["captions"]
    if rules.get("hook_title") is not None:
        render["title"] = rules["hook_title"]
    if rules.get("hook_emoji"):
        render["title"] = True
    if rules.get("layout"):
        lay = rules["layout"]
        render["mode"] = lay["mode"]
        for k in ("bg", "bg_color", "seam", "split", "pip", "upscale"):
            if k in lay:
                render[k] = lay[k]
    if rules["watermark_text"]:
        render.update(watermark=rules["watermark_text"], watermark_opacity=rules["watermark_opacity"],
                      watermark_size=rules["watermark_size"], watermark_pos=rules["watermark_position"])
    logo = campaign.get("logo_path")
    if logo and Path(logo).exists():
        render.update(logo=str(logo), logo_pos=rules["logo_position"], logo_scale=rules["logo_scale"],
                      logo_opacity=rules["logo_opacity"], logo_x=rules.get("logo_x"), logo_y=rules.get("logo_y"))
    return opts, render, guidance_for_prompt(rules)
