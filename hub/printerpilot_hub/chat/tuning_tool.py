"""The tuning advisor, reachable from a full-Claude conversation. An ADAPTER and nothing more.

``ask/tuning.py`` does the work (and states its three layers of printer-safety). This module only lets the chat
call it: it builds the evidence source and the settings list from what ``ChatToolContext`` already holds, runs the
existing ``ask.tuning._run`` unchanged, and returns its words as a ``ChatToolResult``.

WHY IT IS NOT IN THE PRINTER-REACHING CATEGORY. ``ask/tools.py`` promises that no tool there can reach a printer, and
tuning keeps that promise. This adapter never reads ``ctx.executor`` or a driver, imports neither, and registers with
``writes=False``. A test reads this file's imports and fails if that changes. ``ctx.printers`` is used for one thing: to
check the printer id is one the hub knows.

WHERE THE EVIDENCE COMES FROM (no second connection is opened):
  * ``ctx.ledger``  the hub's one Print Ledger, read through ``LedgerEvidence`` (attempts, settings blobs, materials).
  * ``ctx.asks``    the hub's one ``AskStore``: the customer's own ratings, which outrank the printer's verdict.
  * ``ctx.slicer``  the hub's one ``SlicerService``; ``.reach()`` is the settings list the proposals are checked against.
Only prints recorded since the recorder started capturing the sliced file's settings have any to compare; older ones
stay ``not_recorded`` on purpose, and the tool says "not enough" about them in words rather than guessing.

A REFUSAL IS TEXT. Every way this can fail returns ``ChatToolResult(False, <sentence>)``. The tuning tool's own
sentences ("I do not have enough prints on this filament to say...") pass through verbatim: they ARE ``message`` on a
successful, honest answer, and the structured reason per filament rides in ``data["groups"]``.

THE MODEL PROPOSES, THE HUB ENFORCES. A proposal arrives ``applied: False`` with ``commands_sent == []``. This adapter
has no way to apply one; trying it is the existing slice flow with its plan card.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from ..ask import tuning
from ..ask.tools import ToolContext
from ..ask.tuning_evidence import LedgerEvidence
from .tools import ChatTool, ChatToolContext, ChatToolResult, register

log = logging.getLogger("printerpilot.chat.tuning")


class _Prefetched:
    """The evidence, already read off the event loop. ``prints`` is newest first, so a prefix is what a smaller limit asks for."""

    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def prints(self, printer_id: str, limit: int) -> list[Any]:
        return self._rows[:max(1, int(limit))]


async def _run(ctx: ChatToolContext, args: dict[str, Any]) -> ChatToolResult:
    pid = args.get("printer_id")
    if not isinstance(pid, str) or not pid:
        return ChatToolResult(False, "printer_id is required. Call list_printers to see the ids.")
    entries = getattr(ctx.printers, "entries", {}) or {}
    if pid not in entries:
        known = ", ".join(sorted(entries)) or "none"
        return ChatToolResult(False, f"There is no printer called {pid!r}. The printers the hub knows are: {known}.")
    if ctx.ledger is None or ctx.slicer is None:
        return ChatToolResult(False, "This hub cannot read its print history or the slicer's settings list right now, "
                                     "so it cannot tune anything. Nothing was changed. Say so; do not suggest settings "
                                     "from general knowledge as if they came from this printer's prints.")
    try:
        source = LedgerEvidence(ctx.ledger, ctx.asks)
        rows = await asyncio.to_thread(source.prints, pid, tuning.MAX_PRINTS)
        reach = await asyncio.to_thread(ctx.slicer.reach)
    except Exception as e:
        log.warning("tuning evidence unavailable: %s", type(e).__name__)
        return ChatToolResult(False, f"I could not read this printer's print history or the slicer's settings list "
                                     f"({type(e).__name__}). Nothing was changed. Say you could not check; do not guess.")
    forward = {k: v for k, v in args.items() if k != "printer_id"}
    res = await tuning._run(ToolContext(provider=None, cad=None, printer={"id": pid},
                                        extra={"tuning_evidence": _Prefetched(rows), "reach": reach}), forward)
    return ChatToolResult(res.ok, res.message, res.data)


TOOL = ChatTool(
    name="tune_printer",
    summary=("Suggest slicer setting changes for ONE printer, from how that printer's own past prints turned out. Use it "
             "when the customer asks how to improve their prints, why prints on this printer keep failing, or to tune a "
             "filament. It proposes only what their recorded prints support, and otherwise says it does not have "
             "enough: relay that honestly and do not fill the gap with general advice presented as theirs. Only prints "
             "made since the hub started recording slicer settings can be compared. It changes nothing and sends "
             "nothing to the printer; each proposal is applied:false and is tried by slicing with exactly those "
             "changes, which shows the customer a plan card. For a print running right now, use the printer tools, "
             "not this."),
    input_schema={"type": "object",
                  "properties": {"printer_id": {"type": "string"},
                                 "filament": {"type": "string"},
                                 "locked": {"type": "array"},
                                 "max_prints": {"type": "integer"}},
                  "required": ["printer_id"]},
    run=_run)

register(TOOL)
