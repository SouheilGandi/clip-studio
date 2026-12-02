"""HTTP + websocket API used by the Electron app (localhost only)."""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import __version__
from .ai import ask, provider_status
from .ai.base import ProviderError
from . import styles
from .campaigns import extract_rules, normalize_rules, pdf_text
from .db import ACTIVE, DB
from .events import EventHub
from .settings import Settings, app_home
from .worker import JobQueue

QUIT_CODE = 75  # the desktop app closes itself when the backend exits with this code


def _exit_soon() -> None:
    threading.Timer(0.5, lambda: os._exit(QUIT_CODE)).start()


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


class FramingRequest(BaseModel):
    subject: dict | None = None      # {t, x, y}: the person to follow, None = whoever talks


class CleanCaptions(BaseModel):
    captions: list[dict] | None = None  # the lines shown in the editor (default: saved ones)


class PostTexts(BaseModel):
    tiktok: str = ""
    instagram: str = ""
    youtube_title: str = ""
    youtube: str = ""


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


class CampaignEdit(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    rules_text: str | None = None
    rules: dict | None = None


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
    hub = EventHub()
    queue = JobQueue(db, settings, hub, home)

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
        return _guard(queue.edit_clip, cid, body.start, body.end, body.title, body.style, body.captions,
                      body.reset_style, body.reset_captions, body.layout, body.overlays, body.render)

    @app.put("/clips/{cid}/post")
    def set_post(cid: int, body: PostTexts):
        c = db.clip(cid)
        if not c:
            raise HTTPException(404, "clip not found")
        db.update_clip(cid, post=body.model_dump())
        hub.publish({"type": "clips", "job_id": c["job_id"]})
        return db.clip(cid)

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

    @app.get("/campaigns/{cid}/logo")
    def get_logo(cid: int):
        c = _campaign(cid)
        p = Path(c["logo_path"]) if c.get("logo_path") else None
        if not p or not p.exists():
            raise HTTPException(404, "no logo")
        return FileResponse(p, media_type=IMAGE_TYPES.get(p.suffix.lower(), "image/png"))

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
