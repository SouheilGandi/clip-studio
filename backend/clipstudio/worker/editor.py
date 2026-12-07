"""Changes made in the clip editor: range, style, captions, layout, overlays, review status, new clips and edits."""
from __future__ import annotations

import json
from pathlib import Path

from .. import edits, engine, motion, styles
from ..campaigns import normalize_rules, style_defaults
from ..db import RENDERED_CLIP
from .. import problems


# layout keys timed on a clip's own video: an edit's new moments make them meaningless
EDIT_TIMED = ("punches", "shots", "cuts", "splits", "keep", "joins", "speeds", "volumes", "freezes")
# layout keys that belong to one clip only and survive "apply layout to all"
OWN_CUTS = ("cuts", "splits", "keep", "joins", "speeds", "volumes", "freezes", "mute", "texts", "broll")


class EditorMixin:
    """Part of JobQueue (see worker/__init__.py): uses its db, settings, hub and helpers."""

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
            new = edits.clean({**c["edit"], **edit}, self.sources(job or {})[2], default_tr=self.default_transition(job))
            same_moments = ([(p["s"], p["e"], p.get("job")) for p in new["parts"]]
                            == [(p["s"], p["e"], p.get("job")) for p in c["edit"]["parts"]])
            if same_moments and new["kind"] == c["edit"]["kind"] and new["parts"] != c["edit"]["parts"]:
                # only the transitions changed: keep the range (shortened if the edit is), captions and cuts
                total = edits.total(new["parts"])
                c = {**c, "edit": new}
                self.db.update_clip(cid, edit=new, needs_render=1)
                end = min(float(end if end is not None else c["end"]), total)
                start = min(float(start if start is not None else c["start"]), max(0.0, end - 1))
            elif new["parts"] != c["edit"]["parts"] or new["kind"] != c["edit"]["kind"]:
                c = {**c, "edit": new}
                start, end = 0.0, edits.total(new["parts"])
                lay = dict(c.get("layout") or {})
                for k in EDIT_TIMED:
                    lay.pop(k, None)
                self.db.update_clip(cid, edit=new, captions=None, layout=lay or None, needs_render=1)
                reset_captions, captions = False, None
                if layout is not None:
                    layout = {k: v for k, v in layout.items() if k not in EDIT_TIMED}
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

    def apply_layout_everywhere(self, cid: int) -> int:
        """Make this clip's layout (mode, background, seam, split) the campaign default and
        reset every clip of the campaign (or project) to it. Returns how many clips changed."""
        c = self.db.clip(cid)
        if not c:
            raise KeyError("clip not found")
        job = self.db.job(c["job_id"]) or {}
        default = engine.clean_layout(self.clip_look(cid)["layout"], per_clip=False)
        return self._apply_everywhere(c, job, "layout", default)

    def _apply_everywhere(self, c: dict, job: dict, key: str, value) -> int:
        """Make `value` the campaign's rules[key] and let every clip of the campaign inherit it
        (no campaign: set it on every clip of the project). Marks the clips to be rebuilt on
        export and returns how many."""
        if job.get("campaign_id"):
            camp = self.db.campaign_of(job)
            rules = normalize_rules(camp["rules"] if camp else {})
            rules[key] = value
            self.db.update_campaign(job["campaign_id"], rules=rules)
            ids = self.db.campaign_clip_ids(job["campaign_id"])
            for x in ids:
                self.db.update_clip(x, **{key: self._own_part(x, key, None)})  # inherit the campaign's
        else:
            ids = [x["id"] for x in self.db.clips(c["job_id"])]
            for x in ids:
                self.db.update_clip(x, **{key: self._own_part(x, key, value)})
        n, jobs = 0, set()
        for x in ids:
            clip = self.db.clip(x)
            if not clip:
                continue
            jobs.add(clip["job_id"])
            if clip["status"] in RENDERED_CLIP:
                self.db.update_clip(x, needs_render=1)
                n += 1
        for jid in jobs:
            self.hub.publish({"type": "clips", "job_id": jid})
        if job.get("campaign_id"):
            self.hub.publish({"type": "campaign", "campaign_id": job["campaign_id"]})
        return n

    def _own_part(self, cid: int, key: str, value):
        """`value` for clip cid's `key`, keeping what belongs to that clip alone (its cuts)."""
        if key != "layout":
            return value
        lay = (self.db.clip(cid) or {}).get("layout") or {}
        own = {k: lay[k] for k in OWN_CUTS if lay.get(k)}
        if not own:
            return value
        return {**(value or {}), **own}

    def clip_loudness(self, cid: int, a: float, b: float) -> dict:
        """Loudness envelope of [a, b] of the video a clip is cut from, so the editor's preview
        cuts pauses exactly where the export will (styles.cut_ranges)."""
        c = self.db.clip(cid)
        if not c:
            raise KeyError("clip not found")
        _f, src, _segs, dur = self.media(c, segs=False)
        if dur:
            b = min(b, float(dur))
        return motion.loud_grid(src, max(0.0, a), b, styles.LOUD_HOP)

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
                  "punches": lay.get("punches"),
                  "cuts": lay.get("cuts") or [], "splits": lay.get("splits") or [], "keep": lay.get("keep") or [], "joins": lay.get("joins") or [],
                  "speeds": lay.get("speeds") or [], "volumes": lay.get("volumes") or [],
                  "freezes": lay.get("freezes") or [], "mute": bool(lay.get("mute")), "texts": lay.get("texts") or [],
                  "broll": lay.get("broll") or []}
        # spoken words around the clip, so the editor can show the clean-up cuts live
        words = [{"w": w["w"], "s": w["s"], "e": w["e"]} for seg in segs for w in seg.get("words", [])
                 if w["e"] > c["start"] - pad - 60 and w["s"] < c["end"] + pad + 60]
        return {"style": style, "own_style": c.get("style") or {}, "edited": bool(c.get("captions")), "words": words,
                "cards": edits.cards(c["edit"]) if c.get("edit") else [],
                "transition": self.default_transition(job),
                "music_file": motion.pick_music(style.get("music", ""), self.music, cid),
                "layout": layout, "overlays": c.get("overlays") or [], "channel": job.get("channel"),
                "source_height": (self.framing_size(job) or (0, 0))[1],
                "captions": chunks, "campaign_id": job.get("campaign_id"), "pad": pad,
                "show_captions": render.captions, "show_title": render.title,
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
        return self._apply_everywhere(c, job, "style", self.style_for(c, job))

    def default_transition(self, job: dict | None) -> str:
        """The campaign's default transition between moments of an edit ("fade" without one)."""
        camp = self.db.campaign_of(job)
        return (normalize_rules(camp["rules"]).get("transition") or edits.DEFAULT_TR) if camp else edits.DEFAULT_TR

    def make_edit(self, jid: int, parts: list[dict], kind: str = "compilation", title: str = "") -> dict:
        """A new edit of a project from moments you chose (rendered in the background)."""
        job = self.db.job(jid)
        if not job or not job.get("workdir"):
            raise KeyError("job has no video yet")
        _src, _segs, dur = self.sources(job)
        edit = edits.clean({"kind": kind, "parts": parts}, dur, default_tr=self.default_transition(job))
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

    def style_for(self, clip: dict, job: dict | None = None) -> dict:
        """Caption style of a clip: classic < settings < campaign < the clip's own."""
        job = job or self.db.job(clip["job_id"]) or {}
        r = self.settings.get()["render"]
        app_layer = {"size": r.get("font_size"), "words": r.get("words"),
                     **({"highlight_mode": "none"} if r.get("highlight") is False else {})}
        camp = self.db.campaign_of(job)
        camp_layer = normalize_rules(camp["rules"]).get("style") if camp else None
        implied = style_defaults(camp["rules"]) if camp else None
        return styles.resolve_style(app_layer, implied, camp_layer, clip.get("style"))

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
