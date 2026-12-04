"""Tries providers in the order set in settings, falling back on failure."""
from __future__ import annotations

from typing import Callable

from ..engine import parse_picks
from .base import ProviderError
from .claude_code import ClaudeCodeProvider
from .gemini import GeminiProvider
from .prompt import build_prompt

PROVIDERS = {p.name: p for p in (ClaudeCodeProvider(), GeminiProvider())}
DEFAULT_ORDER = ["claude", "gemini"]


def provider_status(settings: dict) -> list[dict]:
    out = []
    for name in settings.get("ai_order") or DEFAULT_ORDER:
        p = PROVIDERS.get(name)
        if p:
            ok, why = p.available(settings)
            out.append({"name": name, "available": ok, "detail": why})
    return out


def pick_clips(prompt: str, settings: dict, log: Callable[[str], None] = lambda m: None):
    """Returns (picks, provider_name). Raises ProviderError if every provider fails."""
    return ask(prompt, settings, log, parse=parse_picks)


def for_tier(settings: dict, tier: str | None) -> dict:
    """Settings with the Claude model and effort of a picking stage: "scan" (many chunks) or
    "final" (ranking + exact boundaries + critique). Empty setting = the normal Claude model/effort."""
    if not tier:
        return settings
    out = dict(settings)
    for key in ("model", "effort"):
        v = (settings.get(f"claude_{tier}_{key}") or "").strip()
        if v:
            out[f"claude_{key}"] = v
    return out


def ask(prompt: str, settings: dict, log: Callable[[str], None] = lambda m: None,
        parse: Callable[[str], object] = lambda raw: raw, tier: str | None = None):
    """Send a prompt to the first provider that answers with something `parse` accepts.

    Returns (parsed answer, provider_name). Raises ProviderError if every provider fails."""
    settings = for_tier(settings, tier)
    errors = []
    for name in settings.get("ai_order") or DEFAULT_ORDER:
        p = PROVIDERS.get(name)
        if not p:
            continue
        ok, why = p.available(settings)
        if not ok:
            errors.append(f"{name}: {why}")
            continue
        log(f"asking {name}")
        try:
            raw = p.complete(prompt, settings)
            return parse(raw), name
        except (ProviderError, ValueError) as e:
            errors.append(f"{name}: {e}")
            log(f"{name} failed, trying next")
    raise ProviderError("no AI provider could answer. " + " | ".join(errors), retryable=False)
