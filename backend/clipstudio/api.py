"""HTTP + websocket API used by the Electron app (localhost only)."""
from __future__ import annotations

import asyncio
import json
import shutil
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import __version__
from .ai import provider_status
from .db import DB
from .events import EventHub
from .settings import Settings, app_home
from .worker import JobQueue


class ClipEdit(BaseModel):
    start: float | None = None
    end: float | None = None
    title: str | None = None


class NewClip(BaseModel):
    start: float
    end: float
    title: str = ""


class PickMore(BaseModel):
    count: int = 3


class NewJobs(BaseModel):
    sources: list[str] = Field(min_length=1)
    options: dict = Field(default_factory=dict)  # per-job overrides: num_picks, language, render{...}


def create_app(home: Path | None = None, start_queue: bool = True) -> FastAPI:
    home = home or app_home()
    home.mkdir(parents=True, exist_ok=True)
    settings = Settings(home / "settings.json")
    db = DB(home / "clipstudio.db")
    hub = EventHub()
    queue = JobQueue(db, settings, hub)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        hub.bind(asyncio.get_running_loop())
        if start_queue:
            queue.start()
        yield
        queue.shutdown()

    app = FastAPI(title="Clip Studio backend", version=__version__, lifespan=lifespan)
    app.state.db, app.state.settings, app.state.queue, app.state.hub = db, settings, queue, hub
    app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

    @app.get("/health")
    def health():
        return {"ok": True, "version": __version__, "ffmpeg": shutil.which("ffmpeg") is not None}

    @app.get("/status")
    def status():
        s = settings.get()
        return {"providers": provider_status(s), "ffmpeg": shutil.which("ffmpeg") is not None,
                "work_dir": s["work_dir"]}

    # settings
    @app.get("/settings")
    def get_settings():
        return settings.public()

    @app.put("/settings")
    def put_settings(body: dict):
        return settings.update(body)

    # jobs
    @app.get("/jobs")
    def list_jobs():
        return db.jobs()

    @app.post("/jobs")
    def add_jobs(body: NewJobs):
        ids = queue.add(body.sources, body.options)
        if not ids:
            raise HTTPException(400, "no valid links")
        return {"ids": ids}

    @app.get("/jobs/{jid}")
    def get_job(jid: int):
        job = db.job(jid)
        if not job:
            raise HTTPException(404, "job not found")
        return {**job, "clips": db.clips(jid)}

    @app.post("/jobs/{jid}/cancel")
    def cancel_job(jid: int):
        queue.cancel(jid)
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
        if job["status"] in ("queued", "downloading", "transcribing", "picking", "rendering"):
            raise HTTPException(409, "cancel the job first")
        db.delete_job(jid)  # files on disk are kept
        hub.publish({"type": "job_deleted", "job_id": jid})
        return {"ok": True}

    @app.get("/jobs/{jid}/source")
    def job_source(jid: int):
        job = db.job(jid)
        src = next(Path(job["workdir"]).glob("source.*"), None) if job and job.get("workdir") else None
        if not src:
            raise HTTPException(404, "source video not found")
        return FileResponse(src, media_type="video/mp4")

    @app.get("/jobs/{jid}/transcript")
    def job_transcript(jid: int):
        job = db.job(jid)
        p = Path(job["workdir"]) / "transcript.json" if job and job.get("workdir") else None
        if not p or not p.exists():
            raise HTTPException(404, "no transcript yet")
        segs = json.loads(p.read_text(encoding="utf-8"))
        return [{"s": s["s"], "e": s["e"], "text": s["text"]} for s in segs]

    def _guard(fn, *a, **k):
        try:
            return fn(*a, **k)
        except KeyError as e:
            raise HTTPException(404, str(e).strip("'"))
        except ValueError as e:
            raise HTTPException(409, str(e))

    @app.post("/jobs/{jid}/clips")
    def add_clip(jid: int, body: NewClip):
        return _guard(queue.add_clip, jid, body.start, body.end, body.title)

    @app.post("/jobs/{jid}/pick-more")
    def pick_more(jid: int, body: PickMore):
        _guard(queue.pick_more, jid, body.count)
        return {"ok": True}

    @app.patch("/clips/{cid}")
    def edit_clip(cid: int, body: ClipEdit):
        return _guard(queue.edit_clip, cid, body.start, body.end, body.title)

    @app.post("/clips/{cid}/{action}")
    def review_clip(cid: int, action: str):
        status = {"approve": "approved", "reject": "rejected", "reset": "ready"}.get(action)
        if not status:
            raise HTTPException(404, "unknown action")
        _guard(queue.set_clip_review, cid, status)
        return {"ok": True}

    @app.get("/clips/{cid}/video")
    def clip_video(cid: int):
        c = db.clip(cid)
        if not c or not c.get("path") or not Path(c["path"]).exists():
            raise HTTPException(404, "clip file not found")
        return FileResponse(c["path"], media_type="video/mp4")

    @app.websocket("/ws")
    async def ws(socket: WebSocket):
        await socket.accept()
        q = hub.subscribe()
        try:
            while True:
                await socket.send_text(await q.get())
        except WebSocketDisconnect:
            pass
        finally:
            hub.unsubscribe(q)

    return app
