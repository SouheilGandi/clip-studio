"""Campaigns: rules (paste or PDF), logo, export of approved clips."""
from __future__ import annotations

import shutil
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

from ...ai import ask
from ...ai.base import ProviderError
from ... import posting
from ...campaigns import extract_rules, normalize_rules, pdf_text
from ...db import ACTIVE
from ..context import IMAGE_TYPES, AppContext
from ..models import ExportReq, NewCampaign, CampaignEdit, RulesSource, LogoSource


def register(app: FastAPI, ctx: AppContext) -> None:
    db, settings, queue, hub, home = ctx.db, ctx.settings, ctx.queue, ctx.hub, ctx.home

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
