"""The second CAD editing verb: cut a blind hole into one part of a multi-part model.

    stretched = scale_part(load_model("gardengnome.3mf"), "Lebkuchenmann v4-SOLID-1", "z", to_size_mm=18, stretch_extruder=2)
    holed = cut_hole(stretched, "Lebkuchenmann v4-SOLID-1", "y", at=(128.0, 9.0), shape="hex", size_mm=7.8, end_mm=133.871)
    save_3mf(holed, "topper.3mf")

WHAT IT DOES. A prism (a regular polygon, extended along ``axis``) is subtracted from ONE part. The prism comes in from the
side the hole starts on (``direction``), runs through whatever surface the part has there, and stops at a flat end. The part's
triangles are cut along the prism's six (hexagon) or ninety-six (round) side planes and its end plane; the pieces inside the
prism are removed; the opening that leaves is closed by walls running from the opening down to the end, and a flat end. No
triangle is moved. Every vertex the part had keeps its place; the only new vertices are where the cut crosses an existing
edge, the corners of the opening, and the end of the hole.

THE CROSS-SECTION. ``shape="hex"``: ``size_mm`` is the distance ACROSS FLATS (a pencil's 7.0 to 7.2 mm). ``shape="round"``:
``size_mm`` is the diameter, drawn as a 96-sided polygon whose corners are ON the circle (out by at most 0.003 mm for a
7 mm hole). ``rotation_deg`` turns it: 0 puts a hexagon's CORNERS on the first of the two sideways axes (so for ``axis="y"``
its flats face up and down, which is how the pencil topper's was made).

WHERE. ``at=(u, v)`` is the centre of the hole in the two sideways axes, in ascending axis order (for ``axis="y"``: x then z),
in ``frame`` (the build plate by default). The hole ends at ``end_mm`` (a coordinate along ``axis``, in ``frame``) OR
``depth_mm`` after the first surface the hole's centre line meets. A hole that ends in the air, or beyond the far side of the
part, is refused.

WHAT IT REFUSES, in plain English, and changes nothing:
  * a part with open edges to begin with (the result could not be trusted to be closed);
  * a centre line that does not meet the part; a cross-section bigger than the part, or a centre off the part;
  * an end that is outside the material (beyond the far side or in an air pocket), checked on four lines through the hole;
  * a hole that would break through the part's surface anywhere but where it starts, or cross a second surface on the way
    (the check is that the opening it leaves is ONE closed loop, and that its pieces follow the polygon's faces in order);
  * a hole that runs into another part of the same build object;
  * a cut through split-painted (hand-painted) colour whose layout cannot be placed with certainty: a triangle painted as a
    two-way split one half of which is split again (44 of the real Pocket Cat's 13,507), or one whose paint text the loaded
    model did not keep, or more than ``MAX_REDRAWN`` split-painted triangles to rebuild. Each says which case it was, and that
    it is a limit of this tool and not a fault in the file;
  * a result that is not watertight, or whose volume did not go down (a last check on the finished mesh, on everything).

WHAT IT DOES NOT DO. Through holes (the hole must end inside the part). A hole whose opening is not one simple loop. Holes
across more than one build object. A part whose mesh is shared with another part.

COLOUR. The walls and the end take the colour (paint state) that covers most of the area of the surface that was cut away,
or ``wall_extruder`` when given. Every other triangle keeps its paint.

SPLIT-PAINTED TRIANGLES (``model_paint.py``). A triangle the designer painted in several colours is a tree of colour regions.
When the hole's walls cross one, it is REDRAWN: replaced by one triangle per colour region (each region's piece keeps its
colour), and those are cut like any others. Redrawing puts points on the triangle's edges, so a neighbour across such an edge
has to meet them: a plain neighbour is cut up to do so, and a split-painted neighbour is redrawn too, which can spread
(``MAX_REDRAWN`` bounds it). Every split-painted triangle not redrawn keeps its paint text byte for byte, and the result's
warnings say how many were redrawn. WHERE a region lies in its triangle was inferred from the real Pocket Cat (see
``model_paint.py`` for how far that is trusted); a layout it cannot place refuses instead of guessing.

THE BUILD ITEM. A model placed with a half turn about z (negative x and y scale, positive z, as the real Pocket Cat is) is
cut; ``direction="+"`` and ``at`` are on the plate as always, so along a turned axis plate "+" enters from the object's high side.
``rotation_deg`` is measured in the object's own frame. A single mirror (an odd number of negative scales) is refused.

THREAT MODEL: honest mistakes (a wrong position, a depth that runs out of the part, a damaged model). Nothing here defends
against a deliberately hostile mesh.
"""
from __future__ import annotations

import dataclasses
import math
from array import array
from dataclasses import dataclass, field
from typing import Any

from . import model_import as mi
from .model_edit import AXES, ModelEditError, _find_part, _inverse3
from .model_import import LoadedModel, MeshData, Part
from .model_paint import SCALE, PaintUnresolved, leaf_area_shares, redrawn_leaves

ROUND_SIDES = 96
EPS = 1e-7            # mm, object frame: a corner this close to a cutting plane is ON it
RING_EPS = 1e-6       # mm: a corner of the opening this close to a side plane is on that face
MAX_REDRAWN = 3000    # most split-painted triangles one hole may rebuild (the cut plus the neighbours it forces to match)


@dataclass
class HoleResult:
    original: LoadedModel                    # the file as loaded (the source of every untouched byte when saved)
    model: LoadedModel                       # the model with the hole cut; the input is untouched
    part_index: int
    axis: str
    shape: str
    size_mm: float                           # across flats (hex) or diameter (round), in the frame it was given
    centre_plate_mm: tuple[float, float]     # where the hole sits, the two sideways axes, on the build plate
    entry_plate_mm: float                    # where the centre line first meets the part, along the axis, on the build plate
    end_plate_mm: float                      # where the hole ends, along the axis, on the build plate
    depth_plate_mm: float                    # end minus entry
    wall_state: int                          # the paint state the walls and end were given (0 = the part's own extruder)
    removed_triangles: int
    added_triangles: int
    volume_removed_plate_mm3: float
    warnings: list[str] = field(default_factory=list)

    def report(self, frame: str = "plate") -> dict[str, Any]:
        return self.model.report(frame)


# ------------------------------------------------------------------------------------------------ geometry helpers
def _lateral(a: int) -> tuple[int, int]:
    b, c = [i for i in range(3) if i != a]
    return b, c


def _polygon(shape: str, size: float, rot_deg: float) -> tuple[int, float, float]:
    """-> (sides, circumradius, start angle in radians), size in object mm."""
    if shape == "hex":
        return 6, size / math.sqrt(3.0), math.radians(rot_deg)
    return ROUND_SIDES, size / 2.0, math.radians(rot_deg)


class _Tris:
    """The mesh's triangles as a read-only sequence of (a, b, c), made on demand. A list of 1.5M tuples of Python ints is ~250 MB,
    which the hub's memory watch counts against a process; the flat array it reads from is 18 MB."""
    def __init__(self, flat: array) -> None:
        self.flat = flat

    def __len__(self) -> int:
        return len(self.flat) // 3

    def __getitem__(self, t: int) -> tuple[int, int, int]:
        f = self.flat
        return (f[3 * t], f[3 * t + 1], f[3 * t + 2])

    def __iter__(self) -> Any:
        it = iter(self.flat)
        return zip(it, it, it)


def _hits(PA: list[float], PB: list[float], PC: list[float], tris: list[tuple[int, int, int]], ub: float, uc: float) -> list[float]:
    """Where the line through (ub, uc) parallel to the axis crosses the mesh: the axis coordinate of each crossing, ascending."""
    out = []
    for (i, j, k) in tris:
        b0, b1, b2 = PB[i], PB[j], PB[k]
        if (ub < b0 and ub < b1 and ub < b2) or (ub > b0 and ub > b1 and ub > b2):
            continue
        c0, c1, c2 = PC[i], PC[j], PC[k]
        if (uc < c0 and uc < c1 and uc < c2) or (uc > c0 and uc > c1 and uc > c2):
            continue
        den = (c1 - c2) * (b0 - b2) + (b2 - b1) * (c0 - c2)
        if abs(den) < 1e-14:
            continue
        l1 = ((c1 - c2) * (ub - b2) + (b2 - b1) * (uc - c2)) / den
        l2 = ((c2 - c0) * (ub - b2) + (b0 - b2) * (uc - c2)) / den
        l3 = 1.0 - l1 - l2
        if l1 < 0 or l2 < 0 or l3 < 0:
            continue
        out.append(l1 * PA[i] + l2 * PA[j] + l3 * PA[k])
    out.sort()
    return out


def _sub(p: tuple, q: tuple) -> tuple[float, float, float]:
    return (p[0] - q[0], p[1] - q[1], p[2] - q[2])


def _cross(p: tuple, q: tuple) -> tuple[float, float, float]:
    return (p[1] * q[2] - p[2] * q[1], p[2] * q[0] - p[0] * q[2], p[0] * q[1] - p[1] * q[0])


def _dot(p: tuple, q: tuple) -> float:
    return p[0] * q[0] + p[1] * q[1] + p[2] * q[2]


def _ear_clip(cycle: list[int], pos: dict[int, tuple[float, float, float]]) -> list[tuple[int, int, int]]:
    """Triangulate a simple polygon (vertex ids in order) in the order given. Straight vertices are fine; a polygon that cannot be
    triangulated raises ``ValueError``."""
    n = len(cycle)
    nx = ny = nz = 0.0
    for i in range(n):                                             # Newell's normal: which way the cycle winds
        p, q = pos[cycle[i]], pos[cycle[(i + 1) % n]]
        nx += (p[1] - q[1]) * (p[2] + q[2]); ny += (p[2] - q[2]) * (p[0] + q[0]); nz += (p[0] - q[0]) * (p[1] + q[1])
    nl = math.sqrt(nx * nx + ny * ny + nz * nz)
    if nl < 1e-18:
        raise ValueError("flat polygon")
    N = (nx / nl, ny / nl, nz / nl)
    helper = (1.0, 0.0, 0.0) if abs(N[0]) < 0.9 else (0.0, 1.0, 0.0)
    e1 = _cross(helper, N); l1 = math.sqrt(_dot(e1, e1)); e1 = (e1[0] / l1, e1[1] / l1, e1[2] / l1)
    e2 = _cross(N, e1)
    xy = {v: (_dot(pos[v], e1), _dot(pos[v], e2)) for v in cycle}
    scale = max(max(abs(xy[v][0]) for v in cycle), max(abs(xy[v][1]) for v in cycle), 1.0)
    tiny = 1e-12 * scale * scale
    ring = list(cycle)
    out: list[tuple[int, int, int]] = []

    def cr(a, b, c):
        return (xy[b][0] - xy[a][0]) * (xy[c][1] - xy[a][1]) - (xy[b][1] - xy[a][1]) * (xy[c][0] - xy[a][0])

    def inside(p, a, b, c):
        d1, d2, d3 = cr(a, b, p), cr(b, c, p), cr(c, a, p)
        return d1 >= -tiny and d2 >= -tiny and d3 >= -tiny

    while len(ring) > 3:
        m = len(ring)
        best = None
        for i in range(m):
            a, b, c = ring[i - 1], ring[i], ring[(i + 1) % m]
            w = cr(a, b, c)
            if w <= tiny:
                continue
            if any(inside(p, a, b, c) for p in ring if p not in (a, b, c) and xy[p] not in (xy[a], xy[b], xy[c])):
                continue
            if best is None or w > best[0]:
                best = (w, i)
                if w > 1e-3 * scale * scale:
                    break
        if best is None:
            raise ValueError("no ear")
        i = best[1]
        out.append((ring[i - 1], ring[i], ring[(i + 1) % m]))
        del ring[i]
    a, b, c = ring
    if cr(a, b, c) <= tiny:
        raise ValueError("flat last triangle")
    out.append((a, b, c))
    return out


def _signed_plate_scales(part: Part) -> tuple[float, float, float]:
    """How the build item stretches the object along x, y, z, WITH sign. A pair of negative signs is a half turn about the
    third axis (the real Pocket Cat is placed that way, at -0.583 x -0.583 x +0.583): a rotation, so objects can be cut. One
    or three negatives is a mirror image, which is refused; so is an item turned by any other angle."""
    m = part.item
    for r in range(3):
        for c in range(3):
            if r != c and abs(m[3 * r + c]) > 1e-9:
                raise ModelEditError("This model sits turned or tilted on the plate, and this edit only works on a model lying straight. "
                                     "Straighten it in your slicer and add it to your Library again.")
    d = (m[0], m[4], m[8])
    if any(abs(x) < 1e-12 for x in d) or (d[0] * d[1] * d[2]) < 0:
        raise ModelEditError("This model is mirrored on the plate, which this edit does not support.")
    return d


# ------------------------------------------------------------------------------------------------ the verb
def cut_hole(source: Any, part: int | str, axis: str, *, at: tuple[float, float], size_mm: float, shape: str = "hex",
             depth_mm: float | None = None, end_mm: float | None = None, direction: str = "+", rotation_deg: float = 0.0,
             wall_extruder: int | None = None, frame: str = "plate") -> HoleResult:
    """Cut a blind hole into one part. ``source`` is a loaded model or the result of ``scale_part`` / ``cut_hole`` (so an
    edit can be made on the geometry an earlier edit left). See the module docstring for every rule and refusal."""
    model: LoadedModel = getattr(source, "model", source)
    original: LoadedModel = getattr(source, "original", source)
    if shape not in ("hex", "round"):
        raise ModelEditError("shape must be 'hex' or 'round'.")
    if (depth_mm is None) == (end_mm is None):
        raise ModelEditError("Give either how deep the hole goes or where it ends, not both and not neither.")
    if direction not in ("+", "-"):
        raise ModelEditError("direction must be '+' or '-'.")
    if frame not in ("plate", "object"):
        raise ModelEditError("frame must be 'plate' or 'object'.")
    if axis.lower() not in AXES:
        raise ModelEditError("The axis must be x, y or z.")
    if not (isinstance(size_mm, (int, float)) and math.isfinite(size_mm) and size_mm > 0):
        raise ModelEditError("The hole's size must be a number above zero.")
    a = AXES[axis.lower()]
    b, c = _lateral(a)
    target = _find_part(model, part)
    if target.role != "normal_part" or not target.printable:
        raise ModelEditError(f"{target.name} is a modifier, support or non-printing part, which this does not cut into.")
    if any(q is not target and q.mesh is target.mesh for q in model.parts):
        raise ModelEditError(f"{target.name} shares its shape with another part, so cutting it would change both.")
    sgn_a, s_b, s_c = (_signed_plate_scales(target)[i] for i in (a, b, c))
    s_a = abs(sgn_a)                       # magnitudes from here on; the signs only decide which way round the plate runs
    s_b, s_c = abs(s_b), abs(s_c)
    if abs(s_b - s_c) > 1e-9:
        raise ModelEditError("This model is scaled differently along the two sideways axes on the plate, so a round or "
                             "hexagonal hole would come out stretched. That is not supported.")
    mesh = target.mesh
    if not mi._topology(mesh)["watertight"]:
        raise ModelEditError(f"{target.name} has gaps or inside-out faces to begin with, so a hole cut into it could not be "
                             "trusted to leave it closed. Repair the part first.")
    dirsign = 1.0 if direction == "+" else -1.0
    if frame == "plate" and sgn_a < 0:     # a half-turned item: plate "+" along this axis is the object's "-"
        dirsign = -dirsign
    m = target.to_object
    lv = array("d", mesh.vertices)
    nv0 = len(lv) // 3
    import numpy as np
    lvn = np.frombuffer(mesh.vertices, dtype=np.float64).reshape(-1, 3)         # the same arithmetic, element for element
    vx, vy, vz = lvn[:, 0], lvn[:, 1], lvn[:, 2]
    ox = (vx * m[0] + vy * m[3] + vz * m[6] + m[9]).tolist()
    oy = (vx * m[1] + vy * m[4] + vz * m[7] + m[10]).tolist()
    oz = (vx * m[2] + vy * m[5] + vz * m[8] + m[11]).tolist()
    del lvn, vx, vy, vz
    obj = (ox, oy, oz)
    tri0 = _Tris(mesh.triangles)

    # ---- what is asked, in the object frame
    it = target.item
    to_obj = (lambda i, v: (v - it[9 + i]) / (it[3 * i + i])) if frame == "plate" else (lambda i, v: v)
    lat_unit = s_b if frame == "plate" else 1.0
    ub, uc = to_obj(b, float(at[0])), to_obj(c, float(at[1]))
    sides, R, ang0 = _polygon(shape, float(size_mm) / lat_unit, rotation_deg)
    corners_lat = [(ub + R * math.cos(ang0 + 2 * math.pi * j / sides), uc + R * math.sin(ang0 + 2 * math.pi * j / sides)) for j in range(sides)]
    lo_b, hi_b = min(obj[b]), max(obj[b])
    lo_c, hi_c = min(obj[c]), max(obj[c])
    ext_b = (min(p[0] for p in corners_lat), max(p[0] for p in corners_lat))
    ext_c = (min(p[1] for p in corners_lat), max(p[1] for p in corners_lat))
    if ext_b[1] - ext_b[0] >= hi_b - lo_b or ext_c[1] - ext_c[0] >= hi_c - lo_c:
        raise ModelEditError(f"That hole is wider than {target.name} itself is in that direction, so it cannot be cut into it.")
    if ext_b[0] < lo_b or ext_b[1] > hi_b or ext_c[0] < lo_c or ext_c[1] > hi_c:
        raise ModelEditError(f"That position is not on {target.name}: the hole would stick out past its edge.")

    jit = 0.00137 * R
    line = _hits(obj[a], obj[b], obj[c], tri0, ub + jit, uc + 0.7 * jit)
    if not line:
        raise ModelEditError(f"The centre line of that hole never meets {target.name}, so there is nothing to cut into.")
    w_line = sorted(dirsign * h for h in line)
    first_w = w_line[0]
    if end_mm is not None:
        end_w = dirsign * to_obj(a, float(end_mm))
    else:
        end_w = first_w + float(depth_mm) / (s_a if frame == "plate" else 1.0)
    if end_w <= first_w + 1e-6:
        raise ModelEditError("The hole would end before it reaches the part, so nothing would be cut.")
    # the end must be inside the material: an odd number of surfaces beyond it, along four lines through the hole
    for (du, dv) in ((0.0, 0.0), (0.45 * R, 0.0), (-0.3 * R, 0.4 * R), (0.1 * R, -0.5 * R)):
        beyond = [h for h in sorted(dirsign * h for h in _hits(obj[a], obj[b], obj[c], tri0, ub + du + jit, uc + dv + 0.7 * jit)) if h > end_w]
        if len(beyond) % 2 == 0:
            raise ModelEditError(f"That hole would end outside the material of {target.name} (beyond its far side, or in an empty gap "
                                 "inside it). Shorten it, or check where it is meant to end.")

    # ---- the prism: side planes (inside is <= 0) and the end plane
    planes: list[tuple[float, float, float, float]] = []
    for j in range(sides):
        phi = ang0 + (j + 0.5) * 2 * math.pi / sides
        n = [0.0, 0.0, 0.0]
        n[b], n[c] = math.cos(phi), math.sin(phi)
        planes.append((n[0], n[1], n[2], n[b] * ub + n[c] * uc + R * math.cos(math.pi / sides)))
    ne = [0.0, 0.0, 0.0]
    ne[a] = dirsign
    planes.append((ne[0], ne[1], ne[2], end_w))
    end_plane = len(planes) - 1

    # ---- another part in the way
    for q in model.parts:
        if q is target or q.src_parent != target.src_parent or q.item != target.item or q.src_depth != target.src_depth:
            continue
        qp = q.world_points("object")
        if (max(p[b] for p in qp) < ext_b[0] or min(p[b] for p in qp) > ext_b[1] or max(p[c] for p in qp) < ext_c[0]
                or min(p[c] for p in qp) > ext_c[1]):
            continue                                              # does not even overlap the hole's footprint
        if _part_in_prism(q, qp, planes):
            raise ModelEditError(f"That hole would run into another part, {q.name}. Move the hole or shorten it.")

    new_mesh, info = _cut(mesh, tri0, obj, lv, nv0, m, planes, end_plane, sides, (ub, uc), R, ang0, a, b, c, dirsign, end_w, wall_extruder, target)
    new_parts = [dataclasses.replace(target, mesh=new_mesh) if p is target else p for p in model.parts]
    new_model = dataclasses.replace(model, parts=new_parts, warnings=list(model.warnings))
    unit_a = it[3 * a + a]
    to_plate = lambda i, v: v * it[3 * i + i] + it[9 + i]
    lat_scale = s_b
    removed_vol = info["removed_volume_object"] * s_a * lat_scale * lat_scale
    return HoleResult(original, new_model, target.index, axis.lower(), shape, float(size_mm), (to_plate(b, ub), to_plate(c, uc)),
                      to_plate(a, dirsign * first_w), to_plate(a, dirsign * end_w), abs(end_w - first_w) * abs(unit_a),
                      info["wall_state"], info["removed"], info["added"], removed_vol, info["warnings"])


def _part_in_prism(q: Part, qp: list[tuple[float, float, float]], planes: list[tuple[float, float, float, float]]) -> bool:
    """Does any triangle of part ``q`` pass through the prism? Each triangle is clipped by every plane in turn."""
    tris = q.mesh.triangles
    for t in range(len(tris) // 3):
        poly = [qp[tris[3 * t]], qp[tris[3 * t + 1]], qp[tris[3 * t + 2]]]
        for (nx, ny, nz, off) in planes:
            nxt = []
            for i in range(len(poly)):
                p, r = poly[i], poly[(i + 1) % len(poly)]
                dp = nx * p[0] + ny * p[1] + nz * p[2] - off
                dr = nx * r[0] + ny * r[1] + nz * r[2] - off
                if dp <= 0:
                    nxt.append(p)
                if (dp < 0 < dr) or (dr < 0 < dp):
                    s = dp / (dp - dr)
                    nxt.append((p[0] + s * (r[0] - p[0]), p[1] + s * (r[1] - p[1]), p[2] + s * (r[2] - p[2])))
            poly = nxt
            if not poly:
                break
        if len(poly) >= 3:
            ar = 0.0
            for i in range(1, len(poly) - 1):
                cx = _cross(_sub(poly[i], poly[0]), _sub(poly[i + 1], poly[0]))
                ar += 0.5 * math.sqrt(_dot(cx, cx))
            if ar > 1e-9:
                return True
    return False


# ------------------------------------------------------------------------------------------------ the cut itself
def _cut(mesh: MeshData, tri0: list[tuple[int, int, int]], obj: tuple[list[float], list[float], list[float]], lv: array, nv0: int,
         m: tuple[float, ...], planes: list[tuple[float, float, float, float]], end_plane: int, sides: int,
         centre: tuple[float, float], R: float, ang0: float, a: int, b: int, c: int, dirsign: float, end_w: float,
         wall_extruder: int | None, target: Part) -> tuple[MeshData, dict[str, Any]]:
    import numpy as np
    ox, oy, oz = (list(v) for v in obj)
    n0 = len(tri0)
    paint0 = mesh.paint
    split0 = mesh.split_paint
    codes0 = mesh.split_code
    org0 = mesh.origin

    # which triangles are near enough to the prism to be cut: those whose box meets the prism's box
    ub, uc = centre
    bl = (ub - R - 1e-6, ub + R + 1e-6)
    cl = (uc - R - 1e-6, uc + R + 1e-6)
    pb, pc, pa = (ox, oy, oz)[b], (ox, oy, oz)[c], (ox, oy, oz)[a]
    # The working list holds the NEAR triangles only (the cutting loop below would otherwise visit every triangle of the mesh
    # once per plane). ``tst`` is a triangle's paint state: 0..254 a single colour, 255 a split-painted triangle still whole.
    # ``tg`` is the triangle it grew from in the INPUT mesh, or -1 for a piece of a split-painted triangle that was redrawn.
    # ``tpar`` is the input triangle a piece came from, to put the output back in the input's order.
    tris: list[tuple[int, int, int]] = []
    tg: list[int] = []
    tst: list[int] = []
    inS: list[bool] = []
    tpar: list[int] = []
    # The far triangles (nearly all of a big mesh) are never made into Python tuples: they stay in ``F``, a numpy view of the
    # input's flat triangle array, and only the few the crack-closing below can change are pulled into the working lists.
    F = np.frombuffer(mesh.triangles, dtype=np.dtype(f"u{mesh.triangles.itemsize}"))[:3 * n0].reshape(-1, 3)

    def extent(P: list[float], sign: float = 1.0) -> tuple[Any, Any]:
        Pa = np.array(P, dtype=np.float64)
        if sign != 1.0:
            Pa = sign * Pa
        x, y, z = Pa[F[:, 0]], Pa[F[:, 1]], Pa[F[:, 2]]
        return np.minimum(np.minimum(x, y), z), np.maximum(np.maximum(x, y), z)
    b_lo, b_hi = extent(pb)
    c_lo, c_hi = extent(pc)
    near_m = ~((b_hi < bl[0]) | (b_lo > bl[1]) | (c_hi < cl[0]) | (c_lo > cl[1]))
    del b_lo, b_hi, c_lo, c_hi
    near_m &= extent(pa, dirsign)[0] <= end_w + 1e-6
    far = ~near_m                                                     # True: untouched by the cutting
    near_idx = np.flatnonzero(near_m).tolist()
    del near_m
    for t, (i, j, k) in zip(near_idx, F[near_idx].tolist()):
        tris.append((i, j, k)); tg.append(t); tst.append(paint0[t]); inS.append(True); tpar.append(t)

    def dist(pl: tuple[float, float, float, float], v: int) -> float:
        return pl[0] * ox[v] + pl[1] * oy[v] + pl[2] * oz[v] - pl[3]

    lvl = lv                                  # local coordinates, grows with ox/oy/oz
    edge_cache: dict[tuple[int, int, int], int] = {}
    # EDGE POINTS. A "root" is an edge of the input mesh, as (low corner, high corner). ``root_pts[root]`` is {vertex: how far
    # along the root, 0..1} for every point put on it, whether by a cutting plane or by redrawing a split-painted triangle, and
    # ``vroot[vertex]`` is the root a point sits on. An edge of a triangle lies ON a root when both its ends do.
    root_pts: dict[tuple[int, int], dict[int, float]] = {}
    vroot: dict[int, tuple[int, int]] = {}
    mid_cache: dict[tuple[int, int, int], int] = {}
    S_EQ = 1e-9

    def root_s(root: tuple[int, int], v: int) -> float | None:
        if v == root[0]:
            return 0.0
        if v == root[1]:
            return 1.0
        return root_pts.get(root, {}).get(v)

    def root_of(u: int, v: int) -> tuple[int, int] | None:
        """The input-mesh edge that the segment u-v lies along, or None if it is not along one."""
        ru, rv = vroot.get(u), vroot.get(v)
        if ru is not None:
            return ru if (rv == ru or v in ru) else None
        if rv is not None:
            return rv if u in rv else None
        if u < nv0 and v < nv0:
            return (u, v) if u < v else (v, u)
        return None

    def point_on_root(root: tuple[int, int], s: float) -> int:
        """The vertex at ``s`` along ``root``; an existing one if there is one within 1e-9 of that place."""
        for q, sq in root_pts.get(root, {}).items():
            if abs(sq - s) < S_EQ:
                return q
        lo, hi = root
        q = len(ox)
        ox.append(ox[lo] + s * (ox[hi] - ox[lo])); oy.append(oy[lo] + s * (oy[hi] - oy[lo])); oz.append(oz[lo] + s * (oz[hi] - oz[lo]))
        for d in range(3):
            lvl.append(lvl[3 * lo + d] + s * (lvl[3 * hi + d] - lvl[3 * lo + d]))
        root_pts.setdefault(root, {})[q] = s
        vroot[q] = root
        return q

    def edge_vertex(u: int, v: int, pi: int) -> int:
        lo, hi = (u, v) if u < v else (v, u)
        key = (lo, hi, pi)
        q = edge_cache.get(key)
        if q is not None:
            return q
        pl = planes[pi]
        dlo, dhi = dist(pl, lo), dist(pl, hi)
        s = dlo / (dlo - dhi)
        root = root_of(lo, hi)
        if root is not None:
            slo, shi = root_s(root, lo), root_s(root, hi)
            q = point_on_root(root, slo + s * (shi - slo))
        else:
            q = len(ox)
            ox.append(ox[lo] + s * (ox[hi] - ox[lo])); oy.append(oy[lo] + s * (oy[hi] - oy[lo])); oz.append(oz[lo] + s * (oz[hi] - oz[lo]))
            for d in range(3):
                lvl.append(lvl[3 * lo + d] + s * (lvl[3 * hi + d] - lvl[3 * lo + d]))
        edge_cache[key] = q
        return q

    # ---- redrawing a split-painted triangle as one triangle per colour region
    redrawn = [0]

    def redraw(tri: tuple[int, int, int], t_in: int) -> list[tuple[tuple[int, int, int], int]]:
        """The leaf triangles of split-painted input triangle ``t_in`` (corners ``tri``), each with its colour, with the points
        they put on the triangle's three edges registered so that the neighbours can be made to meet them."""
        code = codes0.get(t_in)
        if code is None:
            raise ModelEditError("The cut crosses a split-painted triangle whose colour layout this file did not record, so the "
                                 "colour could not be carried across the cut. That is a limit of this tool, not a fault in your file.")
        redrawn[0] += 1
        if redrawn[0] > MAX_REDRAWN:
            raise ModelEditError(f"The painted detail around that hole is too large to redraw safely (more than {MAX_REDRAWN} split-"
                                 "painted triangles would have to be rebuilt to keep the colours in place), so nothing was cut. "
                                 "That is a limit of this tool, not a fault in your file. Move the hole off the painted detail.")
        try:
            leaves = redrawn_leaves(code)
        except PaintUnresolved as e:
            raise ModelEditError(f"The cut crosses a split-painted triangle whose colours cannot be placed with certainty: {e.reason}. "
                                 "The hole was not cut, because a wrong colour is worse than no hole. That is a limit of this tool, "
                                 "not a fault in your file. Move the hole off the painted detail.") from None
        corner = {(SCALE, 0, 0): tri[0], (0, SCALE, 0): tri[1], (0, 0, SCALE): tri[2]}
        local: dict[tuple[int, int, int], int] = {}

        def vid(p: tuple[int, int, int]) -> int:
            q = corner.get(p)
            if q is not None:
                return q
            q = local.get(p)
            if q is not None:
                return q
            nz = [x for x in range(3) if p[x]]
            if len(nz) == 2:                                          # on an edge of the triangle
                x, y = nz
                u, v = tri[x], tri[y]
                lo, hi = (u, v) if u < v else (v, u)
                num = p[y] if v == hi else p[x]                       # weight of the HIGH corner, over SCALE
                ck = (lo, hi, num)
                q = mid_cache.get(ck)
                if q is None:
                    q = point_on_root((lo, hi), num / SCALE)
                    mid_cache[ck] = q
            else:                                                     # inside it
                q = len(ox)
                w = [p[x] / SCALE for x in range(3)]
                ox.append(sum(w[x] * ox[tri[x]] for x in range(3))); oy.append(sum(w[x] * oy[tri[x]] for x in range(3)))
                oz.append(sum(w[x] * oz[tri[x]] for x in range(3)))
                for d in range(3):
                    lvl.append(sum(w[x] * lvl[3 * tri[x] + d] for x in range(3)))
            local[p] = q
            return q
        out = [((vid(p0), vid(p1), vid(p2)), st) for (p0, p1, p2), st in leaves]
        return out

    def crosses(tri: tuple[int, int, int], pi: int) -> bool:
        pl = planes[pi]
        d = [dist(pl, v) for v in tri]
        return any(x > EPS for x in d) and any(x < -EPS for x in d)

    def split_one(tri: tuple[int, int, int], pi: int) -> list[tuple[int, int, int]]:
        pl = planes[pi]
        d = [dist(pl, v) for v in tri]
        sg = [1 if x > EPS else (-1 if x < -EPS else 0) for x in d]
        if 0 in sg:
            z = sg.index(0)
            v0, v1, v2 = tri[z], tri[(z + 1) % 3], tri[(z + 2) % 3]
            q = edge_vertex(v1, v2, pi)
            return [(v0, v1, q), (v0, q, v2)]
        lone = [i for i in range(3) if sg.count(sg[i]) == 1][0]
        ap, bb, cc = tri[lone], tri[(lone + 1) % 3], tri[(lone + 2) % 3]
        q1 = edge_vertex(ap, bb, pi)
        q2 = edge_vertex(cc, ap, pi)
        return [(ap, q1, q2), (q1, bb, cc), (q1, cc, q2)]

    for pi, pl in enumerate(planes):
        nt, ng, nst, ns, npar = [], [], [], [], []
        for idx in range(len(tris)):
            tri = tris[idx]
            if not crosses(tri, pi):
                nt.append(tri); ng.append(tg[idx]); nst.append(tst[idx]); ns.append(True); npar.append(tpar[idx])
                continue
            if tst[idx] == 255:                                       # a split-painted triangle: cut its colour regions instead
                for leaf, st in redraw(tri, tg[idx]):
                    for nt_ in (split_one(leaf, pi) if crosses(leaf, pi) else [leaf]):
                        nt.append(nt_); ng.append(-1); nst.append(st); ns.append(True); npar.append(tpar[idx])
                continue
            for nt_ in split_one(tri, pi):
                nt.append(nt_); ng.append(tg[idx]); nst.append(tst[idx]); ns.append(True); npar.append(tpar[idx])
        tris, tg, tst, inS, tpar = nt, ng, nst, ns, npar

    # ---- the far triangles stay in ``F`` (``far`` marks those still there); the working lists are in input order (``tpar``) and
    # a far triangle joins them, in its place, only when the crack-closing below has something to do to it.
    # ---- close the cracks the cutting and the redrawing left. A triangle with an edge that has points on it which the
    # triangle does not have is fanned from those points to its opposite corner (a piece of one colour keeps its colour). A
    # split-painted triangle still whole cannot be fanned without losing where its colours are, so it is redrawn first, which
    # puts points on ITS edges, which is why this repeats until nothing is redrawn.
    while True:
        hot: set[int] = set()
        for root, pts in root_pts.items():
            if pts:
                hot.add(root[0]); hot.add(root[1]); hot.update(pts)
        redrew = False
        # only a triangle with two corners that have points on their edges can change; bring the far ones among them in
        hot_m = np.zeros(len(ox), dtype=bool)
        if hot:
            hot_m[np.fromiter(hot, dtype=np.int64, count=len(hot))] = True
        cand = np.flatnonzero(far & (hot_m[F].sum(axis=1) >= 2))
        del hot_m
        if len(cand):
            far[cand] = False
            ct = cand.tolist()
            tris += [(i, j, k) for i, j, k in F[cand].tolist()]
            tg += ct
            tst += [paint0[t] for t in ct]
            inS += [False] * len(ct)
            tpar += ct
            order = sorted(range(len(tpar)), key=tpar.__getitem__)       # stable: a triangle's pieces stay in their order
            tris, tg, tst, inS, tpar = ([x[o] for o in order] for x in (tris, tg, tst, inS, tpar))
        out_t: list[tuple[int, int, int]] = []
        out_g: list[int] = []
        out_s: list[int] = []
        out_i: list[bool] = []
        out_p: list[int] = []
        for idx, tri in enumerate(tris):
            pieces = [tri]
            if sum(1 for v in tri if v in hot) >= 2:
                for e in range(3):
                    u, v = tri[e], tri[(e + 1) % 3]
                    root = root_of(u, v)
                    pts = root_pts.get(root) if root is not None else None
                    if not pts:
                        continue
                    su, sv = root_s(root, u), root_s(root, v)
                    if su is None or sv is None:
                        continue
                    lo_s, hi_s = (su, sv) if su < sv else (sv, su)
                    between = sorted((sq, q) for q, sq in pts.items() if lo_s + S_EQ < sq < hi_s - S_EQ)
                    if not between:
                        continue
                    if tst[idx] == 255:
                        pieces = None
                        break
                    chain = [q for _, q in between]
                    if su > sv:
                        chain.reverse()
                    chain = [u] + chain + [v]
                    for pj, pt in enumerate(pieces):
                        for r in range(3):
                            if pt[r] == u and pt[(r + 1) % 3] == v:
                                wv = pt[(r + 2) % 3]
                                pieces[pj:pj + 1] = [(chain[i], chain[i + 1], wv) for i in range(len(chain) - 1)]
                                break
                        else:
                            continue
                        break
            if pieces is None:
                redrew = True
                for leaf, st in redraw(tri, tg[idx]):
                    out_t.append(leaf); out_g.append(-1); out_s.append(st); out_i.append(inS[idx]); out_p.append(tpar[idx])
                continue
            for pc in pieces:
                out_t.append(pc); out_g.append(tg[idx]); out_s.append(tst[idx]); out_i.append(inS[idx]); out_p.append(tpar[idx])
        tris, tg, tst, inS, tpar = out_t, out_g, out_s, out_i, out_p
        if not redrew:
            break

    # ---- throw away what is inside the prism
    ends = planes[end_plane]
    removed_area_by_state: dict[int, float] = {}
    removed_vol6 = 0.0
    kept: list[int] = []
    removed_n = 0
    for idx, tri in enumerate(tris):
        if inS[idx]:
            i, j, k = tri
            cx = (ox[i] + ox[j] + ox[k]) / 3.0; cy = (oy[i] + oy[j] + oy[k]) / 3.0; cz = (oz[i] + oz[j] + oz[k]) / 3.0
            if all(pl[0] * cx + pl[1] * cy + pl[2] * cz - pl[3] < -EPS for pl in planes):
                removed_n += 1
                u = (ox[j] - ox[i], oy[j] - oy[i], oz[j] - oz[i]); v = (ox[k] - ox[i], oy[k] - oy[i], oz[k] - oz[i])
                nrm = _cross(u, v)
                ar = 0.5 * math.sqrt(_dot(nrm, nrm))
                st = tst[idx]
                if st == 255:                                         # whole, inside the hole: shared out by the leaves' real areas
                    try:
                        shares = leaf_area_shares(codes0[tg[idx]])
                    except (KeyError, PaintUnresolved):               # only the wall's colour is at stake; fall back to equal shares
                        shares = [(lf, 1.0 / len(split0[tg[idx]])) for lf in split0[tg[idx]]]
                    for lf, sh in shares:
                        removed_area_by_state[lf] = removed_area_by_state.get(lf, 0.0) + ar * sh
                else:
                    removed_area_by_state[st] = removed_area_by_state.get(st, 0.0) + ar
                continue
        kept.append(idx)
    if removed_n == 0:
        raise ModelEditError("The hole does not cut away any of the part's surface, so there is nothing to open. Check its position.")

    # ---- the opening: open edges of what is left
    # What is left, in input order: the far triangles still in ``F`` and the kept working ones, merged by the input triangle each
    # came from (``ft``/``wt`` never share a value; the sort is stable, so a triangle's pieces keep their order).
    ft = np.flatnonzero(far)
    wt = np.array([tpar[i] for i in kept], dtype=np.int64)
    perm = np.argsort(np.concatenate((ft, wt)), kind="stable")
    T = np.concatenate((F[ft].astype(np.int64), np.array([tris[i] for i in kept], dtype=np.int64).reshape(-1, 3)))[perm]
    # Directed edges of every kept triangle, as numbers, in the order the triangles list them: (i,j) (j,k) (k,i).
    NV = len(ox)
    eu = T.reshape(-1)
    ev = T[:, [1, 2, 0]].reshape(-1)
    ek = eu * NV + ev
    sk = np.sort(ek)
    if len(sk) > 1 and bool((sk[1:] == sk[:-1]).any()):
        raise ModelEditError("The cut left an edge shared by more than two faces, so it was not made. Try a slightly different position or size.")
    rk = ev * NV + eu
    at = np.minimum(np.searchsorted(sk, rk), len(sk) - 1)
    open_i = np.flatnonzero(sk[at] != rk)                           # edges whose reverse is not there: the edge of the opening
    nxt: dict[int, list[int]] = {}
    prv: dict[int, list[int]] = {}
    for i, j in zip(eu[open_i].tolist(), ev[open_i].tolist()):
        nxt.setdefault(i, []).append(j)
        prv.setdefault(j, []).append(i)
    del eu, ev, ek, sk, rk, at, open_i
    if not nxt:
        raise ModelEditError("The hole does not open the part's surface, so there is nothing to cut. Check its position.")
    if any(len(v) != 1 for v in nxt.values()) or any(len(v) != 1 for v in prv.values()) or set(nxt) != set(prv):
        raise ModelEditError("The hole would cut the part's surface in a way that does not leave one clean opening (it crosses an edge "
                             "or a thin feature). Move it or change its size.")
    loops = []
    seen: set[int] = set()
    for s0 in nxt:
        if s0 in seen:
            continue
        loop = [s0]
        seen.add(s0)
        cur = nxt[s0][0]
        while cur != s0:
            loop.append(cur); seen.add(cur)
            cur = nxt[cur][0]
        loops.append(loop)
    if len(loops) != 1:
        raise ModelEditError(f"The hole would break through the part's surface in {len(loops)} places, not one. It may run out of the part, "
                             "or cross another surface on the way. Shorten it or move it.")
    ring = loops[0]
    side_planes = planes[:sides]

    def on_planes(v: int) -> set[int]:
        return {pi for pi, pl in enumerate(side_planes) if abs(dist(pl, v)) <= RING_EPS}
    onp = {v: on_planes(v) for v in ring}
    if any(not s for s in onp.values()):
        raise ModelEditError("The opening the hole leaves is not where the hole is (the cut and the surface disagree). It was not made.")
    corner_of: dict[int, int] = {}
    for v in ring:
        s = onp[v]
        if len(s) >= 2:
            pair = sorted(s)
            if len(pair) != 2 or not ((pair[1] - pair[0]) % sides in (1, sides - 1)):
                raise ModelEditError("The opening the hole leaves touches the hole's corner lines in a way this cannot close cleanly.")
            lo_, hi_ = pair
            corner_of[v] = hi_ if (hi_ - lo_) == 1 else lo_      # corner j sits between side plane j-1 and side plane j
            if (hi_ - lo_) == sides - 1:
                corner_of[v] = 0
    # rotate so the ring starts on a corner
    k0 = next(i for i, v in enumerate(ring) if v in corner_of)
    ring = ring[k0:] + ring[:k0]
    runs: list[list[int]] = []
    cur = [ring[0]]
    for v in ring[1:] + [ring[0]]:
        cur.append(v)
        if v in corner_of:
            runs.append(cur)
            cur = [v]
    # ---- the end of the hole and its walls
    def new_vertex(px: float, py: float, pz: float) -> int:
        q = len(ox)
        ox.append(px); oy.append(py); oz.append(pz)
        inv = _inverse3(m)
        x, y, z = px - m[9], py - m[10], pz - m[11]
        for d in range(3):
            lvl.append(x * inv[d] + y * inv[3 + d] + z * inv[6 + d])
        return q
    E: dict[int, int] = {}
    for j in range(sides):
        pt = [0.0, 0.0, 0.0]
        pt[b] = ub + R * math.cos(ang0 + 2 * math.pi * j / sides)
        pt[c] = uc + R * math.sin(ang0 + 2 * math.pi * j / sides)
        pt[a] = dirsign * end_w
        E[j] = new_vertex(*pt)
    pc_ = [0.0, 0.0, 0.0]
    pc_[b], pc_[c], pc_[a] = ub, uc, dirsign * end_w
    C = new_vertex(*pc_)
    pos = lambda v: (ox[v], oy[v], oz[v])
    new_tris: list[tuple[int, int, int]] = []
    for run in runs:
        X, Y = run[0], run[-1]
        faces = None
        for v0, v1 in zip(run, run[1:]):
            common = onp[v0] & onp[v1]
            if len(common) != 1:
                raise ModelEditError("The opening the hole leaves runs along a corner line of the hole, which this cannot close cleanly.")
            f = next(iter(common))
            if faces is None:
                faces = f
            elif faces != f:
                raise ModelEditError("The opening the hole leaves wanders between the hole's faces, so it was not closed.")
        jX, jY = corner_of[X], corner_of[Y]
        if {jX, jY} != {faces, (faces + 1) % sides}:
            raise ModelEditError("The opening the hole leaves does not follow the hole's faces in order, so it was not closed.")
        cycle = list(reversed(run)) + [E[jX], E[jY]]
        poly = cycle
        try:
            new_tris += _ear_clip(poly, {v: pos(v) for v in poly})
        except ValueError:
            raise ModelEditError("A wall of the hole could not be drawn from the opening it leaves. The hole was not cut; try another "
                                 "position or size.") from None
    order = [corner_of[run[0]] for run in runs]
    cap = [E[j] for j in reversed(order)]
    for i in range(len(cap)):
        new_tris.append((C, cap[i], cap[(i + 1) % len(cap)]))

    # ---- colour of the walls
    if wall_extruder is not None:
        wall_state = int(wall_extruder)
    else:
        wall_state = max(sorted(removed_area_by_state), key=lambda s_: removed_area_by_state[s_])
    # ---- assemble, drop vertices nothing uses, and write the paint and provenance down
    # (``T``, ``ft``, ``perm`` are the kept triangles in input order, from the opening above; the arithmetic is on arrays, not on
    # a Python object per triangle.)
    paint_k = np.concatenate((np.frombuffer(paint0, dtype=np.uint8)[ft], np.array([tst[i] for i in kept], dtype=np.uint8)))[perm]
    out_paint = array("B")
    out_paint.frombytes(paint_k.tobytes())
    out_paint.extend([wall_state] * len(new_tris))
    org_far = np.frombuffer(org0, dtype=np.dtype(f"i{org0.itemsize}"))[ft] if org0 is not None else ft
    org_work = [(-1 if tg[i] < 0 else (org0[tg[i]] if org0 is not None else tg[i])) for i in kept]
    out_org = array("i")
    out_org.frombytes(np.concatenate((org_far, np.array(org_work, dtype=np.int64)))[perm].astype(np.dtype(f"i{out_org.itemsize}")).tobytes())
    out_org.extend([-1] * len(new_tris))
    tg_k = np.concatenate((ft, np.array([tg[i] for i in kept], dtype=np.int64)))[perm]
    out_split: dict[int, tuple[int, ...]] = {}
    out_code: dict[int, str] = {}
    for new_i in np.flatnonzero(paint_k == 255).tolist():
        g = int(tg_k[new_i])
        out_split[new_i] = split0[g]
        if g in codes0:
            out_code[new_i] = codes0[g]
    all_t = np.concatenate((T, np.array(new_tris, dtype=np.int64).reshape(-1, 3))).reshape(-1)
    del T
    used, inv = np.unique(all_t, return_inverse=True)
    del all_t
    new_v = array("d")
    new_v.frombytes(np.frombuffer(lvl, dtype=np.float64).reshape(-1, 3)[used].tobytes())
    flat = array("I")
    flat.frombytes(inv.reshape(-1).astype(np.dtype(f"u{flat.itemsize}")).tobytes())
    new_mesh = MeshData(new_v, flat, out_paint, out_split, None, out_org, out_code)
    topo = mi._topology(new_mesh)
    if not topo["watertight"]:
        raise ModelEditError("The hole was cut, but it left gaps in the part's surface, so the result was thrown away. "
                             "Try another position or size.")
    removed_vol = _volume(mesh, m) - _volume(new_mesh, m)
    if removed_vol <= 0:
        raise ModelEditError("The hole was cut, but the part did not lose any material, so the result was thrown away.")
    warnings = []
    if redrawn[0]:
        warnings.append(f"{redrawn[0]} split-painted triangle(s) were redrawn as one triangle per colour region so the hole could be cut "
                        "through them; every other triangle kept its colour exactly. Where each colour lies inside a redrawn triangle was worked out "
                        "from one real painted file, not read from a published specification, so it is well supported but not guaranteed.")
    return new_mesh, {"wall_state": wall_state, "removed": removed_n, "added": len(new_tris), "removed_volume_object": removed_vol,
                      "warnings": warnings, "redrawn": redrawn[0]}




def _volume(mesh: MeshData, m: tuple[float, ...]) -> float:
    """Signed volume in the object frame (positive for an outward-facing closed mesh)."""
    vs = mesh.vertices
    tr = mesh.triangles
    tot = 0.0
    for t in range(len(tr) // 3):
        pts = []
        for k in range(3):
            i = tr[3 * t + k]
            x, y, z = vs[3 * i], vs[3 * i + 1], vs[3 * i + 2]
            pts.append((x * m[0] + y * m[3] + z * m[6] + m[9], x * m[1] + y * m[4] + z * m[7] + m[10], x * m[2] + y * m[5] + z * m[8] + m[11]))
        tot += _dot(pts[0], _cross(pts[1], pts[2]))
    return tot / 6.0 * (1.0 if mi._det(m) >= 0 else -1.0)
