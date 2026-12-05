"""Job queue: runs each video through download -> transcribe -> pick -> render.

Several jobs run at once (settings.parallel_jobs), but only one job at a time may use
the GPU (transcription), so downloads and renders overlap with it instead of fighting
over the laptop's 6 GB of video memory.
"""
from __future__ import annotations

import json
import os
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import edits, engine, motion, reframe
from . import preview, publish, styles
from .campaigns import apply_campaign, normalize_rules, style_defaults
from . import problems
from .ai import ask, build_prompt, learn, pick_clips, picker, signals, usage
from .ai.base import ProviderError
from .db import ACTIVE, DB, UNFINISHED_CLIP
from .events import EventHub
from .settings import Settings


def num_edits(opts: dict):
    """How many edits to ask for: "auto" (AI decides, maybe none; the default) or 0-3."""
    v = opts.get("num_edits", "auto")
    if v in (None, "", "auto"):
        return "auto"
    try:
        return max(0, min(3, int(v)))
    except (TypeError, ValueError):
        return "auto"


def _iou(a: dict, b: dict) -> float:
    x0, y0 = max(a["x"], b["x"]), max(a["y"], b["y"])
    x1, y1 = min(a["x"] + a["w"], b["x"] + b["w"]), min(a["y"] + a["h"], b["y"] + b["h"])
    inter = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    union = a["w"] * a["h"] + b["w"] * b["h"] - inter
    return inter / union if union > 0 else 0.0


class JobQueue:
    def __init__(self, db: DB, settings: Settings, hub: EventHub, home: Path | None = None):
        self.db = db
        self.fonts = styles.fonts_dir(home) if home else None
        self.assets = (home / "assets") if home else Path("assets")
        self.tools = (home / "tools" / "realesrgan") if home else None
        self.music = (home / "music") if home else Path("music")
        self.sfx = (home / "sfx") if home else Path("sfx")
        self.settings = settings
        self.hub = hub
        self.gpu_lock = threading.Lock()
        self._cancel: set[int] = set()
        self._running: set[int] = set()
        self._lock = threading.Lock()
        self._framing_locks: dict[str, threading.Lock] = {}
        self._x_lock = threading.Lock()  # one X version render at a time
        self._clip_locks: dict[int, threading.RLock] = {}  # one render of the same clip at a time
        self._last_emit: dict[int, float] = {}
        self._stop = threading.Event()
        self.pool = ThreadPoolExecutor(max_workers=max(1, int(settings.get()["parallel_jobs"])),
                                       thread_name_prefix="job")
        # single clip re-renders from the review screen run beside the main queue
        self.render_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="render")

    # ------------------------------------------------------------- public
    def start(self) -> None:
        """Resume work left over from the last run (crash, app closed mid-job)."""
        for jid in self.db.jobs_with_status(*ACTIVE):
            self.db.update_job(jid, status="queued", message="resumed after restart")
        for jid in self.db.jobs_with_status("queued"):
            self._submit(jid)
        threading.Thread(target=self._cleanup_loop, daemon=True, name="cleanup").start()

    def _cleanup_loop(self) -> None:
        while True:
            try:
                self.cleanup()
            except Exception:
                problems.note_exception("cleanup")
            if self._stop.wait(3600):
                return

    def cleanup(self) -> list[int]:
        """Delete source videos of projects exported more than cleanup_days ago."""
        done = publish.cleanup_sources(self.db.jobs(), float(self.settings.get().get("cleanup_days") or 0))
        for jid in done:
            if self.db.merge_job_options(jid, source_deleted=True):
                self._emit_job(jid)
        return done

    # ------------------------------------------------------------- publishing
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
                cache[jid] = (j, next(wd.glob("source.*"), None) if wd and wd.exists() else None)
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

    def with_text(self, c: dict, job: dict) -> dict:
        """An edit with what its moments say (from every video it uses), for post texts and rule checks."""
        if not c.get("edit"):
            return c
        _src, segs, _dur = self.sources(job)
        return {**c, "edit_text": edits.text_of(segs, c["edit"]["parts"])}

    def checks(self, job: dict, clips: list[dict]) -> dict[int, list]:
        """Campaign rule check for each clip of a project."""
        if not job.get("campaign_id"):
            return {}
        camp = self.db.campaign(job["campaign_id"])
        if not camp:
            return {}
        segs = self._segs(job)
        _opts, render, _g = self._options(job)
        has_logo = bool(camp.get("logo_path") and Path(camp["logo_path"]).exists())
        names = (job.get("options") or {}).get("key_names") or []
        return {c["id"]: publish.rule_check(self.with_text(c, job), segs, camp["rules"], render, has_logo, names,
                                            camp.get("rules_text") or "") for c in clips}

    def key_names(self, jid: int, detect: bool = False) -> list[str]:
        """The people / show of a project (job options "key_names"), found by the AI the first
        time they are needed (or when `detect` asks again)."""
        job = self.db.job(jid)
        if not job:
            raise KeyError("job not found")
        opts = job.get("options") or {}
        if "key_names" in opts and not detect:
            return opts["key_names"]
        segs = self._segs(job)
        if not segs and not job.get("title"):
            return opts.get("key_names") or []
        try:
            names, _p = ask(publish.names_prompt(job, segs), self.settings.get(), parse=publish.parse_names)
        except ProviderError as e:
            raise ValueError(str(e))
        return self.set_key_names(jid, names)

    def set_key_names(self, jid: int, names: list[str]) -> list[str]:
        job = self.db.job(jid)
        if not job:
            raise KeyError("job not found")
        names = publish.clean_names(names)
        self.db.merge_job_options(jid, key_names=names)
        self._emit_job(jid)
        self.hub.publish({"type": "clips", "job_id": jid})
        return names

    def write_posts(self, jid: int, clip_ids: list[int] | None = None, only_missing: bool = False) -> int:
        """Ask the AI for post texts for clips of a project. Returns how many got texts."""
        job = self.db.job(jid)
        if not job:
            raise KeyError("job not found")
        clips = [c for c in self.db.clips(jid) if c["status"] in ("ready", "approved")
                 and (clip_ids is None or c["id"] in clip_ids) and not (only_missing and c.get("post"))]
        if not clips:
            return 0
        camp = self.db.campaign(job["campaign_id"]) if job.get("campaign_id") else None
        lang = None
        if job.get("workdir") and (Path(job["workdir"]) / "meta.json").exists():
            lang = json.loads((Path(job["workdir"]) / "meta.json").read_text(encoding="utf-8")).get("language")
        rules = (camp or {}).get("rules") or {}
        names = (job.get("options") or {}).get("key_names")
        if names is None:
            try:
                names = self.key_names(jid)
            except ValueError:
                names = []
        prompt = publish.post_prompt([self.with_text(c, job) for c in clips], self._segs(job), rules, lang, names)
        ids = [c["id"] for c in clips]
        try:
            posts, _provider = ask(prompt, self.settings.get(), parse=lambda raw: publish.parse_posts(raw, ids))
        except ProviderError as e:
            raise ValueError(str(e))
        old = {c["id"]: c.get("post") or {} for c in clips}
        for cid, post in posts.items():
            keep = {k: old[cid][k] for k in publish.USER_KEYS if k in old[cid]}
            self.db.update_clip(cid, post={**post, **keep})
        self.hub.publish({"type": "clips", "job_id": jid})
        return len(posts)

    def _rules_lang(self, job: dict) -> tuple[dict, str | None]:
        camp = self.db.campaign(job["campaign_id"]) if job.get("campaign_id") else None
        lang = None
        if job.get("workdir") and (Path(job["workdir"]) / "meta.json").exists():
            lang = json.loads((Path(job["workdir"]) / "meta.json").read_text(encoding="utf-8")).get("language")
        return (camp or {}).get("rules") or {}, lang

    def suggest_titles(self, cid: int) -> list[str]:
        """Three hook title ideas for a clip (not saved: the editor shows them to pick)."""
        c = self.db.clip(cid)
        if not c:
            raise KeyError("clip not found")
        job = self.db.job(c["job_id"]) or {}
        rules, lang = self._rules_lang(job)
        try:
            titles, _p = ask(publish.titles_prompt(self.with_text(c, job), self._segs(job), rules, lang), self.settings.get(),
                             parse=publish.parse_titles)
        except ProviderError as e:
            raise ValueError(str(e))
        return titles

    def clean_captions(self, cid: int, lines: list[dict] | None = None) -> list[dict]:
        """Fix transcription mistakes in a clip's caption lines (not saved: the editor
        applies them like any edit, so Undo works)."""
        c = self.db.clip(cid)
        if not c:
            raise KeyError("clip not found")
        job = self.db.job(c["job_id"]) or {}
        lines = [{"s": float(x["s"]), "e": float(x["e"]), "text": str(x.get("text", ""))}
                 for x in (lines if lines is not None else self.clip_look(cid)["captions"])]
        if not lines:
            raise ValueError("this clip has no captions")
        rules, _lang = self._rules_lang(job)
        try:
            out, _p = ask(publish.clean_prompt(lines, rules), self.settings.get(),
                          parse=lambda raw: publish.parse_clean(raw, lines))
        except ProviderError as e:
            raise ValueError(str(e))
        return out

    def export(self, job_ids: list[int], folder_name: str, write_posts: bool = True,
               clip_ids: list[int] | None = None) -> dict:
        """Copy approved clips of these projects (or exactly `clip_ids`) with their post texts
        into the export folder. Clips edited since their last render are rebuilt first."""
        s = self.settings.get()
        root = Path(s.get("export_dir") or (Path(s["work_dir"]) / "exports"))
        dest = root / engine.slug(folder_name, 60)
        picked, failed_posts = [], 0
        def wanted(c: dict) -> bool:
            if clip_ids is not None:
                return c["id"] in clip_ids and c["status"] in ("ready", "approved")
            return c["status"] == "approved"

        rendered = 0
        for jid in job_ids:
            job = self.db.job(jid)
            if not job:
                continue
            ids = [c["id"] for c in self.db.clips(jid) if wanted(c)]
            rendered += self.render_changed(ids)
            if write_posts and ids:
                try:
                    self.write_posts(jid, ids, only_missing=True)
                except ValueError:
                    failed_posts += 1
            picked += [(c, job) for c in self.db.clips(jid) if wanted(c)]
        x_files = {}
        for c, job in picked:
            if self.x_wanted(job):
                try:
                    x_files[c["id"]] = self.x_version(c["id"])
                except Exception:
                    problems.note_exception("x version")
        plats = {}
        for c, job in picked:
            camp = self.db.campaign(job["campaign_id"]) if job.get("campaign_id") else None
            plats[c["id"]] = publish.clip_platforms(c, (camp or {}).get("rules") or {})
        files = publish.export_clips(picked, dest, x_files, plats)
        now = time.time()
        for c, job in picked:
            self.db.update_clip(c["id"], exported_at=now)
        for jid in {job["id"] for _c, job in picked}:
            self.db.merge_job_options(jid, exported_at=now)
            self.hub.publish({"type": "clips", "job_id": jid})
        return {"folder": str(dest), "count": len(files), "posts_failed": failed_posts, "rendered": rendered}

    def add(self, sources: list[str], options: dict, campaign_id: int | None = None) -> list[int]:
        ids = []
        for src in sources:
            src = src.strip()
            if not src:
                continue
            jid = self.db.add_job(src, options, campaign_id)
            ids.append(jid)
            self._emit_job(jid)
            self._submit(jid)
        return ids

    def is_running(self, jid: int) -> bool:
        """True while a worker holds the job (also during "pick more", when its status can be done)."""
        with self._lock:
            return jid in self._running

    def cancel(self, jid: int) -> None:
        job = self.db.job(jid)
        if not job:
            return
        with self._lock:
            running = jid in self._running
            if running:
                self._cancel.add(jid)
        if running:
            # the worker stops at its next check (within a second) and marks it cancelled
            self._set(jid, message="cancelling…")
        elif job["status"] == "queued" or job["status"] in ACTIVE:
            # waiting in line, or left "in progress" with nothing working on it: cancel right away
            self._set(jid, status="cancelled", message="cancelled")

    def retry(self, jid: int) -> None:
        job = self.db.job(jid)
        if not job or job["status"] in ACTIVE or jid in self._running:
            return
        with self._lock:
            self._cancel.discard(jid)
        self.db.update_job(jid, status="queued", progress=0, error=None, message="queued")
        self._emit_job(jid)
        self._submit(jid)

    def shutdown(self) -> None:
        self._stop.set()
        with self._lock:
            self._cancel.update(self._running)
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.render_pool.shutdown(wait=False, cancel_futures=True)

    # ------------------------------------------------------------- review screen
    def edit_clip(self, cid: int, start: float | None = None, end: float | None = None,
                  title: str | None = None, style: dict | None = None, captions: list | None = None,
                  reset_style: bool = False, reset_captions: bool = False,
                  layout: dict | None = None, overlays: list | None = None, render: bool = False,
                  edit: dict | None = None) -> dict:
        """Change a clip's range, hook title, style or caption text, or an edit's moments.

        The editor previews changes live, so by default the clip is only marked as changed
        (needs_render) and the video file is rebuilt on export. `render=True` rebuilds now.
        New moments for an edit reset its range to the whole edit, and its caption edits and
        zoom punches (they were timed for the old moments)."""
        c = self.db.clip(cid)
        if not c:
            raise KeyError("clip not found")
        if render and c["status"] == "rendering":
            raise ValueError("clip is still rendering")
        job = self.db.job(c["job_id"])
        dur = (job or {}).get("duration") or 1e9
        if edit is not None:
            if not c.get("edit"):
                raise ValueError("this clip is not an edit")
            new = edits.clean({**c["edit"], **edit}, self.sources(job or {})[2])
            if new["parts"] != c["edit"]["parts"] or new["kind"] != c["edit"]["kind"]:
                c = {**c, "edit": new}
                start, end = 0.0, edits.total(new["parts"])
                lay = dict(c.get("layout") or {})
                lay.pop("punches", None)
                lay.pop("shots", None)
                self.db.update_clip(cid, edit=new, captions=None, layout=lay or None, needs_render=1)
                reset_captions, captions = False, None
                if layout is not None:
                    layout = {k: v for k, v in layout.items() if k not in ("punches", "shots")}
        if c.get("edit"):
            dur = edits.total(c["edit"]["parts"])
        new_start = max(0.0, float(start if start is not None else c["start"]))
        new_end = min(float(dur), float(end if end is not None else c["end"]))
        if new_end - new_start < 1:
            raise ValueError("a clip must be at least 1 second long")
        fields: dict = {"start": round(new_start, 2), "end": round(new_end, 2)}
        if title is not None:
            fields["title"] = title.strip()
        if reset_style:
            fields["style"] = None
        elif style is not None:
            fields["style"] = styles.clean_style(style)
        if reset_captions:
            fields["captions"] = None
        elif captions is not None:
            fields["captions"] = [{"s": round(float(x["s"]), 2), "e": round(float(x["e"]), 2),
                                   "text": str(x.get("text", "")).strip()[:300]}
                                  for x in captions if float(x["e"]) > float(x["s"])]
        if layout is not None:
            lay = engine.clean_layout(layout)
            if lay and lay["mode"] == "split" and lay.get("cam") and job:
                # remember this streamer's webcam for their next videos
                self.db.save_layout(self.layout_keys(job)[0], lay["cam"], lay.get("split", 0.4))
            fields["layout"] = lay
        if overlays is not None:
            clean = []
            for o in overlays[:12]:
                if not o.get("file") or not (self.assets / Path(o["file"]).name).exists():
                    continue
                clean.append({"file": Path(o["file"]).name,
                              "x": max(0.0, min(1.0, float(o.get("x", 0.5)))),
                              "y": max(0.0, min(1.0, float(o.get("y", 0.5)))),
                              "w": max(0.03, min(1.0, float(o.get("w", 0.3)))),
                              "opacity": max(0.1, min(1.0, float(o.get("opacity", 1)))),
                              "s": None if o.get("s") in (None, "") else max(0.0, float(o["s"])),
                              "e": None if o.get("e") in (None, "") else max(0.0, float(o["e"]))})
            fields["overlays"] = clean
        if not render:
            self.db.update_clip(cid, needs_render=1, **fields)
            self.hub.publish({"type": "clips", "job_id": c["job_id"]})
            return self.db.clip(cid) or {}
        self.db.update_clip(cid, status="rendering", **fields)
        self.hub.publish({"type": "clips", "job_id": c["job_id"]})
        self.render_pool.submit(self._rerender_safe, cid)
        return self.db.clip(cid) or {}

    # ------------------------------------------------------------- layout + overlays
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
        src = next(workdir.glob("source.*"), None) if workdir else None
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
        if c.get("edit"):
            fields["pad"] = 0.0
        return replace(base, **fields)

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
        src = next(Path(job["workdir"]).glob("source.*"), None) if job.get("workdir") else None
        return reframe.probe_size(src) if src else None

    def apply_layout_everywhere(self, cid: int) -> int:
        """Make this clip's layout (mode, background, seam, split) the campaign default and
        reset every clip of the campaign (or project) to it. Returns how many clips changed."""
        c = self.db.clip(cid)
        if not c:
            raise KeyError("clip not found")
        job = self.db.job(c["job_id"]) or {}
        look = self.clip_look(cid)["layout"]
        default = engine.clean_layout(look, per_clip=False)
        if job.get("campaign_id"):
            camp = self.db.campaign(job["campaign_id"])
            rules = normalize_rules(camp["rules"] if camp else {})
            rules["layout"] = default
            self.db.update_campaign(job["campaign_id"], rules=rules)
            ids = self.db.campaign_clip_ids(job["campaign_id"])
            for x in ids:
                self.db.update_clip(x, layout=None)
        else:
            ids = [x["id"] for x in self.db.clips(c["job_id"])]
            for x in ids:
                self.db.update_clip(x, layout=default)
        n = 0
        for x in ids:
            clip = self.db.clip(x)
            if clip and clip["status"] in ("ready", "approved", "rejected", "failed"):
                self.db.update_clip(x, needs_render=1)
                n += 1
        for jid in {self.db.clip(x)["job_id"] for x in ids if self.db.clip(x)}:
            self.hub.publish({"type": "clips", "job_id": jid})
        if job.get("campaign_id"):
            self.hub.publish({"type": "campaign", "campaign_id": job["campaign_id"]})
        return n

    def clip_look(self, cid: int) -> dict:
        """What the editor needs: resolved style, the clip's own part of it, and caption lines."""
        c = self.db.clip(cid)
        if not c:
            raise KeyError("clip not found")
        job = self.db.job(c["job_id"]) or {}
        style = self.style_for(c, job)
        segs = self._segs(job)
        if c.get("edit"):
            own = segs
            _s, segs_of, _d = self.sources(job)
            segs = edits.remap_segs(lambda j: own if j in (None, job.get("id")) else segs_of(j),
                                    c["edit"]["parts"])  # the same words the edit's video says
        opts, render, _ = self._options(job) if job else ({}, engine.RenderOptions(), "")
        pad = self._pad(c, render)
        chunks = styles.effective_chunks(segs, c["start"] - pad, c["end"] + pad, style["words"], c.get("captions"))
        lay = c.get("layout") or {}
        saved = self.db.layout(*self.layout_keys(job)) if job else None
        layout = {"mode": lay.get("mode") or render.mode,
                  "cam": lay.get("cam") or (saved or {}).get("cam"),
                  "split": lay.get("split") or (saved or {}).get("split") or render.split or 0.4,
                  "frame": lay.get("frame"), "subject": lay.get("subject"),
                  "bg": lay.get("bg") or render.bg, "bg_color": lay.get("bg_color") or render.bg_color,
                  "seam": lay.get("seam") if lay.get("seam") is not None else render.seam,
                  "shots": lay.get("shots") or {}, "pip": {**{"shape": "rounded", "pos": "tr", "size": 0.38},
                                                         **(render.pip or {}), **(lay.get("pip") or {})},
                  "upscale": bool(lay.get("upscale") if lay.get("upscale") is not None else render.upscale),
                  "punches": lay.get("punches")}
        # spoken words around the clip, so the editor can show the clean-up cuts live
        words = [{"w": w["w"], "s": w["s"], "e": w["e"]} for seg in segs for w in seg.get("words", [])
                 if w["e"] > c["start"] - pad - 60 and w["s"] < c["end"] + pad + 60]
        return {"style": style, "own_style": c.get("style") or {}, "edited": bool(c.get("captions")), "words": words,
                "cards": edits.cards(c["edit"]) if c.get("edit") else [],
                "music_file": motion.pick_music(style.get("music", ""), self.music, cid),
                "layout": layout, "overlays": c.get("overlays") or [], "channel": job.get("channel"),
                "source_height": (self.framing_size(job) or (0, 0))[1],
                "captions": chunks, "campaign_id": job.get("campaign_id"), "pad": pad,
                "mode": render.mode, "show_captions": render.captions, "show_title": render.title,
                "logo": ({"pos": render.logo_pos, "scale": render.logo_scale, "opacity": render.logo_opacity,
                          "x": render.logo_x, "y": render.logo_y}
                         if render.logo else None),
                "watermark": ({"text": render.watermark, "opacity": render.watermark_opacity,
                               "size": render.watermark_size, "pos": render.watermark_pos}
                              if render.watermark else None)}

    def apply_style_everywhere(self, cid: int) -> int:
        """Make this clip's style the campaign's (or, with no campaign, the project's).
        Every clip there is marked to be rebuilt on export. Returns how many clips changed."""
        c = self.db.clip(cid)
        if not c:
            raise KeyError("clip not found")
        job = self.db.job(c["job_id"]) or {}
        style = self.style_for(c, job)
        if job.get("campaign_id"):
            camp = self.db.campaign(job["campaign_id"])
            rules = normalize_rules(camp["rules"] if camp else {})
            rules["style"] = style
            self.db.update_campaign(job["campaign_id"], rules=rules)
            ids = self.db.campaign_clip_ids(job["campaign_id"])
            for x in ids:
                self.db.update_clip(x, style=None)  # inherit the campaign style
        else:
            ids = [x["id"] for x in self.db.clips(c["job_id"])]
            for x in ids:
                self.db.update_clip(x, style=style)
        n = 0
        for x in ids:
            clip = self.db.clip(x)
            if clip and clip["status"] in ("ready", "approved", "rejected", "failed", "rendering"):
                self.db.update_clip(x, needs_render=1)
                n += 1
        for jid in {self.db.clip(x)["job_id"] for x in ids if self.db.clip(x)}:
            self.hub.publish({"type": "clips", "job_id": jid})
        if job.get("campaign_id"):
            self.hub.publish({"type": "campaign", "campaign_id": job["campaign_id"]})
        return n

    def make_edit(self, jid: int, parts: list[dict], kind: str = "compilation", title: str = "") -> dict:
        """A new edit of a project from moments you chose (rendered in the background)."""
        job = self.db.job(jid)
        if not job or not job.get("workdir"):
            raise KeyError("job has no video yet")
        _src, _segs, dur = self.sources(job)
        edit = edits.clean({"kind": kind, "parts": parts}, dur)
        for p in edit["parts"]:
            if p.get("job") == jid:
                p.pop("job")  # the edit's own project
        total = edits.total(edit["parts"])
        if total < edits.MIN_TOTAL_S - 0.05:
            raise ValueError(f"this edit is only {total:.0f} s, it needs at least {edits.MIN_TOTAL_S:g} s")
        cid = self.db.add_clip(jid, 0.0, round(total, 2), title.strip(), "made by you", by_ai=False, edit=edit)
        self.db.update_clip(cid, status="rendering")
        self.hub.publish({"type": "clips", "job_id": jid})
        self.render_pool.submit(self._rerender_safe, cid)
        return self.db.clip(cid) or {}

    # ------------------------------------------------------------- edits across videos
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
        from .ai import draft as drafting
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

    def add_clip(self, jid: int, start: float, end: float, title: str = "") -> dict:
        job = self.db.job(jid)
        if not job or not job.get("workdir"):
            raise KeyError("job has no video yet")
        start = max(0.0, float(start))
        end = min(float(job.get("duration") or end), float(end))
        if end - start < 1:
            raise ValueError("a clip must be at least 1 second long")
        cid = self.db.add_clip(jid, round(start, 2), round(end, 2), title.strip(), "added by you", by_ai=False)
        self.db.update_clip(cid, status="rendering")
        self.hub.publish({"type": "clips", "job_id": jid})
        self.render_pool.submit(self._rerender_safe, cid)
        return self.db.clip(cid) or {}

    def set_clip_review(self, cid: int, status: str) -> None:
        c = self.db.clip(cid)
        if not c:
            raise KeyError("clip not found")
        if c["status"] not in ("ready", "approved", "rejected"):
            raise ValueError(f"clip is {c['status']}")
        self.db.update_clip(cid, status=status)
        self.hub.publish({"type": "clips", "job_id": c["job_id"]})

    def pick_more(self, jid: int, count: int = 3) -> None:
        job = self.db.job(jid)
        if not job or not job.get("workdir") or not (Path(job["workdir"]) / "transcript.json").exists():
            raise ValueError("job has no transcript yet")
        with self._lock:  # check and claim together, so a double click can't start it twice
            if job["status"] in ACTIVE or jid in self._running:
                raise ValueError("job is busy")
            self._running.add(jid)
            self._cancel.discard(jid)
        self.pool.submit(self._pick_more_safe, jid, max(1, min(int(count), 10)))

    def _options(self, job: dict) -> tuple[dict, engine.RenderOptions, str]:
        """App settings < campaign rules < options set on the job at upload.

        Read fresh every time, so moving a project into a campaign or editing the campaign
        applies to the next pick / re-render."""
        s = self.settings.get()
        job_opts = job.get("options") or {}
        opts = {**s, **job_opts}
        render = {**s["render"], **(job_opts.get("render") or {})}
        campaign = self.db.campaign(job["campaign_id"]) if job.get("campaign_id") else None
        opts, render, guidance = apply_campaign(opts, render, campaign, set(job_opts))
        for k, v in (job_opts.get("render") or {}).items():
            render[k] = v  # explicit upload choices (crop mode...) still win
        return opts, engine.RenderOptions.from_dict(render), guidance

    def _context(self, jid: int):
        job = self.db.job(jid)
        assert job and job.get("workdir")
        workdir = Path(job["workdir"])
        src = next(workdir.glob("source.*"))
        segs = json.loads((workdir / "transcript.json").read_text(encoding="utf-8"))
        opts, render_opts, guidance = self._options(job)
        return job, workdir, src, segs, opts, render_opts, guidance

    def style_for(self, clip: dict, job: dict | None = None) -> dict:
        """Caption style of a clip: classic < settings < campaign < the clip's own."""
        job = job or self.db.job(clip["job_id"]) or {}
        r = self.settings.get()["render"]
        app_layer = {"size": r.get("font_size"), "words": r.get("words"),
                     **({"highlight_mode": "none"} if r.get("highlight") is False else {})}
        camp = self.db.campaign(job["campaign_id"]) if job.get("campaign_id") else None
        camp_layer = normalize_rules(camp["rules"]).get("style") if camp else None
        implied = style_defaults(camp["rules"]) if camp else None
        return styles.resolve_style(app_layer, implied, camp_layer, clip.get("style"))

    EDIT_KEYS = ("start", "end", "title", "style", "captions", "layout", "overlays")

    def _clip_lock(self, cid: int) -> threading.RLock:
        with self._lock:
            return self._clip_locks.setdefault(cid, threading.RLock())

    def _render_one(self, cid: int, cancel=lambda: False, status: str = "ready") -> None:
        # export, the publisher and the editor can ask for the same clip at once: they would
        # write the same output and temp files
        with self._clip_lock(cid):
            self._render_one_locked(cid, cancel, status)

    def _render_one_locked(self, cid: int, cancel, status: str) -> None:
        c = self.db.clip(cid)
        assert c is not None
        job, workdir, src, segs, _opts, render_opts, _g = self._context(c["job_id"])
        if c.get("edit"):
            _f, src, segs, _t = self.media(c, job, cancel)
        name = f"{c['idx']:02d}_{engine.slug(c['title'] or 'clip')}.mp4"
        out = workdir / "clips" / name
        an = self.framing(c, cancel, job)
        style = self.style_for(c, job)
        engine.render_clip(src, segs, c["start"], c["end"], c["title"] or "", out,
                           self._clip_render_opts(c, render_opts, an), cancel,
                           style=style, captions=c.get("captions"), fonts=self.fonts,
                           analysis=an, upscaler=self.tools, **self._motion_args(c, style),
                           cards=edits.cards(c["edit"]) if c.get("edit") else None)
        old = c.get("path")
        if old and Path(old) != out:
            Path(old).unlink(missing_ok=True)
            Path(old).with_suffix(".jpg").unlink(missing_ok=True)
        out.with_suffix(".jpg").unlink(missing_ok=True)  # thumbnail is made again from the new file
        now = self.db.clip(cid) or c
        fresh = all(now.get(k) == c.get(k) for k in self.EDIT_KEYS)  # not edited while rendering
        self.db.update_clip(cid, status=status, path=str(out), error=None,
                            **({"needs_render": 0} if fresh else {}))

    def x_version(self, cid: int, cancel=lambda: False, force: bool = False) -> Path:
        """The video that goes to X: the vertical clip, or (campaign "Clips on X" = headline, or
        `force`) the 4:5 "headline post" version (engine.render_x_clip), made next to the clip in
        clips/x/ and made again whenever the clip was rendered again since."""
        self.render_changed([cid])
        c = self.db.clip(cid)
        if not c or not c.get("path") or not Path(c["path"]).exists():
            raise ValueError("the clip's video file is missing, open the clip and export it again")
        vertical = Path(c["path"])
        if not force and not self.x_headline(self.db.job(c["job_id"]) or {}):
            return vertical
        out = vertical.parent / "x" / vertical.name
        with self._x_lock:
            if out.exists() and out.stat().st_mtime >= vertical.stat().st_mtime:
                return out
            job = self.db.job(c["job_id"]) or {}
            if not job.get("workdir") or not next(Path(job["workdir"]).glob("source.*"), None):
                raise ValueError("the source video was already cleaned up, so the X version can't be made")
            job, _wd, src, segs, _opts, render_opts, _g = self._context(c["job_id"])
            if c.get("edit"):
                _f, src, segs, _t = self.media(c, job, cancel)
                render_opts = self._clip_render_opts(c, render_opts)
            an = self.framing(c, cancel, job)
            style = self.style_for(c, job)
            engine.render_x_clip(src, segs, c["start"], c["end"], c["title"] or "", out, render_opts, cancel,
                                 style=style, captions=c.get("captions"), fonts=self.fonts, analysis=an)
        return out

    def x_headline(self, job: dict) -> bool:
        """True when the project's campaign sends the 4:5 headline version to X (off by default:
        X gets the same vertical clip)."""
        camp = self.db.campaign(job["campaign_id"]) if job.get("campaign_id") else None
        return normalize_rules((camp or {}).get("rules")).get("x_style") == "headline"

    def x_wanted(self, job: dict) -> bool:
        """True when export should add the X headline version: the campaign uses it and its
        clips go to X (X is one of its platforms, or it posts to an X account by default)."""
        if not self.x_headline(job):
            return False
        camp = self.db.campaign(job["campaign_id"]) if job.get("campaign_id") else None
        rules = normalize_rules((camp or {}).get("rules"))
        ids = set((camp or {}).get("posting", {}).get("account_ids") or [])
        return ("x" in rules["platforms"]
                or any(a["platform"] == "x" and a["id"] in ids for a in self.db.accounts()))

    def thumbnail(self, cid: int) -> Path:
        """A small JPEG frame of the clip for the grid, made once next to the clip file."""
        c = self.db.clip(cid)
        if not c or not c.get("path") or not Path(c["path"]).exists():
            raise KeyError("clip file not found")
        video = Path(c["path"])
        thumb = video.with_suffix(".jpg")
        if not thumb.exists() or thumb.stat().st_mtime < video.stat().st_mtime:
            engine.thumbnail(video, thumb)
        return thumb

    # ------------------------------------------------------------- motion & sound
    def auto_punches(self, cid: int, mode: str, start: float | None = None, end: float | None = None) -> list[float]:
        """Zoom punch times picked from the clip's loud moments (cached per range and strength)."""
        c = self.db.clip(cid)
        if not c:
            raise KeyError("clip not found")
        if mode not in motion.ZOOM:
            return []
        job = self.db.job(c["job_id"]) or {}
        workdir, src, _s, _d = self.media(c, job, segs=False)
        _o, render, _g = self._options(job)
        pad = self._pad(c, render)
        s = max(0.0, float(c["start"] if start is None else start) - pad)
        e = float(c["end"] if end is None else end) + pad
        cache = workdir / "motion" / f"{s:.2f}_{e:.2f}_{mode}.json"
        if cache.exists():
            return json.loads(cache.read_text(encoding="utf-8"))
        _w, _v, segs, _d = self.media(c, job)
        words = [w for seg in segs for w in seg.get("words", []) if w["e"] > s and w["s"] < e]
        pts = motion.auto_punches(motion.loudness(src, s, e), s, e, words, mode)
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(pts), encoding="utf-8")
        return pts

    def _motion_args(self, c: dict, style: dict) -> dict:
        """Zoom punch times (the clip's own, else automatic) and music file for render_clip."""
        punches = None
        if style.get("motion", "off") in motion.ZOOM:
            punches = (c.get("layout") or {}).get("punches")
            if punches is None and c.get("id"):
                try:
                    punches = self.auto_punches(c["id"], style["motion"], c["start"], c["end"])
                except Exception:
                    problems.note_exception("zoom punches")
        song = motion.pick_music(style.get("music", ""), self.music, c.get("id") or 0)
        return {"punches": punches, "music": (self.music / song) if song else None}

    def music_list(self) -> dict:
        self.music.mkdir(parents=True, exist_ok=True)
        return {"folder": str(self.music), "files": motion.music_files(self.music)}

    def add_music(self, path: str) -> dict:
        src = Path(path.strip('"'))
        if not src.is_file() or src.suffix.lower() not in motion.MUSIC_TYPES:
            raise ValueError("pick an MP3, WAV, M4A, AAC, OGG or FLAC file")
        self.music.mkdir(parents=True, exist_ok=True)
        dest = self.music / src.name
        if not dest.exists():
            shutil.copy2(src, dest)
        return {"file": dest.name}

    def music_file(self, name: str) -> Path:
        p = self.music / Path(name).name
        if not p.is_file() or p.suffix.lower() not in motion.MUSIC_TYPES:
            raise KeyError("music not found")
        return p

    def sfx_file(self, name: str) -> Path:
        return motion.sfx_file(self.sfx, name)

    def upscale_preview(self, cid: int, t: float, win: list[float]) -> dict:
        """Before / after AI upscale of one moment of the clip (the part the layout shows)."""
        c = self.db.clip(cid)
        if not c:
            raise KeyError("clip not found")
        job = self.db.job(c["job_id"]) or {}
        _f, src, _s, _d = self.media(c, job, segs=False)
        if self.tools is None:
            raise ValueError("no tools folder")
        try:
            engine.upscale_frame(src, t, win, self.tools, Path(job["workdir"]) / "upscale_preview" / str(cid))
        except RuntimeError as e:
            raise ValueError(str(e))
        return {"before": "before.png", "after": "after.png", "v": int(time.time())}

    def upscale_preview_file(self, cid: int, name: str) -> Path:
        c = self.db.clip(cid)
        job = self.db.job(c["job_id"]) if c else None
        if not job or name not in ("before.png", "after.png"):
            raise KeyError("not found")
        p = Path(job["workdir"]) / "upscale_preview" / str(cid) / name
        if not p.exists():
            raise KeyError("not found")
        return p

    def render_changed(self, clip_ids: list[int]) -> int:
        """Rebuild the video of clips edited since their last render (before export).
        Keeps their review status. Returns how many were rebuilt."""
        n = 0
        for cid in clip_ids:
            c = self.db.clip(cid)
            if not c or not c.get("needs_render") or c["status"] in ("rendering", "pending"):
                continue
            job = self.db.job(c["job_id"]) or {}
            if not job.get("workdir") or not next(Path(job["workdir"]).glob("source.*"), None):
                continue  # source already cleaned up: export the last render
            try:
                with self._clip_lock(cid):
                    c = self.db.clip(cid)
                    if not c or not c.get("needs_render"):
                        continue  # rendered meanwhile (editor, publisher)
                    self._render_one(cid, status=c["status"] if c["status"] in ("approved", "rejected") else "ready")
                n += 1
            except Exception as e:
                problems.note_exception("export", clip_id=cid)
                self.db.update_clip(cid, error=str(e)[:500])
        return n

    def _rerender_safe(self, cid: int) -> None:
        c = self.db.clip(cid)
        if not c:
            return
        try:
            self._render_one(cid)
        except Exception as e:
            problems.note_trace(clip_id=cid)
            self.db.update_clip(cid, status="failed", error=str(e)[:500])
        self.hub.publish({"type": "clips", "job_id": c["job_id"]})

    def _pick(self, jid: int, job: dict, workdir: Path, src: Path | None, segs: list, duration: float,
              opts: dict, guidance: str, n: int, avoid: list, cancel, edits_n=None) -> tuple[list[dict], str]:
        """Pick clips with the smart picker (falls back to the classic single prompt)."""
        log = lambda m: self._set(jid, message=m)  # noqa: E731
        min_len, max_len = int(opts["min_len"]), int(opts["max_len"])
        meter = usage.Meter()
        opts = {**opts, usage.METER_KEY: meter}
        try:
            return self._pick_with(jid, job, workdir, src, segs, duration, opts, guidance, n, avoid, cancel,
                                   log, min_len, max_len, edits_n)
        finally:
            self._save_usage(jid, meter, log)

    def _save_usage(self, jid: int, meter: "usage.Meter", log) -> None:
        """Keep what picking cost on the job (added up over "pick more") and say it."""
        now = meter.as_dict()
        if not now["calls"]:
            return

        def add_usage(o: dict) -> dict:
            total = usage.Meter(o.get("ai_usage"))
            total.calls += now["calls"]; total.input += now["input"]; total.cache_write += now["cache_write"]
            total.cache_read += now["cache_read"]; total.output += now["output"]; total.cost += now["cost"]
            for m, k in now["models"].items():
                total.models[m] = total.models.get(m, 0) + k
            return {"ai_usage": total.as_dict(), "ai_usage_last": now}
        self.db.merge_job_options(jid, add_usage)
        log(f"AI picking used {usage.short(now)}")

    def _pick_with(self, jid, job, workdir, src, segs, duration, opts, guidance, n, avoid, cancel,
                   log, min_len, max_len, edits_n=None) -> tuple[list[dict], str]:
        if opts.get("picker", "smart") != "classic":
            try:
                sig = picker.Signals(signals.collect(workdir, src, job.get("source") or "", duration, log, cancel),
                                     duration, picker.all_words(segs))
                taste = learn.prompt_block(learn.summarize(
                    self.db.feedback_clips(job.get("campaign_id"), exclude_job=jid)))
                picks, provider, report = picker.pick(segs, duration, opts, n, min_len, max_len, avoid, guidance,
                                                      sig, taste, log, cancel, edits=edits_n)
                report["usage"] = opts[usage.METER_KEY].as_dict()
                (workdir / "pick_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1),
                                                          encoding="utf-8")
                if picks or cancel():
                    return picks, provider
            except engine.Cancelled:
                raise
            except Exception as e:
                problems.note_exception("picking", job_id=jid)
                log(f"smart picking failed ({str(e)[:120]}), trying the classic picker")
        prompt = build_prompt(engine.transcript_lines(segs), engine.fmt_ts(duration), n, min_len, max_len,
                              avoid=avoid, guidance=guidance)
        try:
            return pick_clips(prompt, opts, log=log)
        except ProviderError as e:
            raise RuntimeError(str(e))

    def _warm_previews(self, jid: int, workdir: Path, src: Path | None, duration: float | None) -> None:
        """Make the editor's light preview copies in the background, so opening a clip is instant."""
        if not src or os.environ.get("CLIPSTUDIO_NO_WARM"):
            return
        spans = [(c["start"], c["end"]) for c in self.db.clips(jid)
                 if c["status"] in ("ready", "approved") and not c.get("edit")]

        def run():
            for s, e in spans:
                try:
                    preview.make(workdir, src, s, e, duration)
                except Exception:
                    pass
        threading.Thread(target=run, daemon=True, name=f"previews-{jid}").start()

    def _pick_more_safe(self, jid: int, count: int) -> None:
        cancel = lambda: self._cancelled(jid)  # noqa: E731
        try:
            job, workdir, src, segs, opts, _, guidance = self._context(jid)
            existing = self.db.clips(jid)
            avoid = [(c["start"], c["end"]) for c in existing if not c.get("edit")]
            self._set(jid, status="picking", progress=0, message=f"asking the AI for {count} more moments")
            dur = job["duration"] or 1e9
            picks, provider = self._pick(jid, job, workdir, src, segs, dur, opts, guidance, count, avoid, cancel)
            if cancel():
                raise engine.Cancelled()
            picks = [p for p in picks if p["start"] < dur and not any(
                min(p["end"], e) - max(p["start"], s) > 0.5 * (p["end"] - p["start"]) for s, e in avoid)]
            if not picks:
                raise RuntimeError("the AI found no new moments that don't overlap existing clips")
            ids = [self.db.add_clip(jid, p["start"], min(p["end"], dur), p["title"], p.get("why", ""), p.get("score"),
                                    p.get("scorecard"))
                   for p in picks]
            for n, cid in enumerate(ids, 1):
                if cancel():
                    raise engine.Cancelled()
                self._set(jid, status="rendering", progress=(n - 1) / len(ids),
                          message=f"rendering new clip {n} of {len(ids)}")
                self.db.update_clip(cid, status="rendering")
                try:
                    self._render_one(cid, cancel)
                except engine.Cancelled:
                    self.db.update_clip(cid, status="pending")
                    raise
                except Exception as e:
                    self.db.update_clip(cid, status="failed", error=str(e)[:500])
                self.hub.publish({"type": "clips", "job_id": jid})
            self._set(jid, status="done", progress=1, provider=provider,
                      message=f"{len(ids)} more clips added")
        except engine.Cancelled:
            self._set(jid, status="done", message="pick more cancelled")
        except Exception as e:
            problems.note_exception("pick more", job_id=jid)
            # the original clips are still fine, so keep the job usable and show why
            self._set(jid, status="done", message=f"pick more failed: {str(e)[:300]}")
        finally:
            with self._lock:
                self._running.discard(jid)
                self._cancel.discard(jid)

    # ------------------------------------------------------------- internals
    def _submit(self, jid: int) -> None:
        self.pool.submit(self._run_safe, jid)

    def _cancelled(self, jid: int) -> bool:
        with self._lock:
            return jid in self._cancel

    def _emit_job(self, jid: int) -> None:
        job = self.db.job(jid)
        if job:
            self.hub.publish({"type": "job", "job": job})

    def _set(self, jid: int, **fields) -> None:
        self.db.update_job(jid, **fields)
        self._emit_job(jid)

    def _progress(self, jid: int, status: str):
        def cb(frac: float, msg: str) -> None:
            now = time.time()
            if now - self._last_emit.get(jid, 0) < 0.5 and frac < 1:
                return
            self._last_emit[jid] = now
            self._set(jid, status=status, progress=round(frac, 3), message=msg)
        return cb

    def _run_safe(self, jid: int) -> None:
        job = self.db.job(jid)
        if not job or job["status"] != "queued":
            return
        with self._lock:
            if jid in self._running:
                return
            self._running.add(jid)
        try:
            if (self.db.job(jid) or {}).get("status") != "queued":
                return  # cancelled while it was being picked up
            self._run(jid)
        except engine.Cancelled:
            self._set(jid, status="cancelled", message="cancelled")
        except Exception as e:  # keep the worker alive, show the error in the UI
            problems.note_trace(job_id=jid)
            self._set(jid, status="failed", error=str(e)[:2000], message="failed")
        finally:
            with self._lock:
                self._running.discard(jid)
                self._cancel.discard(jid)

    def _run(self, jid: int) -> None:
        s = self.settings.get()
        job = self.db.job(jid)
        assert job is not None
        opts, _render_opts, guidance = self._options(job)
        cancel = lambda: self._cancelled(jid)  # noqa: E731
        work_root = Path(s["work_dir"])
        work_root.mkdir(parents=True, exist_ok=True)

        # 1. source video ------------------------------------------------
        workdir = Path(job["workdir"]) if job.get("workdir") else None
        src = next(workdir.glob("source.*"), None) if workdir and workdir.exists() else None
        if src is None:
            source = job["source"]
            local = Path(source.strip('"'))
            if local.exists():
                video, title = local, local.stem
            else:
                self._set(jid, status="downloading", progress=0, message="starting download")
                info: dict = {}
                video = engine.download(source, work_root / "_downloads" / f"job_{jid}",
                                        self._progress(jid, "downloading"), cancel, info=info,
                                        max_height=int(s.get("max_height") or 2160))
                title = video.stem
                if info.get("channel"):
                    self.db.update_job(jid, channel=info["channel"])
            workdir = work_root / f"{jid:04d}_{engine.slug(title)}"
            workdir.mkdir(parents=True, exist_ok=True)
            src = workdir / ("source" + video.suffix.lower())
            if local.exists():
                shutil.copy2(video, src)
            else:
                shutil.move(str(video), src)
                shutil.rmtree(video.parent, ignore_errors=True)
            self._set(jid, title=title, workdir=str(workdir))

        # 2. transcript (GPU: one job at a time) -------------------------
        tr_path = workdir / "transcript.json"
        meta_path = workdir / "meta.json"
        if tr_path.exists() and meta_path.exists():
            segs = json.loads(tr_path.read_text(encoding="utf-8"))
            duration = json.loads(meta_path.read_text(encoding="utf-8"))["duration"]
        else:
            self._set(jid, status="transcribing", progress=0, message="waiting for the GPU")
            # wait for the GPU in short steps so Cancel works while another job transcribes
            while not self.gpu_lock.acquire(timeout=0.5):
                if cancel():
                    raise engine.Cancelled()
            try:
                if cancel():
                    raise engine.Cancelled()
                segs, duration, lang, device = engine.transcribe(
                    src, opts["whisper_model"], opts.get("language"), opts["device"],
                    self._progress(jid, "transcribing"), cancel)
            finally:
                self.gpu_lock.release()
            tr_path.write_text(json.dumps(segs, ensure_ascii=False, indent=1), encoding="utf-8")
            meta_path.write_text(json.dumps({"duration": duration, "language": lang, "device": device}),
                                 encoding="utf-8")
        self._set(jid, duration=duration)
        if not segs:
            raise RuntimeError("no speech found in the video")

        # 3. AI picks ----------------------------------------------------
        picks_path = workdir / "picks.json"
        prompt = build_prompt(engine.transcript_lines(segs), engine.fmt_ts(duration),
                              int(opts["num_picks"]), int(opts["min_len"]), int(opts["max_len"]),
                              guidance=guidance)
        (workdir / "transcript_for_claude.txt").write_text(prompt, encoding="utf-8")  # manual backup
        picks = json.loads(picks_path.read_text(encoding="utf-8")) if picks_path.exists() else []
        if not picks:  # no saved picks (or an empty list from an older run): ask the AI
            if cancel():
                raise engine.Cancelled()
            self._set(jid, status="picking", progress=0, message="asking the AI for the best moments")
            want_edits = num_edits(opts)
            camp = self.db.campaign(job["campaign_id"]) if job.get("campaign_id") else None
            if want_edits == "auto" and camp and publish.edits_banned(camp["rules"], camp.get("rules_text") or ""):
                want_edits = 0  # the campaign bans compilations: "AI decides" means none
            picks, provider = self._pick(jid, job, workdir, src, segs, duration, opts, guidance,
                                         int(opts["num_picks"]), [], cancel, want_edits)
            if cancel():
                raise engine.Cancelled()
            picks = [p for p in picks if p["start"] < duration]
            for p in picks:
                p["end"] = min(p["end"], duration)
            if not picks:
                raise RuntimeError("the AI found no usable moments in this video")
            picks_path.write_text(json.dumps(picks, ensure_ascii=False, indent=1), encoding="utf-8")
            self._set(jid, provider=provider)

        # 4. render ------------------------------------------------------
        # A job that already has clips (resumed after a restart, "pick more", Retry) keeps them:
        # only clips that never finished are rendered, so approvals, edits and posts survive.
        existing = self.db.clips(jid)
        if not existing:
            self.db.replace_clips(jid, picks)
            existing = self.db.clips(jid)
        todo = [c for c in existing if c["status"] in UNFINISHED_CLIP]
        failures = 0
        for n, c in enumerate(todo, 1):
            if cancel():
                raise engine.Cancelled()
            kind = "edit" if c.get("edit") else "clip"
            self._set(jid, status="rendering", progress=(n - 1) / len(todo),
                      message=f"rendering {kind} {n} of {len(todo)}"
                              + (" (moments + transitions)" if c.get("edit") else " (faces, speakers, captions)"))
            self.db.update_clip(c["id"], status="rendering")
            try:
                self._render_one(c["id"], cancel)
            except engine.Cancelled:
                self.db.update_clip(c["id"], status="pending")
                raise
            except Exception as e:
                failures += 1
                problems.note_exception(f"{kind} render", clip_id=c["id"])
                self.db.update_clip(c["id"], status="failed", error=str(e)[:500])
            self.hub.publish({"type": "clips", "job_id": jid})
        if todo and failures == len(todo):
            raise RuntimeError("every clip failed to render")
        picks = [c for c in self.db.clips(jid)]
        failures = sum(1 for c in picks if c["status"] == "failed")
        n_ed = sum(1 for p in picks if p.get("edit"))
        msg = (f"{len(picks) - failures} clips ready" + (f" ({n_ed} edit{'' if n_ed == 1 else 's'})" if n_ed else "")
               + (f", {failures} failed" if failures else ""))
        self._set(jid, status="done", progress=1, message=msg)
        self._warm_previews(jid, workdir, src, job.get("duration") or duration)
