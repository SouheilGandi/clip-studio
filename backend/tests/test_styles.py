import time
from pathlib import Path

from fastapi.testclient import TestClient

from clipstudio import api, engine, styles
from clipstudio.ai import router


def test_resolve_and_clean():
    s = styles.resolve_style({"size": 70}, {"preset": "neon"}, {"highlight": "#00ff00", "bogus": 1, "words": 99})
    assert s["font"] == "Bebas Neue" and s["highlight"] == "#00FF00" and s["words"] == 8
    assert "bogus" not in s
    assert styles.clean_style({"color": "red"}) == {}


def test_effective_chunks_edit_and_trim():
    from conftest import FAKE_SEGS
    auto = styles.auto_chunks(FAKE_SEGS, 0, 12, 3)
    assert auto[0]["text"] == "Nobody tells you"
    edited = [{"s": auto[0]["s"], "e": auto[0]["e"], "text": "Nobody tells YOU this"}]
    out = styles.effective_chunks(FAKE_SEGS, 0, 12, 3, edited)
    assert out[0]["text"] == "Nobody tells YOU this" and len(out[0]["words"]) == 4
    assert out[1]["text"] == auto[1]["text"]  # the rest stays automatic
    ass = styles.build_ass(out, 0, 12, "Hook", styles.preset_style("comic"))
    assert "Bangers" in ass and "Nobody tells YOU this".upper().split()[0] in ass


def test_font_names_and_list(tmp_path):
    names = {f["name"] for f in styles.list_fonts(tmp_path)}
    assert {"Anton", "Bebas Neue", "Poppins ExtraBold", "Luckiest Guy"} <= names


def _wait_clips(client, jid, timeout=90):
    end = time.time() + timeout
    while time.time() < end:
        clips = client.get(f"/jobs/{jid}").json()["clips"]
        if clips and all(c["status"] not in ("rendering", "pending") for c in clips):
            return clips
        time.sleep(0.3)
    raise AssertionError("clips stuck")


def test_edit_style_captions_and_apply_to_campaign(tmp_path, sample_video, monkeypatch):
    from conftest import FAKE_SEGS
    monkeypatch.setattr(engine, "transcribe", lambda *a, **k: (FAKE_SEGS, 12.0, "en", "cpu"))
    monkeypatch.setattr(router.PROVIDERS["claude"], "available", lambda s: (True, "fake"))
    monkeypatch.setattr(router.PROVIDERS["claude"], "complete", lambda p, s:
                        '[{"start": 0.5, "end": 4, "title": "A", "score": 50},'
                        ' {"start": 4.5, "end": 9.5, "title": "B", "score": 70}]')
    app = api.create_app(home=tmp_path / "home")
    with TestClient(app) as client:
        client.put("/settings", json={"work_dir": str(tmp_path / "work"),
                                      "render": {"preset": "ultrafast", "mode": "center"}})
        assert len(client.get("/styles").json()["presets"]) >= 8
        assert client.get("/fonts/file/Anton-Regular.ttf").status_code == 200
        assert client.get("/fonts/file/..%2Fsettings.json").status_code == 404
        cid = client.post("/campaigns", json={"name": "C"}).json()["id"]
        jid = client.post("/jobs", json={"sources": [str(sample_video)], "campaign_id": cid}).json()["ids"][0]
        clips = _wait_clips(client, jid)
        a, b = sorted(clips, key=lambda c: c["start"])
        look = client.get(f"/clips/{a['id']}/look").json()
        assert look["style"]["preset"] == "classic" and look["captions"][0]["text"].startswith("Nobody")
        line = look["captions"][0]
        r = client.patch(f"/clips/{a['id']}", json={"style": {"preset": "neon"},
                                                    "captions": [{**line, "text": "Edited words here"}]})
        assert r.status_code == 200
        _wait_clips(client, jid)
        look = client.get(f"/clips/{a['id']}/look").json()
        assert look["style"]["font"] == "Bebas Neue" and look["edited"]
        assert look["captions"][0]["text"] == "Edited words here"
        assert client.get(f"/clips/{b['id']}/look").json()["style"]["preset"] == "classic"
        # apply to the whole campaign: clip b re-renders with neon, campaign keeps it
        assert client.post(f"/clips/{a['id']}/apply-style").json()["updated"] == 2
        clips = _wait_clips(client, jid)
        assert all(c["status"] == "ready" and c["needs_render"] for c in clips), clips
        assert client.get(f"/clips/{b['id']}/look").json()["style"]["font"] == "Bebas Neue"
        assert client.get(f"/campaigns/{cid}").json()["rules"]["style"]["preset"] == "neon"
        # reset captions back to automatic
        client.patch(f"/clips/{a['id']}", json={"reset_captions": True})
        _wait_clips(client, jid)
        assert not client.get(f"/clips/{a['id']}/look").json()["edited"]
        assert Path(client.get(f"/jobs/{jid}").json()["clips"][0]["path"]).exists()
