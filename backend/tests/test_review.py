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


def test_edit_clip_saves_without_render_then_export_rebuilds(done_job, tmp_path):
    client, jid = done_job
    clip = client.get(f"/jobs/{jid}").json()["clips"][0]
    client.post(f"/clips/{clip['id']}/approve")
    r = client.patch(f"/clips/{clip['id']}", json={"start": 2, "end": 9, "title": "Live edit"})
    assert r.status_code == 200
    c = r.json()
    assert c["status"] == "approved" and c["needs_render"] == 1 and c["path"] == clip["path"]
    # export rebuilds the changed clip first and keeps it approved
    out = client.post("/export", json={"job_id": jid, "write_posts": False}).json()
    assert out["count"] == 1 and out["rendered"] == 1
    c = client.get(f"/jobs/{jid}").json()["clips"][0]
    assert c["status"] == "approved" and c["needs_render"] == 0 and c["path"].endswith("01_Live_edit.mp4")
    assert 6.5 < engine.probe_duration(c["path"]) < 8.0


def test_edit_clip_rerenders_with_new_range_and_name(done_job):
    client, jid = done_job
    clip = client.get(f"/jobs/{jid}").json()["clips"][0]
    r = client.patch(f"/clips/{clip['id']}", json={"start": 2, "end": 9, "title": "New hook", "render": True})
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
    seen = {"prompt": ""}

    def fake(prompt, s):
        seen["prompt"] += prompt
        return '[{"start": 1, "end": 4.5, "title": "Overlap"}, {"start": 6, "end": 11, "title": "Fresh"}]'

    monkeypatch.setattr(router.PROVIDERS["claude"], "complete", fake)
    client.put("/settings", json={"picker": "smart"})  # scan + rank + critic, all answered by `fake`
    assert client.post(f"/jobs/{jid}/pick-more", json={"count": 2}).status_code == 200
    job = _wait(lambda: (j := client.get(f"/jobs/{jid}").json())["status"] == "done"
                and len(j["clips"]) == 2 and all(c["status"] == "ready" for c in j["clips"]) and j)
    assert [c["title"] for c in job["clips"]] == ["First", "Fresh"]
    assert "0.5-5.0" in seen["prompt"] and "You are scouting" in seen["prompt"]
    assert "more clips added" in job["message"]


def test_source_and_transcript(done_job):
    client, jid = done_job
    r = client.get(f"/jobs/{jid}/source", headers={"Range": "bytes=0-99"})
    assert r.status_code == 206 and len(r.content) == 100
    t = client.get(f"/jobs/{jid}/transcript").json()
    assert t[0]["text"].startswith("Nobody") and "words" not in t[0]


def test_campaign_clip_list_and_thumbnail(done_job):
    client, jid = done_job
    clips = client.get("/clips").json()  # projects without a campaign
    assert client.get(f"/clips/{clips[0]['id']}").json()["job_id"] == jid
    assert client.get("/clips/99999").status_code == 404
    assert [c["job_id"] for c in clips] == [jid] and clips[0]["job_title"]
    r = client.get(f"/clips/{clips[0]['id']}/thumb")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and r.content[:2] == b"\xff\xd8"
    cid = client.post("/campaigns", json={"name": "C"}).json()["id"]
    assert client.get(f"/clips?campaign_id={cid}").json() == []
    client.patch(f"/jobs/{jid}", json={"campaign_id": cid})
    assert len(client.get(f"/clips?campaign_id={cid}").json()) == 1
    assert client.get("/clips").json() == []


def test_export_selected_clips_only(done_job):
    client, jid = done_job
    cid = client.get(f"/jobs/{jid}").json()["clips"][0]["id"]  # ready, not approved
    out = client.post("/export", json={"clip_ids": [cid], "write_posts": False}).json()
    assert out["count"] == 1


def test_ai_hook_titles_and_caption_cleanup(done_job, monkeypatch):
    client, jid = done_job
    cid = client.get(f"/jobs/{jid}").json()["clips"][0]["id"]
    monkeypatch.setattr(router.PROVIDERS["claude"], "complete",
                        lambda p, s: '["Nobody tells you this", "I lost it all", "Money secret?", "extra"]')
    assert client.post(f"/clips/{cid}/suggest-titles").json()["titles"] == [
        "Nobody tells you this", "I lost it all", "Money secret?"]
    lines = [{"s": 0.5, "e": 2, "text": "nobody tell you"}, {"s": 2, "e": 4, "text": "this about mony"}]
    monkeypatch.setattr(router.PROVIDERS["claude"], "complete",
                        lambda p, s: '["Nobody tells you", "this about money."]')
    out = client.post(f"/clips/{cid}/clean-captions", json={"captions": lines}).json()["captions"]
    assert [l["text"] for l in out] == ["Nobody tells you", "this about money."] and out[1]["s"] == 2
    # wrong line count from the AI is refused, nothing changes
    monkeypatch.setattr(router.PROVIDERS["claude"], "complete", lambda p, s: '["just one"]')
    assert client.post(f"/clips/{cid}/clean-captions", json={"captions": lines}).status_code == 409
