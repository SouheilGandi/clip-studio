PROMPT = """You are my short-form clip editor. Below is a timestamped transcript of a
campaign video I am allowed to clip. Pick the {n} best moments for TikTok / Reels / Shorts.

Rules for a good pick:
- {min_len} to {max_len} seconds long, starts EXACTLY on the hook sentence (no warm-up, no "so, um").
- The first 2 seconds must create curiosity, conflict, a bold claim, or emotion.
- Must make sense with zero context and end on a payoff (punchline, answer, reveal).
- Prefer: strong opinions, surprising facts, stories, funny moments, heated exchanges.
- No overlapping picks. Use the transcript timestamps (seconds).
{avoid}
Reply with ONLY a JSON array, nothing else, like:
[{{"start": 83.2, "end": 121.5, "title": "He lost everything in 1 day", "why": "..."}}]
"title" is a 3-7 word on-screen hook shown at the top for the first seconds, written in the
same language as the video.

TRANSCRIPT (video length {dur}):
"""


def build_prompt(transcript: str, duration: str, n: int = 5, min_len: int = 20, max_len: int = 60,
                 avoid: list[tuple[float, float]] | None = None) -> str:
    avoid_txt = ""
    if avoid:
        spans = ", ".join(f"{s:.1f}-{e:.1f}" for s, e in avoid)
        avoid_txt = f"- Do NOT reuse or overlap these already-used ranges (seconds): {spans}\n"
    return PROMPT.format(n=n, min_len=min_len, max_len=max_len, dur=duration, avoid=avoid_txt) + transcript
