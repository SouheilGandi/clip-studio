"""Drafting an edit across several videos from a theme ("every time he loses it").

The AI sees the speech of every video in scope (whole transcripts of shorter videos, the parts
around the best clips of long ones, or only the clips you ticked) and answers with ONE edit whose
moments can come from any of them. Moments are then snapped to sentence edges in their own
video's words and kept to the edit limits (edits.py).
"""
from __future__ import annotations

import json

from .. import edits as edits_mod
from ..engine import fmt_ts, to_sec
from .picker import all_words, snap
from .prompt import GOOD_CLIP

FULL_CHARS = 30_000     # a video whose transcript is shorter than this is shown whole
TOTAL_CHARS = 150_000   # everything the AI sees, at most
AROUND_S = 20           # long videos: this much speech around each of their clips
PICKED_AROUND_S = 4     # ticked clips: a little context around each

DRAFT = """You are a senior short-form editor (TikTok / Reels / Shorts). Build ONE edit: a short vertical
video stitched from 2-6 moments taken from the videos below. Moments may come from different videos.
{theme}{kind}
{good}
Rules for the edit:
- Each moment is 3-15 s, starts on the start of a sentence and ends on the end of one, quoted exactly
  ("start_quote" = its first 4-8 words, "end_quote" = its last 4-8 words, copied from the transcript).
- The whole edit is 20-40 s, never over 60 s. A compilation saves its strongest moment for last;
  a story puts its moments in the order that tells it best (not necessarily the order they happened).
- Every moment after the first gets a "transition" into it, chosen to fit the mood: fade (calm),
  dip (time passes), swipe (quick next), zoom (punchy reveal) or flash (hype / impact).
- "title" = a 3-7 word on-screen hook in the videos' language. "why" = one sentence on why these
  moments belong together. "score" = 0-100, how well it will do; be honest.
{guidance}
Reply with ONLY a JSON object, nothing else:
{{"edit": "story", "title": "...", "why": "...", "score": 78,
  "moments": [{{"video": 2, "start": 85.0, "end": 93.5, "start_quote": "...", "end_quote": "..."}},
              {{"video": 1, "start": 410.2, "end": 421.0, "start_quote": "...", "end_quote": "...", "transition": "zoom"}}]}}
"video" = the number of the video the moment comes from; times are seconds in that video.

VIDEOS:
"""


class DraftError(ValueError):
    pass


def _lines(segs: list[dict], spans: list[tuple[float, float]] | None) -> str:
    rows = []
    for g in segs:
        if spans is not None and not any(g["e"] >= a and g["s"] <= b for a, b in spans):
            continue
        rows.append(f"[{g['s']:.1f}] {g['text'].strip()}")
    return "\n".join(rows)


def _merge(spans: list[tuple[float, float]]) -> list[tuple[float, float]]:
    out: list[list[float]] = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def videos_text(videos: list[dict], picked: bool = False) -> str:
    """The VIDEOS part of the prompt. Each video: {title, duration, segs, clips: [(start, end)]}.
    `picked` = only the clips (ticked in the grid) are shown, with a little context."""
    budget = TOTAL_CHARS // max(1, len(videos))
    blocks = []
    for i, v in enumerate(videos, 1):
        if picked:
            body = _lines(v["segs"], _merge([(a - PICKED_AROUND_S, b + PICKED_AROUND_S) for a, b in v["clips"]]))
        else:
            body = _lines(v["segs"], None)
            if len(body) > min(FULL_CHARS, budget) and v["clips"]:
                body = _lines(v["segs"], _merge([(a - AROUND_S, b + AROUND_S) for a, b in v["clips"]]))
        if len(body) > budget:
            body = body[:budget].rsplit("\n", 1)[0]
        if body.strip():
            blocks.append(f"### Video {i}: {v['title']} (length {fmt_ts(v['duration'] or 0)})\n{body}")
    return "\n\n".join(blocks)


def draft_prompt(videos: list[dict], theme: str = "", kind: str = "auto", guidance: str = "",
                 picked: bool = False) -> str:
    theme_txt = (f'THEME (what the edit is about, follow it): "{theme.strip()}"\n' if theme.strip()
                 else "Find the strongest theme or story these videos offer.\n")
    kind_txt = {"compilation": 'Make a "compilation": moments on one theme in a row.',
                "story": 'Make a "story": moments that only make full sense together (a setup and its payoff,'
                         ' a claim and the moment it is proven wrong).'}.get(
        kind, 'Choose the kind that fits: "compilation" (moments on one theme in a row) or "story" '
              '(moments that only make full sense together, e.g. a setup and its payoff).')
    if picked:
        kind_txt += "\nUse the moments inside the excerpts below (they are clips I chose); trim each to its best 3-15 s."
    guidance_txt = f"\nCampaign rules (follow strictly):\n{guidance.strip()}\n" if guidance.strip() else ""
    return DRAFT.format(theme=theme_txt, kind=kind_txt, good=GOOD_CLIP, guidance=guidance_txt) + \
        videos_text(videos, picked)


def parse_draft(raw: str) -> dict:
    a, b = raw.find("{"), raw.rfind("}")
    if a < 0 or b <= a:
        raise ValueError("no JSON object in the AI answer")
    d = json.loads(raw[a:b + 1])
    if isinstance(d, list):
        d = d[0] if d else {}
    moments = []
    for m in d.get("moments") or []:
        if not isinstance(m, dict):
            continue
        try:
            item = {"video": int(m["video"]), "start": to_sec(m["start"]), "end": to_sec(m["end"])}
        except (KeyError, TypeError, ValueError):
            continue
        item["start_quote"] = str(m.get("start_quote", ""))
        item["end_quote"] = str(m.get("end_quote", ""))
        item["tr"] = m.get("transition") if m.get("transition") in edits_mod.TRANSITIONS else edits_mod.DEFAULT_TR
        moments.append(item)
    if len(moments) < edits_mod.MIN_PARTS:
        raise ValueError("the AI answer had fewer than 2 usable moments")
    score = d.get("score")
    try:
        score = max(0, min(100, int(round(float(score)))))
    except (TypeError, ValueError):
        score = None
    kind = d.get("edit") if d.get("edit") in edits_mod.KINDS else "compilation"
    return {"kind": kind, "title": str(d.get("title", "")).strip()[:80], "why": str(d.get("why", "")).strip()[:400],
            "score": score, "moments": moments}


def build(draft: dict, videos: list[dict], kind: str = "auto") -> dict:
    """The edit (with each part's project in "job") from the AI's draft: moments snapped to
    sentence edges in their own video, overlaps dropped, kept to 15-60 s."""
    parts: list[dict] = []
    words = {}
    for m in draft["moments"]:
        if not 1 <= m["video"] <= len(videos):
            continue
        v = videos[m["video"] - 1]
        if v["job"] not in words:
            words[v["job"]] = all_words(v["segs"])
        s, e, _q = snap(words[v["job"]], m["start"], m["end"], m["start_quote"], m["end_quote"],
                        edits_mod.AI_MIN_PART_S, edits_mod.MAX_PART_S, v["duration"] or 1e12)
        e = min(e, s + edits_mod.MAX_PART_S)
        if e - s < edits_mod.MIN_PART_S or any(p["job"] == v["job"] and min(e, p["e"]) - max(s, p["s"]) > 0.3
                                               for p in parts):
            continue
        parts.append({"s": s, "e": e, "tr": m["tr"], "job": v["job"]})
    parts = edits_mod.fit(parts)
    if len(parts) < edits_mod.MIN_PARTS:
        raise DraftError("the AI's moments didn't hold up (fewer than 2 usable ones), try another theme")
    total = edits_mod.total(parts)
    if total < edits_mod.MIN_TOTAL_S - 0.05:
        raise DraftError(f"the AI's edit was only {total:.0f} s (15 s at least), try again or pick more clips")
    return {"kind": kind if kind in edits_mod.KINDS else draft["kind"], "parts": parts}
