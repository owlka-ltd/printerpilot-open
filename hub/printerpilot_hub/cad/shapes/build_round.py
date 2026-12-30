"""Builders for defs_round.py: turned shapes and containers."""
from __future__ import annotations

import math
from typing import Any

import build123d as bd

from .kit import (block, builder, frustum, cyl, flatten_bottom, hollow, hull, line_edge, ngon_points,
                  rrect_prism, settle, spin, spin_polygon)


# ------------------------------------------------------------------------------------------------ turned
@builder("vase")
def vase(p: dict[str, Any]) -> Any:
    """A ball, a neck and a flared rim, each a plain sphere, cylinder or cone, with the hollow cut from the same pieces a
    wall's thickness smaller. Every surface is one the kernel meshes in a few thousand triangles; a free-form profile of the
    same look cost over a hundred thousand and defeated the wall-thickness check, and the kernel's own 'shell' failed on
    it at the extremes."""
    big_r, rn, rl, w = p["belly_diameter"] / 2, p["neck_diameter"] / 2, p["lip_diameter"] / 2, p["wall"]
    nh, lh = p["neck_height"], p["lip_height"]
    top = big_r + math.sqrt(max(big_r ** 2 - rn ** 2, 0.0)) + nh              # height of the rim, from the ball's centre line
    ball, ball_in = bd.Pos(0, 0, big_r) * bd.Sphere(big_r), bd.Pos(0, 0, big_r) * bd.Sphere(big_r - w)
    neck = cyl(2 * rn, top - big_r, big_r) + frustum(rn, rl, lh, top - lh)
    bore = (cyl(2 * (rn - w), top - big_r + 1.0, big_r) + frustum(rn - w, rl - w, lh, top - lh)
            + cyl(2 * (rl - w), 1.5, top - 0.2))
    outer = ball + neck
    outer = flatten_bottom(outer, min(0.5 * w, 0.1 * big_r * 2))
    return outer - ball_in - bore


@builder("bowl")
def bowl(p: dict[str, Any]) -> Any:
    """A spherical cap with a flat foot, hollowed to an even wall."""
    big_r, h, foot_r = p["diameter"] / 2, p["height"], p["foot_diameter"] / 2
    zc = (big_r ** 2 - foot_r ** 2 + h ** 2) / (2 * h)               # height of the sphere's centre above the foot
    rho = math.sqrt(zc ** 2 + foot_r ** 2)
    sphere = bd.Pos(0, 0, zc) * bd.Sphere(rho)
    slab = block(4 * rho, 4 * rho, h)
    return hollow(sphere & slab, p["wall"], "The bowl")


@builder("bottle")
def bottle(p: dict[str, Any]) -> Any:
    h, r, rn = p["height"], p["body_diameter"] / 2, p["neck_diameter"] / 2
    shoulder = 0.25 * h
    hb = h * (1 - p["neck_percent"] / 100.0) - shoulder
    outer = spin_polygon([(0, 0), (r, 0), (r, hb), (rn, hb + shoulder), (rn, h), (0, h)])
    return hollow(outer, p["wall"], "The bottle")


@builder("funnel")
def funnel(p: dict[str, Any]) -> Any:
    rs, rt, h, spout = p["spout_diameter"] / 2, p["top_diameter"] / 2, p["height"], p["spout_length"]
    outer = spin([line_edge((0, 0), (rs, 0)), line_edge((rs, 0), (rs, spout)), line_edge((rs, spout), (rt, h)),
                  line_edge((rt, h), (0, h)), line_edge((0, h), (0, 0))])
    return hollow(outer, p["wall"], "The funnel", open_bottom=True)


@builder("lamp_shade")
def lamp_shade(p: dict[str, Any]) -> Any:
    outer = frustum(p["bottom_diameter"] / 2, p["top_diameter"] / 2, p["height"])
    return hollow(outer, p["wall"], "The shade", open_bottom=True)


@builder("egg")
def egg(p: dict[str, Any]) -> Any:
    """Two half-ellipses of the same width meeting at the widest line: the lower one short and round, the upper one
    taller, so the top is the pointed end."""
    h, r = p["height"], p["width"] / 2
    hu = h * (0.5 + 0.18 * p["taper"] / 60.0)
    hl = h - hu
    plane = bd.Plane.XZ
    lower = plane * bd.EllipticalCenterArc((0, hl), r, hl, start_angle=-90, arc_size=90)
    upper = plane * bd.EllipticalCenterArc((0, hl), r, hu, start_angle=0, arc_size=90)
    outer = spin([lower, upper, line_edge((0, h), (0, 0))])
    if p["flat_base"]:
        outer = flatten_bottom(outer, min(0.08 * h, 0.1 * p["width"]))
    return outer


@builder("bead")
def bead(p: dict[str, Any]) -> Any:
    d = p["diameter"]
    s = bd.Sphere(d / 2) - bd.Cylinder(p["hole_diameter"] / 2, d + 2)
    return _flatten_top(flatten_bottom(s, d * 0.12), d * 0.12)


def _flatten_top(shape: Any, depth: float) -> Any:
    bb = shape.bounding_box()
    big = max(bb.size.X, bb.size.Y, bb.size.Z) * 2 + 10
    return shape - bd.Pos(0, 0, bb.max.Z - depth + big / 2) * bd.Box(big, big, big)


# ------------------------------------------------------------------------------------------------ containers
@builder("tray")
def tray(p: dict[str, Any]) -> Any:
    w, d, h, t, f, c = p["width"], p["depth"], p["height"], p["wall"], p["floor"], p["corner_radius"]
    cols, rows = p["columns"], p["rows"]
    body = rrect_prism(w, d, c, h) - rrect_prism(w - 2 * t, d - 2 * t, max(c - t, 0.0), h - f + 1, f)
    wi, di = w - 2 * t, d - 2 * t
    cx, cy = (wi - (cols - 1) * t) / cols, (di - (rows - 1) * t) / rows
    for k in range(1, cols):
        x = -wi / 2 + k * cx + (k - 1) * t + t / 2
        body = body + block(t, di + 0.4, h, (x, 0, 0))
    for k in range(1, rows):
        y = -di / 2 + k * cy + (k - 1) * t + t / 2
        body = body + block(wi + 0.4, t, h, (0, y, 0))
    return body


def _taper_solid(sides: int, r_bottom: float, r_top: float, z0: float, z1: float, k: float = 1.0) -> Any:
    """A tapering round or many-sided block between two heights. ``r`` is the radius to the corners for a many-sided one."""
    if sides == 0:
        return frustum(r_bottom, r_top, z1 - z0, z0)
    pts = [(x, y, z0) for x, y in ngon_points(sides, r_bottom * k)] + [(x, y, z1) for x, y in ngon_points(sides, r_top * k)]
    return hull(pts)


@builder("pot")
def pot(p: dict[str, Any]) -> Any:
    h, w, f, n = p["height"], p["wall"], p["floor"], p["sides"]
    rt = p["diameter"] / 2
    rb = rt * p["bottom_percent"] / 100.0
    slope = (rt - rb) / h
    k = 1.0 / math.cos(math.pi / n) if n else 1.0      # a many-sided wall is measured across the flats
    outer = _taper_solid(n, rb, rt, 0.0, h)
    r_in = lambda z: (rb + slope * z) - w * k          # noqa: E731
    inner = _taper_solid(n, r_in(f), r_in(h + 1.0), f, h + 1.0)
    s = outer - inner
    if p["drain"]:
        s = s - cyl(p["drain_hole"], f + 2.0, -1.0)
    return s


@builder("cup")
def cup(p: dict[str, Any]) -> Any:
    d, h, w = p["diameter"], p["height"], p["wall"]
    r = d / 2
    body = cyl(d, h)
    if p["handle"]:
        ht = p["handle_thickness"]
        major = 0.27 * h
        ring = bd.Pos(r + 0.55 * major, 0, 0.55 * h) * (bd.Rot(90, 0, 0) * bd.Torus(major, ht / 2))
        body = body + ring
    return body - cyl(d - 2 * w, h, w * 1.2)


def _lid(outer_w: float, outer_d: float, r: float, wall: float, clearance: float, plate: float, lip_h: float,
         lip_wall: float) -> Any:
    lw, ld = outer_w - 2 * wall - 2 * clearance, outer_d - 2 * wall - 2 * clearance
    lr = max(r - wall - clearance, 0.0)
    base = rrect_prism(outer_w, outer_d, r, plate)
    lip = rrect_prism(lw, ld, lr, lip_h, plate) - rrect_prism(lw - 2 * lip_wall, ld - 2 * lip_wall, max(lr - lip_wall, 0.0),
                                                                lip_h + 2, plate - 1)
    return base + lip


@builder("box_lid")
def box_lid(p: dict[str, Any]) -> Any:
    return _lid(p["width"], p["depth"], p["corner_radius"], p["tray_wall"], p["clearance"], p["plate_thickness"],
                p["lip_height"], p["lip_wall"])


@builder("round_lid")
def round_lid(p: dict[str, Any]) -> Any:
    d, w, cl, t = p["diameter"], p["wall"], p["clearance"], p["plate_thickness"]
    lip_d = d - 2 * w - 2 * cl
    return cyl(d, t) + (cyl(lip_d, p["lip_height"], t) - cyl(lip_d - 2 * p["lip_wall"], p["lip_height"] + 2, t - 1))
