"""How many copies fit on EACH printer: the read-only answer behind "Fits 9 on the U1 · 30 on the SV08 Max · 6 on the A1".

Nothing is written, nothing is sliced, nothing is sent to a printer. The count is GEOMETRY: the same functions
``copies.plan_copies`` uses (``footprint_of``, ``spacing``, ``pack_for``), so the number shown here
and the plate "Prepare N copies" writes are the same answer for the same file and gap.

TIME AND WEIGHT, and why they are often absent. A model file says nothing about how long it prints; only a slice does, and a slice
is never run unasked. Estimating from the mesh was tried on his real files and rejected: the fidget macaroon measures 198 cm3 and
913 cm2 (internal articulated surfaces) and the formula said 106-150 g against a real 36 g slice. A figure that is wrong by a
factor of three is worse than none. So an estimate is given only from EVIDENCE, best first:

1. A print of THIS model that the hub kept (``print_files``), on THIS printer, whose G-code objects are the same size as
   this file's (so it was the same scale): its slicer totals divided by its copies. "From your 9-copy print on the U1."
   The TIME is taken only from a plate of several copies: one copy alone prints slower per copy than a full plate.
2. The same, on another printer: the weight carries over (same model, same scale); the time does not.

Otherwise the answer says the time and weight come with Prepare, which slices on his say-so and reports the real numbers.

A plate is LONG when its estimate passes ``LONG_PLATE_S`` or ``ONE_REEL_G`` (caps a print at 960 g so it fits one 1 kg reel). A long
plate carries ``suggest``: the most copies that stay under both.

THREAT MODEL: accidents (a stale kept print mistaken for this model is guarded by the size check).
"""
from __future__ import annotations

import math
import os
import re
import threading
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from . import copies as copies_mod
from . import packing

LONG_PLATE_S = 24 * 3600
ONE_REEL_G = 960.0
MIN_COPIES_FOR_TIME = 2           # a time per copy is taken only from a plate of several copies (see ``evidence``)
SIZE_MATCH = 0.20                 # a kept print's objects are "this model at this scale" within this fraction of area
HEAD_BYTES = 4 * 1024 * 1024      # Orca writes EXCLUDE_OBJECT_DEFINE near the top
TAIL_BYTES = 400 * 1024           # and the totals at the bottom
CACHE_FILES = 16

_DEFINE = re.compile(rb"EXCLUDE_OBJECT_DEFINE\s+NAME=\S+.*?POLYGON=\[(\[.*?\])\]")
_PT = re.compile(rb"\[\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*\]")
_GRAMS = re.compile(rb";\s*total filament (?:used \[g\]|weight \[g\])\s*[=:]\s*([\d.]+)")
_TIME = re.compile(rb";\s*estimated printing time \(normal mode\)\s*=\s*(.+)")


@dataclass
class PerCopy:
    grams: float | None
    seconds: float | None
    basis: str                    # one sentence: where the figure comes from
    copies: int = 1               # how many copies the evidence print had (more copies: a better per-copy figure)

    def plate(self, n: int) -> dict[str, Any]:
        return {"grams": round(self.grams * n, 1) if self.grams is not None else None,
                "seconds": round(self.seconds * n) if self.seconds is not None else None, "basis": self.basis}


# ---------------------------------------------------------------------------------------------- reading the file once
_cache: "OrderedDict[tuple[str, int, int], Any]" = OrderedDict()
_cache_lock = threading.Lock()


def read_source(path: Path) -> Any:
    """``copies._read_source``, remembered per file version: a real model takes 5-8 s to read and the answer is asked
    for every time the model is opened."""
    st = path.stat()
    key = (str(path.resolve()), st.st_size, st.st_mtime_ns)
    with _cache_lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
    src = copies_mod._read_source(path)
    with _cache_lock:
        _cache[key] = src
        while len(_cache) > CACHE_FILES:
            _cache.popitem(last=False)
    return src


# ---------------------------------------------------------------------------------------------- evidence
def _duration(text: str) -> float | None:
    total, found = 0.0, False
    for v, u in re.findall(r"(\d+)\s*([dhms])", text):
        total += int(v) * {"d": 86400, "h": 3600, "m": 60, "s": 1}[u]
        found = True
    return total if found else None


def _area(pts: list[tuple[float, float]]) -> float:
    return packing.area(packing.convex_hull(pts)) if len(pts) >= 3 else 0.0


_facts_cache: "OrderedDict[tuple[str, int, int], Any]" = OrderedDict()


def gcode_facts(path: Path) -> tuple[list[float], float | None, float | None] | None:
    """``_gcode_facts``, remembered per file version: every printer's answer reads the same kept prints."""
    try:
        st = path.stat()
    except OSError:
        return None
    key = (str(path), st.st_size, st.st_mtime_ns)
    with _cache_lock:
        if key in _facts_cache:
            _facts_cache.move_to_end(key)
            return _facts_cache[key]
    got = _gcode_facts(path)
    with _cache_lock:
        _facts_cache[key] = got
        while len(_facts_cache) > 64:
            _facts_cache.popitem(last=False)
    return got


def _gcode_facts(path: Path) -> tuple[list[float], float | None, float | None] | None:
    """(area of each labelled object, total grams, total seconds) from a sliced G-code, or None when unreadable."""
    try:
        size = path.stat().st_size
        with open(path, "rb") as f:
            head = f.read(HEAD_BYTES)
            f.seek(max(0, size - TAIL_BYTES))
            tail = f.read()
    except OSError:
        return None
    areas = [_area([(float(a), float(b)) for a, b in _PT.findall(m.group(1))]) for m in _DEFINE.finditer(head)
             if not re.match(rb"EXCLUDE_OBJECT_DEFINE\s+NAME=PRIME_TOWER\b", m.group(0))]
    g = _GRAMS.search(tail) or _GRAMS.search(head)
    t = _TIME.search(tail) or _TIME.search(head)
    grams = float(g.group(1)) if g else None
    secs = _duration(t.group(1).decode("ascii", "replace")) if t else None
    return areas, grams if grams and grams > 0 else None, secs


def evidence(kept: list[dict[str, Any]], set_areas: list[float], printer_id: str,
             printer_names: dict[str, str]) -> PerCopy | None:
    """The best per-copy figure from kept prints of this model (``kept``: [{printer_id, path}]), or None.

    A kept print counts only when its labelled objects are this file's objects at this scale: the number of objects is
    a whole number of sets, and every object's footprint area is within ``SIZE_MATCH`` of the matching one here."""
    per_set = len(set_areas)
    if per_set == 0:
        return None
    want = sorted(set_areas)
    same: list[PerCopy] = []
    other: list[PerCopy] = []
    for k in kept:
        facts = gcode_facts(Path(k["path"]))
        if facts is None:
            continue
        areas, grams, secs = facts
        if not areas or len(areas) % per_set or grams is None:
            continue
        copies = len(areas) // per_set
        got = sorted(areas)
        # Compare like with like: the i-th smallest object here with the i-th smallest object in each set there.
        ok = all(abs(got[i * copies + j] - want[i]) <= SIZE_MATCH * max(want[i], 1.0)
                 for i in range(per_set) for j in range(copies))
        if not ok:
            continue
        name = printer_names.get(k["printer_id"], k["printer_id"])
        where = f"your {copies}-copy print of this model on the {name}" if copies > 1 else \
            f"your print of this model on the {name}"
        if k["printer_id"] == printer_id and copies >= MIN_COPIES_FOR_TIME:
            same.append(PerCopy(grams / copies, secs / copies if secs else None, f"From {where}.", copies))
        elif k["printer_id"] == printer_id:
            # One copy alone is not a per-copy time: small parts print slower alone (minimum layer time, travel). Measured
            # on Pocket Cat: one copy x 21 said 41 h; the real 21-copy slice said 24 h 14 min. The weight does scale.
            same.append(PerCopy(grams / copies, None, f"Weight from {where}; the time comes with Prepare.", copies))
        else:
            other.append(PerCopy(grams / copies, None, f"Weight from {where}; the time comes with Prepare.", copies))
    for found in (same, other):
        if found:
            return max(found, key=lambda p: p.copies)    # a plate of many copies is the better per-copy figure
    return None


def suggest(per: PerCopy | None, fits: int) -> tuple[bool, str, int | None]:
    """(is it long, why in words, the most copies that are not) for a full plate."""
    if per is None or fits < 1:
        return False, "", None
    plate = per.plate(fits)
    reasons = []
    if plate["seconds"] is not None and plate["seconds"] > LONG_PLATE_S:
        reasons.append(f"about {_human_time(plate['seconds'])}")
    if plate["grams"] is not None and plate["grams"] > ONE_REEL_G:
        reasons.append(f"about {plate['grams']:.0f} g, more than one 1 kg reel")
    if not reasons:
        return False, "", None
    n = fits
    while n > 1 and ((per.seconds is not None and per.seconds * n > LONG_PLATE_S)
                     or (per.grams is not None and per.grams * n > ONE_REEL_G)):
        n -= 1
    return True, f"A full plate is {' and '.join(reasons)}.", n


def _human_time(s: float) -> str:
    h = int(round(s / 3600.0))
    if h >= 48:
        return f"{h // 24} days {h % 24} hours" if h % 24 else f"{h // 24} days"
    return f"{h} hours"


# ---------------------------------------------------------------------------------------------- the answer
@dataclass
class Target:
    printer_id: str
    name: str
    bed: Any                       # copies.Bed, or None when the hub does not know this printer's plate


def for_printer(src: Any, cfg: dict[str, Any] | None, t: Target, *, gap_mm: float | None, scale: float,
                per: PerCopy | None) -> dict[str, Any]:
    out: dict[str, Any] = {"printer_id": t.printer_id, "name": t.name, "fits": 0, "layout": [], "bed": None,
                           "kept_clear": [], "estimate": None, "long": False, "why_long": "", "suggest": None,
                           "reason": None}
    if t.bed is None:
        out["reason"] = f"I do not know how big the {t.name}'s bed is, so I cannot say how many fit."
        return out
    gap, margin = copies_mod.spacing(cfg, gap_mm)
    places, here, _tower = copies_mod.pack_for(src, t.bed, cfg, gap=gap, margin=margin, scale=scale)
    out.update({"fits": len(places), "layout": [p.to_dict() for p in places], "bed": here.to_dict(), "gap_mm": gap,
                "edge_margin_mm": margin, "kept_clear": list(dict.fromkeys(k.what for k in here.keep_out))})
    if not places:
        out["reason"] = copies_mod.why_none(src, t.bed, cfg, gap=gap, margin=margin, scale=scale)
        return out
    if per is not None and abs(scale - 1.0) < 1e-6:
        out["estimate"] = per.plate(len(places))
        out["long"], out["why_long"], out["suggest"] = suggest(per, len(places))
    return out


def headline(rows: list[dict[str, Any]]) -> str:
    parts = [f"{r['fits']} on the {r['name']}" for r in rows if r.get("bed") is not None]
    if not parts:
        return "I do not know the size of any printer's bed, so I cannot say how many fit."
    if all(r["fits"] == 0 for r in rows if r.get("bed") is not None):
        return "This model does not fit on any printer's bed as it is."
    return "Fits " + " · ".join(parts)


def answer(path: Path, targets: list[Target], *, cfg: dict[str, Any] | None = None, gap_mm: float | None = None,
           scale: float = 1.0, kept: Callable[[], list[dict[str, Any]]] | None = None) -> dict[str, Any]:
    """The whole read-only answer for one model file across ``targets``. Raises ``copies.CopiesError`` when the file
    itself cannot be laid out (unreadable, several plates, not a model)."""
    src = read_source(path)
    if cfg is None:
        cfg = copies_mod._project_settings(path)
    set_areas = [_area(h) for h in src.footprints]
    names = {t.printer_id: t.name for t in targets}
    kept_list = kept() if kept is not None else []
    rows = []
    for t in targets:
        per = evidence(kept_list, set_areas, t.printer_id, names) if kept_list else None
        rows.append(for_printer(src, cfg, t, gap_mm=gap_mm, scale=scale, per=per))
    w, d = src.box[2] - src.box[0], src.box[3] - src.box[1]
    return {"ok": True, "headline": headline(rows), "printers": rows, "objects_per_copy": len(src.footprints),
            "set_size_mm": [round(w * scale, 1), round(d * scale, 1)], "scale": scale,
            "estimates_from": "evidence" if any(r["estimate"] for r in rows) else "prepare",
            "estimate_note": None if any(r["estimate"] for r in rows) else
            "The time and weight come with Prepare, which slices the plate when you ask."}
