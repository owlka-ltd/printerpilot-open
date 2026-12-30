"""`propose_print_start`: how a conversation gets a print started WITHOUT starting it.

WHAT THIS REPLACES. #72 and #73 made chat unable to start a print at all: every start form was refused and the model
was told it could not. His standing rule is that nothing is banned, dangerous things are protected. So starting is
reachable from chat, and what is protected is the ROUTE.

THE ROUTE. This tool sends nothing to any printer. It checks what the hub can check (the printer is free, the
file is on it) and returns a PROPOSAL for the customer. The phone turns an accepted proposal into the app's
own start flow: `StartFlow` asks whether the file needs the colour screen, `ColourMapSheet` shows which head
prints which colour and has the customer press "Start printing", and the start goes through
`PrinterCommandModel` with the state the assistant saw, so a printer that has changed answers 409 and
nothing is sent. The hub's refusal of a multi-colour start with no mapping is therefore the same one the Files
page meets. There is no second start path here and no raw start G-code is ever built.

NEVER SLICE UNASKED. A file that is not on the printer but is in the customer's Library is a model that needs
preparing. The proposal says so and its button opens it in Make; nothing is sliced here.

THREAT MODEL: accidents (a model or a client proposing the wrong file or the wrong printer), not an
adversary. The customer's confirmation, with file, printer and colours in front of them, is the protection.
"""
from __future__ import annotations

from typing import Any

from ..drivers.base import DriverError
from ..print_queue import FREE_STATES
from .printer_tools import _driver, _driver_said_no
from .tools import ChatTool, ChatToolContext, ChatToolResult, register

TOOL_NAME = "propose_print_start"
KIND_START = "start"
KIND_PREPARE = "prepare"

NOT_SENT = "Nothing was sent to the printer."


def _match(files: list[dict[str, Any]], wanted: str) -> list[dict[str, Any]]:
    """An exact path wins; otherwise a file name or path ignoring case. Several matches are returned as several
    so the caller can ask rather than pick one."""
    w = wanted.strip()
    exact = [f for f in files if str(f.get("path", "")) == w]
    if exact:
        return exact
    low = w.lower()
    return [f for f in files if str(f.get("name", "")).lower() == low or str(f.get("path", "")).lower() == low]


def _library_match(ctx: ChatToolContext, wanted: str) -> dict[str, Any] | None:
    lib = ctx.library
    if lib is None:
        return None
    try:
        models = lib.list_models()
    except Exception:                       # an unreadable Library must not break a conversation about a print
        return None
    low = wanted.strip().lower()
    stem = low.rsplit(".", 1)[0]
    hits = [m for m in models if not m.get("bookmark") and m.get("path")
            and str(m.get("name", "")).strip().lower() in (low, stem)]
    return hits[0] if len(hits) == 1 else None


async def propose_start(ctx: ChatToolContext, pid: Any, wanted: Any) -> ChatToolResult:
    if not isinstance(wanted, str) or not wanted.strip():
        return ChatToolResult(False, "file is required: the name of the file on the printer. Ask the customer "
                                     "which file. " + NOT_SENT)
    d, err = await _driver(ctx, pid)
    if err is not None:
        return err
    try:
        state = await d.current_state()          # THE HUB reads it; the model never states it
    except DriverError as e:
        return _driver_said_no(str(pid), e)
    if state not in FREE_STATES:
        return ChatToolResult(False, f"{pid} is {state}, so a print cannot be started on it now. {NOT_SENT} "
                                     f"Say so, and offer to look again when it has finished or been cleared.",
                              {"sent": False, "state": state})
    if "start" not in set(getattr(d, "capabilities", None) or []):
        return ChatToolResult(False, f"{pid} does not offer starting a print from PrinterPilot, so there is "
                                     f"nothing to propose. {NOT_SENT} The customer starts it on the printer.")
    listing_note = ""
    try:
        files = await d.list_files()
    except DriverError as e:
        files = []
        listing_note = f" (I could not list the printer's files: {getattr(e, 'reason', None) or type(e).__name__}.)"
    hits = _match(files, wanted)
    if len(hits) > 1:
        return ChatToolResult(False, "More than one file on the printer matches that: "
                                     + ", ".join(str(h.get("path")) for h in hits[:8])
                                     + f". Ask the customer which one. {NOT_SENT}")
    if hits:
        path = str(hits[0]["path"])
        proposal = {
            "kind": KIND_START, "printer_id": pid, "action": "start", "args": {"file": path}, "state": state,
            "title": f"Start printing {hits[0].get('name') or path}",
            "what_happens": (f"Open the start screen for {path} on {pid}. If the file uses more than one "
                             f"colour you pick which head prints which colour there; then you press Start "
                             f"printing."),
            "why_risky": ("A print uses hours of filament and cannot be recalled once it has started. "
                          "Nothing starts until you confirm."),
        }
        return ChatToolResult(True, f"Proposed starting {path} on {pid}. {NOT_SENT} The customer confirms on "
                                    f"their own screen, where they also see the colours if there is more than "
                                    f"one. Tell them what they will see and that nothing has started yet.",
                              {"sent": False, "needs_confirmation": True}, proposal=proposal)
    item = _library_match(ctx, wanted)
    if item is not None:
        proposal = {
            "kind": KIND_PREPARE, "printer_id": pid, "action": "prepare", "args": {}, "state": state,
            "library_id": str(item["id"]),
            "title": f"{item.get('name') or wanted} needs preparing first",
            "what_happens": (f"{item.get('name') or wanted} is a model in your Library, not a file that is on "
                             f"{pid} yet. It has to be prepared (sliced) for the printer before it can print. "
                             f"Open it in Make to prepare it."),
            "why_risky": "Nothing is prepared or sent until you do it in Make.",
        }
        return ChatToolResult(True, f"{wanted!r} is a Library model, not a file on {pid}, so it needs "
                                    f"preparing first. I have offered to open it in Make; I do not slice "
                                    f"anything myself. {NOT_SENT}",
                              {"sent": False, "needs_preparing": True}, proposal=proposal)
    return ChatToolResult(False, f"There is no file called {wanted!r} on {pid}{listing_note} and none in the "
                                 f"customer's Library by that name. Ask which file they mean. {NOT_SENT}",
                          {"sent": False})


async def _run(ctx: ChatToolContext, args: dict) -> ChatToolResult:
    return await propose_start(ctx, args.get("printer_id"), args.get("file"))


PROPOSE_PRINT_START = ChatTool(
    TOOL_NAME,
    "Offer to start a print. USE THIS whenever the customer wants a file printed. It starts nothing: it "
    "checks the printer is free and the file is on it, and puts a card in the conversation that opens the "
    "app's own start screen, where the customer sees the file, the printer and (for a multi-colour file) "
    "which head prints which colour, and presses Start. Give the printer id and the file's name or path on "
    "the printer. If the file is only a model in their Library it says it needs preparing and offers to open "
    "it in Make; you never slice. Never send a start through printer_command or gcode: those are steered here.",
    {"type": "object", "properties": {"printer_id": {"type": "string"}, "file": {"type": "string"}},
     "required": ["printer_id", "file"]},
    _run)

register(PROPOSE_PRINT_START)
