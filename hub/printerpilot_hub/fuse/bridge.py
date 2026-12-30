"""A small solid that joins two pieces which stand a hair apart.

WHY A BRIDGE AND NOT A FATTER PIECE. The first attempt grew every piece outwards until its neighbours overlapped. It
worked, and it cost: the widest gap on a piece decided how much the WHOLE piece grew, so a pixel with one corner
touching another grew a fifth wider on every side to join at that corner. A bridge fills only the place where two
pieces nearly meet and leaves every free edge exactly where the designer put it.

WHAT IT IS. The outline of the "near zone" (``contact.near_zone``) as seen from above, widened by a margin, stood up
over the height the two pieces share. The margin is what makes the joint strong:

* two long edges facing each other: a hair, just enough that the bridge sinks into both pieces so the union never has
  to join two faces that merely coincide;
* a corner meeting a corner (diamonds touching tip to tip): ``NECK_MM`` across. A slicer lays down no plastic where two
  tips overlap by a sliver, so a join narrower than a line of plastic leaves the two pieces as separate islands even
  though the solid is one piece. Measured on the paddle: a hair of overlap left 27 islands; enough for a full line of
  plastic left 16, which is one per fused piece and the least possible.

The top and bottom stop ``SHRINK_MM`` short of the pieces' own top and bottom, so no face of the bridge coincides with
a face of a piece (the fragile case for a union).
"""
from __future__ import annotations

import math

from .pieces import Vec

HAIR_MM = 0.03
NECK_MM = 0.9
POINT_MM = 1.0              # a near zone no wider than this is a corner meeting, not an edge facing an edge
SHRINK_MM = 0.01
_ANGLES = 8
MIN_EDGE_MM = 0.06           # shorter edges than this are merged: the kernel does not make sound solids from slivers
MIN_TURN = 0.02              # a corner that turns by less than this (radians) is straightened out


def _hull(pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    p = sorted(set(pts))
    if len(p) <= 2:
        return p

    def cross(o, a, b) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lo: list[tuple[float, float]] = []
    for q in p:
        while len(lo) >= 2 and cross(lo[-2], lo[-1], q) <= 0:
            lo.pop()
        lo.append(q)
    up: list[tuple[float, float]] = []
    for q in reversed(p):
        while len(up) >= 2 and cross(up[-2], up[-1], q) <= 0:
            up.pop()
        up.append(q)
    return lo[:-1] + up[:-1]


def _tidy(poly: list[tuple[float, float]], min_edge: float) -> list[tuple[float, float]]:
    """Drop corners that make slivers: a vertex too close to the previous kept one, or one that barely turns."""
    if len(poly) < 4:
        return poly
    out: list[tuple[float, float]] = []
    for p in poly:
        if not out or math.dist(out[-1], p) >= min_edge:
            out.append(p)
    while len(out) > 3 and math.dist(out[-1], out[0]) < min_edge:
        out.pop()
    keep: list[tuple[float, float]] = []
    n = len(out)
    for i, p in enumerate(out):
        a, b = out[i - 1], out[(i + 1) % n]
        v1, v2 = (p[0] - a[0], p[1] - a[1]), (b[0] - p[0], b[1] - p[1])
        turn = abs(math.atan2(v1[0] * v2[1] - v1[1] * v2[0], v1[0] * v2[0] + v1[1] * v2[1]))
        if turn >= MIN_TURN or n <= 3:
            keep.append(p)
    return keep if len(keep) >= 3 else out


def outline(points: list[Vec], mm_per_unit: float) -> tuple[list[tuple[float, float]], float]:
    """The bridge's footprint (counter-clockwise polygon, object units) and the near zone's width in millimetres."""
    xy = _hull([(p[0], p[1]) for p in points])
    if not xy:
        return [], 0.0
    xy = _tidy(xy, MIN_EDGE_MM / mm_per_unit)
    width = max(math.dist(a, b) for a in xy for b in xy) * mm_per_unit
    radius = (NECK_MM / 2 if width <= POINT_MM else HAIR_MM) / mm_per_unit
    ring = [(radius * math.cos(2 * math.pi * k / _ANGLES), radius * math.sin(2 * math.pi * k / _ANGLES))
            for k in range(_ANGLES)]
    return _tidy(_hull([(x + dx, y + dy) for x, y in xy for dx, dy in ring]), MIN_EDGE_MM / mm_per_unit), width


def prism(poly: list[tuple[float, float]], z0: float, z1: float) -> tuple[list[Vec], list[tuple[int, int, int]]] | None:
    """A closed solid standing on ``poly`` (counter-clockwise, convex) from ``z0`` up to ``z1``, outward-facing."""
    n = len(poly)
    if n < 3 or z1 <= z0:
        return None
    verts: list[Vec] = [(x, y, z0) for x, y in poly] + [(x, y, z1) for x, y in poly]
    faces: list[tuple[int, int, int]] = []
    for k in range(1, n - 1):
        faces.append((0, k + 1, k))                  # bottom faces down
        faces.append((n, n + k, n + k + 1))          # top faces up
    for k in range(n):
        a, b = k, (k + 1) % n
        faces.append((a, b, n + b))
        faces.append((a, n + b, n + a))
    return verts, faces


def between(points: list[Vec], z0: float, z1: float, mm_per_unit: float) -> tuple[list[Vec], list[tuple[int, int, int]]] | None:
    """The bridge for one near zone, standing over the height ``z0..z1`` the two pieces share (object units)."""
    poly, _width = outline(points, mm_per_unit)
    shrink = SHRINK_MM / mm_per_unit
    return prism(poly, z0 + shrink, z1 - shrink)
