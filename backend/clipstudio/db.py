"""SQLite store for the job queue and clips."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source TEXT NOT NULL,
  title TEXT,
  status TEXT NOT NULL DEFAULT 'queued',
  progress REAL NOT NULL DEFAULT 0,
  message TEXT DEFAULT '',
  workdir TEXT,
  options TEXT DEFAULT '{}',
  provider TEXT,
  duration REAL,
  error TEXT,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS clips (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  idx INTEGER NOT NULL,
  start REAL NOT NULL,
  "end" REAL NOT NULL,
  title TEXT,
  why TEXT,
  status TEXT NOT NULL DEFAULT 'pending',
  path TEXT,
  error TEXT,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS clips_job ON clips(job_id);
"""

ACTIVE = ("downloading", "transcribing", "picking", "rendering")
JOB_FIELDS = {"source", "title", "status", "progress", "message", "workdir", "options",
              "provider", "duration", "error"}
CLIP_FIELDS = {"start", "end", "title", "why", "status", "path", "error"}


class DB:
    def __init__(self, path: Path):
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)

    # jobs
    def add_job(self, source: str, options: dict) -> int:
        now = time.time()
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO jobs(source, options, created_at, updated_at) VALUES (?,?,?,?)",
                (source, json.dumps(options), now, now))
            self.conn.commit()
            return int(cur.lastrowid)

    def update_job(self, job_id: int, **fields) -> None:
        bad = set(fields) - JOB_FIELDS
        if bad:
            raise ValueError(f"unknown job fields {bad}")
        if "options" in fields and not isinstance(fields["options"], str):
            fields["options"] = json.dumps(fields["options"])
        fields["updated_at"] = time.time()
        cols = ", ".join(f"{k} = ?" for k in fields)
        with self._lock:
            self.conn.execute(f"UPDATE jobs SET {cols} WHERE id = ?", (*fields.values(), job_id))
            self.conn.commit()

    def job(self, job_id: int) -> dict | None:
        with self._lock:
            r = self.conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return self._job(r) if r else None

    def jobs(self) -> list[dict]:
        with self._lock:
            rows = self.conn.execute("SELECT * FROM jobs ORDER BY id DESC").fetchall()
            counts = {r["job_id"]: dict(r) for r in self.conn.execute(
                "SELECT job_id, COUNT(*) AS total, SUM(status='ready') AS ready, "
                "SUM(status='approved') AS approved, SUM(status='rejected') AS rejected "
                "FROM clips GROUP BY job_id").fetchall()}
        out = []
        for r in rows:
            j = self._job(r)
            c = counts.get(j["id"], {})
            j["clip_counts"] = {k: int(c.get(k) or 0) for k in ("total", "ready", "approved", "rejected")}
            out.append(j)
        return out

    def jobs_with_status(self, *statuses: str) -> list[int]:
        q = ",".join("?" * len(statuses))
        with self._lock:
            return [r[0] for r in self.conn.execute(
                f"SELECT id FROM jobs WHERE status IN ({q}) ORDER BY id", statuses).fetchall()]

    def delete_job(self, job_id: int) -> None:
        with self._lock:
            self.conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
            self.conn.commit()

    @staticmethod
    def _job(r: sqlite3.Row) -> dict:
        d = dict(r)
        d["options"] = json.loads(d.get("options") or "{}")
        return d

    # clips
    def replace_clips(self, job_id: int, picks: list[dict]) -> list[int]:
        now = time.time()
        with self._lock:
            self.conn.execute("DELETE FROM clips WHERE job_id = ?", (job_id,))
            ids = []
            for i, p in enumerate(picks, 1):
                cur = self.conn.execute(
                    'INSERT INTO clips(job_id, idx, start, "end", title, why, created_at, updated_at) '
                    "VALUES (?,?,?,?,?,?,?,?)",
                    (job_id, i, p["start"], p["end"], p.get("title", ""), p.get("why", ""), now, now))
                ids.append(int(cur.lastrowid))
            self.conn.commit()
        return ids

    def add_clip(self, job_id: int, start: float, end: float, title: str = "", why: str = "") -> int:
        now = time.time()
        with self._lock:
            idx = self.conn.execute("SELECT COALESCE(MAX(idx), 0) + 1 FROM clips WHERE job_id = ?",
                                    (job_id,)).fetchone()[0]
            cur = self.conn.execute(
                'INSERT INTO clips(job_id, idx, start, "end", title, why, created_at, updated_at) '
                "VALUES (?,?,?,?,?,?,?,?)", (job_id, idx, start, end, title, why, now, now))
            self.conn.commit()
            return int(cur.lastrowid)

    def update_clip(self, clip_id: int, **fields) -> None:
        bad = set(fields) - CLIP_FIELDS
        if bad:
            raise ValueError(f"unknown clip fields {bad}")
        fields["updated_at"] = time.time()
        cols = ", ".join(f'"{k}" = ?' for k in fields)
        with self._lock:
            self.conn.execute(f"UPDATE clips SET {cols} WHERE id = ?", (*fields.values(), clip_id))
            self.conn.commit()

    def clips(self, job_id: int) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self.conn.execute(
                "SELECT * FROM clips WHERE job_id = ? ORDER BY idx", (job_id,)).fetchall()]

    def clip(self, clip_id: int) -> dict | None:
        with self._lock:
            r = self.conn.execute("SELECT * FROM clips WHERE id = ?", (clip_id,)).fetchone()
        return dict(r) if r else None
