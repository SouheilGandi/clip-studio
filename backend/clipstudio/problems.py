"""Problems: one list of everything that went wrong, so it can be read in the app instead of
described from memory.

Two sources:
- errors caught while the app runs (worker, publisher, API, the window) are appended to
  <home>/problems.jsonl with their traceback;
- failed videos, clips and posts already keep their error in the database and are read live.

"Clear" hides everything older than now (the log file is trimmed, database rows stay as they are).
"""
from __future__ import annotations

import json
import threading
import time
import traceback
from pathlib import Path

MAX_LINES = 500
_log: "ProblemLog | None" = None


class ProblemLog:
    def __init__(self, home: Path):
        self.file = home / "problems.jsonl"
        self.state = home / "problems_state.json"
        self._lock = threading.Lock()

    # --- recording -------------------------------------------------------
    def record(self, source: str, message: str, detail: str = "", ref: dict | None = None) -> None:
        item = {"time": time.time(), "source": source, "message": (message or "error").strip()[:500],
                "detail": (detail or "")[-8000:], "ref": ref or {}}
        try:
            with self._lock:
                with self.file.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(item, ensure_ascii=False) + "\n")
                self._trim()
        except OSError:
            pass  # never let error reporting break the app

    def _trim(self) -> None:
        lines = self.file.read_text(encoding="utf-8", errors="replace").splitlines()
        if len(lines) > MAX_LINES:
            self.file.write_text("\n".join(lines[-MAX_LINES:]) + "\n", encoding="utf-8")

    # --- reading ---------------------------------------------------------
    def cleared_at(self) -> float:
        try:
            return float(json.loads(self.state.read_text(encoding="utf-8")).get("cleared_at", 0))
        except (OSError, ValueError, AttributeError):
            return 0.0

    def clear(self) -> None:
        with self._lock:
            self.state.write_text(json.dumps({"cleared_at": time.time()}), encoding="utf-8")
            try:
                self.file.unlink()
            except OSError:
                pass

    def logged(self) -> list[dict]:
        try:
            raw = self.file.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return []
        out = []
        for line in raw:
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        return out

    def items(self, db, limit: int = 200) -> list[dict]:
        since = self.cleared_at()
        logged = self.logged()
        # tracebacks of failures that the database also shows: joined to those rows below
        traces = {}
        for i in logged:
            if i.get("source") == "trace":
                for k, v in (i.get("ref") or {}).items():
                    traces[(k, v)] = i.get("detail", "")
        items = [dict(i, kind="error") for i in logged if i.get("source") != "trace"]
        with db._lock:
            jobs = db.conn.execute(
                "SELECT id, title, source, error, updated_at FROM jobs WHERE status = 'failed' AND updated_at > ?",
                (since,)).fetchall()
            clips = db.conn.execute(
                "SELECT c.id, c.title, c.error, c.updated_at, c.job_id, j.title AS job_title FROM clips c "
                "JOIN jobs j ON j.id = c.job_id WHERE c.status = 'failed' AND c.updated_at > ?", (since,)).fetchall()
            posts = db.conn.execute(
                "SELECT p.id, p.platform, p.account_name, p.error, p.updated_at, p.clip_id, c.title AS clip_title "
                "FROM posts p JOIN clips c ON c.id = p.clip_id WHERE p.status = 'failed' AND p.updated_at > ?",
                (since,)).fetchall()
        for j in jobs:
            items.append({"kind": "video", "time": j["updated_at"], "source": "video",
                          "message": f"Video failed: {j['title'] or j['source']}",
                          "detail": j["error"] or "", "ref": {"job_id": j["id"]}})
        for c in clips:
            items.append({"kind": "clip", "time": c["updated_at"], "source": "clip",
                          "message": f"Clip failed: {c['title'] or 'untitled'} ({c['job_title'] or 'video'})",
                          "detail": c["error"] or "", "ref": {"clip_id": c["id"], "job_id": c["job_id"]}})
        for p in posts:
            items.append({"kind": "post", "time": p["updated_at"], "source": p["platform"],
                          "message": f"Post to {p['platform']} failed: {p['clip_title'] or 'clip'}"
                                     + (f" ({p['account_name']})" if p["account_name"] else ""),
                          "detail": p["error"] or "", "ref": {"post_id": p["id"], "clip_id": p["clip_id"]}})
        for i in items:
            if i["kind"] in ("video", "clip", "post"):
                key = {"video": "job_id", "clip": "clip_id", "post": "post_id"}[i["kind"]]
                tb = traces.get((key, i["ref"].get(key)))
                if tb:
                    i["detail"] = (i["detail"] + "\n\n" + tb).strip()
        items = [i for i in items if i.get("time", 0) > since]
        items.sort(key=lambda i: i.get("time", 0), reverse=True)
        return items[:limit]


def init(home: Path) -> ProblemLog:
    global _log
    _log = ProblemLog(home)
    return _log


def note_exception(source: str, **ref) -> None:
    """Call inside an except block: prints the traceback (backend.log) and records it."""
    traceback.print_exc()
    if _log is None:
        return
    import sys
    e = sys.exc_info()[1]
    _log.record(source, f"{type(e).__name__}: {e}" if e else "error", traceback.format_exc(), ref)


def note_trace(**ref) -> None:
    """Call inside an except block for a failure the database already records (failed video,
    clip or post): keeps the traceback so the Problems list can show it next to that row."""
    traceback.print_exc()
    if _log is not None:
        import sys
        e = sys.exc_info()[1]
        _log.record("trace", f"{type(e).__name__}: {e}" if e else "error", traceback.format_exc(), ref)


def note(source: str, message: str, detail: str = "", **ref) -> None:
    if _log is not None:
        _log.record(source, message, detail, ref)
