"""Turned shapes (vases, bowls, bottles) and containers (trays, planters, mugs, lids). Declarations only."""
from __future__ import annotations

import math

from .model import B, C, I, N, Shape, fmt

TURNED = "turned"
CONTAINERS = "containers"


def _vase(p):
    w, big, rn, rl = p["wall"], p["belly_diameter"], p["neck_diameter"], p["lip_diameter"]
    if rn < 2 * w + 4 or rl < 2 * w + 4:
        return f"a {fmt(w)} mm wall leaves no opening in a neck or rim this narrow. Make the wall thinner or the neck wider."
    if rn > big - 2 * w - 4:
        return f"the neck ({fmt(rn)} mm) is too wide for a {fmt(big)} mm belly with {fmt(w)} mm walls."
    if p["lip_height"] > p["neck_height"]:
        return "the flared rim cannot be taller than the neck."
    if big < 2 * w + 8:
        return f"a {fmt(w)} mm wall leaves no hollow in a {fmt(big)} mm belly."
    return None


def _bowl(p):
    if p["foot_diameter"] > 0.9 * p["diameter"]:
        return "the foot cannot be wider than 90% of the bowl."
    if 2 * p["wall"] >= p["height"] or 2 * p["wall"] + 4 >= p["foot_diameter"]:
        return f"a {fmt(p['wall'])} mm wall is too thick for a bowl this size."
    return None


def _bottle(p):
    w = p["wall"]
    if p["neck_diameter"] >= p["body_diameter"]:
        return "the neck must be narrower than the body."
    if p["neck_diameter"] < 2 * w + 3:
        return f"a {fmt(w)} mm wall leaves no opening in a {fmt(p['neck_diameter'])} mm neck."
    return None


def _funnel(p):
    w = p["wall"]
    if p["spout_diameter"] >= p["top_diameter"]:
        return "the spout must be narrower than the top."
    if p["spout_diameter"] < 2 * w + 2:
        return f"a {fmt(w)} mm wall leaves no opening in a {fmt(p['spout_diameter'])} mm spout."
    if p["spout_length"] >= p["height"] - 5:
        return "the spout must be shorter than the whole funnel, with room left for the cone."
    return None


def _shade(p):
    w = p["wall"]
    if min(p["top_diameter"], p["bottom_diameter"]) < 2 * w + 4:
        return f"a {fmt(w)} mm wall leaves no opening at the narrow end."
    return None


def _bead(p):
    if p["hole_diameter"] >= p["diameter"] - 1.5:
        return f"a {fmt(p['hole_diameter'])} mm hole leaves almost nothing of a {fmt(p['diameter'])} mm bead."
    return None


def _tray(p):
    w, d, h, t, f, c = p["width"], p["depth"], p["height"], p["wall"], p["floor"], p["corner_radius"]
    cols, rows = p["columns"], p["rows"]
    if f >= h:
        return f"the floor ({fmt(f)} mm) is as thick as the tray is tall ({fmt(h)} mm)."
    if c * 2 > min(w, d):
        return f"the corner rounding ({fmt(c)} mm) is too big for a {fmt(w)} x {fmt(d)} mm tray."
    cell_x = (w - 2 * t - (cols - 1) * t) / cols
    cell_y = (d - 2 * t - (rows - 1) * t) / rows
    if min(cell_x, cell_y) < 4:
        return (f"{cols} x {rows} compartments with {fmt(t)} mm walls leave each one only "
                f"{fmt(round(max(min(cell_x, cell_y), 0), 1))} mm across. Use fewer, or a bigger tray.")
    return None


def _pot(p):
    w, f, h = p["wall"], p["floor"], p["height"]
    top, bottom = p["diameter"], p["diameter"] * p["bottom_percent"] / 100.0
    n = p["sides"]
    if n in (1, 2):
        return f"a pot needs 0 (round) or between 3 and 12 sides, not {n}."
    k = 1.0 / math.cos(math.pi / n) if n >= 3 else 1.0
    r_in_floor = (bottom / 2 + (top / 2 - bottom / 2) * f / h) - w * k
    if r_in_floor < 2.0:
        return f"a {fmt(w)} mm wall leaves no room inside at the bottom of the pot."
    if f >= h:
        return f"the floor ({fmt(f)} mm) is as thick as the pot is tall ({fmt(h)} mm)."
    if p["drain"] and p["drain_hole"] > 2 * r_in_floor - 2:
        return f"a {fmt(p['drain_hole'])} mm drainage hole does not fit in the floor."
    return None


def _cup(p):
    if p["wall"] * 2 >= p["diameter"] - 4:
        return f"a {fmt(p['wall'])} mm wall leaves no room inside a {fmt(p['diameter'])} mm cup."
    if p["handle"] and p["handle_thickness"] > 0.2 * p["height"]:
        return f"the handle ({fmt(p['handle_thickness'])} mm) is too thick for a cup only {fmt(p['height'])} mm tall."
    return None


def _box_lid(p):
    w, d, tw, cl, lw, r = p["width"], p["depth"], p["tray_wall"], p["clearance"], p["lip_wall"], p["corner_radius"]
    inner = min(w, d) - 2 * tw - 2 * cl - 2 * lw
    if inner < 4:
        return f"with these walls the lip leaves only {fmt(round(max(inner, 0), 1))} mm in the middle. Make the lid bigger or the walls thinner."
    if r * 2 > min(w, d):
        return f"the corner rounding ({fmt(r)} mm) is too big for the lid."
    return None


def _round_lid(p):
    if p["diameter"] - 2 * p["wall"] - 2 * p["clearance"] - 2 * p["lip_wall"] < 4:
        return "with these walls the lip leaves almost nothing in the middle."
    return None


SHAPES = [
    Shape("vase", "Vase (round belly)", TURNED, "A bud vase: a round belly, a neck and a flared rim, hollow inside.",
          (N("belly_diameter", "width of the round belly", 20, 250, 90, group="Size"),
           N("neck_diameter", "width of the neck", 8, 150, 35, group="Size"),
           N("neck_height", "height of the neck above the belly", 5, 200, 50, group="Size"),
           N("lip_diameter", "width across the rim", 8, 200, 50, group="Size"),
           N("lip_height", "height of the flared rim", 2, 50, 15, group="Shape"),
           N("wall", "wall thickness", 0.8, 10, 2.5, group="Walls")),
          keywords="flower jar urn pot bottle decoration curved bud vessel", check=_vase),
    Shape("bowl", "Bowl", TURNED, "A round bowl with a flat foot to stand on.",
          (N("diameter", "width across the rim", 30, 300, 120, group="Size"),
           N("height", "height", 15, 200, 50, group="Size"),
           N("foot_diameter", "width of the foot", 10, 150, 45, group="Size"),
           N("wall", "wall thickness", 0.8, 10, 2.5, group="Walls")),
          keywords="dish basin salad fruit bowl dish plate", check=_bowl),
    Shape("bottle", "Bottle", TURNED, "A bottle with a smooth shoulder and a straight neck.",
          (N("height", "height", 30, 300, 140, group="Size"),
           N("body_diameter", "width of the body", 20, 200, 60, group="Size"),
           N("neck_diameter", "width of the neck", 8, 100, 24, group="Size"),
           N("neck_percent", "neck height as a share of the whole", 10, 50, 25, unit="%", group="Shape"),
           N("wall", "wall thickness", 0.8, 6, 2, group="Walls")),
          keywords="flask jug carafe decanter vial", check=_bottle),
    Shape("funnel", "Funnel", TURNED, "A cone that narrows to a spout, open at both ends.",
          (N("top_diameter", "width across the top", 20, 200, 70, group="Size"),
           N("spout_diameter", "width of the spout", 4, 100, 10, group="Size"),
           N("height", "overall height", 20, 200, 50, group="Size"),
           N("spout_length", "length of the straight spout", 5, 100, 15, group="Size"),
           N("wall", "wall thickness", 0.8, 5, 1.6, group="Walls")),
          keywords="pour cone filler", check=_funnel),
    Shape("lamp_shade", "Lamp shade (cone shell)", TURNED, "A hollow cone open at both ends, for a lamp or a light.",
          (N("top_diameter", "width at the top", 20, 300, 60, group="Size"),
           N("bottom_diameter", "width at the bottom", 20, 300, 140, group="Size"),
           N("height", "height", 20, 300, 90, group="Size"),
           N("wall", "wall thickness", 0.8, 6, 1.6, group="Walls")),
          keywords="lampshade cone shell cover light pendant", check=_shade),
    Shape("egg", "Egg", TURNED, "An egg, wide at one end and narrower at the other.",
          (N("height", "height", 10, 300, 60, group="Size"),
           N("width", "width", 8, 250, 45, group="Size"),
           N("taper", "how pointed the top is", 0, 60, 25, unit="%", group="Shape"),
           B("flat_base", "flat spot on the bottom", True, group="Finish")),
          keywords="easter oval ovoid"),
    Shape("bead", "Bead", TURNED, "A ball with a hole through it, flattened top and bottom so it prints.",
          (N("diameter", "width", 4, 100, 20, group="Size"),
           N("hole_diameter", "hole width", 1, 50, 4, group="Size")),
          keywords="ball charm pendant beaded bracelet necklace hole", check=_bead),
]

CONTAINER_SHAPES = [
    Shape("tray", "Tray (with compartments)", CONTAINERS, "An open tray. Split it into compartments to sort small things.",
          (N("width", "width", 20, 300, 100, group="Size"),
           N("depth", "depth", 20, 300, 70, group="Size"),
           N("height", "height", 5, 150, 25, group="Size"),
           N("wall", "wall thickness", 0.8, 10, 1.6, group="Walls"),
           N("floor", "floor thickness", 0.8, 10, 1.6, group="Walls"),
           N("corner_radius", "rounded corners", 0, 40, 4, group="Finish"),
           I("columns", "compartments across", 1, 10, 1, group="Compartments"),
           I("rows", "compartments back to front", 1, 10, 1, group="Compartments")),
          keywords="organiser organizer drawer sorter box dish tidy compartment divider", check=_tray),
    Shape("pot", "Planter or pot", CONTAINERS, "A round or many-sided pot, straight or tapering, with an optional drainage hole.",
          (N("diameter", "width across the top", 10, 300, 80, group="Size"),
           N("bottom_percent", "width at the bottom as a share of the top", 40, 100, 70, unit="%", group="Size"),
           N("height", "height", 10, 300, 80, group="Size"),
           I("sides", "number of sides (0 is round)", 0, 12, 0, group="Shape"),
           N("wall", "wall thickness", 0.8, 15, 2, group="Walls"),
           N("floor", "floor thickness", 0.8, 20, 3, group="Walls"),
           B("drain", "drainage hole in the floor", True, group="Drainage"),
           N("drain_hole", "drainage hole width", 3, 40, 8, when=("drain", True), group="Drainage")),
          keywords="planter plant flower succulent pen pencil holder cup vase cylinder", check=_pot),
    Shape("cup", "Cup or mug", CONTAINERS, "A cup with an optional handle.",
          (N("diameter", "width", 30, 150, 80, group="Size"),
           N("height", "height", 30, 200, 95, group="Size"),
           N("wall", "wall thickness", 1.2, 10, 3, group="Walls"),
           B("handle", "handle", True, group="Handle"),
           N("handle_thickness", "handle thickness", 6, 20, 10, when=("handle", True), group="Handle")),
          keywords="mug tumbler beaker coffee tea stein handle", check=_cup),
    Shape("box_lid", "Lid for a box or tray", CONTAINERS, "A flat lid with a lip that fits inside a rectangular box or tray.",
          (N("width", "width of the box it fits (outside)", 20, 300, 100, group="Size"),
           N("depth", "depth of the box it fits (outside)", 20, 300, 70, group="Size"),
           N("tray_wall", "wall thickness of that box", 0.8, 10, 1.6, group="Fit"),
           N("clearance", "gap so it slides in", 0, 1, 0.3, group="Fit"),
           N("plate_thickness", "thickness of the lid", 1.2, 10, 2.4, group="Lid"),
           N("lip_height", "height of the lip", 2, 20, 4, group="Lid"),
           N("lip_wall", "thickness of the lip", 0.8, 5, 1.6, group="Lid"),
           N("corner_radius", "rounded corners (match the box)", 0, 40, 4, group="Fit")),
          keywords="cover cap top lid box tray", check=_box_lid),
    Shape("round_lid", "Lid for a round pot or tube", CONTAINERS, "A flat lid with a lip that fits inside a round pot, jar or tube.",
          (N("diameter", "width of the pot it fits (outside)", 10, 300, 60, group="Size"),
           N("wall", "wall thickness of that pot", 0.8, 10, 2, group="Fit"),
           N("clearance", "gap so it slides in", 0, 1, 0.3, group="Fit"),
           N("plate_thickness", "thickness of the lid", 1.2, 10, 2.4, group="Lid"),
           N("lip_height", "height of the lip", 2, 20, 4, group="Lid"),
           N("lip_wall", "thickness of the lip", 0.8, 5, 1.6, group="Lid")),
          keywords="cover cap top lid jar pot tube round", check=_round_lid),
]
