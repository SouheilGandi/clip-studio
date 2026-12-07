"""Transitions on a clip's joins (transitions.py) and the jump-cut zoom."""
import pytest

from clipstudio import edits, engine, motion, transitions as T
from clipstudio.engine.render import apply_cuts


def test_plan_defaults_hand_set_and_short_cuts():
    keeps = [(0, 5), (6, 9), (9.05, 12)]
    # pause cut (auto) then a tiny cut you made yourself
    j = T.plan(keeps, [[9, 9.05]], {})
    assert [(x["tr"], x["auto"]) for x in j] == [("cut", True), ("cut", False)]
    assert [x["zoom"] for x in j] == [True, True]          # zoom switches at pause cuts only
    # your cuts follow join_transition, but a transition needs something cut to borrow from
    j = T.plan(keeps, [[9, 9.05]], {"join_transition": "fade", "jump_style": "cut"})
    assert [(x["tr"], x["zoom"]) for x in j] == [("cut", False), ("cut", False)]  # 0.05 s cut: too short
    j = T.plan([(0, 5), (7, 9)], [[5, 7]], {"join_transition": "fade"})
    assert j[0]["tr"] == "fade" and j[0]["d"] == T.DEFAULT_D
    # one set by hand wins, and is shortened to what was cut
    j = T.plan([(0, 5), (5.4, 9)], [], {"jump_style": "fade"}, [{"t": 5.2, "tr": "whip", "d": 0.6}])
    assert j[0]["tr"] == "whip" and j[0]["d"] == 0.4


def test_zoom_steps_alternate_on_the_clip_timeline():
    keeps = [(0, 2), (3, 5), (6, 7), (8, 10)]
    steps = T.zoom_steps(keeps, T.plan(keeps, [], {}))
    assert steps == [(2.0, 4.0), (5.0, 7.0)]
    chain, top = motion.zoom_chain("base", [], "off", 30, 1080, 1920, steps)
    assert top == "zoomed" and "between((in/30.0000),2.000,3.999)" in chain
    assert motion.zoom_chain("base", [], "off", 30, 1080, 1920, [])[0] == ""


def test_clean_joins():
    assert T.clean_joins([{"t": 3, "tr": "nope", "d": 9}, {"x": 1}, {"t": 1, "tr": "glitch"}]) == [
        {"t": 1.0, "tr": "glitch", "d": T.DEFAULT_D}, {"t": 3.0, "tr": "cut", "d": T.MAX_D}]


@pytest.mark.parametrize("tr", ["cut", "fade", "whip"])
def test_apply_cuts_keeps_the_length_with_transitions(tmp_path, sample_video, tr):
    keeps = [(0.5, 3.0), (4.0, 7.0), (8.0, 10.0)]
    joins = [{"tr": tr, "d": 0.4}, {"tr": "cut", "d": 0.3}]
    out = tmp_path / "j.mp4"
    apply_cuts(sample_video, keeps, out, lambda: False, joins)
    assert abs(engine.probe_duration(out) - 7.5) < 0.15
    assert engine.has_audio(out)


def test_edit_part_lengths():
    parts = [{"s": 0, "e": 5}, {"s": 10, "e": 15, "tr": "blur", "d": 0.6}, {"s": 20, "e": 25, "tr": "fade"}]
    assert edits.offsets(parts) == [0.0, 4.4, 9.0]
    assert edits.clean({"parts": parts})["parts"][1]["d"] == 0.6
    assert "d" not in edits.clean({"parts": parts})["parts"][2]
