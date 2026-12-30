"""Should the slicer be allowed to rearrange this plate?

The engine used to send ``--arrange 1`` on every slice. Measured on OrcaSlicer 2.4.2: four cubes deliberately placed at
the four corners of a U1 bed (centres 50,50 / 220,50 / 50,220 / 220,220) came out as a cluster in the middle
(146.5,147 / 146.5,125 / 124.5,147 / 124.5,125), on a layout that was already valid. A plate somebody arranged on
purpose is a decision, and the slicer does not get to overrule it.

THE RULE. Arrange only when there is no position to respect:

* an STL, or anything with no readable build placement: it sits at the origin, which fails off the bed, so arrange;
* a 3MF whose objects are inside the bed and do not overlap one another: KEEP the layout (``--arrange 0``);
* a 3MF with an object off the bed, or two objects that overlap: arrange, and SAY SO, because the customer's own
  positions were not usable and something moved;
* a 3MF with more than one build plate: do not arrange. Measured: ``--arrange 1`` on a two-plate file folds both
  plates into ONE plate, so ``plate_count`` is 1 and the engine's multi-plate refusal can never fire. Kept as authored,
  Orca writes ``plate_1.gcode`` and ``plate_2.gcode`` and the refusal does what its comment says.

WHAT THIS DOES NOT CHECK, honestly: the prime tower (its depth depends on the slice) and printer exclusion zones. The
engine covers that by trying the kept layout first and, if Orca fails or reports a path conflict, slicing again with
arrange on and telling the customer it did (see ``AdaptEngine.adapt``).

THREAT MODEL: accidents. A 3MF with a lying build transform is not defended against.
"""
from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .source import Pt, _hull, _parse_models

EPS_MM = 0.05          # touching, or off the bed edge by less than this, is not a violation
MAX_HULL_POINTS = 4000


@dataclass
class LayoutVerdict:
    arrange: bool                       # what to send to the slicer
    action: str                         # "kept" | "arranged"
    why: str                            # one plain sentence, shown to the customer
    reason: str                         # machine-readable: kept_placed | multi_plate | no_layout | off_bed | overlap | unreadable
    objects: int = 0
    announce: bool = False              # True when the customer's OWN positions were overruled: tell them loudly
    detail: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"action": self.action, "reason": self.reason, "why": self.why, "objects": self.objects}


def _apply_full(m: list[float] | None, p: tuple[float, float, float]) -> tuple[float, float, float]:
    """3MF row-vector convention WITH translation: x' = x*m0 + y*m3 + z*m6 + m9."""
    if m is None:
        return p
    x, y, z = p
    return (x * m[0] + y * m[3] + z * m[6] + m[9], x * m[1] + y * m[4] + z * m[7] + m[10],
            x * m[2] + y * m[5] + z * m[8] + m[11])


def _points(objs: dict, fname: str, oid: str, depth: int = 0) -> list[tuple[float, float, float]] | None:
    if depth > 8:
        return None
    o = objs.get((fname, oid))
    if o is None:
        return None
    if o[0] == "mesh":
        return list(o[1])
    out: list[tuple[float, float, float]] = []
    for cf, cid, cm in o[1]:
        sub = _points(objs, cf, cid, depth + 1)
        if sub is None:
            return None
        out += [_apply_full(cm, q) for q in sub]
    return out


def object_footprints(path: Path) -> tuple[list[list[Pt]], int] | None:
    """-> (convex XY footprint of each build item AS PLACED, plate count), or None when it cannot be read.

    Kept per file version, and worked out outside the hub's process for a big file (``measured``): 16 s on a 41 MB
    3MF, and the fits count asks for it every time a file is opened."""
    from .. import measured
    return measured.get("footprints", path)


def measure_footprints(path: Path) -> tuple[list[list[Pt]], int] | None:
    """``object_footprints`` worked out from the file itself, every time. Use ``object_footprints``."""
    try:
        with zipfile.ZipFile(path) as z:
            parsed = _parse_models(z)
            plates = 1
            if "Metadata/model_settings.config" in z.namelist():
                txt = z.read("Metadata/model_settings.config").decode("utf-8", "replace")
                plates = max(1, len(re.findall(r"<plate\b", txt)))
    except (OSError, zipfile.BadZipFile, RuntimeError):
        return None
    if parsed is None:
        return None
    objs, items = parsed
    if not items:
        return None
    hulls: list[list[Pt]] = []
    for fname, oid, m in items:
        pts = _points(objs, fname, oid)
        if not pts:
            return None                  # an item we cannot measure means we cannot vouch for the layout
        # EVERY vertex, not a sample: the hull of every 40th vertex of a 977,000-triangle dragon was 3.5% smaller in area than the
        # real one, so copies packed "18 mm apart" were really 15.5 mm apart (the user saw two touching). Rounding to 0.01 mm and
        # de-duplicating keeps the hull exact and the sort small.
        flat = {(round(q[0], 2), round(q[1], 2)) for q in (_apply_full(m, q) for q in pts)}
        hulls.append(_hull(list(flat)))
    return hulls, plates


# ---------------------------------------------------------------------------------------------- geometry
def _inside(poly: list[Pt], p: Pt) -> bool:
    """Inside or within EPS_MM of the border."""
    x, y = p
    n = len(poly)
    inside = False
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        dx, dy = x2 - x1, y2 - y1
        L2 = dx * dx + dy * dy
        t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((x - x1) * dx + (y - y1) * dy) / L2))
        if ((x - (x1 + t * dx)) ** 2 + (y - (y1 + t * dy)) ** 2) ** 0.5 <= EPS_MM:
            return True
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def _overlap(a: list[Pt], b: list[Pt]) -> bool:
    """Do two convex footprints overlap by more than EPS_MM? (separating-axis test)"""
    if len(a) < 3 or len(b) < 3:
        return False
    for poly in (a, b):
        for i in range(len(poly)):
            x1, y1 = poly[i]
            x2, y2 = poly[(i + 1) % len(poly)]
            nx, ny = y2 - y1, x1 - x2
            ln = (nx * nx + ny * ny) ** 0.5
            if ln == 0:
                continue
            nx, ny = nx / ln, ny / ln
            pa = [x * nx + y * ny for x, y in a]
            pb = [x * nx + y * ny for x, y in b]
            if min(pa) >= max(pb) - EPS_MM or min(pb) >= max(pa) - EPS_MM:
                return False             # a separating axis with a gap (or a mere touch): no overlap
    return True


def judge(path: str | Path, bed_poly: list[Pt]) -> LayoutVerdict:
    """Decide whether to let the slicer arrange. Never raises."""
    p = Path(path)
    if p.suffix.lower() != ".3mf":
        return LayoutVerdict(True, "arranged", "This file is just a shape with no placement, so I placed it on the plate.",
                             "no_layout", 1)
    got = object_footprints(p)
    if got is None:
        return LayoutVerdict(True, "arranged", "I could not read where the objects sit in this file, so I placed them "
                             "on the plate myself.", "unreadable")
    hulls, plates = got
    n = len(hulls)
    if plates > 1:
        return LayoutVerdict(False, "kept", f"This file has {plates} build plates; I left every object where the file "
                             "puts it.", "multi_plate", n, detail={"plates": plates})
    if not bed_poly:
        return LayoutVerdict(True, "arranged", "I do not know the shape of this printer's bed, so I placed the "
                             "objects on the plate myself.", "unreadable", n)
    off = [i for i, h in enumerate(hulls) if not all(_inside(bed_poly, q) for q in h)]
    if off:
        return LayoutVerdict(True, "arranged", _plural(len(off), "object sits", "objects sit") +
                             " outside the bed where the file puts it, so I rearranged the plate.", "off_bed", n,
                             announce=True, detail={"objects_off_bed": off})
    for i in range(n):
        for j in range(i + 1, n):
            if _overlap(hulls[i], hulls[j]):
                return LayoutVerdict(True, "arranged", "Two objects overlap where the file puts them, so I "
                                     "rearranged the plate.", "overlap", n, announce=True,
                                     detail={"overlapping": [i, j]})
    return LayoutVerdict(False, "kept", f"I kept your layout: {_plural(n, 'object is', 'objects are')} already on the "
                         "bed without overlapping.", "kept_placed", n)


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"
