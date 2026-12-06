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
  status TEXT NOT NULL DEFAULT 'pending',  -- see CLIP_STATUSES
  path TEXT,
  error TEXT,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS clips_job ON clips(job_id);
CREATE TABLE IF NOT EXISTS layouts (
  key TEXT PRIMARY KEY,             -- "channel:<name>", "campaign:<id>" or "job:<id>"
  cam TEXT NOT NULL,
  split REAL NOT NULL DEFAULT 0.4,
  updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS campaigns (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  rules_text TEXT DEFAULT '',
  rules TEXT DEFAULT '{}',
  logo_path TEXT,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS accounts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  platform TEXT NOT NULL,           -- tiktok | instagram | youtube | x
  name TEXT NOT NULL,               -- how you call it, e.g. @mypage
  created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS posts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  clip_id INTEGER NOT NULL REFERENCES clips(id) ON DELETE CASCADE,
  account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
  account_name TEXT,                -- kept so posted links survive removing the account
  platform TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'scheduled',  -- see POST_STATUSES
  due_at REAL NOT NULL,
  posted_at REAL,
  url TEXT,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS posts_clip ON posts(clip_id);
CREATE INDEX IF NOT EXISTS posts_due ON posts(status, due_at);
"""

# columns added after the first release: (table, column, sql type)
MIGRATIONS = [
    ("jobs", "campaign_id", "INTEGER REFERENCES campaigns(id) ON DELETE SET NULL"),
    ("clips", "score", "INTEGER"),
    ("clips", "style", "TEXT"),      # JSON: this clip's own caption/title style (partial)
    ("clips", "captions", "TEXT"),   # JSON: caption lines you edited [{s, e, text}]
    ("clips", "layout", "TEXT"),     # JSON: {mode, cam, split} for this clip
    ("clips", "overlays", "TEXT"),   # JSON: images on this clip [{file, x, y, w, opacity, s, e}]
    ("jobs", "channel", "TEXT"),     # uploader / streamer, to remember their webcam box
    ("clips", "post", "TEXT"),       # JSON: post texts {tiktok, instagram, youtube_title, youtube, x}
    ("clips", "exported_at", "REAL"),
    ("clips", "needs_render", "INTEGER DEFAULT 0"),  # edited since the last render (rendered on export)
    ("campaigns", "posting", "TEXT"),  # JSON: {account_ids: [...], slots: ["14:00", ...] or []}
    ("accounts", "auth", "TEXT"),      # JSON: API tokens (official API posting), never sent to the app
    ("accounts", "remote", "TEXT"),    # JSON: what the platform says: channel / username
    ("posts", "error", "TEXT"),        # why an automatic post failed
    ("clips", "scorecard", "TEXT"),    # JSON: the AI's per-criterion marks + reasons + hot signals
    ("clips", "ai_start", "REAL"),     # range the AI first picked (NULL = you added it): learning from trims
    ("clips", "ai_end", "REAL"),
    ("clips", "edit", "TEXT"),         # JSON: an edit stitched from moments {kind, parts: [{s, e, tr}]} (edits.py)
]

# Every status the app uses, in one place.
JOB_STATUSES = ("queued", "waiting", "live", "downloading", "transcribing", "picking", "rendering", "done", "failed", "cancelled")
CLIP_STATUSES = ("pending", "rendering", "ready", "approved", "rejected", "failed")
POST_STATUSES = ("scheduled", "posting", "posted", "failed", "skipped")  # posting/failed: API posts only
ACTIVE = ("waiting", "live", "downloading", "transcribing", "picking", "rendering")  # waiting/live: worker/live.py
# clip statuses that still need a render when a job runs (again)
UNFINISHED_CLIP = ("pending", "rendering", "failed")
# clip statuses that have (or are getting) a video, so a style/layout change means rebuilding it
RENDERED_CLIP = ("ready", "approved", "rejected", "failed", "rendering")
JOB_FIELDS = {"source", "title", "status", "progress", "message", "workdir", "options",
              "provider", "duration", "error", "campaign_id", "channel"}
CLIP_FIELDS = {"start", "end", "title", "why", "status", "path", "error", "score", "style", "captions",
               "layout", "overlays", "post", "exported_at", "needs_render", "scorecard", "edit"}
JSON_CLIP_FIELDS = ("style", "captions", "layout", "overlays", "post", "scorecard", "edit")
CAMPAIGN_FIELDS = {"name", "rules_text", "rules", "logo_path", "posting"}
POST_FIELDS = {"status", "due_at", "posted_at", "url", "account_id", "account_name", "error"}


class DB:
    def __init__(self, path: Path):
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)
        for table, col, typ in MIGRATIONS:
            cols = {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")}
            if col not in cols:
                self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
                if (table, col) == ("clips", "ai_end"):
                    # older clips: we can't know their first range any more, so count them as untrimmed
                    self.conn.execute('UPDATE clips SET ai_start = start, ai_end = "end" '
                                      "WHERE COALESCE(why, '') != 'added by you'")
        self.conn.commit()

    # jobs
    def add_job(self, source: str, options: dict, campaign_id: int | None = None) -> int:
        now = time.time()
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO jobs(source, options, campaign_id, created_at, updated_at) VALUES (?,?,?,?,?)",
                (source, json.dumps(options), campaign_id, now, now))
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

    def campaign_of(self, job: dict | None) -> dict | None:
        """The campaign a project belongs to (None for "No campaign")."""
        return self.campaign(job["campaign_id"]) if job and job.get("campaign_id") else None

    def merge_job_options(self, job_id: int, update=None, **values) -> dict:
        """Change some keys of a job's options in one locked read-modify-write, so threads
        (cleanup, export, AI usage, key names) can't overwrite each other's keys.
        `update(options) -> dict of new keys` computes values from the current options."""
        with self._lock:
            job = self.job(job_id)
            if not job:
                return {}
            opts = dict(job.get("options") or {})
            opts.update(update(opts) if update else {})
            opts.update(values)
            self.update_job(job_id, options=opts)
            return opts

    def job(self, job_id: int) -> dict | None:
        with self._lock:
            r = self.conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return self._job(r) if r else None

    def jobs(self) -> list[dict]:
        with self._lock:
            rows = self.conn.execute("SELECT * FROM jobs ORDER BY id DESC").fetchall()
            counts = {r["job_id"]: dict(r) for r in self.conn.execute(
                "SELECT job_id, COUNT(*) AS total, SUM(status='ready') AS ready, "
                "SUM(status='approved') AS approved, SUM(status='rejected') AS rejected, "
                "MAX(score) AS best_score "
                "FROM clips GROUP BY job_id").fetchall()}
            # best rendered clip of each project, for its thumbnail in the queue
            best = {}
            for r in self.conn.execute("SELECT job_id, id FROM clips WHERE path IS NOT NULL "
                                       "ORDER BY job_id, COALESCE(score, -1) DESC, idx").fetchall():
                best.setdefault(r["job_id"], r["id"])
        out = []
        for r in rows:
            j = self._job(r)
            c = counts.get(j["id"], {})
            j["clip_counts"] = {k: int(c.get(k) or 0) for k in ("total", "ready", "approved", "rejected")}
            j["best_score"] = c.get("best_score")
            j["best_clip_id"] = best.get(j["id"])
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
    _INSERT_CLIP = ('INSERT INTO clips(job_id, idx, start, "end", title, why, score, scorecard, ai_start, ai_end, '
                    "edit, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)")

    @staticmethod
    def _json_or_null(value) -> str | None:
        """A JSON column value: the dict as text, or NULL when empty."""
        return json.dumps(value, ensure_ascii=False) if value else None

    def replace_clips(self, job_id: int, picks: list[dict]) -> list[int]:
        now = time.time()
        with self._lock:
            self.conn.execute("DELETE FROM clips WHERE job_id = ?", (job_id,))
            ids = []
            for i, p in enumerate(picks, 1):
                cur = self.conn.execute(self._INSERT_CLIP, (
                    job_id, i, p["start"], p["end"], p.get("title", ""), p.get("why", ""), p.get("score"),
                    self._json_or_null(p.get("scorecard")), p["start"], p["end"], self._json_or_null(p.get("edit")), now, now))
                ids.append(int(cur.lastrowid))
            self.conn.commit()
        return ids

    def add_clip(self, job_id: int, start: float, end: float, title: str = "", why: str = "",
                 score: int | None = None, scorecard: dict | None = None, by_ai: bool = True,
                 edit: dict | None = None) -> int:
        """`by_ai=False` for clips you added yourself (they teach the picker what it missed).
        `edit` makes it an edit (edits.py): start/end are then seconds of the edit's own timeline."""
        now = time.time()
        with self._lock:
            idx = self.conn.execute("SELECT COALESCE(MAX(idx), 0) + 1 FROM clips WHERE job_id = ?",
                                    (job_id,)).fetchone()[0]
            cur = self.conn.execute(self._INSERT_CLIP, (
                job_id, idx, start, end, title, why, score, self._json_or_null(scorecard),
                start if by_ai else None, end if by_ai else None, self._json_or_null(edit), now, now))
            self.conn.commit()
            return int(cur.lastrowid)

    def feedback_clips(self, campaign_id: int | None, exclude_job: int | None = None,
                       limit: int = 60) -> list[dict]:
        """Recent clips of a campaign that say something about your taste: approved, rejected,
        trimmed, or added by you. Newest first, with their project's workdir."""
        where = "j.campaign_id = ?" if campaign_id is not None else "j.campaign_id IS NULL"
        args: list = [] if campaign_id is None else [campaign_id]
        with self._lock:
            rows = self.conn.execute(
                "SELECT c.*, j.workdir AS job_workdir FROM clips c JOIN jobs j ON j.id = c.job_id "
                f"WHERE {where} AND j.id IS NOT ? AND c.edit IS NULL AND (c.status IN ('approved', 'rejected') "
                'OR c.ai_start IS NULL OR ABS(c.start - c.ai_start) > 0.3 OR ABS(c."end" - c.ai_end) > 0.3) '
                "ORDER BY c.updated_at DESC LIMIT ?", (*args, exclude_job, limit)).fetchall()
        return [self._clip(r) for r in rows]

    def update_clip(self, clip_id: int, **fields) -> None:
        bad = set(fields) - CLIP_FIELDS
        if bad:
            raise ValueError(f"unknown clip fields {bad}")
        for k in JSON_CLIP_FIELDS:
            if k in fields and fields[k] is not None and not isinstance(fields[k], str):
                fields[k] = json.dumps(fields[k], ensure_ascii=False)
        fields["updated_at"] = time.time()
        cols = ", ".join(f'"{k}" = ?' for k in fields)
        with self._lock:
            self.conn.execute(f"UPDATE clips SET {cols} WHERE id = ?", (*fields.values(), clip_id))
            self.conn.commit()

    def clips(self, job_id: int) -> list[dict]:
        with self._lock:
            return [self._clip(r) for r in self.conn.execute(
                "SELECT * FROM clips WHERE job_id = ? ORDER BY idx", (job_id,)).fetchall()]

    def clip(self, clip_id: int) -> dict | None:
        with self._lock:
            r = self.conn.execute("SELECT * FROM clips WHERE id = ?", (clip_id,)).fetchone()
        return self._clip(r) if r else None

    def campaign_clips(self, campaign_id: int | None) -> list[dict]:
        """Every clip of a campaign's projects (None = projects without a campaign),
        with its project's title."""
        where = "j.campaign_id = ?" if campaign_id is not None else \
            "(j.campaign_id IS NULL OR j.campaign_id NOT IN (SELECT id FROM campaigns))"
        with self._lock:
            rows = self.conn.execute(
                f"SELECT c.*, j.title AS job_title, j.source AS job_source FROM clips c "
                f"JOIN jobs j ON j.id = c.job_id WHERE {where} ORDER BY c.job_id, c.idx",
                (campaign_id,) if campaign_id is not None else ()).fetchall()
        return [self._clip(r) for r in rows]

    def campaign_clip_ids(self, campaign_id: int) -> list[int]:
        with self._lock:
            return [r[0] for r in self.conn.execute(
                "SELECT c.id FROM clips c JOIN jobs j ON j.id = c.job_id WHERE j.campaign_id = ?",
                (campaign_id,)).fetchall()]

    @staticmethod
    def _clip(r: sqlite3.Row) -> dict:
        d = dict(r)
        for k in JSON_CLIP_FIELDS:
            try:
                d[k] = json.loads(d[k]) if d.get(k) else None
            except (TypeError, ValueError):
                d[k] = None
        if d.get("edit"):
            from . import edits
            parts = d["edit"].get("parts") or []
            d["edit"]["total"] = round(edits.total(parts), 2) if parts else 0.0
        return d

    # campaigns
    def add_campaign(self, name: str) -> int:
        now = time.time()
        with self._lock:
            cur = self.conn.execute("INSERT INTO campaigns(name, created_at, updated_at) VALUES (?,?,?)",
                                    (name, now, now))
            self.conn.commit()
            return int(cur.lastrowid)

    def update_campaign(self, cid: int, **fields) -> None:
        bad = set(fields) - CAMPAIGN_FIELDS
        if bad:
            raise ValueError(f"unknown campaign fields {bad}")
        for k in ("rules", "posting"):
            if k in fields and not isinstance(fields[k], str):
                fields[k] = json.dumps(fields[k])
        fields["updated_at"] = time.time()
        cols = ", ".join(f"{k} = ?" for k in fields)
        with self._lock:
            self.conn.execute(f"UPDATE campaigns SET {cols} WHERE id = ?", (*fields.values(), cid))
            self.conn.commit()

    def campaign(self, cid: int) -> dict | None:
        with self._lock:
            r = self.conn.execute("SELECT * FROM campaigns WHERE id = ?", (cid,)).fetchone()
        return self._campaign(r) if r else None

    def campaigns(self) -> list[dict]:
        with self._lock:
            rows = self.conn.execute("SELECT * FROM campaigns ORDER BY updated_at DESC").fetchall()
            counts = {r[0]: (r[1], r[2]) for r in self.conn.execute(
                "SELECT j.campaign_id, COUNT(DISTINCT j.id), COUNT(c.id) FROM jobs j "
                "LEFT JOIN clips c ON c.job_id = j.id GROUP BY j.campaign_id").fetchall()}
        out = []
        for r in rows:
            d = self._campaign(r)
            d["projects"], d["clips"] = counts.get(d["id"], (0, 0))
            out.append(d)
        return out

    def delete_campaign(self, cid: int) -> None:
        """Projects stay, they move to "No campaign"."""
        with self._lock:
            self.conn.execute("UPDATE jobs SET campaign_id = NULL WHERE campaign_id = ?", (cid,))
            self.conn.execute("DELETE FROM campaigns WHERE id = ?", (cid,))
            self.conn.commit()

    @staticmethod
    def _campaign(r: sqlite3.Row) -> dict:
        d = dict(r)
        d["rules"] = json.loads(d.get("rules") or "{}")
        try:
            d["posting"] = json.loads(d.get("posting") or "{}")
        except (TypeError, ValueError):
            d["posting"] = {}
        d["posting"] = {"account_ids": [int(x) for x in d["posting"].get("account_ids") or []],
                        "slots": list(d["posting"].get("slots") or [])}
        return d

    # remembered webcam boxes (split screen)
    def save_layout(self, key: str, cam: dict, split: float) -> None:
        with self._lock:
            self.conn.execute(
                "INSERT INTO layouts(key, cam, split, updated_at) VALUES (?,?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET cam = excluded.cam, split = excluded.split, "
                "updated_at = excluded.updated_at", (key, json.dumps(cam), split, time.time()))
            self.conn.commit()

    def layout(self, *keys: str) -> dict | None:
        """First remembered layout among keys (most specific first)."""
        with self._lock:
            for k in keys:
                r = self.conn.execute("SELECT cam, split FROM layouts WHERE key = ?", (k,)).fetchone()
                if r:
                    return {"cam": json.loads(r[0]), "split": r[1], "key": k}
        return None

    # social accounts
    def add_account(self, platform: str, name: str) -> int:
        with self._lock:
            cur = self.conn.execute("INSERT INTO accounts(platform, name, created_at) VALUES (?,?,?)",
                                    (platform, name, time.time()))
            self.conn.commit()
            return int(cur.lastrowid)

    def set_account_auth(self, aid: int, auth: dict | None, remote: dict | None = None) -> None:
        with self._lock:
            self.conn.execute("UPDATE accounts SET auth = ?, remote = ? WHERE id = ?",
                              (json.dumps(auth) if auth else None, json.dumps(remote) if remote else None, aid))
            self.conn.commit()

    def update_account_auth(self, aid: int, auth: dict) -> None:
        with self._lock:
            self.conn.execute("UPDATE accounts SET auth = ? WHERE id = ?", (json.dumps(auth), aid))
            self.conn.commit()

    @staticmethod
    def _account(r) -> dict:
        d = dict(r)
        for k in ("auth", "remote"):
            try:
                d[k] = json.loads(d.get(k) or "null")
            except (TypeError, ValueError):
                d[k] = None
        return d

    def rename_account(self, aid: int, name: str) -> None:
        with self._lock:
            self.conn.execute("UPDATE accounts SET name = ? WHERE id = ?", (name, aid))
            self.conn.execute("UPDATE posts SET account_name = ? WHERE account_id = ?", (name, aid))
            self.conn.commit()

    def account(self, aid: int) -> dict | None:
        with self._lock:
            r = self.conn.execute("SELECT * FROM accounts WHERE id = ?", (aid,)).fetchone()
        return self._account(r) if r else None

    def accounts(self) -> list[dict]:
        with self._lock:
            return [self._account(r) for r in self.conn.execute("SELECT * FROM accounts ORDER BY platform, id").fetchall()]

    def delete_account(self, aid: int) -> None:
        """Scheduled posts of the account go; posted ones (and their links) stay."""
        with self._lock:
            self.conn.execute("DELETE FROM posts WHERE account_id = ? AND status = 'scheduled'", (aid,))
            self.conn.execute("DELETE FROM accounts WHERE id = ?", (aid,))
            self.conn.commit()

    # posting queue
    def add_post(self, clip_id: int, account: dict, due_at: float) -> int:
        now = time.time()
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO posts(clip_id, account_id, account_name, platform, due_at, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?)", (clip_id, account["id"], account["name"], account["platform"], due_at, now, now))
            self.conn.commit()
            return int(cur.lastrowid)

    def update_post(self, pid: int, **fields) -> None:
        bad = set(fields) - POST_FIELDS
        if bad:
            raise ValueError(f"unknown post fields {bad}")
        fields["updated_at"] = time.time()
        cols = ", ".join(f"{k} = ?" for k in fields)
        with self._lock:
            self.conn.execute(f"UPDATE posts SET {cols} WHERE id = ?", (*fields.values(), pid))
            self.conn.commit()

    def delete_post(self, pid: int) -> None:
        with self._lock:
            self.conn.execute("DELETE FROM posts WHERE id = ?", (pid,))
            self.conn.commit()

    POST_SELECT = ("SELECT p.*, c.title AS clip_title, c.job_id, c.score, c.status AS clip_status, "
                   "j.title AS job_title, j.campaign_id, cp.name AS campaign_name FROM posts p "
                   "JOIN clips c ON c.id = p.clip_id JOIN jobs j ON j.id = c.job_id "
                   "LEFT JOIN campaigns cp ON cp.id = j.campaign_id ")

    def post(self, pid: int) -> dict | None:
        with self._lock:
            r = self.conn.execute(self.POST_SELECT + "WHERE p.id = ?", (pid,)).fetchone()
        return dict(r) if r else None

    def posts(self, campaign_id: int | None = None, clip_id: int | None = None,
              status: str | None = None, any_campaign: bool = True) -> list[dict]:
        where, args = [], []
        if clip_id is not None:
            where.append("p.clip_id = ?"); args.append(clip_id)
        if status:
            where.append("p.status = ?"); args.append(status)
        if campaign_id is not None:
            where.append("j.campaign_id = ?"); args.append(campaign_id)
        elif not any_campaign:
            where.append("(j.campaign_id IS NULL OR cp.id IS NULL)")
        q = self.POST_SELECT + (("WHERE " + " AND ".join(where)) if where else "") + " ORDER BY p.due_at, p.id"
        with self._lock:
            return [dict(r) for r in self.conn.execute(q, args).fetchall()]
