"""`put_file_on_printer`: a prepared file from the PrinterPilot folder onto one printer's own storage. It never starts it.

WHY: slicing and uploading is the chat's own job, never one to pass to someone else.

ONE DOOR. ``QueueService.put_on_printer`` does the work, with the queue's own rules: the 50 C bed floor (never
overridable), the pre-flight check, the free-space rule, nothing on the printer overwritten or deleted, and afterwards the
printer's own file list must show the file at its full size. "It is there" is said only on that evidence.

STARTING STAYS THE CUSTOMER'S. Nothing here starts, or can start, a print: ``propose_print_start`` offers that, and they tap it.

THREAT MODEL: accidents (the wrong file, the wrong printer, a transfer that stopped half-way).
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from .. import paths
from ..print_queue import QueueError
from .tools import ChatTool, ChatToolContext, ChatToolResult, register

WAIT_S = 600.0                # a big file over the A1's Wi-Fi takes minutes; past this it carries on and is asked about again
SUFFIXES = (".gcode", ".gcode.3mf")
NOT_STARTED = "Nothing was started."


def _file(wanted: str) -> tuple[Path | None, str | None]:
    root = paths.printerpilot_folder().expanduser().resolve()
    p = Path(wanted.strip()).expanduser()
    path = (p if p.is_absolute() else root / p).resolve()
    if root not in path.parents:
        return None, f"{wanted!r} is outside the PrinterPilot folder. Put the file in there first."
    if not path.is_file():
        return None, f"There is no file called {wanted!r} in the PrinterPilot folder."
    if not path.name.lower().endswith(SUFFIXES):
        return None, f"{path.name} is not a sliced file (.gcode or .gcode.3mf). Slice it first."
    return path, None


async def _put(ctx: ChatToolContext, args: dict[str, Any]) -> ChatToolResult:
    entries = getattr(ctx.printers, "entries", {}) or {}
    pid = args.get("printer_id")
    if not isinstance(pid, str) or pid not in entries:
        return ChatToolResult(False, f"printer_id must be one of: {', '.join(sorted(entries)) or 'none'}.")
    if ctx.sender is None:
        return ChatToolResult(False, "Sending files is not available in this conversation.")
    path, why = await asyncio.to_thread(_file, str(args.get("file") or ""))
    if path is None:
        return ChatToolResult(False, f"{why} Nothing was sent.")
    try:
        done = await ctx.sender().put_on_printer(pid, path, wait_s=WAIT_S)
    except QueueError as e:
        return ChatToolResult(False, f"{e.reason} {e.fix} {NOT_STARTED}".replace("  ", " "), dict(e.extra))
    name = str(entries[pid].get("name") or pid)
    if done is None:
        return ChatToolResult(True, f"{path.name} is still being sent to {name}. Call this again with the same file to "
                                    f"hear when it has arrived; it is not sent twice. {NOT_STARTED}", {"arrived": False})
    look = f" TELL THEM THIS, it is worth a look first: {' '.join(done['look'])}" if done["look"] else ""
    already = "was already" if done["adopted"] else "is now"
    return ChatToolResult(True, f"{done['name']} {already} on {name}, and {name} lists it at its full size "
                                f"({done['bytes']:,} bytes). {NOT_STARTED} When they want it printed, offer it with "
                                f"propose_print_start.{look}", {"arrived": True, **done})


PUT_FILE_ON_PRINTER = ChatTool(
    "put_file_on_printer",
    "Copy a sliced file (.gcode or .gcode.3mf) from the PrinterPilot folder to one printer's own storage, when the customer "
    "asks for it to be uploaded, sent or put on the printer. It checks the file first, never overwrites anything there, and "
    "confirms from the printer's own file list that it arrived whole. It never starts the print. The printer may be "
    "printing something else meanwhile. Read any refusal to the customer as it is.",
    {"type": "object", "properties": {"printer_id": {"type": "string"}, "file": {"type": "string"}},
     "required": ["printer_id", "file"]},
    _put, writes=True)

register(PUT_FILE_ON_PRINTER)
