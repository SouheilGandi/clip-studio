"""Google Gemini through the free AI Studio API key."""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

from .base import Provider, ProviderError
from .usage import record_gemini

DEFAULT_MODELS = ["gemini-flash-latest", "gemini-3.8-flash", "gemini-3.7-flash", "gemini-3.5-flash",
                  "gemini-2.5-flash", "gemini-flash-lite-latest"]
BUSY_PASSES = 3        # free-tier models are often "high demand": go round the list a few times
BUSY_WAIT_S = 8
URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


class GeminiProvider(Provider):
    name = "gemini"

    def available(self, settings):
        if not (settings.get("gemini_api_key") or "").strip():
            return False, "no Gemini API key in settings"
        return True, "Gemini key set"

    def _call(self, model: str, prompt: str, key: str, timeout: int, settings: dict | None = None) -> str:
        body = json.dumps({
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.7, "responseMimeType": "application/json"},
        }).encode()
        req = urllib.request.Request(URL.format(model=model), data=body, method="POST",
                                     headers={"Content-Type": "application/json", "x-goog-api-key": key})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode())
        record_gemini(settings or {}, model, data)  # counted in the job's AI usage like Claude calls
        try:
            return "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
        except (KeyError, IndexError):
            raise ProviderError(f"{model}: no answer ({str(data)[:200]})")

    def complete(self, prompt, settings):
        key = (settings.get("gemini_api_key") or "").strip()
        if not key:
            raise ProviderError("no Gemini API key")
        models = settings.get("gemini_models") or DEFAULT_MODELS
        timeout = int(settings.get("ai_timeout_s", 600))
        errors = []
        for attempt in range(BUSY_PASSES):
            if attempt:
                time.sleep(BUSY_WAIT_S * attempt)
            any_busy = False
            for model in models:
                text, err, busy = self._try(model, prompt, key, timeout, settings)
                if text:
                    return text
                errors.append(err)
                any_busy = any_busy or busy
            if not any_busy:
                break
        raise ProviderError("Gemini failed on every model: " + "; ".join(errors[-len(models):]))

    def _try(self, model, prompt, key, timeout, settings=None):
        """Returns (text, error, was_busy)."""
        try:
            text = self._call(model, prompt, key, timeout, settings)
            if text.strip():
                return text, "", False
            return "", f"{model}: empty answer", False
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:200]
            if e.code in (400, 401, 403) and "API key" in detail:
                raise ProviderError(f"Gemini rejected the API key: {detail}")
            # 429/503 = busy or rate limited, 404 = model retired: try the next one
            return "", f"{model}: HTTP {e.code}", e.code in (429, 500, 503)
        except (urllib.error.URLError, TimeoutError, ProviderError) as e:
            return "", f"{model}: {e}", False
