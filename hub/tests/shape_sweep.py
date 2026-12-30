"""The inputs the catalogue tests build every entry from: its defaults, each parameter at both ends of its range, each
choice and each switch, and the corners of the whole range box. Pure Python; no kernel.

WHY THESE. A shape that builds at its defaults and breaks at 300 mm or at 0.8 mm is a shape the customer finds by
dragging a slider, which is the worst place to find it. Every parameter alone at each end, with the rest at default,
catches the plain breakages; the corners (everything smallest, everything largest, and the two alternating mixes)
catch the ones that only appear in combination. A combination the entry's own rule refuses is a CLEAN REFUSAL, not a
failure, and is counted: an entry whose extremes are mostly refused has a range that lies.
"""
from __future__ import annotations

import copy
import math
from typing import Any, Iterator

from printerpilot_hub.cad.shapes.model import Param, Shape


def _ring(n: int, r: float) -> list[list[float]]:
    return [[round(r * math.cos(2 * math.pi * k / n), 3), round(r * math.sin(2 * math.pi * k / n), 3)] for k in range(n)]


def _extent(p: Param) -> float:
    return max(max(abs(c) for pt in p.default for c in pt), 5.0)


def points_low(p: Param) -> list[list[float]]:
    """The fewest points the entry accepts, spread round a circle (or, for a profile to spin, up the right-hand side)."""
    r, n = _extent(p), int(p.lo)
    if p.drawing == "profile":
        return [[0.0, 0.0], [round(r, 3), 0.0], [0.0, round(r, 3)]][:max(n, 3)]
    return _ring(n, r)


def points_high(p: Param) -> list[list[float]]:
    """The most points it accepts, on a wobbly circle: concave and convex corners, the shape a finger draws."""
    r, n = _extent(p), int(p.hi)
    out = []
    for k in range(n):
        rr = r * (0.7 + 0.3 * (k % 2))
        if p.drawing == "profile":
            a = -math.pi / 2 + math.pi * k / (n - 1)
        else:
            a = 2 * math.pi * k / n
        out.append([round(rr * math.cos(a), 3), round(rr * math.sin(a), 3)])
    return out


def _ends(p: Param) -> list[Any]:
    if p.kind in ("num", "int"):
        return [p.lo, p.hi]
    if p.kind == "bool":
        return [not p.default]
    if p.kind == "choice":
        return [c[0] for c in p.choices if c[0] != p.default]
    if p.kind == "points":
        return [points_low(p), points_high(p)]
    raise AssertionError(p.kind)


def cases(shape: Shape) -> Iterator[tuple[str, dict[str, Any]]]:
    """-> (label, parameters) for every input worth building."""
    yield "defaults", shape.defaults()
    for p in shape.params:
        for v in _ends(p):
            d = shape.defaults()
            d[p.name] = copy.deepcopy(v)
            yield f"{p.name}={v if p.kind != 'points' else str(len(v)) + ' points'}", d
    nums = [p for p in shape.params if p.kind in ("num", "int")]
    if len(nums) >= 2:
        for label in ("all smallest", "all largest"):
            d = shape.defaults()
            for p_ in nums:
                d[p_.name] = p_.lo if label == "all smallest" else p_.hi
            yield label, d
        for label, flip in (("mix A", 0), ("mix B", 1)):
            d = shape.defaults()
            for i, p_ in enumerate(nums):
                d[p_.name] = p_.lo if (i + flip) % 2 == 0 else p_.hi
            yield label, d
    for p in shape.params:                                   # a hidden parameter turned on, then everything at once
        if p.when is not None:
            d = shape.defaults()
            d[p.when[0]] = p.when[1]
            yield f"{p.when[0]}={p.when[1]} (shows {p.name})", d
