import subprocess

import numpy as np
import pytest

from clipstudio import engine, reframe


def _analysis(tracks, n=100, cuts=(), W=1920, H=1080, bars=None):
    return {"v": reframe.VERSION, "a": 0.0, "b": n / 10, "W": W, "H": H, "fps": 10, "n": n,
            "bars": bars or {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}, "cuts": list(cuts),
            "tracks": tracks, "motion": [None] * n, "cam": None, "cam_kind": "none"}


def _track(tid, x, talk, n=100, shot=0, size=0.12, start=0):
    """A still face at x (left edge), talking per sample by talk(i)."""
    return {"id": tid, "shot": shot,
            "f": [[i / 10, x, 0.3, size, size * 1.6, talk(i)] for i in range(start, n)]}


def test_follows_whoever_talks_and_snaps_on_change():
    an = _analysis([_track(0, 0.15, lambda i: 0.3 if i < 50 else 0.0),
                    _track(1, 0.75, lambda i: 0.0 if i < 50 else 0.3)])
    cp = reframe.camera_path(an)
    sp = cp["speaker"]
    assert set(sp[:45]) == {0}
    assert set(sp[75:]) == {1}
    switch = next(i for i, s in enumerate(sp) if s == 1)
    assert 50 < switch < 75  # waits for a real change, not a single noisy frame
    path = cp["path"]
    assert path[switch][3] == 1  # a cut to the new speaker, not a slow pan across the room
    # steady: the camera does not move while the same person talks
    xs = [p[1] for p in path[5:45]]
    assert max(xs) - min(xs) < 1e-6


def test_background_person_who_does_not_talk_is_ignored():
    # a big quiet face and a small talking one: follow the one talking
    an = _analysis([_track(0, 0.1, lambda i: 0.0, size=0.2),
                    _track(1, 0.7, lambda i: 0.25 + 0.05 * (i % 3), size=0.08)])
    sp = reframe.camera_path(an)["speaker"]
    assert sp.count(1) > 90


def test_clicked_person_is_followed():
    an = _analysis([_track(0, 0.15, lambda i: 0.3), _track(1, 0.75, lambda i: 0.0)])
    assert set(reframe.camera_path(an)["speaker"][20:]) == {0}
    forced = reframe.camera_path(an, {"t": 3.0, "x": 0.81, "y": 0.4})
    assert set(forced["speaker"]) == {1}
    x, _, w, _ = reframe.window_at(an, forced["path"], 5.0)
    assert x < 0.81 < x + w


def test_small_moves_are_ignored_big_ones_glide():
    jitter = {"id": 0, "shot": 0, "f": [[i / 10, 0.45 + (0.01 if i % 2 else -0.01), 0.3, 0.1, 0.16, 0.2]
                                        for i in range(100)]}
    xs = [p[1] for p in reframe.camera_path(_analysis([jitter]))["path"]]
    assert max(xs[5:]) - min(xs[5:]) < 1e-6  # no jitter
    walk = {"id": 0, "shot": 0, "f": [[i / 10, 0.2 if i < 40 else 0.6, 0.3, 0.1, 0.16, 0.2] for i in range(100)]}
    xs = [p[1] for p in reframe.camera_path(_analysis([walk]))["path"]]
    steps = [abs(b - a) for a, b in zip(xs, xs[1:])]
    assert xs[-1] > xs[30] + 0.3  # it followed
    assert max(steps) < 0.08  # glided instead of jumping


def test_shot_cut_snaps():
    an = _analysis([_track(0, 0.1, lambda i: 0.2, n=50), _track(1, 0.7, lambda i: 0.2, shot=1, start=50)],
                   cuts=[5.0])
    path = reframe.camera_path(an)["path"]
    assert path[50][3] == 1
    assert path[49][1] < 0.4 < path[51][1]


def test_content_box_finds_letterbox():
    frames = []
    for i in range(10):
        f = np.zeros((540, 960, 3), np.uint8)
        f[70:470] = 60 + i * 5
        frames.append(f)
    box = reframe.content_box(frames)
    assert abs(box["y"] - 70 / 540) < 0.01 and abs(box["h"] - 400 / 540) < 0.01
    assert box["x"] == 0 and box["w"] == 1
    # a dark scene is not mistaken for bars
    assert reframe.content_box([np.zeros((540, 960, 3), np.uint8)])["h"] == 1.0


def test_shot_cuts_found():
    import cv2
    hists = []
    for i in range(40):
        f = np.full((72, 128, 3), (30, 160, 40) if i < 20 else (200, 40, 40), np.uint8)
        f[:, : (i % 5) * 4] = 90
        h = cv2.calcHist([cv2.cvtColor(f, cv2.COLOR_BGR2HSV)], [0, 1], None, [16, 8], [0, 180, 0, 256])
        hists.append(cv2.normalize(h, h).flatten())
    assert reframe.shot_cuts(hists) == [20]


def test_find_cam_uses_the_webcam_border():
    import cv2
    rng = np.random.default_rng(3)
    frames, dets = [], []
    for i in range(20):
        f = rng.integers(0, 255, (540, 960, 3), dtype=np.uint8)  # busy gameplay
        cv2.rectangle(f, (700, 60), (920, 230), (25, 25, 25), -1)
        cv2.rectangle(f, (700, 60), (920, 230), (255, 255, 255), 3)
        frames.append(f)
        dets.append([{"x": 780.0, "y": 100.0, "w": 50.0, "h": 60.0, "score": 0.9, "lm": None}])
    cam, kind = reframe.find_cam(frames, dets)
    assert kind == "cam"
    assert abs(cam["x"] - 700 / 960) < 0.02 and abs(cam["y"] - 60 / 540) < 0.02
    assert abs(cam["x"] + cam["w"] - 920 / 960) < 0.02 and abs(cam["y"] + cam["h"] - 230 / 540) < 0.02
    big = [[{"x": 300.0, "y": 100.0, "w": 200.0, "h": 260.0, "score": 0.9, "lm": None}] for _ in frames]
    assert reframe.find_cam(frames, big) == (None, "fullcam")
    assert reframe.find_cam(frames, [[] for _ in frames]) == (None, "none")


def test_analyse_reads_any_video(sample_video, tmp_path):
    an = reframe.cached_analysis(tmp_path / "framing", sample_video, 1.0, 5.0)
    assert an["n"] >= 38 and an["W"] == 1280 and an["H"] == 720
    assert list((tmp_path / "framing").glob("framing_*.json"))
    again = reframe.cached_analysis(tmp_path / "framing", sample_video, 2.0, 4.0)  # covered: reused
    assert again == an


def test_camera_commands_follow_the_path_and_skip_cuts():
    an = _analysis([_track(0, 0.1, lambda i: 0.2, n=50), _track(1, 0.7, lambda i: 0.2, shot=1, start=50)],
                   cuts=[5.0])
    path = reframe.camera_path(an)["path"]
    txt = engine.camera_commands(an, path, 0.0, 10.0, 25.0)
    lines = [ln for ln in txt.splitlines() if ln]
    assert lines[0].startswith("0.0000 crop@cam0 x ")
    assert 2 <= len(lines) < 30  # only where the window moves
    # with a clean-up cut removing 4-6 s, the jump to the second person happens at 4 s of output
    txt = engine.camera_commands(an, path, 0.0, 8.0, 25.0, keeps=[(0.0, 4.0), (6.0, 10.0)])
    times = [float(ln.split()[0]) for ln in txt.splitlines() if ln]
    assert any(3.9 < t < 4.1 for t in times)


@pytest.mark.parametrize("opts", [
    {"mode": "split"},                                  # no webcam anywhere: falls back to face follow
    {"mode": "center", "frame": {"x": 0.8, "y": 0.5, "zoom": 2}},
    {"mode": "blur", "bg": "color", "bg_color": "#2244FF", "frame": {"x": 0.5, "y": 0.3, "zoom": 1.0}},
    {"mode": "split", "cam": {"x": 0.7, "y": 0.0, "w": 0.3, "h": 0.3}, "frame": {"x": 0.3, "y": 0.5, "zoom": 1.5}},
])
def test_render_layouts(tmp_path, sample_video, opts):
    out = tmp_path / "clip.mp4"
    engine.render_clip(sample_video, [], 1.0, 4.0, "", out,
                       engine.RenderOptions(preset="ultrafast", encoder="x264", captions=False, title=False, **opts))
    assert out.exists() and 2.5 < engine.probe_duration(out) < 4.5
    size = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                           "-of", "csv=p=0", str(out)], capture_output=True, text=True).stdout.strip()
    assert size == "1080,1920"


def test_clean_layout():
    assert engine.clean_layout({"mode": "nope"}) is None
    lay = engine.clean_layout({"mode": "blur", "bg": "color", "bg_color": "#abcdef", "seam": 0, "split": 2,
                               "frame": {"x": 2, "y": None, "zoom": 9}, "subject": {"t": 3.333, "x": 0.5, "y": -1},
                               "cam": {"x": 0.1, "y": 0.1, "w": 0.3, "h": 0.3}})
    assert lay["bg_color"] == "#ABCDEF" and lay["seam"] is False and lay["split"] == 0.7
    assert lay["frame"] == {"x": 1.0, "y": None, "zoom": 4.0}
    assert lay["subject"] == {"t": 3.33, "x": 0.5, "y": 0.0}
    assert engine.clean_layout(lay, per_clip=False) == {"mode": "blur", "bg": "color", "bg_color": "#ABCDEF",
                                                       "seam": False, "split": 0.7}


def test_auto_picks_a_layout_per_shot():
    two = [_track(0, 0.1, lambda i: 0.3 if i % 20 < 10 else 0.0, n=40),
           _track(1, 0.75, lambda i: 0.0 if i % 20 < 10 else 0.3, n=40)]
    one = [_track(2, 0.4, lambda i: 0.3, n=70, shot=1, start=40)]
    an = _analysis(two + one, cuts=[4.0, 7.0])
    an["detail"] = [[0.01, 0.01, 0.01]] * 70 + [[0.12, 0.15, 0.11]] * 30  # a screen with text in the last shot
    modes = [reframe.auto_mode(an, sh["a"], sh["b"]) for sh in reframe.shots(an)]
    assert modes == ["duo", "face", "blur"]
    an["detail"] = [[0.01, 0.01, 0.01]] * 100
    assert reframe.auto_mode(an, 7.0, 10.0) == "action"
    # a webcam box with the streamer in it: split screen
    cam = {"x": 0.35, "y": 0.2, "w": 0.3, "h": 0.4}
    assert reframe.auto_mode(an, 4.0, 7.0, cam) == "split"
    wins = reframe.duo_windows(an, 0.0, 4.0)
    assert wins[0][0] < wins[1][0] and all(abs(w[2] * 1920 / (w[3] * 1080) - 1080 / 960) < 0.01 for w in wins)


def test_plan_shots_overrides_and_fallbacks():
    two = [_track(0, 0.1, lambda i: 0.3 if i % 20 < 10 else 0.0, n=50),
           _track(1, 0.75, lambda i: 0.0 if i % 20 < 10 else 0.3, n=50)]
    an = _analysis(two + [_track(2, 0.4, lambda i: 0.3, shot=1, start=50)], cuts=[5.0])
    plan = engine.plan_shots(engine.RenderOptions(mode="auto"), an, 1.0, 9.0)
    assert [(p["id"], p["mode"], p["a"], p["b"]) for p in plan] == [("0", "duo", 1.0, 5.0), ("5.00", "face", 5.0, 9.0)]
    frame = {"x": 0.3, "y": 0.5, "zoom": 1.5}
    o = engine.RenderOptions(mode="auto", shots={"5.00": {"mode": "center", "frame": frame}, "0": {"mode": "pip"}})
    plan = engine.plan_shots(o, an, 1.0, 9.0)
    assert plan[0]["mode"] == "face"  # pip without a webcam box falls back
    assert plan[1]["mode"] == "center" and plan[1]["frame"] == frame
    segs = engine._out_segments(plan, 1.0, [(1.0, 3.0), (6.0, 9.0)])  # clean-up cut from 3 to 6 s
    assert [(round(s["oa"], 2), round(s["ob"], 2), s["spec"]["mode"]) for s in segs] == [(0.0, 2.0, "face"), (2.0, 5.0, "center")]


@pytest.mark.parametrize("opts", [
    {"mode": "pip", "cam": {"x": 0.7, "y": 0.0, "w": 0.3, "h": 0.3}},
    {"mode": "pip", "cam": {"x": 0.7, "y": 0.0, "w": 0.3, "h": 0.3}, "pip": {"shape": "circle", "pos": "bl", "size": 0.5}},
    {"mode": "action"},
    {"mode": "duo"},  # no two people in the test pattern: face follow
])
def test_render_new_layouts(tmp_path, sample_video, opts):
    out = tmp_path / "clip.mp4"
    engine.render_clip(sample_video, [], 1.0, 4.0, "", out,
                       engine.RenderOptions(preset="ultrafast", encoder="x264", captions=False, title=False, **opts))
    assert out.exists() and 2.5 < engine.probe_duration(out) < 4.5


def test_render_several_layouts_in_one_clip(tmp_path, sample_video):
    an = engine.blank_analysis(sample_video)
    an.update(a=0.0, b=12.0, n=120, cuts=[3.0], motion=[None] * 120, detail=[[0, 0, 0]] * 120)
    o = engine.RenderOptions(preset="ultrafast", encoder="x264", captions=False, title=False, mode="face",
                             shots={"3.00": {"mode": "blur"}})
    out = tmp_path / "mixed.mp4"
    engine.render_clip(sample_video, [], 1.0, 6.0, "", out, o, analysis=an)
    assert 4.9 < engine.probe_duration(out) < 5.6


def test_upscale_skips_safely(tmp_path, sample_video, monkeypatch):
    v = tmp_path / "v.mp4"
    v.write_bytes(sample_video.read_bytes())
    monkeypatch.setattr(engine.upscale, "upscaler_exe", lambda folder, download_ok=True: None)
    assert engine.upscale_video(v, tmp_path / "tools") is False
    assert v.read_bytes() == sample_video.read_bytes()


def test_old_face_default_moves_to_auto(tmp_path):
    import json
    from clipstudio.settings import Settings
    p = tmp_path / "settings.json"
    p.write_text(json.dumps({"render": {"mode": "face", "font_size": 90}}))
    s = Settings(p).get()
    assert s["render"]["mode"] == "auto" and s["render"]["font_size"] == 90
    p.write_text(json.dumps({"layouts_v2": True, "render": {"mode": "face"}}))
    assert Settings(p).get()["render"]["mode"] == "face"  # chosen after the change: kept
