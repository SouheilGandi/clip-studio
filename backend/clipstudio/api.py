"""HTTP + websocket API used by the Electron app (localhost only)."""
from __future__ import annotations

import asyncio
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
