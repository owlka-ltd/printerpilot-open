"""Mechanical parts: gears, fasteners, brackets, bearings and mounts. Declarations only (see model.py)."""
from __future__ import annotations

import math

from ..holes import THREAD_MAX_TURNS, THREAD_PITCH, THREAD_TURNS_TIMES_WIDTH, nominal
from .model import B, C, I, N, Shape, fmt

MECH = "mechanical"
MAX_MM = 300.0              # nothing in the catalogue is worth offering that no printer could ever hold

BEARINGS = {                # id: (bore, outer, width, label)
    "623": (3, 10, 4, "623 (3 x 10 x 4 mm)"),
    "624": (4, 13, 5, "624 (4 x 13 x 5 mm)"),
    "625": (5, 16, 5, "625 (5 x 16 x 5 mm)"),
    "608": (8, 22, 7, "608 skate bearing (8 x 22 x 7 mm)"),
    "6000": (10, 26, 8, "6000 (10 x 26 x 8 mm)"),
    "6200": (10, 30, 9, "6200 (10 x 30 x 9 mm)"),
    "6001": (12, 28, 8, "6001 (12 x 28 x 8 mm)"),
    "6202": (15, 35, 11, "6202 (15 x 35 x 11 mm)"),
    "lm8uu": (8, 15, 24, "LM8UU linear bearing (8 x 15 x 24 mm)"),
}

NEMA = {                    # id: (body side, hole spacing, boss diameter, screw hole, label)
    "nema11": (28.2, 23.0, 22.0, 2.7, "NEMA 11 (28 mm)"),
    "nema14": (35.2, 26.0, 22.0, 3.4, "NEMA 14 (35 mm)"),
    "nema17": (42.3, 31.0, 22.0, 3.4, "NEMA 17 (42 mm)"),
    "nema23": (56.4, 47.14, 38.1, 5.2, "NEMA 23 (57 mm)"),
    "nema34": (86.4, 69.6, 73.0, 6.6, "NEMA 34 (86 mm)"),
}


def _gear_dims(p):
    m, z = p["module"], p["teeth"]
    return m * z, m * (z - 2.5), m * (z + 2)          # pitch, root and outside diameters


def _spur_gear(p):
    pitch, root, outside = _gear_dims(p)
    if outside > MAX_MM:
        return f"a gear this big ({fmt(round(outside))} mm across) would not fit any printer. Use fewer teeth or a smaller tooth size."
    if p["bore"] and p["bore"] < 1:
        return "the shaft hole must be 0 (none) or at least 1 mm."
    if p["bore"] and p["bore"] > root - 2.4:
        return f"a {fmt(p['bore'])} mm shaft hole leaves too little gear: the root of the teeth is {fmt(round(root, 1))} mm across."
    return None


def _rack(p):
    if p["module"] * math.pi * p["teeth"] > MAX_MM:
        return "a rack this long would not fit any printer. Use fewer teeth or a smaller tooth size."
    return None


def _pulley(p):
    r, gd = p["diameter"] / 2, p["groove_depth"]
    if p["width"] < 2 * p["flange_thickness"] + 2:
        return "the two flanges leave no room for the groove."
    if p["bore"] and p["bore"] < 1:
        return "the shaft hole must be 0 (none) or at least 1 mm."
    if r - gd < p["bore"] / 2 + 2:
        return "the groove is too deep for this pulley and its shaft hole."
    return None


# THREAD_TURNS_TIMES_WIDTH (holes.py): a thread is the heaviest thing the kernel builds, this keeps a build to seconds


def _fastener(p):
    if p["pitch"] > p["diameter"] / 4:
        return f"a {fmt(p['pitch'])} mm thread pitch is too coarse for a {fmt(p['diameter'])} mm bolt."
    length = p.get("length")
    if length is not None and p.get("threaded", True):
        turns = length / p["pitch"]
        if turns > THREAD_MAX_TURNS or turns * p["diameter"] > THREAD_TURNS_TIMES_WIDTH:
            return (f"{fmt(round(turns))} turns of thread on a {fmt(p['diameter'])} mm bolt is more than I can build. "
                    "Use a shorter length or a coarser pitch.")
    return None


def _nut(p):
    why = _fastener(p)
    if why:
        return why
    if p["fit"] > 0.35 * p["pitch"]:
        return f"{fmt(p['fit'])} mm of extra room is too much for a {fmt(p['pitch'])} mm thread: it would open the thread out completely."
    return None


POST_TIP = 0.6      # mm, as a share of the thread's depth: how far the 45 degree tip chamfer reaches down the thread


def post_size(p) -> str:
    """The post's ISO size ("M8"): a catalogue choice value is lower case."""
    return p["size"].upper()


def _threaded_post(p):
    size = post_size(p)
    d, length = nominal(size), p["thread_length"]
    turns = (length + 1.0) / THREAD_PITCH[size] + 1           # + 1: the rod is rounded up to a length the sweep builds
    if turns > THREAD_MAX_TURNS or turns * d > THREAD_TURNS_TIMES_WIDTH:
        return f"{fmt(math.ceil(turns))} turns of {size} thread is more than I can build. Use a shorter thread."
    if p["base_height"] and p["base_diameter"] < d + 2:
        return f"the base must be at least {fmt(d + 2)} mm across to stand out round an {size} thread."
    return None


def _standoff(p):
    if p["hole_diameter"] and p["hole_diameter"] < 1:
        return "the hole must be 0 (none) or at least 1 mm."
    if p["hole_diameter"] > p["outer_diameter"] - 1.6:
        return f"a {fmt(p['hole_diameter'])} mm hole leaves no wall in a {fmt(p['outer_diameter'])} mm standoff."
    return None


def _bushing(p):
    if p["bore"] > p["body_diameter"] - 1.6:
        return f"a {fmt(p['bore'])} mm hole leaves no wall in a {fmt(p['body_diameter'])} mm body."
    if p["flange_diameter"] <= p["body_diameter"]:
        return "the flange must be wider than the body."
    return None


def _flange(p):
    D, bore, n, hd, bc = p["diameter"], p["bore"], p["bolt_count"], p["bolt_hole"], p["bolt_circle"]
    if bore and bore < 1:
        return "the centre hole must be 0 (none) or at least 1 mm."
    if bore >= D - 4:
        return "the centre hole leaves no flange."
    if n:
        if bc / 2 + hd / 2 + 2 > D / 2:
            return f"the bolt holes would break through the edge of a {fmt(D)} mm flange."
        if bc / 2 - hd / 2 < bore / 2 + 2:
            return "the bolt holes would run into the centre hole."
        if n > 1 and bc * math.sin(math.pi / n) < hd + 2:
            return f"{n} bolt holes of {fmt(hd)} mm do not fit round a {fmt(bc)} mm circle."
    return None


def _seat(p):
    return None


def _coupler(p):
    big = max(p["bore_a"], p["bore_b"])
    if p["outer_diameter"] < big + 4:
        return f"a {fmt(big)} mm hole needs an outside of at least {fmt(big + 4)} mm."
    return None


def _bracket(p):
    a, b, t, w, n, d = p["leg_a"], p["leg_b"], p["thickness"], p["width"], p["hole_count"], p["hole_diameter"]
    if t >= min(a, b):
        return f"the thickness ({fmt(t)} mm) must be less than both legs."
    if n and n * (d + 2) > min(a, b) - t:
        return f"{n} holes of {fmt(d)} mm do not fit along the shorter leg."
    if n and d + 2 > w:
        return f"a {fmt(d)} mm hole does not fit across a {fmt(w)} mm wide bracket."
    return None


def _clamp(p):
    if p["hole_diameter"] + 3 > p["ear_length"]:
        return f"a {fmt(p['hole_diameter'])} mm hole does not fit in an ear {fmt(p['ear_length'])} mm long."
    if p["hole_diameter"] + 2 > p["strap_width"]:
        return f"a {fmt(p['hole_diameter'])} mm hole does not fit across a {fmt(p['strap_width'])} mm strap."
    return None


def _plate(p):
    w, d, m, hd, c, r = p["width"], p["depth"], p["margin"], p["hole_diameter"], p["columns"], p["rows"]
    if m < hd / 2 + 2:
        return f"the holes would run off the edge: the margin must be at least {fmt(hd / 2 + 2)} mm for a {fmt(hd)} mm hole."
    if 2 * m >= min(w, d):
        return "the margins leave no room between the holes."
    if c > 1 and (w - 2 * m) / (c - 1) < hd + 2:
        return f"{c} columns of {fmt(hd)} mm holes do not fit across {fmt(w)} mm."
    if r > 1 and (d - 2 * m) / (r - 1) < hd + 2:
        return f"{r} rows of {fmt(hd)} mm holes do not fit across {fmt(d)} mm."
    if p["corner_radius"] * 2 > min(w, d):
        return "the corner rounding is too big for this plate."
    return None


def _nema(p):
    body = NEMA[p["motor"]][0]
    if p["corner_radius"] * 2 > body + 2 * p["margin"]:
        return "the corner rounding is too big for this plate."
    return None


def _hinge(p):
    w, length, t, db, pin, k, gap = (p["leaf_width"], p["length"], p["thickness"], p["barrel_diameter"], p["pin_diameter"],
                                     p["knuckles"], p["gap"])
    if pin > db - 2.4:
        return f"a {fmt(pin)} mm pin leaves no wall in a {fmt(db)} mm barrel."
    if t > db - 1:
        return f"the leaf ({fmt(t)} mm) cannot be thicker than the barrel ({fmt(db)} mm)."
    knuckle = (length - (k - 1) * gap) / k
    if knuckle < 3:
        return f"{k} knuckles with {fmt(gap)} mm gaps leave each only {fmt(round(max(knuckle, 0), 1))} mm long. Use fewer, or a longer hinge."
    if w < db / 2 + gap + 8:
        return "the leaf is too narrow to carry the barrel."
    if p["screw_holes"]:
        if p["screw_diameter"] + 4 > w - db / 2 - gap:
            return "the screw holes do not fit on the leaf."
        if p["screw_holes"] * (p["screw_diameter"] + 3) > length:
            return "the screw holes do not fit along the leaf."
    return None


def _clip(p):
    if p["screw_holes"] and p["hole_diameter"] + 2 > p["tab_length"]:
        return f"a {fmt(p['hole_diameter'])} mm screw hole does not fit in a {fmt(p['tab_length'])} mm tab."
    if p["screw_holes"] and p["hole_diameter"] + 2 > p["width"]:
        return f"a {fmt(p['hole_diameter'])} mm screw hole does not fit across a clip {fmt(p['width'])} mm wide."
    return None


def _knob(p):
    if p["bore"] and p["bore"] < 1:
        return "the shaft hole must be 0 (none) or at least 1 mm."
    if p["bore"] > p["diameter"] - 8:
        return "the shaft hole leaves too little knob around it."
    return None


def _wheel(p):
    D, rim, hub, bore, n = p["diameter"], p["rim"], p["hub_diameter"], p["bore"], p["spokes"]
    if hub + 2 * rim + 6 > D:
        return "the hub and rim leave no room between them."
    if bore >= hub - 2:
        return "the shaft hole leaves no hub."
    if n:
        rm = (hub / 2 + (D / 2 - rim)) / 2
        span = (D / 2 - rim) - hub / 2 - 3
        arc = 2 * rm * math.sin(math.pi / n) - 3
        if min(span, arc) < 3:
            return f"{n} spokes do not fit in this wheel. Use fewer, or make it bigger."
    return None


SHAPES = [
    Shape("spur_gear", "Spur gear", MECH, "A straight-cut gear with proper involute teeth. Two gears mesh when their tooth sizes match.",
          (N("module", "tooth size (module)", 0.5, 5, 2, step=0.25, help="Two gears only mesh if this is the same on both.", group="Teeth"),
           I("teeth", "number of teeth", 8, 80, 20, group="Teeth"),
           N("thickness", "thickness", 2, 60, 8, group="Size"),
           N("bore", "shaft hole width (0 for none)", 0, 60, 5, group="Shaft")),
          keywords="cog gearwheel pinion involute transmission drive", check=_spur_gear),
    Shape("gear_rack", "Gear rack", MECH, "A straight bar of teeth that a gear rolls along.",
          (N("module", "tooth size (module)", 0.5, 5, 2, step=0.25, help="Must match the gear it drives.", group="Teeth"),
           I("teeth", "number of teeth", 3, 40, 10, group="Teeth"),
           N("thickness", "thickness", 2, 60, 8, group="Size"),
           N("base_height", "height of the bar under the teeth", 2, 30, 6, group="Size")),
          keywords="linear gear toothed bar rail", check=_rack),
    Shape("pulley", "Pulley", MECH, "A grooved wheel with a flange on each side, for a belt or cord.",
          (N("diameter", "width across the flanges", 10, 200, 40, group="Size"),
           N("width", "overall width", 6, 60, 14, group="Size"),
           N("groove_depth", "depth of the groove", 1, 20, 4, group="Groove"),
           N("flange_thickness", "thickness of each flange", 1, 10, 2, group="Groove"),
           N("bore", "shaft hole width (0 for none)", 0, 60, 5, group="Shaft")),
          keywords="belt wheel sheave cord rope groove", check=_pulley),
    Shape("bolt", "Bolt (hex head)", MECH, "A hex-head bolt with a real screw thread. Printed head-down.",
          (N("diameter", "thread width", 5, 24, 8, group="Size"),
           N("length", "length under the head", 5, 50, 20, group="Size"),
           N("pitch", "thread pitch (distance between threads)", 0.7, 4, 1.25, step=0.05, group="Thread"),
           B("threaded", "cut the thread", True, "Off gives a smooth shank.", group="Thread")),
          keywords="screw fastener hex head cap metric m8 m6 m10", check=_fastener),
    Shape("nut", "Nut (hex)", MECH, "A hex nut with a matching screw thread, a little looser than the bolt so it turns when printed.",
          (N("diameter", "bolt it fits (thread width)", 5, 24, 8, group="Size"),
           N("pitch", "thread pitch", 0.7, 4, 1.25, step=0.05, group="Thread"),
           N("fit", "extra room so it turns", 0.1, 0.5, 0.2, step=0.05, group="Thread")),
          keywords="hex nut fastener metric screw thread m8", check=_nut),
    Shape("threaded_rod", "Threaded rod", MECH, "A rod with a screw thread along its whole length.",
          (N("diameter", "thread width", 5, 24, 8, group="Size"),
           N("length", "length", 5, 50, 20, group="Size"),
           N("pitch", "thread pitch", 0.7, 4, 1.25, step=0.05, group="Thread")),
          keywords="stud lead screw bolt screw thread rod studding", check=_fastener),
    Shape("threaded_post", "Threaded post (male thread)", MECH,
          "A post with a real screw thread that screws into a hole step's 'printed thread' of the same size.",
          (C("size", "thread size", tuple((k.lower(), f"{k} ({fmt(v)} mm pitch)") for k, v in THREAD_PITCH.items()), "m8",
             help="Match the hole's size. The hole is cut 0.2 mm looser all round, so the two turn when printed.",
             group="Thread"),
           N("thread_length", "length of the thread", 4, 30, 12, group="Thread"),
           N("base_diameter", "width of the base", 7, 60, 16, group="Base"),
           N("base_height", "height of the base (0 for none)", 0, 30, 5, group="Base")),
          keywords="male thread stud screw peg threaded post bolt knob printed thread m5 m6 m8", check=_threaded_post),
    Shape("standoff", "Standoff (spacer post)", MECH, "A post that holds a circuit board or panel off a surface.",
          (C("shape", "outside shape", (("round", "round"), ("hex", "hexagon")), "round", group="Shape"),
           N("outer_diameter", "width across the outside", 4, 40, 8, group="Size"),
           N("hole_diameter", "screw hole width (0 for none)", 0, 30, 3.2, group="Size"),
           N("height", "height", 2, 100, 10, group="Size")),
          keywords="spacer pillar post pcb circuit board raspberry pi arduino support", check=_standoff),
    Shape("flanged_bushing", "Flanged bushing", MECH, "A sleeve with a lip at one end that stops it sliding through a hole.",
          (N("bore", "hole width", 2, 40, 8, group="Size"),
           N("body_diameter", "width of the sleeve", 4, 60, 12, group="Size"),
           N("flange_diameter", "width of the lip", 8, 80, 18, group="Size"),
           N("body_length", "length of the sleeve", 2, 60, 10, group="Size"),
           N("flange_thickness", "thickness of the lip", 1, 10, 2, group="Size")),
          keywords="bush sleeve spacer washer grommet bearing collar", check=_bushing),
    Shape("flange", "Flange (bolt plate)", MECH, "A round plate with a centre hole and a ring of bolt holes.",
          (N("diameter", "width across", 20, 300, 80, group="Size"),
           N("thickness", "thickness", 2, 30, 6, group="Size"),
           N("bore", "centre hole width (0 for none)", 0, 200, 20, group="Size"),
           I("bolt_count", "number of bolt holes", 0, 12, 4, group="Bolts"),
           N("bolt_hole", "bolt hole width", 2, 20, 5, group="Bolts"),
           N("bolt_circle", "width of the circle the bolts sit on", 10, 280, 55, group="Bolts")),
          keywords="plate disc mounting pipe round bolt circle", check=_flange),
    Shape("bearing_seat", "Bearing seat", MECH, "A round collar with a pocket that a standard ball bearing presses into.",
          (C("bearing", "bearing", tuple((k, v[3]) for k, v in BEARINGS.items()), "608", group="Bearing"),
           N("wall", "wall around the bearing", 2, 12, 3, group="Size"),
           N("fit", "extra room in the pocket", 0, 0.6, 0.15, help="0.1 to 0.2 is a press fit for most printers.", group="Bearing"),
           N("floor", "thickness of the floor behind the bearing", 1, 10, 2, group="Size")),
          keywords="608 skate bearing pocket holder housing collar lm8uu linear", check=_seat),
    Shape("shaft_coupler", "Shaft coupler", MECH, "A tube with a different-size hole in each end, to join two shafts.",
          (N("bore_a", "hole width at one end", 2, 30, 5, group="Holes"),
           N("bore_b", "hole width at the other end", 2, 30, 8, group="Holes"),
           N("outer_diameter", "width across the outside", 8, 70, 22, group="Size"),
           N("length", "length", 10, 100, 30, group="Size"),
           B("set_screws", "holes for grub screws", True, group="Holes")),
          keywords="motor stepper joiner adapter sleeve connect shaft", check=_coupler),
    Shape("l_bracket", "L bracket", MECH, "A right-angle bracket to join two surfaces, with optional screw holes and a gusset.",
          (N("leg_a", "length of the flat leg", 10, 300, 40, group="Size"),
           N("leg_b", "height of the upright leg", 10, 300, 40, group="Size"),
           N("width", "width", 4, 200, 20, group="Size"),
           N("thickness", "thickness", 1.5, 20, 3, group="Size"),
           I("hole_count", "screw holes in each leg", 0, 4, 1, group="Holes"),
           N("hole_diameter", "screw hole width", 2, 12, 4.5, group="Holes"),
           B("gusset", "brace across the corner", False, group="Strength")),
          keywords="angle corner shelf brace support right angle square", check=_bracket),
    Shape("pipe_clamp", "Pipe clamp (saddle)", MECH, "A strap that holds a pipe, rod or tube against a wall. It has an ear with a screw hole on each side.",
          (N("pipe_diameter", "width of the pipe it holds", 4, 150, 25, group="Size"),
           N("strap_width", "width of the strap", 4, 60, 12, group="Size"),
           N("thickness", "thickness of the strap", 1.5, 10, 3, group="Size"),
           N("ear_length", "length of each ear", 6, 50, 14, group="Ears"),
           N("hole_diameter", "screw hole width", 2, 12, 4.5, group="Ears")),
          keywords="saddle strap holder bracket conduit tube rod clip clamp", check=_clamp),
    Shape("mounting_plate", "Mounting plate (hole grid)", MECH, "A flat plate with a grid of screw holes.",
          (N("width", "width", 10, 300, 80, group="Size"),
           N("depth", "depth", 10, 300, 60, group="Size"),
           N("thickness", "thickness", 1, 20, 4, group="Size"),
           I("columns", "holes across", 1, 8, 2, group="Holes"),
           I("rows", "holes back to front", 1, 8, 2, group="Holes"),
           N("hole_diameter", "hole width", 2, 12, 4, group="Holes"),
           N("margin", "distance from the edge to the first hole", 4, 40, 8, group="Holes"),
           N("corner_radius", "rounded corners", 0, 30, 4, group="Finish")),
          keywords="base plate board panel backplate screw holes grid", check=_plate),
    Shape("nema_plate", "Motor mounting plate", MECH, "A plate that bolts a stepper motor on: the right bolt pattern and centre hole for the size you pick.",
          (C("motor", "motor size", tuple((k, v[4]) for k, v in NEMA.items()), "nema17", group="Motor"),
           N("thickness", "thickness", 2, 20, 5, group="Plate"),
           N("margin", "how far the plate reaches past the motor", 2, 30, 6, group="Plate"),
           N("clearance", "extra room round the motor boss", 0, 1, 0.3, group="Motor"),
           N("corner_radius", "rounded corners", 0, 20, 4, group="Finish")),
          keywords="stepper motor nema 17 23 14 11 34 bracket mount cnc 3d printer", check=_nema),
    Shape("hinge_leaf", "Hinge (one leaf)", MECH, "One half of a barrel hinge. Print side A and side B, then slide a pin through.",
          (C("side", "which half", (("a", "A"), ("b", "B")), "a", "The two halves have their knuckles on alternate positions.", group="Hinge"),
           N("leaf_width", "width of the flat leaf", 10, 100, 30, group="Size"),
           N("length", "length along the hinge", 15, 150, 45, group="Size"),
           N("thickness", "thickness of the leaf", 1.5, 10, 3, group="Size"),
           N("barrel_diameter", "width of the barrel", 5, 30, 9, group="Barrel"),
           N("pin_diameter", "pin hole width", 1.5, 10, 3.4, group="Barrel"),
           I("knuckles", "number of knuckles (both halves together)", 2, 9, 5, group="Barrel"),
           N("gap", "gap between knuckles", 0.2, 1, 0.4, group="Barrel"),
           I("screw_holes", "screw holes in the leaf", 0, 3, 2, group="Holes"),
           N("screw_diameter", "screw hole width", 2, 8, 3.5, group="Holes")),
          keywords="door lid box barrel pin pivot joint", check=_hinge),
    Shape("cable_clip", "Cable clip", MECH, "A clip that holds a cable or wire. Push it in from the top; screw the base down.",
          (N("cable_diameter", "width of the cable", 2, 30, 6, group="Size"),
           N("wall", "wall thickness", 1.2, 6, 2, group="Size"),
           N("width", "width (along the cable)", 6, 40, 10, group="Size"),
           N("tab_length", "length of each foot", 6, 30, 10, group="Base"),
           N("base_thickness", "thickness of the base", 1.5, 6, 2.4, group="Base"),
           B("screw_holes", "screw holes in the feet", True, group="Base"),
           N("hole_diameter", "screw hole width", 2, 6, 3.5, when=("screw_holes", True), group="Base")),
          keywords="wire holder organiser organizer cord management usb hose snap", check=_clip),
    Shape("knob", "Knob", MECH, "A round knob for a shaft, with a scalloped grip and an optional flat for a D-shaped shaft.",
          (N("diameter", "width", 10, 120, 35, group="Size"),
           N("height", "height", 5, 60, 18, group="Size"),
           I("grips", "number of grip scallops (0 for smooth)", 0, 24, 8, group="Grip"),
           N("bore", "shaft hole width (0 for none)", 0, 30, 6, group="Shaft"),
           B("d_flat", "flat on the shaft hole, for a D-shaped shaft", True, when=None, group="Shaft")),
          keywords="handle dial control potentiometer nob grip turn", check=_knob),
    Shape("wheel", "Wheel", MECH, "A wheel with a hub, a rim and optional spokes.",
          (N("diameter", "width across", 20, 200, 60, group="Size"),
           N("width", "width of the tyre", 4, 60, 12, group="Size"),
           N("hub_diameter", "width of the hub", 6, 60, 16, group="Hub"),
           N("bore", "axle hole width", 2, 40, 5, group="Hub"),
           I("spokes", "number of spokes (0 for a solid wheel)", 0, 12, 5, group="Spokes"),
           N("rim", "thickness of the rim", 2, 15, 4, group="Spokes")),
          keywords="castor caster roller tyre tire cog pulley spoke", check=_wheel),
]
