"""Bring-your-own-key configuration. Settings in ~/.config/printerpilot/llm.json; keys ONLY in the Keychain
(service `printerpilot-llm`, account = provider id). A key is never written to the config, a log or an error."""
from __future__ import annotations

import ipaddress
import json
import os
import re
from typing import Any, Callable
from urllib.parse import urlparse

from .. import hostos, paths
from ..credentials import CredentialStore, default_store
from . import capabilities as caps_mod
from .errors import ConfigError, NotConfigured
from .providers import KINDS, Provider
from .providers.base import Poster

KEY_SERVICE = "printerpilot-llm"
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
# Convenience presets for well-known ids. These are NOT a default provider: which one is used is config.
# `claude` is the subscription route (the `claude` command on this Mac, no key); `anthropic` is the
# key-billed HTTP API. Two ids because they are genuinely two different things to the customer -- one
# asks for nothing, the other asks for a key and bills it.
KIND_BY_ID = {"anthropic": "anthropic", "gemini": "gemini", "claude": "claude_cli"}

# WHAT MODEL YOU GET IF YOU DO NOT CHOOSE ONE. So: a default good enough that nobody has to think about it, and nothing
# here stops anyone changing it -- `put` takes any model string and only falls back to this when none was given.
#
# `openai_compatible` has NO default on purpose. That kind points at anything with an OpenAI-shaped API,
# from Ollama on the customer's own Mac to Groq, and no single model name is right for all of them.
# Guessing "gpt-4o" at a local Ollama would produce a 404 that reads like a broken app.
#
# claude_cli is the SUBSCRIPTION route and takes a family ALIAS ("sonnet"), never a version id (policy: the installed
# CLI resolves the alias to the newest). "anthropic" is the key-billed API, which needs a concrete model id, so it stays
# versioned.
DEFAULT_MODEL = {"claude_cli": "sonnet", "anthropic": "claude-sonnet-5-5",
                 "gemini": "gemini-2.5-pro"}
PRESET_BASE_URL = {
    "openai": "https://api.openai.com/v1", "deepseek": "https://api.deepseek.com/v1",
    "groq": "https://api.groq.com/openai/v1", "together": "https://api.together.xyz/v1",
    "ollama": "http://localhost:11434/v1", "lmstudio": "http://localhost:1234/v1",
    "anthropic": "https://api.anthropic.com", "gemini": "https://generativelanguage.googleapis.com",
}
_CAP_TYPES = {"vision": bool, "structured_output": bool, "tool_calls": bool, "local": bool,
              "context_tokens": int, "cost_per_mtok_in": (int, float), "cost_per_mtok_out": (int, float)}


def _private_host(host: str) -> bool:
    if host == "localhost" or host.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_loopback or ip.is_private
    except ValueError:
        return False


def _check_url(url: str) -> str:
    u = urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ConfigError("The base address must be a web address.", "Use something like https://api.example.com/v1.")
    if u.scheme == "http" and not _private_host(u.hostname.lower()):
        raise ConfigError("A key would travel unencrypted to that address.",
                          "Use https, or an address on your own network.")
    return url.rstrip("/")


class LLMStore:
    def __init__(self, keys: CredentialStore | None = None, provider_factory: Callable[..., Provider] | None = None,
                 post: Poster | None = None):
        self._keys = keys
        self._factory = provider_factory
        self._post = post

    @property
    def keys(self) -> CredentialStore:
        if self._keys is None:
            self._keys = default_store(KEY_SERVICE)
        return self._keys

    # ---- file -------------------------------------------------------------------------------------
    def _load(self) -> dict[str, Any]:
        p = paths.llm_config_path()
        try:
            d = json.loads(p.read_text())
        except (OSError, ValueError):
            d = {}
        provs = d.get("providers") if isinstance(d, dict) else None
        return {"default": d.get("default") if isinstance(d, dict) else None,
                "providers": provs if isinstance(provs, dict) else {}}

    def _save(self, cfg: dict[str, Any]) -> None:
        p = paths.llm_config_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(cfg, indent=1))
        hostos.make_private(tmp)
        os.replace(tmp, p)

    # ---- queries ----------------------------------------------------------------------------------
    def default_id(self) -> str | None:
        cfg = self._load()
        d = cfg["default"]
        return d if d in cfg["providers"] and cfg["providers"][d].get("enabled", True) else None

    def entry(self, pid: str) -> dict[str, Any] | None:
        return self._load()["providers"].get(pid)

    def configured_count(self) -> int:
        return len(self._load()["providers"])

    def has_key(self, pid: str) -> bool:
        c = self.keys.get(pid)
        return bool(c and c.get("key"))

    def summary(self, pid: str, entry: dict[str, Any], default: str | None) -> dict[str, Any]:
        kind = entry["kind"]
        c = caps_mod.resolve(kind, entry["model"], entry["base_url"], pid, entry.get("capabilities"))
        # `needs_key` and `needs_endpoint` are reported so the settings screen can HIDE the fields a
        # route does not use, rather than showing an empty API-key box next to a provider that will
        # never want one. Without them the app has to hard-code which kinds are special, which is the
        # same fact written twice in two languages.
        return {"id": pid, "kind": kind, "model": entry["model"], "models": caps_mod.known_models(kind),
                "base_url": entry["base_url"], "enabled": entry.get("enabled", True),
                "is_default": pid == default, "has_key": self.has_key(pid),
                "needs_key": KINDS[kind].needs_key, "needs_endpoint": KINDS[kind].needs_endpoint,
                "default_model": DEFAULT_MODEL.get(kind, ""), "capabilities": c.to_dict()}

    def list(self) -> dict[str, Any]:
        cfg = self._load()
        default = self.default_id()
        return {"default": default,
                "providers": [self.summary(pid, e, default) for pid, e in sorted(cfg["providers"].items())]}

    # ---- mutation -----------------------------------------------------------------------------------
    def put(self, pid: str, body: dict[str, Any]) -> dict[str, Any]:
        if not _ID_RE.match(pid):
            raise ConfigError("That provider name is not valid.", "Use lower-case letters, digits, - or _.")
        cfg = self._load()
        old = cfg["providers"].get(pid, {})
        kind = body.get("kind") or old.get("kind") or KIND_BY_ID.get(pid, "openai_compatible")
        if kind not in KINDS:
            raise ConfigError("That provider type is not supported.", f"Use one of: {', '.join(sorted(KINDS))}.")
        model = body.get("model", old.get("model"))
        if not isinstance(model, str) or not model.strip():
            model = DEFAULT_MODEL.get(kind, "")
        if not model.strip():
            raise ConfigError("A model name is required.", "Enter the model you want to use.")
        # A route with no endpoint keeps base_url as the empty string rather than a plausible-looking
        # URL nothing ever fetches. `_check_url` is skipped because there is nothing to check.
        if not KINDS[kind].needs_endpoint:
            base = ""
        else:
            base = body.get("base_url") or old.get("base_url") or PRESET_BASE_URL.get(pid)
            if not isinstance(base, str) or not base:
                raise ConfigError("A base address is required for this provider.",
                                  "Enter the provider's API address.")
            base = _check_url(base)
        enabled = body.get("enabled", old.get("enabled", True))
        if not isinstance(enabled, bool):
            raise ConfigError("enabled must be true or false.", "")
        entry: dict[str, Any] = {"kind": kind, "model": model.strip(), "base_url": base, "enabled": enabled}
        ov = body.get("capabilities", old.get("capabilities"))
        if ov is not None:
            if not isinstance(ov, dict) or any(k not in _CAP_TYPES or not isinstance(v, _CAP_TYPES[k])
                                                for k, v in ov.items()):
                raise ConfigError("capabilities must name known capabilities with valid values.", "")
            entry["capabilities"] = ov
        key = body.get("key")
        if key is not None:
            if not isinstance(key, str) or not key.strip():
                raise ConfigError("The key must be non-empty text.", "Paste the API key again.")
            try:
                self.keys.set(pid, {"key": key.strip()})      # key first: if this fails, config is untouched
            except RuntimeError:
                raise ConfigError("The key could not be saved to the Keychain.", "Unlock the Keychain and try again.") from None
        cfg["providers"][pid] = entry
        if body.get("default") is True or (cfg["default"] not in cfg["providers"] and enabled):
            cfg["default"] = pid                 # first provider configured becomes the default
        self._save(cfg)
        return self.summary(pid, entry, self.default_id())

    def delete(self, pid: str) -> bool:
        cfg = self._load()
        had_cfg = cfg["providers"].pop(pid, None) is not None
        had_key = self.keys.delete(pid) if _ID_RE.match(pid) else False
        if cfg["default"] == pid:
            cfg["default"] = None
        if had_cfg:
            self._save(cfg)
        return had_cfg or had_key

    # ---- building providers ----------------------------------------------------------------------
    def provider(self, pid: str) -> Provider:
        entry = self._load()["providers"].get(pid)
        if entry is None:
            raise NotConfigured("That AI provider is not set up.", "Add it in the AI settings.")
        c = self.keys.get(pid)
        key = (c or {}).get("key")
        caps = caps_mod.resolve(entry["kind"], entry["model"], entry["base_url"], pid, entry.get("capabilities"))
        # THREE separate reasons a key may not be needed, and they are not the same reason. `needs_key`
        # is a property of the ROUTE (the Claude CLI signs in as the customer, so there is no key to
        # hold); `caps.local` is a property of the ADDRESS (a model on this Mac wants no key). Folding
        # the first into the second was the tempting shortcut and would have been a lie in the settings
        # screen, which reads `local` to mean "this runs on your own machine".
        if not key and KINDS[entry["kind"]].needs_key and not caps.local:
            raise NotConfigured("No API key is saved for this provider.", "Add the key in the AI settings.")
        make = self._factory or KINDS[entry["kind"]]
        return make(provider_id=pid, base_url=entry["base_url"], model=entry["model"], key=key,
                    capabilities=caps, post=self._post)

    def default_provider(self) -> Provider:
        pid = self.default_id()
        if pid is None:
            raise NotConfigured("No AI provider is set up.", "Add one in the AI settings.")
        return self.provider(pid)
