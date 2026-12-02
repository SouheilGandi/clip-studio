"""Posting clips to social accounts: accounts, the posting queue and its time slots.

Posting itself is assisted: the desktop app opens the platform's upload page in a window
logged in to the account, attaches the video and fills the caption, and you press Post.
This module only decides *what* goes out *when*, and remembers the links of posted clips
so they can be submitted to the campaign.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

PLATFORMS = ("tiktok", "instagram", "youtube")
PLATFORM_NAMES = {"tiktok": "TikTok", "instagram": "Instagram Reels", "youtube": "YouTube Shorts"}
DEFAULT_SLOTS = ["14:00", "19:00", "01:00"]   # local time (Lagos for Sou): US afternoon / evening
MISSED_AFTER_S = 2 * 3600   # a due post not posted within 2 h moves to the next free slot

# where the posting window starts, per platform
UPLOAD_URLS = {
    "tiktok": "https://www.tiktok.com/tiktokstudio/upload",
    "instagram": "https://www.instagram.com/",
    "youtube": "https://www.youtube.com/upload",
}
LOGIN_URLS = {
    "tiktok": "https://www.tiktok.com/login",
    "instagram": "https://www.instagram.com/accounts/login/",
    "youtube": "https://accounts.google.com/ServiceLogin?service=youtube&continue=https://studio.youtube.com/",
}

POST_LINK = {
    "tiktok": re.compile(r"https?://(?:www\.)?tiktok\.com/@[\w.\-]+/video/\d+"),
    "instagram": re.compile(r"https?://(?:www\.)?instagram\.com/(?:[\w.]+/)?(?:reel|p)/[\w\-]+"),
    "youtube": re.compile(r"https?://(?:www\.)?(?:youtube\.com/shorts/[\w\-]{6,}|youtu\.be/[\w\-]{6,})"),
}


def clean_slots(slots) -> list[str]:
    """["14:00", "1:5", "bad"] -> ["01:05", "14:00"]: valid HH:MM, sorted, no duplicates."""
    out = set()
    for s in slots or []:
        m = re.fullmatch(r"\s*(\d{1,2}):(\d{1,2})\s*", str(s))
        if m and int(m[1]) < 24 and int(m[2]) < 60:
            out.add(f"{int(m[1]):02d}:{int(m[2]):02d}")
    return sorted(out)


def slot_times(slots: list[str], after: float, days: int = 60):
    """Timestamps of every slot (local time) after `after`, in order."""
    slots = clean_slots(slots) or DEFAULT_SLOTS
    day = datetime.fromtimestamp(after).replace(hour=0, minute=0, second=0, microsecond=0)
    for _ in range(days):
        for s in slots:
            h, m = map(int, s.split(":"))
            t = day.replace(hour=h, minute=m).timestamp()
            if t > after:
                yield t
        day = (day + timedelta(days=1)).replace(hour=0, minute=0)


def next_slot(slots: list[str], after: float, taken: set[float], avoid: set[float] = frozenset()) -> float:
    """First slot after `after` that this account has free (`taken`) and that the same clip
    doesn't already use on another account (`avoid`), so one clip goes out staggered."""
    for t in slot_times(slots, after):
        if round(t) not in taken and round(t) not in avoid:
            return t
    return after + 3600  # 60 days fully booked: just an hour from now


def find_link(platform: str, text: str) -> str | None:
    m = POST_LINK.get(platform, re.compile(r"$^")).search(text or "")
    return m.group(0) if m else None


def caption_for(platform: str, post: dict | None, fallback_title: str = "") -> dict:
    """What gets typed into the upload page: {caption, title}. title is only for YouTube."""
    p = post or {}
    if platform == "youtube":
        return {"title": (p.get("youtube_title") or fallback_title or "")[:100], "caption": p.get("youtube") or ""}
    return {"title": "", "caption": p.get(platform) or fallback_title or ""}
