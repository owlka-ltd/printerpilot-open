"""Builders for defs_sketch.py: solids made from points the customer drew."""
from __future__ import annotations

import math
from typing import Any

import build123d as bd

from .kit import builder, poly_prism


@builder("draw_outline")
def draw_outline(p: dict[str, Any]) -> Any:
    return poly_prism([tuple(pt) for pt in p["outline"]], p["height"])


@builder("draw_smooth")
def draw_smooth(p: dict[str, Any]) -> Any:
    pts = [(pt[0], pt[1], 0.0) for pt in p["outline"]]
    face = bd.Face(bd.Wire([bd.Spline(*pts, periodic=True)]))
    return bd.extrude(face, p["height"])


@builder("draw_stroke")
def draw_stroke(p: dict[str, Any]) -> Any:
    """Every straight run of the path becomes a stadium (a bar with round ends), and the stadiums are joined: so the
    corners and the two ends come out round, and the line is one piece however it bends."""
    pts, w = p["line"], p["line_width"]
    sketch = None
    for a, b in zip(pts, pts[1:]):
        length = math.dist(a, b)
        ang = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))
        piece = bd.Pos((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, 0) * bd.SlotCenterToCenter(length, w, rotation=ang)
        sketch = piece if sketch is None else sketch + piece
    return bd.extrude(sketch, p["height"])


@builder("draw_spin")
def draw_spin(p: dict[str, Any]) -> Any:
    wire = bd.Wire.make_polygon([bd.Vector(pt[0], 0, pt[1]) for pt in p["profile"]], close=True)
    return bd.revolve(bd.Face(wire), axis=bd.Axis.Z, revolution_arc=p["angle"])
