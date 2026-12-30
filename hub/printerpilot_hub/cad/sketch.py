"""Constrained sketches: points, lines, arcs and circles held in place by rules and measurements, and the solver that
moves the points until every rule is true.

THE DOCUMENT
  {"plane": "flat",
   "points": {"p1": [x, y], ...},                      # millimetres; the LAST SOLVED positions, used as the start
   "entities": [{"id": "l1", "type": "line", "a": "p1", "b": "p2"},
                {"id": "a1", "type": "arc", "centre": "p5", "a": "p6", "b": "p7"},   # anticlockwise from a to b
                {"id": "c1", "type": "circle", "centre": "p8", "r": 5}],
   "constraints": [{"id": "k1", "type": "horizontal", "on": "l1"},
                   {"id": "d1", "type": "distance", "a": "p1", "b": "p2", "value": 40}, ...]}

  Rules: coincident, fixed, horizontal, vertical, parallel, perpendicular, equal, tangent, point_on, symmetric,
  midpoint. Measurements (carry ``value``): distance, distance_x, distance_y, radius, diameter, angle (degrees).
  ``RULES`` below is the one table of which fields each takes.

THE SOLVER. In-house and numpy only, because ``parse`` code runs in the hub process (numpy, no scipy) as well as in the
kernel worker, and python-solvespace is GPL. The unknowns are every point's x and y and every circle's radius; each rule
is one or two residuals that are zero when it holds. Levenberg-Marquardt with ``numpy.linalg.lstsq`` on the damped
system: the damping term penalises the length of each step, so a point no rule touches stays exactly where it was
drawn. Derivatives are by complex step (exact to rounding, so the rank of the Jacobian, and with it the count of
missing measurements, is not blurred by finite-difference noise); every residual is therefore written in operations
that accept a complex number (no abs, no max, no atan2).

THREAT MODEL. Accidents: a finger that adds one rule too many, a sketch that is not closed, a typo in an id. Input is
bounded (``MAX_POINTS`` and friends) so the worst case is measured, not hoped for; nothing here defends against a
document crafted to be slow, beyond those bounds.
"""
from __future__ import annotations

import cmath
import math
import re
import time
from dataclasses import dataclass
from typing import Any, Callable

import numpy as np

from .shapes.defs_sketch import outline_problem, segments_cross

MAX_POINTS = 64
MAX_ENTITIES = 64
MAX_CONSTRAINTS = 200
MAX_ITERATIONS = 100
TOLERANCE = 1e-9           # largest residual (mm, or the sine of an angle) that counts as "holds"
MAX_MM = 5000.0            # nothing a desk printer makes is five metres across; a bigger number is a typo
RANK_TOL = 1e-9            # relative singular-value cut-off for "this direction is pinned"
FREE_TOL = 1e-6            # how much of a point's movement must survive in the null space for it to count as free
MAX_LEAVE_ONE_OUT = 32     # candidates tried when looking for the rule that disagrees, most strained first
LEAVE_ONE_OUT_ITERATIONS = 40
CONFLICT_SEARCH_S = 2.0    # the search stops trying more candidates after this long and reports what it has
_STEP = 1e-30              # complex-step size
ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,31}$")

ENTITY_TYPES = ("line", "arc", "circle")
CURVES = ("arc", "circle")

# Field kinds: "point" | "line" | "curve" | "line|curve". A tuple of field-sets means "one of these shapes".
RULES: dict[str, tuple[dict[str, str], ...]] = {
    "coincident": ({"a": "point", "b": "point"},),
    "fixed": ({"a": "point"},),
    "horizontal": ({"on": "line"}, {"a": "point", "b": "point"}),
    "vertical": ({"on": "line"}, {"a": "point", "b": "point"}),
    "parallel": ({"a": "line", "b": "line"},),
    "perpendicular": ({"a": "line", "b": "line"},),
    "equal": ({"a": "line", "b": "line"}, {"a": "curve", "b": "curve"}),
    "tangent": ({"a": "line", "b": "curve"}, {"a": "curve", "b": "line"}, {"a": "curve", "b": "curve"}),
    "point_on": ({"a": "point", "on": "line|curve"},),
    "symmetric": ({"a": "point", "b": "point", "on": "line"},),
    "midpoint": ({"a": "point", "on": "line"},),
    "distance": ({"a": "point", "b": "point"}, {"on": "line"}),
    "distance_x": ({"a": "point", "b": "point"}, {"on": "line"}),
    "distance_y": ({"a": "point", "b": "point"}, {"on": "line"}),
    "radius": ({"on": "curve"},),
    "diameter": ({"on": "curve"},),
    "angle": ({"a": "line", "b": "line"},),
}
# value range per measurement; distance_x/_y are signed (b minus a), the rest are sizes
MEASURES: dict[str, tuple[float, float]] = {
    "distance": (0.0, MAX_MM), "distance_x": (-MAX_MM, MAX_MM), "distance_y": (-MAX_MM, MAX_MM),
    "radius": (0.01, MAX_MM), "diameter": (0.02, 2 * MAX_MM), "angle": (0.0, 180.0),
}
_KIND_WORDS = {"point": "a point", "line": "a line", "curve": "an arc or a circle", "line|curve": "a line, an arc or a circle"}


class SketchError(ValueError):
    def __init__(self, reason: str, fix: str = ""):
        super().__init__(reason)
        self.reason, self.fix = reason, fix


@dataclass
class Sketch:
    points: dict[str, tuple[float, float]]
    entities: dict[str, dict[str, Any]]      # in document order (dicts keep it)
    constraints: list[dict[str, Any]]


# ---------------------------------------------------------------------------------------------------- validation
def _num(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return None
    return float(v)


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def parse_sketch(doc: Any) -> Sketch:
    """Check a sketch document; raise ``SketchError`` naming every problem (up to five) in plain sentences."""
    if not isinstance(doc, dict):
        raise SketchError("The sketch must be an object with points, entities and constraints.")
    unknown = sorted(set(doc) - {"plane", "points", "entities", "constraints"})
    if unknown:
        raise SketchError(f"The sketch has a field this hub does not know: {', '.join(unknown)}.",
                          "Remove it, or update the hub.")
    if doc.get("plane", "flat") != "flat":
        raise SketchError("Only flat sketches can be drawn so far.", 'Set "plane" to "flat".')
    raw_pts, raw_ents, raw_cons = doc.get("points", {}), doc.get("entities", []), doc.get("constraints", [])
    if not isinstance(raw_pts, dict):
        raise SketchError("points must be an object of id: [x, y].")
    if not isinstance(raw_ents, list) or not isinstance(raw_cons, list):
        raise SketchError("entities and constraints must each be a list.")
    for what, n, cap in (("points", len(raw_pts), MAX_POINTS), ("lines, arcs and circles", len(raw_ents), MAX_ENTITIES),
                         ("rules and measurements", len(raw_cons), MAX_CONSTRAINTS)):
        if n > cap:
            raise SketchError(f"This sketch has {n} {what}; a sketch can have at most {cap}.",
                              "Split the drawing into two sketches, or remove some.")
    problems: list[str] = []
    points: dict[str, tuple[float, float]] = {}
    for pid, xy in raw_pts.items():
        if not ID_RE.match(str(pid)):
            problems.append(f"{pid!r} is not a usable point name: use a letter then letters, digits, - or _.")
            continue
        if not isinstance(xy, list) or len(xy) != 2 or any(_num(v) is None for v in xy):
            problems.append(f"Point {pid} must be two numbers, [across, back].")
            continue
        if any(abs(v) > MAX_MM for v in xy):
            problems.append(f"Point {pid} is more than {MAX_MM:g} mm from the middle of the sketch.")
            continue
        points[pid] = (float(xy[0]), float(xy[1]))

    entities: dict[str, dict[str, Any]] = {}
    for i, e in enumerate(raw_ents):
        who = f"Entity {i + 1}"
        if not isinstance(e, dict):
            problems.append(f"{who} must be an object.")
            continue
        eid, typ = e.get("id"), e.get("type")
        if not isinstance(eid, str) or not ID_RE.match(eid):
            problems.append(f"{who} needs an id: a letter then letters, digits, - or _.")
            continue
        who = eid
        if eid in entities or eid in raw_pts:
            problems.append(f"The name {eid} is used twice. Every point, line, arc and circle needs its own name.")
            continue
        if typ not in ENTITY_TYPES:
            problems.append(f"{who} is a {typ!r}; a sketch can only hold a line, an arc or a circle.")
            continue
        need = {"line": ("a", "b"), "arc": ("centre", "a", "b"), "circle": ("centre",)}[typ]
        allowed = {"id", "type", *need} | ({"r"} if typ == "circle" else set())
        extra = sorted(set(e) - allowed)
        if extra:
            problems.append(f"The {typ} {who} has fields a {typ} does not take: {', '.join(extra)}.")
            continue
        refs = [e.get(k) for k in need]
        bad = [f"{k} ({e.get(k)!r})" for k in need if e.get(k) not in points]
        if bad:
            problems.append(f"The {typ} {who} names points that are not in the sketch: {', '.join(bad)}.")
            continue
        if len(set(refs)) != len(refs):
            problems.append(f"The {typ} {who} uses the same point twice.")
            continue
        ent = {"id": eid, "type": typ, **{k: e[k] for k in need}}
        if typ == "circle":
            r = _num(e.get("r"))
            if r is None or not 0 < r <= MAX_MM:
                problems.append(f"The circle {who} needs a radius r greater than 0 and at most {MAX_MM:g} mm.")
                continue
            ent["r"] = r
        entities[eid] = ent

    def kind_of(ref: Any) -> str | None:
        if ref in points:
            return "point"
        ent = entities.get(ref) if isinstance(ref, str) else None
        return None if ent is None else ("line" if ent["type"] == "line" else "curve")

    constraints: list[dict[str, Any]] = []
    seen: set[str] = set()
    for i, c in enumerate(raw_cons):
        who = f"Rule {i + 1}"
        if not isinstance(c, dict):
            problems.append(f"{who} must be an object.")
            continue
        cid, typ = c.get("id"), c.get("type")
        if not isinstance(cid, str) or not ID_RE.match(cid):
            problems.append(f"{who} needs an id: a letter then letters, digits, - or _.")
            continue
        who = f"Rule {cid}"
        if cid in seen:
            problems.append(f"Two rules are both called {cid}. Every rule needs its own name.")
            continue
        seen.add(cid)
        if typ not in RULES:
            problems.append(f"{who} is a {typ!r} rule, which this hub does not know. It knows: {', '.join(RULES)}.")
            continue
        fields = sorted(set(c) - {"id", "type", "value"})
        shapes = [s for s in RULES[typ] if sorted(s) == fields]
        if not shapes:
            forms = " or ".join(", ".join(f"{k} ({_KIND_WORDS[v]})" for k, v in s.items()) for s in RULES[typ])
            problems.append(f"{who} ({typ}) takes {forms}.")
            continue
        shape, wrong = None, []
        for candidate in shapes:              # tangent takes a line and a curve in either order: any form that fits
            miss = []
            for k, want in candidate.items():
                got = kind_of(c[k])
                if got is None:
                    miss.append(f"{k} names {c[k]!r}, which is not in the sketch")
                elif got not in want.split("|"):
                    miss.append(f"{k} must be {_KIND_WORDS[want]}, but {c[k]} is {_KIND_WORDS[got]}")
            if not miss:
                shape = candidate
                break
            wrong = wrong or miss
        if shape is not None and "a" in shape and "b" in shape and c["a"] == c["b"]:
            wrong = ["a and b are the same thing"]
        elif shape is not None:
            wrong = []
        if wrong:
            problems.append(f"{who} ({typ}): {'; '.join(wrong)}.")
            continue
        out = {"id": cid, "type": typ, **{k: c[k] for k in shape}}
        if typ in MEASURES:
            lo, hi = MEASURES[typ]
            v = _num(c.get("value"))
            if v is None or not lo <= v <= hi:
                problems.append(f"{who} ({typ}) needs a value between {lo:g} and {hi:g}.")
                continue
            out["value"] = v
        elif "value" in c:
            problems.append(f"{who} ({typ}) is a rule, not a measurement, so it takes no value.")
            continue
        constraints.append(out)
    if problems:
        more = f" (and {len(problems) - 5} more)" if len(problems) > 5 else ""
        raise SketchError(" ".join(problems[:5]) + more, "Fix the sketch and solve it again.")
    return Sketch(points, entities, constraints)


# ---------------------------------------------------------------------------------------------------- residuals
def _sqrt(z):
    return cmath.sqrt(z) if type(z) is complex else math.sqrt(z)


def _len(dx, dy):
    return _sqrt(dx * dx + dy * dy + 1e-24)     # the tiny term keeps a zero-length line differentiable


@dataclass
class _Row:
    owner: str          # constraint id, or the arc's id for its own "both ends on the circle" rule
    is_rule: bool
    idx: list[int]      # the unknowns this residual reads
    fn: Callable[[list], Any]


class _System:
    """The unknown vector and one residual function per row, built from a parsed sketch."""

    def __init__(self, sk: Sketch, skip: str | None = None):
        self.sk = sk
        self.pids = list(sk.points)
        self.pidx = {p: i for i, p in enumerate(self.pids)}
        self.cids = [e for e, ent in sk.entities.items() if ent["type"] == "circle"]
        self.ridx = {c: 2 * len(self.pids) + j for j, c in enumerate(self.cids)}
        x0 = [v for p in self.pids for v in sk.points[p]] + [sk.entities[c]["r"] for c in self.cids]
        self.x0 = np.array(x0, dtype=float)
        self.rows: list[_Row] = []
        for eid, ent in sk.entities.items():
            if ent["type"] == "arc":
                (c, ci), (a, ai), (b, bi) = self._pt(ent["centre"]), self._pt(ent["a"]), self._pt(ent["b"])
                self._add(eid, False, ci + ai + bi, lambda xs, c=c, a=a, b=b: _dist(c(xs), b(xs)) - _dist(c(xs), a(xs)))
        for con in sk.constraints:
            if con["id"] != skip:
                self._rule(con)

    # -- getters: each returns (callable(xs) -> value, [indices it reads])
    def _pt(self, pid):
        i = 2 * self.pidx[pid]
        return (lambda xs: (xs[i], xs[i + 1])), [i, i + 1]

    def _line(self, lid):
        ent = self.sk.entities[lid]
        (a, ai), (b, bi) = self._pt(ent["a"]), self._pt(ent["b"])
        return a, b, ai + bi

    def _curve(self, eid):
        """(centre getter, radius getter, indices)."""
        ent = self.sk.entities[eid]
        c, ci = self._pt(ent["centre"])
        if ent["type"] == "circle":
            j = self.ridx[eid]
            return c, (lambda xs: xs[j]), ci + [j]
        a, ai = self._pt(ent["a"])
        return c, (lambda xs: _dist(c(xs), a(xs))), ci + ai

    def _ends(self, con):
        """Two points from either {a, b} points or {on: line}."""
        if "on" in con:
            a, b, idx = self._line(con["on"])
            return a, b, idx
        (a, ai), (b, bi) = self._pt(con["a"]), self._pt(con["b"])
        return a, b, ai + bi

    def _shared_end(self, ea, eb):
        """The point two entities both END at (a line's a/b, an arc's a/b), if any. A circle has no ends."""
        ends = [{self.sk.entities[e].get("a"), self.sk.entities[e].get("b")} - {None} for e in (ea, eb)]
        both = sorted(ends[0] & ends[1])
        return both[0] if both else None

    def _add(self, owner, is_rule, idx, fn):
        self.rows.append(_Row(owner, is_rule, sorted(set(idx)), fn))

    def _rule(self, con):  # noqa: C901 - one branch per rule type reads better than a table of lambdas
        t, cid, add = con["type"], con["id"], lambda idx, fn: self._add(con["id"], True, idx, fn)
        if t == "coincident":
            (a, ai), (b, bi) = self._pt(con["a"]), self._pt(con["b"])
            add(ai + bi, lambda xs: b(xs)[0] - a(xs)[0])
            add(ai + bi, lambda xs: b(xs)[1] - a(xs)[1])
        elif t == "fixed":
            (a, ai), (x, y) = self._pt(con["a"]), self.sk.points[con["a"]]
            add(ai, lambda xs: a(xs)[0] - x)
            add(ai, lambda xs: a(xs)[1] - y)
        elif t in ("horizontal", "vertical"):
            a, b, idx = self._ends(con)
            k = 1 if t == "horizontal" else 0
            add(idx, lambda xs: b(xs)[k] - a(xs)[k])
        elif t in ("parallel", "perpendicular", "angle"):
            a1, b1, i1 = self._line(con["a"])
            a2, b2, i2 = self._line(con["b"])

            def cs(xs):
                d1, d2 = _sub(b1(xs), a1(xs)), _sub(b2(xs), a2(xs))
                n = _len(*d1) * _len(*d2)
                return (d1[0] * d2[1] - d1[1] * d2[0]) / n, (d1[0] * d2[0] + d1[1] * d2[1]) / n   # sin, cos
            if t == "parallel":
                add(i1 + i2, lambda xs: cs(xs)[0])
            elif t == "perpendicular":
                add(i1 + i2, lambda xs: cs(xs)[1])
            else:
                # sin(phi - theta) = 0. A line has no direction, so phi and phi + 180 are the same pair of lines;
                # of the two angles a value can mean (theta, -theta) take the one nearer the drawing.
                th = math.radians(con["value"])
                s0, c0 = cs(list(self.x0))
                phi = math.atan2(s0, c0)
                gap = lambda target: abs(math.remainder(phi - target, math.pi))   # noqa: E731
                th = th if gap(th) <= gap(-th) else -th
                st, ct = math.sin(th), math.cos(th)
                add(i1 + i2, lambda xs: cs(xs)[0] * ct - cs(xs)[1] * st)
        elif t == "equal":
            if self.sk.entities[con["a"]]["type"] == "line":
                a1, b1, i1 = self._line(con["a"])
                a2, b2, i2 = self._line(con["b"])
                add(i1 + i2, lambda xs: _dist(a1(xs), b1(xs)) - _dist(a2(xs), b2(xs)))
            else:
                _, r1, i1 = self._curve(con["a"])
                _, r2, i2 = self._curve(con["b"])
                add(i1 + i2, lambda xs: r1(xs) - r2(xs))
        elif t == "tangent":
            ea, eb = con["a"], con["b"]
            if self.sk.entities[ea]["type"] != "line" and self.sk.entities[eb]["type"] == "line":
                ea, eb = eb, ea
            shared = self._shared_end(ea, eb)
            if shared is not None:
                # They meet at a point already on both, so "tangent" is "same direction there": the line, or the other
                # arc's centre, lies along the radius at that point. The distance form below is degenerate at a
                # touching point (two equal roots) and converges only to the square root of the tolerance.
                (p, pi) = self._pt(shared)
                c, _, ic = self._curve(eb)
                if self.sk.entities[ea]["type"] == "line":
                    a, b, il = self._line(ea)
                    add(il + ic + pi, lambda xs: _dot(_sub(c(xs), p(xs)), _sub(b(xs), a(xs))) / _len(*_sub(b(xs), a(xs))))
                else:
                    c1, _, i1 = self._curve(ea)
                    add(i1 + ic + pi, lambda xs: _signed(c1, c, p, xs))
            elif self.sk.entities[ea]["type"] == "line":
                a, b, il = self._line(ea)
                c, r, ic = self._curve(eb)
                side = 1.0 if _signed(a, b, c, list(self.x0)) >= 0 else -1.0     # stay on the side it was drawn
                add(il + ic, lambda xs: _signed(a, b, c, xs) - side * r(xs))
            else:
                c1, r1, i1 = self._curve(ea)
                c2, r2, i2 = self._curve(eb)
                x0 = list(self.x0)
                d0, R1, R2 = _dist(c1(x0), c2(x0)), r1(x0), r2(x0)
                if d0 >= max(R1, R2):                                      # drawn outside each other: touch outside
                    add(i1 + i2, lambda xs: _dist(c1(xs), c2(xs)) - r1(xs) - r2(xs))
                else:                                                      # one inside the other: touch inside
                    s = 1.0 if R1 >= R2 else -1.0
                    add(i1 + i2, lambda xs: _dist(c1(xs), c2(xs)) - s * (r1(xs) - r2(xs)))
        elif t == "point_on":
            p, pi = self._pt(con["a"])
            if self.sk.entities[con["on"]]["type"] == "line":
                a, b, il = self._line(con["on"])
                add(pi + il, lambda xs: _signed(a, b, p, xs))
            else:
                c, r, ic = self._curve(con["on"])
                add(pi + ic, lambda xs: _dist(c(xs), p(xs)) - r(xs))
        elif t == "symmetric":
            (p, pi), (q, qi) = self._pt(con["a"]), self._pt(con["b"])
            a, b, il = self._line(con["on"])
            mid = lambda xs: ((p(xs)[0] + q(xs)[0]) / 2, (p(xs)[1] + q(xs)[1]) / 2)   # noqa: E731
            add(pi + qi + il, lambda xs: _signed(a, b, mid, xs))
            add(pi + qi + il, lambda xs: _dot(_sub(q(xs), p(xs)), _sub(b(xs), a(xs))) / _len(*_sub(b(xs), a(xs))))
        elif t == "midpoint":
            p, pi = self._pt(con["a"])
            a, b, il = self._line(con["on"])
            add(pi + il, lambda xs: p(xs)[0] - (a(xs)[0] + b(xs)[0]) / 2)
            add(pi + il, lambda xs: p(xs)[1] - (a(xs)[1] + b(xs)[1]) / 2)
        elif t == "distance":
            a, b, idx = self._ends(con)
            v = con["value"]
            add(idx, lambda xs: _dist(a(xs), b(xs)) - v)
        elif t in ("distance_x", "distance_y"):
            a, b, idx = self._ends(con)
            k, v = (0 if t == "distance_x" else 1), con["value"]
            add(idx, lambda xs: b(xs)[k] - a(xs)[k] - v)
        elif t in ("radius", "diameter"):
            _, r, idx = self._curve(con["on"])
            v = con["value"] if t == "radius" else con["value"] / 2
            add(idx, lambda xs: r(xs) - v)
        else:                                                               # parse_sketch makes this unreachable
            raise SketchError(f"Rule {cid} has a type the solver does not know.")

    # -- evaluation
    def residuals(self, x: np.ndarray) -> np.ndarray:
        xs = x.tolist()
        return np.array([complex(r.fn(xs)).real for r in self.rows], dtype=float)

    def jacobian(self, x: np.ndarray) -> np.ndarray:
        xs: list = x.tolist()
        J = np.zeros((len(self.rows), len(xs)))
        for k, row in enumerate(self.rows):
            for j in row.idx:
                old = xs[j]
                xs[j] = complex(old, _STEP)
                J[k, j] = complex(row.fn(xs)).imag / _STEP
                xs[j] = old
        return J


def _sub(p, q):
    return p[0] - q[0], p[1] - q[1]


def _dot(u, v):
    return u[0] * v[0] + u[1] * v[1]


def _dist(p, q):
    return _len(p[0] - q[0], p[1] - q[1])


def _signed(a, b, p, xs):
    """Signed distance of point p from the line through a and b (positive on the left going a to b)."""
    A, B, P = a(xs), b(xs), p(xs)
    d = _sub(B, A)
    return (d[0] * (P[1] - A[1]) - d[1] * (P[0] - A[0])) / _len(*d)


# ---------------------------------------------------------------------------------------------------- solving
def _least_squares(sys: _System, max_iterations: int = MAX_ITERATIONS,
                   start: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray, bool]:
    """Levenberg-Marquardt from the drawn positions, damping updated by the gain ratio (Nielsen 1999). Every trial step
    counts as an iteration. Returns (x, residuals, converged)."""
    x = (sys.x0 if start is None else start).copy()
    if not sys.rows:
        return x, np.zeros(0), True
    n = len(x)
    r = sys.residuals(x)
    cost, J, mu, nu, flat = float(r @ r), sys.jacobian(x), 1e-3, 2.0, 0
    for _ in range(max_iterations):
        if float(np.max(np.abs(r))) < TOLERANCE:
            return x, r, True
        # min |J dx + r|^2 + mu |dx|^2: the second term is what leaves an untouched point exactly where it was drawn
        A = np.vstack([J, math.sqrt(mu) * np.eye(n)])
        dx = np.linalg.lstsq(A, np.concatenate([-r, np.zeros(n)]), rcond=None)[0]
        xn = x + dx
        rn = sys.residuals(xn) if np.all(np.isfinite(xn)) else None
        new = float(rn @ rn) if rn is not None and np.all(np.isfinite(rn)) else math.inf
        predicted = cost - float(np.sum((r + J @ dx) ** 2))
        rho = (cost - new) / predicted if predicted > 0 else -1.0
        if rho > 0:
            flat = flat + 1 if cost - new <= 1e-12 * cost else 0
            x, r, cost = xn, rn, new
            J = sys.jacobian(x)
            mu, nu = mu * max(1 / 3, 1 - (2 * rho - 1) ** 3), 2.0
            if flat >= 3:                  # still "improving", by nothing: a least-squares floor, not a solution
                break
        else:
            mu, nu = mu * nu, nu * 2
            if mu > 1e12:                  # no step makes it better: a stationary point that is not a solution
                break
    return x, r, bool(np.max(np.abs(r)) < TOLERANCE)


def _rank_parts(J: np.ndarray):
    """(rank, U, V-transposed) by SVD with a relative cut-off."""
    if J.shape[0] == 0:
        return 0, np.zeros((0, 0)), np.eye(J.shape[1])
    U, s, Vt = np.linalg.svd(J, full_matrices=True)
    rank = int(np.sum(s > RANK_TOL * max(1.0, float(s[0]) if len(s) else 1.0)))
    return rank, U, Vt


def solve(sk: Sketch) -> dict[str, Any]:
    """Solve a parsed sketch. The reply is the route's body (docs/HUB-API-CONTRACT.md, "Sketches")."""
    sys = _System(sk)
    x, r, converged = _least_squares(sys)
    J = sys.jacobian(x)
    rank, U, Vt = _rank_parts(J)
    n = len(x)
    dof = n - rank
    null = Vt[rank:].T if rank < n else np.zeros((n, 0))
    free = []
    for i, p in enumerate(sys.pids):
        if np.linalg.norm(null[2 * i:2 * i + 2]) > FREE_TOL:
            free.append(p)
    free += [c for c in sys.cids if np.linalg.norm(null[sys.ridx[c]]) > FREE_TOL]
    conflicts: list[str] = []
    if converged:
        state = "exact" if dof == 0 else "under"
    else:
        # At a least-squares stop that is not a solution, what is left of the residual lies in the LEFT null space
        # of J: the rows that pull against each other. Those are the candidates; leave each out in turn.
        left = U[:, rank:]
        w = left @ (left.T @ r) if left.shape[1] else np.zeros_like(r)
        if np.max(np.abs(w), initial=0.0) > TOLERANCE:
            state = "over"
            cut = 1e-6 * float(np.max(np.abs(w)))
            weight: dict[str, float] = {}
            for k, row in enumerate(sys.rows):
                if row.is_rule and abs(w[k]) > cut:
                    weight[row.owner] = max(weight.get(row.owner, 0.0), abs(float(w[k])))
            # The stored points are the last SOLVED positions, so the rule just added is usually the only one not
            # already true in them: try rules untrue in the drawing first, then the most strained.
            r0 = sys.residuals(sys.x0)
            untrue: dict[str, float] = {}
            for k, row in enumerate(sys.rows):
                untrue[row.owner] = max(untrue.get(row.owner, 0.0), abs(float(r0[k])))
            cands = sorted(weight, key=lambda c: (-(untrue[c] > TOLERANCE), -weight[c]))[:MAX_LEAVE_ONE_OUT]
            deadline = time.monotonic() + CONFLICT_SEARCH_S
            for cid in cands:
                if time.monotonic() > deadline or (conflicts and untrue[cid] <= TOLERANCE):
                    break          # out of time, or found one and only rules already true in the drawing are left
                if _least_squares(_System(sk, skip=cid), LEAVE_ONE_OUT_ITERATIONS)[2]:
                    conflicts.append(cid)
            order = {c.get("id"): i for i, c in enumerate(sk.constraints)}
            conflicts = sorted(conflicts or cands, key=lambda c: order[c])
        else:
            state = "failed"
    if converged:
        pts = {p: [float(x[2 * i]), float(x[2 * i + 1])] for i, p in enumerate(sys.pids)}
        radii = {c: float(x[sys.ridx[c]]) for c in sys.cids}
    else:                                       # a compromise is not a drawing: hand back what was sent
        pts = {p: list(sk.points[p]) for p in sys.pids}
        radii = {c: sk.entities[c]["r"] for c in sys.cids}
    return {"points": pts, "radii": radii, "dof": int(dof), "state": state, "free": free, "conflicts": conflicts,
            "words": _words(state, dof, free, conflicts)}


def _words(state: str, dof: int, free: list[str], conflicts: list[str]) -> str:
    if state == "exact":
        return "Every point is held in place: this sketch is completely defined."
    if state == "under":
        rest = f" These can still move: {', '.join(free)}." if free else ""
        more = "measurement or rule" if dof == 1 else "measurements or rules"
        return f"{dof} more {more} would fix this sketch completely.{rest}"
    if state == "over":
        if len(conflicts) == 1:
            return f"The rule {conflicts[0]} cannot be true together with the others. Remove or change it."
        return (f"These rules cannot all be true at once: {', '.join(conflicts)}. "
                "Removing or changing any one of them would let the sketch solve.")
    return ("I could not make every rule fit this drawing. Drag the points nearer to the shape you want, "
            "then solve again.")


def solve_document(doc: Any) -> dict[str, Any]:
    return solve(parse_sketch(doc))


# ---------------------------------------------------------------------------------------------------- profiles
def _arc_points(c, a, b, rev: bool) -> list[list[float]]:
    """Points along an arc anticlockwise from a to b, a included, b excluded; reversed (b to a) when ``rev``."""
    ra, rb = math.dist(c, a), math.dist(c, b)
    t0 = math.atan2(a[1] - c[1], a[0] - c[0])
    sweep = (math.atan2(b[1] - c[1], b[0] - c[0]) - t0) % (2 * math.pi) or 2 * math.pi
    n = max(1, min(math.ceil(sweep / math.radians(10)), int(max(ra, rb) * sweep / 0.5)))
    pts = []
    for k in range(n + 1):
        f = k / n
        rr, t = ra + (rb - ra) * f, t0 + sweep * f
        pts.append([c[0] + rr * math.cos(t), c[1] + rr * math.sin(t)])
    pts[0], pts[-1] = list(a), list(b)
    if rev:
        pts.reverse()
    return pts[:-1]


def walk(sk: Sketch, points: dict[str, Any] | None = None) -> list[list[tuple]]:
    """The closed outlines as the pieces they are made of, in order round each outline: ``("line", a, b)``,
    ``("arc", centre, a, b, reversed)`` (anticlockwise a to b, walked b to a when ``reversed``) or one
    ``("circle", centre, r)``. Circles first, then the outlines of lines and arcs in the order their first piece was
    drawn. Raises ``SketchError`` for an open end or a corner joining more than two pieces. ``profiles`` flattens this
    for checking; the kernel builds the true lines and curves from it."""
    pos = {p: tuple(points[p]) if points and p in points else sk.points[p] for p in sk.points}
    loops: list[list[tuple]] = []
    edges = []
    for eid, ent in sk.entities.items():
        if ent["type"] == "circle":
            loops.append([("circle", pos[ent["centre"]], ent["r"])])
        else:
            edges.append(eid)
    ends: dict[str, list[str]] = {}
    for eid in edges:
        for p in (sk.entities[eid]["a"], sk.entities[eid]["b"]):
            ends.setdefault(p, []).append(eid)
    for p, es in ends.items():
        if len(es) == 1:
            raise SketchError(f"Point {p} is the open end of {es[0]}.", "Join it to another line or arc so the outline closes.")
        if len(es) > 2:
            raise SketchError(f"Point {p} joins {len(es)} lines and arcs; an outline corner joins exactly two.",
                              "Remove the extra one, or give it its own point.")
    used: set[str] = set()
    for start in edges:
        if start in used:
            continue
        loop: list[tuple] = []
        eid, at = start, sk.entities[start]["a"]
        while eid not in used:
            used.add(eid)
            ent = sk.entities[eid]
            nxt = ent["b"] if at == ent["a"] else ent["a"]
            if ent["type"] == "line":
                loop.append(("line", pos[at], pos[nxt]))
            else:
                loop.append(("arc", pos[ent["centre"]], pos[ent["a"]], pos[ent["b"]], at != ent["a"]))
            at = nxt
            eid = next(e for e in ends[at] if e != eid) if len(set(ends[at])) > 1 else eid
        loops.append(loop)
    return loops


def flatten(loop: list[tuple]) -> list[list[float]]:
    """One outline from ``walk`` as corner points, arcs and circles cut into short straight pieces."""
    if loop[0][0] == "circle":
        _, c, r = loop[0]
        n = min(72, max(3, int(2 * math.pi * r / 0.5)))
        return [[c[0] + r * math.cos(2 * math.pi * k / n), c[1] + r * math.sin(2 * math.pi * k / n)] for k in range(n)]
    pts: list[list[float]] = []
    for seg in loop:
        if seg[0] == "line":
            pts.append(list(seg[1]))
        else:
            pts += _arc_points(seg[1], seg[2], seg[3], rev=seg[4])
    return pts


def profiles(sk: Sketch, points: dict[str, Any] | None = None) -> list[list[list[float]]]:
    """The closed outlines the lines, arcs and circles make, arcs flattened to points. Raises ``SketchError`` for an
    outline that is open, branches, or crosses itself (in ``outline_problem``'s words, the same as the sketch pad)."""
    loops = [flatten(loop) for loop in walk(sk, points)]
    for loop in loops:
        why = outline_problem(loop)
        if why:
            raise SketchError(why, "Move a point, then solve again.")
    return loops


# ---------------------------------------------------------------------------------------------------- a sketch in a step
# What ``schema.parse`` needs to turn a sketch into a solid: solved, closed, its outlines apart from each other, and which
# outline is a hole in which. Pure Python and numpy, so the hub and the kernel worker give the same answer.
STEP_EXTENT = 600.0        # mm from the sketch's middle: the same limit as a drawn outline (schema.POINT_EXTENT)

RULE_WORDS = {
    "coincident": "puts two points in the same place",
    "fixed": "pins a point where it is now",
    "horizontal": "keeps a line, or the line between two points, level (left to right)",
    "vertical": "keeps a line, or the line between two points, upright (front to back)",
    "parallel": "keeps two lines parallel",
    "perpendicular": "keeps two lines at right angles",
    "equal": "makes two lines the same length, or two arcs or circles the same size",
    "tangent": "makes a line and a curve, or two curves, meet smoothly without a corner",
    "point_on": "keeps a point on a line, an arc or a circle",
    "symmetric": "mirrors two points across a line",
    "midpoint": "keeps a point in the middle of a line",
    "distance": "sets the straight distance between two points, or the length of a line",
    "distance_x": "sets how far the second point is to the right of the first (or a line's end of its start); "
                  "negative is to the left",
    "distance_y": "sets how far the second point is behind the first (or a line's end of its start); "
                  "negative is in front",
    "radius": "sets the radius of an arc or a circle",
    "diameter": "sets the width across an arc or a circle",
    "angle": "sets the angle between two lines",
}
ENTITY_WORDS = {"line": "a straight line between two points",
                "arc": "part of a circle, drawn anticlockwise from point a to point b around its centre",
                "circle": "a whole circle around a centre point"}


def describe(con: dict[str, Any]) -> str:
    """One rule, as a person would say it: "d3, which holds p1 and p2 30 mm apart"."""
    t, cid, v = con["type"], con["id"], con.get("value")
    a, b, on = con.get("a"), con.get("b"), con.get("on")
    pair = f"{a} and {b}" if a and b else on
    vs = f"{v:g}" if isinstance(v, (int, float)) else ""
    words = {
        "coincident": f"puts {a} and {b} in the same place",
        "fixed": f"pins {a} where it is",
        "horizontal": f"keeps {pair} level",
        "vertical": f"keeps {pair} upright",
        "parallel": f"keeps {a} and {b} parallel",
        "perpendicular": f"keeps {a} and {b} at right angles",
        "equal": f"makes {a} and {b} the same size",
        "tangent": f"makes {a} and {b} meet smoothly",
        "point_on": f"keeps {a} on {on}",
        "symmetric": f"mirrors {a} and {b} across {on}",
        "midpoint": f"keeps {a} in the middle of {on}",
        "distance": f"makes {on} {vs} mm long" if on else f"holds {a} and {b} {vs} mm apart",
        "distance_x": f"holds {pair} {vs} mm apart left to right",
        "distance_y": f"holds {pair} {vs} mm apart front to back",
        "radius": f"makes the radius of {on} {vs} mm",
        "diameter": f"makes {on} {vs} mm across",
        "angle": f"holds {a} and {b} at {vs} degrees",
    }[t]
    return f"{cid}, which {words}"


def _inside(pt, poly) -> bool:
    x, y, inside = pt[0], pt[1], False
    for i in range(len(poly)):
        (x1, y1), (x2, y2) = poly[i], poly[(i + 1) % len(poly)]
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


def _box(pts):
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def _apart(b1, b2) -> bool:
    return b1[2] < b2[0] or b2[2] < b1[0] or b1[3] < b2[1] or b2[3] < b1[1]


def _outlines_meet(p: list, q: list) -> bool:
    if _apart(_box(p), _box(q)):
        return False
    for i in range(len(p)):
        s = (p[i], p[(i + 1) % len(p)])
        bs = _box(s)
        for j in range(len(q)):
            t = (q[j], q[(j + 1) % len(q)])
            if not _apart(bs, _box(t)) and segments_cross(s[0], s[1], t[0], t[1]):
                return True
    return False


def regions(flat: list[list[list[float]]]) -> list[tuple[int, list[int]]]:
    """Which outlines are solid and which are holes: [(solid outline, [the holes directly inside it]), ...]. An outline
    inside an odd number of others is a hole; one inside an even number (none, or an island in a hole) is solid. Assumes
    the outlines neither touch nor cross (``for_step`` refuses that first), so any one corner says what contains it."""
    inside_of = [[j for j in range(len(flat)) if j != i and _inside(flat[i][0], flat[j])] for i in range(len(flat))]
    depth = [len(c) for c in inside_of]
    out = []
    for i in range(len(flat)):
        if depth[i] % 2 == 0:
            out.append((i, [j for j in range(len(flat)) if depth[j] == depth[i] + 1 and i in inside_of[j]]))
    return out


DRAWS = ("outlines", "outline", "path")     # what a sketch field holds: outlines with holes, ONE outline, or an open path


def for_step(doc: Any, *, side: bool = False, draws: str = "outlines") -> dict[str, Any]:
    """Check, solve and close a sketch that a step will turn into a solid. Returns the document with its points (and
    circle radii) moved to the solved positions, which is what the step stores. Raises ``SketchError`` in plain words:
    a rule that cannot hold (named, with what it does), nothing drawn, an outline that is open, crosses itself, or
    touches another; and, for a sketch that is spun (``side``), any part left of the middle line.

    ``draws`` says what the step needs: "outlines" (any number, an outline inside another a hole), "outline" (exactly one
    closed outline: a loft's ends and a sweep's profile) or "path" (one OPEN chain of lines and arcs: a sweep's path).

    A sketch that still has freedom is ACCEPTED and built as drawn: the solver leaves a point no rule holds exactly
    where it was put, so the part is the one on screen."""
    assert draws in DRAWS, draws
    sk = parse_sketch(doc)
    if not sk.entities:
        if draws == "path":
            raise SketchError("The path has nothing drawn in it.", "Draw lines and arcs joined end to end, with two free ends.")
        raise SketchError("The sketch has nothing drawn in it.", "Draw a closed outline: lines and arcs that join up, or a circle.")
    far = [p for p, (x, y) in sk.points.items() if abs(x) > STEP_EXTENT or abs(y) > STEP_EXTENT]
    if far:
        raise SketchError(f"Point {far[0]} is more than {STEP_EXTENT:g} mm from the middle of the sketch.",
                          "Move it nearer, or check the measurement that put it there.")
    res = solve(sk)
    if res["state"] in ("over", "failed"):
        by_id = {c["id"]: c for c in sk.constraints}
        named = [describe(by_id[c]) for c in res["conflicts"] if c in by_id]
        if len(named) == 1:
            raise SketchError(f"The rule {named[0]}, cannot be true together with the others.", "Remove or change it.")
        if named:
            raise SketchError(f"These rules cannot all be true at once: {'; '.join(named)}.",
                              "Removing or changing any one of them would let the sketch solve.")
        raise SketchError(res["words"], "Drag the points nearer to the shape you want.")
    points = {p: (float(x), float(y)) for p, (x, y) in res["points"].items()}
    entities = {e: ({**ent, "r": float(res["radii"][e])} if ent["type"] == "circle" else dict(ent))
                for e, ent in sk.entities.items()}
    solved = Sketch(points, entities, sk.constraints)
    far = [p for p, (x, y) in points.items() if abs(x) > STEP_EXTENT or abs(y) > STEP_EXTENT]
    if far:
        raise SketchError(f"Solving moved point {far[0]} more than {STEP_EXTENT:g} mm from the middle of the sketch.",
                          "Check the measurements: one is probably far bigger than you meant.")
    if draws == "path":
        line = flatten_path(walk_path(solved))
        why = outline_problem(line, closed=False)
        if why:
            raise SketchError(f"The path: {why}", "Move a point, then solve again.")
        if path_length(walk_path(solved)) < MIN_PATH_MM:
            raise SketchError(f"The path is shorter than {MIN_PATH_MM:g} mm.", "Draw it longer.")
        return _solved_doc(points, entities, sk)
    flat = profiles(solved)
    if draws == "outline" and len(flat) != 1:
        raise SketchError(f"This sketch has {len(flat)} outlines, and it must be exactly one closed outline: no holes and "
                          "no separate pieces.", "Remove the extra outlines, or join them into one.")
    for i in range(len(flat)):
        for j in range(i + 1, len(flat)):
            if _outlines_meet(flat[i], flat[j]):
                raise SketchError(f"Two outlines in the sketch touch or cross (outline {i + 1} and outline {j + 1}).",
                                  "Move one so they are apart, or join them into one outline.")
    if side:
        left = min(p[0] for loop in flat for p in loop)
        if left < -1e-6:
            raise SketchError(f"Part of the sketch is {-left:.2f} mm left of the middle line it spins around.",
                              "Keep everything at or right of the middle line (across 0 or more).")
        if max(p[0] for loop in flat for p in loop) < 1.0:
            raise SketchError("The sketch is flat against the middle line, so there is nothing to spin.",
                              "Draw it out to the right of the middle line.")
    return _solved_doc(points, entities, sk)


def _solved_doc(points: dict[str, tuple[float, float]], entities: dict[str, dict[str, Any]], sk: Sketch) -> dict[str, Any]:
    return {"plane": "flat", "points": {p: [x, y] for p, (x, y) in points.items()},
            "entities": list(entities.values()), "constraints": [dict(c) for c in sk.constraints]}


# ---------------------------------------------------------------------------------------------------- an open path
# A sweep's path: lines and arcs joined end to end, with two free ends and no branches. It STARTS at whichever free end is
# nearer the sketch's (0, 0) (the first one listed on a tie), which is where the profile is put, square to the path.
MIN_PATH_MM = 1.0
MAX_CORNER_DEG = 135.0      # a sharper corner folds the swept shape back over itself, and brings its two sides close
PATH_SAMPLES = 1500         # most points the "comes back near itself" check compares (pairs grow with the square)


def walk_path(sk: Sketch) -> list[tuple]:
    """The path's pieces in order from its start to its end, in ``walk``'s form (``("line", a, b)``, or ``("arc", centre,
    a, b, reversed)`` walked b to a when ``reversed``). Raises ``SketchError`` for a circle, a branch, a closed loop or a
    path in more than one piece."""
    pos = sk.points
    circles = [e for e, ent in sk.entities.items() if ent["type"] == "circle"]
    if circles:
        raise SketchError(f"A path cannot have a whole circle in it ({circles[0]}): it is lines and arcs joined end to "
                          "end, with two free ends.", "Use an arc instead.")
    edges = list(sk.entities)
    ends: dict[str, list[str]] = {}
    for eid in edges:
        for p in (sk.entities[eid]["a"], sk.entities[eid]["b"]):
            ends.setdefault(p, []).append(eid)
    for p, es in ends.items():
        if len(es) > 2:
            raise SketchError(f"Point {p} joins {len(es)} lines and arcs; a path is one line with no branches, so each "
                              "point joins at most two.", "Remove the extra one, or give it its own point.")
    free = [p for p, es in ends.items() if len(es) == 1]
    if not free:
        raise SketchError("The path is closed: it goes all the way round, so it has no start and no end.",
                          "Leave a gap: a path runs from one free end to the other.")
    start = min(free, key=lambda p: (math.hypot(*pos[p]), free.index(p)))
    segs: list[tuple] = []
    used: set[str] = set()
    at, eid = start, ends[start][0]
    while eid is not None:
        used.add(eid)
        ent = sk.entities[eid]
        nxt = ent["b"] if at == ent["a"] else ent["a"]
        if ent["type"] == "line":
            segs.append(("line", pos[at], pos[nxt]))
        else:
            segs.append(("arc", pos[ent["centre"]], pos[ent["a"]], pos[ent["b"]], at != ent["a"]))
        at = nxt
        eid = next((e for e in ends[at] if e not in used), None)
    if len(used) != len(edges):
        raise SketchError(f"The path is in more than one piece: {len(edges) - len(used)} of its lines and arcs are not "
                          "joined to the rest.", "Join every piece end to end, so the path is one line.")
    return segs


def _arc_parts(seg: tuple) -> tuple[float, float, float]:
    """(radius, start angle, anticlockwise sweep) of an arc piece, ignoring which way it is walked."""
    _, c, a, b, _ = seg
    t0 = math.atan2(a[1] - c[1], a[0] - c[0])
    return math.dist(c, a), t0, (math.atan2(b[1] - c[1], b[0] - c[0]) - t0) % (2 * math.pi) or 2 * math.pi


def piece_ends(seg: tuple) -> tuple[tuple[float, float], tuple[float, float], tuple[float, float], tuple[float, float]]:
    """(start point, unit direction there, end point, unit direction there) of a path piece, in the direction walked."""
    if seg[0] == "line":
        a, b = seg[1], seg[2]
        d = math.dist(a, b) or 1.0
        u = ((b[0] - a[0]) / d, (b[1] - a[1]) / d)
        return a, u, b, u
    c, rev = seg[1], seg[4]
    r, t0, sw = _arc_parts(seg)

    def at(t):
        return (c[0] + r * math.cos(t), c[1] + r * math.sin(t)), (-math.sin(t), math.cos(t))
    (p0, d0), (p1, d1) = at(t0), at(t0 + sw)
    if rev:
        return p1, (-d1[0], -d1[1]), p0, (-d0[0], -d0[1])
    return p0, d0, p1, d1


def piece_length(seg: tuple) -> float:
    if seg[0] == "line":
        return math.dist(seg[1], seg[2])
    r, _, sw = _arc_parts(seg)
    return r * sw


def path_length(segs: list[tuple]) -> float:
    return sum(piece_length(s) for s in segs)


def flatten_path(segs: list[tuple]) -> list[list[float]]:
    """The path as points from its start to its end, arcs cut into short straight pieces."""
    pts: list[list[float]] = []
    for seg in segs:
        if seg[0] == "line":
            pts.append(list(seg[1]))
        else:
            pts += _arc_points(seg[1], seg[2], seg[3], rev=seg[4])
    last = segs[-1]
    pts.append(list(last[2] if last[0] == "line" or last[4] else last[3]))      # its end point, exactly as drawn
    return pts


def _turn(u: tuple[float, float], v: tuple[float, float]) -> float:
    """The angle (radians) a path turns through going from direction u to direction v."""
    return math.acos(max(-1.0, min(1.0, u[0] * v[0] + u[1] * v[1])))


def sweep_measures(profile: Any, path: Any) -> dict[str, float]:
    """Numbers about a SOLVED profile and path that say whether sweeping one along the other can work, and what volume it
    should give: the profile's area and its reach (how far it goes from its (0, 0), the point that rides on the path), the
    path's length and how far it turns in total (arcs plus corners, radians)."""
    loop = flatten(walk(parse_sketch(profile))[0])
    area = abs(sum(loop[i][0] * loop[(i + 1) % len(loop)][1] - loop[(i + 1) % len(loop)][0] * loop[i][1]
                   for i in range(len(loop)))) / 2
    reach = max(math.hypot(x, y) for x, y in loop)
    segs = walk_path(parse_sketch(path))
    turn = sum(_arc_parts(s)[2] for s in segs if s[0] == "arc")
    turn += sum(_turn(piece_ends(segs[i])[3], piece_ends(segs[i + 1])[1]) for i in range(len(segs) - 1))
    return {"area": area, "reach": reach, "length": path_length(segs), "turn": turn}


def sweep_problem(profile: Any, path: Any) -> str | None:
    """A plain sentence if sweeping this profile along this path would fold the solid into itself, else None. Both are
    SOLVED documents (``for_step`` has run). Three ways it folds, each found before any kernel runs, because the kernel
    hands back such a solid as if it were sound: a bend tighter than the profile is big; a sharp corner with too little
    path either side of it (or one that turns almost straight back); and the path coming back near itself further on."""
    m = sweep_measures(profile, path)
    reach = m["reach"]
    segs = walk_path(parse_sketch(path))
    for s in segs:
        if s[0] == "arc" and _arc_parts(s)[0] <= reach + 1e-6:
            r = _arc_parts(s)[0]
            return (f"the path bends round a curve of radius {r:.3g} mm, but the shape being swept reaches {reach:.3g} mm "
                    "from the path, so the solid would fold into itself on the inside of the bend. Make the bend wider "
                    f"than {reach:.3g} mm, or the shape smaller.")
    # A sharp corner is mitred: the shape is cut square across the bisector, which eats reach * tan(turn / 2) of the path
    # on each side of it. A piece between two corners has to be long enough for both.
    eaten = [0.0] * (len(segs) + 1)
    for i in range(len(segs) - 1):
        corner = piece_ends(segs[i])[2]
        defl = _turn(piece_ends(segs[i])[3], piece_ends(segs[i + 1])[1])
        if defl < math.radians(1):
            continue                                           # smooth, or as good as: no corner to fold over
        where = f"({corner[0]:.3g}, {corner[1]:.3g})"
        if defl > math.radians(MAX_CORNER_DEG):
            return (f"the path turns back by {math.degrees(defl):.0f} degrees at the corner at {where}, which folds the "
                    f"swept shape back over itself. Keep corners to {MAX_CORNER_DEG:g} degrees or less, or round the "
                    "corner with an arc.")
        eaten[i + 1] = reach * math.tan(defl / 2)
    for i, seg in enumerate(segs):
        need, have = eaten[i] + eaten[i + 1], piece_length(seg)
        if need > have + 1e-9:
            a, b = piece_ends(seg)[0], piece_ends(seg)[2]
            return (f"the piece of the path from ({a[0]:.3g}, {a[1]:.3g}) to ({b[0]:.3g}, {b[1]:.3g}) is {have:.3g} mm "
                    f"long, but its sharp corners need {need:.3g} mm of it with this shape, so the solid would fold "
                    "over at the corner. Lengthen it, or round the corner with an arc.")
    pts, s = _samples(segs, max(reach / 2, m["length"] / PATH_SAMPLES))
    P, S = np.array(pts), np.array(s)
    gap = 2 * math.pi * reach                                    # nearer along the path than this, bends were checked above
    closest, where = math.inf, (0.0, 0.0)
    for i in range(len(P)):
        far = S - S[i] >= gap
        if far.any():
            d = np.hypot(P[far, 0] - P[i, 0], P[far, 1] - P[i, 1])
            if float(d.min()) < closest:
                closest, where = float(d.min()), (float(P[i, 0]), float(P[i, 1]))
    if closest < 2 * reach - 1e-6:
        return (f"the path comes back to within {closest:.3g} mm of itself near ({where[0]:.3g}, {where[1]:.3g}), and the "
                f"shape being swept is {2 * reach:.3g} mm across, so the solid would run into itself. Spread the path out, "
                "or make the shape smaller.")
    return None


def _samples(segs: list[tuple], step: float) -> tuple[list[tuple[float, float]], list[float]]:
    """Points along the path no more than ``step`` apart, and how far along the path each one is."""
    pts: list[tuple[float, float]] = []
    dist: list[float] = []
    done = 0.0
    for seg in segs:
        L = piece_length(seg)
        n = max(1, math.ceil(L / step))
        for k in range(n + (seg is segs[-1])):
            f = k / n
            if seg[0] == "line":
                a, b = seg[1], seg[2]
                pts.append((a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f))
            else:
                c = seg[1]
                r, t0, sw = _arc_parts(seg)
                t = t0 + sw * (1 - f if seg[4] else f)
                pts.append((c[0] + r * math.cos(t), c[1] + r * math.sin(t)))
            dist.append(done + L * f)
        done += L
    return pts, dist
