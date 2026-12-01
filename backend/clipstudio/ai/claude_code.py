"""Claude via the Claude Code CLI in non-interactive mode, signed in with the user's Claude plan."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile

from .base import Provider, ProviderError


def _default_locations() -> list[str]:
    """Where the official installers put Claude Code, for when it isn't on PATH yet."""
    from pathlib import Path
    home = Path.home()
    exe = "claude.exe" if os.name == "nt" else "claude"
    spots = [home / ".local" / "bin" / exe, home / ".claude" / "local" / exe]
    if os.name == "nt" and os.environ.get("APPDATA"):
        spots.append(Path(os.environ["APPDATA"]) / "npm" / "claude.cmd")
    return [str(p) for p in spots]


def _find_claude(settings: dict) -> str | None:
    custom = (settings.get("claude_path") or "").strip()
    if custom:
        return custom if shutil.which(custom) or _exists(custom) else None
    return shutil.which("claude") or next((p for p in _default_locations() if _exists(p)), None)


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
        cmd = [exe, "-p", "--output-format", "json", "--max-turns", "1"]
        model = (settings.get("claude_model") or "").strip()
        if model:
            cmd += ["--model", model]
        timeout = int(settings.get("ai_timeout_s", 600))
        # Empty working folder: the CLI has nothing to read or change, it only answers.
        with tempfile.TemporaryDirectory(prefix="clipstudio_claude_") as cwd:
            try:
                res = subprocess.run(cmd, input=prompt, capture_output=True, text=True,
                                     encoding="utf-8", errors="replace", timeout=timeout, cwd=cwd)
            except subprocess.TimeoutExpired:
                raise ProviderError(f"Claude Code timed out after {timeout}s")
            except OSError as e:
                raise ProviderError(f"could not start Claude Code: {e}")
        out = (res.stdout or "").strip()
        try:
            data = json.loads(out)
        except json.JSONDecodeError:
            msg = (res.stderr or out or f"exit {res.returncode}").strip()[:300]
            raise ProviderError(f"Claude Code error: {msg}")
        if data.get("is_error") or data.get("subtype", "success") != "success":
            raise ProviderError(f"Claude Code error: {str(data.get('result') or data.get('subtype'))[:300]}")
        text = data.get("result") or ""
        if not text.strip():
            raise ProviderError("Claude Code returned an empty answer")
        return text
