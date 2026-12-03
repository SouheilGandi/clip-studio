"""Learn your taste from what you did with earlier clips of the same campaign.

No training: approvals, rejections, trims and clips you added yourself become a short
"here is what I liked and didn't" block in the picking prompt, plus your usual trim.
"""
from __future__ import annotations

import json
from pathlib import Path

MAX_EACH = 5          # examples per kind in the prompt
OPENING_WORDS = 22    # how much of each example's opening the prompt shows


def _words(workdir: str | None, cache: dict) -> list[dict]:
    if not workdir:
        return []
    if workdir not in cache:
        try:
            segs = json.loads((Path(workdir) / "transcript.json").read_text(encoding="utf-8"))
            cache[workdir] = [w for g in segs for w in g.get("words", [])]
        except (OSError, json.JSONDecodeError):
            cache[workdir] = []
    return cache[workdir]


def opening(words: list[dict], s: float, e: float, n: int = OPENING_WORDS) -> str:
    got = [w["w"] for w in words if w["s"] >= s - 0.05 and w["s"] < e][:n]
    return " ".join(got)


def summarize(clips: list[dict]) -> dict:
    """{"kept": [...], "rejected": [...], "added": [...], "trim": {"start", "end", "n"}}."""
    cache: dict = {}
    out: dict = {"kept": [], "rejected": [], "added": [], "trim": None}
    starts, ends = [], []
    for c in clips:
        ex = {"title": c.get("title") or "", "len": round(c["end"] - c["start"]),
              "opening": opening(_words(c.get("job_workdir"), cache), c["start"], c["end"])}
        if c.get("ai_start") is None:
            if len(out["added"]) < MAX_EACH:
                out["added"].append(ex)
            continue
        if c.get("status") == "approved" and len(out["kept"]) < MAX_EACH:
            out["kept"].append(ex)
        elif c.get("status") == "rejected" and len(out["rejected"]) < MAX_EACH:
            out["rejected"].append(ex)
        if c.get("status") != "rejected":
            ds, de = c["start"] - c["ai_start"], c["end"] - c["ai_end"]
            if abs(ds) > 0.3 or abs(de) > 0.3:
                starts.append(ds)
                ends.append(de)
    if len(starts) >= 2:
        out["trim"] = {"start": round(sum(starts) / len(starts), 1), "end": round(sum(ends) / len(ends), 1),
                       "n": len(starts)}
    return out


def prompt_block(fb: dict | None) -> str:
    """The taste block for the prompt, '' when there is nothing to learn from yet."""
    if not fb or not (fb["kept"] or fb["rejected"] or fb["added"] or fb["trim"]):
        return ""
    lines = ["", "MY TASTE, from what I did with your earlier picks in this campaign (follow it):"]

    def ex(kind: str, items: list[dict]) -> None:
        for x in items:
            lines.append(f'- {kind}: "{x["title"]}" ({x["len"]}s), opens with: "{x["opening"]}"')
    ex("KEPT", fb["kept"])
    ex("REJECTED", fb["rejected"])
    ex("I ADDED MYSELF (you missed it)", fb["added"])
    t = fb.get("trim")
    if t:
        bits = []
        if abs(t["start"]) >= 0.3:
            bits.append(f"start {abs(t['start'])}s {'later' if t['start'] > 0 else 'earlier'}")
        if abs(t["end"]) >= 0.3:
            bits.append(f"end {abs(t['end'])}s {'later' if t['end'] > 0 else 'earlier'}")
        if bits:
            lines.append(f"- When I trim your picks I usually {' and '.join(bits)} than you suggested "
                         f"({t['n']} clips): pick your boundaries that way from the start.")
    return "\n".join(lines) + "\n"
