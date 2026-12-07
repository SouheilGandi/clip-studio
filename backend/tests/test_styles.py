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


def test_ass_scale_matches_libass(tmp_path):
    """The preview scales CSS font sizes by `scale` so its text is as big as libass draws it."""
    import subprocess
    from PIL import Image, ImageFont
    fonts = {f["name"]: f for f in styles.list_fonts(tmp_path)}
    assert abs(fonts["Archivo Black"]["scale"] - 0.742) < 0.01
    assert abs(fonts["Poppins ExtraBold"]["scale"] - 0.568) < 0.01
    d = styles.fonts_dir(tmp_path)
    for name in ("Archivo Black", "Poppins ExtraBold"):
        f = fonts[name]
        (tmp_path / "t.ass").write_text(
            "[Script Info]\nPlayResX: 1080\nPlayResY: 1920\n\n[V4+ Styles]\n"
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
            "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
            f"Style: A,{name},100,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,5,10,10,0,1\n\n"
            "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
            "Dialogue: 0,0:00:00.00,0:00:01.00,A,,0,0,0,,WAIT FOR IT\n")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=black:s=1080x1920:d=0.1",
                        "-vf", f"ass=t.ass:fontsdir={d}", "-frames:v", "1", "t.png"], cwd=tmp_path, check=True)
        box = Image.open(tmp_path / "t.png").convert("L").getbbox()
        want = ImageFont.truetype(str(d / f["file"]), round(100 * f["scale"])).getbbox("WAIT FOR IT")
        assert abs((box[2] - box[0]) - (want[2] - want[0])) < 0.05 * (want[2] - want[0]), name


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


# ----------------------------------------------------------------- cutting (full editor, PR 1)
def _loud(t0, db, hop=0.05):
    return {"t0": t0, "hop": hop, "db": db}


def test_pause_cut_waits_for_the_word_to_really_end():
    from clipstudio import styles
    # the transcript says "hey" ends at 1.0, but its sound lasts until 1.4; then silence until 3.0
    words = [{"w": "hey", "s": 0.5, "e": 1.0}, {"w": "you", "s": 3.0, "e": 3.5}]
    db = [-20.0] * 28 + [-60.0] * 32 + [-20.0] * 20   # 0-1.4 loud, 1.4-3.0 quiet, 3.0-4.0 loud
    loud = _loud(0.0, db)
    words_only = styles.cut_ranges(words, 0.0, 4.0, True, False, "gentle")
    checked = styles.cut_ranges(words, 0.0, 4.0, True, False, "gentle", loud)
    assert words_only == [(1.25, 2.75)]
    assert checked == [(1.65, 2.75)]   # starts 0.25 s after the sound stops, not mid-word


def test_pause_with_a_laugh_inside_is_split_and_flat_audio_falls_back_to_words():
    from clipstudio import styles
    words = [{"w": "so", "s": 0.0, "e": 0.5}, {"w": "yeah", "s": 6.0, "e": 6.5}]
    # quiet 0.5-2.5, a laugh 2.5-3.5 (not in the transcript), quiet 3.5-6.0
    db = [-20.0] * 10 + [-60.0] * 40 + [-25.0] * 20 + [-60.0] * 50 + [-20.0] * 20
    cuts = styles.cut_ranges(words, 0.0, 7.0, True, False, "gentle", _loud(0.0, db))
    assert cuts == [(0.75, 2.25), (3.75, 5.75)]   # the laugh stays
    flat = _loud(0.0, [-30.0] * 140)
    assert styles.cut_ranges(words, 0.0, 7.0, True, False, "gentle", flat) == [(0.75, 5.75)]


def test_short_blip_does_not_break_a_pause():
    from clipstudio import styles
    words = [{"w": "a", "s": 0.0, "e": 0.5}, {"w": "b", "s": 3.0, "e": 3.5}]
    db = [-20.0] * 10 + [-60.0] * 20 + [-20.0] * 2 + [-60.0] * 28 + [-20.0] * 20
    assert styles.cut_ranges(words, 0.0, 4.0, True, False, "gentle", _loud(0.0, db)) == [(0.75, 2.75)]


def test_strength_levels():
    from clipstudio import styles
    words = [{"w": "a", "s": 0.0, "e": 1.0}, {"w": "b", "s": 1.7, "e": 2.5}, {"w": "c", "s": 3.0, "e": 4.0}]
    assert styles.cut_ranges(words, 0.0, 4.0, True, False, "gentle") == []
    assert styles.cut_ranges(words, 0.0, 4.0, True, False, "normal") == [(1.2, 1.5)]
    assert styles.cut_ranges(words, 0.0, 4.0, True, False, "tight") == [(1.15, 1.55), (2.65, 2.85)]
    assert styles.clean_style({"silence_strength": "wild"}) == {"silence_strength": "gentle"}


def test_clip_cuts_mixes_hand_cuts_and_restored_cuts():
    from clipstudio import styles
    words = [{"w": "a", "s": 0.0, "e": 1.0}, {"w": "b", "s": 3.0, "e": 4.0}, {"w": "c", "s": 6.0, "e": 9.0}]
    style = {"cut_silence": True}
    assert styles.clip_cuts(words, 0, 9, style) == [(1.25, 2.75), (4.25, 5.75)]
    # restore the second pause, delete 7-8 by hand (a cut in the middle of the clip)
    assert styles.clip_cuts(words, 0, 9, style, manual=[[7, 8]], keep=[5.0]) == [(1.25, 2.75), (7.0, 8.0)]
    # hand cuts outside the range are clamped; too much cut leaves only the hand cuts
    assert styles.clip_cuts(words, 0, 9, {}, manual=[[-3, 0.5], [8.5, 20]]) == [(0.0, 0.5), (8.5, 9.0)]
    assert styles.clip_cuts(words, 0, 9, {}, manual=[[0, 8.5]]) == []


def test_deleted_words_leave_the_captions():
    from clipstudio import styles
    chunk = {"s": 0.0, "e": 3.0, "text": "one two three",
             "words": [{"w": "one", "s": 0.0, "e": 1.0}, {"w": "two", "s": 1.0, "e": 2.0}, {"w": "three", "s": 2.0, "e": 3.0}]}
    keeps = styles.keep_ranges(0.0, 3.0, [(1.0, 2.0)])
    out = styles.remap_chunks([chunk], 0.0, keeps, False)
    assert out[0]["text"] == "one three"
    assert [w["s"] for w in out[0]["words"]] == [0.0, 1.0]


def test_layout_keeps_cuts_splits_and_restored():
    from clipstudio import engine
    lay = engine.clean_layout({"mode": "center", "cuts": [[5, 6], [1, 1.01], "x", [2, 3]], "splits": [3, 1.5, 3],
                               "keep": [4.2]})
    assert lay["cuts"] == [[2.0, 3.0], [5.0, 6.0]]
    assert lay["splits"] == [1.5, 3.0] and lay["keep"] == [4.2]
    assert "cuts" not in engine.clean_layout({"mode": "center", "cuts": [[1, 2]]}, per_clip=False)
