"""Live streams: record while live, and every few minutes pick + render the newest part.

A live is a normal project (job) with options["live"] = {platform, channel, ...}. It runs on its
own thread (it lasts hours, so it must not hold a slot of the normal queue), one live at a time.

    waiting  -> the channel is offline: check again every few minutes until it goes live
    live     -> recording; every `live_chunk_min` minutes the newest part (plus a minute of
                overlap) is transcribed, picked (up to `live_clips_per_chunk`, only clips that
                score at least `live_min_score`) and rendered, then a notification goes out
    done     -> the live ended, Stop was pressed or the cap was hit: the last part is
                processed, the recording becomes source.mp4 and the project works like any other
                ("pick more" then looks at the whole stream)
Cancel stops at once (clips made so far are kept); Retry continues the same recording.
"""
from __future__ import annotations

import json
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

from .. import engine, problems
from ..ai import build_prompt, learn, pick_clips, picker, signals, usage
from ..ai.base import ProviderError
from ..engine.proc import own_group
from ..live import chat as live_chat
from ..live import stream
from ..live.links import LiveTarget, channel_url
from ..live.recorder import Recorder

OVERLAP_S = 60       # each part also sees the last minute of the one before
MIN_LAST_S = 45      # a last part shorter than this isn't worth asking the AI about


def live_opts(s: dict) -> dict:
    def num(k, d, lo, hi):
        try:
            return max(lo, min(hi, float(s.get(k, d))))
        except (TypeError, ValueError):
            return d
    return {"chunk_s": num("live_chunk_min", 20, 5, 60) * 60,
            "per_chunk": int(num("live_clips_per_chunk", 3, 1, 10)),
            "min_score": num("live_min_score", 55, 0, 100),
            "max_s": num("live_max_hours", 8, 0.25, 48) * 3600,
            "check_s": num("live_check_min", 2, 0.5, 30) * 60,
            "wait_s": num("live_wait_hours", 24, 0.1, 72) * 3600,
            "max_height": int(num("live_max_height", 1080, 360, 2160))}


class LiveMixin:
    """Part of JobQueue (see worker/__init__.py)."""

    def _live_init(self) -> None:
        self._live_slot = threading.Lock()   # one live at a time
        self._live_stop: set[int] = set()
        self._recorders: dict[int, Recorder] = {}

    def stop_live(self, jid: int) -> None:
        """Stop recording and finish: the last part is still clipped (Cancel drops it)."""
        job = self.db.job(jid)
        if not job or not (job.get("options") or {}).get("live"):
            raise ValueError("not a live")
        with self._lock:
            self._live_stop.add(jid)
        rec = self._recorders.get(jid)
        if rec:
            rec.stop()
        self._set(jid, message="stopping: finishing the last part…")

    def _live_stopping(self, jid: int) -> bool:
        with self._lock:
            return jid in self._live_stop

    def _live_info(self, jid: int, **values) -> None:
        self.db.merge_job_options(jid, lambda o: {"live": {**(o.get("live") or {}), **values}})

    def _sleep(self, jid: int, seconds: float) -> None:
        """Wait, but wake for Cancel / Stop / app quit."""
        end = time.time() + seconds
        while time.time() < end:
            if self._stop.is_set():
                return
            if self._cancelled(jid):
                raise engine.Cancelled()
            if self._live_stopping(jid) or self._stop.is_set():
                return
            time.sleep(0.5)

    # ------------------------------------------------------------------ the job
    def _run_live(self, jid: int) -> None:
        job = self.db.job(jid)
        assert job is not None
        live = dict((job.get("options") or {}).get("live") or {})
        target = LiveTarget(live["platform"], live["channel"])
        url = channel_url(target)
        lo = live_opts(self.settings.get())

        # one live at a time: a second one waits its turn
        if not self._live_slot.acquire(blocking=False):
            self._set(jid, status="waiting", message="waiting for the other live to finish")
            while not self._live_slot.acquire(timeout=0.5):
                if self._cancelled(jid) or self._live_stopping(jid):
                    raise engine.Cancelled()
        try:
            self._live_job(jid, job, target, url, lo)
        except engine.Cancelled:
            if not self._stop.is_set():
                raise
            # the app is closing: leave it "live" so it carries on after the next start
        finally:
            self._live_slot.release()
            with self._lock:
                self._live_stop.discard(jid)

    def _live_job(self, jid: int, job: dict, target: LiveTarget, url: str, lo: dict) -> None:
        s = self.settings.get()
        work_root = Path(s["work_dir"])
        workdir = Path(job["workdir"]) if job.get("workdir") else \
            work_root / f"{jid:04d}_live_{engine.slug(target.channel)}_{datetime.now():%Y%m%d}"
        workdir.mkdir(parents=True, exist_ok=True)
        if not job.get("workdir"):
            self._set(jid, workdir=str(workdir), title=job.get("title") or f"{target.channel} live")
        resolve = lambda: stream.resolve(url, lo["max_height"])  # noqa: E731

        # 1. wait until the channel is live ------------------------------
        info = None
        if not (workdir / "source.ts").exists():
            info = self._wait_until_live(jid, target, resolve, lo)
            if info is None:  # stopped while waiting
                raise engine.Cancelled()
            title = f"{target.channel} live {datetime.now():%b %d}" + (f": {info.title}" if info.title else "")
            self._set(jid, title=title[:120], channel=info.channel or target.channel)

        # 2. record, and clip each part as it comes ------------------------
        self._set(jid, status="live", progress=0, message="recording the live")
        rec = Recorder(workdir, resolve, first=info, log=lambda m: self._set(jid, message=m)).start()
        self._recorders[jid] = rec
        chatroom = stream.kick_chatroom(target.channel) if target.platform == "kick" else None
        chat = live_chat.Chat(target.platform, target.channel, chatroom).start()
        state = self._live_state(workdir)
        started = state.setdefault("started_at", time.time())
        try:
            while True:
                if self._stop.is_set():
                    break
                if self._cancelled(jid):
                    raise engine.Cancelled()
                self._live_chat_bins(workdir, rec, chat)
                over = rec.ended.is_set() or self._live_stopping(jid) or self._stop.is_set()
                capped = rec.recorded >= lo["max_s"]
                if over or capped:
                    break
                todo = rec.recorded - state["done"]
                self._live_info(jid, recorded=round(rec.recorded), next_in=round(max(0, lo["chunk_s"] - todo)),
                                chunks=state["chunks"], chat=chat.connected, drops=rec.drops,
                                started_at=started, state="recording")
                self._set(jid, duration=rec.recorded,
                          message=f"recording {engine.fmt_ts(rec.recorded)}, next clips in "
                                  f"{max(1, round((lo['chunk_s'] - todo) / 60))} min")
                if todo >= lo["chunk_s"]:
                    self._live_part(jid, workdir, rec, state, lo, chat)
                    continue
                self._sleep(jid, 5)
            why = "the live ended" if rec.ended.is_set() and not self._live_stopping(jid) else \
                f"reached the {lo['max_s'] / 3600:g} h limit" if rec.recorded >= lo["max_s"] else "stopped"
            if rec.end_reason.startswith(("recording failed", "no connection")):
                why = rec.end_reason
            rec.stop()
            self._set(jid, message=f"{why}, finishing the last part")
            rec.join(5 if self._stop.is_set() else 60)
            self._live_chat_bins(workdir, rec, chat)
        finally:
            rec.stop()
            chat.stop()
            self._recorders.pop(jid, None)

        if self._stop.is_set():
            return  # app closing: the job stays "live" and continues after the restart
        while rec.recorded - state["done"] >= lo["chunk_s"]:  # parts recorded while the last one was clipped
            self._live_part(jid, workdir, rec, state, lo, None)
        if rec.recorded - state["done"] >= MIN_LAST_S:
            self._live_part(jid, workdir, rec, state, lo, None, last=True)
        self._live_finish(jid, workdir, rec, state, why)

    def _wait_until_live(self, jid, target: LiveTarget, resolve, lo):
        since = time.time()
        while True:
            if self._cancelled(jid):
                raise engine.Cancelled()
            if self._live_stopping(jid) or self._stop.is_set():
                return None
            try:
                info = resolve()
            except stream.ChannelMissing as e:
                raise RuntimeError(f"channel not found: {e}")
            except stream.StreamError as e:
                info, note = None, f" (couldn't check: {str(e)[:80]})"
            else:
                note = ""
            if info:
                return info
            if time.time() - since > lo["wait_s"]:
                raise RuntimeError(f"{target.channel} didn't go live within {lo['wait_s'] / 3600:g} h")
            nxt = datetime.fromtimestamp(time.time() + lo["check_s"])
            self._live_info(jid, state="waiting")
            self._set(jid, status="waiting", progress=0,
                      message=f"waiting for {target.channel} to go live, next check {nxt:%H:%M}{note}")
            self._sleep(jid, lo["check_s"])

    # ------------------------------------------------------------------ state
    @staticmethod
    def _live_state(workdir: Path) -> dict:
        try:
            st = json.loads((workdir / "live.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            st = {}
        st.setdefault("done", 0.0)     # seconds already transcribed + picked
        st.setdefault("chunks", 0)
        return st

    @staticmethod
    def _save_live_state(workdir: Path, st: dict) -> None:
        tmp = workdir / "live.json.tmp"
        tmp.write_text(json.dumps(st), encoding="utf-8")
        tmp.replace(workdir / "live.json")

    @staticmethod
    def _signals(workdir: Path) -> dict:
        try:
            return json.loads((workdir / "live_signals.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"chat_times": [], "loud": []}

    @staticmethod
    def _save_signals(workdir: Path, sig: dict) -> None:
        (workdir / "live_signals.json").write_text(json.dumps(sig), encoding="utf-8")

    def _live_chat_bins(self, workdir: Path, rec: Recorder, chat) -> None:
        """Turn new chat messages into video seconds (they only make sense once that part is recorded)."""
        new = chat.take() if chat else []
        if not new:
            return
        sig = self._signals(workdir)
        for w in new:
            t = rec.video_time(w)
            if t is not None:
                sig["chat_times"].append(round(t, 1))
        self._save_signals(workdir, sig)

    # ------------------------------------------------------------------ one part
    def _live_part(self, jid: int, workdir: Path, rec: Recorder, state: dict, lo: dict, chat,
                   last: bool = False) -> None:
        t0 = state["done"]
        t1 = rec.recorded if last else min(rec.recorded, t0 + lo["chunk_s"])
        n_part = state["chunks"] + 1
        cancel = lambda: self._cancelled(jid)  # noqa: E731
        src = workdir / "source.ts"
        job = self.db.job(jid) or {}
        opts, _r, guidance = self._options(job)

        # transcript of the new part (GPU, one job at a time)
        self._set(jid, message=f"part {n_part}: transcribing {engine.fmt_ts(t0)}-{engine.fmt_ts(t1)}")
        wav = workdir / f"part_{n_part:03d}.wav"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{t0:.3f}", "-i", str(src), "-t", f"{t1 - t0:.3f}",
                        "-vn", "-ac", "1", "-ar", "16000", str(wav)], check=True, capture_output=True, **own_group())
        while not self.gpu_lock.acquire(timeout=0.5):
            if cancel():
                raise engine.Cancelled()
        try:
            new_segs, _d, lang, device = engine.transcribe(wav, opts["whisper_model"], opts.get("language"),
                                                           opts["device"], lambda f, m: None, cancel)
        finally:
            self.gpu_lock.release()
        for g in new_segs:
            g["s"] = round(g["s"] + t0, 2)
            g["e"] = round(g["e"] + t0, 2)
            for w in g.get("words") or []:
                w["s"] = round(w["s"] + t0, 2)
                w["e"] = round(w["e"] + t0, 2)
        tr_path = workdir / "transcript.json"
        segs = json.loads(tr_path.read_text(encoding="utf-8")) if tr_path.exists() else []
        segs = [g for g in segs if g["s"] < t0] + new_segs
        tr_path.write_text(json.dumps(segs, ensure_ascii=False, indent=1), encoding="utf-8")
        (workdir / "meta.json").write_text(json.dumps({"duration": t1, "language": lang, "device": device}),
                                           encoding="utf-8")

        # loudness of the new part, added to the live signals
        sig = self._signals(workdir)
        loud = sig["loud"][: int(t0 / signals.LOUD_HOP)]
        loud += [-90.0] * (int(t0 / signals.LOUD_HOP) - len(loud))
        try:
            loud += signals.loudness_track(wav, cancel)
        except Exception:
            pass
        sig["loud"] = loud
        self._save_signals(workdir, sig)
        wav.unlink(missing_ok=True)

        # pick + render
        made = 0
        a = max(0.0, t0 - OVERLAP_S)
        if any(g["e"] > a for g in segs):
            self._set(jid, duration=t1, message=f"part {n_part}: picking the best moments")
            picks = self._live_pick(jid, job, workdir, segs, sig, a, t1, opts, guidance, lo, cancel)
            made = self._live_render(jid, picks, n_part, cancel)
        state["done"] = t1
        state["chunks"] = n_part
        self._save_live_state(workdir, state)
        self._live_info(jid, chunks=n_part, last_part_clips=made)
        if made:
            self.hub.publish({"type": "live_clips", "job_id": jid, "count": made,
                              "title": (self.db.job(jid) or {}).get("title") or ""})

    def _live_pick(self, jid, job, workdir, segs, sig_raw, a, b, opts, guidance, lo, cancel) -> list[dict]:
        log = lambda m: self._set(jid, message=m)  # noqa: E731
        min_len, max_len = int(opts["min_len"]), int(opts["max_len"])
        n = lo["per_chunk"]
        existing = [(c["start"], c["end"]) for c in self.db.clips(jid) if not c.get("edit")]
        window = [g for g in segs if g["e"] > a - 30 and g["s"] < b]
        meter = usage.Meter()
        opts = {**opts, usage.METER_KEY: meter}
        picks: list[dict] = []
        smart = opts.get("picker", "smart") != "classic"
        try:
            if smart:
                try:
                    raw = {"loud": sig_raw.get("loud") or [],
                           "chat": signals.chat_bins(sig_raw.get("chat_times") or [], b)
                           if sig_raw.get("chat_times") else []}
                    sig = picker.Signals(raw, b, picker.all_words(window))
                    taste = learn.prompt_block(learn.summarize(
                        self.db.feedback_clips(job.get("campaign_id"), exclude_job=jid)))
                    picks, _prov, report = picker.pick(window, b, opts, n, min_len, max_len, existing, guidance,
                                                       sig, taste, log, cancel, edits=0, span=(a, b))
                    report["usage"] = meter.as_dict()
                    (workdir / "pick_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1),
                                                              encoding="utf-8")
                except engine.Cancelled:
                    raise
                except picker.PickError:
                    return []  # nothing worth clipping in this part
                except Exception as e:
                    problems.note_exception("live picking", job_id=jid)
                    log(f"smart picking failed ({str(e)[:120]}), trying the classic picker")
                    smart = False
            if not smart:
                prompt = build_prompt(engine.transcript_lines(window), engine.fmt_ts(b), n, min_len, max_len,
                                      avoid=existing, guidance=guidance)
                try:
                    picks, _prov = pick_clips(prompt, opts, log=log)
                except ProviderError as e:
                    log(f"picking failed: {str(e)[:200]}")
                    picks = []
        finally:
            self._save_usage(jid, meter, log)
        keep: list[dict] = []
        for p in picks:
            p["end"] = min(p["end"], b)
            if p.get("edit") or p["end"] - p["start"] < 3 or p["start"] < a - 2:
                continue
            if (p.get("scorecard") or {}).get("flagged"):
                continue
            if p.get("score") is not None and p["score"] < lo["min_score"]:
                continue
            spans = existing + [(k["start"], k["end"]) for k in keep]
            if any(min(p["end"], e) - max(p["start"], s) > 0.5 * (p["end"] - p["start"]) for s, e in spans):
                continue
            keep.append(p)
        return keep[:n]

    def _live_render(self, jid: int, picks: list[dict], n_part: int, cancel) -> int:
        ids = [self.db.add_clip(jid, p["start"], p["end"], p["title"], p.get("why", ""), p.get("score"),
                                p.get("scorecard")) for p in picks]
        made = 0
        for n, cid in enumerate(ids, 1):
            if cancel():
                raise engine.Cancelled()
            self._set(jid, message=f"part {n_part}: rendering clip {n} of {len(ids)}")
            self.db.update_clip(cid, status="rendering")
            try:
                self._render_one(cid, cancel)
                made += 1
            except engine.Cancelled:
                self.db.update_clip(cid, status="pending")
                raise
            except Exception as e:
                problems.note_exception("live clip render", clip_id=cid)
                self.db.update_clip(cid, status="failed", error=str(e)[:500])
            self.hub.publish({"type": "clips", "job_id": jid})
        return made

    # ------------------------------------------------------------------ the end
    def _live_finish(self, jid: int, workdir: Path, rec: Recorder, state: dict, why: str) -> None:
        """The recording becomes a normal source.mp4 (seekable, plays everywhere)."""
        ts = workdir / "source.ts"
        if ts.exists():
            self._set(jid, message="saving the recording")
            tmp = workdir / "_final.mp4"
            r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(ts), "-map", "0", "-c", "copy",
                                "-movflags", "+faststart", str(tmp)], capture_output=True, **own_group())
            if r.returncode == 0 and tmp.exists() and tmp.stat().st_size > 0:
                ts.unlink(missing_ok=True)
                tmp.replace(workdir / "source.mp4")
            else:
                tmp.unlink(missing_ok=True)  # keep source.ts: it still works
        try:
            (workdir / "rec").rmdir()
        except OSError:
            pass
        clips = self.db.clips(jid)
        if not clips and rec.recorded < 5:
            raise RuntimeError(f"nothing was recorded ({rec.end_reason or why})")
        self._live_info(jid, state="ended", recorded=round(rec.recorded))
        ok = sum(1 for c in clips if c["status"] != "failed")
        self._set(jid, status="done", progress=1, duration=rec.recorded,
                  message=f"{why}: {ok} clips from {engine.fmt_ts(rec.recorded)} of live")
