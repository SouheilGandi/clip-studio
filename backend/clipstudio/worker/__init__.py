"""Job queue: runs each video through download -> transcribe -> pick -> render.

Several jobs run at once (settings.parallel_jobs), but only one job at a time may use
the GPU (transcription), so downloads and renders overlap with it instead of fighting
over the laptop's 6 GB of video memory.

JobQueue is one object for the app, built from focused parts (mixins), one module each.
"""
from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NamedTuple

from .. import engine, styles
from ..campaigns import apply_campaign
from ..db import ACTIVE, DB
from ..events import EventHub
from ..live import live_target
from ..paths import source_video
from ..settings import Settings
from .drafts import DraftsMixin
from .editor import EditorMixin
from .framing import FramingMixin
from .library import LibraryMixin
from .live import LiveMixin
from .pipeline import PipelineMixin
from .rendering import RenderingMixin
from .texts import TextsMixin


class JobContext(NamedTuple):
    """Everything about a project a render or a new pick needs, read fresh from disk and settings."""
    job: dict
    workdir: Path
    src: Path                       # the source video
    segs: list                      # transcript segments with word timings
    opts: dict                      # app settings < campaign rules < job options
    render: engine.RenderOptions
    guidance: str                   # campaign rules for the AI picker


class JobQueue(LiveMixin, PipelineMixin, RenderingMixin, EditorMixin, FramingMixin, DraftsMixin, TextsMixin, LibraryMixin):
    """The app's one job queue. This module keeps the state and the queue itself (start, add,
    cancel, retry, events); each mixin adds one area of work on top of it."""

    def __init__(self, db: DB, settings: Settings, hub: EventHub, home: Path | None = None):
        self.db = db
        self.fonts = styles.fonts_dir(home) if home else None
        self.assets = (home / "assets") if home else Path("assets")
        self.tools = (home / "tools" / "realesrgan") if home else None
        self.music = (home / "music") if home else Path("music")
        self.sfx = (home / "sfx") if home else Path("sfx")
        self.settings = settings
        self.hub = hub
        self.gpu_lock = threading.Lock()
        self._cancel: set[int] = set()
        self._running: set[int] = set()
        self._lock = threading.Lock()
        self._framing_locks: dict[str, threading.Lock] = {}
        self._x_lock = threading.Lock()  # one X version render at a time
        self._clip_locks: dict[int, threading.RLock] = {}  # one render of the same clip at a time
        self._last_emit: dict[int, float] = {}
        self._stop = threading.Event()
        self.pool = ThreadPoolExecutor(max_workers=max(1, int(settings.get()["parallel_jobs"])),
                                       thread_name_prefix="job")
        # single clip re-renders from the review screen run beside the main queue
        self.render_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="render")
        self._live_init()

    def start(self) -> None:
        """Resume work left over from the last run (crash, app closed mid-job)."""
        for jid in self.db.jobs_with_status(*ACTIVE):
            self.db.update_job(jid, status="queued", message="resumed after restart")
        for jid in self.db.jobs_with_status("queued"):
            self._submit(jid)
        threading.Thread(target=self._cleanup_loop, daemon=True, name="cleanup").start()

    def add(self, sources: list[str], options: dict, campaign_id: int | None = None) -> list[int]:
        ids = []
        for src in sources:
            src = src.strip()
            if not src:
                continue
            target = live_target(src)
            opts = {**options, "live": {"platform": target.platform, "channel": target.channel}} if target else options
            jid = self.db.add_job(src, opts, campaign_id)
            ids.append(jid)
            self._emit_job(jid)
            self._submit(jid)
        return ids

    def is_running(self, jid: int) -> bool:
        """True while a worker holds the job (also during "pick more", when its status can be done)."""
        with self._lock:
            return jid in self._running

    def cancel(self, jid: int) -> None:
        job = self.db.job(jid)
        if not job:
            return
        with self._lock:
            running = jid in self._running
            if running:
                self._cancel.add(jid)
        if running:
            # the worker stops at its next check (within a second) and marks it cancelled
            self._set(jid, message="cancelling…")
        elif job["status"] == "queued" or job["status"] in ACTIVE:
            # waiting in line, or left "in progress" with nothing working on it: cancel right away
            self._set(jid, status="cancelled", message="cancelled")

    def retry(self, jid: int) -> None:
        job = self.db.job(jid)
        if not job or job["status"] in ACTIVE or jid in self._running:
            return
        with self._lock:
            self._cancel.discard(jid)
        self.db.update_job(jid, status="queued", progress=0, error=None, message="queued")
        self._emit_job(jid)
        self._submit(jid)

    def shutdown(self) -> None:
        self._stop.set()
        with self._lock:
            self._cancel.update(self._running)
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.render_pool.shutdown(wait=False, cancel_futures=True)

    def _options(self, job: dict) -> tuple[dict, engine.RenderOptions, str]:
        """App settings < campaign rules < options set on the job at upload.

        Read fresh every time, so moving a project into a campaign or editing the campaign
        applies to the next pick / re-render."""
        s = self.settings.get()
        job_opts = job.get("options") or {}
        opts = {**s, **job_opts}
        render = {**s["render"], **(job_opts.get("render") or {})}
        campaign = self.db.campaign_of(job)
        opts, render, guidance = apply_campaign(opts, render, campaign, set(job_opts))
        for k, v in (job_opts.get("render") or {}).items():
            render[k] = v  # explicit upload choices (crop mode...) still win
        return opts, engine.RenderOptions.from_dict(render), guidance

    def _context(self, jid: int) -> "JobContext":
        job = self.db.job(jid)
        assert job and job.get("workdir")
        workdir = Path(job["workdir"])
        src = source_video(workdir)
        if not src:
            raise ValueError("the source video was already cleaned up")
        segs = json.loads((workdir / "transcript.json").read_text(encoding="utf-8"))
        opts, render_opts, guidance = self._options(job)
        return JobContext(job, workdir, src, segs, opts, render_opts, guidance)

    def _submit(self, jid: int) -> None:
        job = self.db.job(jid) or {}
        if (job.get("options") or {}).get("live"):
            # a live lasts hours: its own thread, so it never holds up the normal queue
            threading.Thread(target=self._run_safe, args=(jid,), daemon=True, name=f"live-{jid}").start()
        else:
            self.pool.submit(self._run_safe, jid)

    def _cancelled(self, jid: int) -> bool:
        with self._lock:
            return jid in self._cancel

    def _emit_job(self, jid: int) -> None:
        job = self.db.job(jid)
        if job:
            self.hub.publish({"type": "job", "job": job})

    def _set(self, jid: int, **fields) -> None:
        self.db.update_job(jid, **fields)
        self._emit_job(jid)

    def _progress(self, jid: int, status: str):
        def cb(frac: float, msg: str) -> None:
            now = time.time()
            if now - self._last_emit.get(jid, 0) < 0.5 and frac < 1:
                return
            self._last_emit[jid] = now
            self._set(jid, status=status, progress=round(frac, 3), message=msg)
        return cb
