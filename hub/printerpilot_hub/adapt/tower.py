"""The prime tower: how big it will be, and which filaments a model really prints in.

A tower is built only when a print changes filament, and how much of the bed it takes depends on the printer, the number
of filaments and the HEIGHT of the print: a two-colour coaster on a Snapmaker U1 gets one about 35 mm across, a 250 mm
figure on the same printer one about 60 mm. Reserving the width setting as a square was wrong both ways (66 mm on the H3C
for a tower that came out 28 mm; 40 mm on the U1 for a tall one that needs 60).

WHERE THE SIZE COMES FROM. ``footprint`` is OrcaSlicer 2.5.1's own estimate (``GCode/WipeTowerEstimate.cpp`` and the
helpers in ``GCode/WipeTower.cpp``), ported; Bambu Studio's planner is the one Orca calls Type1. It is an estimate made
before slicing. Compared with the towers really printed in ``tests/test_prime_tower_real.py``: never smaller, at most a few
mm larger.

WHAT IT DOES NOT MODEL: smooth timelapse and clumping detection (a tower with one filament), per-object layer heights,
and a tower the customer turned (``wipe_tower_rotation_angle``).

THREAT MODEL: accidents.
"""
from __future__ import annotations

import json
import math
import re
import xml.etree.ElementTree as ET
import zipfile
import zlib
from pathlib import Path
from typing import Any

from .source import feature_filaments, filament_numbers, is_filament_key

MODEL_SETTINGS = "Metadata/model_settings.config"
PROJECT_SETTINGS = "Metadata/project_settings.config"

#: Where both slicers stand the tower when nothing says otherwise (``wipe_tower_x`` / ``wipe_tower_y`` defaults).
DEFAULT_AT = (15.0, 220.0)

#: The settings a tower's size and place are worked out from (a cache keyed on a size must include these).
KEYS = ("enable_prime_tower", "filament_colour", "prime_tower_width", "prime_tower_brim_width", "prime_volume",
        "filament_prime_volume", "filament_adhesiveness_category", "wipe_tower_x", "wipe_tower_y", "wipe_tower_type",
        "wipe_tower_wall_type", "prime_tower_rib_wall", "wipe_tower_rib_width", "prime_tower_rib_width",
        "wipe_tower_extra_rib_length", "prime_tower_extra_rib_length", "wipe_tower_extra_spacing",
        "prime_tower_infill_gap", "printer_model", "nozzle_diameter", "layer_height", "initial_layer_print_height")

_MIN_DEPTH = ((5.0, 5.0), (100.0, 20.0), (250.0, 40.0), (350.0, 60.0))     # tower height -> least depth that stands up


def first(v: Any) -> Any:
    return v[0] if isinstance(v, list) and v else (None if isinstance(v, list) else v)


def number(v: Any, default: float) -> float:
    try:
        return float(str(first(v)).strip().rstrip("%"))
    except (TypeError, ValueError):
        return default


def truthy(v: Any) -> bool:
    return str(first(v) or "0").strip().lower() in ("1", "true", "yes", "on")


# ---------------------------------------------------------------------------------------------- how big
def min_depth(height: float) -> float:
    lo_h, lo_d = _MIN_DEPTH[0]
    if height <= lo_h:
        return lo_d
    for h, d in _MIN_DEPTH[1:]:
        if height <= h:
            return lo_d + (height - lo_h) / (h - lo_h) * (d - lo_d)
        lo_h, lo_d = h, d
    return lo_d


def _rib_side(width: float, depth: float, rib_width: float, extra: float, height: float) -> float:
    diagonal = math.hypot(width, depth)
    rib = diagonal
    if depth < min_depth(height):
        rib = max(rib, min_depth(height) * math.sqrt(2))
    rib = max(diagonal, rib + extra)
    return max(width, depth) + 2 * ((rib - diagonal) / 2 + min(rib_width, min(width, depth) / 2) / 2) / math.sqrt(2)


def _blocks_depth(purges: list[tuple[float, str]], width: float, layer: float, nozzle: float, spacing: float) -> float:
    pw = nozzle * 1.25
    line = width - 2 * pw
    if line <= 0:
        return 0.0
    area = layer * (pw - layer * (1 - math.pi / 4))
    blocks: dict[str, list[float]] = {}
    for volume, category in purges:
        blocks.setdefault(category, []).append(math.ceil(volume / area / line) * pw * spacing)
    return pw + sum(sum(b) - (min(b) if len(b) == len(purges) else 0.0) for b in blocks.values())


def _per_filament(v: Any, n: int, default: Any) -> list[Any]:
    vals = v if isinstance(v, list) and v else [default if v is None or v == [] else v]
    return [vals[i] if i < len(vals) else vals[0] for i in range(n)]


def footprint(cfg: dict[str, Any], filaments: int, height: float) -> tuple[float, float, float]:
    """-> (width, depth, margin) in mm of the tower for ``filaments`` filaments under a print ``height`` mm tall.
    ``wipe_tower_x`` / ``y`` is the low corner of width x depth; ``margin`` (the brim) goes round that on every side."""
    nozzle = number(cfg.get("nozzle_diameter"), 0.4) or 0.4
    layer = number(cfg.get("layer_height"), 0.2) or 0.2
    layer1 = number(cfg.get("initial_layer_print_height"), 0.0) or layer
    layer = min(layer, layer1)
    volume = number(cfg.get("prime_volume"), 45.0)
    bambu = str(first(cfg.get("printer_model")) or "").startswith("Bambu Lab") or \
        str(first(cfg.get("wipe_tower_type")) or "").lower() == "type1"
    width = number(cfg.get("prime_tower_width"), 60.0)
    if cfg.get("wipe_tower_wall_type") is not None:
        wall = str(first(cfg.get("wipe_tower_wall_type"))).strip().lower()
    else:
        wall = "rib" if cfg.get("prime_tower_rib_wall") is None or truthy(cfg.get("prime_tower_rib_wall")) else "rectangle"
    rib_w = number(cfg.get("wipe_tower_rib_width", cfg.get("prime_tower_rib_width")), 8.0)
    extra = number(cfg.get("wipe_tower_extra_rib_length", cfg.get("prime_tower_extra_rib_length")), 0.0)
    least = min_depth(height)
    n = max(2, filaments)
    if bambu:
        spacing = number(cfg.get("prime_tower_infill_gap"), 150.0) / 100
        vols = [number(v, volume) for v in _per_filament(cfg.get("filament_prime_volume"), n, volume)]
        cats = [str(c) for c in _per_filament(cfg.get("filament_adhesiveness_category"), n, "0")]
        purges = list(zip(vols, cats))
        if wall == "rib":
            pw = nozzle * 1.25
            side = math.ceil(math.sqrt(_blocks_depth(purges, width, layer, nozzle, spacing) * width) / pw) * pw
            w = d = _rib_side(side, _blocks_depth(purges, side, layer, nozzle, spacing), rib_w, extra, height)
        else:
            w, d = width, max(least + nozzle * 1.25, _blocks_depth(purges, width, layer, nozzle, spacing))
    else:
        spacing = max(1.0, number(cfg.get("wipe_tower_extra_spacing"), 100.0) / 100)
        nozzles = cfg.get("nozzle_diameter")
        total = volume * (n if isinstance(nozzles, list) and len(nozzles) == 2 else n - 1)
        if wall == "rib":
            side = math.sqrt(total / layer * spacing)
            w = d = _rib_side(side, side, rib_w, extra, height)
        else:
            w, d = width, max(least, total / (layer * width) * spacing)
    brim = number(cfg.get("prime_tower_brim_width"), 3.0)
    if brim < 0:
        brim = min(8.0, height * 0.08)
    if wall == "cone":
        brim += 0.2 * max(w, d)                  # the cone's foot bulges past the body
    return w, d, brim


# ---------------------------------------------------------------------------------------------- which filaments
_CHANGE = re.compile(r'<layer\b[^>]*\btype="(?:2|ToolChange)"[^>]*>')
_PAINT = re.compile(rb'(?:paint_color|mmu_segmentation)="([0-9A-Fa-f]*)"')


def _paint_states(s: bytes) -> set[int]:
    """The filament numbers one painted triangle uses (format: ``rewrite.py``, "painted colours"). Raises ValueError."""
    out: set[int] = set()
    nib = [int(chr(c), 16) for c in reversed(s)]
    i = 0
    while i < len(nib):
        n = nib[i]
        i += 1
        if n & 3:
            continue                             # a split: its children follow
        state = n >> 2
        if state == 3:
            if i >= len(nib):
                raise ValueError("paint string ends inside a state")
            state += nib[i]
            i += 1
        out.add(state)
    return out


def _painted(z: zipfile.ZipFile) -> set[int]:
    seen: set[bytes] = set()
    out: set[int] = set()
    for info in z.infolist():
        if not info.filename.lower().endswith(".model"):
            continue
        with z.open(info) as f:
            tail = b""
            while chunk := f.read(4 << 20):
                buf = tail + chunk
                cut = buf.rfind(b"<")            # an attribute never crosses a tag, so everything before is whole
                cut = len(buf) if cut < 0 else cut
                seen.update(_PAINT.findall(buf, 0, cut))
                tail = buf[cut:]
            seen.update(_PAINT.findall(tail))
    for s in seen:
        out |= _paint_states(s)
    return out - {0}


def featured(cfg: dict[str, Any], *, supports: bool = False) -> set[int] | None:
    """The filaments these settings give to walls, infill, surfaces or support. A support filament counts unless the
    settings say supports are off (and nothing else says they are on: ``supports``). None when one cannot be read."""
    off = cfg.get("enable_support") is not None and not truthy(cfg["enable_support"]) and not supports
    return feature_filaments({k: v for k, v in cfg.items() if not (off and "support" in k)})


def used_filaments(path: str | Path, cfg: dict[str, Any] | None = None) -> set[int] | None:
    """The filament numbers (from 1) this 3MF can print in: its objects, parts and height ranges, painted colours, colour
    changes at a height, and the filament given to walls, infill or support (``source.is_filament_key``). A project can
    list four and use one. A support filament counts unless the settings say supports are off everywhere.

    ``cfg`` is the settings the slice will use; without it the file's own. None when it cannot be told (unreadable, no
    object list): the caller must then not assume one colour."""
    used: set[int] = set()
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            if MODEL_SETTINGS not in names:
                return None
            if cfg is None:
                cfg = json.loads(z.read(PROJECT_SETTINGS)) if PROJECT_SETTINGS in names else {}
            roots = [ET.fromstring(z.read(n)) for n in (MODEL_SETTINGS, "Metadata/layer_config_ranges.xml") if n in names]
            keyed = [(el.get("key") or el.get("opt_key") or "", el.get("value", el.text)) for r in roots for el in r.iter()]
            on = any(k == "enable_support" and truthy(v) for k, v in keyed)
            off = cfg.get("enable_support") is not None and not truthy(cfg["enable_support"]) and not on
            for k, v in keyed:
                if is_filament_key(k) and not (off and "support" in k):
                    got = filament_numbers(v)
                    if got is None:
                        return None
                    used |= got
            mine = featured(cfg, supports=on)
            if mine is None:
                return None
            used |= mine
            for obj in roots[0].iter("object"):
                own = [m.get("value") for m in obj.findall("metadata") if m.get("key") == "extruder"]
                if not own or own[0] == "0":
                    used.add(1)                  # an object that says nothing prints on filament 1
            if "Metadata/custom_gcode_per_layer.xml" in names:
                for tag in _CHANGE.findall(z.read("Metadata/custom_gcode_per_layer.xml").decode("utf-8", "replace")):
                    to = re.search(r'\bextruder="(\d+)"', tag)
                    if to is None:
                        return None
                    used.add(int(to.group(1)))
            used |= _painted(z)
    except (OSError, ValueError, KeyError, RuntimeError, AttributeError, ET.ParseError, zlib.error, zipfile.BadZipFile):
        return None
    used.discard(0)                              # 0 = "whatever the object prints in"
    return used or None
