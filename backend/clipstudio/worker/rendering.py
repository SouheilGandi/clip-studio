"""Rendering one clip again (editor, export, publisher), the X version, thumbnails and the upscale preview."""
from __future__ import annotations

import threading
import time
from pathlib import Path

from .. import edits, engine
from ..campaigns import normalize_rules
from .. import problems
from ..paths import job_source


class RenderingMixin:
    """Part of JobQueue (see worker/__init__.py): uses its db, settings, hub and helpers."""

    EDIT_KEYS = ("start", "end", "title", "style", "captions", "layout", "overlays")

    def _clip_lock(self, cid: int) -> threading.RLock:
        with self._lock:
            return self._clip_locks.setdefault(cid, threading.RLock())

    def _render_one(self, cid: int, cancel=lambda: False, status: str = "ready") -> None:
        # export, the publisher and the editor can ask for the same clip at once: they would
        # write the same output and temp files
        with self._clip_lock(cid):
            self._render_one_locked(cid, cancel, status)

    def _render_one_locked(self, cid: int, cancel, status: str) -> None:
        c = self.db.clip(cid)
        assert c is not None
        ctx = self._context(c["job_id"])
        job, src, segs, render_opts = ctx.job, ctx.src, ctx.segs, ctx.render
        if c.get("edit"):
            _f, src, segs, _t = self.media(c, job, cancel)
        name = f"{c['idx']:02d}_{engine.slug(c['title'] or 'clip')}.mp4"
        out = ctx.workdir / "clips" / name
        an = self.framing(c, cancel, job)
        style = self.style_for(c, job)
        engine.render_clip(src, segs, c["start"], c["end"], c["title"] or "", out,
                           self._clip_render_opts(c, render_opts, an), cancel,
                           style=style, captions=c.get("captions"), fonts=self.fonts,
                           analysis=an, upscaler=self.tools, **self._motion_args(c, style),
                           cards=edits.cards(c["edit"]) if c.get("edit") else None,
                           cuts=c.get("layout"))
        old = c.get("path")
        if old and Path(old) != out:
            Path(old).unlink(missing_ok=True)
            Path(old).with_suffix(".jpg").unlink(missing_ok=True)
        out.with_suffix(".jpg").unlink(missing_ok=True)  # thumbnail is made again from the new file
        now = self.db.clip(cid) or c
        fresh = all(now.get(k) == c.get(k) for k in self.EDIT_KEYS)  # not edited while rendering
        self.db.update_clip(cid, status=status, path=str(out), error=None,
                            **({"needs_render": 0} if fresh else {}))

    def x_version(self, cid: int, cancel=lambda: False, force: bool = False) -> Path:
        """The video that goes to X: the vertical clip, or (campaign "Clips on X" = headline, or
        `force`) the 4:5 "headline post" version (engine.render_x_clip), made next to the clip in
        clips/x/ and made again whenever the clip was rendered again since."""
        self.render_changed([cid])
        c = self.db.clip(cid)
        if not c or not c.get("path") or not Path(c["path"]).exists():
            raise ValueError("the clip's video file is missing, open the clip and export it again")
        vertical = Path(c["path"])
        if not force and not self.x_headline(self.db.job(c["job_id"]) or {}):
            return vertical
        out = vertical.parent / "x" / vertical.name
        with self._x_lock:
            if out.exists() and out.stat().st_mtime >= vertical.stat().st_mtime:
                return out
            job = self.db.job(c["job_id"]) or {}
            if not job_source(job):
                raise ValueError("the source video was already cleaned up, so the X version can't be made")
            ctx = self._context(c["job_id"])
            job, src, segs, render_opts = ctx.job, ctx.src, ctx.segs, ctx.render
            if c.get("edit"):
                _f, src, segs, _t = self.media(c, job, cancel)
                render_opts = self._clip_render_opts(c, render_opts)
            from dataclasses import replace
            render_opts = replace(render_opts, broll=self._broll_of(c))
            an = self.framing(c, cancel, job)
            style = self.style_for(c, job)
            engine.render_x_clip(src, segs, c["start"], c["end"], c["title"] or "", out, render_opts, cancel,
                                 style=style, captions=c.get("captions"), fonts=self.fonts, analysis=an,
                                 cuts=c.get("layout"))
        return out

    def x_headline(self, job: dict) -> bool:
        """True when the project's campaign sends the 4:5 headline version to X (off by default:
        X gets the same vertical clip)."""
        camp = self.db.campaign_of(job)
        return normalize_rules((camp or {}).get("rules")).get("x_style") == "headline"

    def x_wanted(self, job: dict) -> bool:
        """True when export should add the X headline version: the campaign uses it and its
        clips go to X (X is one of its platforms, or it posts to an X account by default)."""
        if not self.x_headline(job):
            return False
        camp = self.db.campaign_of(job)
        rules = normalize_rules((camp or {}).get("rules"))
        ids = set((camp or {}).get("posting", {}).get("account_ids") or [])
        return ("x" in rules["platforms"]
                or any(a["platform"] == "x" and a["id"] in ids for a in self.db.accounts()))

    def thumbnail(self, cid: int) -> Path:
        """A small JPEG frame of the clip for the grid, made once next to the clip file."""
        c = self.db.clip(cid)
        if not c or not c.get("path") or not Path(c["path"]).exists():
            raise KeyError("clip file not found")
        video = Path(c["path"])
        thumb = video.with_suffix(".jpg")
        if not thumb.exists() or thumb.stat().st_mtime < video.stat().st_mtime:
            engine.thumbnail(video, thumb)
        return thumb

    def upscale_preview(self, cid: int, t: float, win: list[float]) -> dict:
        """Before / after AI upscale of one moment of the clip (the part the layout shows)."""
        c = self.db.clip(cid)
        if not c:
            raise KeyError("clip not found")
        job = self.db.job(c["job_id"]) or {}
        _f, src, _s, _d = self.media(c, job, segs=False)
        if self.tools is None:
            raise ValueError("no tools folder")
        try:
            engine.upscale_frame(src, t, win, self.tools, Path(job["workdir"]) / "upscale_preview" / str(cid))
        except RuntimeError as e:
            raise ValueError(str(e))
        return {"before": "before.png", "after": "after.png", "v": int(time.time())}

    def upscale_preview_file(self, cid: int, name: str) -> Path:
        c = self.db.clip(cid)
        job = self.db.job(c["job_id"]) if c else None
        if not job or name not in ("before.png", "after.png"):
            raise KeyError("not found")
        p = Path(job["workdir"]) / "upscale_preview" / str(cid) / name
        if not p.exists():
            raise KeyError("not found")
        return p

    def render_changed(self, clip_ids: list[int]) -> int:
        """Rebuild the video of clips edited since their last render (before export).
        Keeps their review status. Returns how many were rebuilt."""
        n = 0
        for cid in clip_ids:
            c = self.db.clip(cid)
            if not c or not c.get("needs_render") or c["status"] in ("rendering", "pending"):
                continue
            job = self.db.job(c["job_id"]) or {}
            if not job_source(job):
                continue  # source already cleaned up: export the last render
            try:
                with self._clip_lock(cid):
                    c = self.db.clip(cid)
                    if not c or not c.get("needs_render"):
                        continue  # rendered meanwhile (editor, publisher)
                    self._render_one(cid, status=c["status"] if c["status"] in ("approved", "rejected") else "ready")
                n += 1
            except Exception as e:
                problems.note_exception("export", clip_id=cid)
                self.db.update_clip(cid, error=str(e)[:500])
        return n

    def _rerender_safe(self, cid: int) -> None:
        c = self.db.clip(cid)
        if not c:
            return
        try:
            self._render_one(cid)
        except Exception as e:
            problems.note_trace(clip_id=cid)
            self.db.update_clip(cid, status="failed", error=str(e)[:500])
        self.hub.publish({"type": "clips", "job_id": c["job_id"]})
