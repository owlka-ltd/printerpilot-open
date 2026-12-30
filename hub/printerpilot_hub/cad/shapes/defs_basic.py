"""Basic solids and polyhedra: the shapes every CAD app starts with. Declarations only (see model.py)."""
from __future__ import annotations

from .model import B, C, I, N, Shape, fmt

CATEGORY = "basic"
POLY = "polyhedra"


def _box(p):
    w, d, h, c, e = p["width"], p["depth"], p["height"], p["corner_radius"], p["edge_round"]
    if c * 2 > min(w, d):
        return f"the corner rounding ({fmt(c)} mm) is too big for a {fmt(w)} x {fmt(d)} mm box."
    if e > 0 and e * 2 >= min(w, d, h):
        return f"the edge rounding ({fmt(e)} mm) is too big for a box this size."
    if e > 0 and c > 0 and e > c:
        return f"the edge rounding ({fmt(e)} mm) cannot be bigger than the corner rounding ({fmt(c)} mm)."
    return None


def _cube(p):
    if p["edge_round"] * 2 >= p["size"]:
        return f"the edge rounding ({fmt(p['edge_round'])} mm) is too big for a {fmt(p['size'])} mm cube."
    return None


def _cylinder(p):
    e = p["edge_round"]
    if e > 0 and (e * 2 >= p["diameter"] or e * 2 >= p["height"]):
        return f"the edge rounding ({fmt(e)} mm) is too big for a cylinder {fmt(p['diameter'])} mm wide and {fmt(p['height'])} mm tall."
    return None


def _torus(p):
    if p["ring_thickness"] * 2 >= p["outer_diameter"] - 1:
        return (f"a ring {fmt(p['ring_thickness'])} mm thick leaves no hole in a {fmt(p['outer_diameter'])} mm ring. "
                "Make it thinner or the ring bigger.")
    return None


def _pyramid(p):
    if p["top_diameter"] >= p["base_diameter"]:
        return "the top must be narrower than the base (0 makes a point)."
    return None


def _tube(p):
    if p["wall"] * 2 >= p["outer_diameter"] - 0.8:
        return f"two walls of {fmt(p['wall'])} mm leave no hole in a {fmt(p['outer_diameter'])} mm tube."
    return None


def _square_tube(p):
    w, d, t, c = p["width"], p["depth"], p["wall"], p["corner_radius"]
    if t * 2 >= min(w, d) - 0.8:
        return f"two walls of {fmt(t)} mm leave no hole in a {fmt(w)} x {fmt(d)} mm tube."
    if c * 2 > min(w, d):
        return f"the corner rounding ({fmt(c)} mm) is too big for a {fmt(w)} x {fmt(d)} mm tube."
    return None


def _dome(p):
    if p["hollow"] and p["wall"] * 2 >= p["diameter"] - 0.8:
        return f"a {fmt(p['wall'])} mm wall leaves no hollow in a {fmt(p['diameter'])} mm dome."
    return None


def _gem(p):
    if p["culet_diameter"] >= p["diameter"] * (p["table_percent"] / 100.0):
        return "the flat on the bottom must be smaller than the flat on top."
    return None


SHAPES = [
    Shape("box", "Box", CATEGORY, "A solid block. Round the corners and edges as much as you like.",
          (N("width", "width (left to right)", 2, 300, 40, group="Size"),
           N("depth", "depth (front to back)", 2, 300, 30, group="Size"),
           N("height", "height", 1, 300, 20, group="Size"),
           N("corner_radius", "rounded upright corners", 0, 50, 0, group="Finish"),
           N("edge_round", "rounded top and bottom edges", 0, 20, 0, group="Finish")),
          keywords="cube block brick rectangle square cuboid slab", check=_box),
    Shape("cube", "Cube", CATEGORY, "A block with all sides the same.",
          (N("size", "side length", 2, 300, 30, group="Size"),
           N("edge_round", "rounded edges", 0, 15, 0, group="Finish")),
          keywords="square block dice die", check=_cube),
    Shape("cylinder", "Cylinder", CATEGORY, "A round post, disc or rod.",
          (N("diameter", "width across", 2, 300, 30, group="Size"),
           N("height", "height", 1, 300, 20, group="Size"),
           N("edge_round", "rounded top and bottom edges", 0, 15, 0, group="Finish")),
          keywords="round post disc rod column puck circle", check=_cylinder),
    Shape("sphere", "Sphere", CATEGORY, "A ball. It gets a small flat spot so it stays put on the print bed.",
          (N("diameter", "width across", 4, 300, 40, group="Size"),
           B("flat_base", "flat spot on the bottom", True, "Without it a ball touches the bed at a single point.", group="Finish")),
          keywords="ball globe orb round"),
    Shape("cone", "Cone", CATEGORY, "A cone, or a cone with the tip cut off.",
          (N("bottom_diameter", "width at the bottom", 2, 300, 40, group="Size"),
           N("top_diameter", "width at the top (0 is a point)", 0, 300, 0, group="Size"),
           N("height", "height", 1, 300, 40, group="Size")),
          keywords="funnel taper frustum point traffic cone"),
    Shape("torus", "Ring (donut)", CATEGORY, "A donut or ring with a round cross-section.",
          (N("outer_diameter", "width across the outside", 10, 300, 50, group="Size"),
           N("ring_thickness", "thickness of the ring", 2, 100, 10, group="Size"),
           B("flat_base", "flat spot on the bottom", True, group="Finish")),
          keywords="torus donut doughnut o-ring loop bagel", check=_torus),
    Shape("ramp", "Ramp", CATEGORY, "A wedge that slopes from tall at one end to nothing at the other.",
          (N("width", "width", 2, 300, 40, group="Size"),
           N("length", "length of the slope", 2, 300, 50, group="Size"),
           N("height", "height at the tall end", 1, 300, 20, group="Size")),
          keywords="wedge slope incline triangle doorstop"),
    Shape("roof", "Roof (gable)", CATEGORY, "A triangular block like the roof of a house.",
          (N("width", "width across the bottom", 2, 300, 40, group="Size"),
           N("length", "length", 2, 300, 50, group="Size"),
           N("height", "height of the peak", 1, 300, 20, group="Size")),
          keywords="triangle prism gable house ridge tent"),
    Shape("pyramid", "Pyramid", CATEGORY, "A pyramid with 3 to 12 sides. Cut the top off to make a flat-topped one.",
          (I("sides", "number of sides on the base", 3, 12, 4, group="Shape"),
           N("base_diameter", "width across the base corners", 4, 300, 40, group="Size"),
           N("height", "height", 1, 300, 30, group="Size"),
           N("top_diameter", "width across the top (0 is a point)", 0, 300, 0, group="Size")),
          keywords="tetrahedron square pyramid obelisk frustum", check=_pyramid),
    Shape("prism", "Many-sided prism", CATEGORY, "A post with 3 to 24 flat sides: triangle, square, hexagon, octagon.",
          (I("sides", "number of sides", 3, 24, 6, group="Shape"),
           N("diameter", "width", 4, 300, 30, group="Size"),
           C("measure", "measure the width", (("corners", "across the corners"), ("flats", "across the flats")),
             "corners", "Across the flats is how spanners and nuts are measured.", group="Size"),
           N("height", "height", 1, 300, 20, group="Size")),
          keywords="hexagon octagon pentagon polygon triangle hex bar column"),
    Shape("tube", "Tube (pipe)", CATEGORY, "A round pipe, open at both ends.",
          (N("outer_diameter", "width across the outside", 4, 300, 30, group="Size"),
           N("wall", "wall thickness", 0.8, 30, 2, group="Size"),
           N("height", "length", 1, 300, 30, group="Size")),
          keywords="pipe sleeve spacer bushing napkin ring hollow cylinder", check=_tube),
    Shape("square_tube", "Square tube", CATEGORY, "A square or rectangular tube, open at both ends.",
          (N("width", "width", 4, 300, 30, group="Size"),
           N("depth", "depth", 4, 300, 30, group="Size"),
           N("wall", "wall thickness", 0.8, 30, 2, group="Size"),
           N("height", "length", 1, 300, 30, group="Size"),
           N("corner_radius", "rounded outside corners", 0, 30, 0, group="Finish")),
          keywords="rectangular tube box section sleeve hollow", check=_square_tube),
    Shape("capsule", "Capsule (pill)", CATEGORY, "A pill shape: a straight middle with a half-ball on each end.",
          (N("diameter", "width", 4, 150, 20, group="Size"),
           N("straight_length", "length of the straight middle", 0, 300, 30, group="Size"),
           B("flat_base", "flat spot on the bottom", True, group="Finish")),
          keywords="pill stadium rounded rod bullet"),
    Shape("ellipsoid", "Ellipsoid (squashed ball)", CATEGORY, "A ball stretched or squashed to any proportions.",
          (N("width", "width", 4, 300, 50, group="Size"),
           N("depth", "depth", 4, 300, 35, group="Size"),
           N("height", "height", 4, 300, 25, group="Size"),
           B("flat_base", "flat spot on the bottom", True, group="Finish")),
          keywords="oval egg ball squashed stretched blob pebble stone"),
    Shape("dome", "Dome (half ball)", CATEGORY, "Half a ball, solid or hollow like a bowl turned upside down.",
          (N("diameter", "width across the bottom", 4, 300, 50, group="Size"),
           B("hollow", "hollow underneath", False, group="Shape"),
           N("wall", "wall thickness", 0.8, 20, 2, when=("hollow", True), group="Shape")),
          keywords="hemisphere half sphere cap bowl igloo", check=_dome),
    Shape("half_cylinder", "Half-round bar", CATEGORY, "A round bar cut in half lengthways, flat side down.",
          (N("diameter", "width across the flat", 4, 300, 30, group="Size"),
           N("length", "length", 2, 300, 50, group="Size")),
          keywords="semicircle half pipe arch bar d-shape"),
    Shape("stairs", "Steps (staircase)", CATEGORY, "A staircase block with 2 to 20 steps.",
          (I("steps", "number of steps", 2, 20, 5, group="Shape"),
           N("step_rise", "height of each step", 2, 50, 10, group="Size"),
           N("step_run", "depth of each step", 4, 100, 20, group="Size"),
           N("width", "width", 4, 300, 40, group="Size")),
          keywords="staircase stairs ziggurat terrace ladder"),
]

# ------------------------------------------------------------------------------------------------ polyhedra
_EDGE = N("edge_length", "length of each edge", 4, 200, 30, group="Size")

POLY_SHAPES = [
    Shape("tetrahedron", "Tetrahedron (4 faces)", POLY, "Four equal triangles. The simplest solid there is.",
          (_EDGE,), keywords="platonic triangle pyramid d4 dice"),
    Shape("octahedron", "Octahedron (8 faces)", POLY, "Eight equal triangles: two square pyramids base to base.",
          (_EDGE,), keywords="platonic diamond d8 dice"),
    Shape("dodecahedron", "Dodecahedron (12 faces)", POLY, "Twelve equal five-sided faces.",
          (_EDGE,), keywords="platonic pentagon d12 dice"),
    Shape("icosahedron", "Icosahedron (20 faces)", POLY, "Twenty equal triangles. The shape of a twenty-sided die.",
          (_EDGE,), keywords="platonic d20 dice twenty"),
    Shape("gem", "Gem (cut stone)", POLY, "A cut gemstone with a flat top and a pointed bottom.",
          (N("diameter", "width across the widest ring", 6, 200, 30, group="Size"),
           I("sides", "number of facets around", 4, 16, 8, group="Shape"),
           N("crown_height", "height of the top part", 1, 100, 6, group="Size"),
           N("pavilion_depth", "depth of the pointed part", 2, 150, 14, group="Size"),
           N("table_percent", "flat top as a share of the width", 30, 90, 55, unit="%", group="Shape"),
           N("culet_diameter", "flat spot on the bottom", 1, 100, 6, help="So it can sit on the print bed.", group="Finish")),
          keywords="diamond jewel crystal brilliant stone", check=_gem),
]
