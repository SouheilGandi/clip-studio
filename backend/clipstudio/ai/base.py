from __future__ import annotations


class ProviderError(Exception):
    """A provider could not answer. `retryable` means another provider should be tried."""

    def __init__(self, message: str, retryable: bool = True):
        super().__init__(message)
        self.retryable = retryable


class Provider:
    name = "base"

    def available(self, settings: dict) -> tuple[bool, str]:
        """(usable, short reason shown in the UI)."""
        raise NotImplementedError

    def complete(self, prompt: str, settings: dict) -> str:
        """Return the raw text answer for the prompt."""
        raise NotImplementedError
