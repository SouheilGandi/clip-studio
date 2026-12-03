"""Creative defaults from campaign rules: emoji hooks, music level, dynamic editing, text options."""
import json

import pytest

from clipstudio import emoji, engine, publish, styles
from clipstudio.campaigns import apply_campaign, guidance_for_prompt, normalize_rules, style_defaults


def test_split_hook():
    assert styles.split_hook("🦐⭐ Fitness") == (["🦐", "⭐"], "Fitness")
    assert styles.split_hook("He lost 💸 everything") == (["💸"], "He lost everything")
    assert styles.split_hook("❤️ 👍🏽 🇫🇷 Paris") == (["❤️", "👍🏽", "🇫🇷"], "Paris")
    assert styles.split_hook("No emojis here") == ([], "No emojis here")
    assert styles.split_hook("") == ([], "")


def test_rules_creative_keys_and_style_defaults():
    r = normalize_rules({"hook_emoji": "yes", "music_volume": 20, "dynamic": True})
    assert r["hook_emoji"] is True and r["music_volume"] == 20 and r["dynamic"] is True
    d = style_defaults(r)
    assert d == {"motion": "subtle", "sfx": "whoosh", "music": "random", "music_volume": 20, "music_duck": True}
    assert style_defaults({}) == {}
    _o, render, guide = apply_campaign({}, {}, {"rules": r})
    assert render["title"] is True and "emojis" in guide
    # the campaign's own style still wins over what the rules imply
    st = styles.resolve_style(d, {"motion": "strong"})
    assert st["motion"] == "strong" and st["music_volume"] == 20
    assert styles.resolve_style()["music_volume"] == 20


def test_titles_prompt_and_post_alts():
    clip = {"start": 0, "end": 5, "title": "x"}
    assert "1-2 emojis" in publish.titles_prompt(clip, [], {"hook_emoji": True}, "en")
    assert "no emojis" in publish.titles_prompt(clip, [], {}, "en")
    raw = json.dumps({"3": {"tiktok": "a", "alts": {"tiktok": ["b", "c", "d"], "x": "only one", "youtube": ["no"]}}})
    out = publish.parse_posts(raw, [3])
    assert out[3]["alts"] == {"tiktok": ["b", "c"], "x": ["only one"]}
    assert '"alts"' in publish.post_prompt([{"id": 3, "start": 0, "end": 5}], [], {}, "en")


needs_font = pytest.mark.skipif(emoji.font_path() is None, reason="no colour emoji font on this computer")


@needs_font
def test_emoji_row(tmp_path):
    from PIL import Image
    out = emoji.render_row(["🦐", "⭐"], 90, tmp_path / "e.png")
    with Image.open(out) as im:
        assert im.height == 90 and im.width > 150 and im.mode == "RGBA"
        r, g, b, a = im.convert("RGBA").getpixel((im.width * 3 // 4, 45))
        assert a > 0 and r > 150  # the star is coloured, not an outline
    assert emoji.render_row([], 90, tmp_path / "none.png") is None


@needs_font
def test_render_hook_with_emojis(tmp_path, sample_video):
    from conftest import FAKE_SEGS
    out = tmp_path / "hook.mp4"
    engine.render_clip(sample_video, FAKE_SEGS, 1.0, 4.0, "🦐⭐ Fitness", out,
                       engine.RenderOptions(preset="ultrafast", mode="center"),
                       style=styles.resolve_style(), fonts=styles.BUNDLED_FONTS)
    assert out.exists() and engine.probe_duration(out) > 2.5
    assert not list(tmp_path.glob("_*"))
