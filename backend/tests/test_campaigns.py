import json
import subprocess
import time
from pathlib import Path

from fastapi.testclient import TestClient

from clipstudio import api, campaigns, engine
from clipstudio.ai import router

RULES_ANSWER = json.dumps({
    "summary": "Clip the MrX podcast, focus on business advice",
    "min_len": 15, "max_len": 45, "num_picks": None, "language": "en",
    "captions": True, "hook_title": "yes", "logo_required": True, "logo_position": "bl",
    "required_mentions": ["@mrx"], "hashtags": "#mrx", "banned": ["politics"],
    "picking_guidance": "only business advice moments", "other_rules": ["post within 24h"],
})


def _fake_claude(monkeypatch, answer):
    monkeypatch.setattr(router.PROVIDERS["claude"], "available", lambda s: (True, "fake"))
    prompts = []

    def complete(p, s):
        prompts.append(p)
        return answer(p) if callable(answer) else answer
    monkeypatch.setattr(router.PROVIDERS["claude"], "complete", complete)
    return prompts


def _wait(client, jid, timeout=120):
    end = time.time() + timeout
    while time.time() < end:
        job = client.get(f"/jobs/{jid}").json()
        if job["status"] in ("done", "failed", "cancelled"):
            return job
        time.sleep(0.3)
    raise AssertionError(f"job stuck: {job}")


def test_normalize_rules_cleans_ai_output():
    r = campaigns.parse_rules_answer("Sure! " + RULES_ANSWER + " hope it helps")
    assert r["min_len"] == 15 and r["max_len"] == 45 and r["num_picks"] is None
    assert r["hook_title"] is True and r["logo_position"] == "bl"
    assert r["hashtags"] == ["#mrx"] and r["banned"] == ["politics"]
    assert campaigns.normalize_rules({"min_len": 90, "max_len": 30})["min_len"] == 30
    assert campaigns.normalize_rules({"logo_position": "middle"})["logo_position"] == "tr"


def test_apply_campaign_precedence(tmp_path):
    logo = tmp_path / "logo.png"
    logo.write_bytes(b"x")
    camp = {"rules": {"min_len": 15, "max_len": 45, "num_picks": 8, "captions": False,
                      "banned": ["politics"], "logo_position": "bl"}, "logo_path": str(logo)}
    opts, render, guidance = campaigns.apply_campaign(
        {"min_len": 20, "max_len": 60, "num_picks": 3}, {"captions": True}, camp, {"num_picks"})
    assert opts["min_len"] == 15 and opts["max_len"] == 45
    assert opts["num_picks"] == 3  # set on the job at upload: the campaign does not override it
    assert render["captions"] is False and render["logo"] == str(logo) and render["logo_pos"] == "bl"
    assert "politics" in guidance


def test_campaign_crud_rules_and_logo(tmp_path, monkeypatch):
    _fake_claude(monkeypatch, RULES_ANSWER)
    img = tmp_path / "brand.png"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=red:size=200x100",
                    "-frames:v", "1", str(img)], check=True)
    app = api.create_app(home=tmp_path / "home", start_queue=False)
    with TestClient(app) as client:
        c = client.post("/campaigns", json={"name": "MrX podcast"}).json()
        assert c["rules"]["logo_position"] == "tr"
        r = client.post(f"/campaigns/{c['id']}/read-rules", json={"text": "Clips 15-45s, no politics"})
        assert r.status_code == 200, r.text
        assert r.json()["rules"]["banned"] == ["politics"]
        assert client.get(f"/campaigns/{c['id']}").json()["rules"]["banned"] == []  # not saved yet
        c = client.patch(f"/campaigns/{c['id']}", json={"rules": r.json()["rules"],
                                                        "rules_text": r.json()["rules_text"]}).json()
        assert c["rules"]["max_len"] == 45
        assert client.post(f"/campaigns/{c['id']}/read-rules", json={}).status_code == 400
        assert client.post(f"/campaigns/{c['id']}/logo", json={"path": str(tmp_path / "x.txt")}).status_code == 400
        c = client.post(f"/campaigns/{c['id']}/logo", json={"path": str(img)}).json()
        assert c["logo_path"].endswith("logo.png")
        assert client.get(f"/campaigns/{c['id']}/logo").status_code == 200
        lst = client.get("/campaigns").json()
        assert lst[0]["projects"] == 0 and lst[0]["name"] == "MrX podcast"
        assert client.delete(f"/campaigns/{c['id']}").json()["ok"]
        assert client.get("/campaigns").json() == []


def test_job_in_campaign_uses_rules_scores_and_logo(tmp_path, sample_video, monkeypatch):
    from conftest import FAKE_SEGS
    monkeypatch.setattr(engine, "transcribe", lambda *a, **k: (FAKE_SEGS, 12.0, "en", "cpu"))
    prompts = _fake_claude(monkeypatch, '[{"start": 0.5, "end": 5, "title": "Money", "score": 64},'
                                        ' {"start": 4.5, "end": 11.5, "title": "Lost it", "score": 91}]')
    img = tmp_path / "brand.png"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=blue:size=300x120",
                    "-frames:v", "1", str(img)], check=True)
    app = api.create_app(home=tmp_path / "home")
    with TestClient(app) as client:
        client.put("/settings", json={"work_dir": str(tmp_path / "work"),
                                      "render": {"preset": "ultrafast", "mode": "center"}})
        cid = client.post("/campaigns", json={"name": "Brand"}).json()["id"]
        client.patch(f"/campaigns/{cid}", json={"rules": {"banned": ["politics"], "max_len": 40}})
        client.post(f"/campaigns/{cid}/logo", json={"path": str(img)})
        assert client.post("/jobs", json={"sources": [str(sample_video)], "campaign_id": 999}).status_code == 404
        jid = client.post("/jobs", json={"sources": [str(sample_video)], "campaign_id": cid}).json()["ids"][0]
        job = _wait(client, jid)
        assert job["status"] == "done", job
        assert job["campaign_id"] == cid
        assert "NEVER pick moments containing: politics" in prompts[0] and "to 40 seconds" in prompts[0]
        scores = sorted(c["score"] for c in job["clips"])
        assert scores == [64, 91]
        assert client.get("/jobs").json()[0]["best_score"] == 91
        assert client.get("/campaigns").json()[0]["projects"] == 1
        # the logo is burned in: top-left stays the test pattern, bottom... check top-right pixel is blue
        clip = job["clips"][0]["path"]
        px = subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", "1", "-i", clip, "-frames:v", "1",
                             "-vf", "crop=4:4:1080-48-60:60", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                            capture_output=True, check=True).stdout
        r, g, b = px[0], px[1], px[2]
        assert b > 150 and r < 80 and g < 80, (r, g, b)
        # move the project out of the campaign and back
        assert client.patch(f"/jobs/{jid}", json={"campaign_id": None}).json()["campaign_id"] is None
        client.patch(f"/jobs/{jid}", json={"campaign_id": cid})
        # keep projects: they move to "No campaign"
        cid2 = client.post("/campaigns", json={"name": "Other"}).json()["id"]
        client.patch(f"/jobs/{jid}", json={"campaign_id": cid2})
        assert client.delete(f"/campaigns/{cid2}?with_projects=false").json()["projects_deleted"] == 0
        assert client.get(f"/jobs/{jid}").json()["campaign_id"] is None
        # full delete removes the project, its folder and the campaign's logo from disk
        client.patch(f"/jobs/{jid}", json={"campaign_id": cid})
        workdir = Path(job["workdir"])
        logo = Path(client.get(f"/campaigns/{cid}").json()["logo_path"])
        assert workdir.exists() and logo.exists()
        r = client.delete(f"/campaigns/{cid}").json()
        assert r["projects_deleted"] == 1 and r["bytes_freed"] > 0
        assert not workdir.exists() and not logo.exists() and sample_video.exists()
        assert client.get(f"/jobs/{jid}").status_code == 404
        assert client.get("/campaigns").json() == []


def test_campaign_frame_for_logo_placement(tmp_path, sample_video):
    app = api.create_app(home=tmp_path / "home", start_queue=False)
    with TestClient(app) as client:
        cid = client.post("/campaigns", json={"name": "B"}).json()["id"]
        assert client.get(f"/campaigns/{cid}/frame").status_code == 404
        work = tmp_path / "job"
        work.mkdir()
        (work / "source.mp4").write_bytes(sample_video.read_bytes())
        db = app.state.db
        jid = db.add_job(str(sample_video), {}, campaign_id=cid)
        db.update_job(jid, workdir=str(work), duration=12.0, status="done")
        r = client.get(f"/campaigns/{cid}/frame")
        assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and len(r.content) > 1000


def test_instagram_is_strict_unless_the_rules_say_otherwise():
    from clipstudio.campaigns import normalize_rules
    r = normalize_rules({})
    assert r["platform_rules"]["instagram"]["strictness"] == "strict"
    assert r["platform_rules"]["tiktok"]["strictness"] == "normal"
    r = normalize_rules({"platform_rules": {"instagram": {"strictness": "normal"}}, "transition": "zoom"})
    assert r["platform_rules"]["instagram"]["strictness"] == "normal" and r["transition"] == "zoom"
    assert normalize_rules({"transition": "nope"})["transition"] is None
