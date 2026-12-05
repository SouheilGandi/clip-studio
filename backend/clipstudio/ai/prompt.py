PROMPT = """You are my short-form clip editor. Below is a timestamped transcript of a
campaign video I am allowed to clip. Pick the {n} best moments for TikTok / Reels / Shorts.

Rules for a good pick:
- {min_len} to {max_len} seconds long, starts EXACTLY on the hook sentence (no warm-up, no "so, um").
- The first 2 seconds must create curiosity, conflict, a bold claim, or emotion.
- Must make sense with zero context and end on a payoff (punchline, answer, reveal).
- Prefer: strong opinions, surprising facts, stories, funny moments, heated exchanges.
- No overlapping picks. Use the transcript timestamps (seconds).
{avoid}{guidance}
Reply with ONLY a JSON array, nothing else, like:
[{{"start": 83.2, "end": 121.5, "title": "He lost everything in 1 day", "why": "...", "score": 87}}]
"title" is a 3-7 word on-screen hook shown at the top for the first seconds, written in the
same language as the video. "score" is your 0-100 estimate of how well the clip will perform
(hook strength, payoff, shareability{rules_fit}); be honest and spread the scores out.

TRANSCRIPT (video length {dur}):
"""


def build_prompt(transcript: str, duration: str, n: int = 5, min_len: int = 20, max_len: int = 60,
                 avoid: list[tuple[float, float]] | None = None, guidance: str = "") -> str:
    avoid_txt = ""
    if avoid:
        spans = ", ".join(f"{s:.1f}-{e:.1f}" for s, e in avoid)
        avoid_txt = f"- Do NOT reuse or overlap these already-used ranges (seconds): {spans}\n"
    return PROMPT.format(n=n, min_len=min_len, max_len=max_len, dur=duration, avoid=avoid_txt,
                         guidance=guidance, rules_fit=", fit with the campaign rules" if guidance else "") + transcript


# ----------------------------------------------------------------- smart picker (two passes)
GOOD_CLIP = """What makes a clip go far:
- HOOK: the first 2 seconds grab a stranger scrolling (bold claim, conflict, question, shock, laugh).
  Start ON the hook sentence, never on warm-up ("so", "um", "anyway", greetings, context-setting).
- PAYOFF: it ends right after the punchline / answer / reveal / reaction, not mid-thought, not trailing off.
- STANDALONE: someone who never saw this video understands it with zero context.
- EMOTION: funny, shocking, heated, inspiring, relatable or controversial beats calm and informative.
- REACH: a topic many people care about (money, relationships, drama, fame, life advice, a famous
  name, a universal feeling) beats inside jokes or niche details only fans get.
Lines ending with <<...>> are where something happened: "replayed N%" = YouTube viewers rewatched
it, "chat xN" = live chat went N times faster than normal, "laugh/cheer" = laughing, cheering or
screaming right after the line, "laughing" = laughter in the transcript, "loud" = shouting / hype,
"fast talk" = someone suddenly talking much faster (excited, heated).
They are strong hints, not orders: a hot line still needs a hook and a payoff around it."""

SCAN = """You are scouting a long video for short-form clips (TikTok / Reels / Shorts).
Below is ONE part of its transcript ({part}). Find the {k} most promising moments in this part.

{good}
- Each moment {min_len}-{max_len} seconds, inside this part, no overlaps with each other.
- If campaign rules are given below, only moments that deliver what they ask count.
{avoid}{hot}{guidance}{taste}
Reply with ONLY a JSON array, nothing else:
[{{"start": 83.2, "end": 121.5, "hook": "the opening line", "why": "short reason", "potential": 74}}]
"potential" = 0-100, how far this could go; be honest and spread the numbers out.

TRANSCRIPT PART (each line starts at [second]; whole video is {dur}):
"""

FINAL = """You are the senior editor choosing which short-form clips (TikTok / Reels / Shorts) to post.
Scouts found the candidates below. Choose the {n} best (fewer only if the rest are truly weak), best first.

{good}
{guidance}{taste}
For each chosen clip set EXACT boundaries inside its excerpt:
- "start_quote": the first 4-8 words of the clip, copied exactly from the transcript. It must be the
  START of a sentence or of a speaker's turn (the hook line), never words from the middle of a sentence.
- "end_quote": the last 4-8 words of the clip, copied exactly: the END of the payoff sentence, so it
  never stops mid-sentence.
- Also give "start" / "end" in seconds. Length {min_len}-{max_len} s. Chosen clips must not overlap.
Mark each clip 0-10 on: hook, payoff, standalone, emotion, reach{rules_key}. Be strict: 9-10 is rare.{rules_strict}
Give a short reason (max 12 words) for each mark.
"title" = a 3-7 word on-screen hook in the video's language. "why" = one sentence on why it works.
Then judge each chosen clip like a harsh critic: "keep": false if it opens on warm-up / filler,
needs context from the rest of the video, ends before the payoff or trails off, or is boring / niche /
near-identical to a better pick{rules_drop}. "doubt" = max 12 words on its weakest point.

Reply with ONLY a JSON array, nothing else:
[{{"id": 3, "start": 83.2, "end": 121.5, "start_quote": "...", "end_quote": "...", "title": "...",
  "why": "...", "marks": {{"hook": 8, "payoff": 7, "standalone": 9, "emotion": 6, "reach": 7{rules_eg}}},
  "reasons": {{"hook": "...", "payoff": "...", "standalone": "...", "emotion": "...", "reach": "..."{rules_reason}}},
  "keep": true, "doubt": "..."{rules_fit}}}]
{edits}
CANDIDATES (video length {dur}):
"""

EDITS = """
EDITS: also build {ask} edit(s). An edit is ONE short video stitched from 2-6 moments of this video,
joined with transitions. Two kinds:
- "compilation": moments on one theme in a row (funniest, craziest, every time X happens), strongest last.
- "story": moments that only make full sense together, e.g. a setup early in the video and its payoff
  much later, or a claim and the moment it is proven wrong. Order them to tell the story best.
Each moment is 3-15 s, taken from inside any candidate's excerpt (also ones you did not choose as clips),
and starts and ends on full sentences, quoted exactly like clip boundaries. The whole edit is 20-40 s,
never over 60 s. Every moment after the first gets a "transition" into it, chosen to fit the mood:
fade (calm), dip (time passes), swipe (quick next), zoom (punchy reveal) or flash (hype / impact).
Only make an edit when the moments truly belong together{none}.
Add each edit as one more item of the SAME array:
{{"edit": "story", "title": "3-7 word hook", "why": "why these moments belong together", "score": 78,
  "moments": [{{"id": 2, "start": 85.0, "end": 93.5, "start_quote": "...", "end_quote": "..."}},
              {{"id": 7, "start": 1210.2, "end": 1221.0, "start_quote": "...", "end_quote": "...", "transition": "zoom"}}]}}
"score" = 0-100 like the clips. "id" = the candidate the moment comes from.
"""


def edits_block(want) -> str:
    """The edits part of the ranking prompt. `want` = "auto" (AI decides, maybe none) or a number."""
    if want in (None, 0, "0"):
        return ""
    if want == "auto":
        return EDITS.format(ask="0 to 3", none=": if nothing links well, make none")
    n = max(1, min(3, int(want)))
    return EDITS.format(ask=f"exactly {n}", none=" (fewer only if they truly don't)")

CRITIC = """You are a harsh critic reviewing short-form clips before they are posted. For each clip
below (its exact words are shown), decide if it is worth posting. Drop a clip if ANY is true:
- it opens on warm-up / filler / context instead of a hook,
- it needs context from the rest of the video to make sense,
- it ends before the payoff or trails off after it,
- it is boring, too niche, or near-identical to a better clip in this list{rules_drop}.
Keep it otherwise.{rules_ask} Reply with ONLY a JSON array, nothing else:
[{{"id": 1, "keep": true{rules_eg}, "reason": "max 12 words"}}]

CLIPS:
"""


def _avoid_txt(avoid) -> str:
    if not avoid:
        return ""
    spans = ", ".join(f"{s:.1f}-{e:.1f}" for s, e in avoid)
    return f"- Do NOT reuse or overlap these already-used ranges (seconds): {spans}\n"


def _guidance(guidance: str) -> str:
    return f"\n{guidance.strip()}\n" if guidance.strip() else ""


def scan_prompt(lines: str, part: str, duration: str, k: int, min_len: int, max_len: int,
                avoid=None, hot: str = "", guidance: str = "", taste: str = "") -> str:
    hot_txt = f"\nHOTTEST MOMENTS IN THIS PART (real viewer reactions): {hot}\n" if hot else ""
    return SCAN.format(part=part, k=k, good=GOOD_CLIP, min_len=min_len, max_len=max_len,
                       avoid=_avoid_txt(avoid), hot=hot_txt, guidance=_guidance(guidance),
                       taste=taste, dur=duration) + lines


def final_prompt(candidates: str, duration: str, n: int, min_len: int, max_len: int,
                 guidance: str = "", taste: str = "", edits=None) -> str:
    r = bool(guidance.strip())
    return FINAL.format(n=n, good=GOOD_CLIP, guidance=_guidance(guidance), taste=taste, edits=edits_block(edits),
                        min_len=min_len, max_len=max_len, dur=duration,
                        rules_key=", rules (fits the campaign rules above)" if r else "",
                        rules_strict=("\nThe campaign rules come first: a clip that does not clearly deliver what they ask"
                                      " (topic, message, brand, people) gets rules 0-3, and you choose it only if"
                                      " no candidate that fits is left.") if r else "",
                        rules_eg=', "rules": 8' if r else "", rules_reason=', "rules": "..."' if r else "",
                        rules_drop=", or it misses what the campaign rules ask" if r else "",
                        rules_fit=', "fits_rules": true' if r else "") + candidates


def critic_prompt(clips: str, guidance: str = "") -> str:
    drop = ",\n- it breaks the campaign rules:\n" + guidance.strip() if guidance.strip() else ""
    r = bool(guidance.strip())
    return CRITIC.format(rules_drop=drop,
                         rules_ask=("\nAlso say if it clearly delivers what the campaign rules ask (fits_rules)."
                                    if r else ""),
                         rules_eg=', "fits_rules": true' if r else "") + clips
