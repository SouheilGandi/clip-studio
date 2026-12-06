"""Reading the AI's picks (JSON with timestamps) and formatting times."""
from __future__ import annotations

import json



def to_sec(v) -> float:
    """Accept 83.5, "83.5", "1:23.5", "01:01:23"."""
    if isinstance(v, (int, float)):
        return float(v)
    sec = 0.0
    for p in str(v).strip().split(":"):
        sec = sec * 60 + float(p)
    return sec


def fmt_ts(sec: float) -> str:
    m, s = divmod(sec, 60)
    return f"{int(m):02d}:{s:04.1f}"


def parse_picks(raw: str):
    """Extract the JSON array of picks from an AI answer, tolerating text around it."""
    start, end = raw.find("["), raw.rfind("]")
    if start < 0 or end <= start:
        raise ValueError("no JSON array found in the AI answer")
    picks = json.loads(raw[start:end + 1])
    clean = []
    for p in picks:
        try:
            s, e = to_sec(p["start"]), to_sec(p["end"])
        except (KeyError, ValueError, TypeError):
            continue
        if e > s:
            try:
                score = max(0, min(100, int(round(float(p["score"])))))
            except (KeyError, ValueError, TypeError):
                score = None
            clean.append({"start": s, "end": e, "title": str(p.get("title", "")).strip(),
                          "why": str(p.get("why", "")).strip(), "score": score})
    if not clean:
        raise ValueError("the AI answer had no usable picks")
    return clean
