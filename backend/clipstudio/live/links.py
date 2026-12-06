"""Which pasted links are live channels (as opposed to videos, VODs or clips)."""
from __future__ import annotations

import re
from typing import NamedTuple

# first path parts that are site pages, not channels
_TWITCH_PAGES = {"videos", "directory", "settings", "downloads", "jobs", "p", "search", "subscriptions",
                 "inventory", "wallet", "drops", "friends", "messages", "turbo", "prime", "store", "login",
                 "signup", "moderator", "popout", "embed", "clip", "clips", "collections"}
_KICK_PAGES = {"categories", "category", "browse", "following", "search", "dashboard", "settings",
               "video", "videos", "clips", "clip", "terms-of-service", "privacy-policy", "login",
               "signup", "community-guidelines", "dmca-policy", "popout", "auth", "api"}

_TWITCH = re.compile(r"^(?:https?://)?(?:www\.|m\.)?twitch\.tv/([A-Za-z0-9_]{2,25})/?(?:\?.*)?$", re.I)
_KICK = re.compile(r"^(?:https?://)?(?:www\.)?kick\.com/([A-Za-z0-9_-]{2,40})/?(?:\?.*)?$", re.I)


class LiveTarget(NamedTuple):
    platform: str   # twitch | kick
    channel: str    # lower case channel name, as in the link


def live_target(url: str) -> LiveTarget | None:
    """The channel a link points at when it is a channel page (a live, or one that will be),
    None for videos, VODs, clips and everything else."""
    url = (url or "").strip()
    m = _TWITCH.match(url)
    if m and m.group(1).lower() not in _TWITCH_PAGES:
        return LiveTarget("twitch", m.group(1).lower())
    m = _KICK.match(url)
    if m and m.group(1).lower() not in _KICK_PAGES:
        return LiveTarget("kick", m.group(1).lower())
    return None


def channel_url(t: LiveTarget) -> str:
    return f"https://www.twitch.tv/{t.channel}" if t.platform == "twitch" else f"https://kick.com/{t.channel}"
