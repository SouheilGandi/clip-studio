"""User settings, stored as JSON next to the database (never inside the repo)."""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import threading
from dataclasses import asdict
from pathlib import Path

from .ai.gemini import DEFAULT_MODELS
from .engine import RenderOptions
from .posting import DEFAULT_SLOTS

SECRET_KEYS = {"gemini_api_key", "youtube_client_secret"}


def _old_homes() -> list[Path]:
    """Where earlier versions kept their data on Windows. AppData gets silently redirected
    for apps started from inside a packaged app (like Claude desktop), so there can be two copies."""
    out: list[Path] = []
    if os.environ.get("APPDATA"):
        out.append(Path(os.environ["APPDATA"]) / "ClipStudio")
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    out += sorted(Path(local).glob("Packages/*/LocalCache/Roaming/ClipStudio"))
    return out


def _migrate(home: Path, old: list[Path]) -> None:
    """First run in the new folder: copy over the old data folder with the most work in it."""
    if (home / "clipstudio.db").exists():
        return
    found = [d for d in old if (d / "clipstudio.db").is_file()]
    if not found:
        return
    best = max(found, key=lambda d: (_richness(d / "clipstudio.db"), (d / "clipstudio.db").stat().st_mtime))
    shutil.copytree(best, home, dirs_exist_ok=True)


def _richness(db: Path) -> tuple[int, int]:
    """(campaigns, clips) in a database, so the copy with the real work wins even if the
    other one was opened more recently."""
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            n = []
            for t in ("campaigns", "clips"):
                try:
                    n.append(con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0])
                except sqlite3.Error:
                    n.append(0)
            return n[0], n[1]
        finally:
            con.close()
    except sqlite3.Error:
        return 0, 0


def app_home() -> Path:
    """The data folder (database + settings). On Windows it is C:\\Users\\<you>\\ClipStudio, outside
    AppData, so the app sees the same data however it was started."""
    env = os.environ.get("CLIPSTUDIO_HOME")
    if env:
        p = Path(env)
        p.mkdir(parents=True, exist_ok=True)
        return p
    if os.name == "nt":
        p = Path.home() / "ClipStudio"
        p.mkdir(parents=True, exist_ok=True)
        _migrate(p, _old_homes())
        return p
    p = Path.home() / ".clipstudio"
    p.mkdir(parents=True, exist_ok=True)
    return p


def defaults() -> dict:
    return {
        "work_dir": str(Path.home() / "clipping-workflow" / "work"),
        "whisper_model": "small",
        "language": None,            # None = auto-detect; "en", "fr", "ar" ... to force
        "device": "auto",            # auto | cuda | cpu
        "max_height": 2160,          # sharpest download kept (a 9:16 crop of 1080p looks soft)
        "ai_order": ["claude", "gemini"],
        "claude_path": "",           # empty = find `claude` on PATH
        "claude_model": "",          # empty = Claude Code default
        "claude_effort": "low",      # thinking effort for small asks (titles, post texts, rules)
        "picker": "smart",           # smart (signals + two passes + scorecard + critic) | classic (one prompt)
        "claude_scan_model": "sonnet",  # fast model that skims 15-min chunks for candidates
        "claude_final_model": "sonnet",  # ranks, sets exact boundaries and critiques (opus = best, ~5x the usage)
        "claude_scan_effort": "low",     # thinking effort per stage: low | medium | high
        "claude_final_effort": "medium",
        "lean_ai_v1": True,
        "gemini_api_key": "",
        "gemini_models": list(DEFAULT_MODELS),
        "ai_timeout_s": 600,
        "num_picks": 5,
        "min_len": 20,
        "max_len": 60,
        "parallel_jobs": 2,
        "export_dir": "",            # empty = <work_dir>/exports
        "cleanup_days": 7,           # delete source videos this many days after export (0 = never)
        "live_chunk_min": 20,        # lives: clip the newest part every this many minutes
        "live_clips_per_chunk": 3,   # ... up to this many clips per part
        "live_min_score": 55,        # ... and only clips the AI scores at least this (0-100)
        "live_max_hours": 8,         # stop recording a live after this long (disk safety)
        "live_check_min": 2,         # offline channel: check this often whether it went live
        "live_wait_hours": 24,       # ... and give up after this long
        "live_max_height": 1080,     # sharpest live quality recorded
        "render": asdict(RenderOptions()),
        "layouts_v2": True,
        "post_slots": list(DEFAULT_SLOTS),
        "youtube_client_id": "",     # Google Cloud OAuth client (Desktop app) for YouTube uploads
        "youtube_client_secret": "",  # posting queue times (local), a campaign can override
    }


def mask(value: str) -> str:
    return ("•" * 8 + value[-4:]) if value else ""


class Settings:
    def __init__(self, path: Path | None = None):
        self.path = path or (app_home() / "settings.json")
        self._lock = threading.Lock()
        self._data = defaults()
        if self.path.exists():
            try:
                saved = json.loads(self.path.read_text(encoding="utf-8"))
                # layouts v2: Auto became the default; move people still on the old default to it
                if not saved.get("layouts_v2"):
                    if (saved.get("render") or {}).get("mode") == "face":
                        saved["render"]["mode"] = "auto"
                    saved["layouts_v2"] = True
                # lean AI: ranking moved from Opus to Sonnet by default to save plan usage
                if not saved.get("lean_ai_v1"):
                    if saved.get("claude_final_model") == "opus":
                        saved["claude_final_model"] = "sonnet"
                    saved["lean_ai_v1"] = True
                self._merge(saved)
            except (json.JSONDecodeError, OSError):
                pass

    def _merge(self, new: dict) -> None:
        base = defaults()
        for k, v in new.items():
            if k not in base:
                continue
            if k in SECRET_KEYS and isinstance(v, str) and v.startswith("•"):
                continue  # masked value sent back by the UI: keep the stored secret
            if k == "render" and isinstance(v, dict):
                self._data["render"] = {**self._data.get("render", {}), **v}
            else:
                self._data[k] = v

    def get(self) -> dict:
        with self._lock:
            return json.loads(json.dumps(self._data))

    def public(self) -> dict:
        d = self.get()
        for k in SECRET_KEYS:
            d[k] = mask(d.get(k) or "")
        return d

    def update(self, new: dict) -> dict:
        with self._lock:
            self._merge(new)
            # write then swap: a crash mid-write can't leave a broken file (which would reset
            # every setting, API keys included, to the defaults)
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self._data, indent=2), encoding="utf-8")
            tmp.replace(self.path)
        return self.public()
