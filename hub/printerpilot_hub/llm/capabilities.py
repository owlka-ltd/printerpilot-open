"""Declared capability matrix. Features ask for a capability, never for a brand.

Costs are INDICATIVE list prices in USD per million tokens, declared here so the app can show an order of
magnitude; they are not billing data. Unknown models get the most conservative row (nothing declared),
so an undeclared model loses vision/structured output rather than failing oddly. A user can override any
field per provider in llm.json ("capabilities": {...}).
"""
from __future__ import annotations

import enum
import ipaddress
from dataclasses import asdict, dataclass, replace
from urllib.parse import urlparse

from .errors import CapabilityMissing


class Capability(enum.Enum):
    VISION = "vision"
    STRUCTURED_OUTPUT = "structured_output"
    TOOL_CALLS = "tool_calls"


@dataclass(frozen=True)
class ModelCapabilities:
    vision: bool = False
    structured_output: bool = False
    tool_calls: bool = False
    context_tokens: int = 8_000
    cost_per_mtok_in: float | None = None
    cost_per_mtok_out: float | None = None
    local: bool = False
    provider: str = ""
    model: str = ""

    def has(self, cap: Capability) -> bool:
        return bool(getattr(self, cap.value))

    def requires(self, cap: Capability) -> None:
        if self.has(cap):
            return
        who = f"{self.provider}/{self.model}".strip("/") or "The selected model"
        plain = {Capability.VISION: "read photos", Capability.STRUCTURED_OUTPUT: "return structured answers",
                 Capability.TOOL_CALLS: "call tools"}[cap]
        fix = {Capability.VISION: "Choose a model with image support in the AI settings (for a local model, "
                                  "one such as llava or qwen2.5-vl).",
               Capability.STRUCTURED_OUTPUT: "Choose a model that supports JSON output in the AI settings.",
               Capability.TOOL_CALLS: "Choose a model that supports tool calls in the AI settings."}[cap]
        raise CapabilityMissing(cap.value, f"{who} cannot {plain}, so this feature is unavailable.", fix)

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("provider")
        d.pop("model")
        return d


_C = ModelCapabilities
# (kind, model-id prefix) -> capabilities. Longest matching prefix wins.
_TABLE: dict[tuple[str, str], ModelCapabilities] = {
    ("openai_compatible", "gpt-4o"): _C(True, True, True, 128_000, 2.5, 10.0),
    ("openai_compatible", "gpt-4o-mini"): _C(True, True, True, 128_000, 0.15, 0.6),
    ("openai_compatible", "gpt-4.1"): _C(True, True, True, 1_000_000, 2.0, 8.0),
    ("openai_compatible", "deepseek-chat"): _C(False, True, True, 64_000, 0.27, 1.1),
    ("openai_compatible", "deepseek-reasoner"): _C(False, False, False, 64_000, 0.55, 2.19),
    ("openai_compatible", "llama-3.3-70b"): _C(False, True, True, 128_000, 0.6, 0.8),
    ("openai_compatible", "llama3.2-vision"): _C(True, False, False, 128_000, 0.0, 0.0),
    ("openai_compatible", "llava"): _C(True, False, False, 8_000, 0.0, 0.0),
    ("openai_compatible", "qwen2.5vl"): _C(True, False, False, 32_000, 0.0, 0.0),
    ("openai_compatible", "llama3"): _C(False, False, False, 8_000, 0.0, 0.0),
    ("openai_compatible", "qwen2.5"): _C(False, False, True, 32_000, 0.0, 0.0),
    ("anthropic", "claude-"): _C(True, True, True, 200_000, 3.0, 15.0),
    ("anthropic", "claude-haiku"): _C(True, True, True, 200_000, 1.0, 5.0),
    ("anthropic", "claude-opus"): _C(True, True, True, 200_000, 15.0, 75.0),
    ("gemini", "gemini-"): _C(True, True, True, 1_000_000, 0.3, 2.5),
    ("gemini", "gemini-2.5-pro"): _C(True, True, True, 1_000_000, 1.25, 10.0),
    # The subscription route. COST IS ZERO, and that is a different zero from a local model's: the
    # subscription is already paid and a call adds nothing to a bill. The field asks what a call costs
    # EXTRA, and for both the answer is nothing.
    #
    # Vision is True because it was MEASURED, not assumed: `claude -p` has no image argument, so the
    # image goes through the Read tool, and a 64x64 red PNG came back "Red". See providers/claude_cli.py.
    ("claude_cli", "claude-"): _C(True, True, True, 200_000, 0.0, 0.0),
    # Bare family aliases ("sonnet"): resolve() is prefix-based and these do not start with "claude-".
    ("claude_cli", "sonnet"): _C(True, True, True, 200_000, 0.0, 0.0),
    ("claude_cli", "opus"): _C(True, True, True, 200_000, 0.0, 0.0),
    ("claude_cli", "haiku"): _C(True, True, True, 200_000, 0.0, 0.0),
}

# Models a customer can PICK, as opposed to the prefixes above, which exist to match whatever they type.
# Offering the keys of _TABLE as choices put "claude-" and "gemini-" in the picker -- not models, and
# neither would answer. Anything not on this list still works if typed; this is the menu, not the limit.
_SELECTABLE: dict[str, list[str]] = {
    "claude_cli": ["sonnet", "opus", "haiku"],  # family aliases; typed version ids still resolve via "claude-"
    "anthropic": ["claude-sonnet-5-5", "claude-opus-5-5", "claude-haiku-4-5-20251001"],
    "gemini": ["gemini-2.5-pro", "gemini-2.5-flash"],
    "openai_compatible": ["gpt-4o", "gpt-4o-mini", "gpt-4.1", "deepseek-chat", "llama-3.3-70b"],
}
_FIELDS = {"vision", "structured_output", "tool_calls", "context_tokens", "cost_per_mtok_in",
           "cost_per_mtok_out", "local"}


def is_local_url(base_url: str) -> bool:
    host = (urlparse(base_url).hostname or "").lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def resolve(kind: str, model: str, base_url: str = "", provider: str = "",
            overrides: dict | None = None) -> ModelCapabilities:
    best: ModelCapabilities | None = None
    best_len = -1
    for (k, prefix), caps in _TABLE.items():
        if k == kind and model.lower().startswith(prefix) and len(prefix) > best_len:
            best, best_len = caps, len(prefix)
    caps = best or ModelCapabilities()
    local = is_local_url(base_url)
    if local:
        caps = replace(caps, cost_per_mtok_in=0.0, cost_per_mtok_out=0.0)
    caps = replace(caps, local=local, provider=provider, model=model)
    if overrides:
        caps = replace(caps, **{k: v for k, v in overrides.items() if k in _FIELDS})
    return caps


def known_models(kind: str) -> list[str]:
    """The models to OFFER for this kind, best first.

    Not sorted: the order is the recommendation, and alphabetical order would put Haiku above Sonnet.
    Falls back to the matching prefixes only for a kind with no menu, which is better than an empty
    picker but is why `_SELECTABLE` exists.
    """
    return list(_SELECTABLE.get(kind) or sorted(p for (k, p) in _TABLE if k == kind))
