import json
import time
from pathlib import Path

from fastapi.testclient import TestClient

from clipstudio import api, engine, publish
from clipstudio.ai import router


def _wait(client, jid, timeout=90):
    end = time.time() + timeout
    while time.time() < end:
        job = client.get(f"/jobs/{jid}").json()
        if job["status"] in ("done", "failed") and all(c["status"] not in ("rendering", "pending") for c in job["clips"]):
            return job
        time.sleep(0.3)
    raise AssertionError("stuck")


def test_cleanup_sources(tmp_path):
    wd = tmp_path / "0001_x"
    wd.mkdir()
    (wd / "source.mp4").write_bytes(b"x")
    (wd / "clip.mp4").write_bytes(b"x")
    jobs = [{"id": 1, "workdir": str(wd), "options": {"exported_at": time.time() - 8 * 86400}},
            {"id": 2, "workdir": str(wd), "options": {"exported_at": time.time()}}]
    assert publish.cleanup_sources(jobs, 7) == [1]
    assert not (wd / "source.mp4").exists() and (wd / "clip.mp4").exists()
    assert publish.cleanup_sources(jobs, 0) == []


def test_rule_check_post_texts_and_export(tmp_path, sample_video, monkeypatch):
    from conftest import FAKE_SEGS
    monkeypatch.setattr(engine, "transcribe", lambda *a, **k: (FAKE_SEGS, 12.0, "en", "cpu"))
    monkeypatch.setattr(router.PROVIDERS["claude"], "available", lambda s: (True, "fake"))
    prompts = []

    def complete(p, s):
        prompts.append(p)
        if "post text" in p:
            ids = [int(x) for x in __import__("re").findall(r"\[id (\d+)\]", p)]
            return json.dumps({str(i): {"tiktok": f"Clip {i} @acme #acme", "instagram": "Wow\n@acme #acme",
                                        "youtube_title": "Title", "youtube": "Desc @acme #acme #shorts"}
                               for i in ids})
        return ('[{"start": 0.5, "end": 4, "title": "Money", "score": 50},'
                ' {"start": 4.5, "end": 9.5, "title": "Lost", "score": 70}]')
    monkeypatch.setattr(router.PROVIDERS["claude"], "complete", complete)
    app = api.create_app(home=tmp_path / "home")
    with TestClient(app) as client:
        client.put("/settings", json={"work_dir": str(tmp_path / "work"),
                                      "render": {"preset": "ultrafast", "mode": "center"}})
        cid = client.post("/campaigns", json={"name": "Acme Deal"}).json()["id"]
        client.patch(f"/campaigns/{cid}", json={"rules": {"min_len": 3, "max_len": 30, "banned": ["money"],
                                                          "logo_required": True, "required_mentions": ["@acme"],
                                                          "hashtags": ["#acme"]}})
        jid = client.post("/jobs", json={"sources": [str(sample_video)], "campaign_id": cid}).json()["ids"][0]
        job = _wait(client, jid)
        a, b = sorted(job["clips"], key=lambda c: c["start"])
        rules = {x["rule"]: x for x in a["checks"]}
        assert not rules["Banned words"]["ok"] and "money" in rules["Banned words"]["detail"]
        assert not rules["Logo"]["ok"] and rules["Length"]["ok"]
        assert client.post("/export", json={"campaign_id": cid}).status_code == 400  # nothing approved
        client.post(f"/clips/{b['id']}/approve")
        r = client.post("/export", json={"campaign_id": cid}).json()
        assert r["count"] == 1 and r["posts_failed"] == 0
        folder = Path(r["folder"])
        assert folder.name == "Acme_Deal" and len(list(folder.glob("*.mp4"))) == 1
        txt = next(folder.glob("*.txt")).read_text(encoding="utf-8")
        assert "TIKTOK" in txt and "@acme" in txt
        assert "MUST include: @acme" in prompts[-1]
        job = client.get(f"/jobs/{jid}").json()
        b2 = next(c for c in job["clips"] if c["id"] == b["id"])
        assert b2["exported_at"] and b2["post"]["youtube_title"] == "Title"
        assert {x["rule"]: x for x in b2["checks"]}["Mentions & hashtags"]["ok"]
        assert job["options"]["exported_at"]
        # edit a post text by hand
        client.put(f"/clips/{b['id']}/post", json={"tiktok": "mine", "instagram": "", "youtube_title": "", "youtube": ""})
        b3 = next(c for c in client.get(f"/jobs/{jid}").json()["clips"] if c["id"] == b["id"])
        assert b3["post"]["tiktok"] == "mine"
        # write texts on demand for every ready/approved clip
        assert client.post(f"/jobs/{jid}/post-texts", json={}).json()["written"] == 2
