"""Builders for defs_basic.py. Each takes the validated parameters and returns a solid; the caller settles it on the bed."""
from __future__ import annotations

import math
from typing import Any

import build123d as bd

from .kit import (ShapeError, block, builder, cyl, fillet_edges, flatten_bottom, frustum, hull, ngon_points,
                  poly_prism, rest_on_largest_flat, rrect_prism, settle, top_and_bottom_edges)

FLAT_FRACTION = 0.10          # a round part gets a flat this deep, as a share of its width, so it can sit on the bed


@builder("box")
def box(p: dict[str, Any]) -> Any:
    s = rrect_prism(p["width"], p["depth"], p["corner_radius"], p["height"])
    return fillet_edges(s, p["edge_round"], top_and_bottom_edges, "The box")


@builder("cube")
def cube(p: dict[str, Any]) -> Any:
    s = block(p["size"], p["size"], p["size"])
    return fillet_edges(s, p["edge_round"], lambda b: b.edges(), "The cube")


@builder("cylinder")
def cylinder(p: dict[str, Any]) -> Any:
    return fillet_edges(cyl(p["diameter"], p["height"]), p["edge_round"], top_and_bottom_edges, "The cylinder")


@builder("sphere")
def sphere(p: dict[str, Any]) -> Any:
    s = bd.Sphere(p["diameter"] / 2)
    return flatten_bottom(s, p["diameter"] * FLAT_FRACTION) if p["flat_base"] else s


@builder("cone")
def cone(p: dict[str, Any]) -> Any:
    return frustum(p["bottom_diameter"] / 2, p["top_diameter"] / 2, p["height"])


@builder("torus")
def torus(p: dict[str, Any]) -> Any:
    t = p["ring_thickness"]
    s = bd.Torus((p["outer_diameter"] - t) / 2, t / 2)
    return flatten_bottom(s, t * 0.2) if p["flat_base"] else s


def _side_prism(points_xz, width: float) -> Any:
    """A shape drawn side-on as (x, z) points, thickened across its width (Y)."""
    s = poly_prism(points_xz, width)
    return bd.Rot(90, 0, 0) * s


@builder("ramp")
def ramp(p: dict[str, Any]) -> Any:
    return _side_prism([(0, 0), (p["length"], 0), (0, p["height"])], p["width"])


@builder("roof")
def roof(p: dict[str, Any]) -> Any:
    w = p["width"]
    return _side_prism([(-w / 2, 0), (w / 2, 0), (0, p["height"])], p["length"])


@builder("pyramid")
def pyramid(p: dict[str, Any]) -> Any:
    n, h = p["sides"], p["height"]
    pts = [(x, y, 0.0) for x, y in ngon_points(n, p["base_diameter"] / 2)]
    if p["top_diameter"] > 0:
        pts += [(x, y, h) for x, y in ngon_points(n, p["top_diameter"] / 2)]
    else:
        pts.append((0.0, 0.0, h))
    return hull(pts)


@builder("prism")
def prism(p: dict[str, Any]) -> Any:
    r = p["diameter"] / 2
    if p["measure"] == "flats":
        r = r / math.cos(math.pi / p["sides"])
    return poly_prism(ngon_points(p["sides"], r), p["height"])


@builder("tube")
def tube(p: dict[str, Any]) -> Any:
    h = p["height"]
    return cyl(p["outer_diameter"], h) - cyl(p["outer_diameter"] - 2 * p["wall"], h + 2, -1)


@builder("square_tube")
def square_tube(p: dict[str, Any]) -> Any:
    w, d, t, h, c = p["width"], p["depth"], p["wall"], p["height"], p["corner_radius"]
    return rrect_prism(w, d, c, h) - rrect_prism(w - 2 * t, d - 2 * t, max(c - t, 0.0), h + 2, -1)


@builder("capsule")
def capsule(p: dict[str, Any]) -> Any:
    d, length = p["diameter"], p["straight_length"]
    r = d / 2
    if length < 1e-3:
        s = bd.Pos(0, 0, r) * bd.Sphere(r)
    else:
        s = bd.Pos(0, 0, r) * bd.Sphere(r) + cyl(d, length, r) + bd.Pos(0, 0, r + length) * bd.Sphere(r)
    return flatten_bottom(s, d * FLAT_FRACTION) if p["flat_base"] else s


@builder("ellipsoid")
def ellipsoid(p: dict[str, Any]) -> Any:
    s = bd.scale(bd.Sphere(0.5), by=(p["width"], p["depth"], p["height"]))
    return flatten_bottom(s, p["height"] * FLAT_FRACTION) if p["flat_base"] else s


@builder("dome")
def dome(p: dict[str, Any]) -> Any:
    r = p["diameter"] / 2
    s = settle(bd.Sphere(r, arc_size1=0, arc_size2=90))
    if p["hollow"]:
        s = s - bd.Sphere(r - p["wall"])          # the ball is centred on the flat, so only the upper half cuts
    return s


@builder("half_cylinder")
def half_cylinder(p: dict[str, Any]) -> Any:
    r, length = p["diameter"] / 2, p["length"]
    s = bd.Rot(0, 90, 0) * bd.Cylinder(r, length)
    return s - bd.Pos(0, 0, -r) * bd.Box(length + 2, p["diameter"] + 2, p["diameter"])


@builder("stairs")
def stairs(p: dict[str, Any]) -> Any:
    n, rise, run = p["steps"], p["step_rise"], p["step_run"]
    pts = [(0.0, 0.0), (0.0, rise)]
    for k in range(1, n):
        pts += [(k * run, k * rise), (k * run, (k + 1) * rise)]
    pts += [(n * run, n * rise), (n * run, 0.0)]
    # drop the repeated point that the loop makes at each riser's foot
    clean = [pts[0]]
    for q in pts[1:]:
        if q != clean[-1]:
            clean.append(q)
    return _side_prism(clean, p["width"])


# ------------------------------------------------------------------------------------------------ polyhedra
_PHI = (1 + 5 ** 0.5) / 2


def _tetra_points():
    return [(1, 1, 1), (1, -1, -1), (-1, 1, -1), (-1, -1, 1)], 2 * math.sqrt(2)


def _octa_points():
    return [(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)], math.sqrt(2)


def _dodeca_points():
    pts = [(x, y, z) for x in (1, -1) for y in (1, -1) for z in (1, -1)]
    for a in (1, -1):
        for b in (1, -1):
            pts += [(0, a / _PHI, b * _PHI), (a / _PHI, b * _PHI, 0), (a * _PHI, 0, b / _PHI)]
    return pts, 2 / _PHI


def _icosa_points():
    pts = []
    for a in (1, -1):
        for b in (1, -1):
            pts += [(0, a, b * _PHI), (a, b * _PHI, 0), (a * _PHI, 0, b)]
    return pts, 2.0


def _platonic(points_fn, edge: float) -> Any:
    pts, unit_edge = points_fn()
    k = edge / unit_edge
    return rest_on_largest_flat(hull([(x * k, y * k, z * k) for x, y, z in pts]))


builder("tetrahedron")(lambda p: _platonic(_tetra_points, p["edge_length"]))
builder("octahedron")(lambda p: _platonic(_octa_points, p["edge_length"]))
builder("dodecahedron")(lambda p: _platonic(_dodeca_points, p["edge_length"]))
builder("icosahedron")(lambda p: _platonic(_icosa_points, p["edge_length"]))


@builder("gem")
def gem(p: dict[str, Any]) -> Any:
    n, r = p["sides"], p["diameter"] / 2
    crown, pav = p["crown_height"], p["pavilion_depth"]
    pts = [(x, y, 0.0) for x, y in ngon_points(n, r)]
    pts += [(x, y, crown) for x, y in ngon_points(n, r * p["table_percent"] / 100.0)]
    pts += [(x, y, -pav) for x, y in ngon_points(n, p["culet_diameter"] / 2)]
    return hull(pts)
