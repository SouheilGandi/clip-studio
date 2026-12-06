"""Is a channel live right now, and where does its video come from (via yt-dlp)."""
from __future__ import annotations

import json
import re
import subprocess
import sys
from typing import NamedTuple, Optional

from ..engine.proc import own_group

OFFLINE = re.compile(r"not currently live|is offline|not live|has not started|no live ?stream|"
                     r"is not live|stream is offline|live event will begin", re.I)
MISSING = re.compile(r"does not exist|HTTP Error 404|unable to find channel|channel not found", re.I)


class StreamError(Exception):
    """Could not tell (network down, site hiccup): try again later."""


class ChannelMissing(Exception):
    """The channel does not exist: waiting will never help."""


class StreamInfo(NamedTuple):
    url: str              # HLS playlist of the chosen quality
    headers: dict         # HTTP headers yt-dlp says the playlist needs
    title: str            # the stream's title
    channel: str          # display name
    height: int


def pick_format(info: dict, max_height: int) -> Optional[dict]:
    """The sharpest HLS format with both picture and sound, up to max_height."""
    fmts = [f for f in info.get("formats") or [] if f.get("url")
            and str(f.get("protocol", "")).startswith("m3u8")
            and f.get("vcodec") != "none" and f.get("acodec") != "none"]
    if not fmts and info.get("url"):
        return {"url": info["url"], "http_headers": info.get("http_headers") or {}, "height": info.get("height")}
    ok = [f for f in fmts if (f.get("height") or 0) <= max_height] or fmts
    if not ok:
        return None
    return max(ok, key=lambda f: ((f.get("height") or 0), (f.get("fps") or 0), (f.get("tbr") or 0)))


def resolve(url: str, max_height: int = 1080, timeout: int = 90) -> Optional[StreamInfo]:
    """StreamInfo while live, None while the channel is offline. Raises StreamError when it
    can't tell (no internet...), ChannelMissing when the channel doesn't exist."""
    try:
        r = subprocess.run([sys.executable, "-m", "yt_dlp", "-J", "--no-playlist", "--no-warnings", url],
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, **own_group())
    except subprocess.TimeoutExpired:
        raise StreamError("yt-dlp took too long")
    if r.returncode != 0:
        err = (r.stderr or "").strip().splitlines()
        msg = err[-1] if err else "yt-dlp failed"
        if OFFLINE.search(r.stderr or ""):
            return None
        if MISSING.search(r.stderr or ""):
            raise ChannelMissing(msg)
        raise StreamError(msg[:300])
    try:
        info = json.loads(r.stdout)
    except json.JSONDecodeError:
        raise StreamError("yt-dlp gave no stream info")
    if info.get("is_live") is False or info.get("live_status") in ("was_live", "not_live", "post_live"):
        return None
    f = pick_format(info, max_height)
    if not f:
        raise StreamError("no playable stream format found")
    return StreamInfo(f["url"], dict(f.get("http_headers") or {}),
                      str(info.get("title") or "").strip()[:200],
                      str(info.get("channel") or info.get("uploader") or info.get("uploader_id") or "")[:120],
                      int(f.get("height") or 0))


def kick_chatroom(channel: str) -> Optional[int]:
    """The chat room id of a Kick channel, read the same way yt-dlp reads the channel to
    download it (so it works whenever Kick downloads work). None if Kick refuses."""
    try:
        from yt_dlp import YoutubeDL
        with YoutubeDL({"quiet": True, "no_warnings": True}) as ydl:
            ie = ydl.get_info_extractor("Kick")
            data = ie._call_api(f"v2/channels/{channel}", channel, note=False, fatal=False)
        cid = ((data or {}).get("chatroom") or {}).get("id")
        return int(cid) if cid else None
    except Exception:
        return None


# Kick's public chat app, as handed out by web.kick.com in Oct 2026 (the older 32cbd69e... key was retired)
KICK_PUSHER_FALLBACK = ("34bf7a0ff419a2a775b9", "us2")


def _find_pusher(obj) -> Optional[tuple[str, str]]:
    """(app key, cluster) anywhere in Kick's realtime answer."""
    if isinstance(obj, dict):
        key = obj.get("app_key") or obj.get("appKey") or obj.get("key")
        cluster = obj.get("cluster") or obj.get("app_cluster")
        if isinstance(key, str) and re.fullmatch(r"[0-9a-f]{16,32}", key) and isinstance(cluster, str):
            return key, cluster
        for v in obj.values():
            if (got := _find_pusher(v)):
                return got
    elif isinstance(obj, list):
        for v in obj:
            if (got := _find_pusher(v)):
                return got
    return None


def kick_pusher() -> tuple[str, str]:
    """Kick's current chat app (key, cluster): Kick rotates the key, so ask web.kick.com the way its
    website does (no login), and fall back to the last known one."""
    try:
        from yt_dlp import YoutubeDL
        from yt_dlp.networking import Request
        from yt_dlp.networking.impersonate import ImpersonateTarget
    except Exception:
        return KICK_PUSHER_FALLBACK
    body = json.dumps({"accepted_providers": ["pusher"]}).encode()
    with YoutubeDL({"quiet": True, "no_warnings": True}) as ydl:
        for browser_like in (True, False):  # like a browser (gets past Cloudflare) when curl_cffi is there
            try:
                req = Request("https://web.kick.com/api/v1/realtime/connection", data=body,
                              headers={"Content-Type": "application/json", "Accept": "application/json"},
                              extensions={"impersonate": ImpersonateTarget()} if browser_like else {})
                got = _find_pusher(json.loads(ydl.urlopen(req).read().decode("utf-8", "replace")))
                if got:
                    return got
            except Exception:
                continue
    return KICK_PUSHER_FALLBACK
