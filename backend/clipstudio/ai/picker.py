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

from .. import edits as edits_mod
from ..engine import fmt_ts, to_sec
from ..styles import is_filler
from . import router
from .prompt import critic_prompt, final_prompt, scan_prompt
from .signals import Signals, tagged_lines

CHUNK_S = 900          # seconds per scan part
OVERLAP_S = 60         # parts overlap so a moment on the seam isn't cut in two
SINGLE_PASS_S = 1200   # videos up to this long are scanned in one part
SHORTLIST = 20         # candidates wanted across the whole video (at least 4x the clips asked)
FINAL_MAX = 24         # candidates the final pass gets at most (fewer for small asks, see final_max)
CONTEXT_S = 8          # transcript shown around each candidate in the final pass
PARALLEL = 3           # scan parts asked at the same time
PAD_START, PAD_END = 0.12, 0.35
PAUSE_S = 0.45         # a silence this long between words counts as a sentence edge
EDGE_BACK_S = 3.0      # how far a boundary may move back to reach a sentence edge
EDGE_FWD_S = 4.0       # how far an end may run on to finish its sentence

WEIGHTS = {"hook": 25, "payoff": 20, "standalone": 20, "emotion": 15, "reach": 20}
RULES_WEIGHT = 30     # with campaign rules, fitting them matters as much as the hook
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
                "marks": {k: v for k, v in marks.items() if v is not None}, "reasons": reasons,
                # the critic's verdict, asked in the same call (a separate critic call costs as much again)
                "keep": d.get("keep") is not False, "doubt": str(d.get("doubt") or "")[:160],
                "fits_rules": d.get("fits_rules") is not False}
        for k in ("start", "end"):
            try:
                item[k] = to_sec(d[k])
            except (KeyError, TypeError, ValueError):
                pass
        out.append(item)
    if not out:
        raise ValueError("the AI answer had no usable picks")
    return out


def parse_edits(raw: str) -> list[dict]:
    """The edits in a ranking answer (items with "edit" and "moments"); [] when there are none."""
    try:
        items = _json_array(raw)
    except ValueError:
        return []
    out = []
    for d in items:
        if not d.get("edit") or not isinstance(d.get("moments"), list):
            continue
        moments = []
        for m in d["moments"]:
            if not isinstance(m, dict):
                continue
            item = {"start_quote": str(m.get("start_quote", "")), "end_quote": str(m.get("end_quote", "")),
                    "tr": m.get("transition") if m.get("transition") in edits_mod.TRANSITIONS else edits_mod.DEFAULT_TR}
            try:
                item["id"] = int(m["id"])
            except (KeyError, TypeError, ValueError):
                pass
            for k in ("start", "end"):
                try:
                    item[k] = to_sec(m[k])
                except (KeyError, TypeError, ValueError):
                    pass
            moments.append(item)
        out.append({"kind": d["edit"] if d["edit"] in edits_mod.KINDS else "compilation",
                    "title": str(d.get("title", "")).strip()[:80], "why": str(d.get("why", "")).strip()[:400],
                    "score": _num(d.get("score"), 0, 100, None), "moments": moments})
    return out


def build_edits(found: list[dict], cands: list[dict], words: list[dict], duration: float,
                want, avoid=None) -> list[dict]:
    """Edits from the ranking answer with every moment snapped to sentence edges, overlaps between
    an edit's own moments removed and the length kept to 15-60 s. `want` = "auto" or how many."""
    out = []
    for ed in found:
        parts: list[dict] = []
        for m in ed["moments"]:
            c = cands[m["id"] - 1] if 1 <= m.get("id", 0) <= len(cands) else None
            if c is None and not ("start" in m and "end" in m):
                continue
            s0 = m.get("start", c["start"] if c else 0.0)
            e0 = m.get("end", c["end"] if c else 0.0)
            s, e, _q = snap(words, s0, e0, m["start_quote"], m["end_quote"],
                            edits_mod.AI_MIN_PART_S, edits_mod.MAX_PART_S, duration)
            e = min(e, s + edits_mod.MAX_PART_S)
            if e - s < edits_mod.MIN_PART_S or any(min(e, p["e"]) - max(s, p["s"]) > 0.3 for p in parts):
                continue
            parts.append({"s": s, "e": e, "tr": m["tr"]})
        parts = edits_mod.fit(parts)
        total = edits_mod.total(parts)
        if len(parts) < edits_mod.MIN_PARTS or total < edits_mod.MIN_TOTAL_S - 0.05 or total > edits_mod.MAX_TOTAL_S + 0.05:
            continue
        out.append({"start": 0.0, "end": round(total, 2), "title": ed["title"] or "Best moments",
                    "why": ed["why"], "score": ed["score"], "scorecard": None,
                    "edit": {"kind": ed["kind"], "parts": parts}})
    limit = 3 if want == "auto" else max(0, int(want or 0))
    return out[:limit]


def parse_critic(raw: str) -> dict[int, tuple[bool, str, bool]]:
    out = {}
    for d in _json_array(raw):
        try:
            out[int(d["id"])] = (bool(d.get("keep", True)), str(d.get("reason", ""))[:160],
                                 d.get("fits_rules") is not False)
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


# words a sentence can't end on ("with his", "Brenda I"): a pause after them is a hesitation
DANGLING = {"a", "an", "the", "and", "or", "but", "to", "of", "with", "from", "by", "my", "your", "his",
            "their", "our", "its", "i", "if", "because", "le", "la", "les", "un", "une", "des", "du", "et",
            "mais", "je", "tu", "il", "ils", "mon", "ton", "son", "ma", "ta", "sa", "pour", "avec", "dans"}
LONG_PAUSE_S = 0.9  # after a comma or a dangling word, only a long silence ends the sentence


def _edge_after(words: list[dict], i: int) -> bool:
    """A sentence ends after word i: punctuation, or a pause (transcripts often lack punctuation)."""
    if i + 1 >= len(words) or _sentence_end(words[i]["w"]):
        return True
    gap = words[i + 1]["s"] - words[i]["e"]
    w = words[i]["w"].strip()
    if w.endswith(",") or _norm(w) in DANGLING:
        return gap >= LONG_PAUSE_S and _norm(w) not in DANGLING
    return gap >= PAUSE_S


def _edge_before(words: list[dict], i: int) -> bool:
    return i <= 0 or _edge_after(words, i - 1)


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
    # never start or end mid-sentence: move to the nearest sentence edge / pause close by
    if not _edge_before(words, si):
        back = [j for j in range(si - 1, -1, -1) if words[si]["s"] - words[j]["s"] <= EDGE_BACK_S]
        si = next((j for j in back if _edge_before(words, j)), si)
    if not _edge_after(words, ei):
        fwd = [j for j in range(ei + 1, len(words)) if words[j]["e"] - words[ei]["e"] <= EDGE_FWD_S]
        back = [j for j in range(ei - 1, si, -1) if words[ei]["e"] - words[j]["e"] <= EDGE_BACK_S]
        f = next((j for j in fwd if _edge_after(words, j)), None)
        b = next((j for j in back if _edge_after(words, j)), None)
        if f is not None and b is not None:  # the nearer edge, but finishing the sentence wins ties
            ei = b if words[ei]["e"] - words[b]["e"] < 0.6 * (words[f]["e"] - words[ei]["e"]) else f
        else:
            ei = f if f is not None else (b if b is not None else ei)
    # too long: end on the last sentence edge that fits (or the last word that fits)
    if words[ei]["e"] - words[si]["s"] > max_len + 3:
        fit = [i for i in range(si, ei + 1) if words[i]["e"] - words[si]["s"] <= max_len]
        ends = [i for i in fit if _edge_after(words, i) and words[i]["e"] - words[si]["s"] >= min_len]
        ei = (ends or fit or [si])[-1]
    # too short: run on to the next sentence edge
    if words[ei]["e"] - words[si]["s"] < min_len - 2:
        for i in range(ei + 1, len(words)):
            if words[i]["e"] - words[si]["s"] > max_len:
                break
            ei = i
            if words[i]["e"] - words[si]["s"] >= min_len and _edge_after(words, i):
                break
    # don't open or close on a filler ("um", "uh")
    while si < ei and is_filler(words[si]["w"]):
        si += 1
    while ei > si and is_filler(words[ei]["w"]):
        ei -= 1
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
OFF_BRIEF_CAP = 55  # highest score a clip that misses the campaign brief can get

def score_of(marks: dict, rules: bool, hot: float = 0.0) -> int | None:
    weights = dict(WEIGHTS)
    if rules:
        weights["rules"] = RULES_WEIGHT
    got = {k: w for k, w in weights.items() if k in marks}
    if len(got) < 3:
        return None
    total = sum(marks[k] * w for k, w in got.items()) / (10 * sum(got.values())) * 100 + 5 * hot
    if rules and marks.get("rules", 10) <= 3:
        total = min(total, OFF_BRIEF_CAP)  # off-brief clips never outrank clips that deliver the campaign
    return max(0, min(100, int(round(total))))


def _iou(a: dict, b: dict) -> float:
    inter = max(0.0, min(a["end"], b["end"]) - max(a["start"], b["start"]))
    union = max(a["end"], b["end"]) - min(a["start"], b["start"])
    return inter / union if union > 0 else 0.0


def _overlaps(a: dict, spans) -> bool:
    return any(min(a["end"], e) - max(a["start"], s) > 0.5 * (a["end"] - a["start"]) for s, e in spans)


# ----------------------------------------------------------------- the passes
def final_max(n: int) -> int:
    """Candidates worth ranking for n clips: enough for spares, not so many that ranking costs a lot."""
    return min(FINAL_MAX, max(12, 2 * n))


def chunks(duration: float) -> list[tuple[float, float]]:
    if duration <= SINGLE_PASS_S:
        return [(0.0, duration)]
    n = math.ceil(duration / CHUNK_S)
    size = duration / n
    return [(max(0.0, i * size - (OVERLAP_S if i else 0)), min(duration, (i + 1) * size)) for i in range(n)]


def scan(segs, duration, sig: Signals | None, settings, n, min_len, max_len, avoid, guidance, taste,
         log: Log, cancel, ask=None, span: tuple[float, float] | None = None) -> list[dict]:
    """`span` = only look at (start, end) of the video (a live: its newest part), in one part."""
    ask = ask or router.ask
    parts = [span] if span else chunks(duration)
    target = max(SHORTLIST, n * 3)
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
        prompt = scan_prompt(lines, f"{fmt_ts(a)} to {fmt_ts(b)}" if len(parts) > 1 or span else "the whole video",
                             dur_txt, k, min_len, max_len, [x for x in avoid if x[1] > a and x[0] < b],
                             hot, guidance, taste)
        for attempt in (1, 2):  # Claude Code sometimes stops on its turn limit: one retry
            try:
                got, prov = ask(prompt, settings, parse=parse_scan, tier="scan")
                break
            except Exception as e:  # one part failing must not sink the others
                if attempt == 2 or cancel():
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
    return out[:final_max(n)]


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
         log: Log = lambda m: None, cancel=lambda: False, ask=None, edits=None,
         span: tuple[float, float] | None = None) -> tuple[list[dict], str, dict]:
    """Returns (picks, provider, report). Picks: {start, end, title, why, score, scorecard}.
    `edits` = "auto" / a number asks the ranking call for edits too (same call, see edits.py):
    they come after the clips, with an "edit" field. `span` limits it to part of the video (see scan)."""
    ask = ask or router.ask
    avoid = list(avoid or [])
    words = all_words(segs)
    rules = bool(guidance.strip())
    report: dict = {"signals": [k for k, v in (sig.has.items() if sig else []) if v]}

    cands = scan(segs, duration, sig, settings, n, min_len, max_len, avoid, guidance, taste, log, cancel, ask, span)
    report["candidates"] = len(cands)
    if not cands:
        raise PickError("the AI found no candidates")
    provider = cands[0].get("provider", "")
    if cancel():
        return [], provider, report

    # final pass: rank + exact boundaries + scorecard
    want = min(len(cands), n + max(3, n // 2))  # spares, so the critic can drop without leaving gaps
    log(f"ranking the {len(cands)} best candidates")
    chosen: list[dict] = []
    found_edits: list[dict] = []

    def parse_both(raw: str) -> list[dict]:
        out = parse_final(raw)
        found_edits[:] = parse_edits(raw) if edits not in (None, 0, "0") else []
        return out
    try:
        final, provider = ask(final_prompt(_candidates_text(cands, segs, sig), fmt_ts(duration), want,
                                           min_len, max_len, guidance, taste, edits),
                              settings, parse=parse_both, tier="final")
        for f in final:
            if not 1 <= f["id"] <= len(cands):
                continue
            c = cands[f["id"] - 1]
            s, e, quoted = snap(words, f.get("start", c["start"]), f.get("end", c["end"]),
                                f["start_quote"], f["end_quote"], min_len, max_len, duration)
            hot = sig.window(s, e) if sig else {}
            chosen.append({"start": s, "end": e, "title": f["title"] or c["hook"][:60], "why": f["why"] or c["why"],
                           "score": score_of(f["marks"], rules, max(hot.values(), default=0)),
                           "scorecard": _scorecard(f["marks"], f["reasons"], hot), "quoted": quoted,
                           "verdict": (f["keep"], f["doubt"], f["fits_rules"])})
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
    made = build_edits(found_edits, cands, words, duration, edits) if found_edits else []
    report["edits"] = len(made)
    if cancel() or not chosen:
        return chosen[:n] + made, provider, report

    # critic: weak picks go to the back and are replaced by spares; they are only used when
    # there aren't enough strong ones (then flagged, so you see the critic's doubt).
    # By default the ranking call already gave the verdict; settings critic_pass=True asks again
    # in a separate call that sees only each clip's exact words (stricter, costs one more call).
    verdict: dict[int, tuple[bool, str, bool]] = {i: p["verdict"] for i, p in enumerate(chosen, 1) if "verdict" in p}
    if settings.get("critic_pass"):
        log("double-checking the picks")
        try:
            text = "\n\n".join(f"### Clip {i} ({p['end'] - p['start']:.0f}s): {p['title']}\n"
                               f"{clip_text(words, p['start'], p['end'])}" for i, p in enumerate(chosen, 1))
            verdict, _p = ask(critic_prompt(text, guidance), settings, parse=parse_critic, tier="final")
        except Exception as e:
            log(f"double-check skipped ({str(e)[:100]})")
            report["critic"] = f"failed: {str(e)[:200]}"
    if verdict:
        good, weak = [], []
        for i, p in enumerate(chosen, 1):
            keep, why, fits = verdict.get(i, (True, "", True))
            if why:
                p["scorecard"]["critic"] = why
            if rules and not fits:  # the critic says it misses the brief: the score must show it
                marks = p["scorecard"].setdefault("marks", {})
                marks["rules"] = min(marks.get("rules", 3), 3)
                p["score"] = score_of(marks, rules, max(p["scorecard"].get("signals", {}).values(), default=0)) \
                    if len(marks) >= 3 else min(OFF_BRIEF_CAP if p["score"] is None else p["score"], OFF_BRIEF_CAP)
            if not keep:
                p["scorecard"]["flagged"] = True
            (good if keep else weak).append(p)
        fill = weak[:max(0, n - len(good))]
        report["dropped"] = [p["title"] for p in weak[len(fill):]]
        report["flagged_kept"] = [p["title"] for p in fill]
        chosen = good + fill

    chosen = chosen[:n]
    chosen.sort(key=lambda p: (bool(p["scorecard"].get("flagged")), -(p["score"] if p["score"] is not None else -1)))
    for p in chosen:
        p.pop("quoted", None)
        p.pop("verdict", None)
    return chosen + made, provider, report
