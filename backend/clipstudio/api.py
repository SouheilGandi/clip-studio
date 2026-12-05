"""HTTP + websocket API used by the Electron app (localhost only)."""
from __future__ import annotations

import asyncio
import html
import json
import os
import secrets
import shutil
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

from . import __version__
from .ai import ask, provider_status
from .ai.base import ProviderError
from . import edits, posting, preview, problems, publish, social, styles
from .publisher import Publisher, connected
from .campaigns import extract_rules, normalize_rules, pdf_text
from .db import ACTIVE, DB
from .events import EventHub
from .settings import Settings, app_home
from .worker import JobQueue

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
            import re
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
        from . import engine
        engine.kill_all()  # downloads / renders would otherwise keep running after the app closes
        os._exit(QUIT_CODE)
    threading.Timer(0.5, stop).start()


class ClipEdit(BaseModel):
    start: float | None = None
    end: float | None = None
    title: str | None = None
    style: dict | None = None        # this clip's own style (partial), see styles.py
    captions: list[dict] | None = None  # edited caption lines [{s, e, text}]
    reset_style: bool = False        # back to the campaign / app style
    reset_captions: bool = False     # back to automatic captions
    layout: dict | None = None       # engine.clean_layout: {mode, cam, split, frame, subject, bg, bg_color, seam}
    overlays: list[dict] | None = None  # [{file, x, y, w, opacity, s, e}]
    render: bool = False             # rebuild the video now (default: on export)
    edit: dict | None = None         # an edit's moments {kind?, parts: [{s, e, tr}]} (edits.py)


class ProblemReport(BaseModel):
    message: str = Field(max_length=2000)
    detail: str = Field(default="", max_length=20000)
    source: str = Field(default="window", max_length=40)


class PunchRequest(BaseModel):
    mode: str
    start: float | None = None
    end: float | None = None


class MusicSource(BaseModel):
    path: str


class UpscalePreview(BaseModel):
    t: float                         # source seconds
    win: list[float] = Field(default_factory=lambda: [0.0, 0.0, 1.0, 1.0])  # x, y, w, h fractions


class FramingRequest(BaseModel):
    subject: dict | None = None      # {t, x, y}: the person to follow, None = whoever talks


class CleanCaptions(BaseModel):
    captions: list[dict] | None = None  # the lines shown in the editor (default: saved ones)


class PostTexts(BaseModel):
    tiktok: str = ""
    instagram: str = ""
    youtube_title: str = ""
    youtube: str = ""
    x: str = ""
    sfw: bool | None = None          # the AI's safe-for-work call on the clip (None = not judged)
    sfw_reason: str = ""
    off: list[str] = Field(default_factory=list)    # platforms this clip does NOT go to
    allow: list[str] = Field(default_factory=list)  # strict platforms you allowed despite sfw = false
    alts: dict[str, list[str]] = Field(default_factory=dict)  # other versions of each text, to pick from


class KeyNames(BaseModel):
    names: list[str] = Field(default_factory=list)


class WritePosts(BaseModel):
    clip_ids: list[int] | None = None


class ExportReq(BaseModel):
    campaign_id: int | None = None   # all projects of a campaign
    job_id: int | None = None        # or one project
    write_posts: bool = True         # write missing post texts first
    clip_ids: list[int] | None = None  # only these clips (picked on the grid), approved or not


class AssetSource(BaseModel):
    path: str  # an image on this computer


class AssetData(BaseModel):
    png_base64: str = Field(max_length=4_000_000)  # an image made in the app (emoji sticker)


class NewClip(BaseModel):
    start: float
    end: float
    title: str = ""


class NewEdit(BaseModel):
    parts: list[dict] = Field(min_length=1)  # [{s, e, tr}] source seconds, in play order
    kind: str = "compilation"                # compilation | story
    title: str = ""


class DraftEdit(BaseModel):
    campaign_id: int | None = None
    theme: str = Field(default="", max_length=300)
    kind: str = "auto"                     # auto | compilation | story
    clip_ids: list[int] | None = None      # only from these clips (ticked in the grid)
    sources: list[str] = Field(default_factory=list)  # new links: processed first, then used


class PickMore(BaseModel):
    count: int = 3


class NewJobs(BaseModel):
    sources: list[str] = Field(min_length=1)
    options: dict = Field(default_factory=dict)  # per-job overrides: num_picks, language, render{...}
    campaign_id: int | None = None


class JobEdit(BaseModel):
    campaign_id: int | None = None  # None = move to "No campaign"


class NewCampaign(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class CampaignPosting(BaseModel):
    account_ids: list[int] = Field(default_factory=list)  # pre-ticked when posting this campaign's clips
    slots: list[str] = Field(default_factory=list)        # own posting times, [] = the app's


class CampaignEdit(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    rules_text: str | None = None
    rules: dict | None = None
    posting: CampaignPosting | None = None


class NewAccount(BaseModel):
    platform: str
    name: str = Field(min_length=1, max_length=80)


class AccountEdit(BaseModel):
    name: str = Field(min_length=1, max_length=80)


class NewPosts(BaseModel):
    clip_ids: list[int] = Field(min_length=1)
    account_ids: list[int] = Field(min_length=1)
    now: bool = False                # post right away instead of the next free slots


class InstagramToken(BaseModel):
    token: str = Field(min_length=20, max_length=2000)  # from Meta's developer dashboard
    ig_user_id: str = ""             # which account, when the token covers several and can't tell


class PostEdit(BaseModel):
    status: str | None = None        # scheduled | posted | skipped
    url: str | None = None
    due_at: float | None = None


class RulesSource(BaseModel):
    text: str = ""
    pdf_path: str = ""  # a PDF on this computer (picked in the app)


class LogoSource(BaseModel):
    path: str  # an image on this computer (picked or dropped in the app)


IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}


def create_app(home: Path | None = None, start_queue: bool = True) -> FastAPI:
    home = home or app_home()
    home.mkdir(parents=True, exist_ok=True)
    settings = Settings(home / "settings.json")
    db = DB(home / "clipstudio.db")
    plog = problems.init(home)
    hub = EventHub()
    queue = JobQueue(db, settings, hub, home)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        hub.bind(asyncio.get_running_loop())
        if start_queue:
            queue.start()
            publisher.start()
        yield
        publisher.stop()
        queue.shutdown()

    def _prepare(pid: int) -> dict:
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

    publisher = Publisher(db, settings, hub, _prepare)
    oauth_pending: dict[str, dict] = {}  # state -> {account_id, verifier, redirect}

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

    @app.get("/jobs/{jid}/preview")
    def job_preview(jid: int, start: float, end: float):
        """A light copy of [start, end] for the editor (made on first ask, a few seconds)."""
        job = db.job(jid)
        src = next(Path(job["workdir"]).glob("source.*"), None) if job and job.get("workdir") else None
        if not src:
            raise HTTPException(404, "source video not found")
        try:
            f, a, b = preview.make(Path(job["workdir"]), src, start, end, job.get("duration"))
        except Exception as e:
            raise HTTPException(500, str(e)[:300])
        return {"url": f"/jobs/{jid}/preview/{f.name}", "from": a, "to": b}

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

    @app.get("/jobs/{jid}/edits-allowed")
    def edits_allowed(jid: int):
        """Whether the project's campaign rules ban compilations / reused clips (warn before an edit)."""
        job = db.job(jid)
        if not job:
            raise HTTPException(404, "job not found")
        camp = db.campaign(job["campaign_id"]) if job.get("campaign_id") else None
        ban = publish.edits_banned(camp["rules"], camp.get("rules_text") or "") if camp else None
        return {"allowed": ban is None, "rule": ban}

    @app.post("/jobs/{jid}/edits")
    def make_edit(jid: int, body: NewEdit):
        """A new edit from moments you chose (see edits.py)."""
        return _guard(queue.make_edit, jid, body.parts, body.kind, body.title)

    @app.post("/edits/draft")
    def draft_edit(body: DraftEdit):
        """The AI drafts one edit from a campaign's videos (or the ticked clips), in the background.
        The result comes as an "edit_draft" event on /ws."""
        return {"id": _guard(queue.draft_edit, body.campaign_id, body.theme, body.kind, body.clip_ids, body.sources)}

    # where a clip is cut from: the project's source, or an edit's stitched working video
    def _media(cid: int):
        c = db.clip(cid)
        if not c:
            raise HTTPException(404, "clip not found")
        return c, _guard(queue.media, c)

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
            return job_preview(c["job_id"], start, end)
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

    @app.post("/jobs/{jid}/pick-more")
    def pick_more(jid: int, body: PickMore):
        _guard(queue.pick_more, jid, body.count)
        return {"ok": True}

    @app.patch("/clips/{cid}")
    def edit_clip(cid: int, body: ClipEdit):
        return _guard(queue.edit_clip, cid, body.start, body.end, body.title, body.style, body.captions,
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
        return {"path": str(_guard(queue.x_version, cid, force=headline).resolve())}

    @app.get("/jobs/{jid}/key-names")
    def get_key_names(jid: int):
        """The people / show of a project, found by the AI the first time."""
        return {"names": _guard(queue.key_names, jid)}

    @app.put("/jobs/{jid}/key-names")
    def put_key_names(jid: int, body: KeyNames):
        return {"names": _guard(queue.set_key_names, jid, body.names)}

    @app.post("/jobs/{jid}/key-names/detect")
    def detect_key_names(jid: int):
        return {"names": _guard(queue.key_names, jid, detect=True)}

    @app.post("/jobs/{jid}/post-texts")
    def write_posts(jid: int, body: WritePosts):
        return {"written": _guard(queue.write_posts, jid, body.clip_ids)}

    @app.post("/export")
    def export(body: ExportReq):
        if body.job_id is not None:
            job = db.job(body.job_id)
            if not job:
                raise HTTPException(404, "job not found")
            camp = db.campaign(job["campaign_id"]) if job.get("campaign_id") else None
            ids, name = [body.job_id], (camp or {}).get("name") or "No campaign"
        elif body.campaign_id is not None:
            camp = db.campaign(body.campaign_id)
            if not camp:
                raise HTTPException(404, "campaign not found")
            ids, name = [j["id"] for j in db.jobs() if j.get("campaign_id") == body.campaign_id], camp["name"]
        else:
            ids, name = [j["id"] for j in db.jobs() if not j.get("campaign_id")], "No campaign"
        if body.clip_ids is not None:
            ids = sorted({c["job_id"] for x in body.clip_ids if (c := db.clip(x))})
        r = queue.export(ids, name, body.write_posts, body.clip_ids)
        if not r["count"]:
            raise HTTPException(400, "no approved clips to export yet")
        return r

    @app.post("/clips/{cid}/detect-cam")
    def detect_cam(cid: int):
        return _guard(queue.detect_cam, cid)

    @app.post("/assets")
    def add_asset(body: AssetSource):
        import hashlib
        src = Path(body.path.strip('"'))
        ext = src.suffix.lower()
        if not src.is_file() or ext not in IMAGE_TYPES:
            raise HTTPException(400, "pick a PNG, JPG or WEBP image")
        queue.assets.mkdir(parents=True, exist_ok=True)
        name = hashlib.sha1(src.read_bytes()).hexdigest()[:16] + ext
        if not (queue.assets / name).exists():
            shutil.copy2(src, queue.assets / name)
        return {"file": name}

    @app.post("/assets/data")
    def add_asset_data(body: AssetData):
        import base64
        import hashlib
        try:
            raw = base64.b64decode(body.png_base64.split(",")[-1], validate=True)
        except ValueError:
            raise HTTPException(400, "not a base64 image")
        if not raw.startswith(b"\x89PNG"):
            raise HTTPException(400, "send a PNG image")
        queue.assets.mkdir(parents=True, exist_ok=True)
        name = hashlib.sha1(raw).hexdigest()[:16] + ".png"
        if not (queue.assets / name).exists():
            (queue.assets / name).write_bytes(raw)
        return {"file": name}

    @app.get("/assets/{name}")
    def get_asset(name: str):
        p = queue.assets / Path(name).name
        if not p.is_file():
            raise HTTPException(404, "asset not found")
        return FileResponse(p, media_type=IMAGE_TYPES.get(p.suffix.lower(), "image/png"))

    @app.get("/clips/{cid}/look")
    def clip_look(cid: int):
        return _guard(queue.clip_look, cid)

    @app.post("/clips/{cid}/apply-style")
    def apply_style(cid: int):
        return {"updated": _guard(queue.apply_style_everywhere, cid)}

    @app.post("/clips/{cid}/apply-layout")
    def apply_layout(cid: int):
        return {"updated": _guard(queue.apply_layout_everywhere, cid)}

    # motion & sound
    @app.post("/clips/{cid}/punches")
    def clip_punches(cid: int, body: PunchRequest):
        """Automatic zoom punch times for the clip (or the range being edited)."""
        return {"punches": _guard(queue.auto_punches, cid, body.mode, body.start, body.end)}

    @app.get("/music")
    def list_music():
        return queue.music_list()

    @app.post("/music")
    def add_music(body: MusicSource):
        return _guard(queue.add_music, body.path)

    @app.get("/music/file/{name}")
    def music_file(name: str):
        from .motion import MUSIC_TYPES
        p = _guard(queue.music_file, name)
        return FileResponse(p, media_type=MUSIC_TYPES.get(p.suffix.lower(), "audio/mpeg"))

    @app.get("/sfx/{name}.wav")
    def sfx_file(name: str):
        return FileResponse(_guard(queue.sfx_file, name), media_type="audio/wav")

    @app.post("/clips/{cid}/upscale-preview")
    def upscale_preview(cid: int, body: UpscalePreview):
        """Before / after AI upscale of one frame (downloads Real-ESRGAN the first time)."""
        return _guard(queue.upscale_preview, cid, body.t, body.win)

    @app.get("/clips/{cid}/upscale-preview/{name}")
    def upscale_preview_file(cid: int, name: str):
        return FileResponse(_guard(queue.upscale_preview_file, cid, name), media_type="image/png")

    @app.post("/clips/{cid}/framing")
    def clip_framing(cid: int, body: FramingRequest):
        """Real framing for the live preview (analyses the clip the first time, ~10-40 s)."""
        return _guard(queue.clip_framing, cid, body.subject)

    # styles + fonts (for the editor and its live preview)
    @app.get("/styles")
    def list_styles():
        return {"default": styles.DEFAULT_STYLE,
                "presets": [{"id": k, "label": v["label"], "style": styles.preset_style(k)}
                            for k, v in styles.PRESETS.items()]}

    @app.get("/fonts")
    def list_fonts():
        return styles.list_fonts(home)

    @app.get("/fonts/file/{name}")
    def font_file(name: str):
        p = styles.fonts_dir(home) / Path(name).name
        if not p.is_file() or p.suffix.lower() not in (".ttf", ".otf"):
            raise HTTPException(404, "font not found")
        return FileResponse(p, media_type="font/ttf" if p.suffix.lower() == ".ttf" else "font/otf")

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
        return {"titles": _guard(queue.suggest_titles, cid)}

    @app.post("/clips/{cid}/clean-captions")
    def clean_captions(cid: int, body: CleanCaptions):
        return {"captions": _guard(queue.clean_captions, cid, body.captions)}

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

    # campaigns
    def _campaign(cid: int) -> dict:
        c = db.campaign(cid)
        if not c:
            raise HTTPException(404, "campaign not found")
        return c

    def _campaign_changed(cid: int) -> dict:
        c = _campaign(cid)
        hub.publish({"type": "campaign", "campaign_id": cid})
        return c

    @app.get("/campaigns")
    def list_campaigns():
        return db.campaigns()

    @app.post("/campaigns")
    def add_campaign(body: NewCampaign):
        cid = db.add_campaign(body.name.strip())
        db.update_campaign(cid, rules=normalize_rules({}))
        return _campaign_changed(cid)

    @app.get("/campaigns/{cid}")
    def get_campaign(cid: int):
        return _campaign(cid)

    @app.patch("/campaigns/{cid}")
    def edit_campaign(cid: int, body: CampaignEdit):
        _campaign(cid)
        fields = {}
        if body.name is not None:
            fields["name"] = body.name.strip()
        if body.rules_text is not None:
            fields["rules_text"] = body.rules_text
        if body.rules is not None:
            fields["rules"] = normalize_rules(body.rules)
        if body.posting is not None:
            fields["posting"] = {"account_ids": body.posting.account_ids,
                                 "slots": posting.clean_slots(body.posting.slots)}
        if fields:
            db.update_campaign(cid, **fields)
        return _campaign_changed(cid)

    @app.delete("/campaigns/{cid}")
    def delete_campaign(cid: int, with_projects: bool = True):
        """Delete a campaign and its files (logo, rules). With `with_projects` (default) its
        projects go too: database rows plus their folders (source video, transcript, clips)
        inside the work folder. Original files you uploaded from elsewhere are never touched."""
        c = _campaign(cid)
        jobs = [j for j in db.jobs() if j.get("campaign_id") == cid]
        if with_projects:
            busy = [j for j in jobs if j["status"] in ("queued", *ACTIVE) or queue.is_running(j["id"])]
            if busy:
                raise HTTPException(409, f"{len(busy)} video(s) of this campaign are still processing. "
                                         "Cancel them on the Upload screen first.")
        work_root = Path(settings.get()["work_dir"]).resolve()
        freed = 0
        if with_projects:
            for j in jobs:
                wd = Path(j["workdir"]).resolve() if j.get("workdir") else None
                # only folders the app created inside the work folder
                # and named the way the app names project folders (NNNN_title)
                if (wd and wd.is_dir() and wd != work_root and work_root in wd.parents
                        and wd.name.startswith(f"{j['id']:04d}_")):
                    freed += sum(f.stat().st_size for f in wd.rglob("*") if f.is_file())
                    shutil.rmtree(wd, ignore_errors=True)
                shutil.rmtree(work_root / "_downloads" / f"job_{j['id']}", ignore_errors=True)
                db.delete_job(j["id"])
                hub.publish({"type": "job_deleted", "job_id": j["id"]})
        db.delete_campaign(cid)
        shutil.rmtree(home / "campaigns" / str(cid), ignore_errors=True)
        if c.get("logo_path"):
            Path(c["logo_path"]).unlink(missing_ok=True)
        hub.publish({"type": "campaign", "campaign_id": cid})
        return {"ok": True, "projects_deleted": len(jobs) if with_projects else 0, "bytes_freed": freed}

    @app.post("/campaigns/{cid}/read-rules")
    def read_rules(cid: int, body: RulesSource):
        """Read rules (pasted text and/or a PDF) with the AI. Returns suggested settings for the
        user to confirm; nothing is saved until the app PATCHes the campaign."""
        _campaign(cid)
        text = body.text.strip()
        if body.pdf_path:
            p = Path(body.pdf_path.strip('"'))
            if not p.is_file() or p.suffix.lower() != ".pdf":
                raise HTTPException(400, "pick a .pdf file")
            try:
                text = (text + "\n\n" + pdf_text(p)).strip()
            except RuntimeError as e:
                raise HTTPException(422, str(e))
        if not text:
            raise HTTPException(400, "paste the rules or pick a PDF first")
        try:
            rules = extract_rules(text, settings.get(), ask)
        except ProviderError as e:
            raise HTTPException(502, str(e))
        except ValueError as e:
            raise HTTPException(502, f"the AI answer could not be read: {e}")
        return {"rules_text": text, "rules": rules}

    @app.post("/campaigns/{cid}/logo")
    def set_logo(cid: int, body: LogoSource):
        _campaign(cid)
        src = Path(body.path.strip('"'))
        ext = src.suffix.lower()
        if not src.is_file() or ext not in IMAGE_TYPES:
            raise HTTPException(400, "pick a PNG, JPG or WEBP image")
        folder = home / "campaigns" / str(cid)
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.glob("logo.*"):
            old.unlink(missing_ok=True)
        dest = folder / f"logo{ext}"
        shutil.copy2(src, dest)
        db.update_campaign(cid, logo_path=str(dest))
        return _campaign_changed(cid)

    @app.delete("/campaigns/{cid}/logo")
    def remove_logo(cid: int):
        c = _campaign(cid)
        if c.get("logo_path"):
            Path(c["logo_path"]).unlink(missing_ok=True)
        db.update_campaign(cid, logo_path=None)
        return _campaign_changed(cid)

    @app.get("/campaigns/{cid}/frame")
    def campaign_frame(cid: int):
        """A plain 9:16 frame from one of the campaign's videos (no logo burned in), so the logo
        can be placed on a real picture. 404 when the campaign has no video yet."""
        import subprocess
        jobs = [j for j in db.jobs() if j.get("campaign_id") == cid and j.get("workdir")]
        for j in sorted(jobs, key=lambda j: -j["id"]):
            src = next(Path(j["workdir"]).glob("source.*"), None)
            if not src:
                continue
            clips = db.clips(j["id"])
            t = (clips[0]["start"] + 2) if clips else min(30.0, (j.get("duration") or 4) / 2)
            out = home / "frames" / f"campaign_{cid}_{j['id']}.jpg"
            if not out.exists():
                out.parent.mkdir(exist_ok=True)
                r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", str(src),
                                    "-frames:v", "1", "-vf",
                                    "crop='min(iw,ih*9/16)':'min(ih,iw*16/9)',scale=540:960", "-q:v", "4", str(out)],
                                   capture_output=True, timeout=60)
                if r.returncode != 0 or not out.exists():
                    continue
            return FileResponse(out, media_type="image/jpeg")
        raise HTTPException(404, "no video in this campaign yet")

    @app.get("/campaigns/{cid}/logo")
    def get_logo(cid: int):
        c = _campaign(cid)
        p = Path(c["logo_path"]) if c.get("logo_path") else None
        if not p or not p.exists():
            raise HTTPException(404, "no logo")
        return FileResponse(p, media_type=IMAGE_TYPES.get(p.suffix.lower(), "image/png"))

    # ------------------------------------------------------------- posting
    def _account_out(a: dict) -> dict:
        """Never sends tokens to the app."""
        out = {k: v for k, v in a.items() if k != "auth"}
        return {**out, "connected": connected(a), "mode": "api" if connected(a) else "window",
                "api_available": a["platform"] in ("youtube", "instagram"),
                "login_url": posting.LOGIN_URLS.get(a["platform"], ""),
                "upload_url": posting.UPLOAD_URLS.get(a["platform"], "")}

    def _post_out(p: dict | None) -> dict | None:
        if p is None:
            return None
        return {**p, "auto": connected(db.account(p["account_id"])) if p.get("account_id") else False}

    @app.get("/oauth/youtube/start")
    def youtube_start(account_id: int, request: Request):
        """Google sign-in for a YouTube account, opened in your normal browser."""
        acc = db.account(account_id)
        if not acc or acc["platform"] != "youtube":
            raise HTTPException(404, "YouTube account not found")
        s = settings.get()
        if not s.get("youtube_client_id") or not s.get("youtube_client_secret"):
            raise HTTPException(409, "Add your Google client ID and secret in Settings → Social accounts first")
        port = request.url.port or 8765
        redirect = f"http://127.0.0.1:{port}/oauth/youtube/callback"
        verifier, challenge = social.pkce_pair()
        state = secrets.token_urlsafe(24)
        oauth_pending[state] = {"account_id": account_id, "verifier": verifier, "redirect": redirect, "t": time.time()}
        return {"url": social.youtube_auth_url(s["youtube_client_id"], redirect, state, challenge)}

    def _page(title: str, text: str, ok: bool) -> HTMLResponse:
        color = "#22c55e" if ok else "#ef4444"
        return HTMLResponse(f"""<!doctype html><meta charset="utf-8"><title>{title}</title>
<body style="background:#0b0d12;color:#e8eaf0;font-family:Segoe UI,system-ui,sans-serif;display:grid;place-items:center;height:100vh;margin:0">
<div style="max-width:440px;text-align:center"><h2 style="color:{color}">{title}</h2><p>{text}</p></div></body>""",
                            status_code=200 if ok else 400)

    @app.get("/oauth/youtube/callback")
    def youtube_callback(state: str = "", code: str = "", error: str = ""):
        pend = oauth_pending.pop(state, None)
        if error or not pend or not code:
            return _page("Not connected", f"Google said: {html.escape(error or 'the sign-in link expired')}. Close this tab and try again from Clip Studio.", False)
        s = settings.get()
        try:
            auth = social.youtube_exchange(s["youtube_client_id"], s["youtube_client_secret"], code,
                                           pend["verifier"], pend["redirect"])
            ch = social.youtube_channel(auth["access_token"])
        except social.SocialError as e:
            return _page("Not connected", html.escape(str(e)), False)
        db.set_account_auth(pend["account_id"], auth, ch)
        if ch.get("channel_title"):
            db.rename_account(pend["account_id"], ch["handle"] or ch["channel_title"])
        hub.publish({"type": "posts"})
        return _page("YouTube connected", f"Clip Studio can now post Shorts to <b>{html.escape(str(ch.get('channel_title') or ''))}</b>. You can close this tab.", True)

    @app.post("/accounts/{aid}/instagram-token")
    def instagram_token(aid: int, body: InstagramToken):
        """Connect Instagram with a token from Meta's dashboard. One system user token
        (Unified login) can cover several accounts: the others are added and connected too."""
        acc = db.account(aid)
        if not acc or acc["platform"] != "instagram":
            raise HTTPException(404, "Instagram account not found")
        tok = social.clean_token(body.token)
        try:
            if body.ig_user_id.strip():
                found = [social.instagram_account(tok, body.ig_user_id.strip())]
            else:
                found = social.instagram_accounts(tok)
        except social.SocialError as e:
            hint = (" The token looks cut off: on Meta's page use the copy button next to the token, "
                    "or generate a new one, then paste it again.") if "parse" in str(e).lower() else ""
            if "can't reach any instagram" in str(e).lower():
                hint = (" Meta doesn't say which Instagram account it is for: type the account's ID in the "
                        "'Instagram account ID' box (the number next to the account on Meta's 'Generate access tokens' step).")
            raise HTTPException(400, f"That token didn't work: {e}.{hint}")
        if not found:
            raise HTTPException(400, "The token works, but it can't reach any Instagram account. In the Meta "
                                     "configuration, add your Instagram accounts as assets, then generate the token again.")
        norm = lambda n: (n or "").lower().lstrip("@").strip()  # noqa: E731
        others = [a for a in db.accounts() if a["platform"] == "instagram" and a["id"] != aid]
        # this account: the found one with the same name, else the first one not used by another account
        taken = {(o.get("auth") or {}).get("ig_user_id") for o in others}
        mine = next((f for f in found if norm(f["username"]) == norm(acc["name"])), None) \
            or next((f for f in found if f["ig_user_id"] not in taken), found[0])
        now = time.time()

        def link(target_id: int, f: dict) -> None:
            db.set_account_auth(target_id, {"access_token": tok, "ig_user_id": f["ig_user_id"], "refreshed_at": now,
                                              "graph": f.get("graph") or social.graph_for(tok)},
                                {"username": f["username"], "ig_user_id": f["ig_user_id"]})
            if f.get("username"):
                db.rename_account(target_id, "@" + f["username"])
        link(aid, mine)
        for f in found:
            if f is mine:
                continue
            same = next((o for o in others if (o.get("auth") or {}).get("ig_user_id") == f["ig_user_id"]
                         or norm(o["name"]) == norm(f["username"])), None)
            link(same["id"] if same else db.add_account("instagram", "@" + (f["username"] or f["ig_user_id"])), f)
        hub.publish({"type": "posts"})
        return {**_account_out(db.account(aid)), "connected_count": len(found)}

    @app.post("/accounts/{aid}/disconnect")
    def disconnect_account(aid: int):
        if not db.account(aid):
            raise HTTPException(404, "account not found")
        db.set_account_auth(aid, None, None)
        hub.publish({"type": "posts"})
        return _account_out(db.account(aid))

    @app.get("/accounts")
    def list_accounts():
        return [_account_out(a) for a in db.accounts()]

    @app.post("/accounts")
    def add_account(body: NewAccount):
        if body.platform not in posting.PLATFORMS:
            raise HTTPException(400, "platform must be tiktok, instagram, youtube or x")
        aid = db.add_account(body.platform, body.name.strip())
        hub.publish({"type": "posts"})
        return _account_out(db.account(aid))

    @app.patch("/accounts/{aid}")
    def edit_account(aid: int, body: AccountEdit):
        if not db.account(aid):
            raise HTTPException(404, "account not found")
        db.rename_account(aid, body.name.strip())
        hub.publish({"type": "posts"})
        return _account_out(db.account(aid))

    @app.delete("/accounts/{aid}")
    def delete_account(aid: int):
        if not db.account(aid):
            raise HTTPException(404, "account not found")
        db.delete_account(aid)
        hub.publish({"type": "posts"})
        return {"ok": True}

    def _slots_for(clip_id: int) -> list[str]:
        c = db.clip(clip_id)
        job = db.job(c["job_id"]) if c else None
        camp = db.campaign(job["campaign_id"]) if job and job.get("campaign_id") else None
        own = (camp or {}).get("posting", {}).get("slots") or []
        return posting.clean_slots(own) or posting.clean_slots(settings.get().get("post_slots")) or posting.DEFAULT_SLOTS

    def _roll_missed() -> None:
        """Due posts nobody posted within 2 h move to the account's next free slot."""
        now = time.time()
        late = [p for p in db.posts(status="scheduled") if p["due_at"] < now - posting.MISSED_AFTER_S]
        for p in late:
            taken = {round(x["due_at"]) for x in db.posts(status="scheduled")
                     if x["account_id"] == p["account_id"] and x["id"] != p["id"]}
            db.update_post(p["id"], due_at=posting.next_slot(_slots_for(p["clip_id"]), now, taken))
        if late:
            hub.publish({"type": "posts"})

    @app.post("/posts")
    def add_posts(body: NewPosts):
        """Queue clips for accounts: each (clip, account) gets the account's next free slot,
        never the same slot as the clip on another account, so it goes out staggered.
        With `now`, they are due right away. A clip already queued or posted on an account
        is not added twice (with `now`, its queued post becomes due now)."""
        now = time.time()
        accounts = {a["id"]: a for a in db.accounts()}
        unknown = [a for a in body.account_ids if a not in accounts]
        if unknown:
            raise HTTPException(404, f"account(s) not found: {unknown}")
        out = []
        for cid in body.clip_ids:
            c = db.clip(cid)
            if not c:
                raise HTTPException(404, f"clip {cid} not found")
            if not c.get("path"):
                raise HTTPException(409, f"clip {cid} has no video yet")
            mine = db.posts(clip_id=cid)
            slots = _slots_for(cid)
            job = db.job(c["job_id"]) or {}
            camp = db.campaign(job["campaign_id"]) if job.get("campaign_id") else None
            allowed = publish.postable(c, camp["rules"] if camp else None)
            for aid in body.account_ids:
                if accounts[aid]["platform"] not in allowed:
                    continue  # the clip doesn't go there (unticked, or not safe for that platform)
                old = next((p for p in mine if p["account_id"] == aid and p["status"] in ("scheduled", "posted")), None)
                if old:
                    if body.now and old["status"] == "scheduled":
                        db.update_post(old["id"], due_at=now)
                        out.append(old["id"])
                    continue
                if body.now:
                    due = now
                else:
                    sched = db.posts(status="scheduled")
                    taken = {round(p["due_at"]) for p in sched if p["account_id"] == aid}
                    avoid = {round(p["due_at"]) for p in sched if p["clip_id"] == cid}
                    due = posting.next_slot(slots, now, taken, avoid)
                out.append(db.add_post(cid, accounts[aid], due))
        hub.publish({"type": "posts"})
        if body.now:  # accounts connected by API post by themselves right away
            for pid in out:
                if connected(accounts.get(db.post(pid)["account_id"])):
                    publisher.publish_async(pid)
        return [_post_out(db.post(p)) for p in out]

    @app.get("/posts")
    def list_posts(campaign_id: int | None = None, clip_id: int | None = None, status: str | None = None,
                   no_campaign: bool = False):
        _roll_missed()
        return [_post_out(p) for p in db.posts(campaign_id=campaign_id, clip_id=clip_id, status=status,
                                                 any_campaign=not no_campaign)]

    @app.get("/posts/due")
    def due_posts():
        """Queued posts whose time has come and that need you (posting window). Posts on
        accounts connected by API go out by themselves."""
        _roll_missed()
        now = time.time()
        return [_post_out(p) for p in db.posts(status="scheduled")
                if p["due_at"] <= now and not connected(db.account(p["account_id"]) if p["account_id"] else None)]

    @app.get("/posts/updates")
    def post_updates(since: float):
        """Automatic posts that finished (posted or failed) since a time, for desktop notifications."""
        return [_post_out(p) for p in db.posts() if p["status"] in ("posted", "failed")
                and (p.get("updated_at") or 0) > since and p.get("account_id")
                and connected(db.account(p["account_id"]))]

    @app.post("/posts/{pid}/publish")
    def publish_post(pid: int):
        """Post now through the API (also: retry a failed post)."""
        p = _post(pid)
        if p["status"] == "posted":
            raise HTTPException(409, "already posted")
        if not connected(db.account(p["account_id"]) if p["account_id"] else None):
            raise HTTPException(409, "this account isn't connected by API, use the posting window")
        if p["status"] == "failed":
            db.update_post(pid, status="scheduled", error=None)
        publisher.publish_async(pid)
        return _post_out(db.post(pid))

    def _post(pid: int) -> dict:
        p = db.post(pid)
        if not p:
            raise HTTPException(404, "post not found")
        return p

    @app.patch("/posts/{pid}")
    def edit_post(pid: int, body: PostEdit):
        p = _post(pid)
        fields: dict = {}
        if body.status is not None:
            if body.status not in ("scheduled", "posted", "skipped"):
                raise HTTPException(400, "status must be scheduled, posted or skipped")
            fields["status"] = body.status
            fields["posted_at"] = time.time() if body.status == "posted" else None
        if body.url is not None:
            url = body.url.strip()
            fields["url"] = posting.find_link(p["platform"], url) or url or None
        if body.due_at is not None:
            fields["due_at"] = float(body.due_at)
        if fields:
            db.update_post(pid, **fields)
        hub.publish({"type": "posts"})
        return _post_out(db.post(pid))

    @app.delete("/posts/{pid}")
    def delete_post(pid: int):
        _post(pid)
        db.delete_post(pid)
        hub.publish({"type": "posts"})
        return {"ok": True}

    @app.post("/posts/{pid}/prepare")
    def prepare_post(pid: int):
        """Everything the posting window needs: the up-to-date video file and the text to type."""
        p = _post(pid)
        try:
            prep = _prepare(pid)
        except ValueError as e:
            raise HTTPException(409, str(e))
        acc = db.account(p["account_id"]) if p.get("account_id") else None
        clip = prep["clip"]
        return {"post": p, "file": prep["file"], "caption": prep["caption"], "title": prep["title"],
                "note": posting.length_note(p["platform"], float(clip["end"]) - float(clip["start"])),
                "upload_url": posting.UPLOAD_URLS[p["platform"]],
                "link_pattern": posting.POST_LINK[p["platform"]].pattern,
                "account": _account_out(acc) if acc else None,
                "platform_name": posting.PLATFORM_NAMES[p["platform"]]}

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
