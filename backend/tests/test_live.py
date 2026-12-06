"""Live streams: link detection, stream format choice, the recorder, and a whole live job
(a local video read at play speed stands in for the stream)."""
import functools
import json
import subprocess
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from clipstudio import api, engine
from clipstudio.ai import picker, router
from clipstudio.live import chat as live_chat
from clipstudio.live import stream
from clipstudio.live.links import LiveTarget, live_target
from clipstudio.live.recorder import Recorder


def test_live_target():
    assert live_target("https://kick.com/xQc") == LiveTarget("kick", "xqc")
    assert live_target("kick.com/some_streamer/") == LiveTarget("kick", "some_streamer")
    assert live_target("https://www.twitch.tv/Shroud?ref=x") == LiveTarget("twitch", "shroud")
    assert live_target("https://m.twitch.tv/shroud") == LiveTarget("twitch", "shroud")
    for not_live in ("https://www.twitch.tv/videos/2300000000", "https://kick.com/xqc/videos/abc-123",
                     "https://kick.com/xqc/clips/clip_1", "https://www.twitch.tv/directory",
                     "https://kick.com/categories", "https://youtu.be/x", r"C:\videos\a.mp4", ""):
        assert live_target(not_live) is None, not_live


def test_pick_format_sharpest_with_sound_under_cap():
    info = {"formats": [
        {"url": "a", "protocol": "m3u8_native", "vcodec": "none", "acodec": "aac", "height": None},  # audio only
        {"url": "b", "protocol": "m3u8_native", "vcodec": "avc1", "acodec": "aac", "height": 480},
        {"url": "c", "protocol": "m3u8_native", "vcodec": "avc1", "acodec": "aac", "height": 1080, "fps": 60},
        {"url": "d", "protocol": "m3u8_native", "vcodec": "avc1", "acodec": "aac", "height": 1440},
    ]}
    assert stream.pick_format(info, 1080)["url"] == "c"
    assert stream.pick_format(info, 360)["url"] == "d"  # nothing small enough: the sharpest there is


def test_resolve_offline_and_live(monkeypatch):
    class R:
        def __init__(self, rc, out="", err=""):
            self.returncode, self.stdout, self.stderr = rc, out, err
    monkeypatch.setattr(stream.subprocess, "run", lambda *a, **k: R(1, err="ERROR: [kick] xqc: The channel is not currently live"))
    assert stream.resolve("https://kick.com/xqc") is None
    monkeypatch.setattr(stream.subprocess, "run", lambda *a, **k: R(1, err="ERROR: Unable to download: <urlopen error timed out>"))
    with pytest.raises(stream.StreamError):
        stream.resolve("https://kick.com/xqc")
    out = json.dumps({"is_live": True, "title": "big stream", "channel": "XQC", "formats": [
        {"url": "https://x/1080.m3u8", "protocol": "m3u8_native", "vcodec": "avc1", "acodec": "aac", "height": 1080}]})
    monkeypatch.setattr(stream.subprocess, "run", lambda *a, **k: R(0, out=out))
    info = stream.resolve("https://kick.com/xqc")
    assert info.url == "https://x/1080.m3u8" and info.title == "big stream" and info.channel == "XQC"


def _video(path: Path, seconds: int) -> Path:
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"testsrc=size=640x360:rate=25:duration={seconds}",
                    "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}", "-c:v", "libx264", "-g", "25",
                    "-preset", "ultrafast", "-c:a", "aac", "-shortest", str(path)], check=True)
    return path


def test_recorder_records_and_continues_after_a_drop(tmp_path):
    vid = _video(tmp_path / "stream.mp4", 6)
    info = stream.StreamInfo(str(vid), {}, "t", "c", 360)
    answers = [info, None]  # after the first run ends: live again once (a "drop"), then offline

    def resolve():
        return answers.pop(0) if answers else None
    wd = tmp_path / "wd"
    wd.mkdir()
    rec = Recorder(wd, resolve, first=info, segment_s=2, end_checks=1, check_wait_s=0.1, realtime_input=True).start()
    assert rec.ended.wait(60)
    rec.join()
    assert rec.drops == 1 and rec.end_reason == "the live ended"
    assert 11 <= rec.recorded <= 13.5, rec.recorded
    # one continuous video: the second run comes right after the first
    assert abs(engine.probe_duration(wd / "source.ts") - rec.recorded) < 1.0
    assert not list((wd / "rec").glob("*.ts"))
    t0 = rec.timeline[0][0]
    assert rec.video_time(t0 + 1) == pytest.approx(1, abs=0.01)
    # a restart picks up the saved state
    assert Recorder(wd, resolve).recorded == rec.recorded


def test_live_job_clips_each_part(tmp_path, monkeypatch):
    from clipstudio.worker import live as live_worker
    vid = _video(tmp_path / "stream.mp4", 12)
    calls = {"resolve": 0, "transcribe": [], "ai": 0}

    def fake_resolve(url, max_height=1080, timeout=90):
        calls["resolve"] += 1
        if calls["resolve"] == 1:
            return None  # offline at first: the job waits
        return stream.StreamInfo(str(vid), {}, "Big stream", "Streamer", 360) if calls["resolve"] == 2 else None
    monkeypatch.setattr(stream, "resolve", fake_resolve)
    monkeypatch.setattr(live_worker, "Recorder", functools.partial(Recorder, segment_s=2, end_checks=1,
                                                                   check_wait_s=0.1, realtime_input=True))
    monkeypatch.setattr(live_worker, "live_opts", lambda s: {"chunk_s": 4, "per_chunk": 3, "min_score": 55,
                                                            "max_s": 3600, "check_s": 0.2, "wait_s": 60,
                                                            "max_height": 1080})

    class NoChat:
        connected = False

        def __init__(self, *a):
            pass

        def start(self):
            return self

        def stop(self):
            pass

        def take(self):
            return []
    monkeypatch.setattr(live_chat, "Chat", NoChat)

    def fake_transcribe(wav, *a, **k):
        d = engine.probe_duration(wav)
        calls["transcribe"].append(round(d))
        words = [{"w": w, "s": 0.2 + i * 0.4, "e": 0.5 + i * 0.4} for i, w in enumerate("this part is so good".split())]
        return [{"s": 0.2, "e": 2.2, "text": "this part is so good", "words": words}], d, "en", "cpu"
    monkeypatch.setattr(engine, "transcribe", fake_transcribe)

    def fake_ai(prompt, s):
        calls["ai"] += 1
        a = 4.0 * (calls["ai"] - 1)
        return json.dumps([{"start": a + 0.2, "end": a + 3.5, "title": f"Moment {calls['ai']}"}])
    monkeypatch.setattr(router.PROVIDERS["claude"], "available", lambda s: (True, "fake"))
    monkeypatch.setattr(router.PROVIDERS["claude"], "complete", fake_ai)

    app = api.create_app(home=tmp_path / "home")
    with TestClient(app) as client:
        client.put("/settings", json={"work_dir": str(tmp_path / "work"), "picker": "classic",
                                      "render": {"preset": "ultrafast", "mode": "center"}})
        jid = client.post("/jobs", json={"sources": ["https://kick.com/streamer"]}).json()["ids"][0]
        job = client.get(f"/jobs/{jid}").json()
        assert job["options"]["live"] == {"platform": "kick", "channel": "streamer"} or \
            job["options"]["live"]["channel"] == "streamer"
        seen = set()
        end = time.time() + 120
        while time.time() < end:
            job = client.get(f"/jobs/{jid}").json()
            seen.add(job["status"])
            if job["status"] in ("done", "failed", "cancelled"):
                break
            time.sleep(0.2)
        assert job["status"] == "done", job
        assert {"waiting", "live"} <= seen
        assert "Big stream" in job["title"] and job["channel"] == "Streamer"
        assert calls["transcribe"][:2] == [4, 4]   # parts of 4 s each, cut from the recording
        assert len(job["clips"]) >= 2 and all(c["status"] == "ready" for c in job["clips"])
        assert job["clips"][1]["start"] == pytest.approx(4.2, abs=0.6)
        wd = Path(job["workdir"])
        assert (wd / "source.mp4").exists() and not (wd / "source.ts").exists()
        segs = json.loads((wd / "transcript.json").read_text())
        assert [round(g["s"]) for g in segs][:2] == [0, 4]  # times moved to where each part is
        assert job["options"]["live"]["state"] == "ended"
        assert 11 <= job["duration"] <= 13.5


def test_stop_live_refuses_normal_jobs(tmp_path):
    app = api.create_app(home=tmp_path / "home")
    with TestClient(app) as client:
        client.put("/settings", json={"work_dir": str(tmp_path / "work")})
        r = client.post("/jobs/999/live/stop")
        assert r.status_code == 400


def test_picker_span_scans_only_that_part(monkeypatch):
    seen = []

    def ask(prompt, settings, parse=None, tier=""):
        seen.append(prompt)
        raise RuntimeError("stop here")
    segs = [{"s": float(t), "e": float(t) + 5, "text": f"line {t}", "words": []} for t in range(0, 3600, 10)]
    with pytest.raises(picker.PickError):
        picker.pick(segs, 3600, {}, 3, 10, 60, [], "", None, "", ask=ask, span=(3000, 3600))
    assert len(set(seen)) == 1 and "line 3000" in seen[0] and "line 100\n" not in seen[0]


def test_recorder_over_http_hls(tmp_path):
    """Real streams come over HTTP as HLS (with the reconnect options). On the laptop's ffmpeg 9.1,
    -reconnect_streamed made it retry forever at the end of every HLS piece of a real live and save
    nothing; older ffmpeg doesn't show that, but this keeps the HTTP path covered."""
    import http.server
    import threading
    hls = tmp_path / "hls"
    hls.mkdir()
    vid = _video(tmp_path / "v.mp4", 6)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(vid), "-c", "copy", "-f", "hls",
                    "-hls_time", "2", "-hls_list_size", "0", str(hls / "index.m3u8")], check=True)
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(hls))
    handler.log_message = lambda *a: None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        info = stream.StreamInfo(f"http://127.0.0.1:{srv.server_port}/index.m3u8", {"User-Agent": "test"}, "t", "c", 360)
        wd = tmp_path / "wd"
        wd.mkdir()
        rec = Recorder(wd, lambda: None, first=info, segment_s=2, end_checks=1, check_wait_s=0.1).start()
        assert rec.ended.wait(40), "ffmpeg never finished the stream"
        rec.join()
        assert 5 <= rec.recorded <= 7, rec.recorded
    finally:
        srv.shutdown()


def test_recorder_never_uses_reconnect_streamed(tmp_path):
    info = stream.StreamInfo("https://x/live.m3u8", {}, "t", "c", 1080)
    rec = Recorder(tmp_path, lambda: None)
    import clipstudio.live.recorder as r
    seen = {}
    real = r.subprocess.Popen
    r.subprocess.Popen = lambda cmd, **k: seen.setdefault("cmd", cmd) and (_ for _ in ()).throw(OSError("stop"))
    try:
        with pytest.raises(OSError):
            rec._ffmpeg(info)
    finally:
        r.subprocess.Popen = real
    assert "-reconnect_streamed" not in seen["cmd"] and "-reconnect_on_network_error" in seen["cmd"]


def test_kick_pusher_key_found_or_fallback(monkeypatch):
    answer = {"data": {"providers": [{"name": "pusher", "credentials": {"app_key": "abcdef0123456789abcd", "cluster": "us3"}}]}}
    assert stream._find_pusher(answer) == ("abcdef0123456789abcd", "us3")
    assert stream._find_pusher({"nothing": 1}) is None
    import yt_dlp
    monkeypatch.setattr(yt_dlp.YoutubeDL, "urlopen", lambda self, req: (_ for _ in ()).throw(OSError("offline")))
    assert stream.kick_pusher() == stream.KICK_PUSHER_FALLBACK
