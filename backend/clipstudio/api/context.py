"""What every group of routes works with, built once in create_app."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from fastapi import HTTPException

from .. import posting, preview
from ..db import DB
from ..events import EventHub
from ..publisher import Publisher
from ..settings import Settings
from ..worker import JobQueue


@dataclass
class AppContext:
    db: DB
    settings: Settings
    queue: JobQueue
    hub: EventHub
    publisher: Publisher
    plog: object                 # problems.ProblemLog
    home: Path
    prepare: Callable[[int], dict]
    oauth_pending: dict[str, dict] = field(default_factory=dict)  # state -> {account_id, verifier, redirect}


IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}


def job_preview(db: DB, jid: int, start: float, end: float) -> dict:
    """A light copy of [start, end] of a project's source for the editor (made on first ask)."""
    job = db.job(jid)
    src = next(Path(job["workdir"]).glob("source.*"), None) if job and job.get("workdir") else None
    if not src:
        raise HTTPException(404, "source video not found")
    try:
        f, a, b = preview.make(Path(job["workdir"]), src, start, end, job.get("duration"))
    except Exception as e:
        raise HTTPException(500, str(e)[:300])
    return {"url": f"/jobs/{jid}/preview/{f.name}", "from": a, "to": b}


def guard(fn, *a, **k):
    """Call a queue/db function, turning its KeyError into 404 and ValueError into 409."""
    try:
        return fn(*a, **k)
    except KeyError as e:
        raise HTTPException(404, str(e).strip("'"))
    except ValueError as e:
        raise HTTPException(409, str(e))


def make_prepare(db, queue):
    """The function the publisher calls to get a post ready (see Publisher)."""

    def prepare(pid: int) -> dict:
            """The up-to-date clip file (edited clips are rebuilt first) and the texts for a post,
            written by the AI if the clip has none yet."""
            p = db.post(pid)
            if not p:
                raise KeyError("post not found")
            c = db.clip(p["clip_id"])
            queue.render_changed([c["id"]])
            if not (c.get("post") or {}).get(p["platform"] if p["platform"] != "youtube" else "youtube_title"):
                try:
                    queue.write_posts(c["job_id"], [c["id"]], only_missing=True)
                except (KeyError, ValueError):
                    pass  # posting still works, the caption just starts with the hook title
            c = db.clip(p["clip_id"])
            if not c.get("path") or not Path(c["path"]).exists():
                raise ValueError("the clip's video file is missing, open the clip and export it again")
            file = Path(c["path"])
            if p["platform"] == "x" and queue.x_headline(db.job(c["job_id"]) or {}):
                try:
                    file = queue.x_version(c["id"])
                except ValueError:
                    pass  # source already cleaned up: post the vertical clip
            return {"post": p, "clip": c, "file": str(file.resolve()),
                    **posting.caption_for(p["platform"], c.get("post"), c.get("title") or "")}

    return prepare
