import json

from clipstudio.ai import learn, picker, router, signals
from clipstudio.ai.signals import Signals
from clipstudio.db import DB


def _segs(text: str, t0: float = 0.0, step: float = 0.5) -> list[dict]:
    """One transcript line per sentence, words every `step` seconds."""
    segs, t = [], t0
    for sent in [s.strip() + "." for s in text.split(".") if s.strip()]:
        words = []
        for w in sent.split():
            words.append({"w": w, "s": round(t, 2), "e": round(t + step - 0.1, 2)})
            t += step
        segs.append({"s": words[0]["s"], "e": words[-1]["e"], "text": sent, "words": words})
        t += 0.4
    return segs


STORY = ("So um anyway welcome back guys. Nobody tells you this about money. I lost everything in one day. "
         "My bank called at six in the morning. Then I rebuilt it all in a year. That is the real lesson. "
         "Anyway subscribe and see you next time")


# ----------------------------------------------------------------- boundaries
def test_snap_uses_quotes_and_lands_on_word_edges():
    segs = _segs(STORY)
    words = picker.all_words(segs)
    s, e, quoted = picker.snap(words, 0.0, 40.0, "Nobody tells you this", "the real lesson.", 5, 60)
    first = next(w for w in words if w["w"] == "Nobody")
    last = next(w for w in words if w["w"] == "lesson.")
    assert quoted
    assert first["s"] - 0.2 <= s <= first["s"] and s >= 0
    assert last["e"] <= e <= last["e"] + 0.4
    assert "welcome" not in picker.clip_text(words, s, e) and "subscribe" not in picker.clip_text(words, s, e)


def test_snap_without_quotes_still_snaps_and_caps_length():
    segs = _segs(STORY)
    words = picker.all_words(segs)
    s, e, quoted = picker.snap(words, 3.33, 100.0, "", "", 5, 12)
    assert not quoted
    assert any(abs(w["s"] - s) < 0.2 for w in words)
    assert e - s <= 12 + 0.5


def test_snap_tolerates_punctuation_and_case():
    words = picker.all_words(_segs(STORY))
    _s, e, quoted = picker.snap(words, 0, 40, "NOBODY tells you, this", "real LESSON", 5, 60)
    assert quoted and e > 20


# ----------------------------------------------------------------- signals
def test_signals_tag_hot_lines():
    sig = Signals({"heat": [[10, 20, 1.0], [20, 30, 0.2]], "chat": [], "loud": [-30.0] * 60}, 60)
    assert "replayed 100%" in sig.tag(12, 15)
    assert sig.tag(22, 25) == ""
    assert sig.window(10, 20)["replay"] == 1.0
    assert sig.hotspots(0, 60)[0][0] == 10


def test_signals_loud_and_chat_spikes():
    loud = [-30.0] * 120
    loud[50] = -12.0
    chat = [5] * 30
    chat[9] = 40  # seconds 90-100
    sig = Signals({"heat": [], "chat": chat, "loud": loud}, 300)
    assert "loud" in sig.tag(49, 52)
    assert "chat x" in sig.tag(92, 95)
    assert sig.tag(10, 20) == ""


def test_parse_heatmap_normalises():
    info = {"heatmap": [{"start_time": 0, "end_time": 5, "value": 0.5}, {"start_time": 5, "end_time": 10, "value": 0.25}]}
    assert signals.parse_heatmap(info) == [[0.0, 5.0, 1.0], [5.0, 10.0, 0.5]]
    assert signals.twitch_video_id("https://www.twitch.tv/videos/2300000000") == "2300000000"
    assert signals.twitch_video_id("https://youtu.be/x") is None


def test_collect_caches_and_survives_failures(tmp_path, monkeypatch):
    monkeypatch.setattr(signals, "youtube_heatmap", lambda url: (_ for _ in ()).throw(RuntimeError("offline")))
    sig = signals.collect(tmp_path, None, "https://youtu.be/x", 30)
    assert sig["sources"] == [] and not (tmp_path / "signals.json").exists()  # no video: retried later


# ----------------------------------------------------------------- the passes
def _fake_ask(calls):
    def ask(prompt, settings, log=None, parse=lambda r: r, tier=None):
        calls.append((tier, prompt))
        if prompt.startswith("You are scouting"):
            return parse(json.dumps([
                {"start": 21.0, "end": 26.0, "hook": "Anyway subscribe and see", "why": "outro", "potential": 30},
                {"start": 3.0, "end": 25.0, "hook": "Nobody tells you this", "why": "money", "potential": 80}])), "fake"
        if prompt.startswith("You are the senior editor"):
            assert "Candidate 1" in prompt and "Candidate 2" in prompt
            return parse(json.dumps([
                {"id": 1, "start": 3, "end": 20, "start_quote": "Nobody tells you this about",
                 "end_quote": "That is the real lesson.", "title": "He lost it all",
                 "why": "loss + comeback", "marks": {"hook": 9, "payoff": 8, "standalone": 9, "emotion": 8, "reach": 9},
                 "reasons": {"hook": "bold claim"}, "keep": True, "doubt": "strong"},
                {"id": 2, "start": 30, "end": 40, "start_quote": "Anyway subscribe and", "end_quote": "next time.",
                 "title": "Outro", "why": "-", "marks": {"hook": 2, "payoff": 1, "standalone": 3, "emotion": 1, "reach": 2},
                 "keep": False, "doubt": "warm-up"}])), "fake"
        if prompt.startswith("You are a harsh critic"):
            return parse(json.dumps([{"id": 1, "keep": True, "reason": "strong"},
                                     {"id": 2, "keep": False, "reason": "warm-up"}])), "fake"
        raise AssertionError(prompt[:60])
    return ask


def test_pick_runs_scan_and_final_with_its_verdict_and_snaps():
    segs = _segs(STORY)
    calls = []
    sig = Signals({"heat": [[3, 10, 1.0]]}, 40)
    picks, prov, report = picker.pick(segs, 40, {}, n=1, min_len=3, max_len=40, sig=sig,
                                      taste="\nMY TASTE: x\n", ask=_fake_ask(calls))
    assert [c[0] for c in calls] == ["scan", "final"]  # the critic's verdict comes with the ranking
    assert '"keep"' in calls[1][1]
    assert "<<replayed 100%>>" in calls[0][1] and "MY TASTE" in calls[0][1]
    assert prov == "fake" and report["dropped"] == ["Outro"]
    assert len(picks) == 1
    p = picks[0]
    assert p["title"] == "He lost it all" and p["score"] >= 85
    assert p["scorecard"]["marks"]["hook"] == 9 and p["scorecard"]["critic"] == "strong"
    assert p["scorecard"]["signals"]["replay"] == 1.0
    words = picker.all_words(segs)
    assert picker.clip_text(words, p["start"], p["end"]).startswith("Nobody")
    assert picker.clip_text(words, p["start"], p["end"]).endswith("lesson.")


def test_pick_falls_back_to_scouts_when_ranking_fails():
    segs = _segs(STORY)
    inner = _fake_ask([])

    def ask(prompt, settings, log=None, parse=lambda r: r, tier=None):
        if prompt.startswith("You are the senior editor"):
            raise ValueError("garbled")
        if prompt.startswith("You are a harsh critic"):
            raise ValueError("down")
        return inner(prompt, settings, log, parse, tier)
    picks, _prov, report = picker.pick(segs, 40, {}, n=1, min_len=5, max_len=40, ask=ask)
    assert report["final"].startswith("failed") and len(picks) == 1
    assert picks[0]["score"] == 80


def test_chunks_cover_long_videos_with_overlap():
    assert picker.chunks(600) == [(0.0, 600)]
    parts = picker.chunks(8 * 3600)
    assert len(parts) == 32 and parts[0][0] == 0 and parts[-1][1] == 8 * 3600
    assert all(b[0] < a[1] for a, b in zip(parts, parts[1:]))


def test_score_weights():
    full = {"hook": 10, "payoff": 10, "standalone": 10, "emotion": 10, "reach": 10}
    assert picker.score_of(full, rules=False) == 100
    assert picker.score_of({**full, "rules": 0}, rules=True) < 90
    assert picker.score_of({"hook": 5}, rules=False) is None


def test_router_tier_picks_model():
    s = {"claude_model": "x", "claude_scan_model": "sonnet", "claude_final_model": ""}
    assert router.for_tier(s, "scan")["claude_model"] == "sonnet"
    assert router.for_tier(s, "final")["claude_model"] == "x"


# ----------------------------------------------------------------- learning
def test_feedback_from_reviews_trims_and_added(tmp_path):
    db = DB(tmp_path / "t.db")
    wd = tmp_path / "w"
    wd.mkdir()
    (wd / "transcript.json").write_text(json.dumps(_segs(STORY)), encoding="utf-8")
    cid = db.add_campaign("C")
    old = db.add_job("a", {}, cid)
    db.update_job(old, workdir=str(wd))
    a, b, c = db.replace_clips(old, [{"start": 2, "end": 20, "title": "kept one"},
                                     {"start": 21, "end": 30, "title": "bad one"},
                                     {"start": 30, "end": 40, "title": "trimmed"}])
    db.update_clip(a, status="approved", start=4.0)
    db.update_clip(b, status="rejected")
    db.update_clip(c, start=32.0, end=39.0)
    db.add_clip(old, 5, 15, "mine", "added by you", by_ai=False)
    new = db.add_job("b", {}, cid)
    rows = db.feedback_clips(cid, exclude_job=new)
    assert len(rows) == 4 and not db.feedback_clips(cid, exclude_job=old)
    fb = learn.summarize(rows)
    assert [x["title"] for x in fb["kept"]] == ["kept one"]
    assert [x["title"] for x in fb["rejected"]] == ["bad one"]
    assert [x["title"] for x in fb["added"]] == ["mine"]
    assert fb["trim"] == {"start": 2.0, "end": -0.5, "n": 2}
    block = learn.prompt_block(fb)
    assert "KEPT" in block and "start 2.0s later" in block and "end 0.5s earlier" in block
    assert learn.prompt_block(learn.summarize([])) == ""


def test_scorecard_saved_and_read_back(tmp_path):
    db = DB(tmp_path / "t.db")
    jid = db.add_job("a", {})
    (cid,) = db.replace_clips(jid, [{"start": 1, "end": 9, "score": 70,
                                     "scorecard": {"marks": {"hook": 7}, "reasons": {"hook": "ok"}}}])
    c = db.clip(cid)
    assert c["scorecard"]["marks"]["hook"] == 7 and c["ai_start"] == 1


def test_loudness_track_streams_whole_file(sample_video):
    db = signals.loudness_track(sample_video)
    assert 11 <= len(db) <= 13 and max(db) > -40


def test_compare_report(tmp_path, monkeypatch):
    from clipstudio import compare
    from clipstudio.settings import Settings
    db = DB(tmp_path / "t.db")
    wd = tmp_path / "w"
    wd.mkdir()
    (wd / "transcript.json").write_text(json.dumps(_segs(STORY)), encoding="utf-8")
    jid = db.add_job("talk.mp4", {})
    db.update_job(jid, workdir=str(wd), duration=40, title="Talk")
    fake = _fake_ask([])
    monkeypatch.setattr(compare, "pick_clips", lambda prompt, s: (
        [{"start": 4.0, "end": 12.0, "title": "Old pick", "why": "", "score": 70}], "fake"))
    monkeypatch.setattr(picker.router, "ask", fake)
    text = compare.compare_job(db, Settings(tmp_path / "s.json"), db.job(jid), log=lambda m: None)
    assert "### Classic" in text and "Old pick" in text and "MID-SENTENCE" in text
    assert "### Smart" in text and "He lost it all" in text


def test_critic_flags_weak_picks_only_to_fill_the_count():
    picks, _prov, report = picker.pick(_segs(STORY), 40, {}, n=2, min_len=3, max_len=40, ask=_fake_ask([]))
    assert [p["title"] for p in picks] == ["He lost it all", "Outro"]
    assert picks[1]["scorecard"]["flagged"] and report["flagged_kept"] == ["Outro"] and report["dropped"] == []


def test_snap_moves_off_mid_sentence_using_pauses_without_punctuation():
    # no punctuation at all; sentences are separated by 0.8 s pauses
    words, t = [], 0.0
    for sent in ["so this guy walks in", "and he says nobody owns the land", "that was the craziest day ever"]:
        for w in sent.split():
            words.append({"w": w, "s": round(t, 2), "e": round(t + 0.3, 2)})
            t += 0.4
        t += 0.8
    s, e, _q = picker.snap(words, 4.0, 8.0, "nobody owns the land", "the craziest", 2, 30)
    assert picker.clip_text(words, s, e).startswith("and he says") and picker.clip_text(words, s, e).endswith("day ever")


def test_snap_drops_trailing_filler():
    words = picker.all_words(_segs("Nobody tells you this about money um."))
    _s, e, _q = picker.snap(words, 0, 10, "Nobody tells you", "money um.", 1, 30)
    assert picker.clip_text(words, 0, e).endswith("money")


def test_in_video_signals_work_without_any_platform_data():
    # a local campaign file: no replay, no chat, only audio + transcript words
    words = [{"w": "word", "s": i * 0.5, "e": i * 0.5 + 0.4} for i in range(40)]            # 0-20 s, 2 w/s
    words += [{"w": "haha", "s": 30.0, "e": 30.4}]                                          # laughter written down
    words += [{"w": "go", "s": 60 + i * 0.2, "e": 60 + i * 0.2 + 0.15} for i in range(25)]  # 60-65 s, 5 w/s
    words += [{"w": "word", "s": 66 + i * 0.5, "e": 66.4 + i * 0.5} for i in range(60)]     # back to normal
    loud = [-30.0] * 120
    loud[22] = loud[23] = -12.0   # loud with nobody talking = laughing / cheering
    sig = Signals({"loud": loud}, 120, words)
    assert sig.has["react"] and sig.has["laugh"] and sig.has["fast"]
    assert "laugh/cheer" in sig.tag(19, 21)      # the line right before the reaction
    assert "laughing" in sig.tag(30, 31)
    assert "fast talk" in sig.tag(61, 64)
    assert sig.tag(5, 8) == ""
    assert {t for t, _ in sig.hotspots(0, 120)} >= {22.0, 61.0}
    assert sig.window(19, 25)["react"] == 1.0


def test_rules_weigh_heavily_in_the_score():
    good = {"hook": 9, "payoff": 9, "standalone": 9, "emotion": 9, "reach": 9}
    assert picker.score_of({**good, "rules": 2}, rules=True) < 70 < picker.score_of({**good, "rules": 9}, rules=True)
    assert "rules come first" in picker.final_prompt("x", "1:00", 3, 10, 60, guidance="Mention diamonds")


def test_no_edge_after_dangling_words_or_commas():
    words = [{"w": w, "s": i * 1.0, "e": i * 1.0 + 0.4} for i, w in enumerate("just him like with his".split())]
    words += [{"w": "Yo,", "s": 5.0, "e": 5.4}, {"w": "okay", "s": 6.5, "e": 6.9}]
    assert not picker._edge_after(words, 4)   # "his" + 0.6 s pause: hesitation, not an end
    assert picker._edge_after(words, 0)       # "just" + 0.6 s pause: fine
    assert picker._edge_after(words, 5)       # "Yo," + 1.1 s pause: long enough


def test_separate_critic_pass_when_asked():
    calls = []
    picks, _p, report = picker.pick(_segs(STORY), 40, {"critic_pass": True}, n=1, min_len=3, max_len=40,
                                    ask=_fake_ask(calls))
    assert [c[0] for c in calls] == ["scan", "final", "final"]
    assert report["dropped"] == ["Outro"] and picks[0]["title"] == "He lost it all"


def test_critic_off_brief_caps_the_score():
    inner = _fake_ask([])

    def ask(prompt, settings, log=None, parse=lambda r: r, tier=None):
        if prompt.startswith("You are the senior editor"):
            assert "fits_rules" in prompt
            got = json.loads(inner(prompt, settings, log, lambda r: r, tier)[0])
            got[0].update(keep=True, fits_rules=False, doubt="no brand link")
            got[1].update(keep=True, fits_rules=True, doubt="ok")
            return parse(json.dumps(got)), "fake"
        return inner(prompt, settings, log, parse, tier)
    picks, _p, _r = picker.pick(_segs(STORY), 40, {}, n=2, min_len=3, max_len=40, guidance="Mention the bank",
                                ask=ask)
    lost = next(p for p in picks if p["title"] == "He lost it all")
    assert lost["scorecard"]["marks"]["rules"] == 3 and lost["score"] <= 55
    assert picks[-1]["title"] == "He lost it all" or picks[0]["score"] >= lost["score"]


def test_off_brief_cap_holds_even_with_hot_signals():
    from clipstudio.ai.picker import OFF_BRIEF_CAP, score_of
    marks = {"hook": 10, "payoff": 10, "standalone": 10, "emotion": 10, "reach": 10, "rules": 2}
    assert score_of(marks, rules=True, hot=1.0) == OFF_BRIEF_CAP
