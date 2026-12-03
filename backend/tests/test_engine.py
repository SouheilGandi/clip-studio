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
