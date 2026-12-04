import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture(scope="session")
def sample_video(tmp_path_factory) -> Path:
    """12 s 1280x720 test video with a tone, made with ffmpeg."""
    p = tmp_path_factory.mktemp("media") / "Sample Talk.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error",
                    "-f", "lavfi", "-i", "testsrc=size=1280x720:rate=25:duration=12",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=12",
                    "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", str(p)],
                   check=True)
    return p


FAKE_SEGS = [
    {"s": 0.5, "e": 4.0, "text": "Nobody tells you this about money.",
     "words": [{"w": w, "s": 0.5 + i * 0.5, "e": 0.9 + i * 0.5}
               for i, w in enumerate("Nobody tells you this about money.".split())]},
    {"s": 4.5, "e": 9.5, "text": "I lost everything in one day, then rebuilt it.",
     "words": [{"w": w, "s": 4.5 + i * 0.5, "e": 4.9 + i * 0.5}
               for i, w in enumerate("I lost everything in one day, then rebuilt it.".split())]},
]


@pytest.fixture(autouse=True)
def classic_picker_by_default(monkeypatch):
    """Most tests fake the AI with one fixed answer and check exact clip ranges, so they run the
    classic one-prompt picker. Smart-picker tests switch it on with {"picker": "smart"}."""
    from clipstudio import settings
    real = settings.defaults
    monkeypatch.setattr(settings, "defaults", lambda: {**real(), "picker": "classic"})
    monkeypatch.setenv("CLIPSTUDIO_NO_WARM", "1")  # no background preview encodes racing tmp folders
