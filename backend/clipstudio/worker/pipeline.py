"""The job pipeline itself: download -> transcribe -> AI picks -> render, plus 'pick more'."""
from __future__ import annotations

import json
import os
import shutil
import threading
from pathlib import Path

from .. import engine, preview, problems, publish
from ..ai import build_prompt, learn, pick_clips, picker, signals, usage
from ..ai.base import ProviderError
from ..db import ACTIVE, UNFINISHED_CLIP
from ..paths import source_video


def num_edits(opts: dict):
    """How many edits to ask for: "auto" (AI decides, maybe none; the default) or 0-3."""
    v = opts.get("num_edits", "auto")
    if v in (None, "", "auto"):
        return "auto"
    try:
        return max(0, min(3, int(v)))
    except (TypeError, ValueError):
        return "auto"


class PipelineMixin:
    """Part of JobQueue (see worker/__init__.py): uses its db, settings, hub and helpers."""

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
            ctx = self._context(jid)
            job, workdir, src, segs, opts, guidance = ctx.job, ctx.workdir, ctx.src, ctx.segs, ctx.opts, ctx.guidance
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
        if (job.get("options") or {}).get("live"):
            return self._run_live(jid)  # type: ignore[attr-defined]  (worker/live.py)
        opts, _render_opts, guidance = self._options(job)
        cancel = lambda: self._cancelled(jid)  # noqa: E731
        work_root = Path(s["work_dir"])
        work_root.mkdir(parents=True, exist_ok=True)

        # 1. source video ------------------------------------------------
        workdir = Path(job["workdir"]) if job.get("workdir") else None
        src = source_video(workdir)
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
            camp = self.db.campaign_of(job)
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
