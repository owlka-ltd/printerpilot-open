"""Design options for a brief: "a desk tidy with a pen pot, a tray for 2in sticky notes and a place for A4 reports".

Pure Python, no kernel. It produces PART DESCRIPTIONS (``schema.Part`` documents) and never geometry; the builder
turns the chosen ones into solids and the checker measures them.

HOW VARIETY IS A PROPERTY OF THE GENERATOR. Three near-identical boxes that all satisfy the brief is a failure, so the
generator does not produce "the best design plus two perturbations". It works in three steps:

  1. Enumerate a DESIGN SPACE whose axes are things a person SEES and would choose between, not dimensions:
     how the three things are arranged (a line / an L / corner to corner), which side the pot is on, the pot's
     shape, one cell or two, how tall, how heavy the walls are, a base plate or not, a finger scoop or not.
  2. Score every point for MATCH to the brief (pen capacity close to what was asked, bed use, plastic used,
     stability) and drop any that cannot work: too big for the bed, too small to hold what was asked.
  3. Pick by FARTHEST POINT: the best match first; then each next pick maximises distance from everything already
     chosen, weighted 0.65 distance to 0.35 match, among points no worse than ``MATCH_FLOOR`` below the best. A pick
     must be at least ``MIN_DISTANCE`` away from every earlier one, so two designs that differ in one cosmetic way
     can never both appear. If fewer than the asked number are different enough, fewer are returned and
     ``notes`` says so; it never pads with lookalikes.

  4. (in ``service.options``, not here) The generator never sees a solid, so what it picks is BUILT and checked, anything
     with a failed check is banned (``generate(exclude=...)``) and the pick is repeated from what is left. Estimates
     choose; builds decide. ``test_cad_options_build.py`` builds the whole space for representative briefs.

``test_cad_options.py`` pins this: the options must differ on at least three visible axes pairwise, and a mutant
that sets the distance weight to zero must make the picks collapse.

Every number in a sentence that reaches a screen is either from the brief or from a measurement of the built part.
"""
from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, field
from typing import Any

PAPER_MM = {"A4": (210.0, 297.0), "A5": (148.0, 210.0), "Letter": (215.9, 279.4)}
SHEET_MM = 0.1                      # one sheet of ordinary 80 gsm paper
PEN_PACKING = 0.55                  # share of a pot's inside that pens fill when standing loose
POT_MARGIN = 1.05                   # sized 5% over, so "holds 8" is not 7.996 rounded down to 7
OVERLAP_MM = 1.0                    # neighbouring shapes overlap by this so they fuse into one piece
NOTE_CLEARANCE_MM = 0.8             # each side
PAPER_CLEARANCE_MM = 2.0            # each side
MATCH_FLOOR = 0.25
MIN_DISTANCE = 2.2
W_DISTANCE, W_MATCH = 0.65, 0.35
MAX_COUNT = 5

LAYOUTS = {"row": "everything in a line", "corner": "an L shape", "diagonal": "paper slot corner to corner"}
POT_SHAPES = {"round": 0, "hex": 6, "square": 4}
POT_WORDS = {"round": "round", "hex": "six-sided", "square": "square"}
WALLS = {"light": 1.6, "standard": 2.4, "sturdy": 3.2}
POT_HEIGHTS = {"short": 80.0, "medium": 100.0, "tall": 125.0}
HOLDER_HEIGHTS = {"low": 45.0, "medium": 65.0, "high": 90.0}
AXES = ("layout", "mirror", "pot_shape", "cells", "pot_height", "holder_height", "wall", "plinth", "scoop")


class BriefError(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Brief:
    pens: int | None
    pen_diameter_mm: float
    note_mm: tuple[float, float] | None
    paper: str | None
    sheets: int
    max_print_hours: float | None
    count: int
    printer: str | None

    def to_dict(self) -> dict[str, Any]:
        return {"kind": "desk_tidy",
                "pen_pot": {"pens": self.pens, "pen_diameter_mm": self.pen_diameter_mm} if self.pens else None,
                "note_tray": {"width_mm": self.note_mm[0], "depth_mm": self.note_mm[1]} if self.note_mm else None,
                "document_slot": {"paper": self.paper, "sheets": self.sheets} if self.paper else None,
                "printer": self.printer, "max_print_hours": self.max_print_hours, "count": self.count}


def _num(v: Any, lo: float, hi: float, what: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise BriefError(f"{what} must be a number.")
    if not lo <= v <= hi:
        raise BriefError(f"{what} must be between {lo:g} and {hi:g}, not {v:g}.")
    return float(v)


def parse_brief(doc: Any) -> Brief:
    """Raises ``BriefError`` with one plain sentence. Unknown keys are refused, not ignored."""
    if not isinstance(doc, dict):
        raise BriefError("The brief must be an object.")
    allowed = {"kind", "pen_pot", "note_tray", "document_slot", "printer", "max_print_hours", "count"}
    extra = sorted(set(doc) - allowed)
    if extra:
        raise BriefError(f"I do not know what '{extra[0]}' means in a brief. I understand: {', '.join(sorted(allowed))}.")
    if doc.get("kind", "desk_tidy") != "desk_tidy":
        raise BriefError("I can design a desk tidy from a brief so far. For anything else, describe the part "
                         "step by step instead.")
    pens, pen_d, note, paper, sheets = None, 11.0, None, None, 100
    pot = doc.get("pen_pot")
    if pot not in (None, False):
        pot = {} if pot is True else pot
        if not isinstance(pot, dict) or set(pot) - {"pens", "pen_diameter_mm"}:
            raise BriefError("pen_pot takes pens (how many) and pen_diameter_mm.")
        pens = int(_num(pot.get("pens", 8), 1, 30, "The number of pens"))
        pen_d = _num(pot.get("pen_diameter_mm", 11.0), 5, 25, "The pen width")
    nt = doc.get("note_tray")
    if nt not in (None, False):
        nt = {} if nt is True else nt
        if not isinstance(nt, dict) or set(nt) - {"width_mm", "depth_mm"}:
            raise BriefError("note_tray takes width_mm and depth_mm, the size of the notes (2 inches is 50.8 mm).")
        note = (_num(nt.get("width_mm", 50.8), 20, 200, "The note width"),
                _num(nt.get("depth_mm", nt.get("width_mm", 50.8)), 20, 200, "The note depth"))
    ds = doc.get("document_slot")
    if ds not in (None, False):
        ds = {} if ds is True else ds
        if not isinstance(ds, dict) or set(ds) - {"paper", "sheets"}:
            raise BriefError("document_slot takes paper (A4, A5 or Letter) and sheets.")
        paper = ds.get("paper", "A4")
        if paper not in PAPER_MM:
            raise BriefError(f"I know the paper sizes {', '.join(PAPER_MM)}, not {paper!r}.")
        sheets = int(_num(ds.get("sheets", 100), 1, 500, "The number of sheets"))
    if pens is None and note is None and paper is None:
        raise BriefError("The brief asks for nothing: include a pen pot, a note tray or a document slot.")
    hours = doc.get("max_print_hours")
    hours = None if hours is None else _num(hours, 0.25, 500, "The print time limit")
    count = int(_num(doc.get("count", 3), 1, MAX_COUNT, "The number of options"))
    printer = doc.get("printer")
    if printer is not None and (not isinstance(printer, str) or not printer):
        raise BriefError("printer must be the id of one of your printers.")
    return Brief(pens, pen_d, note, paper, sheets, hours, count, printer)


# ------------------------------------------------------------------------------------------------ geometry sizing
def _regular_inradius(sides: int, circumradius: float) -> float:
    return circumradius * math.cos(math.pi / sides)


def _flat_rotation(sides: int, normal_deg: float) -> float:
    """How far to turn a build123d regular polygon (a corner at +X) so one FLAT faces ``normal_deg``."""
    if sides == 0:
        return 0.0
    step = 360.0 / sides
    return (normal_deg - 180.0 / sides) % step


@dataclass
class Sizes:
    wall: float
    holder: tuple[float, float, float] | None       # outer x, y, z
    holder_inner: tuple[float, float] | None
    pot_d: float | None                             # outer, across the corners (or round)
    pot_inner_circum: float | None
    pot_h: float | None
    pot_sides: int
    pot_inner_area: float | None
    pot_required_area: float | None
    tray: tuple[float, float, float] | None
    tray_inner: tuple[float, float] | None


def size_parts(brief: Brief, axes: dict[str, Any]) -> Sizes:
    wall = WALLS[axes["wall"]]
    holder = holder_inner = None
    if brief.paper:
        pw, _ = PAPER_MM[brief.paper]
        inner = (pw + 2 * PAPER_CLEARANCE_MM, brief.sheets * SHEET_MM + 8.0)
        holder_inner = inner
        holder = (inner[0] + 2 * wall, inner[1] + 2 * wall, HOLDER_HEIGHTS[axes["holder_height"]])
    pot_d = pot_ic = pot_h = area = req = None
    sides = POT_SHAPES[axes["pot_shape"]]
    if brief.pens:
        pot_h = POT_HEIGHTS[axes["pot_height"]]
        req = brief.pens * math.pi * (brief.pen_diameter_mm / 2) ** 2 / PEN_PACKING * POT_MARGIN
        if axes["cells"] == 2:
            req *= 1.15                              # the divider eats some of the room
        # size the inside so its AREA equals what the pens need, whatever the shape
        if sides == 0:
            pot_ic = 2 * math.sqrt(req / math.pi) / 2          # radius
            area = math.pi * pot_ic ** 2
        else:
            pot_ic = math.sqrt(req / (0.5 * sides * math.sin(2 * math.pi / sides)))   # circumradius
            area = 0.5 * sides * pot_ic ** 2 * math.sin(2 * math.pi / sides)
        extra = wall if sides == 0 else wall / math.cos(math.pi / sides)
        pot_d = 2 * (pot_ic + extra)
    tray = tray_inner = None
    if brief.note_mm:
        ti = (brief.note_mm[0] + 2 * NOTE_CLEARANCE_MM, brief.note_mm[1] + 2 * NOTE_CLEARANCE_MM)
        tray_inner = ti
        tray = (ti[0] + 2 * wall, ti[1] + 2 * wall, 22.0)
    return Sizes(wall, holder, holder_inner, pot_d, pot_ic, pot_h, sides, area, req, tray, tray_inner)


# ------------------------------------------------------------------------------------------------ layout
def _pot_extent_toward(sz: Sizes) -> float:
    """Half the pot's width in the direction a flat faces: the radius if round, the inradius if polygonal."""
    return sz.pot_d / 2 if sz.pot_sides == 0 else _regular_inradius(sz.pot_sides, sz.pot_d / 2)


def layout(brief: Brief, sz: Sizes, axes: dict[str, Any]) -> list[dict[str, Any]]:
    """Positions as a list of placements {role, x, y, rot, ...}, centred on the origin. Pure arithmetic."""
    mirror = -1.0 if axes["mirror"] == "right" else 1.0
    ov = OVERLAP_MM
    items: list[dict[str, Any]] = []
    holder, pot, tray = sz.holder, sz.pot_d, sz.tray
    pot_r = _pot_extent_toward(sz) if pot else 0.0
    kind = axes["layout"]
    if kind == "diagonal" and holder:
        # the slot runs corner to corner at 45 degrees; the pot and tray sit in the two empty triangles beside it
        u, v = (math.cos(math.radians(45)), math.sin(math.radians(45))), (-math.sin(math.radians(45)), math.cos(math.radians(45)))
        items.append({"role": "holder", "x": 0.0, "y": 0.0, "rot": 45.0})
        side = holder[1] / 2
        if pot:
            d = side + pot_r - ov
            a = -holder[0] * 0.18 * mirror
            items.append({"role": "pot", "x": a * u[0] - d * v[0], "y": a * u[1] - d * v[1],
                          "rot": _flat_rotation(sz.pot_sides, 45.0 + 90.0), "flat": 135.0})   # a flat toward the holder
        if tray:
            # Turned with the slot so a FLAT side lies against its wall. Left square to the page, the tray met the slot
            # at one corner only, and any rounding of that corner (the finger-scoop designs) left it floating free.
            reach = tray[1] / 2
            a = holder[0] * 0.18 * mirror
            items.append({"role": "tray", "x": a * u[0] + (side + reach - ov) * v[0],
                          "y": a * u[1] + (side + reach - ov) * v[1], "rot": 45.0})
        return _centre(items, sz)
    if holder:
        hw, ht = holder[0], holder[1]
        items.append({"role": "holder", "x": 0.0, "y": 0.0, "rot": 0.0})
        front = -ht / 2 + ov                                # y of the holder's front face, pushed inward by the overlap
        flat = _flat_rotation(sz.pot_sides, 90.0)
        if kind == "row":
            if pot:
                items.append({"role": "pot", "x": mirror * (-hw / 2 + pot / 2 + 2.0), "y": front - pot_r, "rot": flat,
                              "flat": 90.0})
            if tray:
                items.append({"role": "tray", "x": mirror * (hw / 2 - tray[0] / 2 - 2.0), "y": front - tray[1] / 2, "rot": 0.0})
        else:                                               # corner: pot against the holder, tray in front of the pot
            x0 = mirror * (-hw / 2 + max(pot or 0, tray[0] if tray else 0) / 2 + 2.0)
            y = front
            if pot:
                items.append({"role": "pot", "x": x0, "y": y - pot_r, "rot": flat, "flat": 90.0})
                y = y - 2 * pot_r + ov
            if tray:
                items.append({"role": "tray", "x": x0, "y": y - tray[1] / 2, "rot": 0.0})
        return _centre(items, sz)
    # no document slot: pot and tray side by side
    x = 0.0
    if pot:
        items.append({"role": "pot", "x": x, "y": 0.0, "rot": _flat_rotation(sz.pot_sides, 0.0), "flat": 0.0})
        x += pot_r
    if tray:
        items.append({"role": "tray", "x": x + tray[0] / 2 - ov, "y": 0.0, "rot": 0.0})
    return _centre(items, sz)


def _footprint(item: dict[str, Any], sz: Sizes) -> list[tuple[float, float]]:
    """Corner points (a circle is approximated by 16 points) of one placed item, for the bounding box."""
    r = item["role"]
    if r == "pot":
        n = sz.pot_sides or 16
        return [(item["x"] + sz.pot_d / 2 * math.cos(math.radians(item["rot"]) + 2 * math.pi * k / n),
                 item["y"] + sz.pot_d / 2 * math.sin(math.radians(item["rot"]) + 2 * math.pi * k / n)) for k in range(n)]
    w, d = (sz.holder[0], sz.holder[1]) if r == "holder" else (sz.tray[0], sz.tray[1])
    c, s = math.cos(math.radians(item["rot"])), math.sin(math.radians(item["rot"]))
    return [(item["x"] + sx * w / 2 * c - sy * d / 2 * s, item["y"] + sx * w / 2 * s + sy * d / 2 * c)
            for sx in (-1, 1) for sy in (-1, 1)]


def _centre(items: list[dict[str, Any]], sz: Sizes) -> list[dict[str, Any]]:
    pts = [p for it in items for p in _footprint(it, sz)]
    cx = (min(p[0] for p in pts) + max(p[0] for p in pts)) / 2
    cy = (min(p[1] for p in pts) + max(p[1] for p in pts)) / 2
    return [{**it, "x": round(it["x"] - cx, 3), "y": round(it["y"] - cy, 3), "rot": round(it["rot"], 3)} for it in items]


def extent(items: list[dict[str, Any]], sz: Sizes, plinth: float = 0.0) -> tuple[float, float]:
    pts = [p for it in items for p in _footprint(it, sz)]
    return (max(p[0] for p in pts) - min(p[0] for p in pts) + 2 * plinth,
            max(p[1] for p in pts) - min(p[1] for p in pts) + 2 * plinth)


# ------------------------------------------------------------------------------------------------ the part document
PLINTH_MARGIN, PLINTH_THICK = 4.0, 2.4


def build_doc(brief: Brief, axes: dict[str, Any], name: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """-> (part description, estimate). The estimate is arithmetic, used only to choose which options to build."""
    sz = size_parts(brief, axes)
    items = layout(brief, sz, axes)
    plinth = axes["plinth"] and axes["layout"] != "diagonal"
    w, d = extent(items, sz, PLINTH_MARGIN if plinth else 0.0)
    ops: list[dict[str, Any]] = []
    if plinth:
        ops.append({"id": "plinth", "op": "box", "size": [round(w, 2), round(d, 2), PLINTH_THICK],
                    "corner_radius": 6.0, "at": [0, 0, 0]})
    for it in items:
        at = [it["x"], it["y"], 0]
        if it["role"] == "holder":
            ops.append({"id": "slot", "op": "tray", "size": [round(v, 3) for v in sz.holder], "wall": sz.wall,
                        "floor": sz.wall, "corner_radius": 0.0, "at": at, "rotate_z": it["rot"]})
        elif it["role"] == "pot":
            ops.append({"id": "pot", "op": "pot", "outer_diameter": round(sz.pot_d, 3), "height": sz.pot_h,
                        "wall": sz.wall, "floor": 2.0, "sides": sz.pot_sides, "at": at, "rotate_z": it["rot"]})
            if axes["cells"] == 2:
                # the divider runs across the pot along the direction one flat faces, so both ends meet a flat
                inradius = sz.pot_inner_circum * (1.0 if sz.pot_sides == 0 else math.cos(math.pi / sz.pot_sides))
                ops.append({"id": "pot_divider", "op": "divider", "length": round(2 * inradius + sz.wall, 3),
                            "thickness": max(1.6, sz.wall), "height": round(sz.pot_h * 0.85, 2),
                            "at": [it["x"], it["y"], 2.0], "rotate_z": it["flat"]})
        elif it["role"] == "tray":
            ops.append({"id": "notes", "op": "tray", "size": [round(v, 3) for v in sz.tray], "wall": sz.wall,
                        "floor": 2.0, "corner_radius": 3.0 if axes["scoop"] else 0.0, "at": at, "rotate_z": it["rot"]})
            if axes["scoop"] and axes["layout"] == "diagonal":
                # the tray's near wall is the one fused to the slot, so the scoop goes in its FAR wall (local +Y), turned
                # with the tray. Cutting the near wall cut the tray loose from the part (two pieces).
                off = sz.tray[1] / 2 - sz.wall / 2
                ops.append({"id": "notes_scoop", "op": "box", "mode": "cut", "rotate_z": 45.0,
                            "size": [round(min(24.0, sz.tray[0] * 0.5), 2), round(sz.wall + 2.0, 2), 22.0 - 8.0],
                            "at": [round(it["x"] - math.sin(math.radians(45)) * off, 3),
                                   round(it["y"] + math.cos(math.radians(45)) * off, 3), 8.0]})
            elif axes["scoop"]:
                ops.append({"id": "notes_scoop", "op": "box", "mode": "cut",
                            "size": [round(min(24.0, sz.tray[0] * 0.5), 2), round(sz.wall + 2.0, 2), 22.0 - 8.0],
                            "at": [it["x"], round(it["y"] - sz.tray[1] / 2 + sz.wall / 2, 3), 8.0]})
    vol = estimate_volume_mm3(sz, axes, w, d, plinth)
    h = max([sz.pot_h or 0, (sz.holder or (0, 0, 0))[2], (sz.tray or (0, 0, 0))[2]])
    doc = {"schema": 1, "name": name, "ops": ops}
    return doc, {"footprint_mm": [round(w, 1), round(d, 1)], "height_mm": h, "volume_mm3": vol,
                 "pot_inner_area_mm2": sz.pot_inner_area, "pot_required_area_mm2": sz.pot_required_area}


def estimate_volume_mm3(sz: Sizes, axes: dict[str, Any], w: float, d: float, plinth: bool) -> float:
    v = 0.0
    if sz.holder:
        hx, hy, hz = sz.holder
        v += hx * hy * hz - (hx - 2 * sz.wall) * (hy - 2 * sz.wall) * (hz - sz.wall)
    if sz.pot_d:
        outer = (math.pi * (sz.pot_d / 2) ** 2) if sz.pot_sides == 0 else 0.5 * sz.pot_sides * (sz.pot_d / 2) ** 2 * math.sin(2 * math.pi / sz.pot_sides)
        v += (outer - sz.pot_inner_area) * sz.pot_h + sz.pot_inner_area * 2.0
        if axes["cells"] == 2:
            v += 2 * sz.pot_inner_circum * 1.6 * sz.pot_h * 0.85
    if sz.tray:
        tx, ty, tz = sz.tray
        v += tx * ty * tz - (tx - 2 * sz.wall) * (ty - 2 * sz.wall) * (tz - 2.0)
    if plinth:
        v += w * d * PLINTH_THICK
    return v


# ------------------------------------------------------------------------------------------------ choosing
@dataclass
class Candidate:
    axes: dict[str, Any]
    doc: dict[str, Any]
    estimate: dict[str, Any]
    quality: float = 0.0
    parts_of_quality: dict[str, float] = field(default_factory=dict)


def _title(axes: dict[str, Any], brief: Brief) -> str:
    lay = LAYOUTS[axes["layout"]]
    bits = [lay[0].upper() + lay[1:]]
    if brief.pens:
        bits.append(f"{POT_WORDS[axes['pot_shape']]} pen pot" + (" with two sections" if axes["cells"] == 2 else ""))
    bits.append({"light": "light on plastic", "standard": "standard walls", "sturdy": "extra sturdy"}[axes["wall"]])
    return ", ".join(bits)


def space() -> list[dict[str, Any]]:
    keys = (("layout", tuple(LAYOUTS)), ("mirror", ("left", "right")), ("pot_shape", tuple(POT_SHAPES)),
            ("cells", (1, 2)), ("pot_height", tuple(POT_HEIGHTS)), ("holder_height", tuple(HOLDER_HEIGHTS)),
            ("wall", tuple(WALLS)), ("plinth", (False, True)), ("scoop", (False, True)))
    return [dict(zip((k for k, _ in keys), combo)) for combo in itertools.product(*(vals for _, vals in keys))]


def _relevant(brief: Brief, axes: dict[str, Any]) -> bool:
    """Drop points that differ only in an axis the brief does not use, or that make no visible difference, so the space
    has no duplicates under another name: a layout needs a slot plus something to arrange, a scoop needs a tray, and a
    base plate is only drawn under the straight layouts (``build_doc`` leaves it out of the diagonal one)."""
    arranged = bool(brief.paper and (brief.pens or brief.note_mm))
    n_items = bool(brief.pens) + bool(brief.note_mm) + bool(brief.paper)
    if not brief.pens and (axes["pot_shape"] != "round" or axes["cells"] != 1 or axes["pot_height"] != "medium"):
        return False
    if not brief.paper and axes["holder_height"] != "medium":
        return False
    if not brief.note_mm and axes["scoop"]:
        return False
    if not arranged and (axes["layout"] != "row" or axes["mirror"] != "left"):
        return False
    if n_items == 1 and axes["plinth"]:
        return False
    if axes["layout"] == "diagonal" and axes["plinth"]:
        return False
    if axes["layout"] == "corner" and not (brief.pens and brief.note_mm):
        return False                      # "an L" stacks the pot and the tray; with one of them it is the straight row
    return True


def score(cands: list[Candidate], brief: Brief, bed: tuple[float, float, float | None] | None) -> list[Candidate]:
    """Drop what cannot work, score the rest 0..1. A bed of None is "unknown": nothing is dropped for size."""
    kept: list[Candidate] = []
    for c in cands:
        e = c.estimate
        w, d = e["footprint_mm"]
        if bed is not None:
            bw, bd_, bh = bed
            fits = (w <= bw and d <= bd_) or (d <= bw and w <= bd_)
            if not fits or (bh is not None and e["height_mm"] > bh):
                continue
            tries = ([max(w / bw, d / bd_)] if (w <= bw and d <= bd_) else []) + \
                    ([max(d / bw, w / bd_)] if (d <= bw and w <= bd_) else [])
            use = min(tries)
            bed_score = max(0.0, 1.0 - abs(use - 0.75) / 0.75)
        else:
            bed_score = 0.5
        cap = 1.0
        if e["pot_required_area_mm2"]:
            ratio = e["pot_inner_area_mm2"] / e["pot_required_area_mm2"]
            if ratio < 0.999:
                continue
            cap = max(0.0, 1.0 - (ratio - 1.0))
        base_w = min(w, d)
        stab = min(1.0, 2.5 / max(e["height_mm"] / max(base_w, 1.0), 1e-6))
        c.parts_of_quality = {"capacity": cap, "bed_use": bed_score, "stability": stab}
        kept.append(c)
    if not kept:
        return kept
    vols = [c.estimate["volume_mm3"] for c in kept]
    lo, hi = min(vols), max(vols)
    for c in kept:
        light = 1.0 if hi == lo else 1.0 - (c.estimate["volume_mm3"] - lo) / (hi - lo)
        p = c.parts_of_quality
        p["lightness"] = light
        c.quality = round(0.35 * p["capacity"] + 0.25 * p["bed_use"] + 0.2 * light + 0.2 * p["stability"], 5)
    return kept


_NUMERIC = {"pot_height": (tuple(POT_HEIGHTS), 0.6), "holder_height": (tuple(HOLDER_HEIGHTS), 0.4),
            "wall": (tuple(WALLS), 0.6)}
_CATEGORICAL = {"layout": 1.2, "mirror": 0.3, "pot_shape": 0.9, "cells": 0.6, "plinth": 0.5, "scoop": 0.4}


def distance(a: Candidate, b: Candidate) -> float:
    """How visibly different two designs are. Weighted: a different arrangement counts for more than a different
    wall thickness, and the footprint area counts so a long thin design is far from a squat one."""
    dist = 0.0
    for k, w in _CATEGORICAL.items():
        dist += w * (a.axes[k] != b.axes[k])
    for k, (order, w) in _NUMERIC.items():
        dist += w * abs(order.index(a.axes[k]) - order.index(b.axes[k])) / (len(order) - 1)
    fa, fb = a.estimate["footprint_mm"], b.estimate["footprint_mm"]
    aa, ab = fa[0] * fa[1], fb[0] * fb[1]
    dist += 0.9 * abs(aa - ab) / max(aa, ab, 1.0)
    dist += 0.5 * (abs(fa[0] / max(fa[1], 1) - fb[0] / max(fb[1], 1)) > 0.5)        # landscape vs squarer
    return dist


def pick(cands: list[Candidate], count: int, *, w_distance: float = W_DISTANCE, w_match: float = W_MATCH,
         min_distance: float = MIN_DISTANCE, floor: float = MATCH_FLOOR) -> list[Candidate]:
    """Best match first, then farthest-point. Deterministic: ties go to the earlier point in ``space()`` order."""
    if not cands:
        return []
    order = sorted(range(len(cands)), key=lambda i: (-cands[i].quality, i))
    chosen = [cands[order[0]]]
    best = chosen[0].quality
    while len(chosen) < count:
        top, top_score = None, -1.0
        for i in order:
            c = cands[i]
            if c in chosen or c.quality < best - floor:
                continue
            nearest = min(distance(c, x) for x in chosen)
            if nearest < min_distance:
                continue
            s = w_distance * nearest / 4.0 + w_match * c.quality
            if s > top_score + 1e-12:
                top, top_score = c, s
        if top is None:
            break
        chosen.append(top)
    return chosen


@dataclass
class OptionSet:
    brief: Brief
    candidates: list[Candidate]
    notes: list[str]
    considered: int


def axes_key(axes: dict[str, Any]) -> tuple:
    return tuple(sorted(axes.items()))


def generate(brief: Brief, bed: tuple[float, float, float | None] | None = None,
             exclude: frozenset[tuple] | set[tuple] = frozenset()) -> OptionSet:
    """``exclude`` holds ``axes_key`` of designs already BUILT and found unprintable; they are never picked again, so
    the caller can build, drop what failed, and ask for a replacement that is still different from the survivors."""
    notes: list[str] = []
    cands: list[Candidate] = []
    for axes in space():
        if not _relevant(brief, axes) or axes_key(axes) in exclude:
            continue
        doc, est = build_doc(brief, axes, "")
        cands.append(Candidate(axes, doc, est))
    considered = len(cands)
    kept = score(cands, brief, bed)
    if not kept:
        notes.append("None of the designs I can make fit your printer's bed while holding everything you asked for.")
        return OptionSet(brief, [], notes, considered)
    chosen = pick(kept, brief.count)
    for c in chosen:
        c.doc["name"] = _title(c.axes, brief)
    if len(chosen) < brief.count:
        notes.append(f"I could only find {len(chosen)} design{'s' if len(chosen) != 1 else ''} that "
                     f"{'are' if len(chosen) != 1 else 'is'} really different from each other and fit; "
                     "I would rather show you fewer than the same design twice.")
    return OptionSet(brief, chosen, notes, considered)
