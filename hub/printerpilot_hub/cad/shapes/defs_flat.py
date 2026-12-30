"""Flat outlines stood up into solids, and beams cut from a section. Declarations only (see model.py)."""
from __future__ import annotations

from .model import B, C, I, N, Shape, fmt

FLAT = "flat"
SECTIONS = "sections"

_T = N("thickness", "thickness (how tall it stands)", 0.6, 100, 5, group="Size")


def _slot(p):
    if p["width"] > p["length"]:
        return f"the slot cannot be wider ({fmt(p['width'])} mm) than it is long ({fmt(p['length'])} mm)."
    return None


def _ring(p):
    if p["hole_diameter"] >= p["outer_diameter"] - 1:
        return f"a {fmt(p['hole_diameter'])} mm hole leaves no ring in a {fmt(p['outer_diameter'])} mm disc."
    return None


def _angle(p):
    if p["thickness"] >= min(p["leg_a"], p["leg_b"]):
        return f"the thickness ({fmt(p['thickness'])} mm) must be less than both legs."
    return None


def _tee(p):
    if p["web"] >= p["width"]:
        return f"the stem ({fmt(p['web'])} mm) must be narrower than the top bar ({fmt(p['width'])} mm)."
    if p["flange"] >= p["height"]:
        return f"the bar ({fmt(p['flange'])} mm) must be thinner than the whole height ({fmt(p['height'])} mm)."
    return None


def _channel(p):
    if p["flange"] * 2 >= p["width"]:
        return f"two sides of {fmt(p['flange'])} mm leave no room in a {fmt(p['width'])} mm channel."
    if p["web"] >= p["height"]:
        return f"the floor ({fmt(p['web'])} mm) must be thinner than the whole height ({fmt(p['height'])} mm)."
    return None


def _ibeam(p):
    if p["web"] >= p["width"]:
        return f"the middle web ({fmt(p['web'])} mm) must be narrower than the flanges ({fmt(p['width'])} mm)."
    if p["flange"] * 2 >= p["height"]:
        return f"two flanges of {fmt(p['flange'])} mm leave no web in a {fmt(p['height'])} mm beam."
    return None


SHAPES = [
    Shape("ellipse", "Oval (ellipse)", FLAT, "A flat oval, stood up to any thickness.",
          (N("width", "width", 4, 300, 60, group="Size"), N("depth", "depth", 4, 300, 40, group="Size"), _T),
          keywords="oval ellipse egg plate disc"),
    Shape("star", "Star", FLAT, "A star with 3 to 16 points.",
          (I("points", "number of points", 3, 16, 5, group="Shape"),
           N("diameter", "width across the points", 10, 300, 60, group="Size"),
           N("inner_percent", "how deep the notches go (higher is blunter)", 20, 90, 45, unit="%", group="Shape"), _T),
          keywords="pentagram starburst sheriff badge christmas"),
    Shape("heart", "Heart", FLAT, "A heart, flat on the bed.",
          (N("width", "width", 10, 300, 50, group="Size"), _T), keywords="love valentine"),
    Shape("cross", "Cross (plus)", FLAT, "A plus sign with arms of equal length.",
          (N("size", "width and height", 10, 300, 50, group="Size"),
           N("arm_percent", "arm thickness as a share of the size", 15, 70, 35, unit="%", group="Shape"), _T),
          keywords="plus medical add first aid"),
    Shape("arrow", "Arrow", FLAT, "A flat arrow pointing right.",
          (N("length", "length", 20, 300, 80, group="Size"),
           N("width", "width of the head", 8, 150, 30, group="Size"),
           N("shaft_percent", "shaft thickness as a share of the head", 20, 80, 40, unit="%", group="Shape"), _T),
          keywords="pointer direction sign"),
    Shape("slot", "Slot (stadium)", FLAT, "A long shape with two round ends, like a running track.",
          (N("length", "length", 6, 300, 60, group="Size"), N("width", "width", 2, 150, 16, group="Size"), _T),
          keywords="stadium obround track pill capsule", check=_slot),
    Shape("ring", "Ring (washer)", FLAT, "A flat disc with a hole in the middle.",
          (N("outer_diameter", "width across the outside", 4, 300, 30, group="Size"),
           N("hole_diameter", "hole width", 1, 200, 10, group="Size"), _T),
          keywords="washer annulus spacer disc hole", check=_ring),
    Shape("teardrop", "Teardrop", FLAT, "A round shape drawn out to a point.",
          (N("diameter", "width of the round end", 6, 200, 40, group="Size"),
           N("tip_percent", "how far the point reaches beyond the round end", 20, 200, 60, unit="%", group="Shape"), _T),
          keywords="drop pin pointer water leaf"),
    Shape("sector", "Pie slice", FLAT, "A wedge cut from a disc, anywhere from a sliver to nearly the whole circle.",
          (N("diameter", "width of the whole circle", 10, 300, 60, group="Size"),
           N("angle", "angle of the slice", 10, 350, 90, unit="degrees", group="Shape"), _T),
          keywords="wedge sector fan quarter circle pacman"),
    Shape("trapezoid", "Trapezoid", FLAT, "Four sides with the top and bottom parallel.",
          (N("bottom_width", "width at the bottom", 4, 300, 60, group="Size"),
           N("top_width", "width at the top", 2, 300, 30, group="Size"),
           N("depth", "height of the shape", 4, 300, 30, group="Size"), _T),
          keywords="tapered wedge quadrilateral"),
    Shape("triangle", "Triangle", FLAT, "A triangle. Lean the tip over for a right-angle one.",
          (N("base", "width of the base", 4, 300, 50, group="Size"),
           N("height", "height", 4, 300, 40, group="Size"),
           N("lean", "lean of the tip (0 is centred, 100 is a right angle)", -100, 100, 0, unit="%", group="Shape"), _T),
          keywords="isosceles right angle pennant"),
    Shape("crescent", "Crescent moon", FLAT, "A crescent moon.",
          (N("diameter", "width of the full circle", 10, 300, 60, group="Size"),
           N("fatness", "how fat the crescent is", 15, 80, 45, unit="%", group="Shape"), _T),
          keywords="moon night lunar"),
]

SECTION_SHAPES = [
    Shape("angle", "Angle bar (L)", SECTIONS, "A bar with an L-shaped end, lying on its long side.",
          (N("leg_a", "width of the flat leg", 5, 300, 40, group="Size"),
           N("leg_b", "height of the upright leg", 5, 300, 40, group="Size"),
           N("thickness", "thickness of both legs", 1, 50, 4, group="Size"),
           N("length", "length", 5, 300, 60, group="Size")),
          keywords="l bracket angle iron corner profile section", check=_angle),
    Shape("tee", "T bar", SECTIONS, "A bar with a T-shaped end, standing on its crossbar.",
          (N("width", "width of the crossbar", 5, 300, 40, group="Size"),
           N("height", "overall height", 5, 300, 30, group="Size"),
           N("flange", "thickness of the crossbar", 1, 50, 4, group="Size"),
           N("web", "thickness of the stem", 1, 50, 4, group="Size"),
           N("length", "length", 5, 300, 60, group="Size")),
          keywords="t section profile beam tee", check=_tee),
    Shape("channel", "U channel", SECTIONS, "A bar with a U-shaped end, open at the top.",
          (N("width", "width", 5, 300, 30, group="Size"),
           N("height", "height of the sides", 5, 300, 20, group="Size"),
           N("flange", "thickness of the sides", 1, 50, 3, group="Size"),
           N("web", "thickness of the floor", 1, 50, 3, group="Size"),
           N("length", "length", 5, 300, 60, group="Size")),
          keywords="u channel gutter trough rail track c section", check=_channel),
    Shape("ibeam", "I beam", SECTIONS, "A bar with an I-shaped end, like a steel girder.",
          (N("width", "width of the flanges", 5, 300, 30, group="Size"),
           N("height", "overall height", 5, 300, 30, group="Size"),
           N("flange", "thickness of each flange", 1, 50, 4, group="Size"),
           N("web", "thickness of the middle web", 1, 50, 4, group="Size"),
           N("length", "length", 5, 300, 60, group="Size")),
          keywords="i beam girder h section joist profile", check=_ibeam),
    Shape("tslot", "T-slot rail (2020 style)", SECTIONS, "Aluminium-extrusion style rail with slots on all four sides.",
          (N("size", "width and height", 10, 60, 20, group="Size"),
           N("length", "length", 5, 300, 60, group="Size")),
          keywords="2020 aluminium extrusion v-slot rail profile frame 3030 4040"),
]
