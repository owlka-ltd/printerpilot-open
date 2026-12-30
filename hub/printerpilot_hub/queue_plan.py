"""What each queued job will take, whether it suits the printer that would take it, and when everything is done.

Each item "shows its render, name, estimated time/weight for that printer, colour needs vs what's loaded, and a fit/filament
warning", and each queue and printer says "Everything in your queue done by ...".

EVERYTHING HERE IS A READ. Nothing is sent to a printer and nothing in the queue changes: the plan is recomputed on
every `GET /v1/queue` from the queue file, the hub's own copies of the files, and what the printers already reported.

THE "DONE BY" TIME IS A FORECAST UNDER ONE STATED ASSUMPTION: each job is started as soon as the one before it
finishes. The queue never starts anything itself (only he can see that the bed is clear), so the real time depends on
him, and every forecast carries that sentence (`BASIS`) so a screen cannot show the time without it. A job whose time
is not known (a model not prepared yet, a file that does not say) makes everything after it on that printer unknown,
and that is said, never filled in with a guess.

THREAT MODEL: ordinary use. A missing, unreadable or odd file costs its own row's numbers, never the whole queue.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable

from . import bed_floor, colour_match, colour_names, file_facts, gcode_open
from .adapt import source
from .print_queue import KIND_FILE, KIND_LINK, KIND_MODEL, KIND_PRINTER_FILE, compatible, kind_of, links, queue_of, startable

log = logging.getLogger("printerpilot.queue.plan")

BASIS = "If each job is started as soon as the one before it finishes. Nothing in a queue starts on its own."
PRINTING_STATES = ("printing",)
FILAMENT_CHECK_LIMIT = 20            # entries per view that get the "is there enough on the reel" check
FILAMENT_CHECK_TIMEOUT_S = 4.0


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _parse(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


# ---------------------------------------------------------------------------------------------------- facts
_project_cache: dict[tuple[str, int, int], dict[str, Any]] = {}
_PROJECT_CACHE_MAX = 256


def project_facts(path: Path) -> dict[str, Any]:
    """The facts of a SLICED BAMBU PROJECT (`x.gcode.3mf`), from its own `Metadata/slice_info.config`: the slicer's
    time and weight for the plate, and every filament it uses with its colour, material and grams, in filament order.
    Read from the zip's directory and one small member, never the 100 MB of G-code, and remembered per file version
    (path, size, modification time) so `GET /v1/queue` stays fast. Blocking. Raises when the file cannot be read."""
    from .drivers import bambu_mapping
    from .slicer import bambu_cli
    st = path.stat()
    key = (str(path), st.st_size, st.st_mtime_ns)
    hit = _project_cache.get(key)
    if hit is not None:
        return hit
    info = bambu_cli.read_slice_info(path)
    meta = info.get("meta") or {}

    def num(v: Any) -> float | None:
        try:
            f = float(v)
        except (TypeError, ValueError):
            return None
        return f if f > 0 else None

    colours = []
    for f in sorted(info.get("filaments") or [], key=lambda r: r["id"]):
        if not bambu_mapping.used(f):
            continue
        m = num(f.get("used_m"))
        colours.append({"index": f["id"] - 1, "hex": bambu_mapping.hexcol(f.get("colour_hex")), "type": f.get("type"),
                        "mm": round(m * 1000, 1) if m else None, "grams": num(f.get("used_g"))})
    t = num(meta.get("prediction"))
    grams = num(meta.get("weight")) or (round(sum(c["grams"] for c in colours if c["grams"]), 2) or None)
    out = {"time_s": int(t) if t else None, "grams": grams, "colours": colours,
           "filament_mm": [c["mm"] for c in colours if c["mm"]] or None}
    if len(_project_cache) >= _PROJECT_CACHE_MAX:
        _project_cache.clear()
    _project_cache[key] = out
    return out


def bed_c_for(entry: dict[str, Any], path: Path | None) -> float | None:
    """The hottest bed the queued file sets, from the file itself (`bed_floor`'s reader, cached per file version). None
    when it says nothing, cannot be read, or the entry holds no file of its own. Blocking."""
    if kind_of(entry) != KIND_FILE or path is None or not path.is_file():
        return None
    try:
        return bed_floor.highest_bed_c(bed_floor.read_file_cached(path))
    except Exception:                                   # noqa: BLE001 - an unreadable file says nothing about its bed
        return None


def file_facts_for(entry: dict[str, Any], path: Path | None) -> dict[str, Any]:
    """`{time_s, grams, layers, filament_mm, colours: [{hex, type}], sliced_for}` for one entry, fields None when the
    file does not say. Blocking (reads the file's head and tail); call off the loop. Cached by `file_facts`."""
    k = kind_of(entry)
    if k == KIND_PRINTER_FILE:
        snap = entry.get("facts") or {}
        return {"time_s": snap.get("time_s"), "grams": snap.get("grams"), "layers": None,
                "filament_mm": snap.get("filament_mm"), "colours": snap.get("colours") or [], "sliced_for": None}
    if k != KIND_FILE or path is None or not path.is_file():
        return {"time_s": None, "grams": None, "layers": None, "filament_mm": None, "colours": [], "sliced_for": None}
    if path.name.lower().endswith(".3mf"):
        # A Bambu project: its own slice record names every filament, so the plan shows them all, not only the first.
        pf = project_facts(path)
        try:
            origin = source.read_origin(path)
        except Exception:                               # noqa: BLE001
            origin = None
        return {**pf, "layers": None, "sliced_for": (origin.printer_name or None) if origin else None, "origin": origin}
    f = file_facts.read_facts(path)
    try:
        origin = source.read_origin(path)
    except Exception:                                   # noqa: BLE001 - a file that will not read says nothing
        origin = None
    colours: list[dict[str, Any]] = []
    per = list(f.filament_mm_by_filament or [])
    if origin is not None and origin.filament_colours:
        types = list(origin.filament_types or [])
        for i, hexv in enumerate(origin.filament_colours):
            # A declared filament that puts no plastic down is not a colour this print needs.
            if per and (i >= len(per) or per[i] <= 0):
                continue
            if not per and i > 0:
                break                                   # the file does not say which it uses: claim only the first
            colours.append({"index": i, "hex": hexv, "type": types[i] if i < len(types) else None,
                            "mm": per[i] if i < len(per) else None})
    used_mm = [c["mm"] for c in colours if c.get("mm")] or (list(f.filament_mm) if f.filament_mm else None)
    return {"time_s": f.time_s, "grams": f.grams, "layers": f.layers, "filament_mm": used_mm, "colours": colours,
            "sliced_for": (origin.printer_name or None) if origin else None, "origin": origin}


# ---------------------------------------------------------------------------------------------------- colours
def _need(c: dict[str, Any]) -> dict[str, Any]:
    """One colour a job needs, as a row shows it: its swatch, material, grams (when the file says) and plain name."""
    return {"hex": c.get("hex"), "type": c.get("type"), "grams": c.get("grams"),
            "name": colour_names.colour_name(c.get("hex")) if c.get("hex") else None}


#: Colour bands that count as "the colour the file asked for" (drivers/bambu_mapping.COLOUR_OK).
_COLOUR_OK = ("identical", "same", "same_shade", "near")


def colour_check(colours: list[dict[str, Any]], printer: dict[str, Any]) -> dict[str, Any] | None:
    """The colours a job needs against what is loaded on this printer, row by row, and one warning sentence or None.

    The match is `colour_match.propose`, the same one-to-one CIEDE2000 assignment the mapping screen suggests. A
    single-colour job on a single-reel printer is never warned about its COLOUR -- the slicer's colour there is
    usually only its default, and he loads whatever he wants -- but is warned about a different MATERIAL."""
    if not colours:
        return None
    mats = [m for m in (printer.get("materials") or []) if isinstance(m, dict)]
    name = printer.get("name") or printer.get("id") or "this printer"
    rows: list[dict[str, Any]] = []
    warn: list[str] = []
    if not mats:
        return {"printer_id": printer.get("id"), "rows": [{"need": _need(c), "slot": None, "loaded": None, "match": None}
                                                         for c in colours],
                "warning": None, "note": f"{name} has not said what is loaded, so the colours could not be compared."}
    loaded = [m for m in mats if m.get("colour_hex") or m.get("type")]
    if len(colours) > 1 and len(colours) > len(loaded):
        warn.append(f"Needs {len(colours)} colours; {name} has {len(loaded)} loaded.")
    prop = colour_match.propose([c.get("hex") for c in colours], [m.get("colour_hex") for m in mats],
                                wanted_types=[c.get("type") for c in colours],
                                head_types=[m.get("type") for m in mats],
                                eligible_heads=[i for i, m in enumerate(mats) if m.get("colour_hex") or m.get("type")])
    unsure: list[str] = []
    # Any untagged reel: the colour a row needs may be on a reel whose colour nobody knows, so "the closest reel loaded is
    # black" is not said then; the one sentence is which reels to check (bambu_mapping.suggest_trays, same rule).
    guessing = any(m.get("colour_confirmed") is False for m in mats)
    for c, p in zip(colours, prop):
        m = mats[p["head"]] if p.get("head") is not None else None
        # An untagged Bambu reel's colour is whatever was typed in (drivers/bambu_mapping.py): never a confident match
        # or mismatch, only "check the printer".
        uncertain = m is not None and m.get("colour_confirmed") is False
        rows.append({"need": _need(c),
                     "slot": m.get("slot") if m else None,
                     "loaded": ({"hex": m.get("colour_hex"), "type": m.get("type"), "name": m.get("name"),
                                 "colour_confirmed": m.get("colour_confirmed", True)} if m else None),
                     "match": None if uncertain else p.get("match"),
                     "uncertain": uncertain})
        if m is None:
            continue
        if uncertain:
            unsure.append(str(m.get("label") or f"slot {m.get('slot')}"))
        want_t, have_t = (c.get("type") or "").strip().upper(), (m.get("type") or "").strip().upper()
        if want_t and have_t and want_t != have_t:
            warn.append(f"Needs {c.get('type')}; {m.get('name') or 'the loaded reel'} is {m.get('type')}.")
        elif (not uncertain and not guessing and (len(colours) > 1 or len(loaded) > 1) and p.get("match")
              and p["match"].get("band") not in _COLOUR_OK):
            # A REEL PRINTER CHOOSES BY COLOUR (the H3C's Borealis row showed "Needs purple / Loaded black" and said nothing). On
            # a printer with more than one reel the colour picks the reel, so a clear mismatch is said, with the fix. A one-reel
            # printer still is not: there the slicer's colour is a default.
            want = colour_names.colour_name(c.get("hex")) if c.get("hex") else "this colour"
            have = colour_names.colour_name(m.get("colour_hex")) if m.get("colour_hex") else "a different colour"
            where = m.get("label") or f"slot {m.get('slot')}"
            warn.append(f"Needs {want}, but the closest reel loaded is {have} ({where}). Load {want}, or choose "
                        "another reel when you press Print.")
    note = colour_names.unsure_sentence(unsure) if unsure else None
    if note:
        warn.append(note)
    return {"printer_id": printer.get("id"), "rows": rows, "warning": " ".join(dict.fromkeys(warn)) or None,
            "note": note}


# ---------------------------------------------------------------------------------------------------- fit
def fit_warning(entry: dict[str, Any], facts: dict[str, Any], queue: dict[str, Any],
                printers: list[dict[str, Any]], entries_cfg: dict[str, dict[str, Any]],
                printer: dict[str, Any] | None) -> str | None:
    """One sentence when this job will not print where its queue would send it, else None."""
    k = kind_of(entry)
    if k == KIND_MODEL:
        return None
    if k == KIND_LINK:
        return None
    linked = [p for p in printers if links(queue, p["id"])]
    if not linked:
        return f"{queue.get('name') or 'This queue'} is not linked to any printer you have, so nothing in it can start."
    able = [p for p in linked if compatible(entry, p)]
    if not able:
        if k == KIND_PRINTER_FILE:
            return "This file is on a printer this queue does not print on, so it cannot start from here."
        pf = entry.get("prepared_for") or {}
        was = " ".join(x for x in (pf.get("brand"), pf.get("model")) if x) or "another printer"
        return (f"Prepared for {was}, which none of this queue's printers is. "
                "Prepare it again for one of them, or move it to a queue that prints on that printer.")
    origin = facts.get("origin")
    if printer is not None and origin is not None and k == KIND_FILE:
        cfg = entries_cfg.get(printer["id"])
        if cfg is not None:
            fit = gcode_open.fit_for(origin, {**cfg, "id": printer["id"]})
            if fit["fit"] == "mismatch":
                return f"{fit['sentence']} {fit['consequence']}".strip()
    return None


def needs_sentence(entry: dict[str, Any], printer_name: str | None) -> str | None:
    k = kind_of(entry)
    on = f" for {printer_name}" if printer_name else ""
    if k == KIND_MODEL:
        return f"Not prepared yet. Prepare it{on} and the prepared file takes this place in the queue."
    if k == KIND_LINK:
        return f"A link only. Download it and prepare it{on}; the prepared file takes this place in the queue."
    return None


# ---------------------------------------------------------------------------------------------------- forecast
def free_at(printer: dict[str, Any], now: datetime) -> tuple[datetime | None, str | None]:
    """When this printer can next take a job, and why not when that is unknown."""
    name = printer.get("name") or printer.get("id")
    if not printer.get("online"):
        return None, f"{name} is not connected, so when it will be free is not known."
    st = printer.get("state")
    if st in ("idle", "complete", "cancelled"):
        return now, None
    if st in PRINTING_STATES:
        eta = _parse((printer.get("job") or {}).get("eta_at"))
        if eta is not None:
            return max(eta, now), None
        return None, f"{name} has not said when its print will finish."
    if st == "paused":
        return None, f"{name} is paused, so when it will be free is not known."
    return None, f"{name} needs looking at ({st}), so when it will be free is not known."


def forecast(queues: list[dict[str, Any]], entries: list[dict[str, Any]], printers: list[dict[str, Any]],
             time_of: Callable[[dict[str, Any], str], float | None], now: datetime) -> dict[str, Any]:
    """Which printer each job would most likely go to, when it would start and finish, and when each queue and each
    printer would be done. Pure.

    Jobs are taken queue by queue in his queue order, then in each queue's own order -- the order a free printer is
    offered them (`print_queue.ready_prompts`). Each goes to whichever printer its queue prints on, that can print
    its file, and that would be free soonest. `time_of(entry, printer_id)` is the job's time on that printer, or
    None when not known."""
    clock: dict[str, datetime | None] = {}
    why: dict[str, str | None] = {}
    for p in printers:
        clock[p["id"]], why[p["id"]] = free_at(p, now)
    assigned: dict[str, dict[str, Any]] = {}
    per_queue: dict[str, dict[str, Any]] = {}
    per_printer_jobs: dict[str, list[str]] = {p["id"]: [] for p in printers}
    blocked: dict[str, str] = {}                     # printer -> why its later jobs cannot be timed
    rank = {q["id"]: i for i, q in enumerate(queues)}
    ordered = sorted(entries, key=lambda e: rank.get(queue_of(e, queues)["id"], len(rank)))
    for e in ordered:
        q = queue_of(e, queues)
        qs = per_queue.setdefault(q["id"], {"queue_id": q["id"], "done_at": None, "unknown": 0, "notes": []})
        if not startable(e):
            qs["unknown"] += 1
            continue
        cands = [p for p in printers if links(q, p["id"]) and compatible(e, p)]
        if not cands:
            qs["unknown"] += 1
            continue
        known = [p for p in cands if clock[p["id"]] is not None]
        if not known:
            p = cands[0]
            assigned[e["id"]] = {"printer_id": p["id"], "starts_at": None, "done_at": None}
            per_printer_jobs[p["id"]].append(e["id"])
            qs["unknown"] += 1
            if why.get(p["id"]):
                qs["notes"].append(why[p["id"]])
            continue
        p = min(known, key=lambda x: clock[x["id"]])     # min() keeps the first of equals: the hub's printer order
        start = clock[p["id"]]
        secs = time_of(e, p["id"])
        per_printer_jobs[p["id"]].append(e["id"])
        if secs is None:
            assigned[e["id"]] = {"printer_id": p["id"], "starts_at": _iso(start), "done_at": None}
            clock[p["id"]] = None
            name = p.get("name") or p["id"]
            blocked[p["id"]] = why[p["id"]] = f"{e.get('name')} does not say how long it takes, so later jobs on {name} cannot be timed."
            qs["unknown"] += 1
            qs["notes"].append(why[p["id"]])
            continue
        end = start + timedelta(seconds=float(secs))
        clock[p["id"]] = end
        assigned[e["id"]] = {"printer_id": p["id"], "starts_at": _iso(start), "done_at": _iso(end)}
        if qs["done_at"] is None or end > qs["done_at"]:
            qs["done_at"] = end
    queues_out = []
    for q in queues:
        qs = per_queue.get(q["id"], {"queue_id": q["id"], "done_at": None, "unknown": 0, "notes": []})
        # `timed_done_by`: when the jobs that CAN be timed are done, even while others cannot be. A queue holding one
        # model he has not prepared yet still has a useful answer for everything else in it, and `note` says what it
        # leaves out. It is never presented as the whole queue's finish: that is `done_by`, and only when complete.
        queues_out.append({"queue_id": q["id"],
                           "done_by": _iso(qs["done_at"]) if qs["done_at"] and not qs["unknown"] else None,
                           "timed_done_by": _iso(qs["done_at"]) if qs["done_at"] else None,
                           "unknown": qs["unknown"],
                           "note": " ".join(dict.fromkeys(qs["notes"])) or
                                   (f"Not counting {qs['unknown']} job{'s' if qs['unknown'] != 1 else ''} not "
                                    "prepared or not timed yet." if qs["unknown"] and qs["done_at"] else
                                    f"{qs['unknown']} job{'s' if qs['unknown'] != 1 else ''} not prepared or not "
                                    "timed yet, so the finish is not known." if qs["unknown"] else None)})
    printers_out = []
    for p in printers:
        jobs = per_printer_jobs[p["id"]]
        end = clock[p["id"]]
        printers_out.append({"printer_id": p["id"], "entry_ids": jobs, "next_entry_id": jobs[0] if jobs else None,
                             "done_by": _iso(end) if jobs and end is not None else None,
                             "note": (why.get(p["id"]) if jobs and end is None else None)})
    return {"assigned": assigned, "queues": queues_out, "printers": printers_out, "basis": BASIS}


# ---------------------------------------------------------------------------------------------------- the whole plan
async def build(doc: dict[str, Any], *, queues: list[dict[str, Any]], entries: list[dict[str, Any]],
                printers: list[dict[str, Any]], printer_cfg: dict[str, dict[str, Any]],
                path_of: Callable[[dict[str, Any]], Path | None],
                bias_of: Callable[[str], Awaitable[float | None]],
                filament_fit: Callable[..., Awaitable[dict[str, Any]]] | None,
                now: datetime | None = None) -> dict[str, Any]:
    """Adds `plan` to every public entry in `doc` and `forecast` to `doc`. Never raises for one bad row."""
    now = now or datetime.now(timezone.utc)
    facts: dict[str, dict[str, Any]] = {}

    def read_one(e: dict[str, Any], path: Path | None) -> dict[str, Any]:
        f = file_facts_for(e, path)
        f["bed_c"] = bed_c_for(e, path)
        return f

    for e in entries:
        try:
            facts[e["id"]] = await asyncio.to_thread(read_one, e, path_of(e))
        except Exception:                                 # noqa: BLE001 - one unreadable file costs its own row
            log.exception("could not read a queued file's facts")
            facts[e["id"]] = {"time_s": None, "grams": None, "layers": None, "filament_mm": None, "colours": []}
    async def one_bias(pid: str) -> float | None:
        try:
            b = await asyncio.wait_for(bias_of(pid), 3)
        except Exception:                                 # noqa: BLE001 - uncorrected, and said so
            return None
        return float(b) if isinstance(b, (int, float)) and not isinstance(b, bool) and 0.3 < b < 3 else None

    # Asked of every printer at once, so one slow printer costs its own three seconds and not everyone's.
    got = await asyncio.gather(*(one_bias(p["id"]) for p in printers))
    bias: dict[str, float | None] = {p["id"]: b for p, b in zip(printers, got)}

    def time_of(e: dict[str, Any], pid: str) -> float | None:
        t = facts.get(e["id"], {}).get("time_s")
        if not t:
            return None
        return float(t) * (bias.get(pid) or 1.0)

    fc = forecast(queues, entries, printers, time_of, now)
    by_pid = {p["id"]: p for p in printers}
    pub_by_id = {pe["id"]: pe for pe in doc.get("entries", [])}
    checked = 0
    reel_checks: list[tuple[dict[str, Any], str, list[float]]] = []
    for e in entries:
        pub = pub_by_id.get(e["id"])
        if pub is None:
            continue
        q = queue_of(e, queues)
        f = facts.get(e["id"], {})
        a = fc["assigned"].get(e["id"])
        printer = by_pid.get(a["printer_id"]) if a else None
        if printer is None:
            # Not placed (not prepared yet, say): estimate against the first printer the queue prints on.
            printer = next((p for p in printers if links(q, p["id"]) and (not startable(e) or compatible(e, p))), None)
        pname = (printer or {}).get("name")
        secs = time_of(e, printer["id"]) if printer else None
        b = bias.get(printer["id"]) if printer else None
        plan: dict[str, Any] = {
            "printer_id": printer["id"] if printer else None,
            "printer_name": pname,
            "time_s": round(secs) if secs else None,
            "time_basis": (None if not secs else
                           (f"Corrected for how {pname} really runs against the slicer's estimate." if b
                            else "The slicer's estimate.")),
            "grams": f.get("grams"),
            "bed_c": f.get("bed_c"),
            "starts_at": a.get("starts_at") if a else None,
            "done_at": a.get("done_at") if a else None,
            "colours": colour_check(f.get("colours") or [], printer) if printer else None,
            "fit": None, "filament": None,
            "needs": needs_sentence(e, pname),
            "warnings": [],
        }
        try:
            plan["fit"] = fit_warning(e, f, q, printers, printer_cfg, printer)
        except Exception:                                 # noqa: BLE001
            log.exception("queue fit check failed")
        if (filament_fit is not None and printer is not None and startable(e) and f.get("filament_mm")
                and checked < FILAMENT_CHECK_LIMIT):
            checked += 1
            reel_checks.append((plan, printer["id"], list(f["filament_mm"])))
        pub["plan"] = plan

    async def one_reel(plan: dict[str, Any], pid: str, need: list[float]) -> None:
        try:
            r = await asyncio.wait_for(filament_fit(pid, need_mm_per_tool=need), FILAMENT_CHECK_TIMEOUT_S)
        except Exception as ex:                           # noqa: BLE001 - a check that could not run is not a warning
            log.info("queue filament check skipped: %s", type(ex).__name__)
            return
        if isinstance(r, dict) and r.get("verdict") in ("tight", "wont_fit"):
            plan["filament"] = {"verdict": r["verdict"], "sentence": r.get("headline") or ""}

    await asyncio.gather(*(one_reel(*c) for c in reel_checks))
    for pe in pub_by_id.values():
        plan = pe.get("plan")
        if plan is None:
            continue
        for w in (plan["fit"], (plan["colours"] or {}).get("warning"), (plan["filament"] or {}).get("sentence")):
            if w:
                plan["warnings"].append(w)
    doc["forecast"] = {"queues": fc["queues"], "printers": fc["printers"], "basis": fc["basis"],
                       "as_of": _iso(now)}
    return doc
