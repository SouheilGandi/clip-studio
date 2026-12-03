"""Smart clip picking: hints from real viewers, two passes, exact boundaries, scorecard, critic.

1. scan:   the transcript in ~15-min parts (with viewer-reaction markers) goes to a fast model,
           which shortlists candidates in each part (parts run in parallel).
2. final:  the strongest model sees every candidate with the words around it, ranks them,
           marks each one on a scorecard and quotes the exact first and last words.
3. snap:   the quotes are found in the word timestamps, so clips start on the hook word and
           end right after the payoff word (with a small breath of padding).
4. critic: the strongest model looks at each clip's exact words once more and drops weak ones.

Every stage degrades instead of failing: no signals -> transcript only, final pass fails ->
best scan candidates, critic fails -> keep all. If even the scan fails the caller falls back
to the classic one-prompt picker.
"""
from __future__ import annotations

import json
import math
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

from ..engine import fmt_ts, to_sec
from . import router
from .prompt import critic_prompt, final_prompt, scan_prompt
from .signals import Signals, tagged_lines

CHUNK_S = 900          # seconds per scan part
OVERLAP_S = 60         # parts overlap so a moment on the seam isn't cut in two
SINGLE_PASS_S = 1200   # videos up to this long are scanned in one part
SHORTLIST = 20         # candidates wanted across the whole video (at least 4x the clips asked)
FINAL_MAX = 30         # candidates the final pass gets at most
CONTEXT_S = 15         # transcript shown around each candidate in the final pass
PARALLEL = 3           # scan parts asked at the same time
PAD_START, PAD_END = 0.12, 0.35

WEIGHTS = {"hook": 25, "payoff": 20, "standalone": 20, "emotion": 15, "reach": 20}
RULES_WEIGHT = 15
MARKS = ("hook", "payoff", "standalone", "emotion", "reach", "rules")

Log = Callable[[str], None]


class PickError(Exception):
    pass


# ----------------------------------------------------------------- parsing
def _json_array(raw: str) -> list:
    start, end = raw.find("["), raw.rfind("]")
    if start < 0 or end <= start:
        raise ValueError("no JSON array found in the AI answer")
    data = json.loads(raw[start:end + 1])
    if not isinstance(data, list):
        raise ValueError("the AI answer is not a list")
    return [d for d in data if isinstance(d, dict)]


def parse_scan(raw: str) -> list[dict]:
    out = []
    for d in _json_array(raw):
        try:
            s, e = to_sec(d["start"]), to_sec(d["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if e > s:
            out.append({"start": s, "end": e, "hook": str(d.get("hook") or d.get("title") or "")[:200],
                        "why": str(d.get("why", ""))[:300], "potential": _num(d.get("potential"), 0, 100, 50)})
    if not out:
        raise ValueError("the AI answer had no usable candidates")
    return out


def parse_final(raw: str) -> list[dict]:
    out = []
    for d in _json_array(raw):
        try:
            cid = int(d["id"])
        except (KeyError, TypeError, ValueError):
            continue
        marks = {k: _num((d.get("marks") or {}).get(k), 0, 10, None) for k in MARKS}
        reasons = {k: str(v)[:120] for k, v in (d.get("reasons") or {}).items() if k in MARKS and v}
        item = {"id": cid, "title": str(d.get("title", "")).strip()[:80], "why": str(d.get("why", "")).strip()[:400],
                "start_quote": str(d.get("start_quote", "")), "end_quote": str(d.get("end_quote", "")),
                "marks": {k: v for k, v in marks.items() if v is not None}, "reasons": reasons}
        for k in ("start", "end"):
            try:
                item[k] = to_sec(d[k])
            except (KeyError, TypeError, ValueError):
                pass
        out.append(item)
    if not out:
        raise ValueError("the AI answer had no usable picks")
    return out


def parse_critic(raw: str) -> dict[int, tuple[bool, str]]:
    out = {}
    for d in _json_array(raw):
        try:
            out[int(d["id"])] = (bool(d.get("keep", True)), str(d.get("reason", ""))[:160])
        except (KeyError, TypeError, ValueError):
            continue
    return out


def _num(v, lo, hi, default):
    try:
        return max(lo, min(hi, int(round(float(v)))))
    except (TypeError, ValueError):
        return default


# ----------------------------------------------------------------- words + boundaries
_TOKEN = re.compile(r"[\W_]+", re.UNICODE)


def _norm(w: str) -> str:
    return _TOKEN.sub("", w.lower())


def all_words(segs: list[dict]) -> list[dict]:
    words = [w for g in segs for w in g.get("words", []) if _norm(w.get("w", ""))]
    if words:
        return words
    # no word timestamps (old transcripts): fall back to one "word" per line
    return [{"w": g["text"], "s": g["s"], "e": g["e"]} for g in segs]


def _find(words: list[dict], quote: str, lo: float, hi: float, last: bool) -> int | None:
    """Index of the first (or last) word of `quote` in words[lo..hi], tolerant to small
    differences: tries the full quote, then shorter pieces of it."""
    q = [t for t in (_norm(x) for x in quote.split()) if t]
    if not q:
        return None
    idx = [i for i, w in enumerate(words) if lo <= w["s"] <= hi]
    if not idx:
        return None
    toks = [_norm(words[i]["w"]) for i in idx]
    for size in range(min(len(q), 6), 1, -1):
        piece = q[-size:] if last else q[:size]
        hits = [j for j in range(len(toks) - size + 1) if toks[j:j + size] == piece]
        if hits:
            j = hits[-1] if last else hits[0]
            return idx[j + size - 1] if last else idx[j]
    return None


def _nearest(words: list[dict], t: float, key: str) -> int:
    return min(range(len(words)), key=lambda i: abs(words[i][key] - t))


def _sentence_end(w: str) -> bool:
    return w.rstrip().endswith((".", "!", "?", "…", "。", "！", "？"))


def snap(words: list[dict], start: float, end: float, start_quote: str = "", end_quote: str = "",
         min_len: float = 15, max_len: float = 90, duration: float = 1e12) -> tuple[float, float, bool]:
    """Exact clip boundaries on word edges. Returns (start, end, found_by_quote)."""
    if not words:
        return start, end, False
    si = _find(words, start_quote, start - 25, end, last=False) if start_quote else None
    ei = _find(words, end_quote, (words[si]["s"] if si is not None else start), end + 25, last=True) \
        if end_quote else None
    quoted = si is not None and ei is not None
    if si is None:
        si = _nearest(words, start, "s")
    if ei is None or ei < si:
        ei = _nearest(words, end, "e")
    if ei < si:
        ei = si
    # too long: end on the last sentence end that fits (or the last word that fits)
    if words[ei]["e"] - words[si]["s"] > max_len + 3:
        fit = [i for i in range(si, ei + 1) if words[i]["e"] - words[si]["s"] <= max_len]
        ends = [i for i in fit if _sentence_end(words[i]["w"]) and words[i]["e"] - words[si]["s"] >= min_len]
        ei = (ends or fit or [si])[-1]
    # too short: run on to the next sentence end
    if words[ei]["e"] - words[si]["s"] < min_len - 2:
        for i in range(ei + 1, len(words)):
            if words[i]["e"] - words[si]["s"] > max_len:
                break
            ei = i
            if words[i]["e"] - words[si]["s"] >= min_len and _sentence_end(words[i]["w"]):
                break
    s = words[si]["s"] - PAD_START
    if si > 0:
        s = max(s, words[si - 1]["e"])
    e = words[ei]["e"] + PAD_END
    if ei + 1 < len(words):
        e = min(e, max(words[ei]["e"], words[ei + 1]["s"] - 0.02))
    return round(max(0.0, s), 2), round(min(duration, e), 2), quoted


def clip_text(words: list[dict], s: float, e: float) -> str:
    return " ".join(w["w"] for w in words if w["s"] >= s - 0.05 and w["e"] <= e + 0.05)


# ----------------------------------------------------------------- scoring
def score_of(marks: dict, rules: bool, hot: float = 0.0) -> int | None:
    weights = dict(WEIGHTS)
    if rules:
        weights["rules"] = RULES_WEIGHT
    got = {k: w for k, w in weights.items() if k in marks}
    if len(got) < 3:
        return None
    total = sum(marks[k] * w for k, w in got.items()) / (10 * sum(got.values())) * 100
    return max(0, min(100, int(round(total + 5 * hot))))


def _iou(a: dict, b: dict) -> float:
    inter = max(0.0, min(a["end"], b["end"]) - max(a["start"], b["start"]))
    union = max(a["end"], b["end"]) - min(a["start"], b["start"])
    return inter / union if union > 0 else 0.0


def _overlaps(a: dict, spans) -> bool:
    return any(min(a["end"], e) - max(a["start"], s) > 0.5 * (a["end"] - a["start"]) for s, e in spans)


# ----------------------------------------------------------------- the passes
def chunks(duration: float) -> list[tuple[float, float]]:
    if duration <= SINGLE_PASS_S:
        return [(0.0, duration)]
    n = math.ceil(duration / CHUNK_S)
    size = duration / n
    return [(max(0.0, i * size - (OVERLAP_S if i else 0)), min(duration, (i + 1) * size)) for i in range(n)]


def scan(segs, duration, sig: Signals | None, settings, n, min_len, max_len, avoid, guidance, taste,
         log: Log, cancel, ask=None) -> list[dict]:
    ask = ask or router.ask
    parts = chunks(duration)
    target = max(SHORTLIST, n * 4)
    per = max(3, math.ceil(target / len(parts)))
    dur_txt = fmt_ts(duration)

    def one(i_part):
        i, (a, b) = i_part
        if cancel():
            return []
        lines = tagged_lines(segs, sig, a, b)
        if not lines.strip():
            return []
        k = min(per, max(3, int((b - a) / max(min_len, 1) / 1.5)))
        hot = ", ".join(f"{fmt_ts(t)} ({why})" for t, why in sig.hotspots(a, b)) if sig else ""
        prompt = scan_prompt(lines, f"{fmt_ts(a)} to {fmt_ts(b)}" if len(parts) > 1 else "the whole video",
                             dur_txt, k, min_len, max_len, [x for x in avoid if x[1] > a and x[0] < b],
                             hot, guidance, taste)
        try:
            got, prov = ask(prompt, settings, parse=parse_scan, tier="scan")
        except Exception as e:  # one part failing must not sink the others
            log(f"part {i + 1} of {len(parts)} failed: {str(e)[:120]}")
            return []
        return [{**c, "provider": prov} for c in got if c["start"] < b + 5 and c["end"] > a - 5]

    log(f"scouting {len(parts)} part{'s' if len(parts) > 1 else ''} of the video for candidates")
    with ThreadPoolExecutor(max_workers=min(PARALLEL, len(parts))) as pool:
        found = [c for got in pool.map(one, enumerate(parts)) for c in got]
    # dedupe near-identical candidates from overlapping parts, best first
    for c in found:
        c["hot"] = sig.strength(c["start"], c["end"]) if sig else 0.0
        c["rank"] = c["potential"] + 15 * c["hot"]
    found.sort(key=lambda c: -c["rank"])
    out: list[dict] = []
    for c in found:
        c["end"] = min(c["end"], duration)
        if c["end"] - c["start"] < 3 or _overlaps(c, avoid):
            continue
        if all(_iou(c, o) < 0.5 for o in out):
            out.append(c)
    return out[:FINAL_MAX]


def _candidates_text(cands: list[dict], segs, sig) -> str:
    blocks = []
    for i, c in enumerate(cands, 1):
        lines = tagged_lines(segs, sig, c["start"] - CONTEXT_S, c["end"] + CONTEXT_S)
        blocks.append(f"### Candidate {i}: scout suggested {c['start']:.1f}-{c['end']:.1f}s"
                      f" ({c['why'] or c['hook']})\n{lines}")
    return "\n\n".join(blocks)


def _scorecard(marks: dict, reasons: dict, hot: dict, critic: str = "") -> dict:
    sc = {"marks": marks, "reasons": reasons}
    if hot:
        sc["signals"] = hot
    if critic:
        sc["critic"] = critic
    return sc


def pick(segs: list[dict], duration: float, settings: dict, n: int = 5, min_len: int = 20, max_len: int = 60,
         avoid=None, guidance: str = "", sig: Signals | None = None, taste: str = "",
         log: Log = lambda m: None, cancel=lambda: False, ask=None) -> tuple[list[dict], str, dict]:
    """Returns (picks, provider, report). Picks: {start, end, title, why, score, scorecard}."""
    ask = ask or router.ask
    avoid = list(avoid or [])
    words = all_words(segs)
    rules = bool(guidance.strip())
    report: dict = {"signals": [k for k, v in (sig.has.items() if sig else []) if v]}

    cands = scan(segs, duration, sig, settings, n, min_len, max_len, avoid, guidance, taste, log, cancel, ask)
    report["candidates"] = len(cands)
    if not cands:
        raise PickError("the AI found no candidates")
    provider = cands[0].get("provider", "")
    if cancel():
        return [], provider, report

    # final pass: rank + exact boundaries + scorecard
    want = min(len(cands), n + 3)  # a few spares, so the critic can drop without leaving gaps
    log(f"ranking the {len(cands)} best candidates")
    chosen: list[dict] = []
    try:
        final, provider = ask(final_prompt(_candidates_text(cands, segs, sig), fmt_ts(duration), want,
                                           min_len, max_len, guidance, taste),
                              settings, parse=parse_final, tier="final")
        for f in final:
            if not 1 <= f["id"] <= len(cands):
                continue
            c = cands[f["id"] - 1]
            s, e, quoted = snap(words, f.get("start", c["start"]), f.get("end", c["end"]),
                                f["start_quote"], f["end_quote"], min_len, max_len, duration)
            hot = sig.window(s, e) if sig else {}
            chosen.append({"start": s, "end": e, "title": f["title"] or c["hook"][:60], "why": f["why"] or c["why"],
                           "score": score_of(f["marks"], rules, max(hot.values(), default=0)),
                           "scorecard": _scorecard(f["marks"], f["reasons"], hot), "quoted": quoted})
        report["final"] = "ok"
    except Exception as e:
        log(f"ranking failed ({str(e)[:100]}), using the scouts' picks")
        report["final"] = f"failed: {str(e)[:200]}"
    if not chosen:
        for c in cands[:want]:
            s, e, _q = snap(words, c["start"], c["end"], c["hook"], "", min_len, max_len, duration)
            hot = sig.window(s, e) if sig else {}
            chosen.append({"start": s, "end": e, "title": c["hook"][:60], "why": c["why"],
                           "score": min(100, int(round(c["potential"] + 5 * max(hot.values(), default=0)))),
                           "scorecard": _scorecard({}, {}, hot), "quoted": False})

    # no overlaps between picks, nor with clips you already have
    kept: list[dict] = []
    for p in chosen:
        if p["end"] - p["start"] >= 3 and not _overlaps(p, avoid) and \
                not _overlaps(p, [(k["start"], k["end"]) for k in kept]):
            kept.append(p)
    chosen = kept
    if cancel() or not chosen:
        return chosen[:n], provider, report

    # critic: drop weak ones, keep at least half of what was asked
    log("double-checking the picks")
    try:
        text = "\n\n".join(f"### Clip {i} ({p['end'] - p['start']:.0f}s): {p['title']}\n"
                           f"{clip_text(words, p['start'], p['end'])}" for i, p in enumerate(chosen, 1))
        verdict, _p = ask(critic_prompt(text, guidance), settings, parse=parse_critic, tier="final")
        good, weak = [], []
        for i, p in enumerate(chosen, 1):
            keep, why = verdict.get(i, (True, ""))
            if why:
                p["scorecard"]["critic"] = why
            (good if keep else weak).append(p)
        floor = max(1, math.ceil(n / 2))
        report["dropped"] = [p["title"] for p in weak]
        chosen = good + weak[:max(0, floor - len(good))]
    except Exception as e:
        log(f"double-check skipped ({str(e)[:100]})")
        report["critic"] = f"failed: {str(e)[:200]}"

    chosen = chosen[:n]
    chosen.sort(key=lambda p: -(p["score"] if p["score"] is not None else -1))
    for p in chosen:
        p.pop("quoted", None)
    return chosen, provider, report
