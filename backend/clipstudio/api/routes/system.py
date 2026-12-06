"""Health, app quit, settings, the Problems list and the live event socket."""
from __future__ import annotations

import shutil

from fastapi import FastAPI, WebSocket, WebSocketDisconnect

from ... import __version__
from ...ai import provider_status
from ..context import AppContext
from ..models import ProblemReport


def register(app: FastAPI, ctx: AppContext) -> None:
    db, settings, hub, plog = ctx.db, ctx.settings, ctx.hub, ctx.plog

    @app.get("/problems")
    def list_problems(limit: int = 200):
        items = plog.items(db, limit)
        return {"items": items, "count": len(items), "log_file": str(plog.file)}

    @app.post("/problems/clear")
    def clear_problems():
        plog.clear()
        return {"ok": True}

    @app.post("/problems/report")
    def report_problem(r: ProblemReport):
        """Errors from the app window (crashes in a screen, failed requests)."""
        plog.record(r.source or "window", r.message, r.detail)
        return {"ok": True}

    @app.get("/health")
    def health():
        return {"ok": True, "version": __version__, "ffmpeg": shutil.which("ffmpeg") is not None}

    @app.post("/app/quit")
    def quit_app():
        """Close the whole app (backend, then the window), e.g. to restart it after an update."""
        from .. import _exit_soon  # looked up at call time (tests replace it)
        _exit_soon()
        return {"ok": True}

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
