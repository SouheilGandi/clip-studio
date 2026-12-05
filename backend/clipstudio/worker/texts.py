"""Words around a clip: post texts per platform, rule checks, key names, AI titles and caption clean-up."""
from __future__ import annotations

import json
from pathlib import Path

from .. import edits, publish
from ..ai import ask
from ..ai.base import ProviderError


class TextsMixin:
    """Part of JobQueue (see worker/__init__.py): uses its db, settings, hub and helpers."""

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
