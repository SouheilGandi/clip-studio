import time

import pytest
from fastapi.testclient import TestClient

from clipstudio import api, engine
from clipstudio.ai import router


def _wait(fn, timeout=90):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.3)
    raise AssertionError("timed out")


@pytest.fixture()
def done_job(tmp_path, sample_video, monkeypatch):
    from conftest import FAKE_SEGS
    monkeypatch.setattr(engine, "transcribe", lambda *a, **k: (FAKE_SEGS, 12.0, "en", "cpu"))
    monkeypatch.setattr(router.PROVIDERS["claude"], "available", lambda s: (True, "fake"))
    monkeypatch.setattr(router.PROVIDERS["claude"], "complete",
                        lambda p, s: '[{"start": 0.5, "end": 5, "title": "First"}]')
    app = api.create_app(home=tmp_path / "home")
    with TestClient(app) as client:
        client.put("/settings", json={"work_dir": str(tmp_path / "work"),
                                      "render": {"preset": "ultrafast", "mode": "center"}})
        jid = client.post("/jobs", json={"sources": [str(sample_video)]}).json()["ids"][0]
        _wait(lambda: client.get(f"/jobs/{jid}").json()["status"] == "done")
        yield client, jid


def test_approve_reject_reset(done_job):
    client, jid = done_job
    cid = client.get(f"/jobs/{jid}").json()["clips"][0]["id"]
    for action, status in [("approve", "approved"), ("reject", "rejected"), ("reset", "ready")]:
        assert client.post(f"/clips/{cid}/{action}").status_code == 200
        assert client.get(f"/jobs/{jid}").json()["clips"][0]["status"] == status
    assert client.post(f"/clips/{cid}/explode").status_code == 404


def test_edit_clip_rerenders_with_new_range_and_name(done_job):
    client, jid = done_job
    clip = client.get(f"/jobs/{jid}").json()["clips"][0]
    r = client.patch(f"/clips/{clip['id']}", json={"start": 2, "end": 9, "title": "New hook"})
    assert r.status_code == 200 and r.json()["status"] == "rendering"
    c = _wait(lambda: next((c for c in client.get(f"/jobs/{jid}").json()["clips"] if c["status"] == "ready"), None))
    assert c["path"].endswith("01_New_hook.mp4")
    assert 6.5 < engine.probe_duration(c["path"]) < 8.0
    assert not (__import__("pathlib").Path(clip["path"]).exists())  # old file removed
    assert client.patch(f"/clips/{clip['id']}", json={"start": 5, "end": 5.5}).status_code == 409


def test_add_own_clip_from_timeline(done_job):
    client, jid = done_job
    r = client.post(f"/jobs/{jid}/clips", json={"start": 6, "end": 11, "title": "Mine"})
    assert r.status_code == 200 and r.json()["idx"] == 2
    _wait(lambda: all(c["status"] == "ready" for c in client.get(f"/jobs/{jid}").json()["clips"]))


def test_pick_more_avoids_existing_ranges(done_job, monkeypatch):
    client, jid = done_job
    seen = {}

    def fake(prompt, s):
        seen["prompt"] = prompt
        return '[{"start": 1, "end": 4.5, "title": "Overlap"}, {"start": 6, "end": 11, "title": "Fresh"}]'

    monkeypatch.setattr(router.PROVIDERS["claude"], "complete", fake)
    assert client.post(f"/jobs/{jid}/pick-more", json={"count": 2}).status_code == 200
    job = _wait(lambda: (j := client.get(f"/jobs/{jid}").json())["status"] == "done"
                and len(j["clips"]) == 2 and all(c["status"] == "ready" for c in j["clips"]) and j)
    assert [c["title"] for c in job["clips"]] == ["First", "Fresh"]
    assert "0.5-5.0" in seen["prompt"]
    assert "more clips added" in job["message"]


def test_source_and_transcript(done_job):
    client, jid = done_job
    r = client.get(f"/jobs/{jid}/source", headers={"Range": "bytes=0-99"})
    assert r.status_code == 206 and len(r.content) == 100
    t = client.get(f"/jobs/{jid}/transcript").json()
    assert t[0]["text"].startswith("Nobody") and "words" not in t[0]
