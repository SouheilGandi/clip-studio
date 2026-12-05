"""Where a project's files live inside its work folder."""
from __future__ import annotations

from pathlib import Path


def source_video(workdir: Path | str | None) -> Path | None:
    """The project's downloaded/copied source video (source.mp4, source.mkv...), None if it is
    gone (cleaned up after export) or the project has no folder yet."""
    if not workdir:
        return None
    wd = Path(workdir)
    return next(wd.glob("source.*"), None) if wd.is_dir() else None


def job_source(job: dict | None) -> Path | None:
    """source_video of a job row."""
    return source_video((job or {}).get("workdir"))
