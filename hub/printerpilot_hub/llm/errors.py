"""Typed errors for the LLM seam. `reason` and `fix` are plain English and never contain key material."""
from __future__ import annotations

from datetime import datetime


class LLMError(Exception):
    def __init__(self, reason: str, fix: str = ""):
        super().__init__(reason)
        self.reason = reason
        self.fix = fix


class CapabilityMissing(LLMError):
    """The configured model cannot do what the feature needs. Features never degrade silently."""

    def __init__(self, capability: str, reason: str, fix: str):
        super().__init__(reason, fix)
        self.capability = capability


class NotConfigured(LLMError):
    pass


class ConfigError(LLMError):
    pass


class ProviderError(LLMError):
    pass


class ProviderExhausted(ProviderError):
    """The subscription's allowance is used up for this model.

    A subclass of ProviderError rather than a new error class, so any caller that does not know about
    the ladder still treats it as the provider failing -- which it is. One rung of the ladder raises it
    and the ladder catches it; when EVERY rung is spent the ladder raises one more, with the earliest reset, so a caller can tell
    "the allowance is gone" from "one call failed" by type. Lives here, not in the provider, so callers need not import a provider.

    `reset_at` is when the CLI said the allowance comes back, as an aware datetime, or None when it
    said nothing we could read. None means "do not mention a time", never "guess one".
    """

    def __init__(self, reason: str, fix: str = "", reset_at: datetime | None = None):
        super().__init__(reason, fix)
        self.reset_at = reset_at


class ProviderAuthError(ProviderError):
    pass


class RequestRejected(ProviderError):
    """HTTP 400/422: the endpoint refused the request shape (used to trigger the JSON fallback)."""


class OutputError(LLMError):
    """The model answered, but not in a form we can use."""
