"""Builders for defs_mech.py: gears, fasteners, brackets, bearings and mounts."""
from __future__ import annotations

import math
from typing import Any

import build123d as bd

from .kit import C, MIN, ShapeError, block, builder, cyl, ngon_points, poly_prism, rrect_prism, spin_polygon
from .build_basic import _side_prism
from .defs_mech import BEARINGS, NEMA


def _hole_x(x: float, y: float, z: float, d: float, length: float) -> Any:
    """A cylinder lying along X, for a hole drilled through a leg side-on."""
    return bd.Pos(x, y, z) * (bd.Rot(0, 90, 0) * bd.Cylinder(d / 2, length))


def _hole_y(x: float, y: float, z: float, d: float, length: float) -> Any:
    return bd.Pos(x, y, z) * (bd.Rot(90, 0, 0) * bd.Cylinder(d / 2, length))


# ------------------------------------------------------------------------------------------------ gears
PRESSURE = math.radians(20)


def _inv(a: float) -> float:
    return math.tan(a) - a


def gear_outline(m: float, z: int, flank_points: int = 7) -> list[tuple[float, float]]:
    """The profile of a standard 20 degree involute spur gear, corner by corner, counter-clockwise from the +X axis."""
    r = m * z / 2
    rb, ra, rf = r * math.cos(PRESSURE), r + m, r - 1.25 * m
    r0 = max(rb, rf)

    def half(rho: float) -> float:        # half the angle one tooth spans at radius rho
        return math.pi / (2 * z) + _inv(PRESSURE) - _inv(math.acos(min(1.0, rb / rho)))

    def pt(rho: float, ang: float) -> tuple[float, float]:
        return (rho * math.cos(ang), rho * math.sin(ang))
    rhos = [r0 + (ra - r0) * i / (flank_points - 1) for i in range(flank_points)]
    pts: list[tuple[float, float]] = []
    for k in range(z):
        c = 2 * math.pi * k / z
        if r0 > rf + 1e-9:
            pts.append(pt(rf, c - half(r0)))
        pts += [pt(rho, c - half(rho)) for rho in rhos]
        pts.append(pt(ra, c))
        pts += [pt(rho, c + half(rho)) for rho in reversed(rhos)]
        if r0 > rf + 1e-9:
            pts.append(pt(rf, c + half(r0)))
        pts.append(pt(rf, c + math.pi / z))              # the middle of the gap, so the root stays round
    return pts


@builder("spur_gear")
def spur_gear(p: dict[str, Any]) -> Any:
    g = poly_prism(gear_outline(p["module"], p["teeth"]), p["thickness"])
    if p["bore"]:
        g = g - cyl(p["bore"], p["thickness"] + 2, -1)
    return g


@builder("gear_rack")
def gear_rack(p: dict[str, Any]) -> Any:
    m, n, base = p["module"], p["teeth"], p["base_height"]
    pitch = math.pi * m
    length, ht = n * pitch, 2.25 * m
    t20 = math.tan(PRESSURE)
    w_tip = pitch / 2 - 2 * m * t20
    w_root = pitch / 2 + 2 * 1.25 * m * t20
    top = [(0.0, base)]
    for k in range(n):
        xc = (k + 0.5) * pitch
        top += [(xc - w_root / 2, base), (xc - w_tip / 2, base + ht), (xc + w_tip / 2, base + ht), (xc + w_root / 2, base)]
    top.append((length, base))
    outline = [(0.0, 0.0), (length, 0.0)] + list(reversed(top))
    return _side_prism(outline, p["thickness"])


@builder("pulley")
def pulley(p: dict[str, Any]) -> Any:
    r, w, gd, tf = p["diameter"] / 2, p["width"], p["groove_depth"], p["flange_thickness"]
    s = spin_polygon([(0, 0), (r, 0), (r, tf), (r - gd, tf), (r - gd, w - tf), (r, w - tf), (r, w), (0, w)])
    if p["bore"]:
        s = s - cyl(p["bore"], w + 2, -1)
    return s


# ------------------------------------------------------------------------------------------------ threads
SWEEP_MODES = ((False, 0.2), (True, 0.2), (False, 0.6), (True, 0.6))      # (Frenet frame, how deep the tooth sits in the core)
MATCHED_MODES = ((True, 0.2),)


def thread_rod(diameter: float, pitch: float, length: float, grow: float = 0.0, modes: tuple = SWEEP_MODES) -> Any:
    """A rod with a 60 degree screw thread along its whole length, standing on z = 0. ``grow`` fattens the whole thing
    by that much all round, which is how a nut gets its looser matching thread."""
    depth = 0.6134 * pitch
    big_r = diameter / 2 + grow
    root = diameter / 2 - depth + grow
    base_half = min(0.4725 * pitch + 0.6 * grow, 0.45 * pitch)      # never touching the next turn: a sliver of flat root
    tip_half = 0.04 * pitch + 0.6 * grow
    z0 = -pitch
    path = bd.Helix(pitch, length + 2 * pitch, root - 0.01, center=(0, 0, z0))
    core = bd.Pos(0, 0, z0) * bd.Cylinder(root, length + 2 * pitch, align=(C, C, MIN))
    trim = block(diameter * 2 + 4 * grow + 4, diameter * 2 + 4 * grow + 4, length)
    # A helical sweep joined to a core is the kernel's most temperamental operation: for some sizes one sweep mode comes out
    # as two loose pieces where the other is fine. Each attempt is checked, so a bad one is never returned.
    for frenet, embed in modes:
        prof = bd.Face(bd.Wire.make_polygon(
            [bd.Vector(root - embed, 0, z0 - base_half), bd.Vector(big_r, 0, z0 - tip_half),
             bd.Vector(big_r, 0, z0 + tip_half), bd.Vector(root - embed, 0, z0 + base_half)], close=True))
        try:
            rod = (core + bd.sweep(prof, path=path, is_frenet=frenet)) & trim
        except Exception:
            continue
        if rod.is_valid and len(rod.solids()) == 1 and rod.volume > 0:
            return rod
    raise ShapeError("The thread would not build with these sizes. Try a slightly different width or pitch.")


# A PAIR of threads that must screw together (a hole step's printed thread and the threaded post; the catalogue bolt, its
# nut and the threaded rod) is built only with the Frenet sweep. Measured against the pinned kernel: the other sweep mode
# lets the tooth's profile turn slowly as it climbs, so an M8 post and its grown groove, both 12 mm long, overlap by 0.8
# mm3 (3.9 mm3 at 23 mm) where they must not touch at all; with the Frenet sweep they never overlap. The Frenet sweep in
# turn only builds when the rod's length is a whole number of turns plus at most about a quarter of one (16 of 16 lengths
# at each of these residues for M5, M6 and M8, plain and grown; 0 of 16 at 0.4 of a turn), so the length is rounded UP to
# one of them. Both callers can take a longer rod: the hole's runs further out of the part, the post's starts deeper in its
# base.
MATCHED_RESIDUES = (0.0, 0.25, 0.1)


def matched_thread(diameter: float, pitch: float, min_length: float, grow: float = 0.0) -> tuple[Any, float]:
    """-> (a rod of the matched kind, its length), the length being the shortest that builds and is at least ``min_length``.
    Its thread's phase is set by its base (z = 0), so two of them with their bases a whole number of turns apart mesh."""
    turns = math.floor(min_length / pitch + 1e-9)
    tried = []
    for k in (turns, turns + 1):
        for f in MATCHED_RESIDUES:
            length = (k + f) * pitch
            if length >= min_length - 1e-9:
                tried.append(length)
    for length in sorted(tried):
        try:
            return thread_rod(diameter, pitch, length, grow, modes=MATCHED_MODES), length
        except ShapeError:
            continue
    raise ShapeError("The thread would not build with these sizes. Try a slightly different length.")


def fitted_thread(diameter: float, pitch: float, length: float, grow: float = 0.0) -> Any:
    """A rod of the matched kind exactly ``length`` long: ``matched_thread`` rounds up to a length the sweep builds, and the
    extra is trimmed off the TOP, so the base (and with it the thread's phase) stays where the caller put it. The catalogue
    bolt, nut and threaded rod use this so a printed bolt screws into a printed nut without binding."""
    rod, built = matched_thread(diameter, pitch, length, grow)
    if built > length + 1e-6:
        span = diameter * 2 + 4 * grow + 4
        rod = rod & block(span, span, length)
        if not rod.is_valid or len(rod.solids()) != 1 or rod.volume <= 0:
            raise ShapeError("The thread would not build with these sizes. Try a slightly different length.")
    return rod


def _hex_across_flats(af: float, height: float) -> Any:
    return poly_prism(ngon_points(6, af / 2 / math.cos(math.pi / 6)), height)


@builder("threaded_rod")
def threaded_rod(p: dict[str, Any]) -> Any:
    return fitted_thread(p["diameter"], p["pitch"], p["length"])


@builder("bolt")
def bolt(p: dict[str, Any]) -> Any:
    d, length = p["diameter"], p["length"]
    head_h, af = 0.65 * d, 1.6 * d
    head = _hex_across_flats(af, head_h)
    if p["threaded"]:
        shank = fitted_thread(d, p["pitch"], length + 1.0)
        shank = bd.Pos(0, 0, head_h - 1.0) * shank
    else:
        shank = cyl(d, length + 1.0, head_h - 1.0)
    return head + shank


@builder("nut")
def nut(p: dict[str, Any]) -> Any:
    d = p["diameter"]
    h = 0.8 * d
    body = _hex_across_flats(1.6 * d, h)
    # The matched kind, like the bolt's, so the two mesh along their whole length. Rounded up, it only runs further out of
    # the top of the nut, which cuts nothing more.
    cutter = bd.Pos(0, 0, -1.0) * matched_thread(d, p["pitch"], h + 2.0, grow=p["fit"])[0]
    return body - cutter


def post_thread_base(p: dict[str, Any]) -> float:
    """Where a threaded post's thread rod starts (z, in the post's own frame): its thread's phase is set there."""
    from ..holes import THREAD_PITCH, nominal
    from .defs_mech import post_size
    return p["base_height"] - _post_sink(nominal(post_size(p)), THREAD_PITCH[post_size(p)], p)


def _post_sink(d: float, pitch: float, p: dict[str, Any]) -> float:
    """How far below the top of the base the post's thread rod starts: at least 1 mm into a base (so the two join solidly),
    and as much more as rounds the rod to a length the matched sweep builds."""
    want = p["thread_length"] + (1.0 if p["base_height"] else 0.0)
    _rod, length = matched_thread(d, pitch, want)
    return length - p["thread_length"]


@builder("threaded_post")
def threaded_post(p: dict[str, Any]) -> Any:
    """The catalogue's own thread at its nominal size, so it fits a hole step's 'printed thread' (the same thread grown by
    holes.THREAD_CLEARANCE), on a round base, with a 45 degree chamfer at the tip so it finds the hole's lead-in."""
    from ..holes import THREAD_PITCH, nominal
    from .defs_mech import POST_TIP, post_size
    size = post_size(p)
    d, pitch, length, bh = nominal(size), THREAD_PITCH[size], p["thread_length"], p["base_height"]
    want = length + (1.0 if bh else 0.0)
    rod, top = matched_thread(d, pitch, want)
    sink = top - length
    root = d / 2 - 0.6134 * pitch
    tip = root + POST_TIP * 0.6134 * pitch          # radius at the very tip: part-way up the flank
    limiter = bd.Cone(tip + top, tip, top, align=(C, C, MIN))      # 45 degrees: radius grows 1 mm per mm below the tip
    post = bd.Pos(0, 0, bh - sink) * (rod & limiter)
    if bh:
        post = cyl(p["base_diameter"], bh) + post
    elif sink > 1e-6:
        post = post & block(2 * d, 2 * d, length)                  # no base: the rod's extra length is trimmed off at z = 0
    if not post.is_valid or len(post.solids()) != 1:
        raise ShapeError("The threaded post would not build with these sizes. Try a slightly different length.")
    return post


# ------------------------------------------------------------------------------------------------ posts and rings
@builder("standoff")
def standoff(p: dict[str, Any]) -> Any:
    d, h = p["outer_diameter"], p["height"]
    s = cyl(d, h) if p["shape"] == "round" else _hex_across_flats(d, h)
    if p["hole_diameter"]:
        s = s - cyl(p["hole_diameter"], h + 2, -1)
    return s


@builder("flanged_bushing")
def flanged_bushing(p: dict[str, Any]) -> Any:
    ft, bl = p["flange_thickness"], p["body_length"]
    s = cyl(p["flange_diameter"], ft) + cyl(p["body_diameter"], bl + ft)
    return s - cyl(p["bore"], bl + ft + 2, -1)


@builder("flange")
def flange(p: dict[str, Any]) -> Any:
    t = p["thickness"]
    s = cyl(p["diameter"], t)
    if p["bore"]:
        s = s - cyl(p["bore"], t + 2, -1)
    for k in range(p["bolt_count"]):
        a = 2 * math.pi * k / p["bolt_count"]
        s = s - bd.Pos(p["bolt_circle"] / 2 * math.cos(a), p["bolt_circle"] / 2 * math.sin(a), -1) * bd.Cylinder(
            p["bolt_hole"] / 2, t + 2, align=(C, C, MIN))
    return s


@builder("bearing_seat")
def bearing_seat(p: dict[str, Any]) -> Any:
    bore, outer, width, _ = BEARINGS[p["bearing"]]
    pocket = outer + p["fit"]
    floor = p["floor"]
    total = width + floor
    s = cyl(outer + 2 * p["wall"], total)
    s = s - cyl(pocket, width + 1, floor)
    return s - cyl(bore + 2.0, floor + 2, -1)


@builder("shaft_coupler")
def shaft_coupler(p: dict[str, Any]) -> Any:
    od, length = p["outer_diameter"], p["length"]
    s = cyl(od, length)
    s = s - cyl(p["bore_a"], length / 2 + 0.5, -0.5) - cyl(p["bore_b"], length / 2 + 0.5, length / 2)
    if p["set_screws"]:
        for z in (length / 4, 3 * length / 4):
            s = s - _hole_x(od / 4 + 0.5, 0, z, 3.2, od / 2 + 1)
    return s


# ------------------------------------------------------------------------------------------------ brackets
@builder("l_bracket")
def l_bracket(p: dict[str, Any]) -> Any:
    a, b, t, w, n, hd = p["leg_a"], p["leg_b"], p["thickness"], p["width"], p["hole_count"], p["hole_diameter"]
    s = _side_prism([(0, 0), (a, 0), (a, t), (t, t), (t, b), (0, b)], w)         # y runs from -w to 0
    if p["gusset"]:
        g = _side_prism([(t - 0.01, t - 0.01), (0.75 * a, t - 0.01), (t - 0.01, 0.75 * b)], t)
        s = s + bd.Pos(0, -w / 2 + t / 2, 0) * g
    for i in range(n):
        x = t + (a - t) * (i + 0.5) / n
        z = t + (b - t) * (i + 0.5) / n
        s = s - bd.Pos(x, -w / 2, -1) * bd.Cylinder(hd / 2, t + 2, align=(C, C, MIN))
        s = s - _hole_x(t / 2, -w / 2, z, hd, t + 2)
    return s


@builder("pipe_clamp")
def pipe_clamp(p: dict[str, Any]) -> Any:
    r, t, e, hd = p["pipe_diameter"] / 2, p["thickness"], p["ear_length"], p["hole_diameter"]
    ring = bd.Circle(r + t) - bd.Circle(r)
    lower = ring - bd.Pos(0, (r + t) / 2 + 0.005, 0) * bd.Rectangle(2 * (r + t) + 2, r + t + 0.01)
    ear_l = bd.Pos(-(r + t / 2 + e / 2), -t / 2, 0) * bd.Rectangle(e + t, t)
    ear_r = bd.Pos((r + t / 2 + e / 2), -t / 2, 0) * bd.Rectangle(e + t, t)
    s = bd.extrude(lower + ear_l + ear_r, p["strap_width"])
    for sign in (-1, 1):
        s = s - _hole_y(sign * (r + t + e / 2), -t / 2, p["strap_width"] / 2, hd, t + 2)
    return s


@builder("mounting_plate")
def mounting_plate(p: dict[str, Any]) -> Any:
    w, d, t, m, hd = p["width"], p["depth"], p["thickness"], p["margin"], p["hole_diameter"]
    s = rrect_prism(w, d, p["corner_radius"], t)
    cols, rows = p["columns"], p["rows"]
    for i in range(cols):
        x = 0.0 if cols == 1 else -w / 2 + m + i * (w - 2 * m) / (cols - 1)
        for j in range(rows):
            y = 0.0 if rows == 1 else -d / 2 + m + j * (d - 2 * m) / (rows - 1)
            s = s - bd.Pos(x, y, -1) * bd.Cylinder(hd / 2, t + 2, align=(C, C, MIN))
    return s


@builder("nema_plate")
def nema_plate(p: dict[str, Any]) -> Any:
    body, spacing, boss, screw, _ = NEMA[p["motor"]]
    side, t = body + 2 * p["margin"], p["thickness"]
    s = rrect_prism(side, side, p["corner_radius"], t) - cyl(boss + p["clearance"] * 2, t + 2, -1)
    for sx in (-1, 1):
        for sy in (-1, 1):
            s = s - bd.Pos(sx * spacing / 2, sy * spacing / 2, -1) * bd.Cylinder(screw / 2, t + 2, align=(C, C, MIN))
    return s


@builder("hinge_leaf")
def hinge_leaf(p: dict[str, Any]) -> Any:
    w, length, t, db, pin, k, gap = (p["leaf_width"], p["length"], p["thickness"], p["barrel_diameter"],
                                     p["pin_diameter"], p["knuckles"], p["gap"])
    mine = 0 if p["side"] == "a" else 1
    kl = (length - (k - 1) * gap) / k
    rb = db / 2
    plate = block(w, length, t, (w / 2, length / 2, 0))
    spans = [(i * (kl + gap), i * (kl + gap) + kl, i % 2 == mine) for i in range(k)]
    for y0, y1, is_mine in spans:
        if not is_mine:                                 # clear the plate where the other half's knuckle swings
            plate = plate - block(rb + gap + 1, (y1 - y0) + 2 * gap, t + 2, ((rb + gap - 1) / 2, (y0 + y1) / 2, -1))
    s = plate
    for y0, y1, is_mine in spans:
        if is_mine:
            s = s + bd.Pos(0, (y0 + y1) / 2, rb) * (bd.Rot(90, 0, 0) * bd.Cylinder(rb, y1 - y0))
    s = s - bd.Pos(0, length / 2, rb) * (bd.Rot(90, 0, 0) * bd.Cylinder(pin / 2, length + 2))
    n = p["screw_holes"]
    x_start = rb + gap
    for i in range(n):
        s = s - bd.Pos(x_start + (w - x_start) / 2, length * (i + 0.5) / n, -1) * bd.Cylinder(
            p["screw_diameter"] / 2, t + 2, align=(C, C, MIN))
    return s


@builder("cable_clip")
def cable_clip(p: dict[str, Any]) -> Any:
    d, wall, width, tab, bt = p["cable_diameter"], p["wall"], p["width"], p["tab_length"], p["base_thickness"]
    r_in = d / 2
    r_out = r_in + wall
    zc = bt + r_out - min(0.5 * wall, 0.5 * bt)         # the ring sits into the base a little, so they are one piece
    total = 2 * (r_out + tab)
    ring = bd.Pos(0, zc, 0) * (bd.Circle(r_out) - bd.Circle(r_in))
    base = bd.Pos(0, bt / 2, 0) * bd.Rectangle(total, bt)
    opening = bd.Pos(0, zc + r_out / 2 + 0.01, 0) * bd.Rectangle(0.72 * d, r_out + 0.02)
    prof = ring + base - opening
    s = bd.Rot(90, 0, 0) * bd.extrude(prof, width)       # (x, y-as-up) becomes (x, z); the width runs along -Y
    if p["screw_holes"]:
        for sign in (-1, 1):
            s = s - bd.Pos(sign * (r_out + tab / 2), -width / 2, -1) * bd.Cylinder(p["hole_diameter"] / 2, bt + 2, align=(C, C, MIN))
    return s


# ------------------------------------------------------------------------------------------------ rotating parts
@builder("knob")
def knob(p: dict[str, Any]) -> Any:
    d, h, n = p["diameter"], p["height"], p["grips"]
    r = d / 2
    s = cyl(d, h)
    if n:
        g = min(0.09 * d, 0.4 * math.pi * d / n)
        for k in range(n):
            a = 2 * math.pi * k / n
            s = s - bd.Pos((r + 0.25 * g) * math.cos(a), (r + 0.25 * g) * math.sin(a), -1) * bd.Cylinder(g, h + 2, align=(C, C, MIN))
    if p["bore"]:
        hole = cyl(p["bore"], h + 2, -1)
        if p["d_flat"]:
            hole = hole - bd.Pos(0.8 * p["bore"] / 2 + 5, 0, -2) * bd.Box(10, p["bore"] + 2, h + 4, align=(C, C, MIN))
        s = s - hole
    return s


@builder("wheel")
def wheel(p: dict[str, Any]) -> Any:
    d, w, hub, bore, n, rim = p["diameter"], p["width"], p["hub_diameter"], p["bore"], p["spokes"], p["rim"]
    s = cyl(d, w) - cyl(bore, w + 2, -1)
    if n:
        r_hub, r_in = hub / 2, d / 2 - rim
        rm = (r_hub + r_in) / 2
        dw = min(r_in - r_hub - 3, 2 * rm * math.sin(math.pi / n) - 3)
        for k in range(n):
            a = 2 * math.pi * (k + 0.5) / n
            s = s - bd.Pos(rm * math.cos(a), rm * math.sin(a), -1) * bd.Cylinder(dw / 2, w + 2, align=(C, C, MIN))
    return s
