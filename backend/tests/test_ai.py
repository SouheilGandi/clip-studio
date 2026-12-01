import json
import os
import stat
import sys

from clipstudio.ai import router
from clipstudio.ai.base import ProviderError
from clipstudio.ai.claude_code import ClaudeCodeProvider
from clipstudio.ai.prompt import build_prompt


def _fake_claude(tmp_path, payload: dict):
    """A stand-in `claude` CLI that swallows stdin and prints a fixed JSON result."""
    py = tmp_path / "fake_claude.py"
    py.write_text("import sys\nsys.stdin.read()\nprint(" + repr(json.dumps(payload)) + ")\n")
    if os.name == "nt":  # Windows can't run a shebang script: use a .cmd wrapper, like npm's claude.cmd
        exe = tmp_path / "claude.cmd"
        exe.write_text(f'@echo off\r\n"{sys.executable}" "{py}"\r\n')
    else:
        exe = tmp_path / "claude"
        exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{py}"\n')
        exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    return str(exe)


def test_prompt_mentions_avoid_ranges():
    p = build_prompt("[0.0-1.0] hi", "00:10.0", n=3, avoid=[(10, 20)])
    assert "3 best moments" in p and "10.0-20.0" in p and p.endswith("[0.0-1.0] hi")


def test_claude_code_success(tmp_path):
    exe = _fake_claude(tmp_path, {"type": "result", "subtype": "success", "is_error": False,
                                  "result": '[{"start": 1, "end": 25, "title": "Hook"}]'})
    text = ClaudeCodeProvider().complete("prompt", {"claude_path": exe})
    assert "Hook" in text


def test_claude_code_limit_is_error(tmp_path):
    exe = _fake_claude(tmp_path, {"type": "result", "subtype": "success", "is_error": True,
                                  "result": "Claude usage limit reached"})
    try:
        ClaudeCodeProvider().complete("prompt", {"claude_path": exe})
        raise AssertionError("expected ProviderError")
    except ProviderError as e:
        assert "limit" in str(e)


def test_router_falls_back_to_gemini(tmp_path, monkeypatch):
    exe = _fake_claude(tmp_path, {"is_error": True, "result": "usage limit"})
    monkeypatch.setattr(router.PROVIDERS["gemini"], "complete",
                        lambda prompt, s: '[{"start": 2, "end": 30, "title": "From Gemini"}]')
    picks, used = router.pick_clips("p", {"claude_path": exe, "gemini_api_key": "k",
                                          "ai_order": ["claude", "gemini"]})
    assert used == "gemini" and picks[0]["title"] == "From Gemini"


def test_router_reports_all_failures(monkeypatch):
    monkeypatch.setattr(router.PROVIDERS["claude"], "available", lambda s: (False, "not installed"))
    try:
        router.pick_clips("p", {"gemini_api_key": "", "ai_order": ["claude", "gemini"]})
        raise AssertionError("expected ProviderError")
    except ProviderError as e:
        assert "not installed" in str(e) and "Gemini" in str(e)


def test_claude_found_in_default_location_without_path(tmp_path, monkeypatch):
    from clipstudio.ai import claude_code
    exe = tmp_path / ("claude.exe" if os.name == "nt" else "claude")
    exe.write_text("")
    monkeypatch.setattr(claude_code.shutil, "which", lambda name: None)
    monkeypatch.setattr(claude_code, "_default_locations", lambda: [str(tmp_path / "nope"), str(exe)])
    ok, detail = ClaudeCodeProvider().available({})
    assert ok and str(exe) in detail
