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
from .campaigns import PLATFORMS, normalize_rules

PLATFORM_NAMES = {"tiktok": "TikTok", "instagram": "Instagram", "youtube": "YouTube", "x": "X"}
TEXT_KEYS = ("tiktok", "instagram", "youtube_title", "youtube", "x")
# what the AI also says about each clip, kept next to the texts
META_KEYS = ("sfw", "sfw_reason", "alts")
# what you set per clip in the app, kept when the AI writes the texts again
USER_KEYS = ("off", "allow")

POST_PROMPT = """You write the post text for short clips I publish on TikTok, Instagram Reels,
YouTube Shorts and X for a paid clipping campaign. For EACH clip below write:
- "tiktok": a punchy caption (max 150 characters) ending with 3-5 hashtags
- "instagram": a caption of 1-3 short lines with a hook, then 5-8 hashtags on the last line
- "youtube_title": a Shorts title (max 90 characters, no hashtags)
- "youtube": a 1-2 sentence description ending with 3 hashtags including #shorts
- "x": a post for X of max 240 characters in total: a hook line people reply to, then 1-2 hashtags
- "sfw": true if the clip itself (what is said and the topic) is safe for work on a strict platform
  like Instagram, false if it is sexual, crude, or otherwise likely to be limited there
- "sfw_reason": a few words saying why when "sfw" is false, else ""
- "alts": 2 OTHER versions of each of "tiktok", "instagram", "youtube_title" and "x", each with a
  different hook angle (question, bold claim, curiosity...) and following the same rules
  (same required tags, names and hashtags), as {{"tiktok": ["...", "..."], "instagram": [...], ...}}
Write in {language}. Never use clickbait that the clip does not deliver.
{rules}
Reply with ONLY a JSON object mapping each clip id to its texts, like:
{{"12": {{"tiktok": "...", "instagram": "...", "youtube_title": "...", "youtube": "...", "x": "...", "sfw": true, "sfw_reason": "", "alts": {{"tiktok": ["...", "..."], "instagram": ["...", "..."], "youtube_title": ["...", "..."], "x": ["...", "..."]}}}}}}

CLIPS:
{clips}
"""


def clip_text(segs, start: float, end: float) -> str:
    return " ".join(s["text"].strip() for s in segs if s["e"] > start and s["s"] < end).strip()


def text_for(clip: dict, segs) -> str:
    """What is said in a clip (`segs` = the project's transcript). An edit says what its moments say."""
    if clip.get("edit_text") is not None:
        return clip["edit_text"]
    if clip.get("edit"):
        from .edits import text_of
        return text_of(segs, clip["edit"].get("parts") or [])
    return clip_text(segs, clip["start"], clip["end"])


EDIT_BANS = re.compile(r"\b(no|not?\s+allowed|never|don'?t|do\s+not|without|avoid|banned?|forbidden|prohibited)\b[^.;\n]{0,40}"
                       r"\b(compilations?|montages?|mash-?ups?|re-?used\s+clips?|recycled\s+clips?|supercuts?)\b"
                       r"|\b(compilations?|montages?|mash-?ups?|supercuts?)\b[^.;\n]{0,25}\b(not\s+allowed|banned|forbidden|prohibited)\b",
                       re.I)


def edits_banned(rules: dict | None, rules_text: str = "") -> str | None:
    """The campaign rule that bans compilations / reused clips, if there is one."""
    r = normalize_rules(rules) if rules is not None else {"other_rules": [], "banned": [], "picking_guidance": ""}
    for line in [*r["other_rules"], *r["banned"], r["picking_guidance"], *(rules_text or "").splitlines()]:
        if line and EDIT_BANS.search(str(line)):
            return str(line).strip()[:160]
    return None


ALT_KEYS = ("tiktok", "instagram", "youtube_title", "x")


def clean_alts(d) -> dict:
    """{text key: [up to 2 other versions]} of a clip's post texts."""
    d = d if isinstance(d, dict) else {}
    out = {}
    for k in ALT_KEYS:
        v = d.get(k)
        v = [v] if isinstance(v, str) else v if isinstance(v, list) else []
        alts = [str(x).strip()[:2200] for x in v if str(x).strip()][:2]
        if alts:
            out[k] = alts
    return out


def post_prompt(clips: list[dict], segs, rules: dict, language: str | None,
                key_names: list[str] | None = None) -> str:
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
    names = [n for n in (key_names or []) if n.strip()]
    if names and r["key_names"]:
        lines.append("- Every text MUST name the people / show of this video, spelled exactly: " + ", ".join(names))
    elif names:
        lines.append("- The people / show in this video (spell them like this if you name them): " + ", ".join(names))
    elif r["key_names"]:
        lines.append("- Every text MUST name the guest / person / show of this video (from what is said)")
    for p in PLATFORMS:
        pr = r["platform_rules"][p]
        key = "youtube title or description" if p == "youtube" else f'"{p}"'
        name = PLATFORM_NAMES[p]
        if pr["mentions"]:
            lines.append(f"- The {key} text (and ONLY the {name} one) MUST include: " + ", ".join(pr["mentions"]))
        if pr["hashtags"]:
            lines.append(f"- The {key} text MUST include these hashtags: " + " ".join(pr["hashtags"]))
        if pr["banned"]:
            lines.append(f"- The {key} text must NOT contain these words: " + ", ".join(pr["banned"]))
        for n in pr["notes"]:
            lines.append(f"- {name} only: {n}")
        if pr["strictness"] == "strict":
            lines.append(f"- {name} is strict: keep the {key} text safe for work, no crude or sexual words")
    rules_txt = ("CAMPAIGN RULES (follow strictly):\n" + "\n".join(lines)) if lines else ""
    lang = {"en": "English", "fr": "French", "ar": "Arabic", "es": "Spanish"}.get(
        (r["language"] or language or "").lower(), "the same language as the clip")
    body = "\n\n".join(f"[id {c['id']}] hook title: {c.get('title') or '-'}\n"
                       f"{text_for(c, segs)[:1500]}" for c in clips)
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
            out[cid] = {key: str(v.get(key, "")).strip()[:2200] for key in TEXT_KEYS}
            sfw = v.get("sfw")
            out[cid]["sfw"] = None if sfw is None else (sfw if isinstance(sfw, bool)
                                                          else str(sfw).strip().lower() in ("true", "yes", "1"))
            out[cid]["sfw_reason"] = "" if out[cid]["sfw"] is not False else str(v.get("sfw_reason") or "").strip()[:200]
            out[cid]["alts"] = clean_alts(v.get("alts"))
    if not out:
        raise ValueError("the AI answer had no post texts for these clips")
    return out


TITLES_PROMPT = """Suggest 3 different hook titles for a short vertical clip (TikTok / Reels / Shorts).
The title sits on top of the video in the first seconds and must make people stay.
- max 7 words each, no hashtags, {emojis}, no quotes around them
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
    emojis = ("start with 1-2 emojis matching the topic, then a short topic (e.g. \"🦐⭐ Fitness routine\")"
              if r["hook_emoji"] else "no emojis")
    return TITLES_PROMPT.format(language=_lang(rules, language), emojis=emojis,
                                rules=("Campaign rules: " + " | ".join(lines)) if lines else "",
                                current=clip.get("title") or "-",
                                text=text_for(clip, segs)[:2000] or "(no speech)")


def parse_titles(raw: str) -> list[str]:
    out = [re.sub(r"\s+", " ", str(x)).strip().strip('"').strip()[:80] for x in _json_array(raw)]
    out = [x for x in out if x][:3]
    if not out:
        raise ValueError("the AI answer had no titles")
    return out


NAMES_PROMPT = """Who is in this video? List the full names of the guest(s) / main people speaking and the
name of the show, podcast or channel, as they should be written in a caption (correct spelling,
proper capitalisation). Only names you are confident about from the information below.
Video title: {title}
Channel: {channel}
Start of what is said:
{text}

Reply with ONLY a JSON array of at most 4 strings (e.g. ["Sarah Arabic", "The Apollo Show"]), [] if unknown."""


def names_prompt(job: dict, segs) -> str:
    text = " ".join(s["text"].strip() for s in segs)[:5000]
    return NAMES_PROMPT.format(title=job.get("title") or "-", channel=job.get("channel") or "-", text=text or "(no speech)")


def parse_names(raw: str) -> list[str]:
    out = []
    for x in _json_array(raw):
        n = re.sub(r"\s+", " ", str(x)).strip().strip('"').strip()[:60]
        if n and n.lower() not in {o.lower() for o in out}:
            out.append(n)
    return out[:4]


def clean_names(names) -> list[str]:
    out = []
    for x in names or []:
        n = re.sub(r"\s+", " ", str(x)).strip()[:60]
        if n and n.lower() not in {o.lower() for o in out}:
            out.append(n)
    return out[:8]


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


def rule_check(clip: dict, segs, rules: dict | None, render: engine.RenderOptions, has_logo: bool,
               key_names: list[str] | None = None, rules_text: str = "") -> list[dict]:
    """[{rule, ok, detail, platform?}] for one clip against its campaign rules. Empty without a
    campaign. Checks of one platform's post text carry its name in "platform"."""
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
        text = (text_for(clip, segs) + " " + (clip.get("title") or "")).lower()
        hits = [b for b in r["banned"] if len(b) > 2 and b.lower() in text]
        out.append({"rule": "Banned words", "ok": not hits,
                    "detail": ("mentions " + ", ".join(hits)) if hits else "none found in the speech"})
    if clip.get("edit"):
        ban = edits_banned(r, rules_text)
        out.append({"rule": "Edits allowed", "ok": ban is None,
                    "detail": f'the rules say: "{ban}"' if ban else "no rule against compilations"})
    if r["watermark_text"]:
        out.append({"rule": "Watermark", "ok": bool(render.watermark), "detail": f'"{r["watermark_text"]}" on the clip'})
    out += platform_checks(clip, r, key_names)
    return out


def platform_text(post: dict, platform: str) -> str:
    if platform == "youtube":
        return f"{post.get('youtube_title') or ''}\n{post.get('youtube') or ''}"
    return post.get(platform) or ""


def clip_platforms(clip: dict, rules: dict) -> list[str]:
    """The platforms this clip goes to: the campaign's targets minus the ones unticked on the clip."""
    r = normalize_rules(rules)
    off = set((clip.get("post") or {}).get("off") or [])
    return [p for p in (r["platforms"] or PLATFORMS) if p not in off]


def postable(clip: dict, rules: dict | None) -> set[str]:
    """Platforms a clip may be posted to: where it goes (campaign targets, not unticked) and not
    held back as not safe for work on a strict platform (unless you allowed it). Without a
    campaign, every platform."""
    if rules is None:
        return set(PLATFORMS)
    r = normalize_rules(rules)
    post = clip.get("post") or {}
    return {p for p in clip_platforms(clip, r)
            if not (r["platform_rules"][p]["strictness"] == "strict" and post.get("sfw") is False
                    and p not in (post.get("allow") or []))}


def platform_checks(clip: dict, rules: dict, key_names: list[str] | None = None) -> list[dict]:
    """Checks of the post text of each platform the clip goes to (each with a "platform" key)."""
    r = normalize_rules(rules)
    post = clip.get("post") or {}
    out = []
    names = [n for n in (key_names or []) if n.strip()]
    for p in clip_platforms(clip, r):
        pr = r["platform_rules"][p]
        if pr["strictness"] == "strict" and post.get("sfw") is False:
            allowed = p in (post.get("allow") or [])
            out.append({"rule": "Safe for work", "platform": p, "ok": allowed,
                        "detail": ("you allowed it" if allowed else "the AI flagged this clip")
                        + (f": {post['sfw_reason']}" if post.get("sfw_reason") else "")})
        # X only counts once the clip has an X text (clips written before X was added don't)
        if not post or (p == "x" and not post.get("x")):
            continue
        text = platform_text(post, p).lower()
        need = r["required_mentions"] + r["hashtags"] + pr["mentions"] + pr["hashtags"]
        if need:
            missing = [n for n in need if n.lower() not in text]
            out.append({"rule": "Mentions & hashtags", "platform": p, "ok": not missing,
                        "detail": ("missing " + ", ".join(missing)) if missing else "all in the text"})
        if r["key_names"]:
            if names:
                missing = [n for n in names if n.lower() not in text]
                out.append({"rule": "Names", "platform": p, "ok": not missing,
                            "detail": ("missing " + ", ".join(missing)) if missing else "named in the text"})
            else:
                out.append({"rule": "Names", "platform": p, "ok": False,
                            "detail": "add the people / show of this video under Names"})
        # the other platforms' tags must not leak here (e.g. an Instagram-only @handle on X)
        others = {m for q in PLATFORMS if q != p for m in r["platform_rules"][q]["mentions"]} - set(need)
        bad = [b for b in pr["banned"] if len(b) > 1 and b.lower() in text] + [m for m in others if m.lower() in text]
        if pr["banned"] or others:
            out.append({"rule": "Words to avoid", "platform": p, "ok": not bad,
                        "detail": ("contains " + ", ".join(bad)) if bad else "none in the text"})
    return out


def post_text_file(clip: dict, platforms: list[str] | None = None) -> str:
    """The post texts of a clip as a text file, for the platforms it goes to (default: all)."""
    p = clip.get("post") or {}
    if not p:
        return ""
    plats = platforms if platforms is not None else list(PLATFORMS)
    parts = []
    if "tiktok" in plats:
        parts.append(f"TIKTOK\n{p.get('tiktok', '')}\n")
    if "instagram" in plats:
        parts.append(f"INSTAGRAM REELS\n{p.get('instagram', '')}\n")
    if "youtube" in plats:
        parts.append(f"YOUTUBE SHORTS\nTitle: {p.get('youtube_title', '')}\n{p.get('youtube', '')}\n")
    if "x" in plats and p.get("x"):
        parts.append(f"X\n{p['x']}\n")
    return "\n".join(parts)


def export_clips(clips: list[tuple[dict, dict]], dest: Path, x_files: dict | None = None,
                 platforms: dict | None = None) -> list[Path]:
    """Copy approved clips (with their post texts) into dest. clips = [(clip, job)].
    x_files = {clip id: X version}: copied next to the clip as <name>_X.mp4.
    platforms = {clip id: [platforms]}: which post texts go in its text file (default: all)."""
    dest.mkdir(parents=True, exist_ok=True)
    out = []
    used: set[str] = set()
    for c, job in clips:
        src = Path(c["path"]) if c.get("path") else None
        if not src or not src.exists():
            continue
        name = f"{engine.slug(job.get('title') or 'video', 24)}_{c['idx']:02d}_{engine.slug(c.get('title') or 'clip', 40)}"
        if name in used:  # two projects whose titles start the same: keep both clips
            name += f"_p{job.get('id')}"
        used.add(name)
        target = dest / f"{name}.mp4"
        shutil.copy2(src, target)
        xf = (x_files or {}).get(c["id"])
        if xf and Path(xf).exists():
            shutil.copy2(xf, dest / f"{name}_X.mp4")
        txt = post_text_file(c, (platforms or {}).get(c["id"]))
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
        srcs += list(wd.glob("edits/*/source.mp4"))  # edits' working videos (made again from the source)
        busy = []
        for s in srcs:
            try:
                s.unlink(missing_ok=True)
            except OSError:  # Windows: open in a preview or render right now, try next round
                busy.append(s)
        if any(b.name.startswith("source.") and b.parent == wd for b in busy):
            continue
        log(f"freed source video of project {j['id']}")
        done.append(j["id"])
    return done
