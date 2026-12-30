"""The conversation's tools: what a full-Claude chat may reach for, and the one place a refusal is written.

WHY A SECOND REGISTRY, AND NOT ``ask/tools.py``. That module's contract says, in its own words, "No tool
may send anything to a printer... ``ToolContext`` offers none." That is TRUE of the design tools and it
should stay true -- quietly widening it would make a documented invariant a lie for every future reader.
The chat tools are a different contract: most are reads, and exactly ONE may reach a printer, through
``Executor`` -- the same object ``POST /v1/printers/{id}/commands`` uses, with no extra powers. So the
contract is stated here, separately, instead of the other one being loosened. The argument checker is
IMPORTED from ``ask.tools`` rather than copied, because two copies of a validator drift.

THE SAFETY PROPERTY, in one sentence: **the model proposes, the hub enforces.** A tool call is a request.
Every one is checked here against its schema, and the printer tool is checked again by the executor's
allowlist. The model holds no token, cannot approve its own card, and has no path to a printer that the
phone's own command route does not already have.

A REFUSAL IS TEXT, NOT AN EXCEPTION. Everything that can go wrong -- an unknown tool, a bad argument, a
command off the allowlist, a printer that changed state, a card the customer has not answered -- comes
back as ``ChatToolResult(ok=False, message=...)`` in words the model can act on. That is what makes it say
"I cannot change that mid-print, here is what I can do instead" rather than failing. A tool that raises
anyway is caught here and turned into the same shape, so one broken tool cannot end a conversation.

THE SEAM FOR OTHER WORK (the tuning advisor on ``tune/why-is-this-print-slow`` is the first customer).
A module elsewhere adds a tool with::

    from printerpilot_hub.chat.tools import ChatTool, register

    register(ChatTool(name="diagnose_slow_print", summary="...", input_schema={...}, run=my_run))

``register`` appends to a process-wide list that ``build_registry()`` folds in on every conversation, so
the advisor imports three names from this module and nothing else -- no chat internals, no route changes,
and no edit to this file. Its ``run`` is handed a ``ChatToolContext`` and returns a ``ChatToolResult``
whose ``observations`` are the facts it MEASURED (see ``facts.py``); anything it only reasoned about goes
in ``message``, so its diagnosis cannot arrive wearing a "measured" badge it did not earn.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from ..ask.tools import NAME_RE, check_args
from .facts import Observation

log = logging.getLogger("printerpilot.chat.tools")


@dataclass
class ChatToolContext:
    """Everything a chat tool is handed. Each field is something the hub already holds."""
    printers: Any                     # Manager
    executor: Any                     # Executor -- the gate, not a driver
    ledger: Any = None
    # NO `eta_history` FIELD, deliberately, and it was here until it was audited out. It was declared,
    # wired up by `server._chat`, and read by nothing -- the "built, wired at one end only" shape that
    # cost this product three other defects the same night (`firmware_version` written only by a test
    # fixture, `cadReady` declared and never assigned, `Print again` never asking the printer). A field
    # a tool could reach for and that carries nothing is worse than no field: the next person wires a
    # feature to it and it reads as supported. Add it back in the change that first READS it.
    files: Any = None                 # FileBrowser, already confined to the customer's own places
    # Both read by `tuning_tool.py` and nothing else yet; see the warning above about unread fields.
    asks: Any = None                  # AskStore: the customer's own "how was this print?" ratings (read only)
    slicer: Any = None                # SlicerService: only `.reach()` is used, the settings list the tuning tool checks against
    observe: Any = None               # Observer.add; a tool records what it MEASURED through this
    cache: dict[str, Any] = field(default_factory=dict)   # per-conversation scratch (downloaded job file)
    # Read by `attachment_tool.py` and nothing else: the photos/files the customer sent from their phone, the
    # conversation they belong to (set by the runner, never by the model) and the AI that can look at a picture.
    attachments: Any = None           # AttachmentStore
    thread_id: str | None = None
    provider: Any = None
    # Read by `memory_tool.py` and nothing else: what the assistant remembers across conversations (`memory.py`).
    memory: Any = None                # AssistantMemory
    # Read by `start_tool.py` and nothing else: the customer's Library, so a file that is a model (not yet on the printer)
    # can be answered with "this needs preparing" instead of "no such file". Read-only use: `.list_models()`.
    library: Any = None               # LibraryStore
    # Read by `lineup_tool.py` and nothing else: his queues and lists. Writes rows to those two files only.
    queue: Any = None                 # QueueStore
    lists: Any = None                 # ListStore
    # Read by `upload_tool.py` and nothing else: () -> QueueService, whose `put_on_printer` sends a file and never starts it.
    sender: Any = None
    # Read by `cad_tool.py` and nothing else: the hub's one CadService (designs, revisions, the bed check).
    cad: Any = None                   # CadService
    # Read by `sites_tool.py` and nothing else: the hub's one SitesService (MakerWorld / Printables, polite and cached).
    sites: Any = None                 # SitesService


@dataclass
class ChatToolResult:
    ok: bool
    message: str = ""                                  # plain words, safe to show and safe to send back
    data: dict[str, Any] = field(default_factory=dict)  # for the model to read
    observations: list[Observation] = field(default_factory=list)
    proposal: dict[str, Any] | None = None             # a card the CUSTOMER must answer; see printer_tools

    def for_model(self) -> dict[str, Any]:
        d: dict[str, Any] = {"ok": self.ok, "message": self.message}
        if self.data:
            d["data"] = self.data
        if self.observations:
            d["measured"] = [o.to_dict() for o in self.observations]
        if self.proposal:
            d["needs_the_customer"] = self.proposal
        return d


@dataclass(frozen=True)
class ChatTool:
    name: str
    summary: str                      # when to use it, written for the model
    input_schema: dict[str, Any]
    run: Callable[[ChatToolContext, dict[str, Any]], Awaitable[ChatToolResult]]
    writes: bool = False              # True only for a tool that can reach a printer
    # Owlka's safety check (``chat_gate``, ``hub/gate``) does NOT judge the hub's own tools: they carry their own gate
    # (the executor and the customer's confirm, never-overwrite folder tools, propose-only print start). That rests on no
    # tool here spending the customer's money without asking them. A tool that would must ask them itself and be added,
    # deliberately, to ``tests/test_chat_gate.py``, which fails for any tool marked True.
    spends_money: bool = False


class ChatToolError(Exception):
    pass


# ---- the seam -------------------------------------------------------------------------------------------
# Registered by other modules at import time. A list rather than a dict so a double import is caught here
# instead of silently replacing a tool with a different one of the same name.
_EXTRA: list[ChatTool] = []


def register(tool: ChatTool) -> None:
    """Add a tool to every future conversation. See the module docstring for the contract."""
    if not isinstance(tool, ChatTool):
        raise ChatToolError("register takes a ChatTool.")
    if not NAME_RE.match(tool.name):
        raise ChatToolError(f"{tool.name!r} is not a valid tool name: use lower_snake_case.")
    if tool.input_schema.get("type") != "object":
        raise ChatToolError(f"{tool.name}: input_schema must describe an object.")
    if not tool.summary.strip():
        raise ChatToolError(f"{tool.name}: a tool needs a summary saying when to use it.")
    if any(t.name == tool.name for t in _EXTRA):
        raise ChatToolError(f"A chat tool called {tool.name!r} is already registered.")
    _EXTRA.append(tool)


def registered_extras() -> tuple[ChatTool, ...]:
    return tuple(_EXTRA)


def _forget_extras() -> None:
    """Tests only. Named so that calling it in shipped code reads as the mistake it would be."""
    _EXTRA.clear()


class ChatToolRegistry:
    def __init__(self, tools: list[ChatTool]) -> None:
        self._tools: dict[str, ChatTool] = {}
        for t in tools:
            if t.name in self._tools:
                raise ChatToolError(f"Two chat tools are called {t.name!r}.")
            self._tools[t.name] = t

    def names(self) -> list[str]:
        return sorted(self._tools)

    def describe(self) -> list[dict[str, Any]]:
        """What the model is told. ``changes_the_printer`` is stated so it knows which calls are gated."""
        return [{"name": t.name, "use_when": t.summary, "arguments": t.input_schema,
                 "changes_the_printer": t.writes}
                for _, t in sorted(self._tools.items())]

    async def call(self, name: Any, args: Any, ctx: ChatToolContext) -> ChatToolResult:
        if not isinstance(name, str) or name not in self._tools:
            return ChatToolResult(False, f"There is no tool called {str(name)[:60]!r}. "
                                         f"The tools are: {', '.join(self.names())}.")
        tool = self._tools[name]
        bad = check_args(tool.input_schema, args)
        if bad:
            return ChatToolResult(False, bad)
        try:
            res = await tool.run(ctx, args)
        except Exception as e:                   # one broken tool must never end the conversation
            log.warning("chat tool %s failed: %s", name, type(e).__name__)
            return ChatToolResult(False, f"The tool {name} failed unexpectedly ({type(e).__name__}). "
                                         f"Try a different way of finding that out.")
        if not isinstance(res, ChatToolResult):
            return ChatToolResult(False, f"The tool {name} returned something other than a result.")
        return res
