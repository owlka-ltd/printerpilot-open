"""The part description: a typed, declarative list of steps against a FIXED vocabulary.

THE RULE THIS FILE EXISTS FOR. The model never writes code that we run. It, or the customer's chat, produces a
document of this shape; ``parse`` checks every field against the ranges below; only then does our own code
(``builder.py``) turn it into geometry. A step the vocabulary does not contain is REFUSED in plain English, never
guessed at, and there is no field anywhere in this schema that carries a script, an expression, a path or a
command. ``test_cad_schema.py`` walks the vocabulary to keep it that way.

VARIABLES AND LINKS (M4-1) are the one place a formula appears, and it is not a field: two TOP-LEVEL keys, ``variables``
and ``links``, whose formulas are read by ``formula.py`` (a closed grammar of numbers, names and arithmetic, tokenised by
one regular expression and walked by our own evaluator; never ``eval``). ``parse`` works them out FIRST and writes the
resulting numbers into the linked fields, then checks every field exactly as before, so a step field still only ever holds
a number and the builder never sees a formula.

CONVENTIONS (the same on screen, in the document and in the tests)
  * Millimetres and degrees. X is left to right, Y is front to back, Z is up.
  * ``at`` is where a shape's BOTTOM CENTRE sits. A shape grows up from ``at.z`` and is centred on ``at.x, at.y``.
  * "front" is the side facing you (towards minus Y), "back" is the far side (plus Y), as for any object on a desk.
  * Steps are applied in order. ``mode: "cut"`` takes material away from what exists so far; the first step must add.

UNKNOWN FIELDS. A top-level key this build does not know is kept verbatim and written back (SPEC-PROJECT-DOCUMENT
2.4: a document written by a newer build must survive an older one). An unknown STEP, or an unknown field inside a
known step, is refused: carrying it silently would build a different part from the one described.
"""
from __future__ import annotations

import copy
import math
import re
from dataclasses import dataclass, field
from typing import Any

from . import formula, holes
from .shapes.catalogue import CATALOGUE
from .shapes.model import check_params

SCHEMA_VERSION = 1
KERNEL_PIN = "0.13.0"     # the build123d release this schema and its golden parts were tested against
MAX_STEPS = 60
MAX_TEXT = 60
FACES = ("front", "back", "left", "right", "top")
ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
_KNOWN_TOP = {"schema", "name", "description", "ops", "variables", "links"}
VAR_PREFIX = "var"        # "var.<name>" names a variable in editable_values / set_in, so no step may be called "var"

# -- plain-English names, because a customer sees these and "prism" is not a word he uses
OP_LABELS = {
    "box": "a box", "cylinder": "a cylinder", "prism": "a flat shape stood up into a solid",
    "tray": "a tray", "pot": "a pot", "divider": "a divider wall",
    "fillet": "rounded edges", "chamfer": "bevelled edges",
    "emboss_text": "raised or engraved lettering", "emboss_image": "a raised or engraved picture",
    "shape": "a ready-made shape",
    "repeat_row": "copies in a row", "repeat_circle": "copies around a circle",
    "mirror": "a mirrored copy", "hollow": "a hollowed-out part",
    "mesh": "a model you already have",
    "hole": "a hole for a screw",
    "logo": "a multicolour logo, one part per colour",
    "extrude": "a sketch stood up into a solid", "revolve": "a sketch spun round into a solid",
    "loft": "a solid that changes from one outline at the bottom to another at the top",
    "sweep": "an outline carried along a drawn path",
}
# The steps that make a shape, which is what a "copies" step repeats: the one directly before it.
REPEATABLE = ("box", "cylinder", "prism", "tray", "pot", "divider", "shape", "hole", "extrude", "revolve", "loft", "sweep")
MAX_COPIES = 100
MIN_STEP_MM = 0.5                 # copies closer together than this are one blob, so it is refused rather than built
MIRROR_CHOICES = ("left and right", "front and back", "top and bottom")
HOLLOW_SIDES = ("top", "bottom", "front", "back", "left", "right")
EDGE_CHOICES = ("vertical", "top", "bottom", "all")
EDGE_WORDS = {"vertical": "the upright corners", "top": "the top edges", "bottom": "the bottom edges",
              "all": "every edge"}


@dataclass(frozen=True)
class Field:
    name: str
    kind: str                         # num | int | bool | choice | vec3 | vec2 | text | profile | asset | model | sketch
    label: str                        # how a customer would name it: "wall thickness"
    lo: float | None = None
    hi: float | None = None
    default: Any = None               # None with required=False means "not set"
    required: bool = False
    choices: tuple[str, ...] = ()
    unit: str = "mm"
    drawn_on: str = ""                # a sketch only: "flat" (seen from above), "side" (seen from the front) or "across"
    draws: str = ""                   # a sketch only: "outlines" (holes allowed), "outline" (exactly one) or "path" (open)
    axes: str = ""                    # a sketch only: which way across and back point, in the customer's words


def _f(name, kind, label, lo=None, hi=None, default=None, required=False, choices=(), unit="mm", drawn_on="",
       draws="outlines", axes="") -> Field:
    return Field(name, kind, label, lo, hi, default, required, tuple(choices), unit, drawn_on,
                 draws if kind == "sketch" else "", axes)


def _rect_sketch(x0: float, y0: float, w: float, d: float) -> dict[str, Any]:
    """A rectangle held completely by its rules: one corner pinned, the sides level and upright, two sizes. The DEFAULT of
    a sketch field, so a step added by an app that cannot edit sketches (it shows "needs a newer PrinterPilot") still
    builds a part. ``vocabulary()`` hands out a deep copy, so nothing that reads it can change the default in place."""
    return {"plane": "flat",
            "points": {"p1": [x0, y0], "p2": [x0 + w, y0], "p3": [x0 + w, y0 + d], "p4": [x0, y0 + d]},
            "entities": [{"id": "l1", "type": "line", "a": "p1", "b": "p2"}, {"id": "l2", "type": "line", "a": "p2", "b": "p3"},
                         {"id": "l3", "type": "line", "a": "p3", "b": "p4"}, {"id": "l4", "type": "line", "a": "p4", "b": "p1"}],
            "constraints": [{"id": "k1", "type": "fixed", "a": "p1"},
                            {"id": "k2", "type": "horizontal", "on": "l1"}, {"id": "k3", "type": "horizontal", "on": "l3"},
                            {"id": "k4", "type": "vertical", "on": "l2"}, {"id": "k5", "type": "vertical", "on": "l4"},
                            {"id": "d1", "type": "distance", "on": "l1", "value": w},
                            {"id": "d2", "type": "distance", "on": "l2", "value": d}]}


def _circle_sketch(r: float) -> dict[str, Any]:
    """A circle of radius ``r`` round (0, 0), held completely: its centre pinned and its radius measured."""
    return {"plane": "flat", "points": {"c": [0.0, 0.0]},
            "entities": [{"id": "c1", "type": "circle", "centre": "c", "r": r}],
            "constraints": [{"id": "k1", "type": "fixed", "a": "c"}, {"id": "r1", "type": "radius", "on": "c1", "value": r}]}


def _l_path(up: float, bend: float, out: float) -> dict[str, Any]:
    """An L, held completely: up ``up`` mm from (0, 0), round a bend of radius ``bend``, then ``out`` mm to the right. The
    default path of a sweep, so a step added by an app that cannot draw one still builds (a bent handle)."""
    return {"plane": "flat",
            "points": {"p1": [0.0, 0.0], "p2": [0.0, up], "pc": [bend, up], "p3": [bend, up + bend],
                       "p4": [bend + out, up + bend]},
            "entities": [{"id": "l1", "type": "line", "a": "p1", "b": "p2"},
                         {"id": "a1", "type": "arc", "centre": "pc", "a": "p3", "b": "p2"},
                         {"id": "l2", "type": "line", "a": "p3", "b": "p4"}],
            "constraints": [{"id": "k1", "type": "fixed", "a": "p1"}, {"id": "k2", "type": "vertical", "on": "l1"},
                            {"id": "d1", "type": "distance", "on": "l1", "value": up},
                            {"id": "k3", "type": "tangent", "a": "l1", "b": "a1"},
                            {"id": "r1", "type": "radius", "on": "a1", "value": bend},
                            {"id": "k4", "type": "tangent", "a": "a1", "b": "l2"},
                            {"id": "k5", "type": "horizontal", "on": "l2"},
                            {"id": "d2", "type": "distance", "on": "l2", "value": out}]}


_AT = _f("at", "vec3", "position", -1000, 1000, (0.0, 0.0, 0.0))
_ROT = _f("rotate_z", "num", "turn", -360, 360, 0.0, unit="degrees")
_MODE = _f("mode", "choice", "add or cut", default="add", choices=("add", "cut"), unit="")
_FACE = _f("face", "choice", "side", required=True, choices=FACES, unit="")
_ONOFF = _f("mode", "choice", "raised or engraved", default="raised", choices=("raised", "engraved"), unit="")
_OFFSET = _f("offset", "vec2", "shift from the middle of that side", -600, 600, (0.0, 0.0))

OPS: dict[str, tuple[Field, ...]] = {
    "box": (_f("size", "vec3", "size", 0.4, 600, required=True), _AT, _ROT,
            _f("corner_radius", "num", "corner rounding", 0, 100, 0.0), _MODE),
    "cylinder": (_f("diameter", "num", "width", 0.4, 600, required=True),
                 _f("height", "num", "height", 0.4, 600, required=True), _AT, _MODE),
    "prism": (_f("profile", "profile", "outline", required=True),
              _f("height", "num", "height", 0.4, 600, required=True), _AT, _ROT, _MODE),
    "tray": (_f("size", "vec3", "outer size", 4, 600, required=True),
             _f("wall", "num", "wall thickness", 0.4, 30, required=True),
             _f("floor", "num", "floor thickness", 0.4, 30, required=True),
             _f("corner_radius", "num", "corner rounding", 0, 100, 0.0), _AT, _ROT),
    "pot": (_f("outer_diameter", "num", "outer width", 4, 400, required=True),
            _f("height", "num", "height", 4, 600, required=True),
            _f("wall", "num", "wall thickness", 0.4, 30, required=True),
            _f("floor", "num", "floor thickness (0 leaves it open at both ends)", 0, 30, 2.0),
            _f("sides", "int", "number of sides (0 is round)", 0, 12, 0, unit=""), _AT, _ROT),
    "divider": (_f("length", "num", "length", 1, 600, required=True),
                _f("thickness", "num", "thickness", 0.4, 30, required=True),
                _f("height", "num", "height", 0.4, 600, required=True), _AT, _ROT),
    "fillet": (_f("edges", "choice", "which edges", required=True, choices=EDGE_CHOICES, unit=""),
               _f("radius", "num", "rounding", 0.2, 30, required=True)),
    "chamfer": (_f("edges", "choice", "which edges", required=True, choices=EDGE_CHOICES, unit=""),
                _f("length", "num", "bevel size", 0.2, 30, required=True)),
    "emboss_text": (_f("text", "text", "lettering", required=True), _f("size", "num", "letter height", 3, 100, required=True),
                    _f("depth", "num", "how far it stands out or cuts in", 0.2, 10, 0.8), _FACE, _ONOFF, _OFFSET),
    # One step for the whole shape catalogue (shapes/): ``kind`` is a catalogue id and ``params`` are that entry's own
    # numbers, each ranged by the catalogue. Adding a catalogue entry adds no step and no field here.
    "shape": (_f("kind", "choice", "kind of shape", required=True, choices=tuple(s.id for s in CATALOGUE.shapes), unit=""),
              _f("params", "params", "settings", unit=""), _AT, _ROT, _MODE),
    "emboss_image": (_f("asset", "asset", "picture", required=True),
                     _f("width", "num", "picture width", 5, 400, required=True),
                     _f("depth", "num", "how far it stands out or cuts in", 0.2, 10, 0.8), _FACE, _ONOFF, _OFFSET,
                     _f("threshold", "int", "darkness cut-off (1 to 254)", 1, 254, 128, unit=""),
                     _f("invert", "bool", "swap light and dark", default=False, unit="")),
    # A standard screw hole (``holes.py`` holds the sizes and their sources), drilled straight in from the named side the
    # way lettering is placed on it. ``fit`` and not ``kind``: ``kind`` is reserved for the ready-made shape's catalogue id.
    "hole": (_f("size", "choice", "screw size", required=True, choices=holes.SIZES, unit=""),
             _f("fit", "choice", "how the screw holds", default=holes.PASS, choices=holes.FITS, unit=""),
             _f("head", "choice", "recess for the screw head", default=holes.NO_HEAD, choices=holes.HEADS, unit=""),
             _f("depth", "num", "how deep (0 goes right through; for a heat-set insert, 0 is the insert's own depth)",
                0, 600, 0.0),
             _FACE, _OFFSET),
    # A constrained sketch (sketch.py: points, lines, arcs, circles, rules and measurements) stood straight up. The sketch's
    # middle (0, 0) goes on ``at``; the solid grows up from ``at.z``. Outlines inside outlines are holes.
    "extrude": (_f("sketch", "sketch", "outline, seen from above", required=True, default=_rect_sketch(-20.0, -10.0, 40.0, 20.0),
                   unit="mm", drawn_on="flat"),
                _f("height", "num", "height", 0.4, 600, required=True), _AT, _ROT, _MODE),
    # A half cross-section spun round the upright line through ``at``: across in the sketch is outward from that line (never
    # less than 0), back in the sketch is up. Built like the draw_spin shape.
    "revolve": (_f("sketch", "sketch", "half cross-section: across is out from the middle line, back is up", required=True,
                   default=_rect_sketch(0.0, 0.0, 10.0, 20.0), unit="mm", drawn_on="side"),
                _f("angle", "num", "how far round to spin (360 is a full turn)", 30, 360, 360.0, unit="degrees"),
                _AT, _ROT, _MODE),
    # One closed outline at the bottom (z = 0) joined to one at the top (z = height), both seen from above with their
    # (0, 0) on ``at``. The kernel matches the outlines' corners in the order they were drawn.
    "loft": (_f("bottom", "sketch", "outline at the bottom, seen from above", required=True,
                default=_rect_sketch(-20.0, -20.0, 40.0, 40.0), drawn_on="flat", draws="outline"),
             _f("top", "sketch", "outline at the top, seen from above", required=True,
                default=_rect_sketch(-10.0, -10.0, 20.0, 20.0), drawn_on="flat", draws="outline"),
             _f("height", "num", "height", 0.4, 600, 30.0, required=True),
             _AT, _ROT, _MODE),
    # One closed outline carried along an open path. The path is drawn seen from the front (across is left to right, back
    # is up) with its (0, 0) on ``at``; the outline is put on the path's start, square to it.
    "sweep": (_f("profile", "sketch", "outline carried along the path", required=True, default=_circle_sketch(3.0),
                 drawn_on="across", draws="outline",
                 axes="seen looking along the path from its start, so from above when the path starts straight up: "
                      "across is left to right, back is front to back; (0, 0) sits on the path"),
              _f("path", "sketch", "path, seen from the front", required=True, default=_l_path(20.0, 10.0, 20.0),
                 drawn_on="side", draws="path",
                 axes="seen from the front: across is left to right, back is up; (0, 0) goes on the step's position"),
              _AT, _MODE),
}
# START FROM A MODEL YOU ALREADY HAVE (an STL or 3MF from the Library, stored with the design as ``model``: its fingerprint,
# like a picture's). It can only be the FIRST step: the model is the part every later step changes. Placed like any first step
# (its bottom centre on ``at``), turned about Z and scaled evenly. The steps after it work on a mesh (``builder.py``,
# ``_build_on_mesh``), so rounding, bevelling and hollowing are refused after it: see NOT_ON_A_MESH.
OPS["mesh"] = (_f("model", "model", "the model it starts from", required=True),
               _f("name", "text", "the model's name", required=True), _AT, _ROT,
               _f("scale", "num", "size (1 keeps it as it is)", 0.05, 20, 1.0, unit=""))
NOT_ON_A_MESH = ("fillet", "chamfer", "hollow")
NOT_ON_A_MESH_WORDS = ("rounding edges, bevelling edges and hollowing work on shapes made here, but not on a model you started "
                       "from, which is made of many small flat triangles with no edges or faces to pick. Holes, added shapes, "
                       "lettering, pictures, copies and mirroring all work on it.")
# Steps that work on what exists so far and cannot be the first.
OPS.update({
    # "Repeat the step just before this one." Two steps rather than one with a switch, because the app draws every field of
    # a step and a row would otherwise show the fields of a circle. The first copy IS the step before, so "copies" counts it.
    "repeat_row": (_f("copies", "int", "how many in total, counting the first", 2, MAX_COPIES, 4, required=True, unit=""),
                   _f("step", "vec3", "distance from one copy to the next", -1000, 1000, (10.0, 0.0, 0.0), required=True)),
    # The circle is the one the first copy already sits on: its radius is how far that copy is from the middle.
    "repeat_circle": (_f("copies", "int", "how many in total, counting the first", 2, MAX_COPIES, 6, required=True, unit=""),
                      _f("centre_x", "num", "middle of the circle, across", -1000, 1000, 0.0),
                      _f("centre_y", "num", "middle of the circle, back", -1000, 1000, 0.0)),
    "mirror": (_f("across", "choice", "mirror between", default=MIRROR_CHOICES[0], choices=MIRROR_CHOICES, required=True, unit=""),
               _f("position", "num", "where the mirror stands (0 is the middle)", -1000, 1000, 0.0)),
    "hollow": (_f("wall", "num", "wall thickness", 0.4, 30, 2.0, required=True),
               _f("open_side", "choice", "which side to leave open", default="top", choices=HOLLOW_SIDES, required=True, unit="")),
})
# A MULTICOLOUR LOGO (``logo.py`` and ``builder._build_logo``): an SVG, or a PNG of a few flat colours, made into a plaque whose
# every colour is its own part, all in one frame, each part on the head whose loaded reel is nearest in colour. It is a design
# of its own, so it is the ONLY step: rounding, copying or lettering after it would have to be done to every colour at once,
# which no other step knows how to do. Only field kinds the apps already draw are used, so a current app can offer it.
LOGO_MODES = ("inlay", "raised")
HEADS_RE = re.compile(r"^\s*(auto|\d{1,2}(\s*[,; ]\s*\d{1,2})*)\s*$", re.I)
OPS["logo"] = (
    _f("asset", "asset", "logo picture (an SVG, or a PNG of a few flat colours)", required=True),
    _f("width", "num", "logo width", 10, 300, required=True),
    _f("base", "num", "backing thickness (0 for no backing)", 0, 10, 1.2),
    _f("height", "num", "colour layer height (how deep the colours are, or how far they stand up)", 0.2, 10, 0.6),
    _f("mode", "choice", "colours flush with the top, or standing up", default="inlay", choices=LOGO_MODES, unit=""),
    _f("max_colours", "int", "most colours to keep (one for each loaded reel)", 1, 16, 4, unit=""),
    _f("merge", "num", "how different two shades must be to stay separate colours (0 keeps every shade)", 0, 50, 10.0,
       unit=""),
    _f("base_colour", "int", "which colour is the backing (1 is the colour covering the most area)", 1, 16, 1, unit=""),
    _f("heads", "text", "which head prints each colour: auto, or head numbers in colour order like 2,1,4", default="auto"),
)
LOGO_ALONE_WORDS = ("a logo is a design of its own, so it has to be the only step. Make the logo, then print it, or "
                    "start another design for anything else.")
SPECS: dict[str, dict[str, Field]] = {op: {f.name: f for f in fs} for op, fs in OPS.items()}
NEEDS_A_PART = ("fillet", "chamfer", "emboss_text", "emboss_image", "repeat_row", "repeat_circle", "mirror", "hollow", "hole")
PROFILE_KINDS = ("polygon", "regular_polygon", "rounded_rect")
MIN_POINTS, MAX_POINTS, POINT_EXTENT = 3, 64, 600     # a free-form outline: how many corners, how far from the middle (mm)
PROFILE_WORDS = {"polygon": "a list of corner points", "regular_polygon": "a regular many-sided shape",
                 "rounded_rect": "a rounded rectangle"}
PROFILE_FIELDS: dict[str, tuple[Field, ...]] = {
    "polygon": (),
    "regular_polygon": (_f("sides", "int", "number of sides", 3, 12, required=True, unit=""),
                        _f("diameter", "num", "width across the corners", 1, 600, required=True)),
    "rounded_rect": (_f("width", "num", "width", 1, 600, required=True), _f("depth", "num", "depth", 1, 600, required=True),
                     _f("radius", "num", "corner rounding", 0, 300, 0.0)),
}


class PartError(Exception):
    """One or more things wrong with a part description, each already a plain sentence. Nothing was built."""

    def __init__(self, problems: list[dict[str, str]]):
        self.problems = problems
        super().__init__(" ".join(p["reason"] for p in problems))

    @property
    def reason(self) -> str:
        return " ".join(p["reason"] for p in self.problems)


@dataclass
class Part:
    name: str
    ops: list[dict[str, Any]]                         # validated, defaults filled, canonical key order
    description: str = ""
    extras: dict[str, Any] = field(default_factory=dict)   # unknown top-level keys, kept verbatim
    variables: list[dict[str, Any]] = field(default_factory=list)   # formula.resolve's normal form: every value worked out
    links: dict[str, str] = field(default_factory=dict)             # "<step>.<field>[.<i>|.<rule id>]" -> formula

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"schema": SCHEMA_VERSION, "name": self.name}
        if self.description:
            d["description"] = self.description
        d["ops"] = [dict(o) for o in self.ops]
        if self.variables:
            d["variables"] = [dict(v) for v in self.variables]
        if self.links:
            d["links"] = dict(self.links)
        d.update(self.extras)
        return d

    def step(self, step_id: str) -> dict[str, Any] | None:
        return next((o for o in self.ops if o["id"] == step_id), None)


# ------------------------------------------------------------------------------------------------ validation
def _num(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return None
    return float(v)


def _fmt(x: float) -> str:
    return f"{x:g}"


def _range_sentence(who: str, f: Field, v: Any, lo: float | None = None, hi: float | None = None, src: str = "") -> str:
    lo, hi = f.lo if lo is None else lo, f.hi if hi is None else hi
    u = f" {f.unit}" if f.unit else ""
    shown = _fmt(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else repr(v)
    return f"{who}: the {f.label}{f' ({src})' if src else ''} must be between {_fmt(lo)} and {_fmt(hi)}{u}, not {shown}."


def _check_field(who: str, f: Field, v: Any, problems: list, path: str, src: dict[Any, str] | None = None) -> Any:
    """-> the clean value, or None after appending a problem. ``src`` says where a LINKED number came from, keyed by
    the index in a vector (None for a single number): "from 'wall' = 0.3", so the refusal names the variable."""
    src = src or {}

    def bad(msg: str) -> None:
        problems.append({"path": path, "reason": msg})
    if f.kind in ("num", "int"):
        n = _num(v)
        if n is None:
            bad(f"{who}: the {f.label} must be a number.")
            return None
        if f.kind == "int":
            if n != int(n):
                bad(f"{who}: the {f.label}{f' ({src[None]})' if None in src else ''} must be a whole number.")
                return None
            n = int(n)
        if (f.lo is not None and n < f.lo) or (f.hi is not None and n > f.hi):
            bad(_range_sentence(who, f, n, src=src.get(None, "")))
            return None
        return n
    if f.kind in ("vec3", "vec2"):
        k = 3 if f.kind == "vec3" else 2
        if not isinstance(v, (list, tuple)) or len(v) != k or any(_num(x) is None for x in v):
            bad(f"{who}: the {f.label} must be {k} numbers" + (" (across, back, up)." if k == 3 else " (across, up)."))
            return None
        out = [float(x) for x in v]
        for i, x in enumerate(out):
            if x < f.lo or x > f.hi:
                bad(_range_sentence(who, f, x, src=src.get(i, "")))
                return None
        return out
    if f.kind == "bool":
        if not isinstance(v, bool):
            bad(f"{who}: the {f.label} must be true or false.")
            return None
        return v
    if f.kind == "choice":
        if not isinstance(v, str) or v not in f.choices:
            bad(f"{who}: the {f.label} must be one of {', '.join(f.choices)}.")
            return None
        return v
    if f.kind == "text":
        if not isinstance(v, str) or not v.strip():
            bad(f"{who}: the {f.label} cannot be empty.")
            return None
        if len(v) > MAX_TEXT:
            bad(f"{who}: the {f.label} is {len(v)} characters; the most I can put on a part is {MAX_TEXT}.")
            return None
        if any(ord(c) < 32 or ord(c) == 127 for c in v):
            bad(f"{who}: the {f.label} contains a character that cannot be printed.")
            return None
        return v
    if f.kind in ("asset", "model"):
        if not isinstance(v, str) or not SHA_RE.match(v):
            bad(f"{who}: the {f.label} must be one you have already uploaded to this design.")
            return None
        return v
    if f.kind == "profile":
        return _check_profile(who, v, problems, path)
    if f.kind == "sketch":
        from . import sketch as sk          # numpy: imported when a sketch is first checked, never at hub start
        try:
            return sk.for_step(v, side=f.drawn_on == "side" and f.draws == "outlines", draws=f.draws)
        except sk.SketchError as e:
            which = "the sketch" if f.name == "sketch" else f"the {f.name} sketch"      # a loft has two: say which
            bad(f"{who}: in {which}, {e.reason[:1].lower()}{e.reason[1:]}" + (f" {e.fix}" if e.fix else ""))
            return None
    raise AssertionError(f.kind)         # "params" is checked against its shape, in parse


def _check_profile(who: str, v: Any, problems: list, path: str) -> dict[str, Any] | None:
    def bad(msg: str) -> None:
        problems.append({"path": path, "reason": msg})
    if not isinstance(v, dict) or v.get("kind") not in PROFILE_KINDS:
        bad(f"{who}: the outline must be one of: a list of corner points, a regular many-sided shape, "
            "or a rounded rectangle.")
        return None
    k, rest = v["kind"], {a: b for a, b in v.items() if a != "kind"}
    spec: dict[str, Field] = ({"points": _f("points", "points", "corner points")} if k == "polygon"
                              else {f.name: f for f in PROFILE_FIELDS[k]})
    extra = sorted(set(rest) - set(spec))
    if extra:
        bad(f"{who}: I do not know what '{extra[0]}' means for this outline.")
        return None
    out: dict[str, Any] = {"kind": k}
    if k == "polygon":
        pts = rest.get("points")
        if (not isinstance(pts, list) or not MIN_POINTS <= len(pts) <= MAX_POINTS or
                any(not isinstance(p, (list, tuple)) or len(p) != 2 or any(_num(c) is None for c in p) for p in pts)):
            bad(f"{who}: the outline needs between {MIN_POINTS} and {MAX_POINTS} corner points, each given as two numbers.")
            return None
        if any(abs(c) > POINT_EXTENT for p in pts for c in p):
            bad(f"{who}: every corner point must be within {POINT_EXTENT} mm of the middle.")
            return None
        out["points"] = [[float(p[0]), float(p[1])] for p in pts]
        if abs(_shoelace(out["points"])) < 1.0:
            bad(f"{who}: those corner points enclose no area.")
            return None
        return out
    for fl in spec.values():
        if fl.name in rest:
            c = _check_field(who, fl, rest[fl.name], problems, path)
            if c is None:
                return None
            out[fl.name] = c
        elif fl.required:
            bad(f"{who}: the outline is missing its {fl.label}.")
            return None
        else:
            out[fl.name] = fl.default
    if k == "rounded_rect" and out["radius"] * 2 > min(out["width"], out["depth"]):
        bad(f"{who}: the corner rounding is too big for a {_fmt(out['width'])} x {_fmt(out['depth'])} mm outline.")
        return None
    return out


def _shoelace(pts: list[list[float]]) -> float:
    return sum(pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1]
               for i in range(len(pts))) / 2.0


def _who(op: str, sid: str, step: dict[str, Any] | None = None) -> str:
    if op == "shape" and step and step.get("kind") in CATALOGUE:
        return f"The step '{sid}' (the {CATALOGUE.by_id[step['kind']].name.lower()})"
    return f"The step '{sid}' ({OP_LABELS[op]})"


def _cross_checks(op: str, c: dict[str, Any], who: str, problems: list, path: str) -> None:
    if op == "shape":
        return                                                  # the catalogue entry's own rule ran with its numbers
    def bad(msg: str) -> None:
        problems.append({"path": path, "reason": msg})
    if op == "tray":
        w, fl = c["wall"], c["floor"]
        sx, sy, sz = c["size"]
        if 2 * w >= min(sx, sy):
            bad(f"{who}: two walls of {_fmt(w)} mm leave no room inside a {_fmt(sx)} x {_fmt(sy)} mm tray.")
        if fl >= sz:
            bad(f"{who}: the floor ({_fmt(fl)} mm) is as thick as the tray is tall ({_fmt(sz)} mm).")
        if c["corner_radius"] * 2 > min(sx, sy):
            bad(f"{who}: the corner rounding is too big for a {_fmt(sx)} x {_fmt(sy)} mm tray.")
    elif op == "box":
        if c["corner_radius"] * 2 > min(c["size"][0], c["size"][1]):
            bad(f"{who}: the corner rounding is too big for a {_fmt(c['size'][0])} x {_fmt(c['size'][1])} mm box.")
    elif op == "repeat_row":
        if math.dist((0, 0, 0), c["step"]) < MIN_STEP_MM:
            bad(f"{who}: the distance between copies must be at least {_fmt(MIN_STEP_MM)} mm in some direction, "
                "or every copy would land on the last.")
    elif op == "pot":
        if 2 * c["wall"] >= c["outer_diameter"]:
            bad(f"{who}: two walls of {_fmt(c['wall'])} mm leave no hole in a {_fmt(c['outer_diameter'])} mm pot.")
        if c["floor"] >= c["height"]:
            bad(f"{who}: the floor ({_fmt(c['floor'])} mm) is as thick as the pot is tall ({_fmt(c['height'])} mm).")
        if c["sides"] in (1, 2):
            bad(f"{who}: a pot needs 0 (round) or between 3 and 12 sides, not {c['sides']}.")
    elif op == "hole":
        size, fit, head, depth = c["size"], c["fit"], c["head"], c["depth"]
        if head != holes.NO_HEAD and fit != holes.PASS:
            bad(f"{who}: a recess for the screw head only goes with a hole the screw passes through. With '{fit}' the head "
                "is on the other part, so set the head to none.")
            return
        if fit == holes.PRINTED:
            # depth 0 (right through) is measured on the part by the builder, which applies the same rule to it
            why = holes.thread_refusal(size, depth) if depth > 0 or size not in holes.THREAD_PITCH else None
            if why:
                bad(f"{who}: {why}.")
            return
        if fit == holes.INSERT and 0 < depth < holes.INSERT_HOLE[size][1]:
            bad(f"{who}: an {size} heat-set insert needs a hole at least {_fmt(holes.INSERT_HOLE[size][1])} mm deep, not "
                f"{_fmt(depth)} mm. Use 0 for the insert's own depth.")
        top = holes.top_depth(size, fit, head)
        if top and 0 < depth <= top:
            what = "the nut pocket" if fit == holes.NUT_TRAP else "the recess for the head"
            bad(f"{who}: {what} alone is {_fmt(round(top, 2))} mm deep, so a {_fmt(depth)} mm hole leaves no room for the "
                "screw. Make it deeper, or use 0 to go right through.")
    elif op == "sweep":
        from . import sketch as sk
        why = sk.sweep_problem(c["profile"], c["path"])
        if why:
            bad(f"{who}: {why}")
    elif op == "logo":
        if not HEADS_RE.match(c["heads"]):
            bad(f"{who}: the heads must be 'auto', or head numbers in colour order like 2,1,4.")


# ------------------------------------------------------------------------------------------------ variables and links
_MISSING = object()


def _target(ops: list[Any], key: str) -> tuple[int, dict[str, Any], str, str] | str | None:
    """Where a link points, in a RAW step list: -> (step index, step, field name, rest) or a sentence saying why it
    points nowhere, or None when the step itself is broken (its own problem is reported by the step check)."""
    sid, _, tail = key.partition(".")
    fname, _, rest = tail.partition(".")
    i, step = next(((j, o) for j, o in enumerate(ops) if isinstance(o, dict) and o.get("id") == sid), (-1, None))
    if step is None:
        return f"The link '{key}' names a step '{sid}' that this part does not have."
    op = step.get("op")
    if op not in SPECS:
        return None
    fl = SPECS[op].get(fname)
    if fl is None:
        return f"The link '{key}' names '{fname}', which the step '{sid}' does not have."
    if fl.kind == "params":
        kind = step.get("kind")
        if kind not in CATALOGUE:
            return None
        sp = next((p for p in CATALOGUE.by_id[kind].params if p.name == rest), None)
        if sp is None:
            return f"The link '{key}' names a setting '{rest}' that the {CATALOGUE.by_id[kind].name.lower()} does not have."
        if sp.kind not in ("num", "int"):
            return f"The link '{key}': only a number can follow a formula, and the {sp.label} is not one."
        return i, step, fname, rest
    if fl.kind in ("num", "int") and not rest:
        return i, step, fname, ""
    if fl.kind in ("vec3", "vec2") and rest.isdigit() and int(rest) < (3 if fl.kind == "vec3" else 2):
        return i, step, fname, rest
    if fl.kind == "sketch" and rest:
        return i, step, fname, rest
    return f"The link '{key}': only a number can follow a formula, and that is not one number in the {fl.label}."


def _read_at(ops: list[Any], key: str) -> Any:
    """The number a link's field holds now, in a step list; _MISSING if its step is gone; None if it is not set."""
    sid = key.partition(".")[0]
    if not any(isinstance(o, dict) and o.get("id") == sid for o in ops):
        return _MISSING
    t = _target(ops, key)
    if not isinstance(t, tuple):
        return None
    _, step, fname, rest = t
    v = step.get(fname)
    if SPECS[step["op"]][fname].kind == "params":
        return v.get(rest) if isinstance(v, dict) else None
    if SPECS[step["op"]][fname].kind == "sketch":
        cons = v.get("constraints") if isinstance(v, dict) else None
        c = next((c for c in cons or [] if isinstance(c, dict) and c.get("id") == rest), None)
        return c.get("value") if c else None
    if rest:
        return v[int(rest)] if isinstance(v, list) and len(v) > int(rest) else None
    return v


def _write_at(t: tuple[int, dict[str, Any], str, str], key: str, value: float) -> str | None:
    """Put a worked-out number into a RAW step (already a private copy). -> a sentence if it cannot go there."""
    _, step, fname, rest = t
    fl = SPECS[step["op"]][fname]
    if fl.kind == "params":
        if not isinstance(step.get("params"), dict):
            step["params"] = {}
        step["params"][rest] = value
    elif fl.kind in ("num", "int"):
        step[fname] = value
    elif fl.kind in ("vec3", "vec2"):
        cur = step.get(fname, fl.default)
        if not isinstance(cur, (list, tuple)) or len(cur) != (3 if fl.kind == "vec3" else 2):
            return None                          # the field's own check names what is wrong with it
        step[fname] = [value if j == int(rest) else x for j, x in enumerate(cur)]
    else:                                        # a sketch measurement, by the rule's id
        from . import sketch as sk
        if fname not in step:
            step[fname] = copy.deepcopy(fl.default)
        cons = step[fname].get("constraints") if isinstance(step[fname], dict) else None
        c = next((c for c in cons or [] if isinstance(c, dict) and c.get("id") == rest), None)
        if c is None:
            return f"The link '{key}' names '{rest}', which is not a rule in that sketch."
        if c.get("type") not in sk.MEASURES:
            return (f"The link '{key}': the rule '{rest}' ({sk.RULE_WORDS.get(c.get('type'), 'a rule')}) has no "
                    "measurement, so it cannot follow a formula.")
        c["value"] = value
    return None


def _apply_links(doc: dict[str, Any], raw: list[Any], problems: list[dict[str, str]]
                 ) -> tuple[list[Any], list[dict[str, Any]], dict[str, str], dict[str, dict[Any, str]]]:
    """Work out the variables, then every link, and write each number into a COPY of the step list.
    -> (step list, variables in normal form, links in normal form, {raw field path: {index: "from 'x' = 3"}})."""
    variables, values, why = formula.resolve(doc.get("variables"))
    problems.extend(why)
    links = doc.get("links", {})
    if not isinstance(links, dict):
        problems.append({"path": "links", "reason": "The links must say, for each number that follows a formula, "
                         "which formula: {\"tray.wall\": \"wall\"}."})
        return raw, variables, {}, {}
    if len(links) > formula.MAX_LINKS:
        problems.append({"path": "links", "reason": f"The design links {len(links)} numbers to formulas; the most is "
                         f"{formula.MAX_LINKS}."})
        return raw, variables, {}, {}
    if variables and any(isinstance(o, dict) and o.get("id") == VAR_PREFIX for o in raw):
        problems.append({"path": "ops", "reason": f"A step cannot be called '{VAR_PREFIX}' in a design with variables, "
                         f"because '{VAR_PREFIX}.<name>' means a variable. Rename the step."})
    if why:
        return raw, variables, {}, {}
    raw = copy.deepcopy(raw)
    clean: dict[str, str] = {}
    origins: dict[str, dict[Any, str]] = {}
    for key, text in links.items():
        path = f"links.{key}"
        if not isinstance(key, str) or not isinstance(text, str):
            problems.append({"path": "links", "reason": "Each link is a number's name and a formula, both written as text."})
            continue
        try:
            v = formula.value_of(text, values)
        except formula.FormulaError as e:
            problems.append({"path": path, "reason": f"The formula for '{key}' ({text.strip()[:formula.MAX_CHARS]}): "
                                 f"{formula.lower_first(e)}"})
            continue
        t = _target(raw, key)
        if t is None:
            continue
        if isinstance(t, str):
            problems.append({"path": path, "reason": t})
            continue
        err = _write_at(t, key, v)
        if err:
            problems.append({"path": path, "reason": err})
            continue
        clean[key] = text.strip()
        i, _, fname, rest = t
        kind = SPECS[t[1]["op"]][fname].kind
        idx = int(rest) if kind in ("vec3", "vec2") else rest if kind in ("params", "sketch") else None
        origins.setdefault(f"ops[{i}].{fname}", {})[idx] = f"from '{text.strip()}' = {_fmt(v)}"
    return raw, variables, clean, origins


def variables_view(doc: Any, problems: list[dict[str, str]] | None = None) -> list[dict[str, Any]]:
    """The design's variables for a reply: [{name, value, formula, problem}]. ``value`` is what it works out to (None
    if it cannot be worked out), ``formula`` None for a plain number, ``problem`` the sentence about it, if any."""
    raw = doc.get("variables") if isinstance(doc, dict) else None
    if not isinstance(raw, list):
        return []
    _, values, _ = formula.resolve(raw)
    said = {p["path"][len("variables."):]: p["reason"] for p in problems or [] if p.get("path", "").startswith("variables.")}
    for p in problems or []:          # a range refusal of a number that follows one variable exactly is that variable's
        m = re.search(r"\(from '([a-z][a-z0-9_]{0,31})' = ", p.get("reason", ""))
        if m:
            said.setdefault(m.group(1), p["reason"])
    out = []
    for v in raw:
        if not isinstance(v, dict) or not isinstance(v.get("name"), str):
            continue
        n = v["name"]
        f = v.get("formula") if isinstance(v.get("formula"), str) else None
        val = values.get(n, v.get("value") if f is None and isinstance(v.get("value"), (int, float))
                         and not isinstance(v.get("value"), bool) else None)
        out.append({"name": n, "value": val, "formula": f, "problem": said.get(n)})
    return out


def release_overridden_links(parent: Part, doc: dict[str, Any]) -> list[str]:
    """OLD-APP EDIT SAFETY. An app that does not know about links changes a linked number directly; parse would then
    put the formula's number straight back and silently undo the edit. So, against the PARENT revision: a link whose
    formula is unchanged, but whose number the change altered to something the formula does not give, is dropped, and
    so is a link whose step was removed. Mutates ``doc["links"]``. -> one plain clause per dropped link, for the change's
    sentence ("the wall thickness of 'tray1' no longer follows 'wall'")."""
    links = doc.get("links")
    if not parent.links or not isinstance(links, dict):
        return []
    before = parent.to_dict()["ops"]
    ops = doc.get("ops") if isinstance(doc.get("ops"), list) else []
    _, values, why = formula.resolve(doc.get("variables"))
    words: list[str] = []
    for key, text in list(links.items()):
        if parent.links.get(key) != text:
            continue                                 # the change set this link itself: it knows about links
        new = _read_at(ops, key)
        if new is _MISSING:
            del links[key]
            words.append(f"'{key}' no longer follows '{text}', because its step was removed")
            continue
        old = _read_at(before, key)
        if new is None or new == old:
            continue
        if not why:
            try:
                if abs(formula.value_of(text, values) - float(new)) < 1e-9:
                    continue                         # a newer app wrote the formula's own new number: keep it
            except (formula.FormulaError, TypeError, ValueError):
                pass
        del links[key]
        sid, _, tail = key.partition(".")
        step = next((o for o in ops if isinstance(o, dict) and o.get("id") == sid), {})
        fl = SPECS.get(step.get("op"), {}).get(tail.partition(".")[0])
        rest = tail.partition(".")[2]
        label = (f"'{tail}'" if not fl or fl.kind in ("params", "sketch")
                 else f"the {fl.label} ({('across', 'back', 'up')[int(rest)]})" if rest.isdigit() else f"the {fl.label}")
        words.append(f"{label} of '{sid}' no longer follows '{text}'")
    return words


def parse(doc: Any) -> Part:
    """Validate a whole part description. Raises ``PartError`` carrying EVERY problem found, not just the first,
    so a chat turn can fix them in one go."""
    problems: list[dict[str, str]] = []
    if not isinstance(doc, dict):
        raise PartError([{"path": "", "reason": "A part description must be an object with a name and a list of steps."}])
    sv = doc.get("schema", SCHEMA_VERSION)
    if isinstance(sv, bool) or not isinstance(sv, int) or sv != SCHEMA_VERSION:
        raise PartError([{"path": "schema", "reason": f"This part was written for version {sv!r} of the design "
                          f"language; this hub speaks version {SCHEMA_VERSION}, so it will not guess at the rest."}])
    name = doc.get("name")
    if not isinstance(name, str) or not name.strip() or len(name) > 80:
        problems.append({"path": "name", "reason": "The part needs a name of up to 80 characters."})
        name = ""
    desc = doc.get("description", "")
    if not isinstance(desc, str) or len(desc) > 500:
        problems.append({"path": "description", "reason": "The description must be text of up to 500 characters."})
        desc = ""
    raw = doc.get("ops")
    if not isinstance(raw, list) or not raw:
        problems.append({"path": "ops", "reason": "The part has no steps, so there is nothing to build."})
        raw = []
    if len(raw) > MAX_STEPS:
        problems.append({"path": "ops", "reason": f"The part has {len(raw)} steps; the most I will build is {MAX_STEPS}."})
        raw = raw[:MAX_STEPS]
    variables: list[dict[str, Any]] = []
    links: dict[str, str] = {}
    origins: dict[str, dict[Any, str]] = {}
    if "variables" in doc or "links" in doc:          # numbers worked out and written in BEFORE any range is checked
        raw, variables, links, origins = _apply_links(doc, raw, problems)
    ops: list[dict[str, Any]] = []
    seen: set[str] = set()
    for i, step in enumerate(raw):
        path = f"ops[{i}]"
        if not isinstance(step, dict):
            problems.append({"path": path, "reason": f"Step {i + 1} is not a description of a step."})
            continue
        sid, op = step.get("id"), step.get("op")
        if not isinstance(sid, str) or not ID_RE.match(sid):
            problems.append({"path": path, "reason": f"Step {i + 1} needs an id of lower-case letters, digits and "
                             "underscores, starting with a letter, up to 32 long."})
            continue
        if sid in seen:
            problems.append({"path": path, "reason": f"Two steps are both called '{sid}'. Each step needs its own name."})
            continue
        seen.add(sid)
        if not isinstance(op, str) or op not in OPS:
            shown = op if isinstance(op, str) and len(op) <= 40 else "that"
            problems.append({"path": f"{path}.op", "reason": f"The step '{sid}' asks for '{shown}', which I do not know "
                             f"how to build. I can build: {', '.join(OP_LABELS.values())}."})
            continue
        who = _who(op, sid, step)
        specs = SPECS[op]
        unknown = sorted(set(step) - set(specs) - {"id", "op"})
        if unknown:
            problems.append({"path": f"{path}.{unknown[0]}", "reason": f"{who}: I do not know what '{unknown[0]}' "
                             f"means here, so I have not guessed. It can have: {', '.join(specs)}."})
            continue
        clean: dict[str, Any] = {"id": sid, "op": op}
        before = len(problems)
        for fl in OPS[op]:
            fpath = f"{path}.{fl.name}"
            if fl.kind == "params":
                kind = clean.get("kind")
                if kind is None:
                    continue                                   # the missing or bad kind has already been reported
                got, why = check_params(CATALOGUE.by_id[kind], step.get("params"))
                for sentence in why:
                    problems.append({"path": fpath, "reason": f"{who}: {sentence}{_linked_note(origins.get(fpath))}"})
                if not why:
                    clean["params"] = got
            elif fl.name in step:
                c = _check_field(who, fl, step[fl.name], problems, fpath, origins.get(fpath))
                if c is not None:
                    clean[fl.name] = c
            elif fl.required:
                problems.append({"path": fpath, "reason": f"{who}: the {fl.label} is missing."})
            else:
                clean[fl.name] = list(fl.default) if isinstance(fl.default, tuple) else fl.default
        sketched = [f"{path}.{fl.name}" for fl in OPS[op] if fl.kind == "sketch" and origins.get(f"{path}.{fl.name}")]
        for p in problems[before:]:
            if p["path"] in sketched:
                p["reason"] += _linked_note(origins[p["path"]])
        if len(problems) == before:
            _cross_checks(op, clean, who, problems, path)
            for p in problems[before:]:          # a sweep that folds: the measurements behind it may follow a formula
                p["reason"] += "".join(_linked_note(origins[k]) for k in sketched)
        if len(problems) == before and op in ("repeat_row", "repeat_circle"):
            prev = raw[i - 1].get("op") if i > 0 and isinstance(raw[i - 1], dict) else None
            if i == 0:
                problems.append({"path": path, "reason": f"{who}: there is no step before it to copy."})
            elif prev not in REPEATABLE:
                problems.append({"path": path, "reason": f"{who}: it repeats the step just before it, and that has to be a "
                                 "shape (a box, cylinder, tray and so on), not rounding, lettering, a mirror or another "
                                 "set of copies."})
        if len(problems) == before:
            ops.append(clean)
    if not problems and ops and (ops[0]["op"] in NEEDS_A_PART
                                 or ops[0].get("mode") == "cut"):
        problems.append({"path": "ops[0]", "reason": "The first step has to make something solid; "
                         "it cannot round, cut, drill, letter, copy, mirror or hollow a part that does not exist yet."})
    if not problems and len(ops) > 1:
        for i, o in enumerate(ops):
            if o["op"] == "logo":
                problems.append({"path": f"ops[{i}]", "reason": f"{_who('logo', o['id'])}: {LOGO_ALONE_WORDS}"})
    if not problems:
        for i, o in enumerate(ops):
            if o["op"] == "mesh" and i > 0:
                problems.append({"path": f"ops[{i}]", "reason": f"{_who('mesh', o['id'])}: a design can start from a model "
                                 "you already have only as its FIRST step."})
            elif o["op"] in NOT_ON_A_MESH and ops[0]["op"] == "mesh":
                problems.append({"path": f"ops[{i}]", "reason": f"{_who(o['op'], o['id'])}: {NOT_ON_A_MESH_WORDS}"})
    if problems:
        raise PartError(problems)
    extras = {k: v for k, v in doc.items() if k not in _KNOWN_TOP}
    return Part(name=name.strip(), ops=ops, description=desc, extras=extras, variables=variables, links=links)


def _linked_note(src: dict[Any, str] | None) -> str:
    """" (Linked: 'height' from 'h' = 5.)" for a refusal inside a shape's settings or a sketch, where the numbers
    are checked by their own code and the sentence cannot carry the source inline."""
    if not src:
        return ""
    return " (Linked: " + "; ".join(f"'{k}' {v}" for k, v in src.items()) + ".)"


# ------------------------------------------------------------------------------------------------ editable numbers
def editable_values(part: Part) -> dict[str, Any]:
    """Every number or switch a chat turn may change, as {"<step>.<field>[.<index>]": current value}. Text, assets
    and outlines are NOT here: the words on a plaque come from the customer, never from a model."""
    out: dict[str, Any] = {}
    for o in part.ops:
        for fl in OPS[o["op"]]:
            if fl.kind in ("num", "int", "bool", "choice") and fl.name in o and fl.name not in ("mode", "kind"):
                out[f"{o['id']}.{fl.name}"] = o[fl.name]
            elif fl.kind in ("vec3", "vec2") and fl.name in o:
                for i, x in enumerate(o[fl.name]):
                    out[f"{o['id']}.{fl.name}.{i}"] = x
            elif fl.kind == "params" and fl.name in o:
                for p in CATALOGUE.by_id[o["kind"]].params:
                    if p.kind in ("num", "int", "bool", "choice"):      # drawn points are the customer's, like lettering
                        out[f"{o['id']}.params.{p.name}"] = o["params"][p.name]
    for v in part.variables:          # "var.<name>": set it and every number that follows it moves too
        out[f"{VAR_PREFIX}.{v['name']}"] = v["value"]
    return out


def set_in(doc: dict[str, Any], key: str, value: Any) -> None:
    """Change one number or switch, named "<step>.<field>[.<index>]", in a part DOCUMENT (not yet validated; the
    caller validates the whole result, since a change can be fine alone and wrong beside another).
    Raises PartError for a key that names nothing.

    "var.<name>" sets a variable to a plain number (a formula it had is replaced by that number)."""
    sid, _, tail = key.partition(".")
    if sid == VAR_PREFIX and isinstance(doc.get("variables"), list):
        v = next((v for v in doc["variables"] if isinstance(v, dict) and v.get("name") == tail), None)
        if v is None:
            raise PartError([{"path": key, "reason": f"There is no variable called '{tail}' in this part to change."}])
        v.pop("formula", None)
        v["value"] = value
        return
    if tail.startswith("params."):
        step = next((o for o in doc.get("ops", []) if isinstance(o, dict) and o.get("id") == sid), None)
        name = tail[len("params."):]
        if (step is None or step.get("op") != "shape" or not isinstance(step.get("params"), dict)
                or name not in step["params"]):
            raise PartError([{"path": key, "reason": f"There is nothing called '{key}' in this part to change."}])
        step["params"][name] = value
        return
    step = next((o for o in doc.get("ops", []) if isinstance(o, dict) and o.get("id") == sid), None)
    fname, _, idx = tail.partition(".")
    if fname == "kind":
        raise PartError([{"path": key, "reason": "Which shape a step is cannot be changed; add a new step instead."}])
    if step is None or step.get("op") not in SPECS or fname not in SPECS[step["op"]] or fname not in step:
        raise PartError([{"path": key, "reason": f"There is nothing called '{key}' in this part to change."}])
    if idx:
        try:
            step[fname] = [value if j == int(idx) else x for j, x in enumerate(step[fname])]
        except (ValueError, TypeError):
            raise PartError([{"path": key, "reason": f"'{key}' is not something I can change."}]) from None
    else:
        step[fname] = value


def _sketch_doc(f: Field) -> dict[str, Any]:
    """Everything an app needs to build a sketch editor for this field and nothing it has to know already: what can be
    drawn, every rule with the operands it takes (the solver's own names) and whether it carries a measurement, and the
    limits. ``sketch.py`` is the one table; this only reads it."""
    from . import sketch as sk
    rules = []
    for t, forms in sk.RULES.items():
        r: dict[str, Any] = {"type": t, "what": sk.RULE_WORDS[t], "takes": [dict(form) for form in forms],
                             "value": t in sk.MEASURES}
        if t in sk.MEASURES:
            r["min"], r["max"] = sk.MEASURES[t]
            r["unit"] = "degrees" if t == "angle" else "mm"
        rules.append(r)
    side = f.drawn_on == "side"
    shape = {"outlines": {"holes": "an outline inside another is a hole; one inside a hole is solid again"},
             "outline": {"one": "exactly one closed outline: no holes and no separate pieces"},
             "path": {"path": "one open line of lines and arcs joined end to end, with two free ends and no circles; it "
                              "starts at whichever end is nearer (0, 0)"}}[f.draws]
    return {
        "drawn_on": f.drawn_on,
        "draws": f.draws,
        "axes": f.axes or ("across is outward from the middle line the sketch spins around (never less than 0); back is up"
                           if side else "across is left to right, back is front to back, seen from above; (0, 0) goes on "
                           "the step's position"),
        "plane": "flat",
        "entities": [{"type": "line", "what": sk.ENTITY_WORDS["line"], "points": ["a", "b"]},
                     {"type": "arc", "what": sk.ENTITY_WORDS["arc"], "points": ["centre", "a", "b"]},
                     {"type": "circle", "what": sk.ENTITY_WORDS["circle"], "points": ["centre"],
                      "number": {"name": "r", "what": "radius", "min": 0, "min_exclusive": True, "max": sk.MAX_MM, "unit": "mm"}}],
        "operand_kinds": dict(sk._KIND_WORDS),
        "constraints": rules,
        "limits": {"points": sk.MAX_POINTS, "entities": sk.MAX_ENTITIES, "constraints": sk.MAX_CONSTRAINTS,
                   "extent": sk.STEP_EXTENT, "unit": "mm"},
        "ids": "a letter, then up to 31 letters, digits, - or _; every point, line, arc, circle and rule its own",
        "solve": "POST /v1/cad/sketch/solve with {\"sketch\": ...} moves the points and says how many measurements are missing",
        "freedom": "a sketch that still has freedom is built as drawn; one whose rules disagree is refused, naming the rule",
        **shape,
    }


def vocabulary() -> dict[str, Any]:
    """What can be asked for, in the customer's words. Served to the app and handed to a model as its menu."""
    def field_doc(f: Field) -> dict[str, Any]:
        d: dict[str, Any] = {"name": f.name, "what": f.label, "kind": f.kind, "required": f.required}
        if f.kind == "params":
            d["what"] = "the settings of that shape: GET /v1/cad/shapes lists each shape's own, with ranges"
        if f.kind == "profile":
            # What is INSIDE an outline, so the app draws its editor and its limits from here and types none of them.
            d["profiles"] = [{"kind": k, "what": PROFILE_WORDS[k],
                              **({"points": {"min": MIN_POINTS, "max": MAX_POINTS, "extent": POINT_EXTENT, "unit": "mm"}}
                                 if k == "polygon" else {"fields": [field_doc(g) for g in PROFILE_FIELDS[k]]})}
                             for k in PROFILE_KINDS]
        if f.kind == "sketch":
            d["sketch"] = _sketch_doc(f)
        if f.unit:
            d["unit"] = f.unit
        if f.lo is not None:
            d["min"], d["max"] = f.lo, f.hi
        if f.choices:
            d["choices"] = list(f.choices)
        if f.default is not None:
            d["default"] = (list(f.default) if isinstance(f.default, tuple)
                            else copy.deepcopy(f.default) if isinstance(f.default, dict) else f.default)
        return d
    return {"schema": SCHEMA_VERSION, "max_steps": MAX_STEPS, "faces": list(FACES),
            "variables": {
                "what": "named numbers, each a number or a formula, that other numbers follow: change one and the part follows",
                "document": '"variables": [{"name": "wall", "value": 2}, {"name": "width", "formula": "pen_d*3 + 2*wall"}], '
                            '"links": {"tray1.wall": "wall", "tray1.size.0": "width", "base.sketch.d1": "width/2"}',
                "link_keys": "the names editable numbers already have (<step>.<field>, <step>.<field>.<index>, "
                             "<step>.params.<name>), plus <step>.<sketch field>.<rule id> for a sketch measurement",
                "operators": ["+", "-", "*", "/", "^", "(", ")", ","],
                "functions": list(formula.FUNCTIONS), "constants": list(formula.CONSTANTS), "angles": "degrees",
                "limits": {"characters": formula.MAX_CHARS, "depth": formula.MAX_DEPTH, "variables": formula.MAX_VARIABLES,
                           "links": formula.MAX_LINKS, "largest": formula.MAX_ABS},
                "set": f"'{VAR_PREFIX}.<name>' in a change's values sets a variable to a number",
            },
            "conventions": {"units": "millimetres and degrees",
                            "axes": "X is left to right, Y is front to back, Z is up",
                            "at": "the bottom centre of the shape",
                            "front": "the side facing you; the back is the far side"},
            "steps": {op: {"what": OP_LABELS[op], "fields": [field_doc(f) for f in fs],
                           **({"starts_from_model": True, "first_only": True,
                               "not_after": list(NOT_ON_A_MESH)} if op == "mesh" else {}),
                           **({"first_only": True, "only_step": True} if op == "logo" else {})}
                      for op, fs in OPS.items()}}
