"""Electronics enclosures and everyday objects. Declarations only (see model.py)."""
from __future__ import annotations

import math

from .model import B, C, I, N, Shape, fmt

ENCLOSURE = "enclosures"
HOME = "household"

CELLS = {                   # id: (diameter, length, label)
    "aaa": (10.5, 44.5, "AAA"),
    "aa": (14.5, 50.5, "AA"),
    "18650": (18.6, 65.2, "18650 lithium cell"),
    "21700": (21.7, 70.3, "21700 lithium cell"),
}

COOKIE_OUTLINES = (("circle", "Circle"), ("square", "Square"), ("hexagon", "Hexagon"), ("star", "Star"),
                   ("heart", "Heart"), ("cross", "Cross"), ("triangle", "Triangle"), ("flower", "Flower"),
                   ("teardrop", "Teardrop"))


def _box(p):
    w, d, h, t, f = p["width"], p["depth"], p["height"], p["wall"], p["floor"]
    if 2 * t >= min(w, d) - 4:
        return f"two walls of {fmt(t)} mm leave no room inside a {fmt(w)} x {fmt(d)} mm box."
    if f >= h - 3:
        return f"the floor ({fmt(f)} mm) leaves no room inside a box only {fmt(h)} mm tall."
    if p["corner_radius"] * 2 > min(w, d):
        return f"the corner rounding ({fmt(p['corner_radius'])} mm) is too big for this box."
    if p["posts"]:
        pd = p["post_diameter"]
        if min(w, d) - 2 * t < 2 * pd + 4:
            return f"the {fmt(pd)} mm screw posts do not fit inside this box. Make the box bigger or the posts smaller."
        if p["post_hole"] > pd - 1.6:
            return f"a {fmt(p['post_hole'])} mm hole leaves no wall in a {fmt(pd)} mm post."
    n = p["vent_slots"]
    if n and n * 5 > 0.6 * w:
        return f"{n} vent slots do not fit along a {fmt(w)} mm wall."
    if n and 0.4 * (h - f) < 4:
        return "the box is too short for vent slots."
    return None


def _vent(p):
    w, h, fr, sw = p["width"], p["height"], p["frame"], p["slot_width"]
    if w - 2 * fr < sw + 2 or h - 2 * fr < 4:
        return "the frame leaves no room for even one slot."
    return None


def _grommet(p):
    if p["cable_hole"] > p["panel_hole"] - 3.6:
        return f"a {fmt(p['cable_hole'])} mm cable hole leaves no wall in a grommet for a {fmt(p['panel_hole'])} mm panel hole."
    return None


def _battery(p):
    return None


def _tag(p):
    w, h, d, r = p["width"], p["height"], p["hole_diameter"], p["corner_radius"]
    if r * 2 > min(w, h):
        return f"the corner rounding ({fmt(r)} mm) is too big for a {fmt(w)} x {fmt(h)} mm tag."
    if d + 8 > h or d + 8 > w:
        return f"a {fmt(d)} mm hole does not fit on a {fmt(w)} x {fmt(h)} mm tag."
    return None


def _plate(p):
    w, h, r, rim = p["width"], p["height"], p["corner_radius"], p["rim_width"]
    if r * 2 > min(w, h):
        return f"the corner rounding ({fmt(r)} mm) is too big for a {fmt(w)} x {fmt(h)} mm plate."
    if rim * 2 >= min(w, h) - 4:
        return "the rim leaves no room in the middle."
    if p["screw_holes"]:
        hd = p["hole_diameter"]
        if hd + 4 > h:
            return f"a {fmt(hd)} mm screw hole does not fit on a plate {fmt(h)} mm tall."
        if hd + 2 * rim + 4 > w / 4:
            return "the screw holes would run into the rim or the middle of the plate."
    return None


def _coaster(p):
    if 2 * p["rim_width"] >= p["diameter"] - 10:
        return "the rim leaves no room in the middle."
    if p["sides"] in (1, 2):
        return f"a coaster needs 0 (round) or between 3 and 12 sides, not {p['sides']}."
    return None


def _soap(p):
    w, d, h, t, f, n, r = p["width"], p["depth"], p["height"], p["wall"], p["floor"], p["slots"], p["corner_radius"]
    if r * 2 > min(w, d):
        return f"the corner rounding ({fmt(r)} mm) is too big for this dish."
    if f >= h - 2:
        return f"the floor ({fmt(f)} mm) leaves no depth in a dish only {fmt(h)} mm tall."
    if 2 * t >= min(w, d) - 10:
        return "the walls leave no room inside."
    if n and (n * 3 + (n + 1) * 3) > w - 2 * t:
        return f"{n} drain slots do not fit across a dish {fmt(w)} mm wide."
    if n and d - 2 * t - 12 < 8:
        return "the dish is too shallow for drain slots."
    return None


def _cutter(p):
    return None


def _stand(p):
    return None


def _hook(p):
    if p["screw_holes"]:
        hd = p["hole_diameter"]
        if hd + 4 > p["plate_width"]:
            return f"a {fmt(hd)} mm screw hole does not fit on a plate {fmt(p['plate_width'])} mm wide."
        if p["plate_height"] - p["thickness"] < 2 * hd + 8:
            return "the plate is too short for the screw holes."
    if p["lip_height"] > p["plate_height"]:
        return "the lip cannot be longer than the plate."
    return None


def _handle(p):
    L, P, b = p["length"], p["projection"], p["bar_thickness"]
    if 2 * b >= L - 4:
        return f"two legs of {fmt(b)} mm leave no opening in a handle {fmt(L)} mm long."
    if b >= P - 4:
        return f"a {fmt(b)} mm bar leaves no room for fingers in a handle that sticks out {fmt(P)} mm."
    if p["screw_holes"] and p["screw_diameter"] + 4 > b:
        return f"a {fmt(p['screw_diameter'])} mm screw hole does not fit in a {fmt(b)} mm leg."
    return None


def _dice(p):
    size, rnd, pip = p["size"], p["rounding"] / 100.0 * p["size"], p["pip_percent"] / 100.0 * p["size"]
    if 0.25 * size - pip / 2 < rnd + 0.5:
        return "the dots are too big for this die, or its corners too round."
    return None


def _ring(p):
    return None


def _tealight(p):
    if p["pocket_diameter"] + 6 > p["outer_diameter"]:
        return f"a {fmt(p['pocket_diameter'])} mm pocket leaves no wall in a {fmt(p['outer_diameter'])} mm holder."
    if p["pocket_depth"] > p["height"] - 3:
        return f"a {fmt(p['pocket_depth'])} mm pocket leaves no floor in a holder only {fmt(p['height'])} mm tall."
    return None


ENCLOSURE_SHAPES = [
    Shape("project_box", "Project box (open top)", ENCLOSURE, "An open box for electronics, with screw posts in the corners and optional vent slots. Print a lid to match.",
          (N("width", "width", 30, 300, 80, group="Size"),
           N("depth", "depth", 30, 300, 60, group="Size"),
           N("height", "height", 15, 150, 30, group="Size"),
           N("wall", "wall thickness", 1.2, 6, 2, group="Walls"),
           N("floor", "floor thickness", 1.2, 6, 2, group="Walls"),
           N("corner_radius", "rounded corners", 0, 20, 3, group="Finish"),
           B("posts", "screw posts in the corners", True, "For screwing a lid down.", group="Screw posts"),
           N("post_diameter", "post width", 5, 12, 7, when=("posts", True), group="Screw posts"),
           N("post_hole", "screw hole width", 1.5, 5, 2.6, when=("posts", True), group="Screw posts"),
           I("vent_slots", "vent slots in the front and back (0 for none)", 0, 12, 0, group="Ventilation")),
          keywords="enclosure case housing electronics arduino raspberry pi esp32 pcb box shell", check=_box),
    Shape("vent_panel", "Vent panel (grille)", ENCLOSURE, "A flat panel with parallel slots, for airflow through a case or cover.",
          (N("width", "width", 20, 300, 60, group="Size"),
           N("height", "height", 20, 300, 40, group="Size"),
           N("thickness", "thickness", 1.5, 10, 2.4, group="Size"),
           N("frame", "solid frame around the slots", 2, 20, 5, group="Slots"),
           N("slot_width", "slot width", 1, 10, 2, group="Slots"),
           N("bar_width", "bar between slots", 1, 10, 2, group="Slots")),
          keywords="grille fan louvre louver air cooling vent filter cover", check=_vent),
    Shape("cable_grommet", "Cable grommet", ENCLOSURE, "A ring that snaps into a hole in a panel and protects a cable. Split it to fit over a plug.",
          (N("panel_hole", "width of the hole in the panel", 8, 80, 28, group="Fit"),
           N("panel_thickness", "thickness of the panel", 1, 10, 3, group="Fit"),
           N("cable_hole", "width of the cable opening", 3, 60, 16, group="Cable"),
           N("flange_overhang", "how far the outer lip reaches", 2, 15, 4, group="Cable"),
           B("split", "split it so a cable can be slipped in", False, group="Cable")),
          keywords="bushing wire pass-through panel hole desk cable management gland", check=_grommet),
    Shape("battery_holder", "Battery holder", ENCLOSURE, "An open tray that holds 1 to 8 cells side by side.",
          (C("cell", "battery", tuple((k, v[2]) for k, v in CELLS.items()), "aa", group="Battery"),
           I("count", "number of cells", 1, 8, 2, group="Battery"),
           N("wall", "wall thickness", 1.2, 4, 2, group="Walls"),
           N("fit", "extra room round each cell", 0, 1, 0.4, group="Battery")),
          keywords="aa aaa 18650 21700 cell pack power case tray", check=_battery),
]

SHAPES = [
    Shape("keychain_tag", "Keyring tag", HOME, "A tag with a hole for a keyring. Add lettering to it afterwards.",
          (N("width", "width", 20, 120, 50, group="Size"),
           N("height", "height", 12, 80, 25, group="Size"),
           N("thickness", "thickness", 1.2, 10, 3, group="Size"),
           N("corner_radius", "rounded corners", 0, 30, 6, group="Finish"),
           N("hole_diameter", "hole width", 3, 10, 5, group="Hole")),
          keywords="keyring keychain fob luggage tag label badge name", check=_tag),
    Shape("name_plate", "Name plate (sign)", HOME, "A flat sign with a raised rim and optional screw holes. Add lettering to it afterwards.",
          (N("width", "width", 30, 300, 120, group="Size"),
           N("height", "height", 15, 150, 40, group="Size"),
           N("thickness", "thickness", 2, 15, 4, group="Size"),
           N("corner_radius", "rounded corners", 0, 30, 3, group="Finish"),
           N("rim_width", "width of the raised rim (0 for none)", 0, 10, 2, group="Rim"),
           N("rim_height", "height of the rim", 0, 5, 1, group="Rim"),
           B("screw_holes", "screw holes at each end", True, group="Holes"),
           N("hole_diameter", "screw hole width", 2, 6, 3.5, when=("screw_holes", True), group="Holes")),
          keywords="sign plaque door desk label nameplate badge house number", check=_plate),
    Shape("coaster", "Coaster", HOME, "A drinks coaster with a raised rim to catch drips.",
          (N("diameter", "width across", 40, 150, 90, group="Size"),
           N("thickness", "thickness of the base", 2, 15, 4, group="Size"),
           N("rim_height", "height of the rim", 0, 5, 2, group="Rim"),
           N("rim_width", "width of the rim", 1, 6, 2.4, group="Rim"),
           I("sides", "number of sides (0 is round)", 0, 12, 0, group="Shape")),
          keywords="mat drink cup trivet pad table", check=_coaster),
    Shape("soap_dish", "Soap dish", HOME, "A shallow dish with drain slots in the floor.",
          (N("width", "width", 40, 200, 100, group="Size"),
           N("depth", "depth", 30, 120, 70, group="Size"),
           N("height", "height", 8, 40, 18, group="Size"),
           N("wall", "wall thickness", 1.2, 6, 2, group="Walls"),
           N("floor", "floor thickness", 1.6, 6, 3, group="Walls"),
           I("slots", "drain slots (0 for none)", 0, 12, 5, group="Drainage"),
           N("corner_radius", "rounded corners", 0, 30, 8, group="Finish")),
          keywords="dish tray bathroom sponge draining kitchen", check=_soap),
    Shape("cookie_cutter", "Cookie cutter", HOME, "A cutter in the outline you choose, with a flat rim to press on. Print it rim-down.",
          (C("outline", "outline", COOKIE_OUTLINES, "star", group="Shape"),
           N("size", "width across", 20, 150, 60, group="Size"),
           N("blade_height", "height of the blade", 8, 30, 15, group="Size"),
           N("wall", "blade thickness", 0.8, 2.4, 1.2, group="Size"),
           N("rim_width", "width of the pressing rim", 0, 10, 5, group="Rim")),
          keywords="biscuit pastry fondant stamp cutter baking shape", check=_cutter),
    Shape("phone_stand", "Phone or tablet stand", HOME, "A stand that props a phone or tablet at an angle.",
          (N("width", "width", 30, 150, 70, group="Size"),
           N("device_thickness", "thickness of your phone (with its case)", 4, 30, 12, group="Fit"),
           N("angle", "angle of the back", 50, 85, 68, unit="degrees", help="Higher is more upright.", group="Fit"),
           N("height", "height of the back", 30, 150, 60, group="Size"),
           N("lip_height", "height of the front lip", 5, 30, 12, group="Size"),
           N("base_thickness", "thickness of the base", 3, 15, 6, group="Size")),
          keywords="holder dock desk tablet ipad iphone android kindle", check=_stand),
    Shape("wall_hook", "Wall hook", HOME, "A hook on a flat plate, for coats, keys or bags. Print it lying flat.",
          (N("plate_width", "width of the plate", 10, 80, 25, group="Size"),
           N("plate_height", "height of the plate", 20, 120, 50, group="Size"),
           N("thickness", "thickness", 3, 15, 5, group="Size"),
           N("arm_length", "how far the hook sticks out", 8, 80, 30, group="Hook"),
           N("lip_height", "height of the upturned tip", 4, 50, 15, group="Hook"),
           B("screw_holes", "two screw holes in the plate", True, group="Holes"),
           N("hole_diameter", "screw hole width", 2, 8, 4, when=("screw_holes", True), group="Holes")),
          keywords="coat hanger peg bag key rack hat towel", check=_hook),
    Shape("cabinet_handle", "Cabinet handle", HOME, "A U-shaped pull handle for a drawer or door.",
          (N("length", "length", 30, 300, 100, group="Size"),
           N("projection", "how far it sticks out", 10, 50, 25, group="Size"),
           N("bar_thickness", "thickness of the bar", 6, 30, 12, group="Size"),
           N("depth", "depth (how deep from front to back)", 6, 30, 12, group="Size"),
           B("screw_holes", "screw holes in the ends of the legs", True, group="Holes"),
           N("screw_diameter", "screw hole width", 2, 8, 4, when=("screw_holes", True), group="Holes")),
          keywords="drawer pull knob door grip bar wardrobe", check=_handle),
    Shape("dice", "Dice (six-sided)", HOME, "A proper die, with dots in the right places: opposite faces add up to seven.",
          (N("size", "side length", 10, 60, 16, group="Size"),
           N("rounding", "how rounded the corners are", 4, 12, 10, unit="%", group="Finish"),
           N("pip_percent", "width of each dot as a share of the side", 8, 16, 14, unit="%", group="Dots")),
          keywords="die d6 game board casino gaming random", check=_dice),
    Shape("finger_ring", "Ring (jewellery)", HOME, "A finger ring or bangle: a plain band or a comfortable domed one.",
          (N("inner_diameter", "inside width (what it fits)", 12, 90, 18, help="A typical adult finger is 16 to 20 mm.", group="Size"),
           N("band_width", "width of the band", 2, 30, 6, group="Size"),
           N("thickness", "thickness of the band", 1, 6, 2, group="Size"),
           C("style", "style", (("flat", "flat band"), ("domed", "domed (comfort fit)")), "domed", group="Style")),
          keywords="band bangle bracelet jewelry jewellery wedding finger", check=_ring),
    Shape("tealight_holder", "Tealight holder", HOME, "A holder that a tealight candle sits in.",
          (N("outer_diameter", "width across the outside", 40, 120, 60, group="Size"),
           N("height", "height", 15, 80, 35, group="Size"),
           N("pocket_diameter", "width of the candle pocket", 20, 100, 39.5, help="A standard tealight is about 38 mm across.", group="Pocket"),
           N("pocket_depth", "depth of the pocket", 8, 25, 14, group="Pocket")),
          keywords="candle votive light lantern led diffuser", check=_tealight),
]
