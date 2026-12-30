"""Builders for defs_flat.py, plus the 2D outline library other categories draw on (cookie cutters)."""
from __future__ import annotations

import math
from typing import Any, Callable

import build123d as bd

from .kit import builder, ngon_points, poly_face, poly_prism, ShapeError
from .build_basic import _side_prism


# ------------------------------------------------------------------------------------------------ 2D outlines
def heart_face(width: float) -> Any:
    """The classic heart curve, in two smooth halves meeting at a point at the bottom and a notch at the top."""
    k = width / 32.0

    def pt(t: float, sign: float) -> tuple[float, float, float]:
        x = 16 * math.sin(t) ** 3
        y = 13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t)
        return (sign * x * k, y * k, 0.0)
    ts = [math.pi * i / 28 for i in range(29)]
    right = [pt(t, 1) for t in ts]                  # notch -> bottom point, on the right
    left = [pt(t, -1) for t in reversed(ts)]        # bottom point -> notch, on the left
    return bd.Face(bd.Wire([bd.Spline(*right), bd.Spline(*left)]))


def heart_polygon_face(width: float, points: int = 160) -> Any:
    """The same heart as a many-sided polygon, with the point at the bottom shaved flat.

    Why not the smooth spline version for the solid: its curved walls are free-form surfaces, and the wall-thickness check
    measures straight in from each little triangle of such a wall and reads noise as thin material. A polygon's walls are
    flat, so the measurement is exact, and 160 corners are finer than a printer can resolve. The shaved point is the other
    half of it: a point finer than the nozzle is a knife edge and the check rightly calls it too thin."""
    k = width / 32.0
    pts = []
    for i in range(points):
        t = 2 * math.pi * i / points
        pts.append((16 * math.sin(t) ** 3 * k,
                    (13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t)) * k))
    face = poly_face(pts)
    bottom = min(y for _, y in pts) + min(1.2, width * 0.04)
    keep = bd.Pos(0, bottom + 200, 0) * bd.Rectangle(width * 4, 400)
    return face & keep


def star_face(n: int, diameter: float, inner_percent: float) -> Any:
    ro, ri = diameter / 2, diameter / 2 * inner_percent / 100.0
    pts = []
    for k in range(2 * n):
        r = ro if k % 2 == 0 else ri
        a = math.pi / 2 + math.pi * k / n
        pts.append((r * math.cos(a), r * math.sin(a)))
    return poly_face(pts)


def cross_face(size: float, arm_percent: float) -> Any:
    h, a = size / 2, size * arm_percent / 200.0
    return poly_face([(a, -h), (a, -a), (h, -a), (h, a), (a, a), (a, h), (-a, h), (-a, a), (-h, a), (-h, -a), (-a, -a), (-a, -h)])


def arrow_face(length: float, width: float, shaft_percent: float) -> Any:
    s, w, head = width * shaft_percent / 200.0, width / 2, length * 0.45
    x0 = -length / 2
    return poly_face([(x0, -s), (length / 2 - head, -s), (length / 2 - head, -w), (length / 2, 0),
                      (length / 2 - head, w), (length / 2 - head, s), (x0, s)])


def teardrop_face(diameter: float, tip_percent: float) -> Any:
    r = diameter / 2
    length = r * (1 + tip_percent / 100.0)               # centre to tip
    phi = math.acos(r / length)
    tp = (r * math.sin(phi), r * math.cos(phi))
    tip = (0.0, length)
    e = [bd.Line((tip[0], tip[1], 0), (tp[0], tp[1], 0)),
         bd.ThreePointArc((tp[0], tp[1], 0), (0, -r, 0), (-tp[0], tp[1], 0)),
         bd.Line((-tp[0], tp[1], 0), (tip[0], tip[1], 0))]
    return bd.Face(bd.Wire(e))


def sector_face(diameter: float, angle: float) -> Any:
    r, a = diameter / 2, math.radians(angle)
    e = [bd.Line((0, 0, 0), (r, 0, 0)),
         bd.ThreePointArc((r, 0, 0), (r * math.cos(a / 2), r * math.sin(a / 2), 0), (r * math.cos(a), r * math.sin(a), 0)),
         bd.Line((r * math.cos(a), r * math.sin(a), 0), (0, 0, 0))]
    return bd.Face(bd.Wire(e))


def triangle_face(base: float, height: float, lean: float) -> Any:
    return poly_face([(-base / 2, 0), (base / 2, 0), (lean / 100.0 * base / 2, height)])


def flower_face(size: float) -> Any:
    petals, r = 6, size / 2
    pr = r * 0.34
    f = bd.Circle(r * 0.45)
    for k in range(petals):
        a = 2 * math.pi * k / petals
        f = f + bd.Pos(r * 0.62 * math.cos(a), r * 0.62 * math.sin(a), 0) * bd.Circle(pr)
    return f


OUTLINES: dict[str, tuple[str, Callable[[float], Any]]] = {
    "circle": ("Circle", lambda s: bd.Circle(s / 2)),
    "square": ("Square", lambda s: bd.Rectangle(s, s)),
    "hexagon": ("Hexagon", lambda s: poly_face([(x, y) for x, y in ngon_points(6, s / 2, flat_front=False)])),
    "star": ("Star", lambda s: star_face(5, s, 40)),
    "heart": ("Heart", heart_face),
    "cross": ("Cross", lambda s: cross_face(s, 35)),
    "triangle": ("Triangle", lambda s: triangle_face(s, s * 0.87, 0)),
    "flower": ("Flower", flower_face),
    "teardrop": ("Teardrop", lambda s: teardrop_face(s * 0.62, 100)),
}


def _up(face: Any, thickness: float) -> Any:
    return bd.extrude(face, thickness)


# ------------------------------------------------------------------------------------------------ flat shapes
@builder("ellipse")
def ellipse(p: dict[str, Any]) -> Any:
    return _up(bd.Ellipse(p["width"] / 2, p["depth"] / 2), p["thickness"])


@builder("star")
def star(p: dict[str, Any]) -> Any:
    return _up(star_face(p["points"], p["diameter"], p["inner_percent"]), p["thickness"])


@builder("heart")
def heart(p: dict[str, Any]) -> Any:
    return _up(heart_polygon_face(p["width"]), p["thickness"])


@builder("cross")
def cross(p: dict[str, Any]) -> Any:
    return _up(cross_face(p["size"], p["arm_percent"]), p["thickness"])


@builder("arrow")
def arrow(p: dict[str, Any]) -> Any:
    return _up(arrow_face(p["length"], p["width"], p["shaft_percent"]), p["thickness"])


@builder("slot")
def slot(p: dict[str, Any]) -> Any:
    if abs(p["length"] - p["width"]) < 1e-3:                    # a "slot" as long as it is wide is a disc
        return _up(bd.Circle(p["width"] / 2), p["thickness"])
    return _up(bd.SlotOverall(p["length"], p["width"]), p["thickness"])


@builder("ring")
def ring(p: dict[str, Any]) -> Any:
    return _up(bd.Circle(p["outer_diameter"] / 2) - bd.Circle(p["hole_diameter"] / 2), p["thickness"])


@builder("teardrop")
def teardrop(p: dict[str, Any]) -> Any:
    return _up(teardrop_face(p["diameter"], p["tip_percent"]), p["thickness"])


@builder("sector")
def sector(p: dict[str, Any]) -> Any:
    return _up(sector_face(p["diameter"], p["angle"]), p["thickness"])


@builder("trapezoid")
def trapezoid(p: dict[str, Any]) -> Any:
    b, t, d = p["bottom_width"], p["top_width"], p["depth"]
    return _up(poly_face([(-b / 2, 0), (b / 2, 0), (t / 2, d), (-t / 2, d)]), p["thickness"])


@builder("triangle")
def triangle(p: dict[str, Any]) -> Any:
    return _up(triangle_face(p["base"], p["height"], p["lean"]), p["thickness"])


@builder("crescent")
def crescent(p: dict[str, Any]) -> Any:
    r = p["diameter"] / 2
    shift = 2 * r * p["fatness"] / 100.0
    return _up(bd.Circle(r) - bd.Pos(shift, 0, 0) * bd.Circle(r), p["thickness"])


# ------------------------------------------------------------------------------------------------ sections
# Drawn end-on as (across, up) and run along Y, lying on the bed the way they print.
@builder("angle")
def angle(p: dict[str, Any]) -> Any:
    a, b, t = p["leg_a"], p["leg_b"], p["thickness"]
    return _side_prism([(0, 0), (a, 0), (a, t), (t, t), (t, b), (0, b)], p["length"])


@builder("tee")
def tee(p: dict[str, Any]) -> Any:
    w, h, tf, ts = p["width"], p["height"], p["flange"], p["web"]
    return _side_prism([(-w / 2, 0), (w / 2, 0), (w / 2, tf), (ts / 2, tf), (ts / 2, h), (-ts / 2, h), (-ts / 2, tf),
                        (-w / 2, tf)], p["length"])


@builder("channel")
def channel(p: dict[str, Any]) -> Any:
    w, h, tf, tw = p["width"], p["height"], p["flange"], p["web"]
    return _side_prism([(-w / 2, 0), (w / 2, 0), (w / 2, h), (w / 2 - tf, h), (w / 2 - tf, tw), (-w / 2 + tf, tw),
                        (-w / 2 + tf, h), (-w / 2, h)], p["length"])


@builder("ibeam")
def ibeam(p: dict[str, Any]) -> Any:
    w, h, tf, tw = p["width"], p["height"], p["flange"], p["web"]
    return _side_prism([(-w / 2, 0), (w / 2, 0), (w / 2, tf), (tw / 2, tf), (tw / 2, h - tf), (w / 2, h - tf),
                        (w / 2, h), (-w / 2, h), (-w / 2, h - tf), (-tw / 2, h - tf), (-tw / 2, tf), (-w / 2, tf)],
                       p["length"])


@builder("tslot")
def tslot(p: dict[str, Any]) -> Any:
    s = p["size"]
    h = s / 2
    sq = bd.Rectangle(s, s)
    cut = bd.Circle(0.105 * s)                                       # the bore down the middle
    for k in range(4):
        rot = bd.Rot(0, 0, 90 * k)
        opening = bd.Pos(0, h - 0.05 * s, 0) * bd.Rectangle(0.31 * s, 0.1 * s + 0.01)
        cavity = poly_face([(-0.275 * s, h - 0.1 * s), (0.275 * s, h - 0.1 * s), (0.2 * s, h - 0.3 * s),
                            (-0.2 * s, h - 0.3 * s)])
        cut = cut + rot * opening + rot * cavity
    prof = sq - cut
    web = bd.Rot(0, 0, 45) * bd.Rectangle(s * 1.5, 0.1 * s) + bd.Rot(0, 0, -45) * bd.Rectangle(s * 1.5, 0.1 * s)
    web = (web & sq) - bd.Circle(0.105 * s)
    prof = prof + web
    solid = bd.extrude(prof, p["length"])
    return _lay_down(solid)


def _lay_down(solid: Any) -> Any:
    """Profile drawn in XY and extruded up: tip it onto its side so the rail runs along Y like the other sections."""
    return bd.Rot(90, 0, 0) * solid
