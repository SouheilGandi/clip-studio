"""Compare the classic and smart pickers on videos you already processed (changes nothing).

    python -m clipstudio.compare            # the 3 latest projects that have a transcript
    python -m clipstudio.compare 12 15      # these project ids

Writes a Markdown report to <data folder>/compare/ and prints its path.
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

from . import engine
from .ai import build_prompt, learn, pick_clips, picker, signals, usage
from .campaigns import apply_campaign
from .db import DB
from .settings import Settings, app_home


def _clean_edges(words: list[dict], s: float, e: float) -> tuple[bool, bool]:
    """(starts at a sentence start, ends at a sentence end): punctuation or a pause of 0.45 s+."""
    inside = [i for i, w in enumerate(words) if w["s"] >= s - 0.05 and w["e"] <= e + 0.05]
    if not inside:
        return False, False
    a, b = inside[0], inside[-1]
    return picker._edge_before(words, a), picker._edge_after(words, b)


def _rows(picks: list[dict], words: list[dict]) -> tuple[list[str], dict]:
    out, starts, ends = [], 0, 0
    for i, p in enumerate(picks, 1):
        text = picker.clip_text(words, p["start"], p["end"]).split()
        so, eo = _clean_edges(words, p["start"], p["end"])
        starts += so
        ends += eo
        out.append(f"{i}. **{p.get('title') or '-'}** · {engine.fmt_ts(p['start'])}-{engine.fmt_ts(p['end'])} "
                   f"({p['end'] - p['start']:.0f}s) · score {p.get('score')}  \n"
                   f"   start {'clean' if so else 'MID-SENTENCE'}: \"{' '.join(text[:12])}...\"  \n"
                   f"   end {'clean' if eo else 'CUT OFF'}: \"...{' '.join(text[-10:])}\"  \n"
                   f"   why: {p.get('why', '')}")
        sc = p.get("scorecard") or {}
        if sc.get("marks"):
            out.append("   marks: " + ", ".join(f"{k} {v}" for k, v in sc["marks"].items()) +
                       (f" · signals {sc['signals']}" if sc.get("signals") else "") +
                       (f" · critic: {sc['critic']}" if sc.get("critic") else ""))
    n = max(1, len(picks))
    return out, {"clips": len(picks), "clean_starts": f"{starts}/{len(picks)}", "clean_ends": f"{ends}/{len(picks)}",
                 "avg_len": round(sum(p["end"] - p["start"] for p in picks) / n)}


def compare_job(db: DB, settings: Settings, job: dict, log=print) -> str:
    workdir = Path(job["workdir"])
    segs = json.loads((workdir / "transcript.json").read_text(encoding="utf-8"))
    duration = job.get("duration") or segs[-1]["e"]
    s = settings.get()
    opts = {**s, **(job.get("options") or {})}
    campaign = db.campaign(job["campaign_id"]) if job.get("campaign_id") else None
    opts, _render, guidance = apply_campaign(opts, dict(s["render"]), campaign, set(job.get("options") or {}))
    n, mn, mx = int(opts["num_picks"]), int(opts["min_len"]), int(opts["max_len"])
    words = picker.all_words(segs)
    lines = [f"## {job.get('title') or job['source']} (project {job['id']}, {engine.fmt_ts(duration)})", ""]

    log(f"[{job['id']}] classic picker")
    t0 = time.time()
    try:
        m = usage.Meter()
        classic, prov = pick_clips(build_prompt(engine.transcript_lines(segs), engine.fmt_ts(duration), n, mn, mx,
                                                guidance=guidance), {**opts, usage.METER_KEY: m})
        rows, stats = _rows(classic, words)
        stats["usage"] = m.as_dict()
        lines += [f"### Classic (one prompt, {prov}, {time.time() - t0:.0f}s) · {stats}", "", *rows, ""]
    except Exception as e:
        lines += [f"### Classic failed: {e}", ""]

    log(f"[{job['id']}] smart picker")
    t0 = time.time()
    try:
        src = next(workdir.glob("source.*"), None)
        sig = picker.Signals(signals.collect(workdir, src, job.get("source") or "", duration, log), duration,
                              picker.all_words(segs))
        taste = learn.prompt_block(learn.summarize(db.feedback_clips(job.get("campaign_id"), exclude_job=job["id"])))
        m = usage.Meter()
        smart, prov, report = picker.pick(segs, duration, {**opts, usage.METER_KEY: m}, n, mn, mx, [], guidance,
                                          sig, taste, log)
        rows, stats = _rows(smart, words)
        stats["usage"] = m.as_dict()
        lines += [f"### Smart ({prov}, {time.time() - t0:.0f}s) · {stats}", "",
                  f"signals found: {report.get('signals') or 'none'} · candidates: {report.get('candidates')} · "
                  f"ranking: {report.get('final')} · critic dropped: {report.get('dropped', report.get('critic'))} · "
                  f"kept despite critic: {report.get('flagged_kept') or 'none'} · "
                  f"taste examples: {'yes' if taste else 'none yet'}", "", *rows, ""]
    except Exception as e:
        lines += [f"### Smart failed: {e}", ""]
    return "\n".join(lines)


def usage_job(db: DB, settings: Settings, job: dict, log=print) -> str:
    """Smart picking the old way (full Claude Code prompt, Opus ranking, separate critic) and the
    lean way on the same video, with what each used. The old way here still has the shorter
    transcript, so the saving shown is a little lower than the real one."""
    from .ai import claude_code
    workdir = Path(job["workdir"])
    segs = json.loads((workdir / "transcript.json").read_text(encoding="utf-8"))
    duration = job.get("duration") or segs[-1]["e"]
    s = settings.get()
    opts = {**s, **(job.get("options") or {})}
    campaign = db.campaign(job["campaign_id"]) if job.get("campaign_id") else None
    opts, _render, guidance = apply_campaign(opts, dict(s["render"]), campaign, set(job.get("options") or {}))
    n, mn, mx = int(opts["num_picks"]), int(opts["min_len"]), int(opts["max_len"])
    words = picker.all_words(segs)
    src = next(workdir.glob("source.*"), None)
    sig = picker.Signals(signals.collect(workdir, src, job.get("source") or "", duration, log), duration, words)
    lines = [f"## {job.get('title') or job['source']} (project {job['id']}, {engine.fmt_ts(duration)})", ""]
    runs = {"before": {**opts, "claude_final_model": "opus", "claude_scan_effort": "", "claude_final_effort": "",
                       "claude_effort": "", "critic_pass": True},
            "after": dict(opts)}
    got = {}
    for name, o in runs.items():
        log(f"[{job['id']}] {name}")
        claude_code._lean_ok = name == "after"
        m = usage.Meter()
        t0 = time.time()
        try:
            picks, prov, _rep = picker.pick(segs, duration, {**o, usage.METER_KEY: m}, n, mn, mx, [], guidance, sig,
                                            "", log)
            rows, stats = _rows(picks, words)
            got[name] = m.as_dict()
            lines += [f"### {name} ({prov}, {time.time() - t0:.0f}s) · {stats} · usage {got[name]}", "", *rows, ""]
        except Exception as e:
            lines += [f"### {name} failed: {e}", ""]
    claude_code._lean_ok = True
    if "before" in got and "after" in got and got["before"]["cost"]:
        b, a = got["before"], got["after"]
        lines.insert(1, f"**Saving: {100 * (1 - a['cost'] / b['cost']):.0f}% of plan usage (API-price measure), "
                        f"{100 * (1 - a['tokens'] / max(1, b['tokens'])):.0f}% of tokens** "
                        f"(before ${b['cost']:.2f} / {b['tokens']} tokens / {b['calls']} calls, "
                        f"after ${a['cost']:.2f} / {a['tokens']} tokens / {a['calls']} calls)")
    return "\n".join(lines)


def main(argv: list[str]) -> Path:
    home = app_home()
    # work on a copy, so the live database is never migrated or changed by a comparison
    tmp = Path(tempfile.mkdtemp(prefix="clipstudio_compare_"))
    shutil.copy2(home / "clipstudio.db", tmp / "clipstudio.db")
    db, settings = DB(tmp / "clipstudio.db"), Settings(home / "settings.json")
    measure = "--usage" in argv
    argv = [a for a in argv if a != "--usage"]
    if argv:
        jobs = [db.job(int(a)) for a in argv]
    else:
        jobs = sorted((j for j in db.jobs() if j.get("workdir") and (Path(j["workdir"]) / "transcript.json").exists()),
                      key=lambda j: -j["id"])[:3]
    jobs = [j for j in jobs if j and j.get("workdir") and (Path(j["workdir"]) / "transcript.json").exists()]
    if not jobs:
        raise SystemExit("no processed projects with a transcript found")
    title = "AI usage before vs after" if measure else "Classic vs smart clip picking"
    parts = [f"# {title} ({time.strftime('%Y-%m-%d %H:%M')})", ""]
    for j in jobs:
        parts.append(usage_job(db, settings, j) if measure else compare_job(db, settings, j))
    out = home / "compare" / f"compare_{time.strftime('%Y%m%d_%H%M%S')}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(parts), encoding="utf-8")
    print(out)
    return out


if __name__ == "__main__":
    main(sys.argv[1:])
