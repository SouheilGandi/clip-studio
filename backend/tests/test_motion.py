import subprocess

import numpy as np
from fastapi.testclient import TestClient

from clipstudio import api, engine, motion, styles
from clipstudio.ai import router
from test_layout import _pixel, _wait_clips


def test_auto_punches_pick_loud_moments_and_snap_to_words():
    hop = 0.05
    db = np.full(400, -30.0)            # 20 s of steady talking
    for t, level in ((4.0, -6.0), (4.6, -9.0), (11.0, -8.0), (15.5, -8.0)):  # shouts (4.6 is too close to 4.0)
        db[round(t / hop)] = level
    words = [{"w": "no", "s": 3.95, "e": 4.3}, {"w": "way", "s": 10.9, "e": 11.3}]
    pts = motion.auto_punches(db, 0.0, 20.0, words, "strong")
    assert pts[:2] == [3.95, 10.9] and 15.5 in pts and 4.6 not in pts
    assert motion.auto_punches(db, 0.0, 20.0, words, "off") == []
    # flat audio: sentence starts instead
    flat = motion.auto_punches(np.full(400, -30.0), 0.0, 20.0,
                               [{"w": "Hi.", "s": 1.0, "e": 1.4}, {"w": "So", "s": 6.0, "e": 6.3}], "subtle")
    assert flat == [1.0, 6.0]
    assert motion.clean_punches([3, "x", 1.234, 3]) == [1.23, 3.0] and motion.clean_punches(None) is None


def test_style_keys_and_music_choice(tmp_path):
    st = styles.clean_style({"motion": "wild", "sfx": "pop", "sfx_volume": 400, "music": "../../a.mp3",
                             "music_duck": 0})
    assert st == {"motion": "off", "sfx": "pop", "sfx_volume": 100, "music": "a.mp3", "music_duck": False}
    assert motion.pick_music("random", tmp_path, 1) is None
    for n in ("b.mp3", "a.wav", "notes.txt"):
        (tmp_path / n).write_bytes(b"x")
    assert motion.music_files(tmp_path) == ["a.wav", "b.mp3"]
    assert motion.pick_music("random", tmp_path, 7) == motion.pick_music("random", tmp_path, 7)
    assert motion.pick_music("gone.mp3", tmp_path, 1) is None and motion.pick_music("", tmp_path, 1) is None


def _tone_level(path, freq, t0=0.0, dur=None):
    """Strength of a frequency in a file's audio."""
    cmd = ["ffmpeg", "-v", "error", "-ss", str(t0), "-i", str(path)]
    if dur:
        cmd += ["-t", str(dur)]
    pcm = subprocess.run([*cmd, "-vn", "-ac", "1", "-ar", "8000", "-f", "s16le", "-"],
                         capture_output=True, check=True).stdout
    x = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x))))
    f = np.fft.rfftfreq(len(x), 1 / 8000)
    return float(spec[(f > freq - 5) & (f < freq + 5)].max() / (spec.max() or 1))


def test_zoom_punches_sfx_and_music_on_export(tmp_path, sample_video, monkeypatch):
    from conftest import FAKE_SEGS
    monkeypatch.setattr(engine, "transcribe", lambda *a, **k: (FAKE_SEGS, 12.0, "en", "cpu"))
    monkeypatch.setattr(router.PROVIDERS["claude"], "available", lambda s: (True, "fake"))
    monkeypatch.setattr(router.PROVIDERS["claude"], "complete", lambda p, s:
                        '[{"start": 0, "end": 10, "title": "", "score": 50}]')
    song = tmp_path / "song.wav"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=1200:duration=4",
                    str(song)], check=True)
    app = api.create_app(home=tmp_path / "home")
    with TestClient(app) as client:
        client.put("/settings", json={"work_dir": str(tmp_path / "work"),
                                      "render": {"preset": "ultrafast", "mode": "center", "captions": False,
                                                 "title": False, "pad": 0}})
        jid = client.post("/jobs", json={"sources": [str(sample_video)]}).json()["ids"][0]
        clip = _wait_clips(client, jid)[0]
        cid = clip["id"]
        plain = tmp_path / "plain.mp4"
        plain.write_bytes(open(clip["path"], "rb").read())
        # sound effects and music files for the editor
        assert client.get("/sfx/whoosh.wav").status_code == 200
        assert client.get("/sfx/nope.wav").status_code == 404
        assert client.get("/music").json()["files"] == []
        assert client.post("/music", json={"path": str(tmp_path / "missing.mp3")}).status_code == 409
        assert client.post("/music", json={"path": str(song)}).json() == {"file": "song.wav"}
        assert client.get("/music/file/song.wav").status_code == 200
        # automatic punches: the test tone is flat, so they land on sentence starts
        auto = client.post(f"/clips/{cid}/punches", json={"mode": "strong"}).json()["punches"]
        assert auto and all(0.5 <= p <= 10 for p in auto)
        assert client.post(f"/clips/{cid}/punches", json={"mode": "off"}).json()["punches"] == []
        r = client.patch(f"/clips/{cid}", json={"render": True,
            "style": {"motion": "strong", "sfx": "impact", "music": "random", "music_volume": 100,
                      "music_duck": False},
            "layout": {"mode": "center", "punches": [2.0]}})
        assert r.status_code == 200, r.text
        clip = _wait_clips(client, jid)[0]
        assert clip["status"] == "ready", clip
        look = client.get(f"/clips/{cid}/look").json()
        assert look["layout"]["punches"] == [2.0] and look["music_file"] == "song.wav"
        assert 9.5 < engine.probe_duration(clip["path"]) < 10.5
        # zoomed in at 2.5 s (the left edge shows another part of the test pattern), not at 1 s
        assert _pixel(clip["path"], 80, 100, t=1.0) == _pixel(plain, 80, 100, t=1.0)
        assert _pixel(clip["path"], 80, 100, t=2.6) != _pixel(plain, 80, 100, t=2.6)
        # music is mixed in (1200 Hz next to the 440 Hz test tone), and loops past its 4 s
        assert _tone_level(clip["path"], 1200, 5, 3) > 0.2
        assert _tone_level(plain, 1200, 5, 3) < 0.05
