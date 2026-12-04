import time

from fastapi.testclient import TestClient

from clipstudio import api, problems


def test_problems_list_report_and_clear(tmp_path):
    app = api.create_app(home=tmp_path / "home", start_queue=False)
    db = app.state.db
    jid = db.add_job("https://example.com/v", {})
    db.update_job(jid, status="failed", error="download failed: 403", title="Some video")
    cid = db.add_clip(jid, 0, 10, "Hook")
    db.update_clip(cid, status="failed", error="ffmpeg exited 1")

    with TestClient(app) as client:
        client.post("/problems/report", json={"message": "TypeError: x is undefined", "detail": "at Grid"})
        try:
            raise ValueError("zoom broke")
        except ValueError:
            problems.note_exception("zoom punches", clip_id=cid)

        r = client.get("/problems").json()
        kinds = [i["kind"] for i in r["items"]]
        assert r["count"] == 4 and sorted(kinds) == ["clip", "error", "error", "video"]
        zoom = next(i for i in r["items"] if i["source"] == "zoom punches")
        assert "ValueError: zoom broke" in zoom["message"] and "Traceback" in zoom["detail"]
        assert zoom["ref"] == {"clip_id": cid}
        video = next(i for i in r["items"] if i["kind"] == "video")
        assert "Some video" in video["message"] and video["detail"] == "download failed: 403"
        times = [i["time"] for i in r["items"]]
        assert times == sorted(times, reverse=True)

        assert client.post("/problems/clear").json()["ok"]
        assert client.get("/problems").json()["count"] == 0

        time.sleep(0.01)
        db.update_clip(cid, status="failed", error="failed again")  # newer than the clear: shows up
        assert [i["kind"] for i in client.get("/problems").json()["items"]] == ["clip"]


def test_unexpected_api_error_is_recorded(tmp_path):
    app = api.create_app(home=tmp_path / "home", start_queue=False)

    @app.get("/boom")
    def boom():
        raise RuntimeError("kaboom")

    with TestClient(app, raise_server_exceptions=False) as client:
        r = client.get("/boom")
        assert r.status_code == 500 and "kaboom" in r.json()["detail"]
        items = client.get("/problems").json()["items"]
        assert items[0]["source"] == "api" and "GET /boom: RuntimeError: kaboom" in items[0]["message"]


def test_log_is_trimmed(tmp_path):
    log = problems.ProblemLog(tmp_path)
    for i in range(problems.MAX_LINES + 20):
        log.record("x", f"e{i}")
    items = log.logged()
    assert len(items) == problems.MAX_LINES and items[-1]["message"] == f"e{problems.MAX_LINES + 19}"


def test_traceback_joins_failed_video(tmp_path):
    app = api.create_app(home=tmp_path / "home", start_queue=False)
    db = app.state.db
    jid = db.add_job("https://example.com/v", {})
    try:
        raise OSError("disk full")
    except OSError:
        problems.note_trace(job_id=jid)
    db.update_job(jid, status="failed", error="OSError: disk full")
    with TestClient(app) as client:
        items = client.get("/problems").json()["items"]
        assert len(items) == 1 and items[0]["kind"] == "video"
        assert items[0]["detail"].startswith("OSError: disk full") and "Traceback" in items[0]["detail"]
