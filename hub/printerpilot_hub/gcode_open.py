"""Opening a G-code file: what it is, what it looks like, and which of the customer's printers it suits.

WHAT "OPEN" MEANS FOR A 460 MB FILE: a picture and its facts, never a text dump. The facts are READS
(`file_facts`: filament, time, layers, height, the printer it was sliced for), the picture is `gcode_preview`'s,
and neither holds the file in memory.

THE WRONG-PRINTER FLAG IS NOT NEW LOGIC. It is `preflight.check_prepared_for`, the same sentence the customer
already gets when they tap Start, asked EARLIER and about EVERY printer at once, so the screen can say "this is
for your Snapmaker U1, not your A1" at the moment a printer is chosen and not after the send has been attempted.
It compares the file's own header with the printer's brand and model and nothing else, so it needs no printer to
be online and sends nothing. What it cannot see (start-up commands, travel, temperatures, nozzle, filament left)
needs the printer to answer, and is `preflight.run`, reachable as `GET /v1/files/gcode/check`.

A mismatch is a LOOK, never a stop, for the reason `preflight.py` gives: names are spelt a dozen ways and it is
the customer's machine. The stop is `preflight.check_commands`, which asks the printer.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping
from urllib.parse import quote

from . import file_facts, gcode_preview, thumbnails
from .adapt import source
from .preflight import FINE, LOOK, PrinterFacts, check_prepared_for


def _facts_for(entry: Mapping[str, Any]) -> PrinterFacts:
    name = str(entry.get("name") or entry.get("id") or "the printer")
    return PrinterFacts(name=name, brand=str(entry.get("brand") or ""), model=str(entry.get("model") or ""))


def fit_for(origin: Any, entry: Mapping[str, Any]) -> dict[str, Any]:
    """Does this file, as it says of itself, suit this printer? ``fit`` is ``match`` / ``mismatch`` / ``unknown``.

    ``unknown`` means "the file does not say, or the printer's model is not known", which is never reported as a
    problem and never as reassurance."""
    f = check_prepared_for(_facts_for(entry), origin)
    pid = entry.get("id") or entry.get("printer_id")
    base = {"printer_id": pid, "printer_name": _facts_for(entry).name}
    if f.severity == FINE:
        return {**base, "fit": "match", "sentence": f.sentence, "consequence": "", "fix": ""}
    if f.severity == LOOK:
        made_for = (f.measurement or {}).get("file_says") or "another printer"
        name = base["printer_name"]
        return {**base, "fit": "mismatch", "sentence": f.sentence,
                "consequence": (f"Its start-up commands, bed size and temperature limits are written for {made_for}. "
                                f"On {name} the print will most likely stop on its first line, or print wrongly."),
                "fix": f.fix}
    return {**base, "fit": "unknown", "sentence": f.sentence, "consequence": "", "fix": ""}


def matching_printers(origin: Any, printers: Mapping[str, Mapping[str, Any]]) -> list[str]:
    """Ids of the paired printers this file says it was made for. Empty when the file does not say."""
    return [pid for pid, e in printers.items() if fit_for(origin, {**e, "id": pid})["fit"] == "match"]


def _preview(path: Path, svc: gcode_preview.PreviewService) -> dict[str, Any]:
    url = f"/v1/files/thumbnail?path={quote(str(path), safe='')}&size=large"
    if thumbnails.from_gcode(path, thumbnails.PREFER_LARGE):
        return {"state": "ready", "source": "embedded", "url": url,
                "sentence": "The picture the slicer saved inside this file."}
    src = gcode_preview.find_source(path)
    if src is not None and thumbnails.from_3mf(src, thumbnails.PREFER_LARGE):
        return {"state": "ready", "source": "project", "source_name": src.name, "url": url,
                "sentence": f"The picture from {src.name}, the project this was sliced from."}
    st = svc.state(path)
    return {"state": st["state"], "source": "drawn" if st["state"] == "ready" else None, "url": url,
            "sentence": st["sentence"]}


def describe(path: Path, printers: Mapping[str, Mapping[str, Any]], svc: gcode_preview.PreviewService) -> dict[str, Any]:
    """Everything the screen needs to open a G-code file. Reads, never writes; never raises for a bad file."""
    facts = file_facts.read_facts(path)
    try:
        origin = source.read_origin(path)
    except Exception:                                      # noqa: BLE001 - a file we cannot read says nothing about itself
        origin = None
    sliced_for = (origin.printer_name or None) if origin else None
    fits = [fit_for(origin, {**e, "id": pid}) for pid, e in printers.items()]
    order = {"match": 0, "unknown": 1, "mismatch": 2}
    fits.sort(key=lambda r: order[r["fit"]])
    return {
        "name": path.name,
        "size_bytes": path.stat().st_size,
        "sliced_for": sliced_for,
        "sliced_for_sentence": origin.sentence() if origin else "This file does not say which printer it was sliced for.",
        "nozzle_mm": getattr(origin, "nozzle_mm", None),
        "filament_types": list(getattr(origin, "filament_types", []) or []),
        "grams": facts.grams, "time_s": facts.time_s, "layers": facts.layers, "height_mm": facts.height_mm,
        "sliced_at": facts.sliced_at,
        "preview": _preview(path, svc),
        "printers": fits,
    }
