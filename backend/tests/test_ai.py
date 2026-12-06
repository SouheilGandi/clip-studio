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


# ----------------------------------------------------------------- lean Claude calls + usage
def _claude_answer(**extra):
    import json as _j
    return _j.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "[]",
                     "total_cost_usd": 0.05, "modelUsage": {"claude-sonnet": {}},
                     "usage": {"input_tokens": 100, "cache_creation_input_tokens": 0,
                               "cache_read_input_tokens": 50, "output_tokens": 20}, **extra})


def test_claude_call_is_lean_and_counted(monkeypatch):
    import subprocess
    from clipstudio.ai import claude_code, usage
    seen = []

    def run(cmd, **kw):
        seen.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, _claude_answer(), "")
    monkeypatch.setattr(claude_code, "_lean_ok", True)
    monkeypatch.setattr(claude_code, "_call", lambda cmd, prompt, timeout, cwd: run(cmd))
    monkeypatch.setattr(claude_code, "_find_claude", lambda s: "claude")
    m = usage.Meter()
    claude_code.ClaudeCodeProvider().complete("hi", {"claude_effort": "low", usage.METER_KEY: m})
    cmd = seen[0]
    assert cmd[cmd.index("--tools") + 1] == "" and "--system-prompt" in cmd and "--strict-mcp-config" in cmd
    assert cmd[cmd.index("--effort") + 1] == "low"
    d = m.as_dict()
    assert d["calls"] == 1 and d["tokens"] == 170 and d["cost"] == 0.05
    assert usage.short(d) == "170 tokens, 1 AI call"


def test_old_claude_cli_falls_back_to_plain_call(monkeypatch):
    import subprocess
    from clipstudio.ai import claude_code
    seen = []

    def run(cmd, **kw):
        seen.append(cmd)
        if "--tools" in cmd:
            return subprocess.CompletedProcess(cmd, 1, "", "error: unknown option '--tools'")
        return subprocess.CompletedProcess(cmd, 0, _claude_answer(), "")
    monkeypatch.setattr(claude_code, "_lean_ok", True)
    monkeypatch.setattr(claude_code, "_call", lambda cmd, prompt, timeout, cwd: run(cmd))
    monkeypatch.setattr(claude_code, "_find_claude", lambda s: "claude")
    assert claude_code.ClaudeCodeProvider().complete("hi", {}) == "[]"
    assert len(seen) == 2 and "--tools" not in seen[1] and claude_code._lean_ok is False


def test_tier_sets_model_and_effort():
    from clipstudio.ai.router import for_tier
    s = for_tier({"claude_final_model": "sonnet", "claude_final_effort": "medium", "claude_effort": "low"}, "final")
    assert s["claude_model"] == "sonnet" and s["claude_effort"] == "medium"


def test_saved_opus_ranking_moves_to_sonnet_once(tmp_path):
    import json as _j
    from clipstudio.settings import Settings
    p = tmp_path / "settings.json"
    p.write_text(_j.dumps({"claude_final_model": "opus"}), encoding="utf-8")
    assert Settings(p).get()["claude_final_model"] == "sonnet"
    p.write_text(_j.dumps({"claude_final_model": "opus", "lean_ai_v1": True}), encoding="utf-8")
    assert Settings(p).get()["claude_final_model"] == "opus"  # chosen again later: respected


def test_gemini_calls_count_in_ai_usage():
    from clipstudio.ai import usage
    m = usage.Meter()
    usage.record_gemini({usage.METER_KEY: m}, "gemini-flash-latest",
                        {"usageMetadata": {"promptTokenCount": 120, "cachedContentTokenCount": 20,
                                           "candidatesTokenCount": 30, "thoughtsTokenCount": 5}})
    d = m.as_dict()
    assert d["calls"] == 1 and d["input"] == 100 and d["cache_read"] == 20 and d["output"] == 35
    assert d["models"] == {"gemini-flash-latest": 1} and d["cost"] == 0
