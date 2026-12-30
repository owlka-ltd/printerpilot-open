"""How many copies fit on a printer's plate, and exactly where each one goes.

The first cut (``copies.layout_cells``) counted axis-aligned rectangles on a grid. That under-counts anything that is not
a rectangle: a triangle, a D-shape, a long diagonal part, a round fidget whose bounding square wastes its corners. This
module packs the way a slicer's own arrange does it -- footprints as convex polygons, rotations allowed -- and returns the
placements themselves, so the number shown ("Fits 9 on the U1") and the plate that is written are the same answer.

HOW IT PACKS (all geometry, nothing is sliced)
1. The footprint is the CONVEX HULL of everything on the plate seen from above (the same outline Orca's arrange uses by
   default). A concave model is treated as its hull: copies never interlock, which is what a slicer would do too.
2. For every rotation (every 5 degrees), it finds the densest LATTICE the shape tiles in: rows of copies as close as the
   gap allows, the next row slid sideways by whatever offset lets it nest deepest (a staggered row of circles is the
   classic case). For shapes that are not symmetric it also tries PAIRS -- one copy and one turned half-way round --
   which is how triangles and D-shapes pack.
3. The best few lattices are laid on the real usable bed at many phases (where the first copy starts), and each
   position is kept only if the copy is inside the bed's edge margin and clear of every keep-out area.
4. Whatever room is left is then filled greedily, front-left first, with copies turned to the best angle or a quarter
   turn from it -- which picks up the extra column a grid leaves at the edge.

The answer is never smaller than the old rectangle grid: the axis-aligned grid is one of the candidates.

THE USABLE BED (``usable_bed``) comes from the printer's own slicer profile, never a hard-coded size:
* ``printable_area`` -- the plate.
* ``bed_exclude_area`` -- areas the maker says not to print on.
* the PRIMING LINE the printer draws at the start of every print, read from the profile's own start G-code (the U1 draws
  one from X10 to X110 along the front edge; the A1 a flow-calibration line along the front middle). A copy placed on it
  would be printed on top of a blob.
* the PRIME TOWER, when the project will build one (multi-colour and switched on).
* the nozzle-wrap check corner (``head_wrap_detect_zone``), only when wrap detection is switched on, which is when the
  slicer itself keeps it clear.
* the U1's four heads all reach the whole plate: its profile has no per-head printable area (``extruder_printable_area``)
  and every ``extruder_offset`` is 0x0, so nothing extra is reserved for them. A printer whose profile does declare
  per-head areas has the intersection used (see ``usable_bed``).

WHAT IT DOES NOT KNOW, honestly
* Supports and brims reach past the footprint by an amount only a slice reveals; the gap covers ordinary cases and a brim in the
  project's settings widens it (``copies._spread``). A brim is added only when one is needed, so none is assumed.
* The prime tower's size is the slicer's own estimate for this height and number of colours (``tower.footprint``), not the
  finished tower.

THREAT MODEL: accidents. Inputs are the printer's profile and a model file the customer chose.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from . import tower as _tower
from .source import Pt, _hull, parse_polygon

Poly = list[Pt]
Rect = tuple[float, float, float, float]

ANGLE_STEP_DEG = 5               # rotations tried for the single-copy lattice
PAIR_ANGLE_STEP_DEG = 15         # rotations tried for the paired (one turned 180) lattice
OFFSET_SAMPLES = 24              # sideways row offsets tried per lattice
PAIR_SLIDES = 5                  # how the turned copy of a pair is slid along its partner
PAIR_OFFSET_SAMPLES = 8          # sideways row offsets tried per paired lattice
PHASES = 6                       # where the first copy starts, per axis, when a lattice is laid on the bed
LATTICES_TRIED = 10              # densest lattices actually laid on the bed (plus the plain grids, always)
MAX_HULL_VERTICES = 32           # a footprint with more corners is replaced by a slightly larger 32-sided outline
DILATE_SEGMENTS = 12             # corners of the polygon standing in for a circle when a footprint is grown by the gap
FILL_BUDGET = 60_000             # positions the greedy edge fill may test, so a tiny part on a big bed stays quick
FILL_EXACT_BUDGET = 4_000        # exact (separating-axis) tests the edge fill may make: the costly kind, ~0.2 ms each
PRIME_LINE_PAD_MM = 1.0          # a priming line is about a line width wide; this is half of it plus a little
KEEP_OUT_CLEARANCE_MM = 2.0      # between a copy and a keep-out area, at the least
PRIME_LINE_CLEARANCE_MM = 1.0    # between a copy and the priming line (already padded by PRIME_LINE_PAD_MM)
EPS = 1e-6


# ---------------------------------------------------------------------------------------------- convex geometry
def convex_hull(points: Iterable[Pt]) -> Poly:
    """Counter-clockwise convex hull."""
    return _hull(list(points))


def circumscribe(poly: Poly, k: int = MAX_HULL_VERTICES) -> Poly:
    """A k-sided convex polygon that CONTAINS ``poly`` (built from its support lines in k directions). Used to cap the
    corner count of a scanned model's hull; it can only make a footprint larger, never smaller."""
    if len(poly) <= k:
        return poly
    dirs = [(math.cos(2 * math.pi * i / k), math.sin(2 * math.pi * i / k)) for i in range(k)]
    h = [max(x * nx + y * ny for x, y in poly) for nx, ny in dirs]
    out: Poly = []
    for i in range(k):
        (a1, b1), c1 = dirs[i], h[i]
        (a2, b2), c2 = dirs[(i + 1) % k], h[(i + 1) % k]
        det = a1 * b2 - a2 * b1
        out.append(((c1 * b2 - c2 * b1) / det, (a1 * c2 - a2 * c1) / det))
    return convex_hull(out)


def rotate(poly: Poly, deg: float) -> Poly:
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    return [(x * c - y * s, x * s + y * c) for x, y in poly]


def translate(poly: Poly, dx: float, dy: float) -> Poly:
    return [(x + dx, y + dy) for x, y in poly]


def dilate(poly: Poly, r: float) -> Poly:
    """Grow a convex polygon outwards by at least ``r`` everywhere (Minkowski sum with a polygon that contains a circle
    of radius ``r``)."""
    if r <= 0:
        return list(poly)
    n = DILATE_SEGMENTS
    R = r / math.cos(math.pi / n)
    ring = [(R * math.cos(2 * math.pi * (i + 0.5) / n), R * math.sin(2 * math.pi * (i + 0.5) / n)) for i in range(n)]
    return convex_hull([(x + dx, y + dy) for x, y in poly for dx, dy in ring])


def bbox(poly: Poly) -> Rect:
    xs, ys = [p[0] for p in poly], [p[1] for p in poly]
    return (min(xs), min(ys), max(xs), max(ys))


def rect_poly(r: Rect) -> Poly:
    return [(r[0], r[1]), (r[2], r[1]), (r[2], r[3]), (r[0], r[3])]


def area(poly: Poly) -> float:
    s = 0.0
    for i in range(len(poly)):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % len(poly)]
        s += x1 * y2 - x2 * y1
    return abs(s) / 2.0


def overlap(a: Poly, b: Poly) -> bool:
    """Do two convex polygons overlap with positive area? Touching is not overlapping (separating-axis test)."""
    if len(a) < 3 or len(b) < 3:
        return False
    for poly in (a, b):
        n = len(poly)
        for i in range(n):
            x1, y1 = poly[i]
            x2, y2 = poly[(i + 1) % n]
            nx, ny = y2 - y1, x1 - x2
            if nx == 0 and ny == 0:
                continue
            amin = amax = a[0][0] * nx + a[0][1] * ny
            for x, y in a:
                v = x * nx + y * ny
                amin, amax = min(amin, v), max(amax, v)
            bmin = bmax = b[0][0] * nx + b[0][1] * ny
            for x, y in b:
                v = x * nx + y * ny
                bmin, bmax = min(bmin, v), max(bmax, v)
            tol = EPS * math.hypot(nx, ny)
            if amax <= bmin + tol or bmax <= amin + tol:
                return False
    return True


def difference_body(a: Poly, b: Poly) -> Poly:
    """Every translation t for which ``b + t`` overlaps ``a`` lies inside this convex polygon (a minus b, Minkowski)."""
    return convex_hull([(p[0] - q[0], p[1] - q[1]) for p in a for q in b])


def _span_on_line(poly: Poly, fixed: float, axis: int) -> tuple[float, float] | None:
    """Where the line {coordinate[axis] == fixed} crosses a convex polygon: (low, high) along the other axis."""
    other = 1 - axis
    hits: list[float] = []
    n = len(poly)
    for i in range(n):
        p, q = poly[i], poly[(i + 1) % n]
        if (p[axis] - fixed) * (q[axis] - fixed) > 0:
            continue
        if abs(q[axis] - p[axis]) < EPS:
            if abs(p[axis] - fixed) < EPS:
                hits += [p[other], q[other]]
            continue
        t = (fixed - p[axis]) / (q[axis] - p[axis])
        hits.append(p[other] + t * (q[other] - p[other]))
    return (min(hits), max(hits)) if hits else None


def point_in(poly: Poly, p: Pt) -> bool:
    """Inside or on the border (any simple polygon)."""
    x, y = p
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if min(x1, x2) - 1e-6 <= x <= max(x1, x2) + 1e-6 and min(y1, y2) - 1e-6 <= y <= max(y1, y2) + 1e-6:
            if abs((x2 - x1) * (y - y1) - (y2 - y1) * (x - x1)) <= 1e-6 * max(1.0, abs(x2 - x1) + abs(y2 - y1)):
                return True
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


# ---------------------------------------------------------------------------------------------- the usable bed
@dataclass
class KeepOut:
    poly: Poly
    what: str                    # plain English, shown on the plate preview: "the priming line"
    clearance: float | None = None   # how far a copy must stay from it; None = the copies' own half-gap (2 mm at least)

    def to_dict(self) -> dict[str, Any]:
        return {"what": self.what, "polygon": [[round(x, 2), round(y, 2)] for x, y in self.poly]}


@dataclass
class UsableBed:
    poly: Poly
    keep_out: list[KeepOut] = field(default_factory=list)
    name: str = "your printer"
    notes: list[str] = field(default_factory=list)      # what was considered and found not to apply, in words
    printable: Poly | None = None     # the profile's ``printable_area`` as written, BEFORE any per-head area shrinks ``poly``
    bambu: bool = False               # a Bambu printer, sliced by Bambu Studio (its prime tower margin differs)

    @property
    def box(self) -> Rect:
        return bbox(self.poly)

    @property
    def plate_box(self) -> Rect:
        """The whole plate as the profile states it (``printable_area``). ``box`` can be smaller: a printer whose heads reach
        different parts of the plate shrinks ``poly`` to where every head reaches. Orca lays its plates out on the whole plate."""
        return bbox(self.printable) if self.printable else self.box

    @property
    def size(self) -> tuple[float, float]:
        x0, y0, x1, y1 = self.box
        return (round(x1 - x0, 1), round(y1 - y0, 1))

    @property
    def is_rect(self) -> bool:
        x0, y0, x1, y1 = self.box
        return abs(area(self.poly) - (x1 - x0) * (y1 - y0)) < 1e-3 * max(1.0, (x1 - x0) * (y1 - y0))

    def to_dict(self) -> dict[str, Any]:
        return {"polygon": [[round(x, 2), round(y, 2)] for x, y in self.poly], "size_mm": list(self.size),
                "kept_clear": [k.to_dict() for k in self.keep_out]}


def _truthy(v: Any) -> bool:
    if isinstance(v, list):
        v = v[0] if v else None
    return str(v or "0").strip().lower() in ("1", "true", "yes", "on")


_WORD = re.compile(r"([A-Za-z])\s*(-?(?:\d+(?:\.\d*)?|\.\d+))")     # "E.3742" is a number too (the A1 writes it)


def prime_lines(start_gcode: str, bed_box: Rect) -> list[Rect]:
    """Rectangles the printer EXTRUDES ON THE PLATE in its start G-code (a priming or calibration line), clipped to the
    bed. Reads absolute/relative moves (G90/G91) and extrusion (any positive E move under M83, or a rising E under M82).
    Lines with template braces in X or Y are skipped (the position is unknown until slicing); a commented line is not
    G-code. Extrusion off the plate (into a purge chute or a wiper) is not on the bed and is dropped by the clip."""
    x = y = None
    rel_xyz = False
    rel_e = False
    last_e = 0.0
    runs: list[list[Pt]] = []
    cur: list[Pt] = []
    for raw in (start_gcode or "").splitlines():
        line = raw.split(";", 1)[0].strip()
        if not line:
            continue
        head = line.split()[0].upper()
        if head == "G90":
            rel_xyz = False
            continue
        if head == "G91":
            rel_xyz = True
            continue
        if head == "M83":
            rel_e = True
            continue
        if head == "M82":
            rel_e = False
            continue
        if head == "G92":
            m = re.search(r"\bE\s*(-?(?:\d+(?:\.\d*)?|\.\d+))", line, re.I)
            if m:
                last_e = float(m.group(1))
            continue
        if head == "G28":
            x = y = None
            continue
        if head not in ("G0", "G1", "G00", "G01"):
            continue
        body = line[len(head):]
        if re.search(r"[XY]\s*[{\[]", body, re.I):
            x = y = None                              # a templated position: unknown from here on
            continue
        words = {k.upper(): float(v) for k, v in _WORD.findall(body)}
        nx, ny = x, y
        if "X" in words:
            nx = (x + words["X"]) if rel_xyz and x is not None else (None if rel_xyz else words["X"])
        if "Y" in words:
            ny = (y + words["Y"]) if rel_xyz and y is not None else (None if rel_xyz else words["Y"])
        extruding = False
        if "E" in words:
            if rel_e:
                extruding = words["E"] > 0
            else:
                extruding = words["E"] > last_e
                last_e = words["E"]
        moved = ("X" in words or "Y" in words)
        if extruding and moved and None not in (x, y, nx, ny):
            if not cur:
                cur.append((x, y))                    # type: ignore[arg-type]
            cur.append((nx, ny))                      # type: ignore[arg-type]
        elif cur:
            runs.append(cur)
            cur = []
        x, y = nx, ny
    if cur:
        runs.append(cur)
    out: list[Rect] = []
    bx0, by0, bx1, by1 = bed_box
    for pts in runs:
        x0, y0, x1, y1 = bbox(pts)
        r = (max(bx0, x0 - PRIME_LINE_PAD_MM), max(by0, y0 - PRIME_LINE_PAD_MM),
             min(bx1, x1 + PRIME_LINE_PAD_MM), min(by1, y1 + PRIME_LINE_PAD_MM))
        if r[0] < r[2] and r[1] < r[3]:
            out.append(r)
    return out


def tower_rect(cfg: dict[str, Any] | None, *, filaments: int | None = None, height: float | None = None) -> Rect | None:
    """Where a prime tower will stand, brim included, or None when none will be built (switched off, or one filament).

    ``filaments`` is how many the print really uses (default: every one the project lists) and ``height`` how tall it is,
    in mm: a tower's size follows both (``tower.footprint``). Without a height it is the width setting as a square."""
    if not cfg:
        return None
    if not _truthy(cfg.get("enable_prime_tower")):
        return None
    colours = cfg.get("filament_colour")
    n = filaments if filaments is not None else (len(colours) if isinstance(colours, list) else 1)
    if n < 2:
        return None
    if height is None:
        w = d = _tower.number(cfg.get("prime_tower_width"), 35.0)
        brim = _tower.number(cfg.get("prime_tower_brim_width"), 3.0)
    else:
        w, d, brim = _tower.footprint(cfg, n, height)
    x = _tower.number(cfg.get("wipe_tower_x"), _tower.DEFAULT_AT[0])
    y = _tower.number(cfg.get("wipe_tower_y"), _tower.DEFAULT_AT[1])
    return (x - brim, y - brim, x + w + brim, y + d + brim)


def tower_edge(bed: UsableBed, cfg: dict[str, Any] | None) -> float:
    """How far inside the plate the slicer for ``bed``'s printer wants a tower's footprint (brim included), mm.

    OrcaSlicer 2.5.1: ``WIPE_TOWER_MARGIN`` = 1 mm beyond the brim. Bambu Studio: ``WIPE_TOWER_MARGIN`` = 15 mm to the
    tower's body, brim not counted, and it pushes a tower nearer the edge than that inwards, onto whatever is there."""
    if not bed.bambu:
        return 1.0
    v = (cfg or {}).get("prime_tower_brim_width")
    try:
        brim = float(v[0] if isinstance(v, list) and v else v)
    except (TypeError, ValueError):
        brim = 3.0
    return max(0.0, 15.0 - max(0.0, brim))


def tower_spots(bed: UsableBed, own: Rect, margin: float, edge: float = 1.0) -> list[Rect]:
    """Where a tower of ``own``'s size may stand on ``bed``: the file's own spot first, then the four corners. A spot
    nearer the plate's edge than the slicer allows (``edge``), off the bed, or on one of the printer's own keep-out areas,
    is left out. ``own`` need not be square."""
    w, d = own[2] - own[0], own[3] - own[1]
    x0, y0, x1, y1 = bed.box
    inset = max(margin, edge)
    lx, ly, hx, hy = x0 + inset, y0 + inset, x1 - inset - w, y1 - inset - d
    inside = (x0 + edge - 1e-6 <= own[0] and y0 + edge - 1e-6 <= own[1]
              and own[2] <= x1 - edge + 1e-6 and own[3] <= y1 - edge + 1e-6)
    spots = [own] if inside else []
    if hx >= lx and hy >= ly:
        spots += [(x, y, x + w, y + d) for x, y in ((hx, hy), (lx, hy), (hx, ly), (lx, ly))]
    keep = [dilate(convex_hull(k.poly), KEEP_OUT_CLEARANCE_MM if k.clearance is None else k.clearance)
            for k in bed.keep_out]
    return [r for r in spots
            if all(point_in(bed.poly, p) for p in rect_poly(r)) and not any(overlap(rect_poly(r), k) for k in keep)]


def with_tower(bed: UsableBed, tower: Rect) -> UsableBed:
    return UsableBed(bed.poly, [*bed.keep_out, KeepOut(rect_poly(tower), "the prime tower")], bed.name,
                     list(bed.notes), printable=bed.printable, bambu=bed.bambu)


def pack_beside_tower(footprint: Poly, bed: UsableBed, tower: Rect | None, *, gap: float, margin: float,
                      limit: int = 400, edge: float = 1.0) -> tuple[list[Placement], UsableBed, Rect | None]:
    """``pack`` for a print that builds a prime tower. A tower can be MOVED, so the file's own position is only the first
    place tried: a part is never refused because of a tower that could stand elsewhere on this bed (a 240 mm shield
    "fitted 0" on a 330 x 320 mm bed because of the tower spot of the 256 mm printer it was saved on).

    -> (placements, the bed with the tower where it ended up, that tower's rectangle). The most that fit is found whatever
    number was asked for, so "how many fit" and a request for a few copies report the same maximum. No placements and a tower means there is no spot for both. ``tower`` None: plain ``pack``."""
    if tower is None:
        return pack(footprint, bed, gap=gap, margin=margin, limit=limit), bed, None
    free = len(pack(footprint, bed, gap=gap, margin=margin, limit=limit))      # no tower: the most there can be
    best: list[Placement] = []
    spot = tower
    if free:
        for r in tower_spots(bed, tower, margin, edge):
            got = pack(footprint, with_tower(bed, r), gap=gap, margin=margin, limit=limit)
            if len(got) > len(best):
                best, spot = got, r
            if len(best) >= free:
                break
    return best, with_tower(bed, spot), spot


def usable_bed(machine: dict[str, Any], *, cfg: dict[str, Any] | None = None, name: str = "your printer") -> UsableBed | None:
    """The part of the plate copies may go on, from the printer's own slicer profile (``machine``) and the project's own
    settings (``cfg``, for the prime tower and wrap detection). None when the profile has no plate."""
    poly = parse_polygon(machine.get("printable_area"))
    if len(poly) < 3:
        return None
    printable = list(poly)
    # A multi-head printer whose profile limits what each head can reach: copies must sit where EVERY head reaches.
    per_head = machine.get("extruder_printable_area")
    if isinstance(per_head, list) and per_head:
        for spec in per_head:
            area_pts = parse_polygon(spec if isinstance(spec, list) else str(spec).split(","))
            if len(area_pts) >= 3:
                hx0, hy0, hx1, hy1 = bbox(area_pts)
                x0, y0, x1, y1 = bbox(poly)
                poly = rect_poly((max(x0, hx0), max(y0, hy0), min(x1, hx1), min(y1, hy1)))
    model = machine.get("printer_model")
    model = model[0] if isinstance(model, list) and model else model
    bed = UsableBed(poly, [], name, printable=printable, bambu=str(model or "").startswith("Bambu Lab"))
    ex = parse_polygon(machine.get("bed_exclude_area"))
    if len(ex) >= 3:
        bed.keep_out.append(KeepOut(convex_hull(ex), "the part of the bed the printer cannot use"))
    wrap = parse_polygon(machine.get("head_wrap_detect_zone"))
    if len(wrap) >= 3:
        if _truthy(machine.get("enable_wrapping_detection")) or _truthy((cfg or {}).get("enable_wrapping_detection")):
            bed.keep_out.append(KeepOut(convex_hull(wrap), "the corner the printer uses to check its nozzle"))
        else:
            bed.notes.append("The nozzle-wrap check corner is not kept clear because wrap detection is off.")
    for r in prime_lines(str(machine.get("machine_start_gcode") or ""), bed.box):
        # A priming line is one extrusion wide, drawn once before anything else: a copy only has to miss it.
        bed.keep_out.append(KeepOut(rect_poly(r), "the priming line the printer draws before every print",
                                    PRIME_LINE_CLEARANCE_MM))
    t = tower_rect(cfg)
    if t is not None:
        bed.keep_out.append(KeepOut(rect_poly(t), "the prime tower"))
    return bed


# ---------------------------------------------------------------------------------------------- packing
@dataclass
class Placement:
    angle: float                 # degrees, anticlockwise seen from above, about the set's centre
    x: float                     # where the set's centre goes on the bed
    y: float
    poly: Poly                   # the footprint as placed (for drawing and for checks)

    def to_dict(self) -> dict[str, Any]:
        return {"angle": round(self.angle, 2), "x": round(self.x, 3), "y": round(self.y, 3),
                "polygon": [[round(px, 2), round(py, 2)] for px, py in self.poly]}


@dataclass
class _Member:
    angle: float
    off: Pt                      # offset of this member's centre from the lattice point
    poly: Poly                   # footprint at the origin, rotated, offset
    grown: Poly                  # grown by half the gap: two members are far enough apart when these do not overlap
    edge: Poly                   # grown by the edge margin: must be inside the bed
    clear: Poly                  # what must not overlap a (grown) keep-out area: the footprint itself


@dataclass
class _Lattice:
    members: list[_Member]
    ax: float                    # pitch along a row
    s: float                     # how far each row is slid sideways
    vy: float                    # distance between rows
    kind: str

    @property
    def density(self) -> float:
        return self.ax * self.vy / max(1, len(self.members))


class _Ctx:
    def __init__(self, bed: UsableBed, gap: float, margin: float):
        self.bed, self.gap, self.margin = bed, gap, margin
        self.clearance = max(KEEP_OUT_CLEARANCE_MM, gap / 2.0)
        self.box = bed.box
        self.inner = (self.box[0] + margin, self.box[1] + margin, self.box[2] - margin, self.box[3] - margin)
        self.rect_bed = bed.is_rect
        # Each keep-out is grown by its own clearance once, so a copy only has to not overlap it.
        self.keep = []
        for k in bed.keep_out:
            g = dilate(convex_hull(k.poly), self.clearance if k.clearance is None else k.clearance)
            self.keep.append((g, bbox(g)))

    def member(self, base: Poly, angle: float, off: Pt) -> _Member:
        p = translate(rotate(base, angle), *off)
        def grow(r: float) -> Poly:
            return circumscribe(dilate(p, r))
        return _Member(angle, off, p, grow(self.gap / 2.0), grow(self.margin), list(p))

    def ok_at(self, m: _Member, x: float, y: float) -> bool:
        """Is this member, moved to (x, y), on the bed and clear of every keep-out area?"""
        ex0, ey0, ex1, ey1 = bbox(m.poly)
        if self.rect_bed:
            b = self.inner
            if ex0 + x < b[0] - EPS or ey0 + y < b[1] - EPS or ex1 + x > b[2] + EPS or ey1 + y > b[3] + EPS:
                return False
        else:
            if not all(point_in(self.bed.poly, (px + x, py + y)) for px, py in m.edge):
                return False
        if self.keep:
            cx0, cy0, cx1, cy1 = bbox(m.clear)
            for kp, kb in self.keep:
                if cx1 + x <= kb[0] or kb[2] <= cx0 + x or cy1 + y <= kb[1] or kb[3] <= cy0 + y:
                    continue
                if overlap(translate(m.clear, x, y), kp):
                    return False
        return True


def _row_spacing(diffs: list[tuple[Poly, Rect]], ax: float, s: float) -> float:
    """The smallest distance between rows, when each row is slid ``s`` sideways from the one before, at which no copy
    in ANY later row overlaps a copy in the first. Row j sits at height j*vy, so every j whose row could still reach the
    first is checked; vy only grows, so this settles in a few passes."""
    lo = min(b[0] for _d, b in diffs)
    hi = max(b[2] for _d, b in diffs)
    height = max(b[3] for _d, b in diffs)
    vy = 0.0
    for _ in range(16):
        need = vy
        rows = 1 if vy <= EPS else min(64, int(math.ceil(height / vy)) + 1)
        for j in range(1, rows + 1):
            for k in range(int(math.floor((lo - j * s) / ax)) - 1, int(math.ceil((hi - j * s) / ax)) + 2):
                c = j * s + k * ax
                for d, b in diffs:
                    if c < b[0] or c > b[2]:
                        continue
                    span = _span_on_line(d, c, 0)
                    if span and span[1] > j * need:
                        need = span[1] / j
        if need <= vy + EPS:
            return vy
        vy = need
    return vy


def _lattice_for(members: list[_Member], kind: str, offsets: int = OFFSET_SAMPLES) -> list[_Lattice]:
    """The densest row-and-offset lattices this unit tiles in, best first (a handful of row offsets)."""
    diffs = []
    for a in members:
        for b in members:
            d = difference_body(a.grown, b.grown)
            diffs.append((d, bbox(d)))
    # Pitch along a row: the smallest step after which no two members of neighbouring units overlap.
    ax = 0.0
    for d, _b in diffs:
        span = _span_on_line(d, 0.0, 1)
        if span:
            ax = max(ax, span[1])
    ax = max(ax, 1e-3)
    out: list[_Lattice] = []
    for s in sorted({round(ax * i / offsets, 6) for i in range(offsets)} | {round(ax / 2, 6)}):
        vy = _row_spacing(diffs, ax, s)
        if vy > EPS:
            out.append(_Lattice(members, ax, s, vy, kind))
    out.sort(key=lambda L: L.density)
    return out[:3]


def _lay(L: _Lattice, ctx: _Ctx) -> list[tuple[_Member, float, float]]:
    """Lay a lattice on the bed at the phase that holds the most; -> (member, x, y) for every copy that fits."""
    x0, y0, x1, y1 = ctx.box
    ext = max(max(abs(v) for p in m.edge for v in p) for m in L.members) + L.ax + abs(L.s) + L.vy
    best: list[tuple[_Member, float, float]] = []
    phases = [(px * L.ax / PHASES, py * L.vy / PHASES) for px in range(PHASES) for py in range(PHASES)]
    # Phases that put the first column/row flush against the low edges, so a grid that only just fits is found.
    for m in L.members[:1]:
        bx0, by0, _bx1, _by1 = bbox(m.poly)
        phases.append((ctx.inner[0] - bx0 - x0, ctx.inner[1] - by0 - y0))
    for ox, oy in phases:
        got: list[tuple[_Member, float, float]] = []
        j0 = int(math.floor((y0 - ext - (y0 + oy)) / L.vy)) - 1
        j1 = int(math.ceil((y1 + ext - (y0 + oy)) / L.vy)) + 1
        for j in range(j0, j1 + 1):
            ry = y0 + oy + j * L.vy
            rx = x0 + ox + j * L.s
            i0 = int(math.floor((x0 - ext - rx) / L.ax)) - 1
            i1 = int(math.ceil((x1 + ext - rx) / L.ax)) + 1
            for i in range(i0, i1 + 1):
                px = rx + i * L.ax
                for m in L.members:
                    if ctx.ok_at(m, px, ry):
                        got.append((m, px, ry))
        if len(got) > len(best):
            best = got
    return best


def _fill_gaps(placed: list[tuple[_Member, float, float]], shapes: list[_Member], ctx: _Ctx,
               limit: int) -> list[tuple[_Member, float, float]]:
    """Add copies wherever one more still fits, front-left first, trying each shape in turn."""
    if not shapes:
        return placed
    out = list(placed)
    radii = {id(m): _radii(m) for m in {id(s): s for s in [*shapes, *(p[0] for p in placed)]}.values()}
    gbox = {k: bbox(m.grown) for k, m in {id(s): s for s in [*shapes, *(p[0] for p in placed)]}.items()}
    cell = 2.0 * max(r[1] for r in radii.values()) + EPS
    grid: dict[tuple[int, int], list[tuple[float, float, float, float, Poly]]] = {}

    def add(m: _Member, x: float, y: float) -> None:
        cx, cy = x + m.off[0], y + m.off[1]
        rin, rout = radii[id(m)]
        b = gbox[id(m)]
        grid.setdefault((int(cx // cell), int(cy // cell)), []).append(
            (cx, cy, rin, rout, translate(m.grown, x, y), (b[0] + x, b[1] + y, b[2] + x, b[3] + y)))

    def clashes(m: _Member, x: float, y: float) -> bool:
        cx, cy = x + m.off[0], y + m.off[1]
        rin, rout = radii[id(m)]
        gx, gy = int(cx // cell), int(cy // cell)
        g = None
        b = gbox[id(m)]
        bx0, by0, bx1, by1 = b[0] + x, b[1] + y, b[2] + x, b[3] + y
        for i in (gx - 1, gx, gx + 1):
            for j in (gy - 1, gy, gy + 1):
                for ox, oy, orin, orout, op, ob in grid.get((i, j), ()):
                    if bx1 <= ob[0] or ob[2] <= bx0 or by1 <= ob[1] or ob[3] <= by0:
                        continue                      # their boxes do not even meet
                    d = math.hypot(cx - ox, cy - oy)
                    if d >= rout + orout:
                        continue                      # too far apart to touch
                    if d < rin + orin - EPS:
                        return True                   # too close not to
                    if _in_convex(op, (cx, cy)):
                        return True                   # its centre is inside the other: they overlap
                    g = g or translate(m.grown, x, y)
                    if _in_convex(g, (ox, oy)):
                        return True
                    exact[0] -= 1
                    if overlap(g, op):
                        return True
        return False

    exact = [FILL_EXACT_BUDGET]
    for m, x, y in out:
        add(m, x, y)
    x0, y0, x1, y1 = ctx.inner
    smallest = min(min(bbox(m.poly)[2] - bbox(m.poly)[0], bbox(m.poly)[3] - bbox(m.poly)[1]) for m in shapes)
    step = max(1.0, smallest / 6.0)
    nx = int((x1 - x0) / step) + 1
    ny = int((y1 - y0) / step) + 1
    budget = FILL_BUDGET
    lows = {id(m): bbox(m.poly)[:2] for m in shapes}
    for jy in range(ny):
        for ix in range(nx):
            if len(out) >= limit or budget <= 0 or exact[0] <= 0:
                return out                          # the fill is a bonus: it stops when its share of time is spent
            for m in shapes:
                budget -= 1
                gx0, gy0 = lows[id(m)]
                x = x0 - gx0 + ix * step
                y = y0 - gy0 + jy * step
                if clashes(m, x, y) or not ctx.ok_at(m, x, y):
                    continue
                out.append((m, x, y))
                add(m, x, y)
                break
    return out


def _in_convex(poly: Poly, p: Pt) -> bool:
    """Strictly inside a counter-clockwise convex polygon."""
    x, y = p
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (x2 - x1) * (y - y1) - (y2 - y1) * (x - x1) <= EPS:
            return False
    return n >= 3


def _radii(m: _Member) -> tuple[float, float]:
    """(inner, outer) radius of a member's grown outline about its centre: closer than the sum of two inners they must
    overlap, further than the sum of two outers they cannot."""
    cx, cy = m.off
    g = m.grown
    rout = max(math.hypot(x - cx, y - cy) for x, y in g)
    rin = float("inf")
    for i in range(len(g)):
        (x1, y1), (x2, y2) = g[i], g[(i + 1) % len(g)]
        ln = math.hypot(x2 - x1, y2 - y1)
        if ln > 0:
            rin = min(rin, abs((x2 - x1) * (y1 - cy) - (x1 - cx) * (y2 - y1)) / ln)
    return (0.0 if rin == float("inf") else rin, rout)


def _centred(placed: list[tuple[_Member, float, float]], ctx: _Ctx) -> list[tuple[_Member, float, float]]:
    """The same layout slid so it sits in the middle of the bed, when that keeps every copy on the bed and clear of
    every keep-out area (else as far towards the middle as it can go on one axis, else where it was). A plate packed
    against one edge prints fine, but the middle is where the bed is flattest and where a person expects it."""
    if not placed:
        return placed
    boxes = [bbox(translate(m.poly, x, y)) for m, x, y in placed]
    lx0, ly0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
    lx1, ly1 = max(b[2] for b in boxes), max(b[3] for b in boxes)
    ix0, iy0, ix1, iy1 = ctx.inner
    dx = (ix0 + ix1) / 2.0 - (lx0 + lx1) / 2.0
    dy = (iy0 + iy1) / 2.0 - (ly0 + ly1) / 2.0
    for sx, sy in ((dx, dy), (dx, 0.0), (0.0, dy)):
        if abs(sx) < EPS and abs(sy) < EPS:
            continue
        moved = [(m, x + sx, y + sy) for m, x, y in placed]
        if all(ctx.ok_at(m, x, y) for m, x, y in moved):
            return moved
    return placed


def _symmetric(p: Poly) -> bool:
    """Is a centred convex polygon the same turned half-way round (a rectangle, a circle, a hexagon)?"""
    q = rotate(p, 180)
    return abs(area(p) - area(q)) < EPS and all(
        min(math.hypot(a[0] - b[0], a[1] - b[1]) for b in q) < 0.05 * math.sqrt(max(area(p), EPS)) for a in p)


def pack(footprint: Poly, bed: UsableBed, *, gap: float, margin: float, limit: int = 400) -> list[Placement]:
    """As many copies of ``footprint`` (a convex outline CENTRED ON THE ORIGIN, the set's centre) as fit on ``bed``,
    at most ``limit``. -> placements in plate order: front row first, left to right."""
    base = circumscribe(convex_hull(footprint))
    if len(base) < 3:
        x0, y0, x1, y1 = bbox(footprint) if footprint else (0, 0, 0, 0)
        base = rect_poly((x0 - 0.05, y0 - 0.05, x1 + 0.05, y1 + 0.05))
    ctx = _Ctx(bed, gap, margin)
    lattices: list[_Lattice] = []
    grids: list[_Lattice] = []
    for deg in range(0, 180, ANGLE_STEP_DEG):
        m = ctx.member(base, float(deg), (0.0, 0.0))
        found = _lattice_for([m], "rows")
        lattices += found
        if deg in (0, 90):
            # The plain grid (no sideways slide) at the two square angles: always tried, so this never loses to the
            # rectangle count it replaces.
            gx0, gy0, gx1, gy1 = bbox(m.grown)
            grids.append(_Lattice([m], gx1 - gx0, 0.0, gy1 - gy0, "grid"))
    if not _symmetric(base):
        for deg in range(0, 360, PAIR_ANGLE_STEP_DEG):
            a = ctx.member(base, float(deg), (0.0, 0.0))
            b0 = ctx.member(base, float(deg + 180), (0.0, 0.0))
            d = difference_body(a.grown, b0.grown)
            dy0, dy1 = bbox(d)[1], bbox(d)[3]
            for t in range(1, PAIR_SLIDES + 1):
                dy = dy0 + (dy1 - dy0) * t / (PAIR_SLIDES + 1)
                span = _span_on_line(d, dy, 1)
                if not span:
                    continue
                b = ctx.member(base, float(deg + 180), (span[1], dy))
                lattices += _lattice_for([a, b], "pairs", offsets=PAIR_OFFSET_SAMPLES)
    lattices.sort(key=lambda L: L.density)
    chosen = grids + lattices[:LATTICES_TRIED]
    best: list[tuple[_Member, float, float]] = []
    best_kind = ""
    for L in chosen:
        got = _lay(L, ctx)
        if len(got) > len(best):
            best, best_kind = got, L.kind
        if len(best) >= limit:
            break                                   # more than the cap fit: the rest of the search cannot add anything
    if best:
        angle = best[0][0].angle
        shapes = [ctx.member(base, angle, (0.0, 0.0)), ctx.member(base, (angle + 90) % 360, (0.0, 0.0))]
        if best_kind == "pairs":
            shapes.append(ctx.member(base, (angle + 180) % 360, (0.0, 0.0)))
        best = _fill_gaps(best, shapes, ctx, limit)
    else:
        # Nothing tiles: try one copy at any angle, anywhere (a big part that only fits turned diagonally).
        for deg in range(0, 180, ANGLE_STEP_DEG):
            got = _fill_gaps([], [ctx.member(base, float(deg), (0.0, 0.0))], ctx, 1)
            if got:
                best = got
                break
    best = _centred(best, ctx)
    out = [Placement(m.angle % 360, x + m.off[0], y + m.off[1], translate(m.poly, x, y)) for m, x, y in best]
    out.sort(key=lambda p: (round(p.y, 1), p.x))
    return nearest_middle(out, limit) if len(out) > limit else out


def nearest_middle(places: list[Placement], n: int) -> list[Placement]:
    """The ``n`` placements closest to the middle of them all, in plate order (front row first)."""
    if n >= len(places):
        return sorted(places, key=lambda p: (round(p.y, 1), p.x))
    cx = sum(p.x for p in places) / len(places)
    cy = sum(p.y for p in places) / len(places)
    keep = sorted(places, key=lambda p: ((p.x - cx) ** 2 + (p.y - cy) ** 2, p.y, p.x))[:n]
    return sorted(keep, key=lambda p: (round(p.y, 1), p.x))
