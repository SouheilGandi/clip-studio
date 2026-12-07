"""Transitions on the joins of a clip: where two kept pieces meet after a cut.

Every join gets a transition: a plain cut, or one of the presets below, made with ffmpeg's
xfade (picture) and acrossfade (sound). The pieces borrow a little of the part that was cut
on each side (half the transition length), so the transition doesn't make the clip shorter
and captions, zoom punches and images stay where they were.

Joins of automatic pause / filler cuts follow the style's `jump_style`:
    zoom  plain cut, and the picture switches between normal and slightly zoomed in at each one
          (the usual trick that hides a jump cut)
    cut   plain cut
    fade  a quick fade
Joins of parts you deleted use the style's `join_transition` (a plain cut by default).
A join set by hand (the clip layout's `joins`: [{t, tr, d}], t = a time inside the cut) wins.
The app's live preview mirrors this (lib/transitions.ts): keep the two in sync.
"""
from __future__ import annotations

# preset -> ffmpeg xfade transition ("cut" = none)
XFADE = {"fade": "fade", "dip": "fadeblack", "swipe": "slideleft", "zoom": "zoomin", "flash": "fadewhite",
         "whip": "smoothleft", "glitch": "pixelize", "blur": "hblur"}
NAMES = ("cut", *XFADE)
JUMP_STYLES = ("zoom", "cut", "fade")
DEFAULT_D = 0.3          # transition length (s) of a join
MIN_D, MAX_D = 0.2, 0.6
JUMP_ZOOM = 0.08         # how much the picture zooms in on every other piece (jump_style zoom)
MIN_XFADE = 0.1          # a transition shorter than this (too little was cut to borrow from) is a plain cut


def clean_joins(v) -> list[dict] | None:
    if not isinstance(v, list):
        return None
    out = []
    for j in v[:300]:
        if not isinstance(j, dict) or j.get("t") is None:
            continue
        try:
            t = round(max(0.0, float(j["t"])), 3)
            d = round(min(MAX_D, max(MIN_D, float(j.get("d") or DEFAULT_D))), 2)
        except (TypeError, ValueError):
            continue
        out.append({"t": t, "tr": j.get("tr") if j.get("tr") in NAMES else "cut", "d": d})
    return sorted(out, key=lambda j: j["t"])


def plan(keeps: list[tuple[float, float]], manual: list | None, style: dict,
         joins: list | None = None) -> list[dict]:
    """One entry per join (between keeps[i] and keeps[i+1]): {a, b (the cut), tr, d (what the
    render really uses, shortened when little was cut), auto (a pause / filler cut), zoom (the
    piece after it is zoomed in)}."""
    manual = manual or []
    joins = joins or []
    jump = style.get("jump_style") if style.get("jump_style") in JUMP_STYLES else "zoom"
    mine = style.get("join_transition") if style.get("join_transition") in NAMES else "cut"
    out, zoomed = [], False
    for i in range(len(keeps) - 1):
        a, b = keeps[i][1], keeps[i + 1][0]
        auto = not any(float(x) < b - 0.01 and float(y) > a + 0.01 for x, y in manual)
        hand = next((j for j in joins if a - 0.05 <= j["t"] <= b + 0.05), None)
        if hand:
            tr, d = hand["tr"], hand["d"]
        elif auto:
            tr, d = ("fade" if jump == "fade" else "cut"), DEFAULT_D
        else:
            tr, d = mine, DEFAULT_D
        if tr != "cut":
            d = min(d, b - a)   # each side borrows d / 2 of what was cut
            if d < MIN_XFADE:
                tr = "cut"
        if tr == "cut" and auto and jump == "zoom" and not hand:
            zoomed = not zoomed
        out.append({"a": a, "b": b, "tr": tr, "d": round(d, 3), "auto": auto, "zoom": zoomed})
    return out


def zoom_steps(keeps: list[tuple[float, float]], joins: list[dict]) -> list[tuple[float, float]]:
    """Stretches of the cut clip's own timeline (seconds from its start) shown zoomed in."""
    out, t = [], 0.0
    for i, (a, b) in enumerate(keeps):
        if i > 0 and joins[i - 1]["zoom"]:
            out.append((round(t, 3), round(t + b - a, 3)))
        t += b - a
    return out
