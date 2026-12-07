"""Clips: editing, review, look and framing for the live preview, motion, upscale preview, video files."""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

from ... import edits, preview
from ..context import AppContext, guard, job_preview
from ..models import ClipEdit, PunchRequest, UpscalePreview, FramingRequest, CleanCaptions, PostTexts


def register(app: FastAPI, ctx: AppContext) -> None:
    db, queue, hub = ctx.db, ctx.queue, ctx.hub

    # where a clip is cut from: the project's source, or an edit's stitched working video
    def _media(cid: int):
        c = db.clip(cid)
        if not c:
            raise HTTPException(404, "clip not found")
        return c, guard(queue.media, c)

    @app.get("/clips/{cid}/source")
    def clip_source(cid: int):
        _c, (_f, src, _s, _d) = _media(cid)
        return FileResponse(src, media_type="video/mp4")

    @app.get("/clips/{cid}/transcript")
    def clip_transcript(cid: int):
        _c, (_f, _src, segs, _d) = _media(cid)
        return [{"s": s["s"], "e": s["e"], "text": s["text"]} for s in segs]

    @app.get("/clips/{cid}/preview")
    def clip_preview(cid: int, start: float, end: float):
        c, (folder, src, _s, dur) = _media(cid)
        if not c.get("edit"):
            return job_preview(db, c["job_id"], start, end)
        try:
            f, a, b = preview.make(folder, src, start, end, dur)
        except Exception as e:
            raise HTTPException(500, str(e)[:300])
        return {"url": f"/clips/{cid}/preview/{f.name}", "from": a, "to": b}

    @app.get("/clips/{cid}/preview/{name}")
    def clip_preview_file(cid: int, name: str):
        c = db.clip(cid)
        job = db.job(c["job_id"]) if c else None
        if not c or not c.get("edit") or not job or not job.get("workdir") or not preview.NAME.match(name):
            raise HTTPException(404, "preview not found")
        p = edits.folder(Path(job["workdir"]), cid) / "preview" / name
        if not p.exists():
            raise HTTPException(404, "preview not found")
        return FileResponse(p, media_type="video/mp4")

    @app.patch("/clips/{cid}")
    def edit_clip(cid: int, body: ClipEdit):
        return guard(queue.edit_clip, cid, body.start, body.end, body.title, body.style, body.captions,
                      body.reset_style, body.reset_captions, body.layout, body.overlays, body.render, body.edit)

    @app.put("/clips/{cid}/post")
    def set_post(cid: int, body: PostTexts):
        c = db.clip(cid)
        if not c:
            raise HTTPException(404, "clip not found")
        db.update_clip(cid, post=body.model_dump())
        hub.publish({"type": "clips", "job_id": c["job_id"]})
        return db.clip(cid)

    @app.post("/clips/{cid}/x-version")
    def x_version(cid: int, headline: bool = False):
        """The video that goes to X (the vertical clip, or the 4:5 headline version when the
        campaign uses it or `headline` asks for it). Returns its file path."""
        return {"path": str(guard(queue.x_version, cid, force=headline).resolve())}

    @app.post("/clips/{cid}/detect-cam")
    def detect_cam(cid: int):
        return guard(queue.detect_cam, cid)

    @app.get("/clips/{cid}/look")
    def clip_look(cid: int):
        return guard(queue.clip_look, cid)

    @app.post("/clips/{cid}/apply-style")
    def apply_style(cid: int):
        return {"updated": guard(queue.apply_style_everywhere, cid)}

    @app.post("/clips/{cid}/apply-layout")
    def apply_layout(cid: int):
        return {"updated": guard(queue.apply_layout_everywhere, cid)}

    # motion & sound
    @app.get("/clips/{cid}/loudness")
    def clip_loudness(cid: int, a: float, b: float):
        return guard(queue.clip_loudness, cid, a, b)

    @app.post("/clips/{cid}/punches")
    def clip_punches(cid: int, body: PunchRequest):
        """Automatic zoom punch times for the clip (or the range being edited)."""
        return {"punches": guard(queue.auto_punches, cid, body.mode, body.start, body.end)}

    @app.post("/clips/{cid}/upscale-preview")
    def upscale_preview(cid: int, body: UpscalePreview):
        """Before / after AI upscale of one frame (downloads Real-ESRGAN the first time)."""
        return guard(queue.upscale_preview, cid, body.t, body.win)

    @app.get("/clips/{cid}/upscale-preview/{name}")
    def upscale_preview_file(cid: int, name: str):
        return FileResponse(guard(queue.upscale_preview_file, cid, name), media_type="image/png")

    @app.post("/clips/{cid}/framing")
    def clip_framing(cid: int, body: FramingRequest):
        """Real framing for the live preview (analyses the clip the first time, ~10-40 s)."""
        return guard(queue.clip_framing, cid, body.subject)

    @app.get("/clips")
    def list_clips(campaign_id: int | None = None):
        """All clips of a campaign (no campaign_id = projects without a campaign), best first."""
        clips = db.campaign_clips(campaign_id)
        clips.sort(key=lambda c: (-(c["score"] if c["score"] is not None else -1), c["job_id"], c["idx"]))
        return clips

    @app.get("/clips/{cid}")
    def get_clip(cid: int):
        c = db.clip(cid)
        if not c:
            raise HTTPException(404, "clip not found")
        return c

    @app.get("/clips/{cid}/thumb")
    def clip_thumb(cid: int):
        try:
            p = queue.thumbnail(cid)
        except KeyError as e:
            raise HTTPException(404, str(e).strip("'"))
        except RuntimeError as e:
            raise HTTPException(500, str(e))
        return FileResponse(p, media_type="image/jpeg")

    @app.post("/clips/{cid}/suggest-titles")
    def suggest_titles(cid: int):
        return {"titles": guard(queue.suggest_titles, cid)}

    @app.post("/clips/{cid}/clean-captions")
    def clean_captions(cid: int, body: CleanCaptions):
        return {"captions": guard(queue.clean_captions, cid, body.captions)}

    @app.post("/clips/{cid}/{action}")
    def review_clip(cid: int, action: str):
        status = {"approve": "approved", "reject": "rejected", "reset": "ready"}.get(action)
        if not status:
            raise HTTPException(404, "unknown action")
        guard(queue.set_clip_review, cid, status)
        return {"ok": True}

    @app.get("/clips/{cid}/video")
    def clip_video(cid: int):
        c = db.clip(cid)
        if not c or not c.get("path") or not Path(c["path"]).exists():
            raise HTTPException(404, "clip file not found")
        return FileResponse(c["path"], media_type="video/mp4")
