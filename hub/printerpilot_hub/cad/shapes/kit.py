"""Small kernel helpers the shape builders share. Imports the kernel, so only ``builders.py`` (and so ``builder.py`` and
the worker) ever import this."""
from __future__ import annotations

import math
from typing import Any, Iterable, Sequence

import build123d as bd

Pt = Sequence[float]
C, MIN = bd.Align.CENTER, bd.Align.MIN
EPS = 1e-3

REGISTRY: dict[str, Any] = {}


def builder(shape_id: str):
    """Register the function that builds a catalogue entry from its (already validated) parameters."""
    def deco(fn):
        assert shape_id not in REGISTRY, shape_id
        REGISTRY[shape_id] = fn
        return fn
    return deco


class ShapeError(Exception):
    """The kernel could not make this shape from these numbers. ``reason`` is a plain sentence about the shape."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


# ------------------------------------------------------------------------------------------------ solids
def cyl(diameter: float, height: float, z: float = 0.0) -> Any:
    """A cylinder standing on z, centred on the axis."""
    return bd.Pos(0, 0, z) * bd.Cylinder(diameter / 2, height, align=(C, C, MIN))


def frustum(bottom_r: float, top_r: float, height: float, z: float = 0.0) -> Any:
    """A cone with its top cut off, standing on z. Equal ends make a cylinder, which the kernel's cone refuses to."""
    if abs(bottom_r - top_r) < 1e-3:
        return cyl(2 * bottom_r, height, z)
    return bd.Pos(0, 0, z) * bd.Cone(bottom_r, top_r, height, align=(C, C, MIN))


def block(x: float, y: float, z: float, at: Pt = (0, 0, 0)) -> Any:
    """A box centred on (at.x, at.y) standing on at.z."""
    return bd.Pos(*at) * bd.Box(x, y, z, align=(C, C, MIN))


def ngon_points(n: int, radius: float, flat_front: bool = True) -> list[tuple[float, float]]:
    """Corners of a regular n-sided shape. With ``flat_front`` an EDGE faces the front (towards -Y), which is how a
    customer expects a square, hexagon or pentagon to sit; otherwise a corner points to +X."""
    start = -math.pi / 2 + math.pi / n if flat_front else 0.0
    return [(radius * math.cos(start + 2 * math.pi * k / n), radius * math.sin(start + 2 * math.pi * k / n))
            for k in range(n)]


def poly_face(points: Iterable[Pt]) -> Any:
    return bd.Face(bd.Wire.make_polygon([bd.Vector(p[0], p[1], 0) for p in points], close=True))


def poly_prism(points: Iterable[Pt], height: float, z: float = 0.0) -> Any:
    s = bd.extrude(poly_face(points), height)
    return bd.Pos(0, 0, z) * s if z else s


def rrect_face(w: float, d: float, r: float) -> Any:
    r = min(r, min(w, d) / 2 - EPS)
    return bd.RectangleRounded(w, d, r) if r > 1e-6 else bd.Rectangle(w, d)


def rrect_prism(w: float, d: float, r: float, height: float, z: float = 0.0) -> Any:
    s = bd.extrude(rrect_face(w, d, r), height)
    return bd.Pos(0, 0, z) * s if z else s


def hull(points: Iterable[Pt]) -> Any:
    return bd.ConvexPolyhedron([tuple(p) for p in points])


def ring_points(n: int, radius: float, z: float, start: float = 0.0) -> list[tuple[float, float, float]]:
    return [(radius * math.cos(start + 2 * math.pi * k / n), radius * math.sin(start + 2 * math.pi * k / n), z)
            for k in range(n)]


# ------------------------------------------------------------------------------------------------ placement
def settle(shape: Any) -> Any:
    """Bottom on z = 0, centred on the middle of its footprint (the design language's "bottom centre")."""
    bb = shape.bounding_box()
    c = bb.center()
    return bd.Pos(-c.X, -c.Y, -bb.min.Z) * shape


def rest_on_largest_flat(shape: Any) -> Any:
    """Turn a part so its biggest flat face is on the bed. For polyhedra, which have no obvious 'up'."""
    flats = [f for f in shape.faces() if f.geom_type == bd.GeomType.PLANE]
    if not flats:
        return shape
    best = max(flats, key=lambda f: round(f.area, 4))
    n = best.normal_at()
    nv = (n.X, n.Y, n.Z)
    dot = -nv[2]                                 # n . (0, 0, -1)
    if dot > 1 - 1e-9:
        return shape
    if dot < -1 + 1e-9:
        return shape.rotate(bd.Axis.X, 180)
    ax = (-nv[1], nv[0], 0.0)                    # n x (0, 0, -1)
    ang = math.degrees(math.acos(max(-1.0, min(1.0, dot))))
    return shape.rotate(bd.Axis((0, 0, 0), ax), ang)


def flatten_bottom(shape: Any, depth: float) -> Any:
    """Slice ``depth`` mm off the bottom so a round part has a flat to sit on."""
    bb = shape.bounding_box()
    big = max(bb.size.X, bb.size.Y, bb.size.Z) * 2 + 10
    cutter = bd.Pos(0, 0, bb.min.Z + depth - big / 2) * bd.Box(big, big, big)
    out = shape - cutter
    return out


def one_piece(shape: Any, who: str) -> Any:
    solids = shape.solids()
    if len(solids) != 1:
        raise ShapeError(f"{who} came out as {len(solids)} separate pieces with these sizes. Try different numbers.")
    s = solids[0]
    if not s.is_valid or s.volume <= 0:
        raise ShapeError(f"{who} came out broken with these sizes. Try different numbers.")
    return s


def fillet_edges(shape: Any, radius: float, pick: Any, who: str) -> Any:
    edges = pick(shape)
    if len(edges) == 0 or radius <= 0:
        return shape
    try:
        out = shape.fillet(radius, edges)
    except Exception:
        out = None
    if out is None or not out.is_valid or out.volume <= 0:
        raise ShapeError(f"{who}: rounding by {radius:g} mm is too much for this size. Try a smaller rounding.")
    return out


def top_and_bottom_edges(shape: Any) -> Any:
    """The edges lying in the top or bottom plane (not the upright ones)."""
    bb = shape.bounding_box()

    def flat(e: Any) -> bool:
        b = e.bounding_box()
        return (abs(b.max.Z - b.min.Z) < 1e-4
                and (abs(b.min.Z - bb.max.Z) < 1e-4 or abs(b.min.Z - bb.min.Z) < 1e-4))
    return shape.edges().filter_by(flat)


# ------------------------------------------------------------------------------------------------ turned shapes
def spline_edge(pts: Iterable[Pt]) -> Any:
    """A smooth curve through points given as (radius, height), drawn in the XZ plane."""
    return bd.Spline(*[(p[0], 0.0, p[1]) for p in pts])


def line_edge(a: Pt, b: Pt) -> Any:
    return bd.Line((a[0], 0.0, a[1]), (b[0], 0.0, b[1]))


def spin(edges: list[Any], full: float = 360.0) -> Any:
    """Spin a closed outline drawn as (radius, height) edges around the vertical axis."""
    wire = bd.Wire(edges)
    face = bd.Face(wire)
    return bd.revolve(face, axis=bd.Axis.Z, revolution_arc=full)


def spin_polygon(points: Iterable[Pt], full: float = 360.0) -> Any:
    pts = [(p[0], 0.0, p[1]) for p in points]
    wire = bd.Wire.make_polygon([bd.Vector(*p) for p in pts], close=True)
    return bd.revolve(bd.Face(wire), axis=bd.Axis.Z, revolution_arc=full)


def hollow(outer: Any, wall: float, who: str, open_bottom: bool = False) -> Any:
    """Hollow a solid of revolution from the top (and the bottom too, if asked): the open faces are left open and the
    wall is an even thickness all round, measured square to the surface."""
    faces = outer.faces().sort_by(bd.Axis.Z)
    openings = [faces[-1]] + ([faces[0]] if open_bottom else [])
    try:
        out = bd.offset(outer, amount=-wall, openings=openings)
    except Exception:
        out = None
    if out is None or not out.is_valid or out.volume <= 0:
        raise ShapeError(f"{who}: a {wall:g} mm wall does not fit this shape. Try a thinner wall or a bigger shape.")
    return out
