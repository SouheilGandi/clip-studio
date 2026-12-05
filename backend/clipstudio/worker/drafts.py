"""AI-drafted edits across a campaign's videos, made in the background and announced as edit_draft events."""
from __future__ import annotations

import threading
import time
from pathlib import Path

from .. import edits, problems
from ..ai import ask, usage
from ..ai.base import ProviderError


class DraftsMixin:
    """Part of JobQueue (see worker/__init__.py): uses its db, settings, hub and helpers."""

    def draft_edit(self, campaign_id: int | None, theme: str = "", kind: str = "auto",
                   clip_ids: list[int] | None = None, sources: list[str] | None = None) -> str:
        """Ask the AI for one edit from the videos of a campaign (or from the clips you ticked),
        in the background. New links are added to the campaign and processed first.
        Progress and the result come as "edit_draft" events. Returns the draft's id."""
        did = f"d{int(time.time() * 1000)}"
        sources = [x.strip() for x in (sources or []) if x.strip()]
        if not clip_ids and not sources and not self._draft_jobs(campaign_id):
            raise ValueError("this campaign has no finished videos yet")
        threading.Thread(target=self._draft_safe, args=(did, campaign_id, theme, kind, clip_ids, sources),
                         daemon=True, name=f"draft-{did}").start()
        return did

    def _draft_jobs(self, campaign_id: int | None) -> list[dict]:
        camps = {c["id"] for c in self.db.campaigns()}
        out = []
        for j in self.db.jobs():
            same = j.get("campaign_id") == campaign_id if campaign_id is not None else \
                (j.get("campaign_id") is None or j.get("campaign_id") not in camps)
            if same and j["status"] == "done" and j.get("workdir") and \
                    (Path(j["workdir"]) / "transcript.json").exists() and next(Path(j["workdir"]).glob("source.*"), None):
                out.append(j)
        return out

    def _draft_event(self, did: str, status: str, message: str, **extra) -> None:
        self.hub.publish({"type": "edit_draft", "id": did, "status": status, "message": message, **extra})

    def _draft_safe(self, did, campaign_id, theme, kind, clip_ids, sources) -> None:
        try:
            self._draft(did, campaign_id, theme, kind, clip_ids, sources)
        except Exception as e:
            problems.note_exception("edit draft")
            self._draft_event(did, "failed", f"The edit couldn't be made: {str(e)[:300]}")

    def _draft(self, did, campaign_id, theme, kind, clip_ids, sources) -> None:
        from ..ai import draft as drafting
        new_ids: list[int] = []
        if sources:
            new_ids = self.add(sources, {}, campaign_id)
            self._draft_event(did, "working", f"Processing {len(new_ids)} new video{'s' if len(new_ids) != 1 else ''} first")
            deadline = time.time() + 6 * 3600
            while time.time() < deadline:
                states = [(self.db.job(j) or {}).get("status") for j in new_ids]
                if all(st in ("done", "failed", "cancelled", None) for st in states):
                    break
                time.sleep(3)
            if clip_ids is not None and not any((self.db.job(j) or {}).get("status") == "done" for j in new_ids):
                raise RuntimeError("the new videos failed to process")
        if clip_ids:
            picked = [c for c in (self.db.clip(i) for i in clip_ids) if c and not c.get("edit")]
            # clips of the new videos join the ticked ones
            picked += [c for j in new_ids for c in self.db.clips(j) if not c.get("edit")]
            if not picked:
                raise ValueError("tick at least one clip (edits can't be made from other edits)")
            by_job: dict[int, list] = {}
            for c in picked:
                by_job.setdefault(c["job_id"], []).append(c)
            jobs = [self.db.job(j) for j in by_job]
        else:
            jobs = self._draft_jobs(campaign_id)
            by_job = {j["id"]: [c for c in self.db.clips(j["id"]) if not c.get("edit")] for j in jobs}
        videos = []
        for j in jobs:
            if not j or not j.get("workdir"):
                continue
            segs = self._segs(j)
            if segs:
                videos.append({"job": j["id"], "title": j.get("title") or j["source"], "duration": j.get("duration"),
                               "segs": segs, "clips": [(c["start"], c["end"]) for c in by_job.get(j["id"], [])]})
        if not videos:
            raise ValueError("no video with speech to make an edit from")
        _o, _r, guidance = self._options(self.db.job(videos[0]["job"]) or {})
        self._draft_event(did, "working", f"The AI is building the edit from {len(videos)} video{'s' if len(videos) != 1 else ''}")
        prompt = drafting.draft_prompt(videos, theme, kind, guidance, picked=bool(clip_ids))
        meter = usage.Meter()
        try:
            got, _prov = ask(prompt, {**self.settings.get(), usage.METER_KEY: meter},
                             parse=drafting.parse_draft, tier="final")
        except ProviderError as e:
            raise RuntimeError(str(e))
        edit = drafting.build(got, videos, kind)
        own = edit["parts"][0]["job"]
        for p in edit["parts"]:
            if p["job"] == own:
                p.pop("job")
        total = edits.total(edit["parts"])
        why = got["why"] + (f' (theme: "{theme.strip()}")' if theme.strip() else "")
        cid = self.db.add_clip(own, 0.0, round(total, 2), got["title"], why.strip(), got["score"], None,
                               by_ai=True, edit=edit)
        self.db.update_clip(cid, status="rendering")
        self.hub.publish({"type": "clips", "job_id": own})
        self._draft_event(did, "working", "Stitching the edit", clip_id=cid)
        self._rerender_safe(cid)
        c = self.db.clip(cid) or {}
        if c.get("status") == "failed":
            raise RuntimeError(c.get("error") or "the edit failed to render")
        n = len({p.get("job", own) for p in edit["parts"]})
        self._draft_event(did, "done", f'New edit "{got["title"]}" is ready: {len(edit["parts"])} moments from '
                                       f'{n} video{"s" if n != 1 else ""}, {total:.0f} s', clip_id=cid)
