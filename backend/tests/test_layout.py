import subprocess
import time

from fastapi.testclient import TestClient

from clipstudio import api, engine
from clipstudio.ai import router


def _wait_clips(client, jid, timeout=90):
    end = time.time() + timeout
    while time.time() < end:
        clips = client.get(f"/jobs/{jid}").json()["clips"]
        if clips and all(c["status"] not in ("rendering", "pending") for c in clips):
            return clips
        time.sleep(0.3)
    raise AssertionError("clips stuck")


def _pixel(path, x, y, t=1.0):
    px = subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", str(t), "-i", str(path), "-frames:v", "1",
                         "-vf", f"crop=4:4:{x}:{y}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                        capture_output=True, check=True).stdout
    return px[0], px[1], px[2]


def test_split_layout_overlays_and_remembered_cam(tmp_path, sample_video, monkeypatch):
    from conftest import FAKE_SEGS
    monkeypatch.setattr(engine, "transcribe", lambda *a, **k: (FAKE_SEGS, 12.0, "en", "cpu"))
    monkeypatch.setattr(router.PROVIDERS["claude"], "available", lambda s: (True, "fake"))
    monkeypatch.setattr(router.PROVIDERS["claude"], "complete", lambda p, s:
                        '[{"start": 1, "end": 6, "title": "", "score": 50}]')
    img = tmp_path / "sticker.png"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=red:size=200x200",
                    "-frames:v", "1", str(img)], check=True)
    app = api.create_app(home=tmp_path / "home")
    with TestClient(app) as client:
        client.put("/settings", json={"work_dir": str(tmp_path / "work"),
                                      "render": {"preset": "ultrafast", "mode": "center", "captions": False,
                                                 "title": False}})
        jid = client.post("/jobs", json={"sources": [str(sample_video)]}).json()["ids"][0]
        clip = _wait_clips(client, jid)[0]
        app.state.db.update_job(jid, channel="SomeStreamer")
        # nothing remembered, test pattern has no face
        assert client.post(f"/clips/{clip['id']}/detect-cam").json()["source"] == "none"
        asset = client.post("/assets", json={"path": str(img)}).json()["file"]
        assert client.get(f"/assets/{asset}").status_code == 200
        assert client.post("/assets", json={"path": str(tmp_path / "nope.png")}).status_code == 400
        r = client.patch(f"/clips/{clip['id']}", json={"render": True,
            "layout": {"mode": "split", "cam": {"x": 0.7, "y": 0, "w": 0.3, "h": 0.4}, "split": 0.35},
            "overlays": [{"file": asset, "x": 0.5, "y": 0.8, "w": 0.2, "opacity": 1, "s": 0, "e": 2},
                         {"file": "missing.png"}]})
        assert r.status_code == 200, r.text
        clip = _wait_clips(client, jid)[0]
        assert clip["status"] == "ready", clip
        look = client.get(f"/clips/{clip['id']}/look").json()
        assert look["layout"]["mode"] == "split" and look["layout"]["split"] == 0.35
        assert len(look["overlays"]) == 1
        # the sticker shows at the start (red, centre of x=540,y=1536) and is gone after 2 s
        r1 = _pixel(clip["path"], 538, 1534, t=1.0)
        r2 = _pixel(clip["path"], 538, 1534, t=4.0)
        assert r1[0] > 200 and r1[1] < 60 and r1[2] < 60, r1
        assert not (r2[0] > 200 and r2[1] < 60 and r2[2] < 60), r2
        # the webcam box is remembered for this streamer
        d = client.post(f"/clips/{clip['id']}/detect-cam").json()
        assert d["source"] == "saved" and d["cam"]["x"] == 0.7
        assert app.state.db.layout("channel:somestreamer")["split"] == 0.35


def test_progress_bar_and_emoji_sticker_asset(tmp_path, sample_video, monkeypatch):
    import base64
    from conftest import FAKE_SEGS
    monkeypatch.setattr(engine, "transcribe", lambda *a, **k: (FAKE_SEGS, 12.0, "en", "cpu"))
    monkeypatch.setattr(router.PROVIDERS["claude"], "available", lambda s: (True, "fake"))
    monkeypatch.setattr(router.PROVIDERS["claude"], "complete", lambda p, s:
                        '[{"start": 1, "end": 9, "title": "", "score": 50}]')
    app = api.create_app(home=tmp_path / "home")
    with TestClient(app) as client:
        client.put("/settings", json={"work_dir": str(tmp_path / "work"),
                                      "render": {"preset": "ultrafast", "mode": "center", "captions": False,
                                                 "title": False, "pad": 0}})
        jid = client.post("/jobs", json={"sources": [str(sample_video)]}).json()["ids"][0]
        clip = _wait_clips(client, jid)[0]
        r = client.patch(f"/clips/{clip['id']}", json={"render": True, "style": {
            "progress": "bottom", "progress_color": "#FF0000", "progress_height": 20}})
        assert r.status_code == 200
        clip = _wait_clips(client, jid)[0]
        assert client.get(f"/clips/{clip['id']}/look").json()["style"]["progress"] == "bottom"
        # late in the clip the bar has passed the middle; early on it has not
        late = _pixel(clip["path"], 540, 1910, t=6.5)
        early = _pixel(clip["path"], 1000, 1910, t=1.0)
        assert late[0] > 200 and late[1] < 60 and late[2] < 60, late
        assert not (early[0] > 200 and early[1] < 60 and early[2] < 60), early
        # emoji stickers come from the app as PNG data
        png = subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "color=yellow:size=64x64",
                              "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-"],
                             capture_output=True, check=True).stdout
        f = client.post("/assets/data", json={"png_base64": "data:image/png;base64," + base64.b64encode(png).decode()}).json()["file"]
        assert f.endswith(".png") and client.get(f"/assets/{f}").status_code == 200
        assert client.post("/assets/data", json={"png_base64": base64.b64encode(b"hello").decode()}).status_code == 400


def test_cut_silences_and_fillers_on_render(tmp_path, sample_video, monkeypatch):
    from clipstudio import styles
    words = [("Hello", 0.5, 1.0), ("um", 1.1, 1.5), ("money", 1.6, 2.0), ("really", 5.0, 5.5), ("works.", 5.6, 6.2)]
    segs = [{"s": 0.5, "e": 6.2, "text": " ".join(w for w, *_ in words),
             "words": [{"w": w, "s": a, "e": b} for w, a, b in words]}]
    monkeypatch.setattr(engine, "transcribe", lambda *a, **k: (segs, 12.0, "en", "cpu"))
    monkeypatch.setattr(router.PROVIDERS["claude"], "available", lambda s: (True, "fake"))
    monkeypatch.setattr(router.PROVIDERS["claude"], "complete", lambda p, s:
                        '[{"start": 0.5, "end": 8, "title": "", "score": 50}]')
    # the plan itself: filler word, the long pause (with margins), and the silent tail
    cuts = styles.cut_ranges(segs[0]["words"], 0.5, 8, True, True)
    assert cuts == [(1.1, 1.5), (2.25, 4.75), (6.45, 8)]   # gentle: pauses over 1 s, 0.25 s room
    assert styles.cut_ranges(segs[0]["words"], 0.5, 8, True, False, "normal") == [(2.2, 4.8), (6.4, 8)]
    app = api.create_app(home=tmp_path / "home")
    with TestClient(app) as client:
        client.put("/settings", json={"work_dir": str(tmp_path / "work"),
                                      "render": {"preset": "ultrafast", "mode": "center", "pad": 0}})
        jid = client.post("/jobs", json={"sources": [str(sample_video)]}).json()["ids"][0]
        clip = _wait_clips(client, jid)[0]
        assert 7 < engine.probe_duration(clip["path"]) < 8
        look = client.get(f"/clips/{clip['id']}/look").json()
        assert [w["w"] for w in look["words"]] == [w for w, *_ in words]
        client.patch(f"/clips/{clip['id']}", json={"render": True, "style": {"cut_silence": True, "cut_fillers": True}})
        clip = _wait_clips(client, jid)[0]
        assert clip["status"] == "ready", clip
        assert 2.7 < engine.probe_duration(clip["path"]) < 3.4


def test_framing_endpoint_and_campaign_layout(tmp_path, sample_video, monkeypatch):
    from conftest import FAKE_SEGS
    monkeypatch.setattr(engine, "transcribe", lambda *a, **k: (FAKE_SEGS, 12.0, "en", "cpu"))
    monkeypatch.setattr(router.PROVIDERS["claude"], "available", lambda s: (True, "fake"))
    monkeypatch.setattr(router.PROVIDERS["claude"], "complete", lambda p, s:
                        '[{"start": 1, "end": 5, "title": "", "score": 50}, {"start": 6, "end": 10, "title": "", "score": 40}]')
    app = api.create_app(home=tmp_path / "home")
    with TestClient(app) as client:
        client.put("/settings", json={"work_dir": str(tmp_path / "work"),
                                      "render": {"preset": "ultrafast", "encoder": "x264", "mode": "face",
                                                 "captions": False, "title": False}})
        camp = client.post("/campaigns", json={"name": "Pods"}).json()["id"]
        jid = client.post("/jobs", json={"sources": [str(sample_video)], "campaign_id": camp}).json()["ids"][0]
        clips = _wait_clips(client, jid)
        assert all(c["status"] == "ready" for c in clips), clips
        workdir = client.get(f"/jobs/{jid}").json()["workdir"]
        from pathlib import Path
        assert len(list((Path(workdir) / "framing").glob("framing_*.json"))) == 2  # analysed while processing
        f = client.post(f"/clips/{clips[0]['id']}/framing", json={"subject": None}).json()
        assert f["W"] == 1280 and f["H"] == 720 and len(f["path"]) > 40 and f["bars"]["w"] == 1.0
        assert f["shots"][0]["id"] == "0" and f["shots"][0]["auto"] in ("face", "action", "blur")
        assert len(f["action_path"]) == len(f["path"])
        assert client.post(f"/clips/{clips[0]['id']}/framing", json={"subject": {"t": 2, "x": 0.5, "y": 0.5}}).status_code == 200
        # manual framing is kept on the clip
        r = client.patch(f"/clips/{clips[0]['id']}", json={"layout": {
            "mode": "blur", "bg": "black", "frame": {"x": 0.5, "y": 0.4, "zoom": 1.1}}})
        assert r.status_code == 200
        look = client.get(f"/clips/{clips[0]['id']}/look").json()["layout"]
        assert look["mode"] == "blur" and look["bg"] == "black" and look["frame"]["zoom"] == 1.1
        # ... and becomes the campaign default for every clip
        assert client.post(f"/clips/{clips[0]['id']}/apply-layout").json()["updated"] == 2
        rules = client.get(f"/campaigns/{camp}").json()["rules"]
        assert rules["layout"] == {"mode": "blur", "bg": "black", "bg_color": "#101014", "seam": True, "split": 0.4,
                                   "pip": {"shape": "rounded", "pos": "tr", "size": 0.38}, "upscale": False}
        other = client.get(f"/clips/{clips[1]['id']}/look").json()["layout"]
        assert other["mode"] == "blur" and other["bg"] == "black" and other["frame"] is None


def test_upscale_before_after_preview(tmp_path, sample_video, monkeypatch):
    import os
    from conftest import FAKE_SEGS
    monkeypatch.setattr(engine, "transcribe", lambda *a, **k: (FAKE_SEGS, 12.0, "en", "cpu"))
    monkeypatch.setattr(router.PROVIDERS["claude"], "available", lambda s: (True, "fake"))
    monkeypatch.setattr(router.PROVIDERS["claude"], "complete", lambda p, s:
                        '[{"start": 1, "end": 5, "title": "", "score": 50}]')
    # a stand-in for Real-ESRGAN: doubles the picture with ffmpeg (-i in -o out ...)
    if os.name == "nt":  # Windows runs a .bat, not a shell script
        fake = tmp_path / "fake-esrgan.bat"
        fake.write_text('@ffmpeg -y -loglevel error -i "%~2" -vf scale=iw*2:ih*2 "%~4"\r\n')
    else:
        fake = tmp_path / "fake-esrgan"
        fake.write_text('#!/bin/sh\nffmpeg -y -loglevel error -i "$2" -vf scale=iw*2:ih*2 "$4"\n')
        os.chmod(fake, 0o755)
    app = api.create_app(home=tmp_path / "home")
    with TestClient(app) as client:
        client.put("/settings", json={"work_dir": str(tmp_path / "work"),
                                      "render": {"preset": "ultrafast", "encoder": "x264", "mode": "center",
                                                 "captions": False, "title": False}})
        jid = client.post("/jobs", json={"sources": [str(sample_video)]}).json()["ids"][0]
        clip = _wait_clips(client, jid)[0]
        monkeypatch.setattr(engine.upscale, "upscaler_exe", lambda folder, download_ok=True: None)
        r = client.post(f"/clips/{clip['id']}/upscale-preview", json={"t": 2.0, "win": [0.3, 0, 0.3, 1]})
        assert r.status_code == 409 and "Real-ESRGAN" in r.json()["detail"]
        monkeypatch.setattr(engine.upscale, "upscaler_exe", lambda folder, download_ok=True: fake)
        r = client.post(f"/clips/{clip['id']}/upscale-preview", json={"t": 2.0, "win": [0.3, 0, 0.3, 1]})
        assert r.status_code == 200, r.text
        sizes = {}
        for name in ("before", "after"):
            g = client.get(f"/clips/{clip['id']}/upscale-preview/{name}.png")
            assert g.status_code == 200
            p = tmp_path / f"{name}.png"
            p.write_bytes(g.content)
            sizes[name] = engine.reframe.probe_size(p)
        assert sizes["before"] == (384, 720) and sizes["after"] == (768, 1440)
        assert client.get(f"/clips/{clip['id']}/upscale-preview/settings.json").status_code == 404
