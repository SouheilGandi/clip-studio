"""Claude via the Claude Code CLI in non-interactive mode, signed in with the user's Claude plan."""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile

from .base import Provider, ProviderError
from .usage import record_claude

# The CLI's own system prompt and tool list are large and were sent again on every call, often
# more than the transcript itself. Picking needs none of it: no tools, a one-line system prompt,
# no MCP servers, no saved session.
SYSTEM = ("You are an expert short-form video editor. Answer exactly in the format the user asks for, "
          "with no preamble.")
LEAN = ["--tools", "", "--system-prompt", SYSTEM, "--strict-mcp-config", "--no-session-persistence"]
_lean_ok = True  # set False once if the installed CLI is too old for these flags


def _find_claude(settings: dict) -> str | None:
    custom = (settings.get("claude_path") or "").strip()
    if custom:
        return custom if shutil.which(custom) or _exists(custom) else None
    return shutil.which("claude")


def _exists(p: str) -> bool:
    from pathlib import Path
    return Path(p).is_file()


class ClaudeCodeProvider(Provider):
    name = "claude"

    def available(self, settings):
        exe = _find_claude(settings)
        if not exe:
            return False, "Claude Code not found (install it and sign in once)"
        return True, f"Claude Code at {exe}"

    def complete(self, prompt, settings):
        exe = _find_claude(settings)
        if not exe:
            raise ProviderError("Claude Code is not installed")
        global _lean_ok
        base = [exe, "-p", "--output-format", "json", "--max-turns", "1"]
        model = (settings.get("claude_model") or "").strip()
        if model:
            base += ["--model", model]
        effort = (settings.get("claude_effort") or "").strip()
        timeout = int(settings.get("ai_timeout_s", 600))
        res = None
        if _lean_ok:
            res = self._run(base + LEAN + (["--effort", effort] if effort else []), prompt, timeout)
            if res.returncode != 0 and _unknown_option(res):
                _lean_ok = False  # old CLI: fall back to the plain call from now on
                res = None
        if res is None:
            res = self._run(base, prompt, timeout)
        out = (res.stdout or "").strip()
        try:
            data = json.loads(out)
        except json.JSONDecodeError:
            msg = (res.stderr or out or f"exit {res.returncode}").strip()[:300]
            raise ProviderError(f"Claude Code error: {msg}")
        record_claude(settings, data)  # a failed answer still used the plan
        if data.get("is_error") or data.get("subtype", "success") != "success":
            raise ProviderError(f"Claude Code error: {str(data.get('result') or data.get('subtype'))[:300]}")
        text = data.get("result") or ""
        if not text.strip():
            raise ProviderError("Claude Code returned an empty answer")
        return text

    @staticmethod
    def _run(cmd: list[str], prompt: str, timeout: int) -> subprocess.CompletedProcess:
        # Empty working folder: the CLI has nothing to read or change, it only answers.
        with tempfile.TemporaryDirectory(prefix="clipstudio_claude_") as cwd:
            return _call(cmd, prompt, timeout, cwd)


def _call(cmd: list[str], prompt: str, timeout: int, cwd: str) -> subprocess.CompletedProcess:
    """Run the CLI once. The process is tracked like ffmpeg/yt-dlp, so quitting the app stops it,
    and on a timeout its whole tree is killed (on Windows `claude` can be a .cmd wrapper whose
    child would otherwise keep running and hold the pipes open)."""
    from .. import engine
    try:
        p = engine._track(subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", cwd=cwd))
    except OSError as e:
        raise ProviderError(f"could not start Claude Code: {e}")
    try:
        out, err = p.communicate(prompt, timeout=timeout)
    except subprocess.TimeoutExpired:
        engine.kill_tree(p)
        raise ProviderError(f"Claude Code timed out after {timeout}s")
    finally:
        engine._untrack(p)
    return subprocess.CompletedProcess(cmd, p.returncode, out, err)


def _unknown_option(res: subprocess.CompletedProcess) -> bool:
    err = ((res.stderr or "") + (res.stdout or "")).lower()
    return "unknown option" in err or "unrecognized" in err or "invalid value" in err
