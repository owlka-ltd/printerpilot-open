"""How close two pieces of a model are, measured on their triangles. Pure Python, no numpy (the hub carries none).

TWO QUESTIONS, because the fault needs both answers:

* ``gap(a, b)``: the smallest distance between their surfaces, in object units, or None when it is more than ``reach``.
  Measured by sampling both surfaces finely and looking for the nearest pair, so it is an UPPER bound that is high by
  at most about ``step``. It is a measurement of contact, not a proof of it.
* ``overlaps(a, b)``: does one actually sink into the other. Two pieces that overlap are fused by the slicer on its
  own, so they are NOT the fault; the fault is pieces that touch or nearly touch and do not overlap. A surface point
  is moved a little way inward and asked whether it is then inside the other piece (a ray is counted through the other
  piece's triangles). Moving inward is what keeps two exactly coincident faces from reading as overlap.

Only the part of each piece near the other is sampled, so a 50 mm slab next to a 3 mm pixel costs a few thousand
points, not millions. Past ``MAX_SAMPLES`` the answer is "too heavy to measure", which callers report as not measured
and never as no contact.
"""
from __future__ import annotations

import math
from typing import Sequence

from .pieces import Piece, Vec

MAX_SAMPLES = 120_000
INWARD = 0.03                 # how far inside a surface point is moved before it is asked "are you in the other piece"
_RAY = (0.5773502691, 0.5773502801, 0.5773502593)    # a fixed direction that edges and faces are very unlikely to line up with


class TooHeavy(Exception):
    """The pair has more surface near each other than can be measured in a reasonable time."""


def boxes_near(a: Piece, b: Piece, reach: float) -> bool:
    return all(a.bbox[0][i] - reach <= b.bbox[1][i] and b.bbox[0][i] - reach <= a.bbox[1][i] for i in range(3))


def _region(a: Piece, b: Piece, reach: float) -> tuple[Vec, Vec]:
    lo = tuple(max(a.bbox[0][i], b.bbox[0][i]) - reach for i in range(3))
    hi = tuple(min(a.bbox[1][i], b.bbox[1][i]) + reach for i in range(3))
    # if the boxes only come within reach of each other, the overlap of the boxes is empty; widen to the gap between them
    lo = tuple(min(lo[i], hi[i]) for i in range(3))
    hi = tuple(max(lo[i], hi[i]) for i in range(3))
    return lo, hi  # type: ignore[return-value]


def _tri_in(box: tuple[Vec, Vec], v0: Vec, v1: Vec, v2: Vec) -> bool:
    lo, hi = box
    for i in range(3):
        if max(v0[i], v1[i], v2[i]) < lo[i] or min(v0[i], v1[i], v2[i]) > hi[i]:
            return False
    return True


def _samples(p: Piece, box: tuple[Vec, Vec], step: float, budget: list[int]) -> list[Vec]:
    """Points on p's surface (corners, edges and faces, spaced about ``step``) for triangles inside ``box``."""
    out: list[Vec] = []
    V = p.verts
    lo, hi = box
    for a, b, c in p.tris:
        v0, v1, v2 = V[a], V[b], V[c]
        if not _tri_in(box, v0, v1, v2):
            continue
        e = max(math.dist(v0, v1), math.dist(v1, v2), math.dist(v2, v0))
        n = max(1, math.ceil(e / step))
        budget[0] += (n + 1) * (n + 2) // 2
        if budget[0] > MAX_SAMPLES:
            raise TooHeavy()
        for i in range(n + 1):
            for j in range(n + 1 - i):
                u, v = i / n, j / n
                w = 1 - u - v
                x, y, z = (v0[0] * w + v1[0] * u + v2[0] * v, v0[1] * w + v1[1] * u + v2[1] * v,
                           v0[2] * w + v1[2] * u + v2[2] * v)
                if lo[0] <= x <= hi[0] and lo[1] <= y <= hi[1] and lo[2] <= z <= hi[2]:
                    out.append((x, y, z))             # only the part of the surface near the other piece is worth keeping
    return out


def _nearest(sa: list[Vec], sb: list[Vec], reach: float) -> float | None:
    cell = max(reach, 1e-9)
    grid: dict[tuple[int, int, int], list[Vec]] = {}
    for p in sb:
        grid.setdefault((int(p[0] // cell), int(p[1] // cell), int(p[2] // cell)), []).append(p)
    best = reach * reach * (1 + 1e-9)
    found = False
    get = grid.get
    for p in sa:
        cx, cy, cz = int(p[0] // cell), int(p[1] // cell), int(p[2] // cell)
        px, py, pz = p
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    b = get((cx + dx, cy + dy, cz + dz))
                    if b:
                        for q in b:
                            d = (px - q[0]) ** 2 + (py - q[1]) ** 2 + (pz - q[2]) ** 2
                            if d <= best:
                                best, found = d, True
    return math.sqrt(best) if found else None


def gap(a: Piece, b: Piece, reach: float, step: float) -> float | None:
    """Smallest surface-to-surface distance if it is within ``reach``, else None. Raises ``TooHeavy``.

    Two passes: a coarse sampling rules out the many pairs whose boxes are near but whose surfaces are not (the coarse
    answer can be too high by 0.71 x its step, so a pair is dropped only when it is out of reach by more than that),
    and only the survivors are measured finely."""
    if not boxes_near(a, b, reach):
        return None
    box = _region(a, b, reach)
    coarse = max(step, reach)
    budget = [0]
    ca, cb = _samples(a, box, coarse, budget), _samples(b, box, coarse, budget)
    if not ca or not cb or _nearest(ca, cb, reach + coarse * 0.72) is None:
        return None
    budget = [0]
    sa, sb = _samples(a, box, step, budget), _samples(b, box, step, budget)
    return _nearest(sa, sb, reach)


def near_zone(a: Piece, b: Piece, reach: float, step: float, band: float) -> list[Vec]:
    """Surface points of ``a`` and of ``b`` that lie within ``band`` of the closest approach of the two. These mark WHERE
    the pieces nearly touch: a long edge facing a long edge gives two rows of points, a corner meeting a corner gives
    two small clusters. Empty when they are not within ``reach``."""
    d = gap(a, b, reach, step)
    if d is None:
        return []
    limit = d + band
    box = _region(a, b, limit)
    budget = [0]
    sa, sb = _samples(a, box, step, budget), _samples(b, box, step, budget)
    cell = max(limit, 1e-9)

    def grid_of(pts: list[Vec]) -> dict[tuple[int, int, int], list[Vec]]:
        g: dict[tuple[int, int, int], list[Vec]] = {}
        for p in pts:
            g.setdefault((int(p[0] // cell), int(p[1] // cell), int(p[2] // cell)), []).append(p)
        return g

    def near(pts: list[Vec], other: dict[tuple[int, int, int], list[Vec]]) -> list[Vec]:
        out: list[Vec] = []
        for p in pts:
            cx, cy, cz = int(p[0] // cell), int(p[1] // cell), int(p[2] // cell)
            hit = False
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for dz in (-1, 0, 1):
                        for q in other.get((cx + dx, cy + dy, cz + dz), ()):
                            if (p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2 + (p[2] - q[2]) ** 2 <= limit * limit:
                                hit = True
                                break
                        if hit:
                            break
                    if hit:
                        break
                if hit:
                    break
            if hit:
                out.append(p)
        return out

    return near(sa, grid_of(sb)) + near(sb, grid_of(sa))


def _inside(pt: Vec, tris: Sequence[tuple[Vec, Vec, Vec]]) -> bool:
    """Ray parity: an odd number of crossings along ``_RAY`` means the point is inside a closed surface."""
    ox, oy, oz = pt
    dx, dy, dz = _RAY
    hits = 0
    for v0, v1, v2 in tris:
        e1 = (v1[0] - v0[0], v1[1] - v0[1], v1[2] - v0[2])
        e2 = (v2[0] - v0[0], v2[1] - v0[1], v2[2] - v0[2])
        px, py, pz = dy * e2[2] - dz * e2[1], dz * e2[0] - dx * e2[2], dx * e2[1] - dy * e2[0]
        det = e1[0] * px + e1[1] * py + e1[2] * pz
        if abs(det) < 1e-12:
            continue
        inv = 1.0 / det
        tx, ty, tz = ox - v0[0], oy - v0[1], oz - v0[2]
        u = (tx * px + ty * py + tz * pz) * inv
        if u < 0.0 or u > 1.0:
            continue
        qx, qy, qz = ty * e1[2] - tz * e1[1], tz * e1[0] - tx * e1[2], tx * e1[1] - ty * e1[0]
        v = (dx * qx + dy * qy + dz * qz) * inv
        if v < 0.0 or u + v > 1.0:
            continue
        if (e2[0] * qx + e2[1] * qy + e2[2] * qz) * inv > 1e-9:
            hits += 1
    return hits % 2 == 1


def _signed_volume(p: Piece) -> float:
    s = 0.0
    V = p.verts
    for a, b, c in p.tris:
        x0, y0, z0 = V[a]
        x1, y1, z1 = V[b]
        x2, y2, z2 = V[c]
        s += x0 * (y1 * z2 - y2 * z1) - y0 * (x1 * z2 - x2 * z1) + z0 * (x1 * y2 - x2 * y1)
    return s / 6.0


def _probes(p: Piece, box: tuple[Vec, Vec], inward: float, limit: int = 120) -> list[Vec]:
    """Points just inside p's surface (one per triangle inside ``box``, thinned to ``limit``)."""
    sign = 1.0 if _signed_volume(p) >= 0 else -1.0       # which way the winding points: outward when the volume is positive
    V = p.verts
    cand = [t for t in p.tris if _tri_in(box, V[t[0]], V[t[1]], V[t[2]])]
    if len(cand) > limit:
        stride = len(cand) / limit
        cand = [cand[int(i * stride)] for i in range(limit)]
    out: list[Vec] = []
    for a, b, c in cand:
        v0, v1, v2 = V[a], V[b], V[c]
        n = ((v1[1] - v0[1]) * (v2[2] - v0[2]) - (v1[2] - v0[2]) * (v2[1] - v0[1]),
             (v1[2] - v0[2]) * (v2[0] - v0[0]) - (v1[0] - v0[0]) * (v2[2] - v0[2]),
             (v1[0] - v0[0]) * (v2[1] - v0[1]) - (v1[1] - v0[1]) * (v2[0] - v0[0]))
        ln = math.sqrt(n[0] ** 2 + n[1] ** 2 + n[2] ** 2)
        if ln < 1e-12:
            continue
        k = -sign * inward / ln
        out.append(((v0[0] + v1[0] + v2[0]) / 3 + n[0] * k, (v0[1] + v1[1] + v2[1]) / 3 + n[1] * k,
                    (v0[2] + v1[2] + v2[2]) / 3 + n[2] * k))
    return out


def overlaps(a: Piece, b: Piece, inward: float = INWARD) -> bool:
    """True when a point just inside one piece (``inward`` object units in) is inside the other: they interpenetrate."""
    box = (tuple(max(a.bbox[0][i], b.bbox[0][i]) for i in range(3)),
           tuple(min(a.bbox[1][i], b.bbox[1][i]) for i in range(3)))
    if any(box[0][i] > box[1][i] for i in range(3)):
        return False
    for x, y in ((a, b), (b, a)):
        tris = [(y.verts[t[0]], y.verts[t[1]], y.verts[t[2]]) for t in y.tris]
        for pt in _probes(x, box, inward):
            if all(y.bbox[0][i] <= pt[i] <= y.bbox[1][i] for i in range(3)) and _inside(pt, tris):
                return True
    return False
