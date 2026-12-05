"""Files outside a single clip: export of approved clips, source clean-up, the music folder and SFX."""
from __future__ import annotations

import shutil
import time
from pathlib import Path

from .. import engine, motion, problems, publish


class LibraryMixin:
    """Part of JobQueue (see worker/__init__.py): uses its db, settings, hub and helpers."""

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
