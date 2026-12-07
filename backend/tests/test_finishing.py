"""Speed, volume, freeze frames, text boxes, colour and sound of a clip (finishing.py)."""
from fastapi.testclient import TestClient

from clipstudio import api, engine, finishing as F, styles
from clipstudio.ai import router
from clipstudio.engine.render import video_encoder
from clipstudio.engine.layout import RenderOptions
from test_layout import _wait_clips


def test_clean_keeps_only_sane_values():
    d = F.clean({"speeds": [{"t": 3, "k": 9}, {"t": 5, "k": 1}, {"x": 1}], "volumes": [{"t": 2, "k": -1}],
                 "freezes": [{"t": 4, "d": 99}], "mute": 1,
                 "texts": [{"text": "  Hi  ", "x": 2, "size": 5, "color": "red", "bg": "#000000"}, {"text": " "}]})
    assert d["speeds"] == [{"t": 3.0, "k": 2.0}]          # 1x is the default, not stored
    assert d["volumes"] == [{"t": 2.0, "k": 0.0}]
    assert d["freezes"] == [{"t": 4.0, "d": F.FREEZE_MAX}]
    assert d["mute"] is True
    assert d["texts"] == [{"text": "Hi", "x": 1.0, "y": 0.5, "size": 20, "color": "#FFFFFF", "bg": "#000000",
                           "font": "", "s": None, "e": None}]
    assert engine.clean_layout({"mode": "center", "speeds": [{"t": 1, "k": 0.5}]})["speeds"] == [{"t": 1.0, "k": 0.5}]


def test_pieces_and_output_ranges():
    assert F.piece_values(0, 10, [4, 7], [{"t": 5, "k": 2}]) == [(4.0, 7.0, 2.0)]
    assert F.piece_values(0, 10, [], [{"t": 5, "k": 0.5}]) == [(0.0, 10.0, 0.5)]
    keeps = [(0, 4), (6, 10)]
    local = lambda t: styles.remap_time(t, 0, keeps)  # noqa: E731
    assert F.out_ranges(3, 8, keeps, 0, local) == [(3, 4), (4, 6)]


def test_colour_and_sound_filters():
    assert F.color_filter({}) == ""
    f = F.color_filter({"brightness": 40, "contrast": -20, "saturation": 50, "color_filter": "bw"})
    assert f == "eq=brightness=0.100:contrast=0.900:saturation=1.500,hue=s=0"
    assert F.audio_filter({"mute": True}, {"voice_clean": True}, []) == "volume=0"
    a = F.audio_filter({}, {"voice_clean": True}, [(1, 2, 0.5)])
    assert a.startswith("highpass") and "between(t,1.000,2.000)*-0.500" in a
    assert styles.clean_style({"brightness": 500, "color_filter": "neon"}) == {"brightness": 100, "color_filter": "none"}


def test_text_boxes_go_in_the_ass():
    ass = styles.build_ass([], 0, 5, "", styles.resolve_style(), True)
    out = F.add_texts(ass, [{"text": "Wait for it", "x": 0.5, "y": 0.3, "size": 70, "color": "#FFFFFF", "bg": "#000000",
                             "font": "", "s": 1, "e": None}], lambda r: r + 0.5, 5.0, (1080, 1920), "Archivo Black")
    assert "Style: Tx0,Archivo Black,70" in out
    assert "Dialogue: 4,0:00:01.50,0:00:05.00,Tx0,,0,0,0,,{\\an5\\pos(540,576)}Wait for it" in out


def test_retime_speed_and_freeze(tmp_path, sample_video):
    out = tmp_path / "t.mp4"
    F.retime(sample_video, out, [(2.0, 6.0, 2.0)], [(8.0, 1.0)], video_encoder(RenderOptions(encoder="x264", preset="ultrafast")),
             lambda cmd: engine._run(cmd), 25.0, True)
    assert abs(engine.probe_duration(out) - (12 - 2 + 1)) < 0.2   # 4 s at 2x saves 2 s, the freeze adds 1 s
    assert engine.has_audio(out)


def test_render_with_finishing(tmp_path, sample_video, monkeypatch):
    from conftest import FAKE_SEGS
    monkeypatch.setattr(engine, "transcribe", lambda *a, **k: (FAKE_SEGS, 12.0, "en", "cpu"))
    monkeypatch.setattr(router.PROVIDERS["claude"], "available", lambda s: (True, "fake"))
    monkeypatch.setattr(router.PROVIDERS["claude"], "complete", lambda p, s: '[{"start": 1, "end": 9, "title": "", "score": 50}]')
    app = api.create_app(home=tmp_path / "home")
    with TestClient(app) as client:
        client.put("/settings", json={"work_dir": str(tmp_path / "work"),
                                      "render": {"preset": "ultrafast", "encoder": "x264", "mode": "center", "pad": 0}})
        jid = client.post("/jobs", json={"sources": [str(sample_video)]}).json()["ids"][0]
        clip = _wait_clips(client, jid)[0]
        r = client.patch(f"/clips/{clip['id']}", json={"render": True,
                                                       "style": {"saturation": 60, "color_filter": "warm", "voice_clean": True},
                                                       "layout": {"mode": "center", "splits": [3, 5], "speeds": [{"t": 4, "k": 2}],
                                                                  "freezes": [{"t": 7, "d": 1}], "volumes": [{"t": 1.5, "k": 0.3}],
                                                                  "texts": [{"text": "Hello", "x": 0.5, "y": 0.2}]}})
        assert r.status_code == 200, r.text
        clip = _wait_clips(client, jid)[0]
        assert clip["status"] == "ready", clip
        # 8 s, the 2 s piece at 2x saves 1 s, the freeze adds 1 s
        assert abs(engine.probe_duration(clip["path"]) - 8.0) < 0.3
        look = client.get(f"/clips/{clip['id']}/look").json()
        assert look["layout"]["texts"][0]["text"] == "Hello" and look["layout"]["speeds"] == [{"t": 4.0, "k": 2.0}]


def _pixel(path, t, x, y):
    """RGB of one pixel of the frame at t (x, y as 0-1 fractions)."""
    import subprocess
    out = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", str(path), "-frames:v", "1",
                          "-vf", f"crop=2:2:iw*{x}:ih*{y}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         capture_output=True, check=True).stdout
    return tuple(out[:3])


def test_clean_broll():
    b = F.clean({"broll": [{"file": "../x/a.mp4", "s": 2, "e": 5, "mode": "window", "w": 5},
                           {"file": "b.png", "s": 3, "e": 3.1}, {"s": 1, "e": 4}]})["broll"]
    assert b == [{"file": "a.mp4", "s": 2.0, "e": 5.0, "mode": "window", "x": 0.5, "y": 0.3, "w": 1.0, "from": 0.0}]


def test_render_with_broll(tmp_path, sample_video, monkeypatch):
    import subprocess
    from PIL import Image
    from conftest import FAKE_SEGS
    red = tmp_path / "red.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=red:s=640x360:r=25:d=2",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(red)], check=True)
    green = tmp_path / "green.png"
    Image.new("RGB", (200, 200), (0, 255, 0)).save(green)
    monkeypatch.setattr(engine, "transcribe", lambda *a, **k: (FAKE_SEGS, 12.0, "en", "cpu"))
    monkeypatch.setattr(router.PROVIDERS["claude"], "available", lambda s: (True, "fake"))
    monkeypatch.setattr(router.PROVIDERS["claude"], "complete", lambda p, s: '[{"start": 1, "end": 9, "title": "", "score": 50}]')
    app = api.create_app(home=tmp_path / "home")
    with TestClient(app) as client:
        client.put("/settings", json={"work_dir": str(tmp_path / "work"),
                                      "render": {"preset": "ultrafast", "encoder": "x264", "mode": "center", "pad": 0}})
        jid = client.post("/jobs", json={"sources": [str(sample_video)]}).json()["ids"][0]
        clip = _wait_clips(client, jid)[0]
        rv = client.post("/assets", json={"path": str(red)}).json()["file"]
        gi = client.post("/assets", json={"path": str(green)}).json()["file"]
        assert rv.endswith(".mp4") and client.get(f"/assets/{rv}").headers["content-type"] == "video/mp4"
        r = client.patch(f"/clips/{clip['id']}", json={"render": True, "layout": {"mode": "center", "mute": True, "broll": [
            {"file": rv, "s": 1, "e": 5, "mode": "full"},
            {"file": gi, "s": 6, "e": 7.5, "mode": "window", "x": 0.5, "y": 0.5, "w": 0.3}]}})
        assert r.status_code == 200, r.text
        clip = _wait_clips(client, jid)[0]
        assert clip["status"] == "ready", clip
        p = clip["path"]
        assert abs(engine.probe_duration(p) - 8.0) < 0.3
        r0, g0, b0 = _pixel(p, 3.5, 0.1, 0.1)      # the 2 s red video loops over its 4 s
        assert r0 > 200 and g0 < 60 and b0 < 60
        assert _pixel(p, 6.5, 0.5, 0.5)[1] > 200   # green window in the middle...
        assert _pixel(p, 6.5, 0.05, 0.05)[1] < 200 or _pixel(p, 6.5, 0.05, 0.05)[0] > 60  # ...not over the whole frame
        assert _pixel(p, 0.5, 0.1, 0.1) != _pixel(p, 3.5, 0.1, 0.1)  # nothing before it starts
        x = client.post(f"/clips/{clip['id']}/x-version?headline=true").json()["path"]
        r1, g1, b1 = _pixel(x, 3.5, 0.5, 0.25)   # inside the video area
        assert r1 > 200 and g1 < 60 and b1 < 60
