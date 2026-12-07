"""Where a clip comes from and how it is framed: source media, framing analysis, webcam box, layout render options."""
from __future__ import annotations

import json
import threading
from pathlib import Path

from .. import edits, engine, reframe
from ..paths import job_source, source_video


def _iou(a: dict, b: dict) -> float:
    x0, y0 = max(a["x"], b["x"]), max(a["y"], b["y"])
    x1, y1 = min(a["x"] + a["w"], b["x"] + b["w"]), min(a["y"] + a["h"], b["y"] + b["h"])
    inter = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    union = a["w"] * a["h"] + b["w"] * b["h"] - inter
    return inter / union if union > 0 else 0.0


class FramingMixin:
    """Part of JobQueue (see worker/__init__.py): uses its db, settings, hub and helpers."""

    def _segs(self, job: dict) -> list:
        p = Path(job["workdir"]) / "transcript.json" if job.get("workdir") else None
        return json.loads(p.read_text(encoding="utf-8")) if p and p.exists() else []

    def sources(self, job: dict):
        """(video, transcript, length) functions of a part's project, for edits whose moments
        come from several videos (edits.py): None = `job` itself."""
        cache: dict = {}

        def get(jid):
            jid = job.get("id") if jid is None else jid
            if jid not in cache:
                j = job if jid == job.get("id") else (self.db.job(jid) or {})
                wd = Path(j["workdir"]) if j.get("workdir") else None
                cache[jid] = (j, source_video(wd))
            return cache[jid]

        def src(jid):
            j, v = get(jid)
            if not v:
                raise ValueError(f"the source video of {j.get('title') or 'a project'} is missing (cleaned up?)")
            return v
        segs_cache: dict = {}

        def segs(jid):
            if jid not in segs_cache:
                segs_cache[jid] = self._segs(get(jid)[0])
            return segs_cache[jid]

        def dur(jid):
            j, _v = get(jid)
            if not j:
                raise ValueError("a moment comes from a project that no longer exists")
            return j.get("duration")
        return src, segs, dur

    def layout_keys(self, job: dict) -> list[str]:
        """Where a webcam box is remembered, most specific first."""
        keys = []
        if job.get("channel"):
            keys.append(f"channel:{job['channel'].strip().lower()}")
        if job.get("campaign_id"):
            keys.append(f"campaign:{job['campaign_id']}")
        keys.append(f"job:{job['id']}")
        return keys

    def media(self, c: dict, job: dict | None = None, cancel=lambda: False,
              segs: bool = True) -> tuple[Path, Path, list, float | None]:
        """(folder for caches, video, transcript, length) a clip is cut from: the project's source,
        or for an edit its stitched working video on the edit's own timeline (edits.ensure).
        `segs=False` skips reading the project's transcript where it isn't needed."""
        job = job or self.db.job(c["job_id"]) or {}
        workdir = Path(job["workdir"]) if job.get("workdir") else None
        src = source_video(workdir)
        if not src:
            raise ValueError("source video not found")
        if c.get("edit") and c.get("id"):
            with self._framing_lock(f"edit:{c['id']}"):
                vsrc, vsegs, _d = self.sources(job)
                video, esegs, total = edits.ensure(workdir, c["id"], vsrc, vsegs, c["edit"], cancel)
            return edits.folder(workdir, c["id"]), video, esegs, total
        return workdir, src, (self._segs(job) if segs else []), (float(job["duration"]) if job.get("duration") else None)

    def _pad(self, c: dict, render: engine.RenderOptions) -> float:
        return 0.0 if c.get("edit") else render.pad  # an edit's moments are already cut exactly

    def framing(self, c: dict, cancel=lambda: False, job: dict | None = None) -> dict:
        """Framing analysis (faces, speakers, shots, black bars, webcam) of a clip, cached on disk.
        A little extra is analysed around the clip so nudging its start/end reuses it."""
        job = job or self.db.job(c["job_id"]) or {}
        folder, src, _segs, dur = self.media(c, job, cancel, segs=False)
        _o, render, _g = self._options(job)
        pad = self._pad(c, render)
        a = max(0.0, c["start"] - pad - 1.0)
        b = c["end"] + pad + 1.0
        if dur:
            b = min(b, float(dur))
        with self._framing_lock(src):
            return reframe.cached_analysis(folder / "framing", src, a, b, cancel)

    def _framing_lock(self, src: Path | str) -> threading.Lock:
        with self._lock:
            return self._framing_locks.setdefault(str(src), threading.Lock())

    def _cam_for(self, c: dict, job: dict, an: dict | None) -> tuple[dict | None, float, str]:
        """Webcam box for split screen: the clip's own > the one remembered for the channel
        (unless this clip clearly shows the webcam somewhere else) > the detected one."""
        lay = c.get("layout") or {}
        saved = self.db.layout(*self.layout_keys(job)) if job else None
        split = float(lay.get("split") or (saved or {}).get("split") or 0.4)
        if lay.get("cam"):
            return lay["cam"], split, "clip"
        found = (an or {}).get("cam") if (an or {}).get("cam_kind") == "cam" else None
        if saved:
            if found and _iou(found, saved["cam"]) < 0.3:
                return found, split, "moved"
            return saved["cam"], split, "saved"
        return found, split, "auto" if found else ((an or {}).get("cam_kind") or "none")

    def _clip_render_opts(self, c: dict, base: engine.RenderOptions, an: dict | None = None) -> engine.RenderOptions:
        from dataclasses import replace
        lay = c.get("layout") or {}
        fields: dict = {"frame": lay.get("frame"), "subject": lay.get("subject"), "shots": lay.get("shots") or {}}
        if lay.get("mode") in engine.LAYOUT_MODES:
            fields["mode"] = lay["mode"]
        for k in ("bg", "bg_color", "seam", "pip", "upscale"):
            if k in lay:
                fields[k] = lay[k]
        modes = {fields.get("mode", base.mode)} | {v.get("mode") for v in fields["shots"].values()}
        if modes & {"split", "pip", "auto"}:
            job = self.db.job(c["job_id"]) or {}
            fields["cam"], fields["split"], _ = self._cam_for(c, job, an)
            if lay.get("split"):
                fields["split"] = float(lay["split"])
        fields["overlays"] = [{**o, "path": str(self.assets / Path(o["file"]).name)}
                              for o in (c.get("overlays") or []) if o.get("file")]
        fields["broll"] = self._broll_of(c)
        if c.get("edit"):
            fields["pad"] = 0.0
        return replace(base, **fields)

    def _broll_of(self, c: dict) -> list[dict]:
        """The clip's b-roll with each file's path in the assets folder."""
        return [{**b, "path": str(self.assets / Path(b["file"]).name)}
                for b in ((c.get("layout") or {}).get("broll") or []) if b.get("file")]

    def detect_cam(self, cid: int) -> dict:
        c = self.db.clip(cid)
        if not c:
            raise KeyError("clip not found")
        job = self.db.job(c["job_id"]) or {}
        an = self.framing({**c, "layout": None}, job=job)
        cam, split, source = self._cam_for({**c, "layout": None}, job, an)
        return {"cam": cam, "split": split, "source": source}

    def clip_framing(self, cid: int, subject: dict | None = None) -> dict:
        """What the live preview needs to show the real framing: bars, shots, every tracked
        face and the camera path (following `subject` if given)."""
        c = self.db.clip(cid)
        if not c:
            raise KeyError("clip not found")
        job = self.db.job(c["job_id"]) or {}
        an = self.framing(c, job=job)
        path = reframe.camera_path(an, subject)
        cam, _split, _src = self._cam_for(c, job, an)
        shots = [{**sh, "auto": reframe.auto_mode(an, sh["a"], sh["b"], cam),
                  "duo": reframe.duo_windows(an, sh["a"], sh["b"])} for sh in reframe.shots(an)]
        return {"W": an["W"], "H": an["H"], "fps": an["fps"], "a": an["a"], "bars": an["bars"], "cuts": an["cuts"],
                "cam": cam, "cam_kind": an["cam_kind"], "path": path["path"],
                "action_path": reframe.camera_path(an, ignore_faces=True)["path"], "shots": shots,
                "tracks": [{"id": t["id"], "f": [p[:5] for p in t["f"]]} for t in an["tracks"]]}

    def framing_size(self, job: dict) -> tuple[int, int] | None:
        src = job_source(job)
        return reframe.probe_size(src) if src else None
