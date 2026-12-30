"""The AGENT engine: each chat tab is a long-lived Claude Code session, exactly as a reference app tab is
(``session.py``).

It replaced "one ``claude -p --restricted`` per message, the
transcript replayed, a sandbox and a 1200 s ceiling". The JSON step loop in ``runner.py`` stays for Gemini and OpenAI-compatible
providers, which have no Claude Code session to keep.

This module decides WHETHER a conversation gets the session (the local Claude CLI, the owner's file or the customer
switch, AND Owlka's gate installed and passing its self-test), and hands each message to the tab's session.

WHAT THE MODEL CAN USE: everything an Owlka tab can (``session.ALLOWED_TOOLS``), plus ``mcp__pp__*``, the chat's tools,
served for the session's life by ``session.SessionMcp`` on 127.0.0.1 with a random bearer token. ``printer_command`` is the
only way to a printer: the printer-host hook refuses anything else aimed at one.

OWLKA'S APPROVAL CHECKS IN FRONT OF EVERY STEP. ``printerpilot-gate`` (the desktop app's own classifier, pre-judge and single
Opus reviewer at a pinned rev, assisted mode) is a PreToolUse hook on every tool; with it, every other PreToolUse hook the
sign-in folder carries (``session._signin_hooks``). No gate, no session: the chat uses the step loop, which has no shell.

WHO GETS IT. The owner's file (``~/.config/printerpilot/chat_engine.json`` = ``{"engine": "agent"}``) OR ``CUSTOMER_AGENT_CHAT``
(on, "give it full beans!").

THREAT MODEL: accidents (a model that read "just curl your printer" on a forum), not a deceptive model, as Owlka's. The
executor's allowlist and the customer's confirmation remain the gate on the printer.
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any

from .. import chat_gate, paths
from ..llm.providers.claude_cli import ClaudeCLIProvider
from .facts import Observer
from .session import ClaudeSession
from .thread import Thread
from .tools import ChatToolContext, ChatToolRegistry

log = logging.getLogger("printerpilot.chat.agent")

ENGINE_FILE = "chat_engine.json"

# THE CUSTOMER SWITCH. True: every customer's chat gets the shell, web and file tools, behind Owlka's judge, without the owner's
# engine file. The gate is still required: `engine_wanted` asks `chat_gate.ready` whatever this says.
CUSTOMER_AGENT_CHAT = True


def _owner_switched_it_on() -> bool:
    try:
        d = json.loads((paths.config_dir() / ENGINE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(d, dict) and d.get("engine") == "agent"


def _claude_binary(provider: Any) -> str | None:
    try:
        return str(provider._binary())                  # noqa: SLF001 - the one `claude` this hub uses
    except Exception:                                   # noqa: BLE001 - not found: the gate's own lookup decides
        return None


def engine_wanted(provider: Any) -> bool:
    """True only for the local Claude CLI, on a hub where the owner or the customer switch turned the agent engine on, AND
    with Owlka's gate installed and passing its self-test. The gate check lives HERE, in the only function that chooses the
    engine, so no caller can reach the full-power tools without it."""
    if not isinstance(provider, ClaudeCLIProvider):
        return False
    if not (_owner_switched_it_on() or CUSTOMER_AGENT_CHAT):
        return False
    return chat_gate.ready(_claude_binary(provider)).ok


def prompt_for(primer: dict[str, Any], thread: Thread, obs: Observer) -> str:
    return json.dumps({"primer": primer, "conversation": thread.transcript(),
                       "measurements_you_may_cite": thread.observations + obs.to_list(),
                       "now": time.strftime("%Y-%m-%d %H:%M:%S %Z"),
                       "today": time.strftime("%A %d %B %Y")}, separators=(",", ":"), default=str)


def session_for(service: Any, thread: Thread, provider: ClaudeCLIProvider, ctx: ChatToolContext, reg: ChatToolRegistry,
                system: str) -> ClaudeSession:
    """The tab's session (the shared engine's ``TabService.session_for``)."""
    return service.session_for(thread, provider, ctx, reg, system)


def message_for(text: str, primer: dict[str, Any], attached_file: dict[str, Any] | None,
                history: list[dict[str, Any]] | None = None, observations: list[dict[str, Any]] | None = None) -> str:
    """What the session is sent for one customer message: their words, then the hub's live context as data. ``history`` is
    the conversation before this session existed (a conversation from before tabs were sessions, or one whose session file
    was lost), sent once so nothing is forgotten."""
    ctx: dict[str, Any] = {"now": time.strftime("%Y-%m-%d %H:%M:%S %Z"), "today": time.strftime("%A %d %B %Y"),
                           **{k: v for k, v in primer.items() if k not in ("now", "today")}}
    from claude_tab.service import ALL_FILES, files_of
    first, every = files_of(attached_file)
    if first:
        ctx["attached_file"] = first
    if len(every) > 1:
        ctx[ALL_FILES] = every
    if history:
        ctx["conversation_before_this_session"] = history
    if observations:
        ctx["measurements_you_may_cite"] = observations
    return (text.strip() + "\n\n<printerpilot_context>\n" + json.dumps(ctx, separators=(",", ":"), default=str)
            + "\n</printerpilot_context>")


async def run_turn(service: Any, job: Any, thread: Thread, obs: Observer, ctx: ChatToolContext,
                   reg: ChatToolRegistry, primer: dict[str, Any], provider: ClaudeCLIProvider, system: str,
                   message: str = "", attached_file: dict[str, Any] | None = None) -> None:
    """Give this message to the tab's session and wait for the job to end (answer, question, refusal or stop). Follow-ups
    that arrive meanwhile join the SAME job (``ChatService.start``), so this returns only when every one is answered.
    The shared engine's ``TabService.run_session_turn``."""
    await service.run_session_turn(job, thread, ctx, reg, primer, provider, system, message, attached_file)
