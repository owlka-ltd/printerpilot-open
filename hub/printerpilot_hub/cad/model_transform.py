"""Turn, mirror and lay flat a WHOLE model, measure between two points, and write an STL.

    r = rotate(load_model("bracket.3mf"), "x", 90)        # every part turns together, colours kept, then it is put back on the bed
    save_3mf(r, "bracket (turned).3mf")                   # model_edit.save_3mf: the same writer the stretch and the hole use

WHAT "TURN THE MODEL" MEANS HERE. Every part (modifiers included, so they stay where they belong) turns together, as one
rigid body, about the middle of the printing parts' bounding box, in the PLATE frame (as it prints). Afterwards the model is
SETTLED: moved so its lowest printing point is on the bed (Z = 0) and the middle of its footprint is where it was. That is
what a slicer does when you rotate an object, and it is why no verb here takes a ``frame``: the plate is the only frame in
which "down" means the bed.

HOW IT IS SAVED, AND WHY THAT KEEPS THE COLOURS. The turn is written INTO EACH PART'S CORNERS: a part placed by ``M`` (its
component placement, then its build item) gets the corners ``local . M . A . M^-1``, so the file's own placements are left
exactly as they were and the part lands where ``A`` puts it. Nothing else changes. For a turn, no triangle changes its corners
or their order, so Bambu's per-triangle ``paint_color`` (whose split-painted form depends on corner ORDER) stays valid byte for
byte, and ``save_3mf`` rewrites only the vertex lines, the path a stretch already uses. Because the placements stay straight,
a stretch or a hole can follow a turn in the same request.

A MIRROR turns the model inside out, so every triangle's corners are written in the opposite order to face outward again.
That is exact for a triangle painted one colour. A SPLIT-PAINTED triangle (brushed colours, the Pocket Cat) describes where its
colours lie by its corner order, and the re-coding for reversed corners is not established (``model_paint`` documents what is
and is not known about that tree), so a part with brushed colours is REFUSED for mirroring, in plain words, rather than saved
with its colours scrambled. Turning such a part is fine.

LAY FLAT. The phone sends a point it tapped on the surface and that surface's outward direction, in plate millimetres. The
triangle under the point (within ``LAY_FLAT_TOLERANCE_MM``, the one facing most nearly the way the phone said) is found, and
the model is turned so that triangle's own direction points straight down, then settled. If some other part of the model is
lower than that face after the turn, the face does not touch the bed; that is said in ``warnings`` with how high it is.

THREAT MODEL: a customer's honest mistakes (an axis that is not x, y or z; a point off the model; a model whose shape is
placed twice). Nothing here defends against a hostile file. Standard library only, like the other verbs: it runs in the
same sandbox on the hub's own interpreter.
"""
from __future__ import annotations

import dataclasses
import math
import struct
from array import array
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import model_import as mi
from .model_edit import AXES, ModelEditError, _inverse3
from .model_import import LoadedModel, Part

LAY_FLAT_TOLERANCE_MM = 1.0          # how far from the surface the tapped point may be
LAY_FLAT_MAX_DISAGREE_DEG = 45.0     # how far the phone's direction may be from the face's own
ON_BED_MM = 0.05                     # a chosen face higher than this after lay-flat "does not touch the bed"
MAX_DEGREES = 3600.0


@dataclass
class TransformResult:
    original: LoadedModel
    model: LoadedModel                  # the turned model; ``original`` is untouched
    op: str
    matrix: tuple[float, ...]           # the plate-frame transform that was applied (row vectors: 3x3 then the shift)
    settle_mm: tuple[float, float, float]   # the shift that put it back on the bed after turning
    info: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        return {"op": self.op, **self.info, "settle_plate_mm": [round(v, 4) for v in self.settle_mm],
                "warnings": list(self.warnings)}


# ------------------------------------------------------------------------------------------------ small maths
def _row(R: list[list[float]]) -> tuple[float, ...]:
    """A column-vector 3x3 ``R`` (p' = R p) as this codebase's row-vector 3x3 (p' = p . A)."""
    return tuple(R[j][i] for i in range(3) for j in range(3))


def _affine_inv(m: tuple[float, ...]) -> tuple[float, ...]:
    inv = _inverse3(m)
    t = tuple(-(m[9] * inv[j] + m[10] * inv[3 + j] + m[11] * inv[6 + j]) for j in range(3))
    return tuple(inv) + t


def _about(A3: tuple[float, ...], c: tuple[float, float, float]) -> tuple[float, ...]:
    """``A3`` applied about the point ``c`` (c stays where it is)."""
    return tuple(A3[:9]) + tuple(c[j] - (c[0] * A3[j] + c[1] * A3[3 + j] + c[2] * A3[6 + j]) for j in range(3))


def _printing(model: LoadedModel) -> list[Part]:
    return [p for p in model.parts if p.role == "normal_part" and p.printable]


def _bbox(model: LoadedModel, A: tuple[float, ...] | None = None) -> tuple[list[float], list[float]]:
    lo, hi = [math.inf] * 3, [-math.inf] * 3
    for p in _printing(model):
        m = p.matrix("plate") if A is None else mi._compose(p.matrix("plate"), A)
        vs = p.mesh.vertices
        for i in range(0, len(vs), 3):
            q = mi._apply(m, vs[i], vs[i + 1], vs[i + 2])
            for k in range(3):
                if q[k] < lo[k]:
                    lo[k] = q[k]
                if q[k] > hi[k]:
                    hi[k] = q[k]
    return lo, hi


def _axis(axis: Any) -> int:
    if not isinstance(axis, str) or axis.lower() not in AXES:
        raise ModelEditError("The axis must be x, y or z.")
    return AXES[axis.lower()]


def _cos_sin(degrees: float) -> tuple[float, float]:
    """Exact for whole quarter turns, so a 90 degree turn of a box leaves its corners on whole millimetres."""
    if degrees % 90 == 0:
        q = int(degrees // 90) % 4
        return ((1.0, 0.0), (0.0, 1.0), (-1.0, 0.0), (0.0, -1.0))[q]
    r = math.radians(degrees)
    return math.cos(r), math.sin(r)


def _rotation(a: int, degrees: float) -> list[list[float]]:
    """Right-handed turn by ``degrees`` about axis ``a`` (seen from the positive end of the axis, anticlockwise)."""
    c, s = _cos_sin(degrees)
    if a == 0:
        return [[1, 0, 0], [0, c, -s], [0, s, c]]
    if a == 1:
        return [[c, 0, s], [0, 1, 0], [-s, 0, c]]
    return [[c, -s, 0], [s, c, 0], [0, 0, 1]]


def _norm(v: tuple[float, float, float]) -> tuple[float, float, float]:
    n = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    return (v[0] / n, v[1] / n, v[2] / n)


def _down_rotation(n: tuple[float, float, float]) -> list[list[float]]:
    """The smallest turn that points the unit vector ``n`` straight down (0, 0, -1) (Rodrigues)."""
    t = (0.0, 0.0, -1.0)
    v = (n[1] * t[2] - n[2] * t[1], n[2] * t[0] - n[0] * t[2], n[0] * t[1] - n[1] * t[0])
    c = n[0] * t[0] + n[1] * t[1] + n[2] * t[2]
    s2 = v[0] * v[0] + v[1] * v[1] + v[2] * v[2]
    if s2 < 1e-24:
        return [[1, 0, 0], [0, 1, 0], [0, 0, 1]] if c > 0 else [[1, 0, 0], [0, -1, 0], [0, 0, -1]]
    k = (1 - c) / s2
    vx = [[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]]
    vx2 = [[sum(vx[i][m] * vx[m][j] for m in range(3)) for j in range(3)] for i in range(3)]
    return [[(1.0 if i == j else 0.0) + vx[i][j] + k * vx2[i][j] for j in range(3)] for i in range(3)]


# ------------------------------------------------------------------------------------------------ the shared core
def _refuse_shared(model: LoadedModel) -> None:
    seen: dict[int, Part] = {}
    for p in model.parts:
        q = seen.setdefault(id(p.mesh), p)
        if q is not p:
            raise ModelEditError(f"{q.name} and {p.name} are the same shape placed twice in the file, so turning the model would "
                                 "have to change that one shape two different ways. Turn it in your slicer instead.")


def _apply_whole(model: LoadedModel, A3: tuple[float, ...], op: str) -> TransformResult:
    """Apply the plate-frame 3x3 ``A3`` to every part about the middle of the printing parts, then settle the model on the bed."""
    _refuse_shared(model)
    flip = mi._det(A3) < 0
    if flip:
        for p in model.parts:
            if p.mesh.split_paint:
                raise ModelEditError(f"{p.name} has colours brushed onto it in fine detail, and mirroring would put those colours "
                                     "in the wrong places, so it was not mirrored. Mirror it in your slicer instead; turning it "
                                     "here keeps its colours.")
    lo, hi = _bbox(model)
    c = tuple((lo[k] + hi[k]) / 2 for k in range(3))
    A = _about(A3, c)
    lo2, hi2 = _bbox(model, A)
    d = ((lo[0] + hi[0]) / 2 - (lo2[0] + hi2[0]) / 2, (lo[1] + hi[1]) / 2 - (lo2[1] + hi2[1]) / 2, -lo2[2])
    A = tuple(A[:9]) + (A[9] + d[0], A[10] + d[1], A[11] + d[2])
    parts = []
    for p in model.parts:
        M = p.matrix("plate")
        K = mi._compose(mi._compose(M, A), _affine_inv(M))         # local -> local, so the file's placements stay as they are
        vs = p.mesh.vertices
        nv = array("d")
        for i in range(0, len(vs), 3):
            nv.extend(mi._apply(K, vs[i], vs[i + 1], vs[i + 2]))
        kw: dict[str, Any] = {"vertices": nv, "_topology": None}
        if flip:
            tr = p.mesh.triangles
            nt = array("I", tr)
            for t in range(0, len(tr), 3):
                nt[t + 1], nt[t + 2] = tr[t + 2], tr[t + 1]
            kw["triangles"] = nt
            # the triangles keep their places in the list, so each still grew from the same triangle of the file
            kw["origin"] = p.mesh.origin if p.mesh.origin is not None else array("i", range(p.mesh.n_triangles))
        parts.append(dataclasses.replace(p, mesh=dataclasses.replace(p.mesh, **kw)))
    new = dataclasses.replace(model, parts=parts, warnings=list(model.warnings))
    return TransformResult(model, new, op, A, d)


def _base(source: Any) -> tuple[LoadedModel, LoadedModel]:
    """(the file as loaded, the model as edited so far) for a model or anything with ``.original`` and ``.model``."""
    return getattr(source, "original", source), getattr(source, "model", source)


def _rewrap(source: Any, r: TransformResult) -> TransformResult:
    r.original = _base(source)[0]
    return r


# ------------------------------------------------------------------------------------------------ the verbs
def rotate(source: Any, axis: str, degrees: float) -> TransformResult:
    """Turn the whole model ``degrees`` about the plate's ``axis`` (right-handed), then put it back on the bed."""
    a = _axis(axis)
    if isinstance(degrees, bool) or not isinstance(degrees, (int, float)) or not math.isfinite(degrees) or abs(degrees) > MAX_DEGREES:
        raise ModelEditError(f"The angle must be a number of degrees between -{MAX_DEGREES:g} and {MAX_DEGREES:g}.")
    if degrees % 360 == 0:
        raise ModelEditError("That turns the model all the way round to where it started, so nothing would change.")
    r = _apply_whole(_base(source)[1], _row(_rotation(a, float(degrees))), "rotate")
    r.info = {"axis": axis.lower(), "degrees": float(degrees)}
    return _rewrap(source, r)


def mirror(source: Any, axis: str) -> TransformResult:
    """Mirror the whole model across the plane through its middle that is square to ``axis`` (x: left becomes right)."""
    a = _axis(axis)
    S = [[1.0, 0, 0], [0, 1.0, 0], [0, 0, 1.0]]
    S[a][a] = -1.0
    r = _apply_whole(_base(source)[1], _row(S), "mirror")
    r.info = {"axis": axis.lower()}
    return _rewrap(source, r)


def _closest_on_triangle(p, a, b, c):
    """The point of triangle abc nearest p (Ericson, Real-Time Collision Detection 5.1.5)."""
    def sub(u, v):
        return (u[0] - v[0], u[1] - v[1], u[2] - v[2])

    def dot(u, v):
        return u[0] * v[0] + u[1] * v[1] + u[2] * v[2]

    def at(o, u, s, w=None, t=0.0):
        return tuple(o[k] + s * u[k] + (t * w[k] if w else 0.0) for k in range(3))
    ab, ac, ap = sub(b, a), sub(c, a), sub(p, a)
    d1, d2 = dot(ab, ap), dot(ac, ap)
    if d1 <= 0 and d2 <= 0:
        return a
    bp = sub(p, b)
    d3, d4 = dot(ab, bp), dot(ac, bp)
    if d3 >= 0 and d4 <= d3:
        return b
    vc = d1 * d4 - d3 * d2
    if vc <= 0 and d1 >= 0 and d3 <= 0:
        return at(a, ab, d1 / (d1 - d3))
    cp = sub(p, c)
    d5, d6 = dot(ab, cp), dot(ac, cp)
    if d6 >= 0 and d5 <= d6:
        return c
    vb = d5 * d2 - d1 * d6
    if vb <= 0 and d2 >= 0 and d6 <= 0:
        return at(a, ac, d2 / (d2 - d6))
    va = d3 * d6 - d5 * d4
    if va <= 0 and (d4 - d3) >= 0 and (d5 - d6) >= 0:
        return at(b, sub(c, b), (d4 - d3) / ((d4 - d3) + (d5 - d6)))
    den = 1.0 / (va + vb + vc)
    return at(a, ab, vb * den, ac, vc * den)


def _vec3(v: Any, what: str) -> tuple[float, float, float]:
    if not (isinstance(v, (list, tuple)) and len(v) == 3 and all(isinstance(x, (int, float)) and not isinstance(x, bool)
                                                                 and math.isfinite(x) for x in v)):
        raise ModelEditError(f"{what} must be three numbers: x, y and z.")
    return (float(v[0]), float(v[1]), float(v[2]))


def find_face(model: LoadedModel, point: Any, normal: Any, tol_mm: float = LAY_FLAT_TOLERANCE_MM) -> dict[str, Any]:
    """The printing triangle under ``point`` (plate mm) that faces most nearly along ``normal``.
    -> {part, triangle, normal (unit, outward, plate), distance_mm, corners}. Raises ModelEditError when there is none."""
    P = _vec3(point, "The point on the face")
    N = _vec3(normal, "The face's direction")
    if math.sqrt(sum(x * x for x in N)) < 1e-9:
        raise ModelEditError("The face's direction is zero length, so it does not say which way the face looks.")
    N = _norm(N)
    best: tuple | None = None
    nearest = math.inf
    for p in _printing(model):
        m = p.matrix("plate")
        sign = 1.0 if mi._det(m) >= 0 else -1.0
        vs, tr = p.mesh.vertices, p.mesh.triangles
        cache: dict[int, tuple[float, float, float]] = {}

        def w(i: int) -> tuple[float, float, float]:
            q = cache.get(i)
            if q is None:
                q = cache[i] = mi._apply(m, vs[3 * i], vs[3 * i + 1], vs[3 * i + 2])
            return q
        for t in range(len(tr) // 3):
            a, b, c = w(tr[3 * t]), w(tr[3 * t + 1]), w(tr[3 * t + 2])
            if any(min(a[k], b[k], c[k]) > P[k] + tol_mm or max(a[k], b[k], c[k]) < P[k] - tol_mm for k in range(3)):
                continue
            q = _closest_on_triangle(P, a, b, c)
            dist = math.sqrt(sum((q[k] - P[k]) ** 2 for k in range(3)))
            nearest = min(nearest, dist)
            if dist > tol_mm:
                continue
            e1 = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
            e2 = (c[0] - a[0], c[1] - a[1], c[2] - a[2])
            n = (e1[1] * e2[2] - e1[2] * e2[1], e1[2] * e2[0] - e1[0] * e2[2], e1[0] * e2[1] - e1[1] * e2[0])
            if math.sqrt(sum(x * x for x in n)) < 1e-12:
                continue                                              # a sliver with no area has no direction
            n = _norm((n[0] * sign, n[1] * sign, n[2] * sign))
            agree = n[0] * N[0] + n[1] * N[1] + n[2] * N[2]
            key = (agree, -dist)
            if best is None or key > best[0]:
                best = (key, p, t, n, dist, (a, b, c))
    if best is None:
        far = f" The nearest surface is {nearest:.1f} mm away." if math.isfinite(nearest) else ""
        raise ModelEditError(f"That point is not on the model's surface (nothing within {tol_mm:g} mm of it).{far} "
                             "Tap the face again.")
    (agree, _d), p, t, n, dist, corners = best
    if agree < math.cos(math.radians(LAY_FLAT_MAX_DISAGREE_DEG)):
        raise ModelEditError("The direction sent with that point does not match the way the surface there faces, so I cannot "
                             "tell which face you meant. Tap the face again.")
    return {"part": p.index, "part_name": p.name, "triangle": t, "normal": n, "distance_mm": dist, "corners": corners}


def lay_flat(source: Any, point: Any, normal: Any) -> TransformResult:
    """Turn the whole model so the face under ``point`` looks straight down, then put it on the bed."""
    model = _base(source)[1]
    face = find_face(model, point, normal)
    n = face["normal"]
    r = _apply_whole(model, _row(_down_rotation(n)), "lay_flat")
    height = max(mi._apply(r.matrix, *q)[2] for q in face["corners"])
    r.info = {"part": face["part"], "face_normal_plate": [round(x, 6) for x in n], "face_height_plate_mm": round(height, 4)}
    if height > ON_BED_MM:
        r.warnings.append(f"The face you chose now faces straight down, but another part of the model is lower, so that face sits "
                          f"{height:.2f} mm above the bed rather than on it.")
    return _rewrap(source, r)


# ------------------------------------------------------------------------------------------------ measuring (reads only)
def nearest_corner(model: LoadedModel, point: tuple[float, float, float], frame: str = "plate") -> dict[str, Any]:
    """The corner of any printing part nearest ``point``, in ``frame``."""
    best = (math.inf, None, None)
    for p in _printing(model):
        m = p.matrix(frame)
        vs = p.mesh.vertices
        for i in range(0, len(vs), 3):
            q = mi._apply(m, vs[i], vs[i + 1], vs[i + 2])
            d = (q[0] - point[0]) ** 2 + (q[1] - point[1]) ** 2 + (q[2] - point[2]) ** 2
            if d < best[0]:
                best = (d, q, p)
    d2, q, p = best
    return {"point": [round(v, 6) for v in q], "part": p.index, "part_name": p.name, "moved_mm": round(math.sqrt(d2), 6)}


def distance(a: tuple[float, float, float], b: tuple[float, float, float]) -> dict[str, float]:
    d = [b[k] - a[k] for k in range(3)]
    return {"distance_mm": round(math.sqrt(sum(x * x for x in d)), 6), "dx_mm": round(d[0], 6), "dy_mm": round(d[1], 6),
            "dz_mm": round(d[2], 6)}


def measure(model: LoadedModel | None, a: Any, b: Any, *, snap: bool = False, frame: str = "plate") -> dict[str, Any]:
    """Distance from ``a`` to ``b`` (and along each axis). With ``snap`` each point is first moved to the nearest corner of the
    model, which is what a tap on a corner means; ``model`` is needed only then."""
    pa, pb = _vec3(a, "The first point"), _vec3(b, "The second point")
    out: dict[str, Any] = {"frame": frame, "snapped": None}
    if snap:
        if model is None:
            raise ModelEditError("Snapping to a corner needs the model.")
        sa, sb = nearest_corner(model, pa, frame), nearest_corner(model, pb, frame)
        out["snapped"] = {"a": sa, "b": sb}
        pa, pb = tuple(sa["point"]), tuple(sb["point"])
    out["a"], out["b"] = [round(v, 6) for v in pa], [round(v, 6) for v in pb]
    out.update(distance(pa, pb))
    return out


# ------------------------------------------------------------------------------------------------ writing an STL
def save_stl(model: LoadedModel, dest: str | Path) -> dict[str, Any]:
    """Every printing part, as it sits on the plate, into one binary STL. For a model that came from an STL (one part, no
    colours), which is the only kind this is used for: a 3MF is saved with ``model_edit.save_3mf`` so its colours are kept."""
    parts = _printing(model)
    n = sum(p.mesh.n_triangles for p in parts)
    with open(dest, "wb") as f:
        f.write(b"PrinterPilot".ljust(80, b"\0") + struct.pack("<I", n))
        for p in parts:
            m = p.matrix("plate")
            flip = mi._det(m) < 0
            vs, tr = p.mesh.vertices, p.mesh.triangles
            for t in range(0, len(tr), 3):
                i, j, k = tr[t], tr[t + 1], tr[t + 2]
                if flip:
                    j, k = k, j
                a = mi._apply(m, vs[3 * i], vs[3 * i + 1], vs[3 * i + 2])
                b = mi._apply(m, vs[3 * j], vs[3 * j + 1], vs[3 * j + 2])
                c = mi._apply(m, vs[3 * k], vs[3 * k + 1], vs[3 * k + 2])
                e1 = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
                e2 = (c[0] - a[0], c[1] - a[1], c[2] - a[2])
                nn = (e1[1] * e2[2] - e1[2] * e2[1], e1[2] * e2[0] - e1[0] * e2[2], e1[0] * e2[1] - e1[1] * e2[0])
                ln = math.sqrt(sum(x * x for x in nn)) or 1.0
                f.write(struct.pack("<12fH", nn[0] / ln, nn[1] / ln, nn[2] / ln, *a, *b, *c, 0))
    return {"written": str(dest), "triangles": n}
