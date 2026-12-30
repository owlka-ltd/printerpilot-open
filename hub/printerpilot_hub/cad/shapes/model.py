"""The shape catalogue's vocabulary: what a starting shape IS, as plain data. Pure Python, no kernel.

A catalogue entry is DECLARATIVE: an id, a name a non-engineer understands, a category, and a list of parameters, each
with a label, a unit, a valid range and a default. The app draws its picker and its parameter screen from this and from
nothing else, so adding a shape on the hub needs no app change. The builder for each entry lives in ``build_*.py`` and
is the only part that touches the kernel.

THE RULES
  * Millimetres and degrees, as everywhere else in the design language. A parameter that is a ratio says ``%``.
  * Every number has a range and a default, and the default builds a part that passes the printability checks.
  * A parameter is one of: num, int, bool, choice, points. There is no free-form string and no field that could carry a
    script, a path or a command (``test_cad_shapes.py`` walks the catalogue to keep it that way).
  * A constraint between parameters ("the hole must be smaller than the part") is a ``check`` function that returns one
    plain sentence, or None. It is pure, so the hub process can refuse a request without loading the kernel.
  * An entry that is in the catalogue but cannot build is worse than one that is absent: ``test_cad_shapes.py`` builds
    every entry at its defaults and at its range extremes.
"""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from typing import Any, Callable

KINDS = ("num", "int", "bool", "choice", "points")
# closed: a flat outline with straight sides. smooth: a closed outline with a smooth curve through the points.
# open: a line or path. profile: half a cross-section to the right of a middle line, to be spun round it.
DRAWINGS = ("closed", "smooth", "open", "profile")
POINT_EXTENT_MM = 300.0           # a drawn point may be this far from the middle, either way
MAX_POINTS = 64


@dataclass(frozen=True)
class Param:
    name: str
    kind: str                                   # num | int | bool | choice | points
    label: str                                  # "wall thickness"
    unit: str = "mm"                            # mm | degrees | % | "" (a count or a switch)
    lo: float | None = None                     # for points: the fewest points
    hi: float | None = None                     # for points: the most points
    default: Any = None
    step: float | None = None                   # how far one tap of a stepper moves it
    choices: tuple[tuple[str, str], ...] = ()   # (value, label)
    help: str = ""                              # one plain sentence under the control
    when: tuple[str, Any] | None = None         # only matters when <param> == <value>; the app hides it otherwise
    group: str = ""                             # "Size", "Holes", "Finish": how the app groups the controls
    drawing: str = ""                           # points only: how the drawing is read, one of DRAWINGS

    @property
    def right_half(self) -> bool:
        return self.drawing == "profile"

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"name": self.name, "kind": self.kind, "label": self.label, "default": self.default}
        if self.unit:
            d["unit"] = self.unit
        if self.kind in ("num", "int"):
            d["min"], d["max"] = self.lo, self.hi
            d["step"] = self.step if self.step is not None else (1 if self.kind == "int" else _auto_step(self.lo, self.hi))
        if self.kind == "points":
            d["min_points"], d["max_points"] = int(self.lo), int(self.hi)
            d["extent"] = POINT_EXTENT_MM
            d["drawing"] = self.drawing
        if self.choices:
            d["choices"] = [{"value": v, "label": lab} for v, lab in self.choices]
        if self.help:
            d["help"] = self.help
        if self.when is not None:
            d["when"] = {"param": self.when[0], "equals": self.when[1]}
        if self.group:
            d["group"] = self.group
        return d


def _auto_step(lo: float | None, hi: float | None) -> float:
    span = (hi or 0) - (lo or 0)
    return 0.1 if span <= 5 else 0.5 if span <= 30 else 1.0


def N(name, label, lo, hi, default, unit="mm", help="", step=None, when=None, group="") -> Param:
    return Param(name, "num", label, unit, lo, hi, default, step, (), help, when, group)


def I(name, label, lo, hi, default, unit="", help="", when=None, group="") -> Param:      # noqa: E743
    return Param(name, "int", label, unit, lo, hi, default, 1, (), help, when, group)


def B(name, label, default, help="", when=None, group="") -> Param:
    return Param(name, "bool", label, "", None, None, default, None, (), help, when, group)


def C(name, label, choices, default, help="", when=None, group="") -> Param:
    return Param(name, "choice", label, "", None, None, default, None, tuple((v, l) for v, l in choices), help, when, group)


def P(name, label, lo, hi, default, drawing, help="", group="") -> Param:
    """A list of points drawn by the customer, each [across, back] in millimetres from the middle. ``drawing`` says how
    the sketch pad should treat them and how the builder reads them."""
    assert drawing in DRAWINGS, drawing
    return Param(name, "points", label, "mm", lo, hi, default, None, (), help, None, group, drawing)


Check = Callable[[dict[str, Any]], "str | None"]


@dataclass(frozen=True)
class Shape:
    id: str
    name: str                                   # what a customer calls it
    category: str
    blurb: str                                  # one plain sentence
    params: tuple[Param, ...]
    keywords: str = ""                          # extra words search should match: "cube block brick"
    check: Check | None = None                  # cross-parameter sense; returns a sentence or None
    mark: str = ""                              # a hint for the picker: "new", "pro". Unused by the hub.

    def spec(self, name: str) -> Param | None:
        return next((p for p in self.params if p.name == name), None)

    def defaults(self) -> dict[str, Any]:
        return {p.name: _copy(p.default) for p in self.params}

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "category": self.category, "blurb": self.blurb,
                "keywords": self.keywords, "params": [p.to_dict() for p in self.params]}


@dataclass(frozen=True)
class Category:
    id: str
    name: str
    blurb: str
    symbol: str                                 # an SF Symbol name for the picker; the app falls back to a cube

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "blurb": self.blurb, "symbol": self.symbol}


def _copy(v: Any) -> Any:
    return [list(p) if isinstance(p, (list, tuple)) else p for p in v] if isinstance(v, (list, tuple)) else v


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return None
    return float(v)


def fmt(x: float) -> str:
    return f"{x:g}"


# ------------------------------------------------------------------------------------------------ validation
def check_param(p: Param, v: Any) -> tuple[Any, str | None]:
    """-> (clean value, None) or (None, a plain sentence about this one parameter)."""
    u = f" {p.unit}" if p.unit else ""
    if p.kind in ("num", "int"):
        n = _num(v)
        if n is None:
            return None, f"the {p.label} must be a number."
        if p.kind == "int":
            if n != int(n):
                return None, f"the {p.label} must be a whole number."
            n = int(n)
        if n < p.lo or n > p.hi:
            return None, f"the {p.label} must be between {fmt(p.lo)} and {fmt(p.hi)}{u}, not {fmt(n)}."
        return n, None
    if p.kind == "bool":
        if not isinstance(v, bool):
            return None, f"the {p.label} must be true or false."
        return v, None
    if p.kind == "choice":
        ok = [c[0] for c in p.choices]
        if not isinstance(v, str) or v not in ok:
            return None, f"the {p.label} must be one of {', '.join(ok)}."
        return v, None
    if p.kind == "points":
        if not isinstance(v, (list, tuple)) or not p.lo <= len(v) <= p.hi:
            return None, f"the {p.label} needs between {int(p.lo)} and {int(p.hi)} points."
        out = []
        for pt in v:
            if not isinstance(pt, (list, tuple)) or len(pt) != 2 or any(_num(c) is None for c in pt):
                return None, f"every point in the {p.label} must be two numbers (across, back)."
            if any(abs(c) > POINT_EXTENT_MM for c in pt):
                return None, f"every point in the {p.label} must be within {fmt(POINT_EXTENT_MM)} mm of the middle."
            if p.drawing == "profile" and pt[0] < 0:
                return None, f"every point in the {p.label} must be on the right of the middle line, because it is spun round it."
            out.append([float(pt[0]), float(pt[1])])
        return out, None
    raise AssertionError(p.kind)


def check_params(shape: Shape, raw: Any) -> tuple[dict[str, Any], list[str]]:
    """Fill defaults, check every value against its range, then the entry's cross-parameter rule.
    -> (clean parameters, plain sentences). Nothing is clamped and nothing is guessed: a value out of range is refused
    with the number and the limit. Unknown names are refused too, because carrying one silently would build a
    different part from the one described."""
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        return {}, ["the settings must be a set of named values."]
    problems: list[str] = []
    known = {p.name for p in shape.params}
    extra = sorted(set(raw) - known)
    if extra:
        problems.append(f"I do not know what '{extra[0]}' means for this shape. It has: "
                        f"{', '.join(p.name for p in shape.params)}.")
        return {}, problems
    clean: dict[str, Any] = {}
    for p in shape.params:
        if p.name in raw:
            c, why = check_param(p, raw[p.name])
            if why:
                problems.append(why)
            else:
                clean[p.name] = c
        else:
            clean[p.name] = _copy(p.default)
    if not problems and shape.check is not None:
        why = shape.check(clean)
        if why:
            problems.append(why)
    return clean, problems


# ------------------------------------------------------------------------------------------------ the registry
class Catalogue:
    def __init__(self, categories: list[Category], shapes: list[Shape]):
        ids = [s.id for s in shapes]
        assert len(ids) == len(set(ids)), "duplicate shape id"
        cats = {c.id for c in categories}
        assert all(s.category in cats for s in shapes), "a shape names a category that does not exist"
        self.categories = categories
        self.shapes = shapes
        self.by_id = {s.id: s for s in shapes}

    def __contains__(self, shape_id: str) -> bool:
        return shape_id in self.by_id

    def describe(self) -> dict[str, Any]:
        """The whole catalogue as the app receives it. ``version`` changes whenever anything in it does, so the app can
        keep its own cache (thumbnails especially) and throw it away exactly when it has gone stale."""
        body = {"categories": [dict(c.to_dict(), count=sum(1 for s in self.shapes if s.category == c.id))
                               for c in self.categories],
                "shapes": [s.to_dict() for s in self.shapes]}
        digest = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:16]
        return {"version": digest, "units": "millimetres and degrees", **body}
