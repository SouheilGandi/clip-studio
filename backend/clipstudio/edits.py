"""Edits: one short video stitched from several moments of a source, joined with transitions.

An edit is stored as a clip whose `edit` field holds
    {"kind": "compilation" | "story", "parts": [{"s": 12.3, "e": 19.8, "tr": "fade", "job": 4}, ...]}
with the parts in play order (`tr` is the transition INTO that part; the first part's is unused).
`job` is the project (video) a part comes from; without it, the part is from the edit's own project.
Parts of different videos are scaled onto the first part's frame size (black bars where the
shapes differ), so cuts between sources stay clean.

To keep every other feature working (live preview, framing, captions, motion, render, posting),
the parts are first joined into a small working video, `edits/<clip id>/source.mp4`, with a
matching transcript. The edit is then a normal clip on that video: its start/end are seconds of
the edit's own timeline (0 .. total). The working video is made again whenever the parts change.
"""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from typing import Callable

from . import engine
from .styles import ass_escape, ass_t
from .transitions import MAX_D, MIN_D, XFADE

KINDS = ("compilation", "story")
# preset -> ffmpeg xfade transition
TRANSITIONS = XFADE   # preset -> ffmpeg xfade transition (transitions.py)
DEFAULT_TR = "fade"
TR_S = 0.4             # default transition length (the two moments overlap this long); a part's "d" overrides it
MIN_PARTS, MAX_PARTS = 2, 6
MIN_PART_S, MAX_PART_S = 3.0, 15.0   # every moment is 3-15 s, picked by the AI or trimmed by hand
AI_MIN_PART_S = MIN_PART_S
MIN_TOTAL_S, MAX_TOTAL_S = 15.0, 60.0
CARD_S = 1.2           # number cards ("#3") show this long at the start of each moment


class EditError(ValueError):
    pass


# ----------------------------------------------------------------- timeline
def part_len(p: dict) -> float:
    return float(p["e"]) - float(p["s"])


def tr_len(parts: list[dict], i: int) -> float:
    """Length of the transition into part i (0 for the first part)."""
    if i <= 0 or i >= len(parts):
        return 0.0
    return float(parts[i].get("d") or TR_S)


def offsets(parts: list[dict]) -> list[float]:
    """Where each part starts on the edit's timeline (the transitions overlap neighbours)."""
    out, t = [], 0.0
    for i, p in enumerate(parts):
        out.append(t)
        t += part_len(p) - tr_len(parts, i + 1)
    return out


def total(parts: list[dict]) -> float:
    if not parts:
        return 0.0
    return offsets(parts)[-1] + part_len(parts[-1])


def clean(edit: dict | None, duration=None, strict_total: bool = True, default_tr: str | None = None) -> dict:
    """A valid edit or EditError with a reason a person can read. `duration` = the source's length
    (a number), or a function giving the length of a part's project (job id or None).
    `default_tr` = the transition for moments that name none (the campaign's default)."""
    default_tr = default_tr if default_tr in TRANSITIONS else DEFAULT_TR
    if not isinstance(edit, dict):
        raise EditError("an edit needs its moments")
    kind = edit.get("kind") if edit.get("kind") in KINDS else "compilation"
    parts = []
    for p in edit.get("parts") or []:
        try:
            s, e = max(0.0, float(p["s"])), float(p["e"])
        except (KeyError, TypeError, ValueError):
            continue
        tr = p.get("tr") if p.get("tr") in TRANSITIONS else default_tr
        job = p.get("job")
        try:
            job = int(job) if job not in (None, "") else None
        except (TypeError, ValueError):
            job = None
        dur = duration(job) if callable(duration) else duration
        if dur:
            e = min(e, float(dur))
        if e - s < MIN_PART_S - 1e-6:
            raise EditError(f"each moment must be at least {MIN_PART_S:g} s long")
        if e - s > MAX_PART_S + 1e-6:
            raise EditError(f"each moment can be at most {MAX_PART_S:g} s long")
        part = {"s": round(s, 2), "e": round(e, 2), "tr": tr}
        if p.get("d") not in (None, "") and parts:
            try:
                d = round(min(MAX_D, max(MIN_D, float(p["d"]))), 2)
                if abs(d - TR_S) > 1e-6:
                    part["d"] = d
            except (TypeError, ValueError):
                pass
        if job is not None:
            part["job"] = job
        parts.append(part)
    if len(parts) < MIN_PARTS:
        raise EditError(f"an edit needs at least {MIN_PARTS} moments")
    if len(parts) > MAX_PARTS:
        raise EditError(f"an edit can have at most {MAX_PARTS} moments")
    t = total(parts)
    if strict_total and t > MAX_TOTAL_S + 0.05:
        raise EditError(f"this edit would be {t:.0f} s, the most is {MAX_TOTAL_S:g} s: shorten or remove a moment")
    return {"kind": kind, "parts": parts}


def fit(parts: list[dict]) -> list[dict]:
    """Drop moments from the end until the edit is at most MAX_TOTAL_S (AI drafts)."""
    parts = list(parts)
    while len(parts) > MIN_PARTS and total(parts) > MAX_TOTAL_S:
        parts.pop()
    return parts


def key(edit: dict) -> str:
    return hashlib.sha1(json.dumps(edit["parts"], sort_keys=True).encode()).hexdigest()[:12]


# ----------------------------------------------------------------- transcript
def remap_segs(segs, parts: list[dict]) -> list[dict]:
    """The source transcript moved onto the edit's timeline: one segment per part, holding the
    words spoken inside it. Words in the overlap of a transition go to the side they're closer to.
    `segs` = the transcript, or a function giving the transcript of a part's project (job id or None)."""
    out = []
    offs = offsets(parts)
    cache: dict = {}

    def words_of(job):
        if job not in cache:
            ss = segs(job) if callable(segs) else segs
            cache[job] = [w for seg in ss for w in seg.get("words", [])]
        return cache[job]
    for i, (p, off) in enumerate(zip(parts, offs)):
        words = words_of(p.get("job"))
        lo = p["s"] + tr_len(parts, i) / 2
        hi = p["e"] - tr_len(parts, i + 1) / 2
        ws = []
        for w in words:
            mid = (w["s"] + w["e"]) / 2
            if lo <= mid < hi:
                ws.append({**w, "s": round(max(w["s"], p["s"]) - p["s"] + off, 3),
                           "e": round(min(w["e"], p["e"]) - p["s"] + off, 3)})
        if ws:
            out.append({"s": ws[0]["s"], "e": ws[-1]["e"], "text": " ".join(w["w"].strip() for w in ws).strip(),
                        "words": ws})
    return out


def text_of(segs, parts: list[dict]) -> str:
    """What is said in the edit, moment by moment (for post texts and rule checks)."""
    return " / ".join(s["text"] for s in remap_segs(segs, parts))


# ----------------------------------------------------------------- number cards
def cards(edit: dict) -> list[dict]:
    """Number cards for a compilation: a countdown (#N ... #1), one at the start of each moment."""
    if edit.get("kind") != "compilation":
        return []
    parts = edit["parts"]
    n = len(parts)
    return [{"t": round(off, 2), "text": f"#{n - i}"} for i, off in enumerate(offsets(parts))]


def add_cards(ass: str, items: list[dict], start: float, size: tuple[int, int] = (engine.OUT_W, engine.OUT_H),
              font: str = "Arial Black") -> str:
    """Add the number cards to an .ass file. `start` = edit-timeline second the clip starts at."""
    if not items:
        return ass
    fw, fh = size
    px = int(fh * 0.085)
    style = (f"Style: Card,{font},{px},&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,"
             f"{max(4, px // 12)},3,5,40,40,0,1")
    ass = ass.replace("\n\n[Events]", f"\n{style}\n\n[Events]", 1)
    lines = []
    for c in items:
        a = c["t"] - start
        if a + CARD_S <= 0:
            continue
        a = max(0.0, a)
        pop = r"{\an5\pos(%d,%d)\fscx60\fscy60\t(0,140,\fscx110\fscy110)\t(140,240,\fscx100\fscy100)\fad(60,180)}" % (
            fw // 2, int(fh * 0.36))
        lines.append(f"Dialogue: 3,{ass_t(a)},{ass_t(a + CARD_S)},Card,,0,0,0,,{pop}{ass_escape(c['text'])}")
    return ass.rstrip("\n") + "\n" + "\n".join(lines) + "\n"


# ----------------------------------------------------------------- the working video
def _graph(parts: list[dict], fps: float, audio: bool, size: tuple[int, int] | None = None,
           has_audio: list[bool] | None = None) -> str:
    """filter_complex joining one input per part. `size` scales every part onto that frame
    (several videos); `has_audio[i]` False gives that part silence."""
    n = len(parts)
    g = []
    fit = ""
    if size:
        w, h = size[0] // 2 * 2, size[1] // 2 * 2
        fit = (f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
               f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,")
    for i in range(n):
        g.append(f"[{i}:v]{fit}fps={fps:.3f},settb=AVTB,format=yuv420p,setpts=PTS-STARTPTS[v{i}]")
        if audio:
            if has_audio is None or has_audio[i]:
                g.append(f"[{i}:a]aresample=48000,aformat=channel_layouts=stereo,asetpts=PTS-STARTPTS[a{i}]")
            else:
                g.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={part_len(parts[i]):.3f}[a{i}]")
    offs = offsets(parts)
    v, a = "v0", "a0"
    for i in range(1, n):
        tr = TRANSITIONS.get(parts[i].get("tr") or DEFAULT_TR, "fade")
        off = offs[i]
        d = tr_len(parts, i)
        g.append(f"[{v}][v{i}]xfade=transition={tr}:duration={d:.3f}:offset={off:.3f}[x{i}]")
        v = f"x{i}"
        if audio:
            g.append(f"[{a}][a{i}]acrossfade=d={d:.3f}:c1=tri:c2=tri[y{i}]")
            a = f"y{i}"
    return ";".join(g) + f";[{v}]null[vout]" + (f";[{a}]anull[aout]" if audio else "")


def build(src, parts: list[dict], out: Path, cancel: Callable[[], bool] = lambda: False) -> Path:
    """Join `parts` into `out` with their transitions (near-lossless working copy). `src` = the
    video, or a function giving the video of a part's project (job id or None)."""
    from . import reframe
    out.parent.mkdir(parents=True, exist_ok=True)
    srcs = [Path(src(p.get("job")) if callable(src) else src) for p in parts]
    fps = engine.probe_fps(srcs[0]) or 30.0
    auds = {str(x): engine.has_audio(x) for x in set(srcs)}
    has = [auds[str(x)] for x in srcs]
    audio = any(has)
    size = reframe.probe_size(srcs[0]) if len({str(x) for x in srcs}) > 1 else None
    inputs = []
    for p, x in zip(parts, srcs):
        inputs += ["-ss", f"{p['s']:.3f}", "-t", f"{part_len(p):.3f}", "-i", str(x)]
    tmp = out.with_name(out.stem + ".part.mp4")

    def run(ps: list[dict]) -> None:
        engine._run(["ffmpeg", "-y", "-loglevel", "error", *inputs, "-filter_complex",
                     _graph(ps, fps, audio, size, has),
                     "-map", "[vout]", *(["-map", "[aout]", "-c:a", "aac", "-b:a", "256k"] if audio else []),
                     "-c:v", "libx264", "-preset", "veryfast", "-crf", "12", "-pix_fmt", "yuv420p",
                     "-g", str(max(1, int(fps // 2))), "-movflags", "+faststart", str(tmp)], cancel)
    try:
        run(parts)
    except RuntimeError:
        if all((p.get("tr") or DEFAULT_TR) == DEFAULT_TR for p in parts[1:]):
            raise
        run([{**p, "tr": DEFAULT_TR} for p in parts])  # an old ffmpeg without that transition: plain fades
    tmp.replace(out)
    return out


def folder(workdir: Path, clip_id: int) -> Path:
    return workdir / "edits" / str(clip_id)


def ensure(workdir: Path, clip_id: int, src, segs, edit: dict,
           cancel: Callable[[], bool] = lambda: False) -> tuple[Path, list[dict], float]:
    """The edit's working video and transcript, made once per set of parts. `src` / `segs` are
    the project's video and transcript, or functions of a part's project (see build, remap_segs).
    Returns (video, transcript on the edit's timeline, length)."""
    d = folder(workdir, clip_id)
    video, tr, keyf = d / "source.mp4", d / "transcript.json", d / "key.txt"
    k = key(edit)
    if not (video.exists() and tr.exists() and keyf.exists() and keyf.read_text().strip() == k):
        if d.exists():  # caches (framing, previews, motion) of the old parts are stale
            shutil.rmtree(d, ignore_errors=True)
        build(src, edit["parts"], video, cancel)
        tr.write_text(json.dumps(remap_segs(segs, edit["parts"]), ensure_ascii=False), encoding="utf-8")
        keyf.write_text(k)
    return video, json.loads(tr.read_text(encoding="utf-8")), total(edit["parts"])


def describe(edit: dict) -> str:
    kind = "Compilation" if edit.get("kind") == "compilation" else "Story recut"
    return f"{kind} of {len(edit['parts'])} moments, {total(edit['parts']):.0f} s"


def jobs_of(edit: dict | None, own: int) -> list[int]:
    """Every project an edit takes moments from (its own first)."""
    out = [own]
    for p in (edit or {}).get("parts") or []:
        j = p.get("job")
        if j is not None and j not in out:
            out.append(j)
    return out
