"""Painting on the model: "support here", "never support here", "put the seam here", "never put the seam here", "print
this part in filament 2" and "fuzzy skin here".

OrcaSlicer's paint tools store what was painted INSIDE the project file, on each triangle of the object's mesh, and its
command line honours it. So, exactly as for per-object settings (object_settings.py), the hub never invents a mechanism:
it writes a temporary copy of the customer's model as an Orca project with the painting on its triangles, in the form
Orca's own "Save project" writes, and slices that copy. The customer's file is never edited.

THE FORMAT, MEASURED, not guessed:

* The attribute names are ``paint_supports`` and ``paint_seam`` on a ``<triangle>`` of a mesh (``3D/Objects/*.model`` in an Orca
  project). Both names are in the Orca 2.4.2 binary next to ``paint_color`` and ``paint_fuzzy_skin``; the user's own
  ``Macaroon_20up.3mf`` (MakerWorld) carries ``paint_supports="4"`` on 101 triangles.
* The value is the same hex-encoded subdivision tree as ``paint_color`` (cad/model_paint.py reads it): a leaf nibble is
  ``state << 2``, a 4-way split is nibble ``3`` followed by its children, the whole stream written backwards. State 1 is
  ENFORCE and state 2 is BLOCK, so a whole triangle is ``"4"`` (enforce) or ``"8"`` (block).
* A brush that covers PART of a triangle splits it: the triangle is cut into four at its edge midpoints, again and again
  near the edge of the brush, and each small piece is painted or not. The four children are written centre first, then
  the v2, v1 and v0 corners (model_paint's ``_ORDER_4``, read out of 13,507 real split triangles). The real-Orca test
  paints HALF of one big triangle and checks the support moved with it, which a wrong child order would not do.

WHAT EACH PAINT DOES IN ORCA 2.4.2, MEASURED ON A T-SHAPE WITH TWO 15 MM OVERHANGS (tests/test_slicer_paint.py):

* Support painting does NOTHING while support is switched off (``enable_support`` 0): not even an enforcer.
* With an automatic support type (``normal(auto)``, ``tree(auto)``) a BLOCKER removes the support under it and an
  enforcer adds support where Orca would not have put any.
* With a manual type (``normal(manual)``, ``tree(manual)``) ONLY painted enforcers get support.
  So when the customer paints "support here" with support off, the hub switches support on with the MANUAL form of the
  chosen style ("support here" means here, not everywhere), and says so. Blockers on their own never switch it on.
* Seam painting acts whatever the seam position setting: an enforcer pulls the seam onto the painted area, a blocker
  keeps it off.

COLOUR AND FUZZY SKIN, the same tree on ``paint_color`` and ``paint_fuzzy_skin`` (both names in the 2.4.2 binary; paint_color on
13 of the user's own files, which carry exactly "4", "8", "0C", "1C" and "2C" for filaments 1 to 5):

* COLOUR: a leaf's state is the filament number, 1 = the first of the slice's filaments (Orca's numbering); 0 is "the
  object's own filament". Painting with filament 3 needs the slice to load three filaments, so a slice naming fewer gets
  the last one named again, and says so (``colour_plan``); more than the printer has heads (one, with no filament
  changer) is refused in words. Orca refuses a project whose ``filament_colour`` list is shorter than its filaments
  (measured: "filament_is_support's count 4 not equal to filament_colour's size 1", exit 251), so the copy carries one
  colour per filament, by one rule shared with the paint screen's picker (``slice_colours``). MEASURED on a 20 mm cube on
  the U1: a painted top printed with head 2 (T1) on every layer from 14.65 mm up and on none below; a painted patch of
  one side with head 3 (T2) only on that half, only inside the patch's band.
* FUZZY SKIN: state 1 = fuzzy here; there is no "never here" (measured: a state-2 painting acts like no painting, and
  with fuzzy skin on everywhere it removes none). Painting acts with ``fuzzy_skin`` "none" (Orca's "Painted only"), not
  with ``disabled_fuzzy`` (Orca's own default, which the U1's presets keep), so ``fuzzy_plan`` sets "none" and says so.

THE FRAME. A stroke's centre is in PLATE MILLIMETRES, the frame ``POST /v1/preview/model`` draws in (and the phone's tap
already converts to, ModelPick). For an Orca project that is the project's own frame. An STL (or a plain 3MF) is first
saved by Orca as a project, which re-centres the mesh, puts it on the bed and may TURN it (measured: a cylinder by 14
degrees): the hub reads each object's turn and shift off its triangles (Orca keeps their order), checks every corner
lands, carries the strokes with it, and refuses (rather than paint the wrong place) anything that is not a turn and a
shift.

A painted object with several copies on the plate shares ONE mesh, so painting one copy paints them all (as in Orca).

THREAT MODEL: accidents (a stroke that misses the model, a typo in a kind, an absurd brush), not a hostile caller.
"""
from __future__ import annotations

import math
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .. import preview3mf as P

KINDS = {"supports": "paint_supports", "seam": "paint_seam", "colour": "paint_color", "fuzzy_skin": "paint_fuzzy_skin"}
MODES = {"enforce": 1, "block": 2, "erase": 0}
# Which modes each kind takes. Colour "enforce" paints with the stroke's ``filament``; fuzzy skin has no "never here".
KIND_MODES = {"supports": ("enforce", "block", "erase"), "seam": ("enforce", "block", "erase"),
              "colour": ("enforce", "erase"), "fuzzy_skin": ("enforce", "erase")}
# The highest filament number the tree can carry: a state above 2 is written as nibble C then (state - 3), one nibble.
MAX_FILAMENT = 16
MAX_STROKE_POINTS = 20_000           # every dab of every stroke in one request
MIN_RADIUS_MM, MAX_RADIUS_MM = 0.2, 100.0
MAX_DEPTH = 10                       # a big triangle is cut down to 1/1024 of its size near the brush's edge, no further
# ...and into pieces of a quarter of the brush radius, between 0.2 and 1 mm. MEASURED: with pieces a quarter of a 100 mm
# brush (25 mm) a blocker over half a 15 mm overhang removed under half the support there; with 1 mm pieces it removed all
# of it, up to 2 mm inside the brush's edge (Orca's own support gap).
MIN_LEAF_FRACTION = 0.25
MIN_LEAF_MM, MAX_LEAF_MM = 0.2, 1.0


# MEMORY. Painting holds every vertex as Python numbers: about 0.5 GB per million triangles (measured in review of #296:
# 980,000 triangles, 576 MB peak). The Mac mini's watcher stops any Python process over 2,000 MB, which is how a big
# toolpath preview once stopped the live hub. 1.5 million keeps a paint job well under that line.
MAX_PAINT_TRIANGLES = 1_500_000


class PaintError(Exception):
    def __init__(self, status: int, reason: str, fix: str = "", **extra: Any):
        super().__init__(reason)
        self.status, self.reason, self.fix, self.extra = status, reason, fix, extra


@dataclass
class Dab:
    """One sphere of paint: everything of the model within ``r`` of ``c`` gets ``state`` for ``kind``."""
    kind: str
    state: int
    c: tuple[float, float, float]
    r: float
    order: int
    stroke: int
    object: Any = None


@dataclass
class Stroke:
    kind: str
    mode: str
    radius: float
    points: list[tuple[float, float, float]]
    object: Any = None
    # colour only: which filament of the slice paints here, 1 = the first (Orca's own numbering)
    filament: int | None = None

    def to_dict(self) -> dict[str, Any]:
        d = {"kind": self.kind, "mode": self.mode, "radius_mm": self.radius, "points": len(self.points)}
        if self.filament is not None:
            d["filament"] = self.filament
        if self.object is not None:
            d["object"] = self.object
        return d

    @property
    def state(self) -> int:
        if self.kind == "colour" and self.mode == "enforce":
            return int(self.filament or 0)
        return MODES[self.mode]


# ------------------------------------------------------------------------------------------ checking a request
def _point(v: Any) -> tuple[float, float, float] | None:
    if not isinstance(v, (list, tuple)) or len(v) != 3:
        return None
    try:
        out = tuple(float(x) for x in v)
    except (TypeError, ValueError):
        return None
    if any(isinstance(x, bool) for x in v) or not all(math.isfinite(x) for x in out):
        return None
    return out  # type: ignore[return-value]


def check_strokes(raw: Any) -> list[Stroke]:
    """``paint`` from a slice request -> strokes. Raises a 422 in a sentence. Each stroke is
    ``{kind: supports|seam, mode: enforce|block|erase, radius_mm, points: [[x, y, z], ...]}`` (or one ``centre``), in
    plate millimetres; optional ``object`` limits it to one object id from POST /v1/slicer/objects."""
    if not isinstance(raw, list):
        raise PaintError(422, "paint must be a list of strokes.",
                         "Send paint as [{kind, mode, radius_mm, points}].")
    out: list[Stroke] = []
    total = 0
    for n, s in enumerate(raw, start=1):
        if not isinstance(s, dict):
            raise PaintError(422, f"Paint stroke {n} is not a stroke.", "Each stroke is {kind, mode, radius_mm, points}.")
        kind, mode = s.get("kind"), s.get("mode")
        if kind not in KINDS:
            raise PaintError(422, f"Paint stroke {n} paints {kind!r}, which is not something the hub can paint.",
                             f"Use one of: {', '.join(KINDS)}.")
        if mode not in KIND_MODES[kind]:
            raise PaintError(422, f"Paint stroke {n} has the mode {mode!r}, which {kind.replace('_', ' ')} painting "
                             "does not have.", f"Use one of: {', '.join(KIND_MODES[kind])}.")
        fil = s.get("filament")
        if kind == "colour" and mode == "enforce":
            if isinstance(fil, bool) or not isinstance(fil, int) or not (1 <= fil <= MAX_FILAMENT):
                raise PaintError(422, f"Paint stroke {n} paints a colour but does not say which filament (filament: 1 "
                                 f"is the first, up to {MAX_FILAMENT}).", "Choose the filament to paint with.")
        else:
            fil = None
        r = s.get("radius_mm")
        if isinstance(r, bool) or not isinstance(r, (int, float)) or not (MIN_RADIUS_MM <= float(r) <= MAX_RADIUS_MM):
            raise PaintError(422, f"Paint stroke {n} needs a brush size between {MIN_RADIUS_MM:g} and "
                             f"{MAX_RADIUS_MM:g} mm (radius_mm).", "For example 3.")
        pts_raw = s.get("points")
        if pts_raw is None and "centre" in s:
            pts_raw = [s["centre"]]
        if not isinstance(pts_raw, list) or not pts_raw:
            raise PaintError(422, f"Paint stroke {n} has no points.", "Send points as [[x, y, z], ...] in plate millimetres.")
        pts = [_point(p) for p in pts_raw]
        if any(p is None for p in pts):
            raise PaintError(422, f"A point in paint stroke {n} is not three numbers.",
                             "Each point is [x, y, z] in plate millimetres.")
        total += len(pts)
        if total > MAX_STROKE_POINTS:
            raise PaintError(422, f"The painting has more than {MAX_STROKE_POINTS:,} points.",
                             "Paint with a bigger brush, or in fewer strokes.")
        out.append(Stroke(kind, mode, float(r), pts, s.get("object"), fil))  # type: ignore[arg-type]
    return out


def support_plan(strokes: Iterable[Stroke], current: dict[str, Any], locks: Iterable[str] = ()) -> tuple[dict[str, str], list[str]]:
    """What the slice's support settings must be for the painted support to act (see the module docstring).
    -> (settings to set, sentences for the customer). Raises a 422 if a needed setting is locked."""
    strokes = [s for s in strokes if s.kind == "supports"]
    if not strokes:
        return {}, []
    enforce = any(s.mode == "enforce" for s in strokes)
    block = any(s.mode == "block" for s in strokes)
    on = str(_first(current.get("enable_support"))).strip().lower() in ("1", "true")
    style = str(_first(current.get("support_type")) or "normal(auto)")
    base = style.split("(")[0] or "normal"
    if on:
        if style.endswith("(manual)"):
            return {}, ["Support is set to the places you paint only, so only the places painted green get support."]
        return {}, ["Support stays automatic: places painted green get support as well, and places painted red never do."]
    if not enforce:
        return {}, (["Support is switched off, so painting where support must not go changes nothing."] if block else [])
    want = {"enable_support": "1", "support_type": f"{base}(manual)"}
    locked = sorted(k for k in want if k in set(locks))
    if locked:
        raise PaintError(422, "You painted where support goes, but support is switched off and "
                         f"{' and '.join(locked)} {'is' if len(locked) == 1 else 'are'} locked, so it cannot be switched on. "
                         "Nothing was sliced.", "Unlock it, or switch support on yourself.")
    return want, [f"Support was switched off, so it is switched on for the places you painted green only "
                  f"({base} support, placed by hand): nothing else gets support."]


def filament_limit(machine: dict[str, Any]) -> int:
    """How many filaments this printer can print with in one job: one per head (``nozzle_diameter`` has one entry per
    head: 4 on the Snapmaker U1), or up to ``MAX_FILAMENT`` with a filament changer feeding one head
    (``single_extruder_multi_material`` 1, a Bambu with an AMS)."""
    nd = machine.get("nozzle_diameter")
    heads = len(nd) if isinstance(nd, list) and nd else 1
    if str(_first(machine.get("single_extruder_multi_material"))).strip() in ("1", "true"):
        return MAX_FILAMENT
    return max(1, min(heads, MAX_FILAMENT))


def colour_plan(strokes: Iterable[Stroke], filaments: list[str], limit: int) -> tuple[list[str], list[str]]:
    """The filament presets a colour-painted slice must load, and sentences for the customer. Painting with filament 3
    needs three filaments in the slice: a slice that names fewer gets the last one named again (the same material; the
    colour is whatever is in that head). Raises a 422 past what the printer can print with."""
    need = max((s.filament or 0 for s in strokes if s.kind == "colour"), default=0)
    if need == 0:
        return list(filaments), []
    if need > limit:
        if limit == 1:
            raise PaintError(422, "This printer prints with one filament at a time (one head and no filament changer), "
                             "so a painted colour cannot be printed on it. Nothing was sliced.",
                             "Clear the colour painting, or slice for a printer with more than one head.")
        raise PaintError(422, f"You painted with filament {need}, but this printer prints with {limit} at most. "
                         "Nothing was sliced.", f"Paint with filaments 1 to {limit}.")
    if len(filaments) >= need:
        return list(filaments), []
    out = list(filaments) + [filaments[-1]] * (need - len(filaments))
    added = list(range(len(filaments) + 1, need + 1))
    which = f"filament {added[0]}" if len(added) == 1 else f"filaments {', '.join(map(str, added[:-1]))} and {added[-1]}"
    return out, [f"Your painting uses filament {need}, so the slice uses {need} filaments: {which} "
                 f"{'is' if len(added) == 1 else 'are'} {filaments[-1]}, the same as filament {len(filaments)}."]


def filament_colours(n: int, own: list[str], loaded: list[str | None], preset: list[str | None]) -> list[str | None]:
    """The colour of each of the slice's ``n`` filaments, one rule for the picker and the file alike: the customer's own
    project's colour for that filament, else the colour loaded in that head now, else the filament preset's own."""
    out: list[str | None] = []
    for i in range(n):
        c = (own[i] if i < len(own) else None) or (loaded[i] if i < len(loaded) else None) or \
            (preset[i] if i < len(preset) else None)
        out.append(c or None)
    return out


def slice_colours(n: int, own: list[str], loaded: list[str | None], preset: list[str | None],
                  fallback: list[str]) -> list[str]:
    """``filament_colours`` with every gap filled from ``fallback`` (the colours the project being painted already
    carries: Orca's own default for an STL it saved), so the list is complete and the picker and the file agree."""
    chosen = filament_colours(n, own, loaded, preset)
    return [c or (fallback[i] if i < len(fallback) else (fallback[0] if fallback else ORCA_DEFAULT_COLOUR))
            for i, c in enumerate(chosen)]


# What Orca gives a filament with no colour of its own (measured: a U1 project exported from an STL carries "#F2754E").
ORCA_DEFAULT_COLOUR = "#F2754E"


def describe_filaments(colours: list[str | None], presets: list[str]) -> list[dict[str, Any]]:
    """[{number, colour, name, preset}]: each filament of the slice, its colour as a hex and in words ("black")."""
    from .. import colour_names
    out = []
    for i, c in enumerate(colours):
        hx = colour_names.normalise_hex(c) if c else None
        out.append({"number": i + 1, "colour": hx, "name": colour_names.colour_name(hx) if hx else colour_names.UNKNOWN,
                    "preset": presets[i] if i < len(presets) else None})
    return out


# Orca 2.4.2's own labels for fuzzy_skin (read from the binary, in this order): none "Painted only", external "Contour",
# all "Contour and hole", allwalls "All walls"; disabled_fuzzy switches painted fuzzy skin off as well (its warning: "Fuzzy
# skin is disabled, painted fuzzy skin will not take effect!").
ORCA_DEFAULT_FUZZY = "disabled_fuzzy"
FUZZY_WHERE = {"external": "the outside of the model", "hole": "the holes", "all": "the outside and the holes",
               "allwalls": "every wall"}


def fuzzy_plan(strokes: Iterable[Stroke], current: dict[str, Any], locks: Iterable[str] = ()) -> tuple[dict[str, str], list[str]]:
    """What ``fuzzy_skin`` must be for painted fuzzy skin to act -> (settings to set, sentences). MEASURED on 2.4.2 (a
    10 mm cylinder painted up one side, tests/test_slicer_paint.py): with ``none`` ("Painted only", Orca's default) ONLY
    the painted side is fuzzy; with ``disabled_fuzzy`` the painting does nothing, so it is set to ``none``; with
    ``external`` the whole outside is fuzzy painted or not. A preset silent about it gets Orca's default, which is
    ``disabled_fuzzy``, so it is set then too. Raises a 422 if the needed setting is locked."""
    if not any(s.kind == "fuzzy_skin" and s.mode == "enforce" for s in strokes):
        return {}, []
    # A preset that does not mention fuzzy_skin gets Orca's built-in default, which is disabled_fuzzy (measured: the
    # Snapmaker U1's presets do not set it, and the project Orca saves from them carries "fuzzy_skin": "disabled_fuzzy").
    v = str(_first(current.get("fuzzy_skin")) or ORCA_DEFAULT_FUZZY).strip()
    if v == "disabled_fuzzy":
        if "fuzzy_skin" in set(locks):
            raise PaintError(422, "You painted fuzzy skin, but fuzzy skin is set to off (which ignores painting too) and "
                             "that setting is locked. Nothing was sliced.", "Unlock fuzzy skin, or set it yourself.")
        return {"fuzzy_skin": "none"}, ["Fuzzy skin was set to off, which ignores painting too, so it is now set to "
                                        "painted places only: only the places you painted get fuzzy skin."]
    if v == "none":
        return {}, ["Only the places you painted get fuzzy skin."]
    return {}, [f"Fuzzy skin is already on for {FUZZY_WHERE.get(v, v)} everywhere, so painting adds it only where that "
                "setting does not reach."]


def _first(v: Any) -> Any:
    return v[0] if isinstance(v, list) and v else v


def dabs_of(strokes: list[Stroke]) -> list[Dab]:
    out: list[Dab] = []
    for si, s in enumerate(strokes):
        for p in s.points:
            out.append(Dab(s.kind, s.state, p, s.radius, len(out), si, s.object))
    return out


# ------------------------------------------------------------------------------------------ geometry
Vec = tuple[float, float, float]


def _sub(a: Vec, b: Vec) -> Vec:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a: Vec, b: Vec) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _d2(a: Vec, b: Vec) -> float:
    return (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2


def closest_d2(p: Vec, a: Vec, b: Vec, c: Vec) -> float:
    """Squared distance from ``p`` to the triangle ``abc`` (Ericson, Real-Time Collision Detection, 5.1.5)."""
    ab, ac, ap = _sub(b, a), _sub(c, a), _sub(p, a)
    d1, d2 = _dot(ab, ap), _dot(ac, ap)
    if d1 <= 0 and d2 <= 0:
        return _d2(p, a)
    bp = _sub(p, b)
    d3, d4 = _dot(ab, bp), _dot(ac, bp)
    if d3 >= 0 and d4 <= d3:
        return _d2(p, b)
    vc = d1 * d4 - d3 * d2
    if vc <= 0 and d1 >= 0 and d3 <= 0:
        v = d1 / (d1 - d3)
        return _d2(p, (a[0] + v * ab[0], a[1] + v * ab[1], a[2] + v * ab[2]))
    cp = _sub(p, c)
    d5, d6 = _dot(ab, cp), _dot(ac, cp)
    if d6 >= 0 and d5 <= d6:
        return _d2(p, c)
    vb = d5 * d2 - d1 * d6
    if vb <= 0 and d2 >= 0 and d6 <= 0:
        w = d2 / (d2 - d6)
        return _d2(p, (a[0] + w * ac[0], a[1] + w * ac[1], a[2] + w * ac[2]))
    va = d3 * d6 - d5 * d4
    if va <= 0 and (d4 - d3) >= 0 and (d5 - d6) >= 0:
        w = (d4 - d3) / ((d4 - d3) + (d5 - d6))
        return _d2(p, (b[0] + w * (c[0] - b[0]), b[1] + w * (c[1] - b[1]), b[2] + w * (c[2] - b[2])))
    den = 1.0 / (va + vb + vc)
    v, w = vb * den, vc * den
    q = (a[0] + ab[0] * v + ac[0] * w, a[1] + ab[1] * v + ac[1] * w, a[2] + ab[2] * v + ac[2] * w)
    return _d2(p, q)


IN, OUT, PART = 1, 0, 2


def _status(tri: tuple[Vec, Vec, Vec], d: Dab) -> int:
    r2 = d.r * d.r
    if all(_d2(v, d.c) <= r2 for v in tri):
        return IN                       # a ball is convex: all three corners inside means the whole triangle is
    return PART if closest_d2(d.c, *tri) <= r2 else OUT


def _mid(a: Vec, b: Vec) -> Vec:
    return ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, (a[2] + b[2]) / 2)


def _kids(t: tuple[Vec, Vec, Vec]) -> list[tuple[Vec, Vec, Vec]]:
    """The four children of a 4-way split IN THE ORDER THEY ARE WRITTEN: centre, then the v2, v1 and v0 corners
    (geometric children (v0,a,c) (a,v1,b) (b,v2,c) (a,b,c), written in reverse; cad/model_paint.py ``_ORDER_4``)."""
    v0, v1, v2 = t
    a, b, c = _mid(v0, v1), _mid(v1, v2), _mid(v2, v0)
    return [(a, b, c), (b, v2, c), (a, v1, b), (v0, a, c)]


# ------------------------------------------------------------------------------------------ the tree
# A node is ("L", state) or ("S", sides, special, [children in written order]), as cad/model_paint._tree reads it.
def parse(code: str | None):
    if not code:
        return ("L", 0)
    from ..cad import model_paint
    return model_paint._tree(code)          # ValueError on a string that does not parse


def serialise(node) -> str | None:
    """-> the attribute value, or None for "nothing painted" (the attribute is then left off)."""
    nib: list[int] = []

    def go(n) -> None:
        if n[0] == "L":
            st = n[1]
            if st < 3:
                nib.append(st << 2)
            else:
                nib.extend((0xC, st - 3))
            return
        nib.append((n[1] & 3) | (n[2] << 2))
        for ch in n[3]:
            go(ch)
    go(node)
    if nib == [0]:
        return None
    return "".join("%X" % x for x in reversed(nib))


@dataclass
class _Counts:
    touched: int = 0
    split: int = 0
    kept_unreadable: int = 0
    leaves: int = 0


def _state_at(p: Vec, dabs: list[Dab], base: int) -> int:
    st = base
    for d in dabs:                                    # in painting order: the last dab over a point wins
        if _d2(p, d.c) <= d.r * d.r:
            st = d.state
    return st


def _build(tri, dabs: list[Dab], base: int, depth: int, counts: _Counts):
    live = []
    partial = False
    for d in dabs:
        s = _status(tri, d)
        if s != OUT:
            live.append((d, s))
            partial = partial or s == PART
    if not live:
        return ("L", base)
    if not partial:
        return ("L", live[-1][0].state)
    edge = max(_d2(tri[0], tri[1]), _d2(tri[1], tri[2]), _d2(tri[2], tri[0])) ** 0.5
    min_leaf = min(MAX_LEAF_MM, max(MIN_LEAF_MM, MIN_LEAF_FRACTION * min(d.r for d, _ in live)))
    if depth >= MAX_DEPTH or edge <= min_leaf:
        cen = ((tri[0][0] + tri[1][0] + tri[2][0]) / 3, (tri[0][1] + tri[1][1] + tri[2][1]) / 3,
               (tri[0][2] + tri[1][2] + tri[2][2]) / 3)
        return ("L", _state_at(cen, [d for d, _ in live], base))
    sub = [d for d, _ in live]
    kids = [_build(k, sub, base, depth + 1, counts) for k in _kids(tri)]
    if all(k[0] == "L" and k[1] == kids[0][1] for k in kids):
        return ("L", kids[0][1])
    counts.split += 1
    return ("S", 3, 0, kids)


def _compose(node, tri, dabs: list[Dab], depth: int, counts: _Counts):
    """The customer's own painting ``node`` on ``tri`` with ``dabs`` painted over it. A 2- or 3-way split (which only
    another slicer writes, and whose geometry is not fully established, see model_paint) is kept exactly as it was."""
    if node[0] == "L":
        return _build(tri, dabs, node[1], depth, counts)
    if node[1] != 3:
        counts.kept_unreadable += 1
        return node
    live = [d for d in dabs if _status(tri, d) != OUT]
    if not live:
        return node
    kids = [_compose(ch, k, live, depth + 1, counts) for ch, k in zip(node[3], _kids(tri))]
    if all(k[0] == "L" and k[1] == kids[0][1] for k in kids):
        return ("L", kids[0][1])
    return ("S", 3, 0, kids)


def paint_triangle(code: str | None, tri: tuple[Vec, Vec, Vec], dabs: list[Dab], counts: _Counts | None = None) -> str | None:
    """The new attribute value for one triangle (corners in plate mm, in the file's v1 v2 v3 order) with ``dabs`` painted
    over the code it already carries. Unreadable existing paint is kept unchanged."""
    counts = counts or _Counts()
    try:
        node = parse(code)
    except ValueError:
        counts.kept_unreadable += 1
        return code
    return serialise(_compose(node, tri, dabs, 0, counts))


# ------------------------------------------------------------------------------------------ the meshes in a 3MF
@dataclass
class _Mesh:
    file: str
    oid: str
    verts: Any
    tris: Any
    # (top object id, transform to plate mm) for every place this mesh is drawn
    uses: list[tuple[str, tuple]] = field(default_factory=list)


def _meshes(path: Path) -> tuple[list[_Mesh], list[str], float]:
    """Every printable mesh in the 3MF with each place it is drawn. -> (meshes, top object ids in build order, unit)."""
    with zipfile.ZipFile(path) as z:
        infos = [i for i in z.infolist() if i.filename.lower().endswith(".model")]
        if sum(i.file_size for i in infos) > P.MAX_MODEL_BYTES:
            raise PaintError(422, "This model is too large for the hub to paint.", "Paint a smaller model.")
        root = P._root_model(z)
        parsed = P._Parsed()
        budget = [0]
        try:
            for info in infos:
                P._parse_model(z, info, parsed, info.filename == root, budget)
        except P.PreviewError as e:
            raise PaintError(422, e.reason, e.fix) from None
        _palette, bambu = P._bambu_settings(z)
    meshes: dict[tuple[str, str], _Mesh] = {}
    tops: list[str] = []

    def walk(file: str, oid: str, m: tuple, depth: int, top: str, part: str | None) -> None:
        o = parsed.objs.get((file, oid))
        if o is None or depth > 8:
            return
        if o.verts is not None:
            if o.type != "model":
                return
            pinfo = bambu.get(top, {}).get("parts", {}).get(part or "", {})
            if part is not None and pinfo and not pinfo["geometry"]:
                return                                   # a modifier, a support blocker shape...: not printed, not painted
            mm = meshes.get((file, oid))
            if mm is None:
                mm = meshes[(file, oid)] = _Mesh(file, oid, o.verts, o.tris)
            mm.uses.append((top, m))
            return
        for cf, cid, cm in o.comps:
            walk(cf, cid, P._then(cm, m), depth + 1, top, cid if depth == 0 else part)

    for fname, oid, m in parsed.items:
        if oid not in tops:
            tops.append(oid)
        walk(fname, oid, m, 0, oid, None)
    triangles = sum(len(mm.tris) // 3 for mm in meshes.values())
    if triangles > MAX_PAINT_TRIANGLES:
        raise PaintError(422, f"This model has {triangles:,} triangles, more than the hub can paint "
                              f"({MAX_PAINT_TRIANGLES:,}).", "Paint a simpler version of the model, or paint it on the Mac.")
    return list(meshes.values()), tops, parsed.unit


def _world(verts: Any, m: tuple, scale: float) -> list[Vec]:
    v = verts.tolist()
    m0, m1, m2, m3, m4, m5, m6, m7, m8, m9, m10, m11 = m
    return [((x * m0 + y * m3 + z * m6 + m9) * scale, (x * m1 + y * m4 + z * m7 + m10) * scale,
             (x * m2 + y * m5 + z * m8 + m11) * scale) for x, y, z in zip(v[0::3], v[1::3], v[2::3])]


def object_triangles(path: Path) -> list[tuple[str, list[Vec]]]:
    """[(top object id, every corner of every triangle in plate mm, three per triangle)] in build order. An STL is one
    object, id "1"."""
    if path.suffix.lower() == ".stl":
        try:
            xyz = P.read_stl_triangles(path).xyz
        except P.PreviewError as e:
            raise PaintError(422, e.reason, e.fix) from None
        return [("1", [(xyz[i], xyz[i + 1], xyz[i + 2]) for i in range(0, len(xyz), 3)])]
    meshes, tops, unit = _meshes(path)
    per: dict[str, list[Vec]] = {}
    for mm in meshes:
        for top, m in mm.uses:
            w = _world(mm.verts, m, unit)
            n = len(w)
            t = mm.tris
            pts = per.setdefault(top, [])
            for i in range(0, len(t) - 2, 3):
                if 0 <= t[i] < n and 0 <= t[i + 1] < n and 0 <= t[i + 2] < n:
                    pts.extend((w[t[i]], w[t[i + 1]], w[t[i + 2]]))
    return [(t, per[t]) for t in tops if per.get(t)]


@dataclass(frozen=True)
class Move:
    """Where Orca put an object, as plate-frame point -> plate-frame point: ``p' = m @ p + t`` with ``m`` row-major and a
    turn (or a turn and a uniform scale ``scale``), never a shear."""
    m: tuple[float, ...]
    t: Vec
    scale: float = 1.0

    def __call__(self, p: Vec) -> Vec:
        m = self.m
        return (m[0] * p[0] + m[1] * p[1] + m[2] * p[2] + self.t[0], m[3] * p[0] + m[4] * p[1] + m[5] * p[2] + self.t[1],
                m[6] * p[0] + m[7] * p[1] + m[8] * p[2] + self.t[2])

    @property
    def turned_deg(self) -> float:
        """How far it was turned about the vertical, for the summary."""
        return round(math.degrees(math.atan2(self.m[3], self.m[0])), 2)


def _cross(a: Vec, b: Vec) -> Vec:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _inv3(c: list[Vec]) -> list[list[float]] | None:
    """Inverse of the matrix whose COLUMNS are ``c``, or None if it is (nearly) singular."""
    a, b, d = c
    det = _dot(a, _cross(b, d))
    if abs(det) < 1e-9:
        return None
    r0, r1, r2 = _cross(b, d), _cross(d, a), _cross(a, b)          # rows of the inverse, times det
    return [[x / det for x in r0], [x / det for x in r1], [x / det for x in r2]]


def _fit(pa: list[Vec], pb: list[Vec]) -> Move | None:
    """The turn-and-shift taking ``pa`` onto ``pb`` (corresponding points), read off four well-spread points."""
    p0 = pa[0]
    i1 = max(range(len(pa)), key=lambda i: _d2(pa[i], p0))
    d1 = _sub(pa[i1], p0)
    if _dot(d1, d1) < 1e-12:
        return None
    i2 = max(range(len(pa)), key=lambda i: _dot(c := _cross(d1, _sub(pa[i], p0)), c))
    d2 = _sub(pa[i2], p0)
    n = _cross(d1, d2)
    if _dot(n, n) < 1e-12:
        return None
    i3 = max(range(len(pa)), key=lambda i: abs(_dot(n, _sub(pa[i], p0))))
    d3 = _sub(pa[i3], p0)
    q0 = pb[0]
    e1, e2 = _sub(pb[i1], q0), _sub(pb[i2], q0)
    if abs(_dot(n, d3)) < 1e-6 * math.sqrt(_dot(n, n)) * math.sqrt(_dot(d1, d1)):
        # A flat object: its own normal is the third direction, scaled like its sides.
        nb = _cross(e1, e2)
        d3, e3 = n, nb
    else:
        e3 = _sub(pb[i3], q0)
    inv = _inv3([d1, d2, d3])
    if inv is None:
        return None
    E = [e1, e2, e3]
    # m = E * D^-1, with E's columns e1 e2 e3 and D^-1's rows inv
    m = tuple(sum(E[k][r] * inv[k][c] for k in range(3)) for r in range(3) for c in range(3))
    t = (q0[0] - (m[0] * p0[0] + m[1] * p0[1] + m[2] * p0[2]), q0[1] - (m[3] * p0[0] + m[4] * p0[1] + m[5] * p0[2]),
         q0[2] - (m[6] * p0[0] + m[7] * p0[1] + m[8] * p0[2]))
    cols = [(m[0], m[3], m[6]), (m[1], m[4], m[7]), (m[2], m[5], m[8])]
    sc = [math.sqrt(_dot(c, c)) for c in cols]
    s = sum(sc) / 3
    if s <= 0 or any(abs(x - s) > 1e-3 * s for x in sc) or any(abs(_dot(cols[i], cols[j])) > 1e-3 * s * s
                                                              for i, j in ((0, 1), (0, 2), (1, 2))):
        return None                                   # not a turn: a shear or an uneven stretch has no sensible brush
    return Move(m, t, s)


def frame_moves(original: Path, project: Path, *, tol_mm: float = 0.02) -> dict[str, Move]:
    """Where Orca put each object when it saved ``original`` as ``project``: {project's top object id: Move}. Objects
    are matched by position (as object_settings does). Orca keeps the triangles in order (measured on 2.4.2), and its
    arrange may TURN an object as well as move it (measured: a cylinder turned 14 degrees), so the move is read off the
    triangles themselves and then checked on them: every corner must land where the original's does. Anything else
    (re-meshed, sheared) is refused with a 422 rather than painted in the wrong place."""
    a, b = object_triangles(original), object_triangles(project)
    fix = "Open the file in OrcaSlicer, save it as a project, and paint that file."
    if len(a) != len(b):
        raise PaintError(422, f"OrcaSlicer saw {len(b)} objects in this file where the hub saw {len(a)}, so where you "
                         "painted cannot be found. Nothing was sliced.", fix)
    out: dict[str, Move] = {}
    for (_ia, pa), (ib, pb) in zip(a, b):
        step = max(1, len(pa) // 3000)
        mv = _fit(pa[::step], pb[::step]) if len(pa) == len(pb) and pa else None
        if mv is None or any(_d2(mv(pa[i]), pb[i]) > tol_mm * tol_mm for i in range(0, len(pa), step)):
            raise PaintError(422, "OrcaSlicer reshaped the model while preparing it, so where you painted cannot be "
                             "found. Nothing was sliced.", fix)
        out[ib] = mv
    return out


# ------------------------------------------------------------------------------------------ writing the copy
PROJECT_SETTINGS = "Metadata/project_settings.config"


def _with_colours(raw: bytes, colours: list[str]) -> bytes:
    """The project's settings with ``filament_colour`` set to ``colours``. Everything else is left as it was."""
    import json
    try:
        doc = json.loads(raw)
    except ValueError:
        raise PaintError(422, "The prepared project's settings could not be read, so the colours could not be set. "
                         "Nothing was sliced.") from None
    if not isinstance(doc, dict):
        raise PaintError(422, "The prepared project's settings are not what OrcaSlicer writes. Nothing was sliced.")
    doc["filament_colour"] = list(colours)
    return json.dumps(doc, indent=4).encode()


def project_colours(project: str | Path) -> list[str]:
    """The ``filament_colour`` list a project carries ([] when it has none)."""
    import json
    try:
        with zipfile.ZipFile(project) as z:
            doc = json.loads(z.read(PROJECT_SETTINGS))
    except (KeyError, ValueError, OSError, zipfile.BadZipFile):
        return []
    got = doc.get("filament_colour") if isinstance(doc, dict) else None
    return [str(c) for c in got] if isinstance(got, list) else []


_TAG_RE = re.compile(rb'<object\b[^>]*>|<triangle\b[^>]*?/>')
_OID_RE = re.compile(rb'\bid="([^"]*)"')


def _attr_re(name: str) -> re.Pattern[bytes]:
    return re.compile(rb'\s' + name.encode() + rb'="([^"]*)"')


class _Grid:
    """Dabs bucketed by a coarse grid, so a triangle only looks at the dabs near it."""

    def __init__(self, dabs: list[Dab]):
        self.cell = max(1.0, 2 * max(d.r for d in dabs))
        self.cells: dict[tuple[int, int, int], list[Dab]] = {}
        for d in dabs:
            lo = [int(math.floor((d.c[k] - d.r) / self.cell)) for k in range(3)]
            hi = [int(math.floor((d.c[k] + d.r) / self.cell)) for k in range(3)]
            for i in range(lo[0], hi[0] + 1):
                for j in range(lo[1], hi[1] + 1):
                    for k in range(lo[2], hi[2] + 1):
                        self.cells.setdefault((i, j, k), []).append(d)
        self.all = dabs
        self.lo = [min(d.c[k] - d.r for d in dabs) for k in range(3)]
        self.hi = [max(d.c[k] + d.r for d in dabs) for k in range(3)]

    def near(self, tri: tuple[Vec, Vec, Vec]) -> list[Dab]:
        lo = [min(v[k] for v in tri) for k in range(3)]
        hi = [max(v[k] for v in tri) for k in range(3)]
        if any(hi[k] < self.lo[k] or lo[k] > self.hi[k] for k in range(3)):
            return []
        a = [int(math.floor(lo[k] / self.cell)) for k in range(3)]
        b = [int(math.floor(hi[k] / self.cell)) for k in range(3)]
        n = (b[0] - a[0] + 1) * (b[1] - a[1] + 1) * (b[2] - a[2] + 1)
        if n > 64:                                    # a triangle much bigger than the brush: test every dab's box
            found = [d for d in self.all
                     if all(lo[k] - d.r <= d.c[k] <= hi[k] + d.r for k in range(3))]
        else:
            seen: dict[int, Dab] = {}
            for i in range(a[0], b[0] + 1):
                for j in range(a[1], b[1] + 1):
                    for k in range(a[2], b[2] + 1):
                        for d in self.cells.get((i, j, k), ()):
                            seen[d.order] = d
            found = list(seen.values())
        found.sort(key=lambda d: d.order)
        return found


def write_project(project: str | Path, dst: str | Path, strokes: list[Stroke], *,
                  moves: dict[str, Move] | None = None, filament_colours: list[str] | None = None) -> dict[str, Any]:
    """Copy the Orca project ``project`` to ``dst`` with ``strokes`` painted on its meshes. ``moves`` carries the
    strokes, per top object, to where Orca put it (see ``frame_moves``). ``filament_colours``, when given, is the project's
    whole ``filament_colour`` list, one per filament of the slice (see ``project_colours``). -> a summary. ``dst`` is
    replaced atomically; nothing else is touched."""
    src, dst = Path(project), Path(dst)
    meshes, _tops, unit = _meshes(src)
    dabs = dabs_of(strokes)
    moves = moves or {}
    # (file, object id) -> {triangle index: [(world triangle, dabs) per place it is drawn]}
    edits: dict[str, dict[str, dict[int, list[tuple[tuple[Vec, Vec, Vec], dict[str, list[Dab]]]]]]] = {}
    hit_strokes: set[int] = set()
    touched = {k: 0 for k in KINDS}
    for mm in meshes:
        for top, m in mm.uses:
            mv = moves.get(top)
            mine = [Dab(d.kind, d.state, mv(d.c) if mv else d.c, d.r * (mv.scale if mv else 1.0), d.order, d.stroke)
                    for d in dabs if d.object is None or str(d.object) == str(top)]
            if not mine:
                continue
            grid = _Grid(mine)
            w = _world(mm.verts, m, unit)
            n = len(w)
            t = mm.tris
            per = edits.setdefault(mm.file, {}).setdefault(mm.oid, {})
            for i in range(len(t) // 3):
                a, b, c = t[3 * i], t[3 * i + 1], t[3 * i + 2]
                if not (0 <= a < n and 0 <= b < n and 0 <= c < n):
                    continue
                tri = (w[a], w[b], w[c])
                near = [d for d in grid.near(tri) if _status(tri, d) != OUT]
                if not near:
                    continue
                by_kind: dict[str, list[Dab]] = {}
                for d in near:
                    by_kind.setdefault(d.kind, []).append(d)
                    hit_strokes.add(d.stroke)
                per.setdefault(i, []).append((tri, by_kind))
    counts = _Counts()
    attr_res = {k: _attr_re(v) for k, v in KINDS.items()}
    tmp = dst.with_name(dst.name + ".tmp")
    try:
        with zipfile.ZipFile(src) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
            for info in zin.infolist():
                if filament_colours and info.filename == PROJECT_SETTINGS:
                    zout.writestr(info, _with_colours(zin.read(info), filament_colours))
                    continue
                fe = edits.get(info.filename)
                if not fe or not any(fe.values()):
                    zout.writestr(info, zin.read(info))
                    continue
                data = zin.read(info)
                with zout.open(info, "w") as out:
                    pos, cur, idx = 0, None, -1
                    for mt in _TAG_RE.finditer(data):
                        tag = mt.group(0)
                        if tag.startswith(b"<object"):
                            om = _OID_RE.search(tag)
                            cur = fe.get(om.group(1).decode() if om else "")
                            idx = -1
                            continue
                        idx += 1
                        if cur is None or idx not in cur:
                            continue
                        new = tag
                        for kind in KINDS:
                            uses = [(tri, bk[kind]) for tri, bk in cur[idx] if kind in bk]
                            if not uses:
                                continue
                            am = attr_res[kind].search(new)
                            code = am.group(1).decode() if am else None
                            before = code
                            for tri, ds in uses:
                                code = paint_triangle(code, tri, ds, counts)
                            if code == before:
                                continue
                            touched[kind] += 1
                            if am:
                                new = new[:am.start()] + new[am.end():]
                            if code:
                                new = new[:-2].rstrip() + b" " + KINDS[kind].encode() + b'="' + code.encode() + b'"/>'
                        if new != tag:
                            out.write(data[pos:mt.start()])
                            out.write(new)
                            pos = mt.end()
                    out.write(data[pos:])
        tmp.replace(dst)
    finally:
        tmp.unlink(missing_ok=True)
    missed = [i + 1 for i in range(len(strokes)) if i not in hit_strokes]
    notes = []
    if missed:
        notes.append(f"{len(missed)} of your {len(strokes)} painted strokes did not touch the model, so "
                     f"{'it was' if len(missed) == 1 else 'they were'} left out.")
    if counts.kept_unreadable:
        notes.append(f"{counts.kept_unreadable} small areas your file had already painted were left exactly as they "
                     "were, under your brush: the hub cannot redraw that kind of painting.")
    return {"strokes": [s.to_dict() for s in strokes], "triangles_painted": touched, "triangles_split": counts.split,
            "strokes_missed": missed, "notes": notes, "project": str(dst)}
