"""Projects (one source video each): add, cancel, retry, preview copies, transcripts, pick more, edits, post texts."""
from __future__ import annotations

import json
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

from ... import preview, publish
from ...db import ACTIVE
from ..context import AppContext, guard, job_preview
from ..models import KeyNames, WritePosts, NewClip, NewEdit, DraftEdit, PickMore, NewJobs, JobEdit
from ...paths import job_source as source_of


def register(app: FastAPI, ctx: AppContext) -> None:
    db, queue, hub = ctx.db, ctx.queue, ctx.hub

    # jobs
    @app.get("/jobs")
    def list_jobs():
        return db.jobs()

    @app.post("/jobs")
    def add_jobs(body: NewJobs):
        if body.campaign_id is not None and not db.campaign(body.campaign_id):
            raise HTTPException(404, "campaign not found")
        ids = queue.add(body.sources, body.options, body.campaign_id)
        if not ids:
            raise HTTPException(400, "no valid links")
        return {"ids": ids}

    @app.get("/jobs/{jid}")
    def get_job(jid: int):
        job = db.job(jid)
        if not job:
            raise HTTPException(404, "job not found")
        clips = db.clips(jid)
        checks = queue.checks(job, clips)
        return {**job, "clips": [{**c, "checks": checks.get(c["id"], [])} for c in clips]}

    @app.patch("/jobs/{jid}")
    def edit_job(jid: int, body: JobEdit):
        if not db.job(jid):
            raise HTTPException(404, "job not found")
        if body.campaign_id is not None and not db.campaign(body.campaign_id):
            raise HTTPException(404, "campaign not found")
        db.update_job(jid, campaign_id=body.campaign_id)
        job = db.job(jid)
        hub.publish({"type": "job", "job": job})
        return job

    @app.post("/jobs/{jid}/cancel")
    def cancel_job(jid: int):
        queue.cancel(jid)
        return {"ok": True}

    @app.post("/jobs/{jid}/live/stop")
    def stop_live(jid: int):
        """Stop recording a live and finish: the last part is still clipped."""
        try:
            queue.stop_live(jid)
        except ValueError as e:
            raise HTTPException(400, str(e))
        return {"ok": True}

    @app.post("/jobs/{jid}/retry")
    def retry_job(jid: int):
        queue.retry(jid)
        return {"ok": True}

    @app.delete("/jobs/{jid}")
    def delete_job(jid: int):
        job = db.job(jid)
        if not job:
            raise HTTPException(404, "job not found")
        if job["status"] == "queued" or job["status"] in ACTIVE or queue.is_running(jid):
            raise HTTPException(409, "cancel the job first")
        db.delete_job(jid)  # files on disk are kept
        hub.publish({"type": "job_deleted", "job_id": jid})
        return {"ok": True}

    @app.get("/jobs/{jid}/source")
    def job_source(jid: int):
        job = db.job(jid)
        src = source_of(job)
        if not src:
            raise HTTPException(404, "source video not found")
        return FileResponse(src, media_type="video/mp4")

    @app.get("/jobs/{jid}/preview")
    def get_job_preview(jid: int, start: float, end: float):
        """A light copy of [start, end] for the editor (made on first ask, a few seconds)."""
        return job_preview(db, jid, start, end)

    @app.get("/jobs/{jid}/preview/{name}")
    def job_preview_file(jid: int, name: str):
        job = db.job(jid)
        if not job or not job.get("workdir") or not preview.NAME.match(name):
            raise HTTPException(404, "preview not found")
        p = Path(job["workdir"]) / "preview" / name
        if not p.exists():
            raise HTTPException(404, "preview not found")
        return FileResponse(p, media_type="video/mp4")

    @app.get("/jobs/{jid}/transcript")
    def job_transcript(jid: int):
        job = db.job(jid)
        p = Path(job["workdir"]) / "transcript.json" if job and job.get("workdir") else None
        if not p or not p.exists():
            raise HTTPException(404, "no transcript yet")
        segs = json.loads(p.read_text(encoding="utf-8"))
        return [{"s": s["s"], "e": s["e"], "text": s["text"]} for s in segs]

    @app.post("/jobs/{jid}/clips")
    def add_clip(jid: int, body: NewClip):
        return guard(queue.add_clip, jid, body.start, body.end, body.title)

    @app.get("/jobs/{jid}/edits-allowed")
    def edits_allowed(jid: int):
        """Whether the project's campaign rules ban compilations / reused clips (warn before an edit)."""
        job = db.job(jid)
        if not job:
            raise HTTPException(404, "job not found")
        camp = db.campaign_of(job)
        ban = publish.edits_banned(camp["rules"], camp.get("rules_text") or "") if camp else None
        return {"allowed": ban is None, "rule": ban}

    @app.post("/jobs/{jid}/edits")
    def make_edit(jid: int, body: NewEdit):
        """A new edit from moments you chose (see edits.py)."""
        return guard(queue.make_edit, jid, body.parts, body.kind, body.title)

    @app.post("/edits/draft")
    def draft_edit(body: DraftEdit):
        """The AI drafts one edit from a campaign's videos (or the ticked clips), in the background.
        The result comes as an "edit_draft" event on /ws."""
        return {"id": guard(queue.draft_edit, body.campaign_id, body.theme, body.kind, body.clip_ids, body.sources)}

    @app.post("/jobs/{jid}/pick-more")
    def pick_more(jid: int, body: PickMore):
        guard(queue.pick_more, jid, body.count)
        return {"ok": True}

    @app.get("/jobs/{jid}/key-names")
    def get_key_names(jid: int):
        """The people / show of a project, found by the AI the first time."""
        return {"names": guard(queue.key_names, jid)}

    @app.put("/jobs/{jid}/key-names")
    def put_key_names(jid: int, body: KeyNames):
        return {"names": guard(queue.set_key_names, jid, body.names)}

    @app.post("/jobs/{jid}/key-names/detect")
    def detect_key_names(jid: int):
        return {"names": guard(queue.key_names, jid, detect=True)}

    @app.post("/jobs/{jid}/post-texts")
    def write_posts(jid: int, body: WritePosts):
        return {"written": guard(queue.write_posts, jid, body.clip_ids)}
