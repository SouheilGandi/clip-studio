"""Per-platform campaign rules: target platforms, caption rules per platform, content
strictness, key names and the text watermark."""
import json

from clipstudio import engine, publish, styles
from clipstudio.campaigns import apply_campaign, guidance_for_prompt, normalize_rules, parse_rules_answer, targets


RULES = {
    "required_mentions": ["The Apollo Show"],
    "platforms": ["Instagram", "twitter"],
    "platform_rules": {
        "ig": {"mentions": ["@mumwhisperer"], "banned": ["follow", "link"], "strictness": "strict"},
        "x": {"mentions": ["@theapolloshowx"], "strictness": "relaxed"},
    },
    "key_names": True,
    "watermark_text": "mumwhisperer",
    "watermark_opacity": 35,
}


def test_normalize_platform_rules():
    r = normalize_rules(RULES)
    assert r["platforms"] == ["instagram", "x"]
    assert r["platform_rules"]["instagram"]["mentions"] == ["@mumwhisperer"]
    assert r["platform_rules"]["instagram"]["strictness"] == "strict"
    assert r["platform_rules"]["x"]["strictness"] == "relaxed"
    assert r["platform_rules"]["tiktok"] == {"mentions": [], "hashtags": [], "banned": [], "notes": [],
                                             "strictness": "normal"}
    assert r["watermark_text"] == "mumwhisperer" and r["watermark_opacity"] == 0.35
    assert r["key_names"] is True
    assert r["x_style"] == "vertical"  # X gets the vertical clip unless the rules ask otherwise
    assert targets({}) == ["tiktok", "instagram", "youtube", "x"]


def test_rules_reader_answer_with_platforms():
    raw = "Here you go: " + json.dumps({**RULES, "x_style": "nonsense", "platforms": ["X/Twitter", "tiktok"]})
    r = parse_rules_answer(raw)
    assert r["platforms"] == ["tiktok", "x"] and r["x_style"] == "vertical"


def test_campaign_watermark_reaches_render_and_guidance():
    _o, render, guide = apply_campaign({}, {}, {"rules": RULES})
    assert render["watermark"] == "mumwhisperer" and render["watermark_opacity"] == 0.35
    assert "safe for work" in guide and "instagram" in guide and "x" in guide


def test_platform_checks_per_tab():
    names = ["Sarah Arabic", "The Apollo Show"]
    post = {"instagram": "Sarah Arabic on The Apollo Show @mumwhisperer for more",
            "x": "Sarah Arabic has a CRAZY routine | The Apollo Show @theapolloshowx @mumwhisperer",
            "sfw": True}
    checks = publish.platform_checks({"post": post}, RULES, names)
    by = {(c["platform"], c["rule"]): c for c in checks}
    assert {c["platform"] for c in checks} == {"instagram", "x"}  # only the campaign's platforms
    assert by[("instagram", "Mentions & hashtags")]["ok"]
    assert by[("instagram", "Names")]["ok"]
    assert by[("x", "Mentions & hashtags")]["ok"]
    # the Instagram-only handle leaked into the X text
    assert not by[("x", "Words to avoid")]["ok"] and "@mumwhisperer" in by[("x", "Words to avoid")]["detail"]
    # Instagram flags "follow"
    post2 = {**post, "instagram": "Sarah Arabic, The Apollo Show. follow @mumwhisperer"}
    by2 = {(c["platform"], c["rule"]): c for c in publish.platform_checks({"post": post2}, RULES, names)}
    assert not by2[("instagram", "Words to avoid")]["ok"]
    # missing names
    by3 = {(c["platform"], c["rule"]): c for c in publish.platform_checks({"post": post}, RULES, names + ["Bob"])}
    assert not by3[("x", "Names")]["ok"] and "Bob" in by3[("x", "Names")]["detail"]


def test_strict_platform_holds_back_unsafe_clips():
    clip = {"post": {"instagram": "x", "x": "y", "sfw": False, "sfw_reason": "explicit talk"}}
    assert publish.postable(clip, RULES) == {"x"}
    checks = {(c["platform"], c["rule"]): c for c in publish.platform_checks(clip, RULES)}
    assert not checks[("instagram", "Safe for work")]["ok"] and "explicit" in checks[("instagram", "Safe for work")]["detail"]
    assert ("x", "Safe for work") not in checks  # X is relaxed
    clip["post"]["allow"] = ["instagram"]
    assert publish.postable(clip, RULES) == {"instagram", "x"}
    # unticked on this clip
    clip["post"]["off"] = ["x"]
    assert publish.postable(clip, RULES) == {"instagram"}
    assert publish.postable(clip, None) == set(publish.PLATFORMS)  # no campaign: anywhere


def test_post_prompt_has_platform_rules_and_names():
    p = publish.post_prompt([{"id": 1, "start": 0, "end": 5, "title": "t"}], [], RULES, "en", ["Sarah Arabic"])
    assert "MUST include: The Apollo Show" in p
    assert '"instagram" text (and ONLY the Instagram one) MUST include: @mumwhisperer' in p
    assert '"x" text (and ONLY the X one) MUST include: @theapolloshowx' in p
    assert "must NOT contain these words: follow, link" in p
    assert "spelled exactly: Sarah Arabic" in p and "Instagram is strict" in p
    out = publish.parse_posts(json.dumps({"1": {"tiktok": "a", "x": "b", "sfw": "false", "sfw_reason": "crude"}}), [1])
    assert out[1]["sfw"] is False and out[1]["sfw_reason"] == "crude"


def test_names_and_text_file():
    assert publish.parse_names('["Sarah Arabic", "sarah arabic", " The Apollo Show "]') == ["Sarah Arabic", "The Apollo Show"]
    txt = publish.post_text_file({"post": {"tiktok": "T", "instagram": "I", "x": "X!"}}, ["instagram", "x"])
    assert "INSTAGRAM" in txt and "X!" in txt and "TIKTOK" not in txt and "YOUTUBE" not in txt


def test_watermark_ass():
    ass = styles.build_ass([], 0, 5, "Hook", styles.resolve_style(), True)
    out = styles.add_watermark(ass, "mumwhisperer", 0.35, 0.022, "bottom")
    assert "Style: Wm," in out and out.index("Style: Wm,") < out.index("[Events]")
    line = next(x for x in out.splitlines() if x.startswith("Dialogue") and ",Wm," in x)
    assert "mumwhisperer" in line and "\\alpha&HA6&" in line and f"\\pos(540,{int(1920 * 0.86)})" in line
    assert styles.add_watermark(ass, "", 0.35) == ass


def test_render_with_watermark(tmp_path, sample_video):
    from conftest import FAKE_SEGS
    out = tmp_path / "wm.mp4"
    engine.render_clip(sample_video, FAKE_SEGS, 1.0, 4.0, "", out,
                       engine.RenderOptions(preset="ultrafast", mode="center", captions=False, title=False,
                                            watermark="mumwhisperer"),
                       style=styles.resolve_style(), fonts=styles.BUNDLED_FONTS)
    assert out.exists() and engine.probe_duration(out) > 2.5


def test_key_names_and_post_skip_api(tmp_path):
    from fastapi.testclient import TestClient
    from clipstudio import api
    app = api.create_app(home=tmp_path / "home", start_queue=False)
    with TestClient(app) as client:
        db = app.state.db
        cid = client.post("/campaigns", json={"name": "Show"}).json()["id"]
        client.patch(f"/campaigns/{cid}", json={"rules": RULES})
        jid = db.add_job("video.mp4", {"key_names": ["Old"]}, cid)
        assert client.get(f"/jobs/{jid}/key-names").json()["names"] == ["Old"]
        r = client.put(f"/jobs/{jid}/key-names", json={"names": [" Sarah  Arabic ", "sarah arabic", "The Apollo Show"]})
        assert r.json()["names"] == ["Sarah Arabic", "The Apollo Show"]
        clip = db.add_clip(jid, 0, 5, "t", "why")
        db.update_clip(clip, status="ready", path=str(tmp_path / "c.mp4"))
        client.put(f"/clips/{clip}/post", json={"instagram": "a", "x": "b", "sfw": False, "sfw_reason": "crude"})
        assert db.clip(clip)["post"]["sfw"] is False
        ig = client.post("/accounts", json={"platform": "instagram", "name": "ig"}).json()["id"]
        x = client.post("/accounts", json={"platform": "x", "name": "x"}).json()["id"]
        tt = client.post("/accounts", json={"platform": "tiktok", "name": "tt"}).json()["id"]
        made = client.post("/posts", json={"clip_ids": [clip], "account_ids": [ig, x, tt]}).json()
        assert [p["platform"] for p in made] == ["x"]  # IG held back (strict), TikTok isn't a campaign platform
