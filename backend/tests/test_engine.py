import pytest

from clipstudio import engine


def test_to_sec():
    assert engine.to_sec("1:23.5") == 83.5
    assert engine.to_sec(12) == 12.0
    assert engine.to_sec("01:01:01") == 3661.0


def test_parse_picks_tolerates_text_and_bad_rows():
    raw = 'Sure! ```json\n[{"start": "0:05", "end": 30, "title": "Hook"}, {"start": 50, "end": 40}, {"x": 1}]\n```'
    picks = engine.parse_picks(raw)
    assert picks == [{"start": 5.0, "end": 30.0, "title": "Hook", "why": "", "score": None}]
    assert engine.parse_picks('[{"start": 1, "end": 9, "score": "140"}]')[0]["score"] == 100


def test_parse_picks_rejects_empty():
    with pytest.raises(ValueError):
        engine.parse_picks("no json here")


@pytest.mark.parametrize("mode", ["center", "blur", "face"])
def test_render_clip_modes(tmp_path, sample_video, mode):
    from conftest import FAKE_SEGS
    out = tmp_path / f"clip_{mode}.mp4"
    engine.render_clip(sample_video, FAKE_SEGS, 1.0, 6.0, "He lost everything", out,
                       engine.RenderOptions(mode=mode, preset="ultrafast"))
    assert out.exists() and out.stat().st_size > 10_000
    assert 4.5 < engine.probe_duration(out) < 7.0
    assert not list(tmp_path.glob("_*"))  # temp files cleaned up


def test_render_clip_cancel(tmp_path, sample_video):
    from conftest import FAKE_SEGS
    with pytest.raises(engine.Cancelled):
        engine.render_clip(sample_video, FAKE_SEGS, 0, 10, "", tmp_path / "c.mp4",
                           engine.RenderOptions(mode="face", preset="ultrafast"), cancel=lambda: True)


def test_download_cancel_while_silent(tmp_path, monkeypatch):
    """Cancel stops a download even when yt-dlp prints nothing (format lookup, stalled link)."""
    import os
    import threading
    import time as _t
    fake = tmp_path / "fakepkgs" / "yt_dlp"
    fake.mkdir(parents=True)
    (fake / "__init__.py").write_text("")
    (fake / "__main__.py").write_text("import time\ntime.sleep(60)\n")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path / "fakepkgs") + os.pathsep + os.environ.get("PYTHONPATH", ""))
    flag = threading.Event()
    threading.Timer(1.0, flag.set).start()
    t0 = _t.time()
    with pytest.raises(engine.Cancelled):
        engine.download("https://example.com/v", tmp_path / "dl", cancel=flag.is_set)
    assert _t.time() - t0 < 5


def test_kill_all_stops_running_downloads(tmp_path, monkeypatch):
    """Quitting the app stops downloads still running (they used to go on in the background)."""
    import os
    import threading
    import time as _t
    fake = tmp_path / "fakepkgs" / "yt_dlp"
    fake.mkdir(parents=True)
    (fake / "__init__.py").write_text("")
    (fake / "__main__.py").write_text("import time\ntime.sleep(60)\n")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path / "fakepkgs") + os.pathsep + os.environ.get("PYTHONPATH", ""))
    err = []
    t = threading.Thread(target=lambda: err.append(pytest.raises(RuntimeError, engine.download,
                                                                  "https://example.com/v", tmp_path / "dl")))
    t0 = _t.time()
    t.start()
    _t.sleep(1.5)
    assert engine._live
    engine.kill_all()
    t.join(10)
    assert not t.is_alive() and _t.time() - t0 < 8 and not engine._live


def test_render_x_clip(tmp_path, sample_video):
    """The X headline version: 1080x1350, same length, temp files cleaned up."""
    from conftest import FAKE_SEGS
    from clipstudio import reframe, styles
    out = tmp_path / "x" / "clip.mp4"
    engine.render_x_clip(sample_video, FAKE_SEGS, 1.0, 6.0, "He lost everything in one single day", out,
                         engine.RenderOptions(preset="ultrafast"), style=styles.resolve_style(),
                         fonts=styles.BUNDLED_FONTS)
    assert reframe.probe_size(out) == (1080, 1350)
    assert 4.5 < engine.probe_duration(out) < 7.0
    assert not list(out.parent.glob("_*"))


def test_x_layout():
    from clipstudio import styles
    st = styles.resolve_style()
    wide = engine.x_layout(1920, 1080, "Short hook", st)
    assert wide["head"] > 0 and wide["vw"] == 1080 and wide["vy"] == wide["head"]
    assert wide["cap_y"] > wide["vy"] + wide["vh"]          # captions in the band under the video
    long = engine.x_layout(1920, 1080, "A much longer hook title that needs to wrap over three lines for sure", st)
    assert long["head"] > wide["head"]
    none = engine.x_layout(1920, 1080, "", st)
    assert none["head"] == 0
    tall = engine.x_layout(1080, 1920, "Hook", st)
    assert tall["vh"] == 1350 - tall["head"] and tall["vw"] < 1080
    ass = styles.build_x_ass([], 0, 5, "Hook", st, wide)
    assert "PlayResY: 1350" in ass and "Style: Head," in ass and "Hook" in ass.splitlines()[-1]


def _pixel(path, x, y):
    import subprocess
    px = subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", "1", "-i", str(path), "-frames:v", "1",
                         "-vf", f"crop=4:4:{x}:{y}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                        capture_output=True, check=True).stdout
    return px[0], px[1], px[2]


def test_logo_placed_by_hand_lands_on_its_spot_in_both_shapes(tmp_path, sample_video):
    import subprocess
    from conftest import FAKE_SEGS
    from clipstudio import styles
    img = tmp_path / "logo.png"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=blue:size=300x120",
                    "-frames:v", "1", str(img)], check=True)
    opts = engine.RenderOptions(mode="center", preset="ultrafast", captions=False, title=False,
                                logo=str(img), logo_scale=0.2, logo_x=0.3, logo_y=0.6)
    out = tmp_path / "v.mp4"
    engine.render_clip(sample_video, FAKE_SEGS, 1.0, 4.0, "", out, opts)
    r, g, b = _pixel(out, int(1080 * 0.3) - 2, int(1920 * 0.6) - 2)
    assert b > 150 and r < 80 and g < 80, (r, g, b)
    # far corner on purpose: the logo stays inside the frame
    opts.logo_x, opts.logo_y = 1.0, 0.0
    engine.render_clip(sample_video, FAKE_SEGS, 1.0, 4.0, "", out, opts)
    r, g, b = _pixel(out, 1080 - 10, 10)
    assert b > 150 and r < 80 and g < 80, (r, g, b)
    # the X 4:5 version gets the logo at the same relative spot
    opts.logo_x, opts.logo_y = 0.3, 0.6
    xo = tmp_path / "x" / "clip.mp4"
    engine.render_x_clip(sample_video, FAKE_SEGS, 1.0, 4.0, "Headline", xo, opts, style=styles.resolve_style(),
                         fonts=styles.BUNDLED_FONTS)
    r, g, b = _pixel(xo, int(1080 * 0.3) - 2, int(1350 * 0.6) - 2)
    assert b > 150 and r < 80 and g < 80, (r, g, b)
    assert 2.5 < engine.probe_duration(xo) < 4.5


def test_rules_keep_logo_spot_in_range():
    from clipstudio.campaigns import normalize_rules
    r = normalize_rules({"logo_x": 1.7, "logo_y": "0.25"})
    assert r["logo_x"] == 1.0 and r["logo_y"] == 0.25
    assert normalize_rules({})["logo_x"] is None
