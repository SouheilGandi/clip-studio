"""Records a live stream into one growing source video, and picks up again after a drop.

ffmpeg saves the stream in short pieces (rec/r001_00000.ts, ...). Each finished piece is
appended to <workdir>/source.ts with its timestamps moved to where it belongs, so the source
always plays as one continuous video (a gap from a network drop is simply skipped). MPEG-TS
can be appended byte by byte, and the part already written never changes, so clips can be cut
and rendered from it while recording goes on.

State (seconds recorded, which run we are on, wall clock <-> video time) is kept in
live_rec.json, so after a restart the recording continues where it stopped.
"""
from __future__ import annotations

import bisect
import json
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from ..engine.proc import _track, _untrack, kill_tree, own_group, probe_duration
from .stream import ChannelMissing, StreamError, StreamInfo

Log = Callable[[str], None]


class Recorder:
    def __init__(self, workdir: Path, resolve: Callable[[], Optional[StreamInfo]], first: Optional[StreamInfo] = None,
                 segment_s: float = 30, end_checks: int = 3, check_wait_s: float = 30,
                 outage_s: float = 900, realtime_input: bool = False, log: Log = lambda m: None):
        self.workdir = Path(workdir)
        self.rec_dir = self.workdir / "rec"
        self.out = self.workdir / "source.ts"
        self.state_path = self.workdir / "live_rec.json"
        self.resolve = resolve
        self._first = first
        self.segment_s = segment_s
        self.end_checks = end_checks        # "offline" answers in a row before the live counts as over
        self.check_wait_s = check_wait_s
        self.outage_s = outage_s            # give up after this long without internet / stream
        self.realtime_input = realtime_input  # tests: read a file at play speed like a live
        self.log = log
        self.ended = threading.Event()      # the live is over (or we were stopped)
        self.end_reason = ""
        self._stop = threading.Event()
        self._proc: Optional[subprocess.Popen] = None
        self._lock = threading.Lock()
        self.recorded = 0.0                 # seconds in source.ts
        self.run = 0
        self.drops = 0                      # times the recording picked up again after a drop
        self.timeline: list[list[float]] = []  # [wall clock, video second] at the start of each piece
        self._load()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="live-recorder")

    # ---------------------------------------------------------------- control
    def start(self) -> "Recorder":
        self.rec_dir.mkdir(parents=True, exist_ok=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        p = self._proc
        if p and p.poll() is None:
            try:  # ask ffmpeg to finish the piece it is writing
                assert p.stdin is not None
                p.stdin.write(b"q")
                p.stdin.flush()
            except Exception:
                pass

    def join(self, timeout: float = 60) -> None:
        self._thread.join(timeout)
        p = self._proc
        if p and p.poll() is None:
            kill_tree(p)

    def video_time(self, wall: float) -> Optional[float]:
        """Where in the recording something that happened at wall-clock `wall` is (for chat)."""
        with self._lock:
            if not self.timeline:
                return None
            i = bisect.bisect_right([t[0] for t in self.timeline], wall) - 1
            if i < 0:
                return None
            w, v = self.timeline[i]
            nxt = self.timeline[i + 1][1] if i + 1 < len(self.timeline) else self.recorded
            return min(v + (wall - w), nxt)

    # ---------------------------------------------------------------- state
    def _load(self) -> None:
        try:
            st = json.loads(self.state_path.read_text(encoding="utf-8"))
            self.recorded = float(st.get("recorded", 0))
            self.run = int(st.get("run", 0))
            self.drops = int(st.get("drops", 0))
            self.timeline = [list(x) for x in st.get("timeline", [])]
        except (OSError, ValueError, json.JSONDecodeError):
            pass
        if self.out.exists() and self.recorded <= 0:
            self.recorded = probe_duration(self.out)

    def _save(self) -> None:
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"recorded": self.recorded, "run": self.run, "drops": self.drops,
                                   "timeline": self.timeline}), encoding="utf-8")
        tmp.replace(self.state_path)

    # ---------------------------------------------------------------- recording
    def _ffmpeg(self, info: StreamInfo) -> subprocess.Popen:
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
        if info.url.startswith("http"):
            # not -reconnect_streamed: with newer ffmpeg (9.x) it retries forever at the end of every
            # HLS piece of a live and saves nothing (seen on real Kick and Twitch lives)
            cmd += ["-rw_timeout", "20000000", "-reconnect", "1", "-reconnect_on_network_error", "1",
                    "-reconnect_delay_max", "10"]
            if info.headers:
                cmd += ["-headers", "".join(f"{k}: {v}\r\n" for k, v in info.headers.items())]
        if self.realtime_input:
            cmd += ["-re"]
        cmd += ["-i", info.url, "-map", "0:v:0?", "-map", "0:a:0?", "-c", "copy",
                "-f", "segment", "-segment_time", str(self.segment_s), "-reset_timestamps", "1",
                "-segment_format", "mpegts", str(self.rec_dir / f"r{self.run:03d}_%05d.ts")]
        return _track(subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.PIPE, **own_group()))

    def _pieces(self) -> list[Path]:
        return sorted(self.rec_dir.glob("r*_*.ts"))

    def _append(self, seg: Path) -> None:
        """Move one finished piece onto the end of source.ts."""
        dur = probe_duration(seg)
        if dur > 0.2:
            wall = seg.stat().st_mtime - dur
            r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(seg), "-map", "0", "-c", "copy",
                                "-output_ts_offset", f"{self.recorded:.3f}", "-muxdelay", "0",
                                "-muxpreload", "0", "-f", "mpegts", "pipe:1"],
                               capture_output=True, **own_group())
            if r.returncode == 0 and r.stdout:
                with open(self.out, "ab") as f:
                    f.write(r.stdout)
                with self._lock:
                    self.timeline.append([round(wall, 3), round(self.recorded, 3)])
                    self.recorded = round(self.recorded + dur, 3)
                self._save()
        seg.unlink(missing_ok=True)

    def assemble(self, all_pieces: bool = False) -> None:
        """Append the finished pieces (all of them once ffmpeg has stopped)."""
        pieces = self._pieces()
        done = pieces if all_pieces else pieces[:-1]  # the newest one is still being written
        for seg in done:
            self._append(seg)

    def _wait(self, s: float) -> bool:
        """Sleep s seconds; False if we were stopped meanwhile."""
        return not self._stop.wait(s)

    def _loop(self) -> None:
        try:
            self.assemble(all_pieces=True)  # leftovers from before a restart
            offline, trouble_since = 0, None
            while not self._stop.is_set():
                info, self._first = self._first, None
                if info is None:
                    try:
                        info = self.resolve()
                    except ChannelMissing as e:
                        self.end_reason = str(e)
                        break
                    except StreamError as e:
                        trouble_since = trouble_since or time.time()
                        if time.time() - trouble_since > self.outage_s:
                            self.end_reason = f"no connection for {int(self.outage_s / 60)} min ({e})"
                            break
                        self.log(f"can't reach the stream ({str(e)[:80]}), trying again")
                        if not self._wait(min(self.check_wait_s, 15)):
                            break
                        continue
                    if info is None:
                        offline += 1
                        if offline >= self.end_checks:
                            self.end_reason = "the live ended"
                            break
                        if not self._wait(self.check_wait_s):
                            break
                        continue
                offline, trouble_since = 0, None
                if self.run:
                    self.drops += 1
                    self.log("the stream dropped, recording again")
                self.run += 1
                self._save()
                p = self._proc = self._ffmpeg(info)
                try:
                    while p.poll() is None and not self._stop.is_set():
                        self.assemble()
                        time.sleep(1)
                    if self._stop.is_set() and p.poll() is None:
                        self.stop()
                        try:
                            p.wait(timeout=15)
                        except subprocess.TimeoutExpired:
                            kill_tree(p)
                    p.wait()
                finally:
                    _untrack(p)
                self.assemble(all_pieces=True)
        except Exception as e:  # never leave the job waiting forever
            self.end_reason = f"recording failed: {str(e)[:200]}"
        finally:
            if self._stop.is_set() and not self.end_reason:
                self.end_reason = "stopped"
            self.ended.set()
