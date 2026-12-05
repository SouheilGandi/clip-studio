import time

from fastapi.testclient import TestClient

from clipstudio import api, engine
from clipstudio.ai import router


def _wait(client, jid, statuses=("done", "failed", "cancelled"), timeout=120):
    end = time.time() + timeout
    while time.time() < end:
        job = client.get(f"/jobs/{jid}").json()
        if job["status"] in statuses:
            return job
        time.sleep(0.3)
    raise AssertionError(f"job stuck: {job}")


def test_full_job_local_file(tmp_path, sample_video, monkeypatch):
    from conftest import FAKE_SEGS
    monkeypatch.setattr(engine, "transcribe",
                        lambda *a, **k: (FAKE_SEGS, 12.0, "en", "cpu"))
    monkeypatch.setattr(router.PROVIDERS["claude"], "available", lambda s: (True, "fake"))
    monkeypatch.setattr(router.PROVIDERS["claude"], "complete", lambda p, s:
                        '[{"start": 0.5, "end": 5, "title": "Money secret"},'
                        ' {"start": 4.5, "end": 11.5, "title": "Lost it all"}]')
    app = api.create_app(home=tmp_path / "home")
    with TestClient(app) as client:
        client.put("/settings", json={"work_dir": str(tmp_path / "work"),
                                      "render": {"preset": "ultrafast", "mode": "center"},
                                      "gemini_api_key": "secret-key-1234", "picker": "classic"})
        s = client.get("/settings").json()
        assert s["gemini_api_key"].endswith("1234") and "secret" not in s["gemini_api_key"]
        with client.websocket_connect("/ws") as ws:
            jid = client.post("/jobs", json={"sources": [str(sample_video)]}).json()["ids"][0]
            first = ws.receive_json()
            assert first["type"] == "job" and first["job"]["id"] == jid
        job = _wait(client, jid)
        assert job["status"] == "done", job
        assert job["provider"] == "claude" and job["title"] == "Sample Talk"
        assert [c["status"] for c in job["clips"]] == ["ready", "ready"]
        r = client.get(f"/clips/{job['clips'][0]['id']}/video")
        assert r.status_code == 200 and len(r.content) > 10_000
        # masked key sent back unchanged keeps the real key
        client.put("/settings", json={"gemini_api_key": s["gemini_api_key"]})
        assert app.state.settings.get()["gemini_api_key"] == "secret-key-1234"


def test_failed_pick_then_retry_reuses_transcript(tmp_path, sample_video, monkeypatch):
    from conftest import FAKE_SEGS
    calls = {"transcribe": 0}

    def fake_transcribe(*a, **k):
        calls["transcribe"] += 1
        return FAKE_SEGS, 12.0, "en", "cpu"

    monkeypatch.setattr(engine, "transcribe", fake_transcribe)
    monkeypatch.setattr(router.PROVIDERS["claude"], "available", lambda s: (False, "not installed"))
    app = api.create_app(home=tmp_path / "home")
    with TestClient(app) as client:
        client.put("/settings", json={"work_dir": str(tmp_path / "work"), "render": {"preset": "ultrafast"}})
        jid = client.post("/jobs", json={"sources": [str(sample_video)]}).json()["ids"][0]
        job = _wait(client, jid)
        assert job["status"] == "failed" and "no AI provider" in job["error"]
        monkeypatch.setattr(router.PROVIDERS["gemini"], "available", lambda s: (True, "fake"))
        monkeypatch.setattr(router.PROVIDERS["gemini"], "complete",
                            lambda p, s: '[{"start": 1, "end": 6, "title": "Retry works"}]')
        client.post(f"/jobs/{jid}/retry")
        job = _wait(client, jid)
        assert job["status"] == "done" and job["provider"] == "gemini"
        assert calls["transcribe"] == 1


def test_cancel_queued_job(tmp_path, sample_video):
    app = api.create_app(home=tmp_path / "home", start_queue=False)
    with TestClient(app) as client:
        app.state.queue.pool.shutdown(wait=True)  # nothing runs: job stays queued
        jid = app.state.db.add_job(str(sample_video), {})
        client.post(f"/jobs/{jid}/cancel")
        assert client.get(f"/jobs/{jid}").json()["status"] == "cancelled"
        assert client.delete(f"/jobs/{jid}").status_code == 200


def test_app_quit_asks_backend_to_exit(tmp_path, monkeypatch):
    called = []
    monkeypatch.setattr(api, "_exit_soon", lambda: called.append(True))
    with TestClient(api.create_app(home=tmp_path / "home")) as client:
        assert client.post("/app/quit").json() == {"ok": True}
    assert called == [True]


def test_cancel_stuck_job_right_away(tmp_path):
    """A job left "downloading" with nothing working on it (e.g. after a crash) cancels at once."""
    app = api.create_app(home=tmp_path / "home", start_queue=False)
    with TestClient(app) as client:
        jid = app.state.db.add_job("https://example.com/v", {})
        app.state.db.update_job(jid, status="downloading")
        client.post(f"/jobs/{jid}/cancel")
        assert client.get(f"/jobs/{jid}").json()["status"] == "cancelled"


def test_retry_keeps_finished_clips_and_their_posts(tmp_path, sample_video, monkeypatch):
    """Retry / resume after a restart renders only unfinished clips: approved clips, edits and
    posts are never wiped (they used to be deleted and re-created from picks.json)."""
    from conftest import FAKE_SEGS
    monkeypatch.setattr(engine, "transcribe", lambda *a, **k: (FAKE_SEGS, 12.0, "en", "cpu"))
    monkeypatch.setattr(router.PROVIDERS["claude"], "available", lambda s: (True, "fake"))
    monkeypatch.setattr(router.PROVIDERS["claude"], "complete", lambda p, s:
                        '[{"start": 0.5, "end": 5, "title": "One"}, {"start": 5.5, "end": 11, "title": "Two"}]')
    app = api.create_app(home=tmp_path / "home")
    with TestClient(app) as client:
        client.put("/settings", json={"work_dir": str(tmp_path / "work"), "picker": "classic",
                                      "render": {"preset": "ultrafast", "mode": "center"}})
        jid = client.post("/jobs", json={"sources": [str(sample_video)]}).json()["ids"][0]
        job = _wait(client, jid)
        assert job["status"] == "done", job
        first, second = job["clips"]
        db = app.state.db
        db.update_clip(first["id"], status="approved")
        db.update_clip(second["id"], status="failed")
        db.update_job(jid, status="failed")
        client.post(f"/jobs/{jid}/retry")
        job = _wait(client, jid)
        assert job["status"] == "done", job
        ids = [c["id"] for c in job["clips"]]
        assert ids == [first["id"], second["id"]]
        assert [c["status"] for c in job["clips"]] == ["approved", "ready"]


def test_foreign_websites_cannot_call_the_api(tmp_path):
    with TestClient(api.create_app(home=tmp_path / "home", start_queue=False)) as client:
        assert client.get("/health", headers={"Origin": "https://evil.example"}).status_code == 403
        assert client.post("/app/quit", headers={"Origin": "https://evil.example"}).status_code == 403
        for ok in ("null", "file://", "http://localhost:5173", "http://127.0.0.1:8765"):
            assert client.get("/health", headers={"Origin": ok}).status_code == 200, ok
        assert client.get("/health").status_code == 200  # no Origin: update.ps1, curl


def test_youtube_callback_escapes_error_text(tmp_path):
    with TestClient(api.create_app(home=tmp_path / "home", start_queue=False)) as client:
        r = client.get("/oauth/youtube/callback", params={"error": "<script>alert(1)</script>"})
        assert "<script>" not in r.text and "&lt;script&gt;" in r.text
