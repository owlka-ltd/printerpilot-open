"""The first CAD editing verb: make one part of a multi-part model thicker or thinner along one axis, and carry along
what is stuck to it.

    result = scale_part(load_model("gardengnome.3mf"), "Lebkuchenmann v4-SOLID-1", "z", to_size_mm=18, stretch_extruder=2)
    save_3mf(result, "topper.3mf")

WHAT IT DOES
  1. STRETCH. Picks the part's STRETCHED REGION: the triangles painted ``stretch_extruder`` (the whole part when that is
     not given). Along the axis the region is cut into three: BELOW the stretch ZONE nothing moves; INSIDE the zone every
     coordinate is scaled by ``k`` about the zone's bottom; ABOVE the zone everything is carried up (or down) rigidly by
     the zone's growth, so the top of the region keeps its shape and its rounded edges instead of being pulled tall.
     The zone is the widest piece of the region with no vertex inside it ("auto": a straight wall, which is the only place
     a stretch cannot distort a detail), or ``zone=(low, high)``, or ``"uniform"`` (the whole region scaled evenly, which
     does distort a rounded top). Vertices outside the region's triangles stay exactly where they were, so the held colours
     keep their size. No vertex is added or removed and no triangle changes its corners, so a watertight part stays
     watertight.
  2. CARRY. Any OTHER part that is ATTACHED to the stretched region's top surface is TRANSLATED (never scaled) by the
     same distance that surface moved, so it stays attached and keeps its own dimensions.

``k`` is given as ``factor=`` (the stretched region's thickness is multiplied by it) or worked out from ``to_size_mm=``
(the WHOLE part, held colours included, ends up that long along the axis; measured in ``frame``, default the build plate,
which is the size the slicer prints).

WHAT "ATTACHED" MEANS, AND HOW IT IS DECIDED. Part P is attached when, measured along the axis in the object frame:
    take P's LOWEST POINTS (its corners within ``attach_tolerance_mm`` of its lowest level, at most 400 of them) and, for
    each, look straight down at the stretched region's upward-facing faces (as they were BEFORE the edit). A lowest point
    is "on the surface" when a face lies under it within ``attach_tolerance_mm`` of its own height. P is attached when at
    least HALF of its lowest points are on the surface.
In words: *P rests on the top of the stretched region.* An attached part moves along the axis by exactly what the
surface under it moved: the shift the stretch gives a point at that surface's height (the median over its lowest
points). Up for k > 1, down for k < 1. Only parts in the same object and build item as the stretched one are looked at.

WHAT IT DOES NOT HANDLE (it says so rather than guess; each is reported in ``warnings`` where it can be noticed):
  * Parts attached to a part that was itself carried (a button on a decoration) are not followed. The decoration moves;
    the button is left, and is named in ``warnings`` if it overlaps the stretched span.
  * Only the TOP side is carried. Something hanging off the underside of the stretched region, or the sides of the stretch,
    is not moved. The region's lowest point never moves.
  * A part is judged by its lowest points only. A part that touches the surface only with its side, or leans on it, is not
    attached by this rule; a part that merely hovers within the tolerance is.
  * "Top" means faces that look along +axis in the object frame. Overhanging undersides are never a surface to ride on.
  * A round or angled build item (a placement that turns the object) is refused, because the axis would no longer mean the
    same thing on the plate and in the object. A scale and a shift are fine.
  * The stretched region is a colour, not a shape: a boundary between colours that is not level (not square to the
    axis) stretches the held side's triangles that touch it (counted in ``dragged_triangles``), it does not cut a clean step.
  * "auto" finds a straight band by the gap between vertex levels. A wall that is itself covered in detail, or a region whose
    straight part is under 15% of its height, is refused (give ``zone=`` or ``"uniform"``).
  * Mesh shared by two parts (the same mesh placed twice) is refused rather than changing both.
  * Writing: only a part that is a DIRECT component of its build object and a file in millimetres can be saved.
    ``Metadata/model_settings.config``'s ``matrix`` metadata is NOT rewritten (the loader does not read it; its meaning
    after a stretch is not established, see ``save_3mf``). NOT tested in an actual slicer.

THREAT MODEL: a customer's honest mistakes (a wrong part, a target that cannot be reached, a file the writer cannot
round-trip). Nothing here defends against a hostile file.
"""
from __future__ import annotations

import dataclasses
import math
import re
import zipfile
from array import array
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import model_import as mi
from .model_import import LoadedModel, MeshData, Part
from . import model_preview as mp

DEFAULT_ATTACH_TOLERANCE_MM = 0.1
AXES = {"x": 0, "y": 1, "z": 2}


class ModelEditError(Exception):
    """The edit was refused. ``reason`` is one plain sentence for the customer."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass
class ScaleResult:
    original: LoadedModel
    model: LoadedModel                       # the edited model; ``original`` is untouched
    part_index: int                          # the part that was stretched (1-based, as in the report)
    axis: str
    factor: float                            # the factor actually applied to the stretched region's thickness
    zone_object_mm: tuple[float, float]      # (low, high) along the axis, object frame: the band that was stretched. Below it nothing moved
    zone_plate_mm: tuple[float, float]       # the same band as it sits on the build plate
    region_triangles: int
    dragged_triangles: int                   # held triangles that share a corner with the region and were moved by it
    moved: list[dict[str, Any]] = field(default_factory=list)       # carried parts: {index, name, shift_object_mm, shift_plate_mm}
    warnings: list[str] = field(default_factory=list)

    def report(self, frame: str = "plate") -> dict[str, Any]:
        return self.model.report(frame)


# ------------------------------------------------------------------------------------------------ small maths
def _inverse3(m: tuple[float, ...]) -> tuple[float, ...]:
    a, b, c, d, e, f, g, h, i = m[:9]
    det = a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)
    if abs(det) < 1e-12:
        raise ModelEditError("A part's placement in the file squashes it flat, so it cannot be edited.")
    inv = ((e * i - f * h), -(b * i - c * h), (b * f - c * e),
           -(d * i - f * g), (a * i - c * g), -(a * f - c * d),
           (d * h - e * g), -(a * h - b * g), (a * e - b * d))
    return tuple(x / det for x in inv)


def _axis_coord(m: tuple[float, ...], vs: array, a: int) -> list[float]:
    """The object-frame coordinate along axis ``a`` of every vertex."""
    return [vs[i] * m[a] + vs[i + 1] * m[3 + a] + vs[i + 2] * m[6 + a] + m[9 + a] for i in range(0, len(vs), 3)]


def _plate_scale_along(part: Part, a: int) -> float:
    """How much the build item stretches the object along axis ``a``. Refuses an item that turns the object."""
    m = part.item
    for r in range(3):
        for c in range(3):
            if r != c and abs(m[3 * r + c]) > 1e-9:
                raise ModelEditError("This model sits turned or tilted on the plate, and this edit only works on a model lying straight. "
                                     "Straighten it in your slicer and add it to your Library again.")
    s = m[3 * a + a]
    if s <= 0:
        raise ModelEditError("This model is mirrored on the plate, which this edit does not support.")
    return s


def _find_part(model: LoadedModel, part: int | str) -> Part:
    if isinstance(part, int):
        for p in model.parts:
            if p.index == part:
                return p
        raise ModelEditError(f"There is no part number {part} in this model (it has {len(model.parts)}).")
    hits = [p for p in model.parts if p.name == part]
    if not hits:
        raise ModelEditError(f"There is no part called '{part}'. Parts are: " + ", ".join(p.name for p in model.parts[:20]) + ".")
    if len(hits) > 1:
        raise ModelEditError(f"More than one part is called '{part}'; give its number instead.")
    return hits[0]


def _region_mask(p: Part, extruder: int | None) -> list[bool]:
    n = p.mesh.n_triangles
    if extruder is None:
        return [True] * n
    mask = []
    for t in range(n):
        st = p.mesh.paint[t]
        if st == 255:
            mask.append(any((s if s else p.extruder) == extruder for s in p.mesh.split_paint[t]))
        else:
            mask.append((st if st else p.extruder) == extruder)
    return mask


MAX_CONTACT_POINTS = 400
_CELL = 2.0                      # mm (object frame) per bucket of the top-surface lookup


class _TopSurface:
    """The faces of the stretched region that look along +axis (its top), in the object frame, with a straight-down lookup:
    "how high is the top surface at this (b, c) position". Faces are bucketed on a grid so a lookup touches a few triangles."""

    def __init__(self, m: tuple[float, ...], vs: array, tris: array, mask: list[bool], a: int):
        self.a = a
        self.b, self.c = [i for i in range(3) if i != a]
        self.cache: dict[int, tuple[float, float, float]] = {}
        self.tri: list[tuple[float, ...]] = []
        self.grid: dict[tuple[int, int], list[int]] = {}
        pt = self._pt
        for t, inside in enumerate(mask):
            if not inside:
                continue
            p0, p1, p2 = (pt(m, vs, tris[3 * t + j]) for j in range(3))
            e1 = [p1[i] - p0[i] for i in range(3)]
            e2 = [p2[i] - p0[i] for i in range(3)]
            n = (e1[1] * e2[2] - e1[2] * e2[1], e1[2] * e2[0] - e1[0] * e2[2], e1[0] * e2[1] - e1[1] * e2[0])
            if n[a] <= 1e-12:
                continue                                              # faces down, on its side, or has no area
            idx = len(self.tri)
            B, C = self.b, self.c
            self.tri.append((p0[B], p0[C], p1[B], p1[C], p2[B], p2[C], p0[a], p1[a], p2[a]))
            for gi in range(int(math.floor(min(p0[B], p1[B], p2[B]) / _CELL)), int(math.floor(max(p0[B], p1[B], p2[B]) / _CELL)) + 1):
                for gj in range(int(math.floor(min(p0[C], p1[C], p2[C]) / _CELL)), int(math.floor(max(p0[C], p1[C], p2[C]) / _CELL)) + 1):
                    self.grid.setdefault((gi, gj), []).append(idx)

    def _pt(self, m, vs, i):
        r = self.cache.get(i)
        if r is None:
            r = self.cache[i] = _obj_xyz(m, vs, i)
        return r

    def height_at(self, pb: float, pc: float, not_above: float) -> float | None:
        """Height of the highest upward-facing face over (pb, pc) that is not above ``not_above``; None if there is none."""
        best = None
        for idx in self.grid.get((int(math.floor(pb / _CELL)), int(math.floor(pc / _CELL))), ()):
            x0, y0, x1, y1, x2, y2, z0, z1, z2 = self.tri[idx]
            den = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
            if abs(den) < 1e-14:
                continue
            l1 = ((y1 - y2) * (pb - x2) + (x2 - x1) * (pc - y2)) / den
            l2 = ((y2 - y0) * (pb - x2) + (x0 - x2) * (pc - y2)) / den
            l3 = 1.0 - l1 - l2
            if l1 < -1e-9 or l2 < -1e-9 or l3 < -1e-9:
                continue
            h = l1 * z0 + l2 * z1 + l3 * z2
            if h <= not_above and (best is None or h > best):
                best = h
        return best


# ------------------------------------------------------------------------------------------------ the verb
def scale_part(model: LoadedModel, part: int | str, axis: str, *, factor: float | None = None, to_size_mm: float | None = None,
               stretch_extruder: int | None = None, zone: Any = "auto", frame: str = "plate",
               attach_tolerance_mm: float = DEFAULT_ATTACH_TOLERANCE_MM) -> ScaleResult:
    """Stretch one part along one axis and translate what is attached to it. See the module docstring for the rules.

    ``factor`` XOR ``to_size_mm``. ``zone`` is "auto" (the widest stretch of the region with no detail in it), "uniform"
    (the whole region, proportionally) or ``(low, high)`` coordinates along the axis, in ``frame``. ``frame`` ("plate" or
    "object") says which frame ``to_size_mm``, a ``zone`` pair and the tolerance are in.
    Raises ``ModelEditError`` (plain English) and changes nothing when it cannot do what was asked."""
    if (factor is None) == (to_size_mm is None):
        raise ModelEditError("Give either a scale factor or a target size, not both and not neither.")
    if frame not in ("plate", "object"):
        raise ModelEditError("frame must be 'plate' or 'object'.")
    if axis.lower() not in AXES:
        raise ModelEditError("The axis must be x, y or z.")
    a = AXES[axis.lower()]
    target = _find_part(model, part)
    if target.role != "normal_part" or not target.printable:
        raise ModelEditError(f"{target.name} is a modifier, support or non-printing part, which this does not stretch.")
    if any(q is not target and q.mesh is target.mesh for q in model.parts):
        raise ModelEditError(f"{target.name} shares its shape with another part, so stretching it would change both.")
    s_plate = _plate_scale_along(target, a)                        # object mm -> plate mm along the axis
    unit = s_plate if frame == "plate" else 1.0

    mesh = target.mesh
    m = target.to_object
    vs = mesh.vertices
    tris = mesh.triangles
    coord = _axis_coord(m, vs, a)
    mask = _region_mask(target, stretch_extruder)
    n_region = sum(mask)
    if n_region == 0:
        raise ModelEditError(f"{target.name} has no triangles painted with extruder {stretch_extruder}, so there is nothing to stretch.")
    nv = len(vs) // 3
    moved = bytearray(nv)
    used = bytearray(nv)
    for t in range(len(tris) // 3):
        for k in (3 * t, 3 * t + 1, 3 * t + 2):
            used[tris[k]] = 1
            if mask[t]:
                moved[tris[k]] = 1
    mv = [coord[i] for i in range(nv) if moved[i]]
    hv = [coord[i] for i in range(nv) if used[i] and not moved[i]]
    c0, r_hi = min(mv), max(mv)
    if r_hi - c0 < 1e-9:
        raise ModelEditError(f"The part to stretch is flat along {axis.lower()} (it has no thickness there), so it cannot be scaled.")
    held_lo, held_hi = (min(hv), max(hv)) if hv else (math.inf, -math.inf)
    za, zb = _choose_zone(zone, coord, mask, tris, c0, r_hi, s_plate, target, a, frame, axis.lower())

    def g(pos: float, k: float) -> float:
        """Where a point at ``pos`` along the axis ends up: fixed below the zone, stretched in it, carried rigidly above it."""
        if pos <= za:
            return pos
        if pos >= zb:
            return pos + (k - 1.0) * (zb - za)
        return za + k * (pos - za)

    def extent(k: float) -> float:
        return max(held_hi, g(r_hi, k)) - min(held_lo, c0)

    if factor is not None:
        k = float(factor)
        if not math.isfinite(k) or k <= 0:
            raise ModelEditError("The scale factor must be a number above zero.")
    else:
        want = float(to_size_mm) / unit
        if not math.isfinite(want) or want <= 0:
            raise ModelEditError("The target size must be a number above zero.")
        floor = extent(1e-9)
        if want < floor - 1e-9:
            raise ModelEditError(f"{target.name} cannot be made as small as {to_size_mm:g} mm: with the stretched band squeezed to "
                                 f"nothing it is still {floor * unit:.3f} mm along {axis.lower()}.")
        lo_k, hi_k = 1e-9, 1.0
        while extent(hi_k) < want:
            hi_k *= 2
            if hi_k > 1e9:
                raise ModelEditError("That target size cannot be reached by stretching this part.")
        for _ in range(200):
            mid = (lo_k + hi_k) / 2
            if extent(mid) < want:
                lo_k = mid
            else:
                hi_k = mid
        k = hi_k
        if abs(extent(k) - want) > 1e-6:
            raise ModelEditError("That target size cannot be reached exactly by stretching this part.")

    # ---- the stretch
    inv = _inverse3(m)
    new_vs = array("d", vs)
    displaced = bytearray(nv)
    for i in range(nv):
        if moved[i]:
            dp = g(coord[i], k) - coord[i]                           # object-frame shift along the axis
            if dp != 0.0:
                displaced[i] = 1
                new_vs[3 * i] += dp * inv[3 * a]
                new_vs[3 * i + 1] += dp * inv[3 * a + 1]
                new_vs[3 * i + 2] += dp * inv[3 * a + 2]
    dragged = 0
    if stretch_extruder is not None:
        for t in range(len(tris) // 3):
            if not mask[t] and any(displaced[tris[3 * t + j]] for j in range(3)):
                dragged += 1
    # ``replace`` keeps every other field of the mesh as it was, ``origin`` above all: a part that already had a hole cut in it
    # records, per triangle, which triangle of the FILE it grew from, and ``save_3mf`` cannot write the part back without it.
    # (Naming the fields one by one is how this used to drop it.) The cached topology belongs to the old corners.
    new_mesh = dataclasses.replace(mesh, vertices=new_vs, _topology=None)
    new_parts = {target.index: dataclasses.replace(target, mesh=new_mesh)}

    # ---- the carry
    warnings: list[str] = []
    tol = attach_tolerance_mm / unit
    surface = _TopSurface(m, vs, tris, mask, a)
    tpts = target.world_points("object")
    carried: list[dict[str, Any]] = []
    for q in model.parts:
        if q is target or q.src_parent != target.src_parent or q.item != target.item or q.src_depth != target.src_depth:
            continue
        pts = q.world_points("object")
        qa = [pt[a] for pt in pts]
        qmin, qmax = min(qa), max(qa)
        contact = [pt for pt in pts if pt[a] <= qmin + tol]
        step = max(1, len(contact) // MAX_CONTACT_POINTS)
        contact = contact[::step]
        b, c = [i for i in range(3) if i != a]
        heights = []
        for pt in contact:
            h = surface.height_at(pt[b], pt[c], pt[a] + tol)
            if h is not None and abs(h - pt[a]) <= tol:
                heights.append(h)
        # No "not below the stretched region's lowest point" guard is needed here. Every counted lowest point is within tol of an
        # upward face that is at or above that lowest point (c0), and the part's own lowest point can sit a further tol below the
        # counted points, so qmin >= c0 - 2*tol. A part in that band rests at about c0, so its shift, g(top, k) - top, is about zero.
        if heights and len(heights) * 2 >= len(contact):
            heights.sort()
            top = heights[len(heights) // 2]
            shift = g(top, k) - top
            nm = list(q.to_object)
            nm[9 + a] += shift
            new_parts[q.index] = dataclasses.replace(q, to_object=tuple(nm))
            carried.append({"index": q.index, "name": q.name, "shift_object_mm": shift, "shift_plate_mm": shift * s_plate})
        elif qmax > c0 + tol and all(min(pt[i] for pt in pts) <= max(pt[i] for pt in tpts) and max(pt[i] for pt in pts) >= min(pt[i] for pt in tpts)
                                     for i in (b, c)):
            warnings.append(f"{q.name} overlaps the stretched part's span but was NOT moved (only {len(heights)} of its {len(contact)} lowest "
                            f"points sit on the top of the stretched region, within {attach_tolerance_mm:g} mm).")
    out_parts = [new_parts.get(p.index, p) for p in model.parts]
    new_model = dataclasses.replace(model, parts=out_parts, warnings=list(model.warnings))
    zp = tuple(s_plate * z + target.item[9 + a] for z in (za, zb))
    res = ScaleResult(model, new_model, target.index, axis.lower(), k, (za, zb), (zp[0], zp[1]), n_region, dragged, carried, warnings)
    if dragged:
        res.warnings.append(f"{dragged:,} triangles of the held colours touch the stretched colour where it moved and were moved "
                            "with it; the colour boundary is not level.")
    return res


def _choose_zone(zone: Any, coord: list[float], mask: list[bool], tris: array, c0: float, r_hi: float, s_plate: float,
                 target: Part, a: int, frame: str, axis: str) -> tuple[float, float]:
    """The band (low, high) along the axis, object frame, that actually stretches."""
    if isinstance(zone, str):
        if zone == "uniform":
            return c0, r_hi
        if zone != "auto":
            raise ModelEditError("zone must be 'auto', 'uniform' or a (low, high) pair.")
        levels = sorted({round(coord[tris[3 * t + j]], 6) for t, inside in enumerate(mask) if inside for j in range(3)})
        gap, lo = max(((levels[i + 1] - levels[i], levels[i]) for i in range(len(levels) - 1)), default=(0.0, c0),
                      key=lambda gl: (gl[0], -gl[1]))
        if gap < 0.15 * (r_hi - c0):
            cut = (" A hole cut into it counts as detail, because a band through the hole would stretch the hole's shape too."
                   if target.mesh.origin is not None else "")
            raise ModelEditError(f"There is no plain, straight stretch of {target.name} along {axis} to lengthen: its widest piece with no "
                                 f"detail in it is only {gap * s_plate:.2f} mm of its {(r_hi - c0) * s_plate:.2f} mm.{cut} Give the band to "
                                 "stretch as zone=(low, high), or zone='uniform' to scale the whole thing evenly.")
        return lo, lo + gap
    try:
        lo, hi = (float(z) for z in zone)
    except (TypeError, ValueError):
        raise ModelEditError("zone must be 'auto', 'uniform' or a (low, high) pair.") from None
    if frame == "plate":
        lo, hi = ((z - target.item[9 + a]) / s_plate for z in (lo, hi))
    if not (c0 - 1e-6 <= lo < hi <= r_hi + 1e-6):
        raise ModelEditError(f"The band to stretch must lie inside the part being stretched (it spans {c0 * s_plate + target.item[9 + a]:.3f} "
                             f"to {r_hi * s_plate + target.item[9 + a]:.3f} mm on the plate along {axis}).")
    return max(lo, c0), min(hi, r_hi)


def _obj_xyz(m: tuple[float, ...], vs: array, i: int) -> tuple[float, float, float]:
    x, y, z = vs[3 * i], vs[3 * i + 1], vs[3 * i + 2]
    return (x * m[0] + y * m[3] + z * m[6] + m[9], x * m[1] + y * m[4] + z * m[7] + m[10], x * m[2] + y * m[5] + z * m[8] + m[11])


# ------------------------------------------------------------------------------------------------ writing a 3MF
_MESH_OBJ = re.compile(rb'<object\b[^>]*?\bid="(\d+)"[^>]*?>(.*?)</object>', re.S)
_VERT = re.compile(rb'<vertex x="([^"]+)" y="([^"]+)" z="([^"]+)"\s*/>')
_PREVIEWS = {  # member -> (view, flatten onto RGB?). Sizes are read from the member being replaced.
    "Metadata/plate_1.png": ("iso", "lit"), "Metadata/plate_no_light_1.png": ("iso", "flat"), "Metadata/top_1.png": ("top", "lit"),
    "Metadata/pick_1.png": ("iso", "pick"), "Metadata/plate_1_small.png": ("iso", "lit"),
    "Auxiliaries/.thumbnails/thumbnail_3mf.png": ("iso", "lit"), "Auxiliaries/.thumbnails/thumbnail_middle.png": ("iso", "lit"),
    "Auxiliaries/.thumbnails/thumbnail_small.png": ("iso", "lit"),
}


def _g(x: float) -> bytes:
    return format(x, ".9g").encode()


def _encode_state(state: int) -> bytes:
    """Bambu's ``paint_color`` text for a triangle painted wholly one colour (the inverse of ``model_import._decode_paint``)."""
    if state == 0:
        return b""
    if state < 3:
        return format(state << 2, "x").encode()
    if state - 3 > 15:
        raise ModelEditError(f"Extruder {state} is more colours than this can write back into the file.")
    return (format(state - 3, "x") + "C").encode()


_TRI_EL = re.compile(rb"<triangle\b([^>]*?)/?>")
_PAINT_ATTRS = ("paint_color", "slic3rpe:mmu_segmentation")
_VERTICES_EL = re.compile(rb"(<vertices>)(.*?)(</vertices>)", re.S)
_TRIANGLES_EL = re.compile(rb"(<triangles>)(.*?)(</triangles>)", re.S)
_IND_VERTEX = re.compile(rb"\n([ \t]*)<vertex")
_IND_TRIANGLE = re.compile(rb"\n([ \t]*)<triangle")


def _rewrite_mesh(data: bytes, old: Part, new: Part) -> bytes:
    """Write ``new``'s mesh into the model file text ``data``, in place of ``old``'s."""
    found = [mm for mm in _MESH_OBJ.finditer(data) if mm.group(1).decode() == old.src_object]
    if len(found) != 1:
        raise ModelEditError(f"Could not find {old.name}'s mesh in the file exactly once, so it was not saved.")
    body_start, body_end = found[0].span(2)
    om, nm = old.mesh, new.mesh
    if nm.origin is None and nm.triangles == om.triangles and len(nm.vertices) == len(om.vertices):
        # only corners moved (a stretch): rewrite those vertex lines and nothing else
        verts = list(_VERT.finditer(data, body_start, body_end))
        if len(verts) != len(nm.vertices) // 3:
            raise ModelEditError(f"{old.name}'s corners are not written in the usual layout, so they cannot be updated safely.")
        pieces: list[bytes] = []
        last = 0
        for i, vm in enumerate(verts):
            if any(om.vertices[3 * i + j] != nm.vertices[3 * i + j] for j in range(3)):
                pieces.append(data[last:vm.start()])
                pieces.append(b'<vertex x="' + _g(nm.vertices[3 * i]) + b'" y="' + _g(nm.vertices[3 * i + 1]) + b'" z="' + _g(nm.vertices[3 * i + 2]) + b'"/>')
                last = vm.end()
        pieces.append(data[last:])
        return b"".join(pieces)
    # triangles were cut: rewrite the corner list and the triangle list of this one mesh.
    # MEMORY: everything is read IN PLACE (match positions into ``data``, no copy of the mesh text, no Python object per triangle
    # kept) and the new text is made in blocks of 50,000 lines; a 1.5M-triangle mesh took ~1.1 GB the other way, which the hub's
    # memory watch counts against the process.
    vsec = _VERTICES_EL.search(data, body_start, body_end)
    tsec = _TRIANGLES_EL.search(data, body_start, body_end)
    if vsec is None or tsec is None:
        raise ModelEditError(f"{old.name}'s mesh is not laid out the usual way, so it cannot be rewritten safely.")
    v0, v1 = vsec.span(2)
    t0, t1 = tsec.span(2)
    old_tris: list[bytes] = []
    interned: dict[bytes, bytes] = {}                    # a file has a handful of distinct colour texts, not a million
    attr_name = None
    for tm in _TRI_EL.finditer(data, t0, t1):
        at = mi._attrs(tm.group(1))
        extra = set(at) - {"v1", "v2", "v3", *_PAINT_ATTRS}
        if extra:
            raise ModelEditError(f"{old.name} has triangle properties ({sorted(extra)[0]}) that cannot be carried through a cut.")
        pa = next((k for k in _PAINT_ATTRS if k in at), None)
        attr_name = attr_name or pa
        code = at.get(pa, "").encode() if pa else b""
        old_tris.append(interned.setdefault(code, code))
    if len(old_tris) != om.n_triangles:
        raise ModelEditError(f"{old.name}'s triangles are not written in the usual layout, so they cannot be rewritten safely.")
    attr_name = attr_name or "paint_color"
    ind = _IND_VERTEX.search(data, v0, v1)
    ind_v = ind.group(1) if ind else b""
    ind = _IND_TRIANGLE.search(data, t0, t1)
    ind_t = ind.group(1) if ind else b""

    def trailing_blanks(a: int, z: int) -> bytes:
        """What ``re.search(rb"[ \t]*$", data[a:z])`` finds, without copying the section."""
        k = max(a, z - 64)
        got = re.search(rb"[ \t]*$", data[k:z]).group()
        if k > a and len(got) == z - k:                  # the blank run reaches the edge of the window: look at all of it
            got = re.search(rb"[ \t]*$", data[a:z]).group()
        return got
    tail_v = trailing_blanks(v0, v1)
    tail_t = trailing_blanks(t0, t1)
    vs = nm.vertices
    nv = len(vs) // 3
    attr_pre = b' ' + attr_name.encode() + b'="'
    chunks: list[bytes] = [data[:v0], b"\n"]
    for lo in range(0, nv, 50000):
        chunks.append(b"".join(ind_v + b'<vertex x="' + repr(vs[3 * i]).encode() + b'" y="' + repr(vs[3 * i + 1]).encode() + b'" z="' +
                               repr(vs[3 * i + 2]).encode() + b'"/>\n' for i in range(lo, min(nv, lo + 50000))))
    chunks += [tail_v, data[v1:t0], b"\n"]
    tr = nm.triangles
    for lo in range(0, nm.n_triangles, 50000):
        lines = []
        for t in range(lo, min(nm.n_triangles, lo + 50000)):
            o = nm.origin[t]
            code = old_tris[o] if o >= 0 else _encode_state(nm.paint[t])
            if o < 0 and nm.paint[t] == 255:
                raise ModelEditError("The colours around the cut could not be redrawn safely, so the cut was not made. Try a slightly different position or size.")
            lines.append(ind_t + b'<triangle v1="%d" v2="%d" v3="%d"' % (tr[3 * t], tr[3 * t + 1], tr[3 * t + 2])
                         + (attr_pre + code + b'"' if code else b"") + b"/>\n")
        chunks.append(b"".join(lines))
    chunks += [tail_t, data[t1:]]
    return b"".join(chunks)


def save_3mf(result: Any, dest: str | Path) -> dict[str, Any]:
    """Write the edited model as a 3MF. ``result`` is anything with ``.original`` (the model as loaded from the file) and
    ``.model`` (the edited one): the result of ``scale_part`` or ``cut_hole``, including one that followed the other.

    The source file is copied with these changes and no others:
      * the mesh of every part whose mesh was edited (a stretched part's moved corners; a cut part's whole corner and triangle
        list, each triangle keeping the colour text it had in the file, new ones given their colour);
      * the placement of every part that was moved (its ``<component>`` line, and its ``assemble_item`` line in
        ``Metadata/model_settings.config``, kept equal to the component's);
      * the face counts in ``Metadata/model_settings.config`` of every part whose triangle count changed (otherwise a slicer
        file would claim the old count);
      * EVERY preview picture, redrawn.
    Every other member (colours, names, other settings, the other meshes) is copied byte for byte.
    -> {"written": dest, "previews": [member names regenerated]}.

    Refuses (``ModelEditError``) when it cannot do that faithfully, rather than write a file that looks right and is not.
    The ``matrix`` lines in ``Metadata/model_settings.config`` are left as they were: the loader does not read them, and
    what Bambu Studio does with a stale one was not established (it was NOT opened in a slicer). Pictures are drawn by
    ``model_preview``, not by a slicer."""
    original, edited = result.original, result.model
    src, dst = Path(original.path), Path(dest)
    if original.kind != "3mf":
        raise ModelEditError("Only a 3MF can be saved with its edits; an STL has no parts to write back.")
    if original.unit != "millimeter":
        raise ModelEditError("This file is not in millimetres; saving an edit to it is not supported.")
    if dst.resolve() == src.resolve():
        raise ModelEditError("Save the edit to a new file; the original is never overwritten.")
    if len(original.parts) != len(edited.parts):
        raise ModelEditError("The edited model does not have the same parts as the file, so it cannot be saved over it.")
    pairs = list(zip(original.parts, edited.parts))
    new_meshes = [(o, n) for o, n in pairs if n.mesh is not o.mesh]
    moved = [(o, n) for o, n in pairs if n.to_object != o.to_object]
    for o, n in moved:
        if n.to_object[:9] != o.to_object[:9]:
            raise ModelEditError(f"{o.name} was turned or scaled, not just moved; saving that is not supported.")
        if o.src_depth != 1 or o.src_parent is None:
            raise ModelEditError(f"{o.name} is nested deeper than this can write back.")
    with zipfile.ZipFile(src) as z0:
        # Either slicer's part list: Bambu/Orca's model_settings.config (face counts), or PrusaSlicer's Slic3r_PE_model.config,
        # which records each part by its triangle NUMBERS (firstid/lastid), so a changed count would put its parts in the wrong
        # triangles. Neither is rewritten for a changed count, so with either the count must stay the same.
        names0 = set(z0.namelist())
        has_part_list = bool(names0 & {"Metadata/model_settings.config", "Metadata/Slic3r_PE_model.config"})
        prusa_list = "Metadata/Slic3r_PE_model.config" in names0
    for o, n in new_meshes:
        # A mesh that IS its build object (depth 0: how PrusaSlicer and most CAD programs write a 3MF) can have its corners and
        # triangle order rewritten in place like any other. What it cannot have is a changed triangle COUNT, because the face
        # counts in the slicer's part list are found through the parent object, which such a mesh does not have. A file with
        # no slicer part list at all (a plain 3MF: one mesh per object and nothing else) has no face count to keep in step,
        # so there the count may change (lettering on a plain 3MF, model_emboss).
        top_level_same_count = o.src_depth == 0 and (n.mesh.n_triangles == o.mesh.n_triangles or not has_part_list)
        if prusa_list and o.src_depth == 0 and n.mesh.n_triangles != o.mesh.n_triangles:
            raise ModelEditError(f"This 3MF was saved by PrusaSlicer, which records which triangles belong to each part by their "
                                 f"numbers, and this change adds or removes triangles in {o.name}, so it cannot be saved into the "
                                 "file safely. Nothing was saved and your original model is untouched. Export the model from "
                                 "PrusaSlicer as an STL to change it here.")
        if o.src_file is None or (o.src_depth != 1 and not top_level_same_count):
            raise ModelEditError(f"{o.name} is not a direct component of its object in the file; saving that shape is not supported.")
    with zipfile.ZipFile(src) as zin:
        names = set(zin.namelist())
        main = "3D/3dmodel.model" if "3D/3dmodel.model" in names else next(n for n in names if n.lower().endswith("3dmodel.model"))
        replace: dict[str, bytes] = {}
        # ---- edited meshes
        for o, n in new_meshes:
            data = replace.get(o.src_file) or zin.read(o.src_file)
            replace[o.src_file] = _rewrite_mesh(data, o, n)
        # ---- moved parts' placements, in the component list
        # (Nothing moved: the text goes through untouched, rather than being decoded and encoded again, two more copies of a file
        # that can be 150 MB.)
        mraw = replace.get(main) or zin.read(main)
        mdata = mraw.decode("utf-8") if moved else ""                      # a model whose meshes are inline has already had its mesh rewritten
        for o, n in moved:
            pat = re.compile(r'(<object\b[^>]*\bid="%s"[^>]*>.*?)(<component\b[^>]*?objectid="%s"[^>]*?transform=")([^"]*)(")' %
                             (re.escape(o.src_parent), re.escape(o.src_object)), re.S)
            hits = pat.findall(mdata)
            if len(hits) != 1:
                raise ModelEditError(f"Could not find {o.name}'s placement in the file exactly once, so it was not saved.")
            vals = [float(x) for x in hits[0][2].split()]
            for i in range(3):
                vals[9 + i] += n.to_object[9 + i] - o.to_object[9 + i]
            mdata = pat.sub(lambda mm: mm.group(1) + mm.group(2) + " ".join(format(v, ".9g") for v in vals) + mm.group(4), mdata, count=1)
        replace[main] = mdata.encode("utf-8") if moved else mraw
        # ---- the slicer's own copy of those placements and face counts
        ms = "Metadata/model_settings.config"
        recounted = [(o, n) for o, n in new_meshes if n.mesh.n_triangles != o.mesh.n_triangles]
        if ms in names and (moved or recounted):
            cfg = zin.read(ms).decode("utf-8")
            for o, n in moved:
                # <assemble_item object_id=".." volume_id="<part number - 1>" transform="..."/>: the same placement as the component
                ap = re.compile(r'(<assemble_item\b[^>]*volume_id="%d"[^>]*transform=")([^"]*)(")' % (o.index - 1))
                if len(ap.findall(cfg)) == 1:
                    def fix(mm: re.Match, o=o, n=n) -> str:
                        v = [float(x) for x in mm.group(2).split()]
                        for i in range(3):
                            v[9 + i] += n.to_object[9 + i] - o.to_object[9 + i]
                        return mm.group(1) + " ".join(format(x, ".17g") for x in v) + mm.group(3)
                    cfg = ap.sub(fix, cfg, count=1)
            for o, n in recounted:
                cfg = _recount_faces(cfg, o, n, original, edited)
            replace[ms] = cfg.encode("utf-8")
        # ---- the preview pictures
        todo = {nm_: spec for nm_, spec in _PREVIEWS.items() if nm_ in names}
        previews: list[str] = []
        cache: dict[tuple, dict[str, Any]] = {}
        for name, (view, layer) in todo.items():
            w, h, rgb = _png_info(zin.read(name))
            if (view, w, h) not in cache:
                cache[(view, w, h)] = mp.render_layers(edited, view, w, h)
            lay = cache[(view, w, h)]
            replace[name] = mp.encode_png(lay[layer], w, h, None if rgb == 6 else (240, 240, 240))
            previews.append(name)
        with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zout:
            for info in zin.infolist():
                out_info = zipfile.ZipInfo(info.filename, info.date_time)       # a copy: the source's own entry must keep its own compression
                out_info.compress_type = zipfile.ZIP_DEFLATED
                out_info.external_attr = info.external_attr
                zout.writestr(out_info, replace[info.filename] if info.filename in replace else zin.read(info.filename))
    return {"written": str(dst), "previews": sorted(previews)}


def _recount_faces(cfg: str, o: Part, n: Part, original: LoadedModel, edited: LoadedModel) -> str:
    """Update the slicer's recorded face counts for part ``o`` (this part's ``mesh_stat``, and its object's total)."""
    siblings = [p for p in original.parts if p.src_parent == o.src_parent and p.item == o.item]
    k = [p.index for p in siblings].index(o.index)
    ob = re.search(r'<object\b[^>]*\bid="%s"[^>]*>.*?</object>' % re.escape(o.src_parent), cfg, re.S)
    if ob is None:
        return cfg
    block = ob.group(0)
    parts = list(re.finditer(r'<part\b.*?</part>', block, re.S))
    if len(parts) != len(siblings):
        return cfg
    pm = parts[k]
    fixed = re.sub(r'(<mesh_stat face_count=")\d+(")', lambda mm: mm.group(1) + str(n.mesh.n_triangles) + mm.group(2), pm.group(0), count=1)
    block = block[:pm.start()] + fixed + block[pm.end():]
    total = sum(p.mesh.n_triangles for p in edited.parts if p.src_parent == o.src_parent and p.item == o.item)
    block = re.sub(r'(<metadata face_count=")\d+(")', lambda mm: mm.group(1) + str(total) + mm.group(2), block, count=1)
    return cfg[:ob.start()] + block + cfg[ob.end():]


def _png_info(data: bytes) -> tuple[int, int, int]:
    import struct
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ModelEditError("A preview picture inside the 3MF is not a PNG, so it cannot be replaced.")
    w, h, depth, ctype = struct.unpack(">IIBB", data[16:26])
    return w, h, ctype
