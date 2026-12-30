"""Builders for defs_home.py: electronics enclosures and everyday objects."""
from __future__ import annotations

import math
from typing import Any

import build123d as bd

from .build_basic import _side_prism
from .build_flat import cross_face, heart_polygon_face, star_face, teardrop_face, triangle_face
from .build_mech import _hole_x, _hole_y
from .defs_home import CELLS
from .kit import (C, MIN, ShapeError, block, builder, cyl, fillet_edges, ngon_points, poly_face, poly_prism, rrect_prism,
                  spin_polygon)


# ------------------------------------------------------------------------------------------------ enclosures
@builder("project_box")
def project_box(p: dict[str, Any]) -> Any:
    w, d, h, t, f, r = p["width"], p["depth"], p["height"], p["wall"], p["floor"], p["corner_radius"]
    shell = rrect_prism(w, d, r, h)
    body = shell - rrect_prism(w - 2 * t, d - 2 * t, max(r - t, 0.0), h - f + 1, f)
    if p["posts"]:
        pd, ph = p["post_diameter"], p["post_hole"]
        off_x, off_y = w / 2 - t - pd / 2 + 0.3, d / 2 - t - pd / 2 + 0.3
        depth = 0.6 * (h - f)
        for sx in (-1, 1):
            for sy in (-1, 1):
                post = bd.Pos(sx * off_x, sy * off_y, f - 0.2) * bd.Cylinder(pd / 2, h - f + 0.2, align=(C, C, MIN))
                body = body + (post & shell)
        for sx in (-1, 1):
            for sy in (-1, 1):
                body = body - bd.Pos(sx * off_x, sy * off_y, h - depth) * bd.Cylinder(ph / 2, depth + 1, align=(C, C, MIN))
    n = p["vent_slots"]
    for i in range(n):
        x = -0.3 * w + 0.6 * w * (i + 0.5) / n
        for sy in (-1, 1):
            body = body - block(2.0, t + 2, 0.4 * (h - f), (x, sy * (d / 2 - t / 2), f + 0.3 * (h - f)))
    return body


@builder("vent_panel")
def vent_panel(p: dict[str, Any]) -> Any:
    w, h, t, fr, sw, bw = p["width"], p["height"], p["thickness"], p["frame"], p["slot_width"], p["bar_width"]
    s = block(w, h, t)
    inner_w = w - 2 * fr
    n = max(1, int((inner_w + bw) // (sw + bw)))
    total = n * sw + (n - 1) * bw
    for i in range(n):
        x = -total / 2 + sw / 2 + i * (sw + bw)
        s = s - block(sw, h - 2 * fr, t + 2, (x, 0, -1))
    return s


@builder("cable_grommet")
def cable_grommet(p: dict[str, Any]) -> Any:
    rc, rp = p["cable_hole"] / 2, p["panel_hole"] / 2 - 0.2
    rf, pt = rp + p["flange_overhang"], p["panel_thickness"]
    top = 2 + pt + 2.4
    s = spin_polygon([(rc, 0), (rf, 0), (rf, 2), (rp, 2), (rp, 2 + pt), (rp + 1.2, 2 + pt + 1.2), (rp + 0.6, top), (rc, top)])
    if p["split"]:
        s = s - block((rf - rc) + 2, 1.2, top + 2, ((rc + rf) / 2, 0, -1))
    return s


@builder("battery_holder")
def battery_holder(p: dict[str, Any]) -> Any:
    dia, length, _ = CELLS[p["cell"]]
    wall, n = p["wall"], p["count"]
    dp, lp = dia + p["fit"], length + p["fit"]
    width, depth = n * dp + (n + 1) * wall, lp + 2 * wall
    height = wall + 0.65 * dp
    s = block(width, depth, height)
    for i in range(n):
        x = -width / 2 + wall + dp / 2 + i * (dp + wall)
        s = s - _hole_y(x, 0, wall + dp / 2, dp, lp)
    return s


# ------------------------------------------------------------------------------------------------ everyday
@builder("keychain_tag")
def keychain_tag(p: dict[str, Any]) -> Any:
    w, h, t, hd = p["width"], p["height"], p["thickness"], p["hole_diameter"]
    return rrect_prism(w, h, p["corner_radius"], t) - bd.Pos(-w / 2 + hd / 2 + 4, 0, -1) * bd.Cylinder(hd / 2, t + 2, align=(C, C, MIN))


@builder("name_plate")
def name_plate(p: dict[str, Any]) -> Any:
    w, h, t, r, rim, rh = p["width"], p["height"], p["thickness"], p["corner_radius"], p["rim_width"], p["rim_height"]
    s = rrect_prism(w, h, r, t)
    if rim > 0 and rh > 0:
        s = s + (rrect_prism(w, h, r, rh, t) - rrect_prism(w - 2 * rim, h - 2 * rim, max(r - rim, 0.0), rh + 2, t - 1))
    if p["screw_holes"]:
        hd = p["hole_diameter"]
        for sx in (-1, 1):
            s = s - bd.Pos(sx * (w / 2 - rim - hd / 2 - 2), 0, -1) * bd.Cylinder(hd / 2, t + 2, align=(C, C, MIN))
    return s


@builder("coaster")
def coaster(p: dict[str, Any]) -> Any:
    d, t, rh, rw, n = p["diameter"], p["thickness"], p["rim_height"], p["rim_width"], p["sides"]
    if n == 0:
        s = cyl(d, t)
        if rh > 0:
            s = s + (cyl(d, rh, t) - cyl(d - 2 * rw, rh + 2, t - 1))
        return s
    ro = d / 2
    ri = ro - rw / math.cos(math.pi / n)
    s = poly_prism(ngon_points(n, ro), t)
    if rh > 0:
        s = s + (poly_prism(ngon_points(n, ro), rh, t) - poly_prism(ngon_points(n, ri), rh + 2, t - 1))
    return s


@builder("soap_dish")
def soap_dish(p: dict[str, Any]) -> Any:
    w, d, h, t, f, n, r = p["width"], p["depth"], p["height"], p["wall"], p["floor"], p["slots"], p["corner_radius"]
    s = rrect_prism(w, d, r, h) - rrect_prism(w - 2 * t, d - 2 * t, max(r - t, 0.0), h - f + 1, f)
    inner_w = w - 2 * t
    for i in range(n):
        x = -inner_w / 2 + (i + 1) * inner_w / (n + 1)
        s = s - block(3.0, d - 2 * t - 12, f + 2, (x, 0, -1))
    return s


def _polar_face(fn, count: int = 144) -> Any:
    return poly_face([(fn(2 * math.pi * k / count) * math.cos(2 * math.pi * k / count),
                       fn(2 * math.pi * k / count) * math.sin(2 * math.pi * k / count)) for k in range(count)])


CUTTERS = {
    "circle": lambda s: bd.Circle(s / 2),
    "square": lambda s: bd.Rectangle(s, s),
    "hexagon": lambda s: poly_face(ngon_points(6, s / 2, flat_front=False)),
    "star": lambda s: star_face(5, s, 40),
    "heart": heart_polygon_face,
    "cross": lambda s: cross_face(s, 35),
    "triangle": lambda s: triangle_face(s, s * 0.87, 0),
    "flower": lambda s: _polar_face(lambda a: s / 2 * (0.62 + 0.38 * abs(math.cos(3 * a)))),
    "teardrop": lambda s: teardrop_face(s * 0.62, 100),
}


@builder("cookie_cutter")
def cookie_cutter(p: dict[str, Any]) -> Any:
    face = CUTTERS[p["outline"]](p["size"])
    wall, rim = p["wall"], p["rim_width"]
    inner = bd.offset(face, amount=-wall, kind=bd.Kind.ARC)      # the kernel's mitre mode fails on a heart's notch
    blade = bd.extrude(face - inner, p["blade_height"] + 2.0)
    if rim > 0:
        outer = bd.offset(face, amount=rim, kind=bd.Kind.ARC)
        flange = bd.extrude(outer - inner, 2.0)
        return flange + blade
    return blade


@builder("phone_stand")
def phone_stand(p: dict[str, Any]) -> Any:
    w, sw, ang, hb, lh, bt = (p["width"], p["device_thickness"], math.radians(p["angle"]), p["height"], p["lip_height"],
                              p["base_thickness"])
    lt = 3.0
    gap = sw * 1.15 / math.sin(ang) + 1.0                       # along the base, so a leaning device of that thickness fits
    xb = lt + gap
    run = hb / math.tan(ang)
    x_end = xb + run + 8.0
    top = bt + hb
    pts = [(0, 0), (x_end, 0), (x_end, top), (xb + run, top), (xb, bt), (lt, bt), (lt, bt + lh), (0, bt + lh)]
    return _side_prism(pts, w)


@builder("wall_hook")
def wall_hook(p: dict[str, Any]) -> Any:
    pw, ph, t, arm, lip = p["plate_width"], p["plate_height"], p["thickness"], p["arm_length"], p["lip_height"]
    # side view in (y along the wall, z out of the wall), extruded along x, so the plate lies flat on the bed
    # the hook arm rises from the end of the plate, and its tip turns back over the plate
    prof = [(0, 0), (ph, 0), (ph, t), (t, t), (t, t + arm - t), (t + lip, t + arm - t), (t + lip, t + arm), (0, t + arm)]
    s = bd.Rot(90, 0, 90) * poly_prism(prof, pw)
    if p["screw_holes"]:
        hd = p["hole_diameter"]
        for i in range(2):
            y = t + (ph - t) * (0.3 + 0.4 * i)
            s = s - bd.Pos(0, y, -1) * bd.Cylinder(hd / 2, t + 2, align=(C, C, MIN))
    return s


@builder("cabinet_handle")
def cabinet_handle(p: dict[str, Any]) -> Any:
    length, proj, b, depth = p["length"], p["projection"], p["bar_thickness"], p["depth"]
    pts = [(-length / 2, -proj / 2), (-length / 2 + b, -proj / 2), (-length / 2 + b, proj / 2 - b), (length / 2 - b, proj / 2 - b),
           (length / 2 - b, -proj / 2), (length / 2, -proj / 2), (length / 2, proj / 2), (-length / 2, proj / 2)]
    s = poly_prism(pts, depth)
    if p["screw_holes"]:
        sd, dp = p["screw_diameter"], min(15.0, proj - b - 2)
        for sx in (-1, 1):
            s = s - _hole_y(sx * (length / 2 - b / 2), -proj / 2 + dp / 2 - 0.5, depth / 2, sd, dp + 1)
    return s


PIPS = {
    1: [(0, 0)], 2: [(-1, -1), (1, 1)], 3: [(-1, -1), (0, 0), (1, 1)], 4: [(-1, -1), (-1, 1), (1, -1), (1, 1)],
    5: [(-1, -1), (-1, 1), (1, -1), (1, 1), (0, 0)], 6: [(-1, -1), (-1, 0), (-1, 1), (1, -1), (1, 0), (1, 1)],
}
# face -> (outward normal, in-plane u axis, in-plane v axis, number of dots)
DIE_FACES = [((0, 0, 1), (1, 0, 0), (0, 1, 0), 1), ((0, 0, -1), (1, 0, 0), (0, 1, 0), 6),
             ((0, -1, 0), (1, 0, 0), (0, 0, 1), 2), ((0, 1, 0), (1, 0, 0), (0, 0, 1), 5),
             ((1, 0, 0), (0, 1, 0), (0, 0, 1), 3), ((-1, 0, 0), (0, 1, 0), (0, 0, 1), 4)]


@builder("dice")
def dice(p: dict[str, Any]) -> Any:
    size = p["size"]
    pip = p["pip_percent"] / 100.0 * size
    s = fillet_edges(bd.Box(size, size, size), p["rounding"] / 100.0 * size, lambda b: b.edges(), "The die")
    big_r = pip / math.sqrt(3)
    o = 0.25 * size
    for n, u, v, count in DIE_FACES:
        for a, b in PIPS[count]:
            c = [n[i] * (size / 2 + big_r / 2) + u[i] * a * o + v[i] * b * o for i in range(3)]
            # The sphere's seam runs along its +X side. On a face that looks towards -X, +Y or -Y that seam lies across
            # the cut and the kernel's boolean returns an inside-out solid, so each dimple is turned seam-outward.
            turn = math.degrees(math.atan2(n[1], n[0])) if (n[0] or n[1]) else 0.0
            s = s - bd.Pos(*c) * bd.Rot(0, 0, turn) * bd.Sphere(big_r)
    return s


@builder("finger_ring")
def finger_ring(p: dict[str, Any]) -> Any:
    ri, w, t = p["inner_diameter"] / 2, p["band_width"], p["thickness"]
    if p["style"] == "flat":
        return spin_polygon([(ri, 0), (ri + t, 0), (ri + t, w), (ri, w)])
    te = max(0.45 * t, 0.6)
    arc = bd.ThreePointArc((ri + te, 0, 0), (ri + t, 0, w / 2), (ri + te, 0, w))
    wire = bd.Wire([bd.Line((ri, 0, 0), (ri + te, 0, 0)), arc, bd.Line((ri + te, 0, w), (ri, 0, w)),
                    bd.Line((ri, 0, w), (ri, 0, 0))])
    return bd.revolve(bd.Face(wire), axis=bd.Axis.Z)


@builder("tealight_holder")
def tealight_holder(p: dict[str, Any]) -> Any:
    h, depth = p["height"], p["pocket_depth"]
    return cyl(p["outer_diameter"], h) - cyl(p["pocket_diameter"], depth + 1, h - depth)
