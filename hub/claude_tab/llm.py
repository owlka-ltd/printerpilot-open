"""The reference app's subscription-only rules for running ``claude``, shared by every product's tab.

Ported from the desktop app ``crates/owlka-llm-spawn``. PrinterPilot's ``tests/test_llm_claude_cli_matches_owlka.py`` reads the
reference app's Rust source and fails if these drift; PrinterPilot's ``claude_cli`` imports them from here, so there is one copy
in Python.

  * ``STRIP_ENV``: the reference app's ``strip_env_names()``, all TEN. Stripping the API key alone is NOT enough:
    ``ANTHROPIC_BASE_URL``, ``ANTHROPIC_API_URL``, ``CLAUDE_CODE_USE_BEDROCK`` and ``CLAUDE_CODE_USE_VERTEX`` each divert the CLI
    onto a metered path.
  * ``FALLBACK_LADDER``: Owlka's ``allowance::exhaustion_fallback_models``, DOWN the cost chain only, matched by family.
  * ``BINARY_DIRS``: where ``claude`` is, official installer first. launchd's PATH has none of them.
"""
from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path

COMMAND = "claude"

STRIP_ENV = (
    "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "AWS_BEARER_TOKEN_BEDROCK",
    "ANTHROPIC_BASE_URL", "ANTHROPIC_API_URL", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_ENTRYPOINT", "CLAUDECODE", "CLAUDE_CODE_SESSION",
)

FALLBACK_LADDER = {"fable": ("opus", "sonnet"), "opus": ("sonnet",), "sonnet": ("haiku",), "haiku": ()}
_FAMILIES = ("fable", "opus", "sonnet", "haiku")

# The reference app's `detect_exhaustion_in_cli_failure`, loose on purpose: only ever consulted on a spawn that
# already failed.
_EXHAUSTED_MARKERS = ("out of usage credits", "usage limit reached", "limit reached", "usage limit")
_HIT_LIMIT_RE = re.compile(r"hit your [a-z ]{0,20}limit")


def family_of(model: str) -> str | None:
    d = model.strip().lower()
    return next((f for f in _FAMILIES if f in d), None)


def is_exhausted(text: str) -> bool:
    low = text.lower()
    return any(m in low for m in _EXHAUSTED_MARKERS) or bool(_HIT_LIMIT_RE.search(low))


def fallback_models(model: str) -> tuple[str, ...]:
    fam = family_of(model)
    return FALLBACK_LADDER.get(fam, ()) if fam else ()


# THE MODEL A TAB STARTS ON IS OWLKA'S (chat is "exactly like Owlka", and any reduction is a defect). An Owlka tab starts on the
# `model` in Owlka's sign-in folder's settings.json (`opus[1m]` on the user's Mac); with no Owlka, Opus.
OWLKA_CONFIG_DIR = Path.home() / "Library" / "Application Support" / "com.owlka.desktop" / "claude-config"
OWLKA_DEFAULT_MODEL = "opus"


def owlka_default_model(config_dir: str | os.PathLike | None = None) -> str:
    """The model an Owlka tab starts with: ``config_dir``'s settings.json ``model`` (the sign-in folder the tab runs in),
    else Owlka's own folder's, else Opus. Never a smaller model by accident: an unreadable file means Opus."""
    for d in ([Path(config_dir)] if config_dir else []) + [OWLKA_CONFIG_DIR]:
        try:
            m = json.loads((d / "settings.json").read_text(encoding="utf-8")).get("model")
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(m, str) and m.strip():
            return m.strip()
    return OWLKA_DEFAULT_MODEL


def binary_dirs() -> list[str]:
    return [str(Path.home() / ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin"]


def find_claude() -> str | None:
    for d in binary_dirs():
        p = Path(d) / COMMAND
        if p.is_file() and os.access(p, os.X_OK):
            return str(p)
    return shutil.which(COMMAND)


def subscription_env(base: dict[str, str] | None = None) -> dict[str, str]:
    """The environment for a subscription-only ``claude``: STRIP_ENV removed, HOME set, the binary folders on PATH."""
    env = dict(os.environ if base is None else base)
    for k in STRIP_ENV:
        env.pop(k, None)
    env.setdefault("HOME", os.path.expanduser("~"))
    parts = [p for p in env.get("PATH", "").split(os.pathsep) if p]
    for extra in (*binary_dirs(), "/usr/bin", "/bin"):
        if extra not in parts:
            parts.append(extra)
    env["PATH"] = os.pathsep.join(parts)
    return env


# A chat TAB's session in the reference app's headless shape (the desktop app `rpc_engine/agent/launch.rs`
# `HeadlessLaunch::argv`), flag for flag, plus `--replay-user-messages` (how a product knows a message written mid-turn
# was taken in). No `--restricted` and no replaced system prompt: a reference app tab keeps Claude Code's own and appends.
# PrinterPilot pins it to the reference app's source.
SESSION_FLAGS = ("-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
                 "--include-hook-events", "--include-partial-messages", "--replay-user-messages",
                 "--permission-mode", "default")
SESSION_STREAM_LIMIT = 64 * 1024 * 1024        # one stream-json line carries a whole tool result


class SessionProvider:
    """Starts a tab's `claude` on a Mac: subscription-only environment, its own process group, pipes. ``env_extra`` is a
    callable returning what to add on top (the sign-in folder, an account's token): asked at EVERY spawn, so an account
    switch takes effect on the next resume. ``model`` is the default model."""

    def __init__(self, model: str = "opus", binary: str | None = None, env_extra=None) -> None:
        self.model, self._binary_path, self.env_extra = model, binary, env_extra

    def binary(self) -> str:
        b = self._binary_path or find_claude()
        if not b:
            raise OSError("Claude Code is not installed on this Mac.")
        return b

    def env(self) -> dict[str, str]:
        env = subscription_env()
        if self.env_extra is not None:
            for k, v in (self.env_extra() or {}).items():
                if v is None:
                    env.pop(k, None)
                else:
                    env[k] = v
        env["OWLKA_EXTRA_BIN_DIRS"] = str(Path(self.binary()).parent)
        return env

    async def open_session(self, *, model: str, extra: tuple[str, ...], cwd: str):
        import asyncio
        argv = [self.binary(), *SESSION_FLAGS, "--model", model, *extra]
        return await asyncio.create_subprocess_exec(*argv, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.PIPE, env=self.env(), cwd=cwd,
                                                    start_new_session=True, limit=SESSION_STREAM_LIMIT)
