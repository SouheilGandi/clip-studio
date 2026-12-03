"""Getting clips out of the app: post captions per platform, the campaign rule check,
export of approved clips to a ready-to-post folder, and clean-up of big source videos."""
from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path
from typing import Callable

from . import engine
from .campaigns import normalize_rules

PLATFORMS = ("tiktok", "instagram", "youtube", "x")

POST_PROMPT = """You write the post text for short clips I publish on TikTok, Instagram Reels,
YouTube Shorts and X for a paid clipping campaign. For EACH clip below write:
- "tiktok": a punchy caption (max 150 characters) ending with 3-5 hashtags
- "instagram": a caption of 1-3 short lines with a hook, then 5-8 hashtags on the last line
- "youtube_title": a Shorts title (max 90 characters, no hashtags)
- "youtube": a 1-2 sentence description ending with 3 hashtags including #shorts
- "x": a post for X of max 240 characters in total: a hook line people reply to, then 1-2 hashtags
Write in {language}. Never use clickbait that the clip does not deliver.
{rules}
Reply with ONLY a JSON object mapping each clip id to its texts, like:
{{"12": {{"tiktok": "...", "instagram": "...", "youtube_title": "...", "youtube": "...", "x": "..."}}}}

CLIPS:
{clips}
"""


def clip_text(segs, start: float, end: float) -> str:
    return " ".join(s["text"].strip() for s in segs if s["e"] > start and s["s"] < end).strip()


def post_prompt(clips: list[dict], segs, rules: dict, language: str | None) -> str:
    r = normalize_rules(rules)
    lines = []
    if r["required_mentions"]:
        lines.append("- Every text MUST include: " + ", ".join(r["required_mentions"]))
    if r["hashtags"]:
        lines.append("- Every text MUST include these hashtags: " + " ".join(r["hashtags"]))
    if r["banned"]:
        lines.append("- Never mention: " + "; ".join(r["banned"]))
    for x in r["other_rules"]:
        lines.append(f"- {x}")
    rules_txt = ("CAMPAIGN RULES (follow strictly):\n" + "\n".join(lines)) if lines else ""
    lang = {"en": "English", "fr": "French", "ar": "Arabic", "es": "Spanish"}.get(
        (r["language"] or language or "").lower(), "the same language as the clip")
    body = "\n\n".join(f"[id {c['id']}] hook title: {c.get('title') or '-'}\n"
                       f"{clip_text(segs, c['start'], c['end'])[:1500]}" for c in clips)
    return POST_PROMPT.format(language=lang, rules=rules_txt, clips=body)


def parse_posts(raw: str, ids: list[int]) -> dict[int, dict]:
    a, b = raw.find("{"), raw.rfind("}")
    if a < 0 or b <= a:
        raise ValueError("no JSON object in the AI answer")
    data = json.loads(raw[a:b + 1])
    out = {}
    for k, v in data.items():
        try:
            cid = int(re.sub(r"\D", "", str(k)))
        except ValueError:
            continue
        if cid in ids and isinstance(v, dict):
            out[cid] = {key: str(v.get(key, "")).strip()[:2200]
                        for key in ("tiktok", "instagram", "youtube_title", "youtube", "x")}
    if not out:
        raise ValueError("the AI answer had no post texts for these clips")
    return out


TITLES_PROMPT = """Suggest 3 different hook titles for a short vertical clip (TikTok / Reels / Shorts).
The title sits on top of the video in the first seconds and must make people stay.
- max 7 words each, no hashtags, no emojis, no quotes around them
- each one a different angle (curiosity, bold claim, question...)
- never promise something the clip does not deliver
Write in {language}.
{rules}
Current title: {current}
What is said in the clip:
{text}

Reply with ONLY a JSON array of 3 strings."""

CLEAN_PROMPT = """These are the on-screen subtitle lines of a short clip, made by automatic transcription.
Fix transcription mistakes (wrong or misheard words, names, brands), spelling and punctuation.
Keep the same language, the same meaning and roughly the same words: do NOT rewrite or summarize.
Keep EXACTLY {n} lines in the same order: line i stays line i (the timing is fixed).
{rules}
Reply with ONLY a JSON array of {n} strings.

LINES:
{lines}"""


def _lang(rules: dict, language: str | None) -> str:
    return {"en": "English", "fr": "French", "ar": "Arabic", "es": "Spanish"}.get(
        (normalize_rules(rules)["language"] or language or "").lower(), "the same language as the clip")


def _json_array(raw: str) -> list:
    a, b = raw.find("["), raw.rfind("]")
    if a < 0 or b <= a:
        raise ValueError("no JSON array in the AI answer")
    data = json.loads(raw[a:b + 1])
    if not isinstance(data, list):
        raise ValueError("the AI answer is not a list")
    return data


def titles_prompt(clip: dict, segs, rules: dict, language: str | None) -> str:
    r = normalize_rules(rules)
    lines = []
    if r["banned"]:
        lines.append("Never mention: " + "; ".join(r["banned"]))
    lines += r["other_rules"][:6]
    return TITLES_PROMPT.format(language=_lang(rules, language),
                                rules=("Campaign rules: " + " | ".join(lines)) if lines else "",
                                current=clip.get("title") or "-",
                                text=clip_text(segs, clip["start"], clip["end"])[:2000] or "(no speech)")


def parse_titles(raw: str) -> list[str]:
    out = [re.sub(r"\s+", " ", str(x)).strip().strip('"').strip()[:80] for x in _json_array(raw)]
    out = [x for x in out if x][:3]
    if not out:
        raise ValueError("the AI answer had no titles")
    return out


def clean_prompt(lines: list[dict], rules: dict) -> str:
    r = normalize_rules(rules)
    names = r["required_mentions"]
    hint = ("Names that may appear and must be spelled like this: " + ", ".join(names)) if names else ""
    return CLEAN_PROMPT.format(n=len(lines), rules=hint,
                               lines="\n".join(f"{i + 1}. {l['text']}" for i, l in enumerate(lines)))


def parse_clean(raw: str, lines: list[dict]) -> list[dict]:
    texts = _json_array(raw)
    if len(texts) != len(lines):
        raise ValueError(f"the AI returned {len(texts)} lines instead of {len(lines)}")
    return [{"s": l["s"], "e": l["e"],
             "text": re.sub(r"^\d+\.\s*", "", str(t)).strip()[:300] or l["text"]}
            for l, t in zip(lines, texts)]


def rule_check(clip: dict, segs, rules: dict | None, render: engine.RenderOptions, has_logo: bool) -> list[dict]:
    """[{rule, ok, detail}] for one clip against its campaign rules. Empty without a campaign."""
    if rules is None:
        return []
    r = normalize_rules(rules)
    out = []
    length = clip["end"] - clip["start"]
    if r["min_len"] or r["max_len"]:
        lo, hi = r["min_len"] or 0, r["max_len"] or 10 ** 6
        out.append({"rule": "Length", "ok": lo <= length <= hi,
                    "detail": f"{length:.0f}s (allowed {r['min_len'] or 0}-{r['max_len'] or '∞'}s)"})
    if r["logo_required"]:
        out.append({"rule": "Logo", "ok": has_logo, "detail": "on the clip" if has_logo else "campaign has no logo yet"})
    if r["captions"] is not None:
        ok = render.captions == r["captions"]
        out.append({"rule": "Captions", "ok": ok, "detail": ("required" if r["captions"] else "not allowed")
                    + ("" if ok else ", the clip doesn't match")})
    if r["hook_title"] is not None:
        shown = bool(render.title and (clip.get("title") or "").strip())
        out.append({"rule": "Hook title", "ok": shown == r["hook_title"],
                    "detail": "required" if r["hook_title"] else "not allowed"})
    if r["banned"]:
        text = (clip_text(segs, clip["start"], clip["end"]) + " " + (clip.get("title") or "")).lower()
        hits = [b for b in r["banned"] if len(b) > 2 and b.lower() in text]
        out.append({"rule": "Banned words", "ok": not hits,
                    "detail": ("mentions " + ", ".join(hits)) if hits else "none found in the speech"})
    post = clip.get("post") or {}
    if post and (r["required_mentions"] or r["hashtags"]):
        need = r["required_mentions"] + r["hashtags"]
        # X only counts once the clip has an X text (clips written before X was added don't)
        plats = [p for p in ("tiktok", "instagram", "youtube", "x") if p != "x" or post.get("x")]
        missing = [n for n in need if not all(n.lower() in (post.get(p) or "").lower() for p in plats)]
        out.append({"rule": "Mentions & hashtags", "ok": not missing,
                    "detail": ("missing " + ", ".join(missing)) if missing else "in every post text"})
    return out


def post_text_file(clip: dict) -> str:
    p = clip.get("post") or {}
    if not p:
        return ""
    return (f"TIKTOK\n{p.get('tiktok', '')}\n\nINSTAGRAM REELS\n{p.get('instagram', '')}\n\n"
            f"YOUTUBE SHORTS\nTitle: {p.get('youtube_title', '')}\n{p.get('youtube', '')}\n"
            + (f"\nX\n{p['x']}\n" if p.get("x") else ""))


def export_clips(clips: list[tuple[dict, dict]], dest: Path, x_files: dict | None = None) -> list[Path]:
    """Copy approved clips (with their post texts) into dest. clips = [(clip, job)].
    x_files = {clip id: X version}: copied next to the clip as <name>_X.mp4."""
    dest.mkdir(parents=True, exist_ok=True)
    out = []
    for c, job in clips:
        src = Path(c["path"]) if c.get("path") else None
        if not src or not src.exists():
            continue
        name = f"{engine.slug(job.get('title') or 'video', 24)}_{c['idx']:02d}_{engine.slug(c.get('title') or 'clip', 40)}"
        target = dest / f"{name}.mp4"
        shutil.copy2(src, target)
        xf = (x_files or {}).get(c["id"])
        if xf and Path(xf).exists():
            shutil.copy2(xf, dest / f"{name}_X.mp4")
        txt = post_text_file(c)
        if txt:
            (dest / f"{name}.txt").write_text(txt, encoding="utf-8")
        out.append(target)
    return out


def cleanup_sources(jobs: list[dict], days: float, now: float | None = None,
                    log: Callable[[str], None] = lambda m: None) -> list[int]:
    """Delete source videos of projects exported more than `days` ago. Clips are kept.
    Returns the ids of the projects cleaned."""
    if days <= 0:
        return []
    now = now or time.time()
    done = []
    for j in jobs:
        exp = (j.get("options") or {}).get("exported_at")
        if not exp or now - float(exp) < days * 86400 or not j.get("workdir"):
            continue
        wd = Path(j["workdir"])
        srcs = list(wd.glob("source.*")) if wd.is_dir() else []
        if not srcs:
            continue
        for s in srcs:
            s.unlink(missing_ok=True)
        log(f"freed source video of project {j['id']}")
        done.append(j["id"])
    return done
