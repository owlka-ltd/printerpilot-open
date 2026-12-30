"""Slicing from the conversation with the hub's own Orca: slice, read the result, and offer it for printing.

A slice ends in a proposal; it never sends.

ONLY WHEN ASKED. The user's standing rule is that PrinterPilot never slices unasked (``start_tool.py``, and the chat's
SYSTEM prompt). This tool's summary says the same: it is for a customer who asked for a slice, not a step the model takes on
its own to be helpful.

ONE DOOR. The slice is ``SlicerService.submit`` -- the object behind ``POST /v1/slicer/slice`` -- so the chat inherits
every check that door makes: the printer's own limits (refused or fixed on request), the build-plate choice, locks,
and the safety confirmations (``ask/reach.py`` GATES) that a setting change needs. A change is passed as a PROPOSAL,
never as a raw override, precisely so that gate applies: a change that needs the customer's yes comes back as a
question, and is only sliced once the same call names it in ``confirmed``.

HOW A START IS PROPOSED. The finished G-code is copied into the customer's PrinterPilot folder (``Sliced/``, never over
an existing file) and, if asked, put on a print queue with ``QueueStore.add`` -- the same call as the app's Add to
queue. A queue never starts a print by itself: it asks the customer when the printer is free (``print_queue.py``).
So nothing here sends anything to a printer, and the only route to a start remains the customer's own tap.

NO PRINTER IS REACHED: no driver import, no ``ctx.executor``. ``ctx.printers`` is read for the printer's entry only.
"""
from __future__ import annotations

import asyncio
import logging
import re
import shutil
import time
import zipfile
from pathlib import Path
from typing import Any

from .. import paths
from ..adapt import tower
from ..adapt.copies import CopiesError
from ..print_queue import QueueError, display_name
from ..safe_files import free_name
from ..slicer.profiles import ProfileError
from ..slicer.runner import MODEL_EXTS
from ..slicer.service import RequestError
from .lineup_tool import _pick_model
from .tools import ChatTool, ChatToolContext, ChatToolResult, register

log = logging.getLogger("printerpilot.chat.slice")

WAIT_S = 600.0                 # Orca's own cap is 900 s; past this the tool hands back the job id to check later
POLL_S = 2.0
SLICED_DIR = "Sliced"
NOT_SENT = "Nothing was sent to the printer."
PLATE_TEMP_KEYS = {"Textured PEI Plate": "textured_plate_temp", "High Temp Plate": "hot_plate_temp",
                   "Cool Plate": "cool_plate_temp", "Engineering Plate": "eng_plate_temp"}
DONE_STATES = ("done", "done_with_violations", "failed")


def _model_path(ctx: ChatToolContext, wanted: str) -> tuple[Path | None, str | None]:
    """A Library model by name, or a model file inside the PrinterPilot folder by path."""
    w = wanted.strip()
    if not w:
        return None, "model is required: a Library model's name or a file in the PrinterPilot folder."
    root = paths.printerpilot_folder().expanduser().resolve()
    p = Path(w).expanduser()
    cand = (p if p.is_absolute() else root / p).resolve()
    if cand.is_file():
        if cand.suffix.lower() not in MODEL_EXTS:
            return None, f"{cand.name} is not a model the slicer reads (use one of {', '.join(MODEL_EXTS)})."
        lib_paths = set()
        if ctx.library is not None:
            try:
                lib_paths = {str(Path(m["path"]).resolve()) for m in ctx.library.list_models() if m.get("path")}
            except Exception:                                 # noqa: BLE001 - fall back to the folder check alone
                lib_paths = set()
        if root in cand.parents or str(cand) in lib_paths:
            return cand, None
        return None, f"{w} is not in the PrinterPilot folder or the Library, so I will not slice it."
    m, why = _pick_model(ctx, w)
    if why:
        return None, why
    mp = m.get("path")
    if not mp or Path(mp).suffix.lower() not in MODEL_EXTS:
        return None, f"{m.get('name')} has no model file the slicer can read (it may already be G-code or a bookmark)."
    return Path(mp), None


def _plain(name: str) -> str:
    return re.sub(r"[^a-z0-9.+]", "", name.lower())              # "+" stays: PLA+ is another filament than PLA


def _named(entries: list[dict[str, Any]], want: str, nozzle: float | None = None) -> str | None:
    """The preset the words ``want`` name, or None. The whole name (spaces and case aside), or the name without its
    "@printer" ending ("Generic TPU" is "Generic TPU @BBL A1"), this printer's own before the shared "@System" one and
    this nozzle's before another's. Never a near guess: a longer name that merely contains the words is not it."""
    from ..adapt.plan import _names_other_nozzle
    rows = [e for e in entries if e.get("compatible") in (None, "yes", "unverified") and e.get("name")]
    w = _plain(want)
    if not w:
        return None
    exact = [e for e in rows if _plain(e["name"]) == w]
    hits = exact or [e for e in rows if "@" not in want and _plain(e["name"].split("@", 1)[0]) == w]
    hits.sort(key=lambda e: (_names_other_nozzle(e["name"], nozzle), "@system" in e["name"].lower(),
                             e.get("compatible") == "unverified"))
    return str(hits[0]["name"]) if hits else None


def _not_found(kind: str, want: str, entries: list[dict[str, Any]], printer: str) -> RequestError:
    words = [w for w in re.findall(r"[a-z]{3,}|[0-9.]+mm", want.lower()) if w not in ("generic", "bambu", "standard", "bbl")]
    near = [e["name"] for e in entries if any(w in e["name"].lower() for w in words)][:8]
    return RequestError(422, f"There is no {kind} profile called {want!r} for {printer}, and I do not swap in another one.",
                        f"Ones that are close: {', '.join(near)}." if near else "Name one of the printer's own profiles.")


def _choose_presets(ctx: ChatToolContext, pid: str, model: Path, args: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """-> (the presets for the slice, the filament's material). The presets are the ones Make would pick for this printer,
    unless the conversation named them: the SAME choice as the adapt engine's ``prepare``.

    A NAMED FILAMENT OR QUALITY IS USED OR REFUSED, NEVER SWAPPED. The filament asked for used
    to be looked for only among presets of the FILE's own material, so "Generic TPU" on a PLA project found nothing there
    and the PLA default was sliced with ok:true, twice. What is asked for is now looked up first, over every filament this
    printer has; the file's material counts only when nothing was asked. Raises ``RequestError`` in words."""
    from ..adapt import plan as plan_mod
    from ..adapt import source
    from ..adapt.materials import same_type
    entry = ctx.printers.entries.get(pid) or {}
    printer = {**entry, "id": pid}
    store = ctx.slicer.profiles_for(printer)
    presets = ctx.slicer.presets_for(printer)
    name = str(entry.get("name") or pid)
    if not presets.get("machine"):
        raise RequestError(422, f"I do not have slicing profiles for {name} yet, so I cannot slice for it.", "")
    origin = source.read_origin(model)
    want = str(args.get("filament") or "").strip()
    want_process = str(args.get("process") or "").strip()
    fils = presets.get("filament") or []
    try:
        process = None
        if want_process:
            process = _named(presets.get("process") or [], want_process, origin.nozzle_mm if origin else None)
            if process is None:
                raise _not_found("print quality", want_process, presets.get("process") or [], name)
        choice = plan_mod.resolve_target(store, presets, origin, None, name, process)
        nozzle = plan_mod._first_float(choice.machine.settings.get("nozzle_diameter"))
        types = list(origin.filament_types) if origin else []
        # A project can list four filaments and print in one: the material is THAT one's, not the first listed.
        used = tower.used_filaments(model) if len(types) > 1 and model.suffix.lower() == ".3mf" else None
        lone = next(iter(used)) - 1 if used and len(used) == 1 else None
        slots = len(types) if lone is not None and lone < len(types) else 1
        if slots > 1:
            types = [types[lone]] * slots
        if want:
            # "Generic TPU", "Generic TPU @BBL A1", or a bare material ("TPU"), which means the printer's generic one.
            hit = _named(fils, want, nozzle) or _named(fils, f"Generic {want}", nozzle)
            if hit is None:
                raise _not_found("filament", want, fils, name)
            fil = store.resolve(next(e["vendor"] for e in fils if e["name"] == hit), "filament", hit)
        else:
            fil = plan_mod.choose_filament(store, presets, choice.machine, types[0] if types else None, None)
    except (plan_mod.PlanError, ProfileError) as e:
        raise RequestError(422, str(getattr(e, "reason", None) or e), "") from None
    material = _first(fil.settings.get("filament_type"))
    if want and types and not same_type(types[0], material):
        log.info("slicing %s in %s as asked; the file itself was made for %s", model.name, material, types[0])
    return {"vendor": choice.vendor, "machine": choice.machine.name, "process": choice.process.name,
            "filament": [fil.name] * slots}, material


def _first(v: Any) -> str:
    return str((v[0] if v else "") if isinstance(v, list) else v or "")


_MATERIAL_LINE = re.compile(rb"^; filament_type = (.+)$", re.M)


def _sliced_material(gcode: Path) -> list[str]:
    """The materials the finished G-code itself says it is for (Orca writes them at the end, Bambu Studio at the start);
    empty when it does not say."""
    with gcode.open("rb") as f:
        head = f.read(1 << 20)
        size = f.seek(0, 2)
        f.seek(max(0, size - (1 << 20)))
        tail = f.read()
    m = _MATERIAL_LINE.search(tail) or _MATERIAL_LINE.search(head)
    return [t.strip() for t in m.group(1).decode("utf-8", "replace").split(";") if t.strip()] if m else []


def _plates_in(model: Path) -> list[int]:
    """The numbers of the plates that hold something in a slicer project (3MF); empty for any other model."""
    if model.suffix.lower() != ".3mf":
        return []
    try:
        with zipfile.ZipFile(model) as z:
            txt = z.read("Metadata/model_settings.config").decode("utf-8", "replace")
    except (OSError, KeyError, zipfile.BadZipFile, RuntimeError):
        return []
    out = []
    for block in re.findall(r"<plate>(.*?)</plate>", txt, re.S):
        n = re.search(r'key="plater_id"\s+value="(\d+)"', block)
        if n and "<model_instance>" in block:
            out.append(int(n.group(1)))
    return out


def _summary(job: Any) -> dict[str, Any]:
    r = job.result
    out: dict[str, Any] = {"job_id": job.id, "state": job.state, "request": job.summary}
    if r is not None:
        d = r.to_dict()
        out.update({k: d.get(k) for k in ("predicted_time_s", "filament_g", "filament_mm", "filament_cost",
                                          "layer_count", "object_height_mm", "plate_count")})
        if d.get("error"):
            out["error"] = d["error"]
    if job.warnings:
        out["warnings"] = list(job.warnings)
    if job.limit_fixes:
        out["fixes_applied"] = list(job.limit_fixes)
    if job.plan is not None:
        out["plan"] = job.plan
    return out


def _keep_gcode(src: Path, model: Path, printer_name: str, tag: str = "") -> Path:
    """Copy the G-code into the folder's Sliced/ under a name nothing occupies. Never replaces a file. ``tag`` (the plate
    and the material asked for) goes in the name, so a TPU slice and a PLA slice of one model can be told apart."""
    folder = paths.printerpilot_folder().expanduser() / SLICED_DIR
    folder.mkdir(parents=True, exist_ok=True)
    spot = free_name(folder, f"{model.stem} -{tag} {printer_name}.gcode")
    if spot is None:
        raise OSError("no free name in the Sliced folder")
    with src.open("rb") as a, spot.open("xb") as b:      # "x": refuses an existing file even if one appeared just now
        shutil.copyfileobj(a, b)
    return spot


def _hm(s: Any) -> str:
    if not isinstance(s, (int, float)) or s <= 0:
        return "unknown time"
    h, m = divmod(int(round(s / 60)), 60)
    return f"{h} h {m} min" if h else f"{m} min"


async def _finish(ctx: ChatToolContext, job: Any, model: Path, pid: str, to_queue: bool, *, asked: str = "",
                  material: str = "", plate: int | None = None) -> ChatToolResult:
    s = _summary(job)
    if job.state == "failed" or job.result is None or not job.result.ok or not job.result.gcode_path:
        err = s.get("error")
        why = str((err.get("message") or err.get("reason")) if isinstance(err, dict) else err or "")
        how = ""
        if isinstance(err, dict) and err.get("kind") == "bed_too_cold":
            key = PLATE_TEMP_KEYS.get(str((job.summary or {}).get("bed_plate") or ""))
            if key:
                how = (f" Slice it again with changes setting {key} and {key}_initial_layer to 50 or more, and tell the "
                       "customer the bed was raised.")
        return ChatToolResult(False, f"The slice failed: {(why or job.message or 'no reason given').rstrip('.')}. "
                                     f"{NOT_SENT}{how}", s)
    entry = ctx.printers.entries.get(pid) or {}
    pname = str(entry.get("name") or pid)
    # THE FILE ITSELF MUST SAY THE MATERIAL THAT WAS CHOSEN. Read from the G-code, not from the request, so whatever goes
    # wrong between the two (the file's own project settings winning, say) is a failure here and not a ruined print.
    from ..adapt.materials import same_type
    try:
        made_for = await asyncio.to_thread(_sliced_material, Path(job.result.gcode_path))
    except OSError:
        made_for = []
    if material and made_for and not same_type(made_for[0], material):
        return ChatToolResult(False, f"It sliced for {made_for[0]}, not the {material} that was chosen, so I threw the "
                                     f"result away. {NOT_SENT}", s)
    s["sliced_for"] = made_for
    tag = (f" plate {plate} -" if plate else "") + (f" {made_for[0] if made_for else material} -" if asked else "")
    try:
        kept = await asyncio.to_thread(_keep_gcode, Path(job.result.gcode_path), model, pname, tag)
        s["saved_to"] = str(kept)
    except OSError as e:
        return ChatToolResult(False, f"It sliced, but the G-code could not be kept in the PrinterPilot folder "
                                     f"({type(e).__name__}). {NOT_SENT}", s)
    head = (f"Sliced {model.name} for {pname}: {_hm(s.get('predicted_time_s'))}, "
            f"{s.get('filament_g') or '?'} g of {', '.join(dict.fromkeys(made_for)) or 'filament'}, "
            f"{f'plate {plate}' if plate else str(s.get('plate_count') or 1) + ' plate(s)'}. "
            f"Saved as {SLICED_DIR}/{kept.name} in the PrinterPilot folder.")
    if job.state == "done_with_violations":
        head += " The finished file broke one of the printer's limits; read warnings before offering it."
    if asked and not made_for:
        head += f" The file does not say which material it is for; I asked the slicer for {material or asked}."
    if to_queue:
        if ctx.queue is None:
            return ChatToolResult(True, head + f" The queue is not available, so it was not queued. {NOT_SENT}", s)
        pf = {"printer_id": pid, "name": pname, "brand": entry.get("brand", ""), "model": entry.get("model", "")}
        try:
            q = await asyncio.to_thread(ctx.queue.add, kept, name=display_name(kept.name), target_printer=pid,
                                        prepared_for=pf)
        except QueueError as e:
            return ChatToolResult(True, head + f" It could not be queued: {e.reason} {NOT_SENT}", s)
        s["queue_entry"] = q.get("id")
        head += (f" It is on the queue for {pname}; the app asks before it starts, so the customer starts it "
                 f"from the queue when they are ready.")
    return ChatToolResult(True, f"{head} {NOT_SENT}", s)


async def _wait(job: Any, deadline: float) -> None:
    while job.state not in DONE_STATES and time.monotonic() < deadline:
        await asyncio.sleep(POLL_S)


def _lay_out_copies(ctx: ChatToolContext, pid: str, model: Path, chosen: dict[str, Any], count: int | None) -> tuple[Path, str]:
    """-> (a new 3MF with ``count`` copies of the model on this printer's plate, or as many as fit when None; what was laid
    out, in words). The app's own copies feature (``adapt.copies``), on the plate the slice itself uses. The customer's file is
    not touched. Raises ``CopiesError`` in words."""
    from ..adapt import copies
    entry = {**(ctx.printers.entries.get(pid) or {}), "id": pid}
    machine = ctx.slicer.profiles_for(entry).resolve(chosen["vendor"], "machine", chosen["machine"])
    name = str(entry.get("name") or pid)
    bed = copies.bed_from_settings(machine.settings, name)
    if bed is None:
        raise copies.CopiesError(f"I do not know how big {name}'s bed is, so I cannot lay out copies on it.")
    made = copies.make_copies(model, copies.new_folder() / f"{model.stem} x{count or 'full'}.3mf", bed, count)
    return Path(made["path"]), str(made["headline"])


async def _slice(ctx: ChatToolContext, args: dict[str, Any]) -> ChatToolResult:
    if ctx.slicer is None:
        return ChatToolResult(False, "The slicer is not available in this conversation.")
    pid = args.get("printer_id")
    entries = getattr(ctx.printers, "entries", {}) or {}
    if not isinstance(pid, str) or pid not in entries:
        return ChatToolResult(False, f"printer_id must be one of: {', '.join(sorted(entries)) or 'none'}. "
                                     "Slicing is always for one printer.")
    model, why = await asyncio.to_thread(_model_path, ctx, str(args.get("model") or ""))
    if why:
        return ChatToolResult(False, why)
    body: dict[str, Any] = {"model_path": str(model)}
    # A PROJECT WITH SEVERAL PLATES IS SLICED ONE PLATE AT A TIME: one G-code comes back from a slice, so slicing them all
    # kept the first and dropped the rest without a word. The author's own layout is kept (no re-arranging).
    plate, plates = args.get("plate"), await asyncio.to_thread(_plates_in, model)
    if plate is not None and plates and plate not in plates:
        return ChatToolResult(False, f"{model.name} has no plate {plate}; it has {', '.join(map(str, plates))}. {NOT_SENT}")
    if plate is None and len(plates) > 1:
        return ChatToolResult(False, f"{model.name} has {len(plates)} plates ({', '.join(map(str, plates))}) and each is "
                                     f"its own print file. Call slice_model once for each, with plate set. {NOT_SENT}")
    if plate is not None and plates:
        body["plate"] = {"plate": plate, "arrange": False}
    copies, fill = args.get("copies"), args.get("fill_plate") is True
    if copies is not None and (isinstance(copies, bool) or not isinstance(copies, int) or copies < 1):
        return ChatToolResult(False, f"copies must be a whole number, one or more. {NOT_SENT}")
    laid_out = ""
    if args.get("changes"):
        body["proposals"] = args["changes"]
    if args.get("confirmed"):
        body["confirmed"] = args["confirmed"]
    if args.get("accept_limit_fixes"):
        body["limits"] = "fix"
    try:
        chosen, material = await asyncio.to_thread(_choose_presets, ctx, pid, model, args)
        body.update(chosen)
        if fill or (copies or 1) > 1:
            model, laid_out = await asyncio.to_thread(_lay_out_copies, ctx, pid, model, chosen, None if fill else copies)
            body["model_path"] = str(model)
        job = await ctx.slicer.submit(body, entries[pid], owned=list(entries.values()))
    except CopiesError as e:
        return ChatToolResult(False, f"Nothing was sliced: {e} {e.fix}".strip() + f" {NOT_SENT}", dict(e.extra))
    except RequestError as e:
        extra = {k: v for k, v in (e.extra or {}).items() if k in ("needs_confirmation", "rejected", "limit_issues", "options")}
        tail = ""
        if "needs_confirmation" in extra:
            tail = (" Ask the customer about each change listed, then call again with confirmed set to the "
                    "{key, value} pairs they said yes to.")
        elif extra.get("options"):
            tail = " If the customer agrees to the nearest legal values, call again with accept_limit_fixes true."
        return ChatToolResult(False, f"Nothing was sliced: {e.reason} {e.fix}".strip() + tail, extra)
    await _wait(job, time.monotonic() + WAIT_S)
    if job.state not in DONE_STATES:
        return ChatToolResult(True, f"The slice is still running (job {job.id}). Check it with slice_status. {NOT_SENT}",
                              _summary(job))
    done = await _finish(ctx, job, model, pid, bool(args.get("add_to_queue")), asked=str(args.get("filament") or "").strip(),
                         material=material, plate=plate if plates else None)
    if laid_out and done.ok:
        done.message = f"{laid_out} {done.message}"
    return done


async def _status(ctx: ChatToolContext, args: dict[str, Any]) -> ChatToolResult:
    if ctx.slicer is None:
        return ChatToolResult(False, "The slicer is not available in this conversation.")
    job = ctx.slicer.jobs.get(str(args.get("job_id") or ""))
    if job is None:
        return ChatToolResult(False, "There is no slicing job with that id (old jobs are forgotten).")
    return ChatToolResult(True, f"Slice {job.id} is {job.state}.", _summary(job))


SLICE_MODEL = ChatTool(
    "slice_model",
    "Slice a model with the hub's Orca slicer for one printer, ONLY when the customer asks you to slice or prepare it. "
    "model is a Library model's name or a model file in the PrinterPilot folder. It waits for the slicer and returns "
    "print time, filament and plates, and keeps the G-code in the PrinterPilot folder's Sliced folder. filament and process "
    "are profile names (\"Generic TPU\", \"0.20mm Standard\") or a material (\"TPU\"): exactly that is used, or it says "
    "there is none and slices nothing. copies puts that many on one plate, spaced so one "
    "that falls over does not reach the next when there is room; fill_plate puts on as many as fit. THE FILAMENT'S COLOUR IS "
    "NEVER NEEDED, nor is a loaded reel: when the printer does not say what is loaded, slice in the material asked for (or the "
    "file's own) and say which; they load it before they print. A project with several plates is sliced one plate at a time "
    "(plate). Setting changes "
    "go in changes as [{key, value, why}]; some need the customer's yes and come back as a question to put to them. "
    "Set add_to_queue to put the result on the printer's queue, which is how a start is offered: the app asks before "
    "it starts. It never sends anything to a printer: put_file_on_printer does that when they ask for it.",
    {"type": "object", "properties": {"model": {"type": "string"}, "printer_id": {"type": "string"},
                                      "filament": {"type": "string"}, "process": {"type": "string"},
                                      "plate": {"type": "integer"}, "copies": {"type": "integer"},
                                      "fill_plate": {"type": "boolean"},
                                      "changes": {"type": "array"}, "confirmed": {"type": "array"},
                                      "accept_limit_fixes": {"type": "boolean"}, "add_to_queue": {"type": "boolean"}},
     "required": ["model", "printer_id"]},
    _slice)
SLICE_STATUS = ChatTool(
    "slice_status",
    "Check a slicing job that slice_model said was still running, by its job id.",
    {"type": "object", "properties": {"job_id": {"type": "string"}}, "required": ["job_id"]}, _status)

register(SLICE_MODEL)
register(SLICE_STATUS)
