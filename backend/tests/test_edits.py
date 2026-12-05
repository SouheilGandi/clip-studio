"""Edits: one short video stitched from several moments (edits.py), picked, stored, rendered."""
import json
import subprocess
import time

import pytest
from fastapi.testclient import TestClient

from clipstudio import api, edits, engine, publish
from clipstudio.ai import picker, router
from clipstudio.ai.prompt import final_prompt
from clipstudio.db import DB

from test_picker import STORY, _segs


def _len(path) -> float:
    return engine.probe_duration(path)


# ----------------------------------------------------------------- timeline
def test_timeline_overlaps_transitions():
    parts = [{"s": 0, "e": 10}, {"s": 50, "e": 58}, {"s": 100, "e": 106}]
    assert edits.offsets(parts) == pytest.approx([0, 10 - edits.TR_S, 18 - 2 * edits.TR_S])
    assert edits.total(parts) == pytest.approx(24 - 2 * edits.TR_S)


def test_clean_validates_with_readable_reasons():
    ok = edits.clean({"kind": "story", "parts": [{"s": 1, "e": 9, "tr": "zoom"}, {"s": 40, "e": 48, "tr": "nope"}]})
    assert ok["kind"] == "story" and ok["parts"][1]["tr"] == edits.DEFAULT_TR
    with pytest.raises(edits.EditError, match="at least 2"):
        edits.clean({"parts": [{"s": 1, "e": 9}]})
    with pytest.raises(edits.EditError, match="at most 15"):
        edits.clean({"parts": [{"s": 1, "e": 30}, {"s": 40, "e": 48}]})
    with pytest.raises(edits.EditError, match="the most is 60"):
        edits.clean({"parts": [{"s": i * 20, "e": i * 20 + 14} for i in range(5)]})
    with pytest.raises(edits.EditError, match="at most 6"):
        edits.clean({"parts": [{"s": i * 20, "e": i * 20 + 3} for i in range(7)]})


def test_fit_drops_moments_from_the_end_to_stay_under_60s():
    parts = [{"s": i * 20, "e": i * 20 + 14} for i in range(6)]
    fitted = edits.fit(parts)
    assert edits.total(fitted) <= edits.MAX_TOTAL_S and fitted == parts[:len(fitted)]


def test_remap_moves_words_onto_the_edit_timeline():
    segs = _segs(STORY)
    parts = [{"s": 10.0, "e": 13.6}, {"s": 3.3, "e": 6.4}]  # "My bank called..." then "Nobody tells you..."
    out = edits.remap_segs(segs, parts)
    assert out[0]["text"].startswith("My bank") and out[1]["text"].startswith("Nobody")
    assert out[0]["words"][0]["s"] == pytest.approx(0.2, abs=0.05)  # "My" starts at 10.2
    assert out[1]["words"][0]["s"] >= edits.offsets(parts)[1] - 0.01
    assert all(w["e"] <= edits.total(parts) + 0.01 for s in out for w in s["words"])
    assert publish.text_for({"edit": {"parts": parts}}, segs).startswith("My bank called")


def test_compilation_counts_down_story_has_no_cards():
    parts = [{"s": 0, "e": 5}, {"s": 10, "e": 15}, {"s": 20, "e": 25}]
    assert [c["text"] for c in edits.cards({"kind": "compilation", "parts": parts})] == ["#3", "#2", "#1"]
    assert edits.cards({"kind": "story", "parts": parts}) == []
    ass = "[V4+ Styles]\nStyle: Cap,x\n\n[Events]\nFormat: x\n"
    out = edits.add_cards(ass, edits.cards({"kind": "compilation", "parts": parts}), 0.0)
    assert "Style: Card" in out and out.count("Dialogue:") == 3 and "#1" in out


def test_edits_banned_reads_the_rules():
    assert publish.edits_banned({"other_rules": ["No compilations or montages"]})
    assert publish.edits_banned({"other_rules": []}, "Compilations are not allowed.\nUse the sound.")
    assert publish.edits_banned({"other_rules": ["Post daily", "Make compilations of the best goals"]}) is None


# ----------------------------------------------------------------- the working video
@pytest.mark.parametrize("tr", list(edits.TRANSITIONS))
def test_build_joins_parts_with_each_transition(tmp_path, sample_video, tr):
    parts = [{"s": 1.0, "e": 4.0, "tr": "fade"}, {"s": 7.0, "e": 10.0, "tr": tr}]
    out = edits.build(sample_video, parts, tmp_path / "e.mp4")
    assert abs(_len(out) - edits.total(parts)) < 0.25
    assert engine.has_audio(out)


def test_ensure_caches_by_parts_and_renders_with_cards(tmp_path, sample_video):
    from conftest import FAKE_SEGS
    ed = {"kind": "compilation", "parts": [{"s": 0.5, "e": 4.0, "tr": "fade"}, {"s": 4.5, "e": 9.5, "tr": "swipe"},
                                           {"s": 1.0, "e": 3.0, "tr": "flash"}]}
    video, segs, total = edits.ensure(tmp_path, 7, sample_video, FAKE_SEGS, ed)
    mtime = video.stat().st_mtime
    assert edits.ensure(tmp_path, 7, sample_video, FAKE_SEGS, ed)[0].stat().st_mtime == mtime  # reused
    assert segs[0]["text"].startswith("Nobody") and abs(_len(video) - total) < 0.25
    out = tmp_path / "clips" / "edit.mp4"
    engine.render_clip(video, segs, 0.0, total, "Top 3 moments", out,
                       engine.RenderOptions(mode="center", preset="ultrafast", pad=0.0),
                       cards=edits.cards(ed))
    assert out.exists() and abs(_len(out) - total) < 0.3
    ed2 = {**ed, "parts": ed["parts"][:2]}
    video2, _s, total2 = edits.ensure(tmp_path, 7, sample_video, FAKE_SEGS, ed2)
    assert abs(_len(video2) - total2) < 0.25  # new parts: made again


# ----------------------------------------------------------------- picking
def _ask_with_edit(calls):
    def ask(prompt, settings, log=None, parse=lambda r: r, tier=None):
        calls.append((tier, prompt))
        if prompt.startswith("You are scouting"):
            return parse(json.dumps([
                {"start": 3.0, "end": 10.0, "hook": "Nobody tells you", "why": "money", "potential": 80},
                {"start": 10.0, "end": 21.0, "hook": "My bank called", "why": "story", "potential": 70}])), "fake"
        if prompt.startswith("You are the senior editor"):
            return parse(json.dumps([
                {"id": 1, "start": 3, "end": 10, "start_quote": "Nobody tells you this about",
                 "end_quote": "everything in one day.", "title": "He lost it all", "why": "loss",
                 "marks": {"hook": 9, "payoff": 8, "standalone": 9, "emotion": 8, "reach": 9}, "keep": True},
                {"edit": "story", "title": "From zero to rich", "why": "the loss and the comeback", "score": 81,
                 "moments": [
                     {"id": 1, "start": 3.3, "end": 9.8, "start_quote": "Nobody tells you this",
                      "end_quote": "in one day."},
                     {"id": 2, "start": 10.0, "end": 13.6, "start_quote": "My bank called at",
                      "end_quote": "in the morning.", "transition": "dip"},
                     {"id": 2, "start": 13.8, "end": 20.8, "start_quote": "Then I rebuilt it",
                      "end_quote": "the real lesson.", "transition": "zoom"}]}])), "fake"
        raise AssertionError(prompt[:60])
    return ask


def test_pick_asks_for_edits_in_the_same_call_and_snaps_their_moments():
    segs = _segs(STORY)
    calls = []
    picks, _p, report = picker.pick(segs, 30, {}, n=1, min_len=3, max_len=30, ask=_ask_with_edit(calls),
                                    edits="auto")
    assert [c[0] for c in calls] == ["scan", "final"] and "EDITS:" in calls[1][1] and "0 to 3" in calls[1][1]
    clips = [p for p in picks if not p.get("edit")]
    eds = [p for p in picks if p.get("edit")]
    assert len(clips) == 1 and len(eds) == 1 and report["edits"] == 1
    ed = eds[0]
    assert ed["edit"]["kind"] == "story" and ed["score"] == 81 and ed["start"] == 0
    assert [p["tr"] for p in ed["edit"]["parts"]][1:] == ["dip", "zoom"]
    words = picker.all_words(segs)
    texts = [picker.clip_text(words, p["s"], p["e"]) for p in ed["edit"]["parts"]]
    assert texts[0].startswith("Nobody") and texts[1].startswith("My bank") and texts[2].endswith("lesson.")
    assert edits.MIN_TOTAL_S <= ed["end"] <= edits.MAX_TOTAL_S


def test_no_edits_asked_means_none_in_the_prompt_or_the_picks():
    segs = _segs(STORY)
    calls = []
    picks, _p, _r = picker.pick(segs, 30, {}, n=1, min_len=3, max_len=30, ask=_ask_with_edit(calls))
    assert "EDITS:" not in calls[1][1] and not any(p.get("edit") for p in picks)
    assert "exactly 2" in final_prompt("", "1:00", 3, 10, 60, edits=2)


def test_db_keeps_edits_and_learning_skips_them(tmp_path):
    db = DB(tmp_path / "db.sqlite")
    jid = db.add_job("x", {})
    ed = {"kind": "story", "parts": [{"s": 1, "e": 9, "tr": "fade"}, {"s": 40, "e": 49, "tr": "zoom"}]}
    ids = db.replace_clips(jid, [{"start": 0, "end": 16.6, "title": "e", "edit": ed},
                                 {"start": 5, "end": 30, "title": "c"}])
    c = db.clip(ids[0])
    assert c["edit"]["parts"] == ed["parts"] and c["edit"]["total"] == pytest.approx(16.6)
    assert db.clip(ids[1])["edit"] is None
    db.update_clip(ids[0], status="approved")
    db.update_clip(ids[1], status="approved")
    assert [x["id"] for x in db.feedback_clips(None)] == [ids[1]]


# ----------------------------------------------------------------- end to end
def _wait_clip(client, cid, timeout=120):
    end = time.time() + timeout
    while time.time() < end:
        c = client.get(f"/clips/{cid}").json()
        if c["status"] in ("ready", "failed"):
            return c
        time.sleep(0.3)
    raise AssertionError(f"clip stuck: {c}")


def test_make_and_change_an_edit_through_the_api(tmp_path, sample_video, monkeypatch):
    from conftest import FAKE_SEGS
    from test_api import _wait
    monkeypatch.setattr(engine, "transcribe", lambda *a, **k: (FAKE_SEGS, 12.0, "en", "cpu"))
    monkeypatch.setattr(router.PROVIDERS["claude"], "available", lambda s: (True, "fake"))
    monkeypatch.setattr(router.PROVIDERS["claude"], "complete", lambda p, s:
                        '[{"start": 0.5, "end": 5, "title": "Money secret"}]')
    with TestClient(api.create_app(home=tmp_path / "home")) as client:
        client.put("/settings", json={"work_dir": str(tmp_path / "work"),
                                      "render": {"preset": "ultrafast", "mode": "center"}, "picker": "classic"})
        jid = client.post("/jobs", json={"sources": [str(sample_video)]}).json()["ids"][0]
        assert _wait(client, jid)["status"] == "done"
        # too short, then a good one (moments may repeat in a manual edit)
        r = client.post(f"/jobs/{jid}/edits", json={"parts": [{"s": 0, "e": 4}, {"s": 5, "e": 9}]})
        assert r.status_code == 409 and "at least 15" in r.json()["detail"]
        r = client.post(f"/jobs/{jid}/edits", json={"kind": "compilation", "title": "Best bits",
                                                     "parts": [{"s": 0.5, "e": 8.5}, {"s": 3, "e": 11, "tr": "swipe"}]})
        assert r.status_code == 200, r.text
        cid = r.json()["id"]
        c = _wait_clip(client, cid)
        assert c["status"] == "ready", c
        assert c["start"] == 0 and c["end"] == pytest.approx(16 - edits.TR_S, abs=0.05)
        assert abs(_len(c["path"]) - c["end"]) < 0.4
        tr = client.get(f"/clips/{cid}/transcript").json()
        assert tr[0]["text"].startswith("Nobody")
        p = client.get(f"/clips/{cid}/preview", params={"start": 0, "end": c["end"]}).json()
        assert p["url"].startswith(f"/clips/{cid}/preview/") and client.get(p["url"]).status_code == 200
        assert client.get(f"/clips/{cid}/source").status_code == 200
        look = client.get(f"/clips/{cid}/look").json()
        assert look["pad"] == 0 and [x["text"] for x in look["cards"]] == ["#2", "#1"]
        # new moments: range resets to the whole edit, caption edits go
        client.patch(f"/clips/{cid}", json={"captions": [{"s": 0, "e": 2, "text": "hi"}]})
        r = client.patch(f"/clips/{cid}", json={"edit": {"kind": "story", "parts": [
            {"s": 0.5, "e": 9.5}, {"s": 4, "e": 11, "tr": "zoom"}]}})
        assert r.status_code == 200, r.text
        c = r.json()
        assert c["edit"]["kind"] == "story" and c["captions"] is None and c["needs_render"] == 1
        assert c["end"] == pytest.approx(16 - edits.TR_S, abs=0.05)
        r = client.patch(f"/clips/{cid}", json={"edit": {"parts": [{"s": 0, "e": 12}] * 6}})  # 70 s
        assert r.status_code == 409 and "the most is 60" in r.json()["detail"]
        assert client.get(f"/jobs/{jid}/edits-allowed").json()["allowed"] is True
        # normal clips still use the project's source
        normal = next(x for x in client.get(f"/jobs/{jid}").json()["clips"] if not x["edit"])
        assert client.get(f"/clips/{normal['id']}/preview", params={"start": 0, "end": 5}).json()["url"].startswith(
            f"/jobs/{jid}/preview/")


# ----------------------------------------------------------------- several videos (Part 2)
@pytest.fixture(scope="session")
def other_video(tmp_path_factory):
    """A second, differently shaped video with no sound."""
    p = tmp_path_factory.mktemp("media2") / "Other Talk.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=720x1280:rate=30:duration=12",
                    "-c:v", "libx264", "-preset", "ultrafast", str(p)], check=True)
    return p


def test_build_joins_videos_of_different_shapes_and_silence(tmp_path, sample_video, other_video):
    srcs = {None: sample_video, 9: other_video}
    parts = [{"s": 1.0, "e": 5.0, "tr": "fade"}, {"s": 2.0, "e": 6.0, "tr": "swipe", "job": 9},
             {"s": 6.0, "e": 9.0, "tr": "flash"}]
    out = edits.build(lambda j: srcs[j], parts, tmp_path / "multi.mp4")
    from clipstudio import reframe
    assert reframe.probe_size(out) == (1280, 720)  # the first video's frame
    assert abs(_len(out) - edits.total(parts)) < 0.3 and engine.has_audio(out)


def test_remap_and_clean_per_project():
    a = _segs("Alpha one two three four. Alpha five six seven eight.")
    b = _segs("Bravo one two three four. Bravo five six seven eight.")
    parts = [{"s": 0.0, "e": 2.5}, {"s": 0.0, "e": 2.5, "job": 7}]
    out = edits.remap_segs(lambda j: b if j == 7 else a, parts)
    assert out[0]["text"].startswith("Alpha") and out[1]["text"].startswith("Bravo")
    ed = edits.clean({"parts": [{"s": 0, "e": 9}, {"s": 0, "e": 9, "job": "7"}]}, lambda j: 5.0 if j == 7 else 100)
    assert ed["parts"][1] == {"s": 0, "e": 5.0, "tr": "fade", "job": 7}
    assert edits.jobs_of(ed, 3) == [3, 7]


def test_draft_prompt_and_build_map_videos_to_projects():
    from clipstudio.ai import draft
    va = {"job": 3, "title": "Podcast A", "duration": 30, "segs": _segs(STORY), "clips": [(3, 10)]}
    vb = {"job": 8, "title": "Podcast B", "duration": 30, "segs": _segs(STORY), "clips": [(10, 21)]}
    p = draft.draft_prompt([va, vb], "the comeback", "story")
    assert "### Video 1: Podcast A" in p and "### Video 2: Podcast B" in p and "the comeback" in p
    assert '"story"' in p
    raw = json.dumps({"edit": "story", "title": "Broke to rich", "why": "loss then comeback", "score": 77, "moments": [
        {"video": 1, "start": 3.3, "end": 9.8, "start_quote": "Nobody tells you this", "end_quote": "in one day."},
        {"video": 2, "start": 10.0, "end": 13.6, "start_quote": "My bank called at", "end_quote": "in the morning.",
         "transition": "dip"},
        {"video": 2, "start": 13.8, "end": 20.8, "start_quote": "Then I rebuilt it", "end_quote": "the real lesson.",
         "transition": "zoom"}]})
    got = draft.parse_draft("Sure! " + raw)
    ed = draft.build(got, [va, vb])
    assert [p["job"] for p in ed["parts"]] == [3, 8, 8] and ed["kind"] == "story"
    assert edits.MIN_TOTAL_S <= edits.total(ed["parts"]) <= edits.MAX_TOTAL_S
    with pytest.raises(draft.DraftError):
        draft.build({**got, "moments": got["moments"][:1]}, [va, vb])


def test_long_videos_show_only_around_their_clips():
    from clipstudio.ai import draft
    long = [{"s": i * 10.0, "e": i * 10.0 + 9, "text": f"line {i} " + "word " * 60} for i in range(2000)]
    txt = draft.videos_text([{"job": 1, "title": "Long", "duration": 20000, "segs": long, "clips": [(500, 540)]}])
    assert "[500.0]" in txt and "[0.0]" not in txt


def test_draft_an_edit_across_two_videos_through_the_api(tmp_path, sample_video, monkeypatch):
    from conftest import FAKE_SEGS
    from test_api import _wait
    monkeypatch.setattr(engine, "transcribe", lambda *a, **k: (FAKE_SEGS, 12.0, "en", "cpu"))
    monkeypatch.setattr(router.PROVIDERS["claude"], "available", lambda s: (True, "fake"))

    def complete(prompt, s):
        if prompt.startswith("You are a senior short-form editor"):
            assert "### Video 1" in prompt and "### Video 2" in prompt and "money" in prompt
            return json.dumps({"edit": "compilation", "title": "Money lessons", "why": "same lesson twice",
                               "score": 70, "moments": [
                                   {"video": 1, "start": 0.5, "end": 9.5, "start_quote": "Nobody tells you",
                                    "end_quote": "then rebuilt it."},
                                   {"video": 2, "start": 0.5, "end": 9.5, "start_quote": "Nobody tells you",
                                    "end_quote": "then rebuilt it.", "transition": "flash"}]})
        return '[{"start": 0.5, "end": 5, "title": "Money secret"}]'
    monkeypatch.setattr(router.PROVIDERS["claude"], "complete", complete)
    copy = tmp_path / "Second Talk.mp4"
    copy.write_bytes(sample_video.read_bytes())
    with TestClient(api.create_app(home=tmp_path / "home")) as client:
        client.put("/settings", json={"work_dir": str(tmp_path / "work"),
                                      "render": {"preset": "ultrafast", "mode": "center"}, "picker": "classic"})
        camp = client.post("/campaigns", json={"name": "Money"}).json()["id"]
        jid = client.post("/jobs", json={"sources": [str(sample_video)], "campaign_id": camp}).json()["ids"][0]
        assert _wait(client, jid)["status"] == "done"
        with client.websocket_connect("/ws") as ws:
            r = client.post("/edits/draft", json={"campaign_id": camp, "theme": "money", "sources": [str(copy)]})
            assert r.status_code == 200, r.text
            ev = {}
            end = time.time() + 180
            while time.time() < end:
                ev = ws.receive_json()
                if ev.get("type") == "edit_draft" and ev["status"] in ("done", "failed"):
                    break
        assert ev["status"] == "done", ev
        c = client.get(f"/clips/{ev['clip_id']}").json()
        jobs = [p.get("job") for p in c["edit"]["parts"]]
        assert c["status"] == "ready" and c["title"] == "Money lessons" and jobs[0] is None and jobs[1] not in (None, c["job_id"])
        assert c["end"] == pytest.approx(edits.total(c["edit"]["parts"]), abs=0.05)
        assert "money" in c["why"]
        tr = client.get(f"/clips/{c['id']}/transcript").json()
        assert len(tr) == 2 and all(t["text"].startswith("Nobody") for t in tr)
        # an empty campaign can't draft
        empty = client.post("/campaigns", json={"name": "Empty"}).json()["id"]
        assert client.post("/edits/draft", json={"campaign_id": empty}).status_code == 409


def test_moments_are_at_least_3_s_and_take_the_campaign_transition():
    from clipstudio import edits as E
    import pytest as _pt
    with _pt.raises(E.EditError):
        E.clean({"parts": [{"s": 0, "e": 2}, {"s": 10, "e": 25}]}, 100)
    ed = E.clean({"parts": [{"s": 0, "e": 8}, {"s": 10, "e": 22}]}, 100, default_tr="swipe")
    assert [p["tr"] for p in ed["parts"]] == ["swipe", "swipe"]
    ed = E.clean({"parts": [{"s": 0, "e": 8}, {"s": 10, "e": 22, "tr": "flash"}]}, 100, default_tr="swipe")
    assert ed["parts"][1]["tr"] == "flash"
