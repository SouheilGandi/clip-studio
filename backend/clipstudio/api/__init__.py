"""HTTP + websocket API used by the Electron app (localhost only).

create_app builds the shared objects (database, settings, job queue, events, publisher) into an
AppContext and registers one group of routes per area from api/routes/."""
from __future__ import annotations

import asyncio
import os
import re
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .. import __version__, problems
from ..db import DB
from ..events import EventHub
from ..publisher import Publisher
from ..settings import Settings, app_home
from ..worker import JobQueue
from .context import AppContext, make_prepare
from .routes import campaigns, clips, jobs, media, posting, system

QUIT_CODE = 75  # the desktop app closes itself when the backend exits with this code

# Who may call the API from a browser engine: the app itself (file:// page = "null"/"file://",
# the dev server on localhost). Any website open in the user's browser sends its own Origin and
# is refused, so it can't read files, change settings or delete campaigns. Requests without an
# Origin (update.ps1, curl, <img>/<video> loads from the app) are allowed.
LOCAL_ORIGIN = r"^(null|file://.*|https?://(localhost|127\.0\.0\.1)(:\d+)?)$"


class LocalOriginOnly:
    """ASGI middleware refusing HTTP and websocket requests from foreign origins."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            origin = dict(scope.get("headers") or []).get(b"origin")
            if origin is not None and not re.match(LOCAL_ORIGIN, origin.decode("latin-1")):
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close", "code": 1008})
                    return
                await JSONResponse({"detail": "forbidden origin"}, status_code=403)(scope, receive, send)
                return
        await self.app(scope, receive, send)



def _exit_soon() -> None:
    def stop() -> None:
        from .. import engine
        engine.kill_all()  # downloads / renders would otherwise keep running after the app closes
        os._exit(QUIT_CODE)
    threading.Timer(0.5, stop).start()


def create_app(home: Path | None = None, start_queue: bool = True) -> FastAPI:
    home = home or app_home()
    home.mkdir(parents=True, exist_ok=True)
    settings = Settings(home / "settings.json")
    db = DB(home / "clipstudio.db")
    plog = problems.init(home)
    hub = EventHub()
    queue = JobQueue(db, settings, hub, home)
    prepare = make_prepare(db, queue)
    publisher = Publisher(db, settings, hub, prepare)
    ctx = AppContext(db=db, settings=settings, queue=queue, hub=hub, publisher=publisher,
                     plog=plog, home=home, prepare=prepare)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        hub.bind(asyncio.get_running_loop())
        if start_queue:
            queue.start()
            publisher.start()
        yield
        publisher.stop()
        queue.shutdown()

    app = FastAPI(title="Clip Studio backend", version=__version__, lifespan=lifespan)
    app.state.db, app.state.settings, app.state.queue, app.state.hub = db, settings, queue, hub
    app.state.publisher = publisher
    app.add_middleware(CORSMiddleware, allow_origin_regex=LOCAL_ORIGIN, allow_methods=["*"], allow_headers=["*"])
    app.add_middleware(LocalOriginOnly)

    @app.exception_handler(Exception)
    async def unexpected(request: Request, exc: Exception):
        """Anything an endpoint didn't expect: keep it in the Problems list, answer 500."""
        import traceback
        plog.record("api", f"{request.method} {request.url.path}: {type(exc).__name__}: {exc}",
                    "".join(traceback.format_exception(exc)))
        return JSONResponse({"detail": f"{type(exc).__name__}: {exc}"}, status_code=500)

    # clips last: its catch-all POST /clips/{cid}/{action} must come after every other clip route
    for group in (system, jobs, media, campaigns, posting, clips):
        group.register(app, ctx)
    return app
