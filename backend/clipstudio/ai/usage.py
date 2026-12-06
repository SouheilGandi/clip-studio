"""Counts what the AI calls of one job cost, so usage can be shown and compared.

A Meter rides along in the settings dict (key METER_KEY): every provider call that sees it adds
its numbers. Settings are copied per call (`{**settings, ...}`), the meter object is shared."""
from __future__ import annotations

import threading

METER_KEY = "_meter"


class Meter:
    def __init__(self, start: dict | None = None):
        self._lock = threading.Lock()
        s = start or {}
        self.calls = int(s.get("calls", 0))
        self.input = int(s.get("input", 0))          # fresh input tokens
        self.cache_write = int(s.get("cache_write", 0))
        self.cache_read = int(s.get("cache_read", 0))
        self.output = int(s.get("output", 0))         # includes thinking
        self.cost = float(s.get("cost", 0.0))         # API-price equivalent the CLI reports (plan limits follow it)
        self.models: dict[str, int] = dict(s.get("models") or {})

    def add_claude(self, data: dict) -> None:
        """Add the numbers of one `claude -p --output-format json` answer."""
        u = data.get("usage") or {}
        with self._lock:
            self.calls += 1
            self.input += int(u.get("input_tokens") or 0)
            self.cache_write += int(u.get("cache_creation_input_tokens") or 0)
            self.cache_read += int(u.get("cache_read_input_tokens") or 0)
            self.output += int(u.get("output_tokens") or 0)
            self.cost += float(data.get("total_cost_usd") or 0.0)
            for model in (data.get("modelUsage") or {}):
                self.models[model] = self.models.get(model, 0) + 1

    def add_gemini(self, model: str, data: dict) -> None:
        """Add the numbers of one Gemini generateContent answer (free key: no cost)."""
        u = data.get("usageMetadata") or {}
        cached = int(u.get("cachedContentTokenCount") or 0)
        with self._lock:
            self.calls += 1
            self.input += max(0, int(u.get("promptTokenCount") or 0) - cached)
            self.cache_read += cached
            self.output += int(u.get("candidatesTokenCount") or 0) + int(u.get("thoughtsTokenCount") or 0)
            self.models[model] = self.models.get(model, 0) + 1

    @property
    def tokens(self) -> int:
        return self.input + self.cache_write + self.cache_read + self.output

    def as_dict(self) -> dict:
        with self._lock:
            return {"calls": self.calls, "input": self.input, "cache_write": self.cache_write,
                    "cache_read": self.cache_read, "output": self.output, "tokens": self.tokens,
                    "cost": round(self.cost, 4), "models": dict(self.models)}


def record_claude(settings: dict, data: dict) -> None:
    m = settings.get(METER_KEY)
    if isinstance(m, Meter):
        m.add_claude(data)


def record_gemini(settings: dict, model: str, data: dict) -> None:
    m = settings.get(METER_KEY)
    if isinstance(m, Meter):
        m.add_gemini(model, data)


def short(u: dict | None) -> str:
    """'184k tokens, 6 calls' for job messages."""
    if not u or not u.get("calls"):
        return ""
    t = u.get("tokens", 0)
    tt = f"{t / 1000:.0f}k" if t >= 1000 else str(t)
    return f"{tt} tokens, {u['calls']} AI call{'s' if u['calls'] != 1 else ''}"
