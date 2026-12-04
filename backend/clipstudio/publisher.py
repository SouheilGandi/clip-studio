"""Posts queued clips through the official APIs by itself when they are due.

Accounts connected by API (YouTube channel, Instagram token) post automatically; the
others (TikTok until TikTok approves the app) keep the assisted posting window.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Callable

from . import posting, problems, social
from .db import DB
from .events import EventHub
from .settings import Settings


def connected(acc: dict | None) -> bool:
    """True when this account posts through the official API."""
    if not acc:
        return False
    a = acc.get("auth") or {}
    if acc["platform"] == "youtube":
        return bool(a.get("refresh_token"))
    if acc["platform"] == "instagram":
        return bool(a.get("access_token") and a.get("ig_user_id"))
    return False


class Publisher:
    def __init__(self, db: DB, settings: Settings, hub: EventHub,
                 prepare: Callable[[int], dict]):
        """prepare(post_id) -> {"file", "caption", "title"}: the up-to-date clip and its texts."""
        self.db, self.settings, self.hub, self.prepare = db, settings, hub, prepare
        self._lock = threading.Lock()
        self._busy: set[int] = set()
        self._stop = threading.Event()

    def start(self) -> None:
        threading.Thread(target=self._loop, daemon=True, name="publisher").start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        # posts left "posting" by a crash or a closed app go back to the queue
        for p in self.db.posts(status="posting"):
            self.db.update_post(p["id"], status="scheduled")
        while not self._stop.wait(20):
            try:
                self.run_due()
            except Exception:
                problems.note_exception("publisher")

    def run_due(self) -> list[int]:
        """Publish every due post whose account posts by API. Returns their ids."""
        now = time.time()
        done = []
        for p in self.db.posts(status="scheduled"):
            if p["due_at"] <= now and connected(self.db.account(p["account_id"]) if p["account_id"] else None):
                self.publish(p["id"])
                done.append(p["id"])
        return done

    def publish_async(self, pid: int) -> None:
        threading.Thread(target=self.publish, args=(pid,), daemon=True, name=f"post-{pid}").start()

    def publish(self, pid: int) -> dict | None:
        with self._lock:
            if pid in self._busy:
                return None
            self._busy.add(pid)
        try:
            with _UPLOAD:  # one upload at a time: the laptop's upload speed is shared
                return self._publish(pid)
        finally:
            with self._lock:
                self._busy.discard(pid)

    def _publish(self, pid: int) -> dict | None:
        p = self.db.post(pid)
        if not p or p["status"] not in ("scheduled", "failed"):
            return p
        acc = self.db.account(p["account_id"]) if p["account_id"] else None
        if not connected(acc):
            return p
        self.db.update_post(pid, status="posting", error=None)
        self.hub.publish({"type": "posts", "post_id": pid, "status": "posting"})
        try:
            prep = self.prepare(pid)
            file = Path(prep["file"])
            if acc["platform"] == "youtube":
                s = self.settings.get()
                tok = social.youtube_token(acc["auth"], s.get("youtube_client_id", ""), s.get("youtube_client_secret", ""),
                                           lambda a: self.db.update_account_auth(acc["id"], a))
                desc = prep["caption"]
                if "#shorts" not in desc.lower():
                    desc = (desc + "\n\n#shorts").strip()
                r = social.youtube_upload(tok, file, prep["title"], desc)
            elif acc["platform"] == "instagram":
                tok = social.instagram_refresh(acc["auth"], lambda a: self.db.update_account_auth(acc["id"], a))
                r = social.instagram_reel(tok, acc["auth"]["ig_user_id"], file, prep["caption"],
                                         graph=acc["auth"].get("graph"))
            else:
                raise social.SocialError(f"{acc['platform']} has no API posting yet")
            self.db.update_post(pid, status="posted", posted_at=time.time(), error=None,
                                url=posting.find_link(p["platform"], r.get("url", "")) or r.get("url") or None)
        except Exception as e:  # shown on the post, with a Retry button
            if not isinstance(e, social.SocialError):
                problems.note_trace(post_id=pid)
            self.db.update_post(pid, status="failed", error=str(e)[:500])
        out = self.db.post(pid)
        self.hub.publish({"type": "posts", "post_id": pid, "status": out["status"] if out else None})
        return out


_UPLOAD = threading.Lock()
