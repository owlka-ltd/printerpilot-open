"""CAD from the conversation: design a part from a description, change an existing design, list designs.

It wraps ``CadService``.

THE SAME TWO DOORS AS THE APP. A new part goes through ``ask.make.make_part`` -- the generator first, the catalogue
only as a DISCLOSED fallback (that module's whole point: a catalogue shape is never handed over as the thing that was
asked for) -- exactly as ``POST /v1/ask/design`` does. A change goes through ``CadService.revise`` with an
``instruction``, exactly as ``POST /v1/cad/designs/{id}/revise`` does. So every part the chat makes was built and
passed the same printability checks, and is mirrored into the PrinterPilot folder and the Library by the service's own
``mirror`` callback.

REVERSIBLE, SO NO CARD. A new design is a new record; a revision is a new revision on top of the old one, which stays
(the app's Undo). Nothing is sliced and nothing is sent to a printer.

THE AI IS THE CHAT'S OWN. ``ctx.provider`` is the provider running this conversation (set by the runner per turn), so
CAD uses the customer's same subscription and nothing new is configured.
"""
from __future__ import annotations

import logging
from typing import Any

from ..ask import make as ask_make
from ..cad.service import CadError
from .tools import ChatTool, ChatToolContext, ChatToolResult, register

log = logging.getLogger("printerpilot.chat.cad")

NOT_SENT = "Nothing was sliced or sent to a printer."
_KEEP = ("design", "revision", "name", "size_mm", "volume_mm3", "ok", "problem", "route", "substituted", "changed",
         "replaces")


def _entry(ctx: ChatToolContext, pid: Any) -> tuple[dict[str, Any] | None, str | None]:
    entries = getattr(ctx.printers, "entries", {}) or {}
    if pid in (None, ""):
        if len(entries) == 1:                       # the only possible answer, not a guess (server._ask_entry)
            only = next(iter(entries))
            return {**entries[only], "id": only}, None
        return None, None
    if pid not in entries:
        return None, f"There is no printer called {pid!r}. The printers are: {', '.join(sorted(entries)) or 'none'}."
    return {**entries[pid], "id": str(pid)}, None


def _slim(out: dict[str, Any]) -> dict[str, Any]:
    return {k: out[k] for k in _KEEP if k in out}


async def _design(ctx: ChatToolContext, args: dict[str, Any]) -> ChatToolResult:
    cad = ctx.cad
    if cad is None or ctx.provider is None:
        return ChatToolResult(False, "Designing parts is not available in this conversation.")
    req = str(args.get("description") or "").strip()
    if len(req) < 3:
        return ChatToolResult(False, "description is required: what the part is and its sizes, in words.")
    entry, why = _entry(ctx, args.get("printer_id"))
    if why:
        return ChatToolResult(False, why)
    bed, _ = cad.bed_for(entry) if entry else (None, None)
    try:
        ans = await ask_make.make_part(ctx.provider, cad, req[:2000], entry=entry,
                                       bed=bed.to_dict() if bed else None, answers=str(args.get("answers") or "")[:1500])
        if not ans.created:
            return ChatToolResult(False, f"{ans.message} {NOT_SENT}", {"route": ans.route})
        out = ans.revision if ans.route == "generated" else await cad.create_ai_design(ans.part, req, ans.info, entry)
    except CadError as e:
        return ChatToolResult(False, f"{e.reason} {e.fix}".strip() + f" {NOT_SENT}")
    out = {**out, "route": ans.route, "substituted": ans.substituted}
    lead = ans.message if ans.substituted else f"Designed it ({ans.message})".rstrip()
    return ChatToolResult(True, f"{lead} It is saved as design {out.get('design')}, and is in the Library and the "
                                f"PrinterPilot folder. {NOT_SENT}", _slim(out))


async def _revise(ctx: ChatToolContext, args: dict[str, Any]) -> ChatToolResult:
    cad = ctx.cad
    if cad is None or ctx.provider is None:
        return ChatToolResult(False, "Changing designs is not available in this conversation.")
    did = str(args.get("design_id") or "").strip()
    instr = str(args.get("change") or "").strip()
    if not did or not instr:
        return ChatToolResult(False, "design_id and change are required. list_designs shows the ids.")
    pid = args.get("printer_id")
    if pid in (None, ""):
        try:
            pid = cad.last_printer(did, None)
        except Exception:                            # noqa: BLE001 - no remembered printer just means no bed check
            pid = None
    entry, why = _entry(ctx, pid)
    if why:
        return ChatToolResult(False, why)
    try:
        out = await cad.revise(did, {"parent": "head", "instruction": instr[:1000]}, entry, ctx.provider)
    except CadError as e:
        brief = _generated_brief(cad, did) if e.status == 409 else None
        if brief is None:
            return ChatToolResult(False, f"{e.reason} {e.fix}".strip() + " Nothing was changed.")
        return await _remake(ctx, did, brief, instr, entry)
    if not out.get("changed"):
        return ChatToolResult(False, str(out.get("message") or "Nothing was changed."), _slim(out))
    return ChatToolResult(True, f"Changed design {did}: a new revision was saved and the old one is kept (Undo in the "
                                f"app goes back). {NOT_SENT}", _slim(out))


def _generated_brief(cad: Any, did: str) -> str | None:
    """The original description of a design the AI GENERATOR wrote, or None for any other kind.

    ``CadService.revise`` edits a design's feature steps, and a generated design is code, not steps, so it refuses
    (409, "uses steps this version ... does not know") -- the app's own revise route meets the same refusal. For that
    one kind, the chat can still honour "make it taller": see ``_remake``."""
    try:
        head, _ = cad.store.head(did)
        rec = (cad.store.revision(did, head) or {}).get("record") or {}
    except Exception:                                  # noqa: BLE001 - unknown means "not this case"; the refusal stands
        return None
    ai = rec.get("ai") or {}
    if rec.get("source") != "ai" or not isinstance(ai, dict) or ai.get("route") != "generated":
        return None
    brief = str(rec.get("intent") or "").strip()
    return brief or None


async def _remake(ctx: ChatToolContext, did: str, brief: str, change: str, entry: dict[str, Any] | None) -> ChatToolResult:
    """A NEW design from the original description plus the change, through the same door as ``design_part``. The old
    design is not touched, so this is as reversible as making any design: both are in the Library."""
    cad = ctx.cad
    bed, _ = cad.bed_for(entry) if entry else (None, None)
    request = f"{brief}\nChange from the previous version: {change}"[:2000]
    try:
        ans = await ask_make.make_part(ctx.provider, cad, request, entry=entry, bed=bed.to_dict() if bed else None)
        if not ans.created:
            return ChatToolResult(False, f"{ans.message} The original design {did} is unchanged. {NOT_SENT}",
                                  {"route": ans.route})
        out = ans.revision if ans.route == "generated" else await cad.create_ai_design(ans.part, request, ans.info, entry)
    except CadError as e:
        return ChatToolResult(False, f"{e.reason} {e.fix}".strip() + f" The original design {did} is unchanged.")
    out = {**out, "route": ans.route, "substituted": ans.substituted, "replaces": did}
    lead = ans.message if ans.substituted else "Made the change"
    return ChatToolResult(True, f"{lead}. {did} was written by the AI designer, which cannot edit a design in place, "
                                f"so this is a NEW design ({out.get('design')}) made from the same description with "
                                f"your change; the original is kept. Tell the customer both. {NOT_SENT}", _slim(out))


async def _list(ctx: ChatToolContext, args: dict[str, Any]) -> ChatToolResult:
    cad = ctx.cad
    if cad is None:
        return ChatToolResult(False, "Designs are not available in this conversation.")
    rows = cad.list_designs()
    return ChatToolResult(True, f"{len(rows)} design(s).", {"designs": rows[:100]})


DESIGN_PART = ChatTool(
    "design_part",
    "Design a NEW printable part from a description (what it is for and its sizes), with PrinterPilot's own CAD. It is "
    "built and checked for printability against the printer's bed, then saved to the Library and the PrinterPilot "
    "folder. If the designer cannot make what was described it may offer the closest known shape and SAYS so first; "
    "repeat that to the customer. Use answers for their replies to questions it asked. It never slices or prints.",
    {"type": "object", "properties": {"description": {"type": "string"}, "printer_id": {"type": "string"},
                                      "answers": {"type": "string"}}, "required": ["description"]},
    _design)
REVISE_DESIGN = ChatTool(
    "revise_design",
    "Change an existing PrinterPilot design in words ('make it 10 mm taller', 'thicker walls'). It saves a new "
    "revision and keeps the old one; for a design the AI designer wrote, it makes a new design with the change and "
    "keeps the original.",
    {"type": "object", "properties": {"design_id": {"type": "string"}, "change": {"type": "string"},
                                      "printer_id": {"type": "string"}}, "required": ["design_id", "change"]},
    _revise)
LIST_DESIGNS = ChatTool(
    "list_designs",
    "List the customer's PrinterPilot CAD designs with their ids, for revise_design.",
    {"type": "object", "properties": {}}, _list)

for _t in (DESIGN_PART, REVISE_DESIGN, LIST_DESIGNS):
    register(_t)
