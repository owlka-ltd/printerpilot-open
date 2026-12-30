"""WHAT A PAST PRINT WAS MADE WITH, read from the G-code the hub kept of it.

The slicer writes all of it into the file: the grams per filament in its footer (``; filament used [g] = 36.89, 125.51, 9.40,
19.19``, the real U1 globe) and the whole resolved configuration in the block after it (``layer_height``, ``nozzle_temperature``,
``<plate>_plate_temp``, ``filament_colour``). So this is a READ of a file the hub already holds, never a guess: a field the file
does not state is absent, and a print whose file was not kept says so.

Values are the SLICER'S settings, not a log of what the printer measured: the answer says so (``source``), because a
bed that was changed by hand during the print is in the ledger's events, not here.

THREAT MODEL: accidents (a file with no footer, from another slicer, or cut short). Not a file crafted to lie.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from . import gcode_settings
from .slicer.runner import parse_gcode_metrics

#: Which plate temperature applies is named by ``curr_bed_type`` (Orca's own words).
_PLATE_KEY = {"cool plate": "cool_plate_temp", "supertack plate": "supertack_plate_temp",
              "engineering plate": "eng_plate_temp", "smooth pei plate / high temp plate": "hot_plate_temp",
              "textured pei plate": "textured_plate_temp"}


def _list(v: str | None) -> list[str]:
    return [x.strip() for x in re.split(r"[;,]", v or "") if x.strip()]


def _num(v: str | None) -> float | None:
    try:
        return float(str(v).strip().rstrip("%"))
    except (TypeError, ValueError):
        return None


def _temps(raw: str | None) -> list[float]:
    return [t for t in (_num(x) for x in _list(raw)) if t is not None]


def _top(values: list[float]) -> float | None:
    return max(values) if values else None


def from_gcode(path: Path) -> dict[str, Any]:
    """The facts the file states. Never raises: an unreadable file is ``available: False`` with the reason in words."""
    try:
        metrics = parse_gcode_metrics(path)
    except OSError as e:
        return {"available": False, "why": f"The hub could not read this print's file ({type(e).__name__})."}
    try:
        cfg = gcode_settings.read_settings_from_file(path)
    except gcode_settings.SettingsError:
        cfg = {}

    grams = metrics.get("grams_per_filament") or []
    colours = _list(cfg.get("filament_colour"))
    types = _list(cfg.get("filament_type"))
    filaments = []
    for i, g in enumerate(grams):
        if g and g > 0:                                    # Orca lists every loaded filament, used or not
            filaments.append({"slot": i + 1, "grams": round(float(g), 1),
                              "colour": colours[i] if i < len(colours) and re.fullmatch(r"#[0-9A-Fa-f]{6,8}", colours[i]) else None,
                              "type": types[i] if i < len(types) else None})

    plate = (cfg.get("curr_bed_type") or "").strip()
    pkey = _PLATE_KEY.get(plate.lower())
    bed = _top(_temps(cfg.get(pkey))) if pkey else None
    bed_first = _top(_temps(cfg.get(f"{pkey}_initial_layer"))) if pkey else None
    used = {f["slot"] - 1 for f in filaments}
    nozzle = _temps(cfg.get("nozzle_temperature"))
    nozzle_first = _temps(cfg.get("nozzle_temperature_initial_layer"))
    pick = (lambda xs: _top([x for i, x in enumerate(xs) if not used or i in used] or xs))

    out: dict[str, Any] = {
        "available": bool(filaments or cfg or metrics.get("layer_count")),
        "source": "the slicer's own settings, written into the print file",
        "filaments": filaments,
        "total_grams": round(sum(f["grams"] for f in filaments), 1) if filaments else None,
        "layer_height_mm": _num(cfg.get("layer_height")),
        "first_layer_height_mm": _num(cfg.get("initial_layer_print_height")),
        "layers": metrics.get("layer_count"),
        "nozzle_c": pick(nozzle), "nozzle_first_layer_c": pick(nozzle_first),
        "bed_c": bed, "bed_first_layer_c": bed_first, "bed_plate": plate or None,
    }
    if not out["available"]:
        out["why"] = "The print file does not say what it was made with (it was not sliced by Orca or Bambu Studio)."
    return out


NOT_KEPT = {"available": False, "why": "The hub does not have this print's file, so it cannot say what it was made with."}
