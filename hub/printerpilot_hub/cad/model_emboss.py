"""Raised or engraved lettering (or a picture) ON A MESH, placed on its surface at a point, and the "emboss" model verb.

Two callers share the one engine below:
  * ``emboss_model`` -- the ``emboss`` step of ``POST /v1/cad/model/edit``: lettering where the customer TAPPED a Library model
    (a point on its surface and that surface's outward direction, plate millimetres, from the phone's model view). The result
    is a NEW Library model with every part and colour kept; the original file is never written.
  * ``builder.py`` -- an ``emboss_text`` / ``emboss_image`` step in a design that STARTS FROM A MESH (the ``mesh`` step), placed on
    a named side of the model.

WHY ON THE TRIANGLES. The CAD kernel cannot take a customer's mesh as a solid in useful time (``mesh_child.py``: 43 s to sew
78,000 triangles and no finished boolean in five minutes). The lettering itself is drawn by the kernel (its font outlines),
flattened to a 2D outline, stood up into a solid, and joined to or cut from the mesh by ``manifold3d``, which does it in well
under a second on the customer's real files.

HOW IT IS PLACED. The lettering lies in the plane through the point, square to the direction, reading left to right as seen
from outside (on a level face the letters run along the plate's X). Every point of the lettering's outline is checked by
looking straight down onto the model: the surface under it must be there (``BACKED_FRACTION`` of it, so lettering hanging off
an edge is refused) and within ``RELIEF_MM`` of the plane (a sharply curved surface is refused, not lettered badly). Raised
lettering has a flat top ``depth`` above the plane and reaches down into the model so it joins it everywhere; engraved
lettering is cut ``depth`` below the plane. Under either, at least ``SUPPORT_MM`` of solid model must remain behind it, or it
is refused (lettering that would break through a thin wall).

COLOURS (the model verb). Every triangle the lettering does not touch keeps its colour and its paint text byte for byte. A
triangle the lettering cuts across keeps its colour; a triangle painted in several colours that is cut takes the colour that
covers most of it (and the result says how many did). The lettering's own faces take the colour of the surface it was put on,
or the filament the customer chose (``extruder``).

THREAT MODEL: honest mistakes (a point off the model, lettering too big for the face, a surface too curved). Not a defence
against a hostile file. The verb runs inside the same sandbox as the other model verbs.

Imports of numpy, manifold3d and build123d are inside the functions, so ``import model_emboss`` costs nothing.
"""
from __future__ import annotations

import dataclasses
import math
import os
from array import array
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import model_import as mi
from .model_edit import ModelEditError

SUPPORT_MM = 0.6                 # solid model that must remain behind lettering
RELIEF_MM = 3.0                  # how far the surface under the lettering may rise or fall from the chosen point
BACKED_FRACTION = 0.985          # how much of the lettering must be over the model
MIN_STAND = 0.5                  # raised: everywhere at least this share of ``depth`` stands out; engraved: cut at least this deep
MAX_SAMPLES = 1500               # points of the outline checked against the surface
MIN_CHANGE_MM3 = 0.05            # less than this, nothing happened
# The most triangles the model verb will put lettering on. Measured: ~0.87 GB peak for a 15,000-triangle sign (most of it the
# kernel and the preview pictures) and ~1.5 GB extrapolated at 1,000,000; 700,000 keeps the child well under the box's 2 GB
# per-process ceiling, because the sandbox's own 1.8 GB cap is a polled watch, not a hard limit.
MAX_TRIANGLES = 700_000
MAX_TEXT = 60
SIZE_RANGE = (3.0, 100.0)        # letter height, mm (the same as a design's lettering)
DEPTH_RANGE = (0.2, 10.0)
FONT_CANDIDATES = (
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/Library/Fonts/Arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "C:/Windows/Fonts/arial.ttf",
)


class EmbossRefused(Exception):
    """Lettering could not be placed. ``reason`` is one plain sentence (without who asked: the caller adds that)."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def find_font() -> Path:
    env = os.environ.get("PRINTERPILOT_CAD_FONT")
    for c in ([env] if env else []) + list(FONT_CANDIDATES):
        if c and Path(c).is_file():
            return Path(c)
    raise EmbossRefused("there is no font on this computer that I can use for lettering")


# ------------------------------------------------------------------------------------------------ meshes <-> manifold
def manifold_of(verts: Any, tris: Any, face_offset: int = 0) -> Any:
    """A solid from triangles (float64 positions), each triangle tagged ``face_offset + its index`` so a result can say which
    input triangle every output triangle came from. Raises EmbossRefused when the triangles do not close up."""
    import numpy as np
    import manifold3d as m3d
    v = np.array(verts, dtype=np.float64, order="C", copy=True).reshape(-1, 3)     # a writable copy: the binding refuses read-only arrays
    t = np.array(tris, dtype=np.uint64, order="C", copy=True).reshape(-1, 3)
    fid = np.ascontiguousarray(np.arange(len(t), dtype=np.uint64) + np.uint64(face_offset))
    M = m3d.Manifold(m3d.Mesh64(vert_properties=v, tri_verts=t, face_id=fid))
    if M.status() != m3d.Error.NoError or M.is_empty():
        raise EmbossRefused("the model has gaps or pinched places in its surface, so its inside cannot be told from its outside")
    return M


def arrays_of(M: Any) -> tuple[Any, Any, Any]:
    """-> (vertices (N,3) float64, triangles (T,3) int64, face id per triangle)."""
    import numpy as np
    mm = M.to_mesh64()
    v = np.asarray(mm.vert_properties, dtype=np.float64)[:, :3]
    t = np.asarray(mm.tri_verts, dtype=np.int64).reshape(-1, 3)
    f = np.asarray(mm.face_id, dtype=np.int64) if mm.face_id is not None and len(mm.face_id) == len(t) else np.full(len(t), -1)
    return v, t, f


def retag(M: Any, offset: int) -> Any:
    """The same solid with its triangles tagged from ``offset`` (a tool, so it cannot be mistaken for the model's own faces)."""
    v, t, _ = arrays_of(M)
    return manifold_of(v, t, offset)


# ------------------------------------------------------------------------------------------------ outlines
def sketch_section(sketch: Any) -> Any:
    """A build123d sketch (lettering, a picture) on the XY plane -> a manifold CrossSection of the same area. The sketch is cut
    into triangles by the kernel and their union taken, which keeps the holes in letters like o and e without having to
    follow the outline's edges in order."""
    import numpy as np
    import manifold3d as m3d
    contours = []
    for f in sketch.faces():
        verts, tris = f.tessellate(0.01, 0.1)
        p = np.array([(q.X, q.Y) for q in verts], dtype=np.float64)
        for a, b, c in tris:
            tri = p[[a, b, c]]
            area = (tri[1, 0] - tri[0, 0]) * (tri[2, 1] - tri[0, 1]) - (tri[1, 1] - tri[0, 1]) * (tri[2, 0] - tri[0, 0])
            if abs(area) < 1e-10:
                continue
            contours.append(tri if area > 0 else tri[::-1])
    if not contours:
        raise EmbossRefused("none of it could be drawn")
    cs = m3d.CrossSection(contours, m3d.FillRule.Positive)
    if cs.is_empty() or cs.area() <= 0:
        raise EmbossRefused("none of it could be drawn")
    return cs


def text_section(text: str, size: float) -> Any:
    import build123d as bd
    with bd.BuildSketch() as sk:
        bd.Text(text, size, font_path=str(find_font()), align=(bd.Align.CENTER, bd.Align.CENTER))
    if sk.sketch.area <= 0:
        raise EmbossRefused("none of those characters could be drawn in the available font")
    return sketch_section(sk.sketch)


# ------------------------------------------------------------------------------------------------ the frame on the surface
def frame(normal: tuple[float, float, float], level_x: bool | None = None) -> tuple[tuple[float, ...], tuple[float, ...], tuple[float, ...]]:
    """(x, y, n): n the outward direction, x "to the right" as seen from outside, y "up" on the face. A face that looks up or
    down has its x along the plate's X; any other face has a level x, so lettering on a wall is never tilted."""
    n = _unit(normal)
    flat = abs(n[2]) > 0.95 if level_x is None else level_x
    if flat:
        x = _unit((1.0 - n[0] * n[0], -n[0] * n[1], -n[0] * n[2]))       # X with its part along n taken out
    else:
        x = _unit((-n[1], n[0], 0.0))
    y = (n[1] * x[2] - n[2] * x[1], n[2] * x[0] - n[0] * x[2], n[0] * x[1] - n[1] * x[0])
    return x, y, n


def _unit(v: tuple[float, ...]) -> tuple[float, float, float]:
    ln = math.sqrt(sum(c * c for c in v))
    if ln < 1e-12:
        raise EmbossRefused("the direction of the surface is zero length, so it does not say which way the face looks")
    return (v[0] / ln, v[1] / ln, v[2] / ln)


def _placed(M_local: Any, P: tuple[float, ...], x: tuple[float, ...], y: tuple[float, ...], n: tuple[float, ...]) -> Any:
    return M_local.transform([[x[0], y[0], n[0], P[0]], [x[1], y[1], n[1], P[1]], [x[2], y[2], n[2], P[2]]])


def _slab(cs: Any, z0: float, z1: float) -> Any:
    import manifold3d as m3d
    return m3d.Manifold.extrude(cs, z1 - z0).translate([0.0, 0.0, z0])


def _samples(cs: Any) -> list[tuple[float, float]]:
    """Up to MAX_SAMPLES points spread evenly over the outline's area, plus every corner of it (the edges are where lettering
    falls off a face)."""
    import numpy as np
    import manifold3d as m3d
    polys = [np.asarray(p, dtype=np.float64) for p in cs.to_polygons()]
    tri = np.asarray(m3d.triangulate(polys), dtype=np.int64).reshape(-1, 3)
    pts = np.concatenate(polys) if polys else np.zeros((0, 2))
    a, b, c = pts[tri[:, 0]], pts[tri[:, 1]], pts[tri[:, 2]]
    lo, hi = pts.min(axis=0), pts.max(axis=0)
    step = math.sqrt(max(cs.area(), 1e-6) / (MAX_SAMPLES * 0.7))
    gx, gy = np.meshgrid(np.arange(lo[0] + step / 2, hi[0], step), np.arange(lo[1] + step / 2, hi[1], step))
    g = np.stack([gx.ravel(), gy.ravel()], axis=1)
    inside = np.zeros(len(g), dtype=bool)
    for s in range(0, len(tri), 512):
        A, B, C = a[s:s + 512], b[s:s + 512], c[s:s + 512]
        d = (B[:, 1] - C[:, 1]) * (A[:, 0] - C[:, 0]) + (C[:, 0] - B[:, 0]) * (A[:, 1] - C[:, 1])
        ok = np.abs(d) > 1e-14
        A, B, C, d = A[ok], B[ok], C[ok], d[ok]
        l1 = ((B[None, :, 1] - C[None, :, 1]) * (g[:, None, 0] - C[None, :, 0]) + (C[None, :, 0] - B[None, :, 0]) * (g[:, None, 1] - C[None, :, 1])) / d
        l2 = ((C[None, :, 1] - A[None, :, 1]) * (g[:, None, 0] - C[None, :, 0]) + (A[None, :, 0] - C[None, :, 0]) * (g[:, None, 1] - C[None, :, 1])) / d
        inside |= ((l1 >= 0) & (l2 >= 0) & (l1 + l2 <= 1)).any(axis=1)
    inner = g[inside]
    # the outline's own corners, nudged a hair inwards towards the middle of their triangle so a corner on a face edge counts
    cen = (a + b + c) / 3
    corners = np.concatenate([a + (cen - a) * 0.02, b + (cen - b) * 0.02, c + (cen - c) * 0.02])
    if len(corners) > MAX_SAMPLES // 2:
        corners = corners[np.linspace(0, len(corners) - 1, MAX_SAMPLES // 2).astype(int)]
    return [tuple(p) for p in np.concatenate([inner, corners])]


@dataclass
class Placed:
    solid: Any                       # the model with the lettering
    added_mm3: float                 # positive when raised, negative when engraved
    surface_low_mm: float            # lowest and highest point of the surface under it, measured from the chosen point
    surface_high_mm: float
    coverage: float


def surface_point(M: Any, through: tuple[float, float, float], direction: tuple[float, float, float], reach: float) -> tuple[Any, Any] | None:
    """Where a line coming IN along ``-direction`` through ``through`` first meets the model, from ``reach`` mm outside it.
    -> (point, the surface's outward direction there) or None."""
    n = _unit(direction)
    start = [through[k] + n[k] * reach for k in range(3)]
    end = [through[k] - n[k] * reach for k in range(3)]
    for h in M.ray_cast(start, end):
        hn = tuple(h.normal)
        if hn[0] * n[0] + hn[1] * n[1] + hn[2] * n[2] > 0:           # a face looking back at the line: the way in
            return tuple(h.position), hn
    return None


def place(M: Any, cs: Any, P: tuple[float, float, float], normal: tuple[float, float, float], depth: float, mode: str,
          level_x: bool | None = None, turn_deg: float = 0.0, tool_tag: int | None = None) -> Placed:
    """Raise (``mode="raised"``) or engrave the outline ``cs`` on ``M`` at the point ``P``, facing ``normal``. Raises
    EmbossRefused, in words, when it would hang off the model, sit on too curved a surface, or break through it."""
    if mode not in ("raised", "engraved"):
        raise EmbossRefused("it must be raised or engraved")
    x, y, n = frame(normal, level_x)
    if turn_deg:
        cs = cs.rotate(turn_deg)
    reach = RELIEF_MM + depth + 1.0
    heights: list[float] = []
    missing = 0
    samples = _samples(cs)
    for (u, v) in samples:
        q = [P[k] + u * x[k] + v * y[k] for k in range(3)]
        start = [q[k] + n[k] * reach for k in range(3)]
        end = [q[k] - n[k] * (RELIEF_MM + 1.0) for k in range(3)]
        hit = next((h for h in M.ray_cast(start, end) if h.normal[0] * n[0] + h.normal[1] * n[1] + h.normal[2] * n[2] > 0), None)
        if hit is None:
            missing += 1
            continue
        hgt = reach - hit.distance * (reach + RELIEF_MM + 1.0)
        if abs(hgt) > RELIEF_MM:
            missing += 1
            continue
        heights.append(hgt)
    coverage = len(heights) / max(1, len(samples))
    if coverage < BACKED_FRACTION:
        raise EmbossRefused(f"only {round(100 * coverage)}% of it would sit on the model; the rest would hang off an edge, over a "
                            "gap, or where the surface drops away. Make it smaller or move it")
    lo, hi = min(heights), max(heights)
    if mode == "raised":
        if depth - hi < MIN_STAND * depth:
            raise EmbossRefused(f"the surface there rises by {hi:.1f} mm under it, so parts of it would hardly stand out. Put it on a "
                                "flatter place, make it smaller, or make it stand out further")
        tool = _slab(cs, lo - SUPPORT_MM, depth)
        probe = _slab(cs, lo - SUPPORT_MM, lo)
    else:
        if depth + lo < MIN_STAND * depth:
            raise EmbossRefused(f"the surface there falls away by {-lo:.1f} mm under it, so parts of it would hardly be cut in. Put "
                                "it on a flatter place or make it smaller")
        tool = _slab(cs, -depth, hi + 1.0)
        probe = _slab(cs, -depth - SUPPORT_MM, -depth)
    tool, probe = _placed(tool, P, x, y, n), _placed(probe, P, x, y, n)
    pv = probe.volume()
    backed = (M ^ probe).volume() if pv > 0 else 0.0
    if pv <= 0 or backed < BACKED_FRACTION * pv:
        what = ("engraving it that deep would cut through the model" if mode == "engraved"
                else "the model is too thin behind it to hold it")
        raise EmbossRefused(f"{what}: only {round(100 * backed / pv) if pv > 0 else 0}% of the {SUPPORT_MM:g} mm behind it is solid. "
                            "Make it shallower, or put it on a thicker place")
    if tool_tag is not None:
        tool = retag(tool, tool_tag)
    before_v, before_n = M.volume(), len(M.decompose())
    out = (M + tool) if mode == "raised" else (M - tool)
    change = out.volume() - before_v
    if abs(change) < MIN_CHANGE_MM3:
        raise EmbossRefused("it would not change the model at all, so it was not added")
    if len(out.decompose()) != before_n:
        raise EmbossRefused("it would leave a loose piece (a letter that does not join, or a piece cut off). Move it or make it "
                            "smaller")
    return Placed(out, change, lo, hi, coverage)


# ------------------------------------------------------------------------------------------------ the model verb
@dataclass
class EmbossResult:
    original: mi.LoadedModel
    model: mi.LoadedModel
    part_index: int
    text: str
    mode: str
    size_mm: float
    depth_mm: float
    point_plate_mm: tuple[float, float, float]
    normal_plate: tuple[float, float, float]
    colour_state: int
    added_mm3: float
    warnings: list[str] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        return {"op": "emboss", "part": self.part_index, "text": self.text, "mode": self.mode, "size_mm": self.size_mm,
                "depth_mm": self.depth_mm, "point_plate_mm": [round(v, 3) for v in self.point_plate_mm],
                "normal_plate": [round(v, 4) for v in self.normal_plate], "colour_state": self.colour_state,
                "volume_change_plate_mm3": round(self.added_mm3, 2), "warnings": list(self.warnings)}


def _num(v: Any, lo: float, hi: float, what: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not lo <= v <= hi:
        raise ModelEditError(f"The {what} must be a number from {lo:g} to {hi:g}.")
    return float(v)


def emboss_model(source: Any, *, point: Any, normal: Any, text: Any, size_mm: Any, depth_mm: Any = 0.8, mode: Any = "raised",
                 extruder: Any = None, turn_deg: Any = 0.0) -> EmbossResult:
    """Put lettering on the model where the customer tapped. ``source`` is a loaded model or an earlier verb's result."""
    import numpy as np
    from . import model_transform as mt
    from .model_paint import PaintUnresolved, leaf_area_shares
    model: mi.LoadedModel = getattr(source, "model", source)
    original: mi.LoadedModel = getattr(source, "original", source)
    if not isinstance(text, str) or not text.strip():
        raise ModelEditError("Say what the lettering should say.")
    if len(text) > MAX_TEXT:
        raise ModelEditError(f"The lettering is {len(text)} characters; the most I can put on a model is {MAX_TEXT}.")
    if any(ord(c) < 32 or ord(c) == 127 for c in text):
        raise ModelEditError("The lettering contains a character that cannot be printed.")
    size = _num(size_mm, *SIZE_RANGE, "letter height")
    depth = _num(depth_mm, *DEPTH_RANGE, "depth (how far it stands out or cuts in)")
    turn = _num(turn_deg, -360, 360, "turn")
    if mode not in ("raised", "engraved"):
        raise ModelEditError("The lettering must be raised or engraved.")
    if extruder is not None and (isinstance(extruder, bool) or not isinstance(extruder, int) or not 1 <= extruder <= 18):
        raise ModelEditError("The colour of the lettering must be a filament number from 1 to 18.")
    total = sum(p.mesh.n_triangles for p in model.parts)
    if total > MAX_TRIANGLES:
        raise ModelEditError(f"This model has {total:,} triangles, more than the {MAX_TRIANGLES:,} I can put lettering on. "
                             "Use a lower-detail copy of the model; most slicers have a Simplify option.")
    face = mt.find_face(model, point, normal)
    target = next(p for p in model.parts if p.index == face["part"])
    if any(q is not target and q.mesh is target.mesh for q in model.parts):
        raise ModelEditError(f"{target.name} shares its shape with another part, so lettering on it would appear on both.")
    # Whether the part is a closed solid is decided by manifold3d below (``manifold_of``), which is what has to join to it. A few PINCHED
    # edges (an edge four triangles share, like two cubes touching at an edge: 6 on the user's goblet base) are a closed solid to it, so
    # they are accepted, and the result is held to having no more of them than the part had.
    topo0 = mi._topology(target.mesh)
    P = tuple(float(c) for c in mt._vec3(point, "The point"))
    n_tap = face["normal"]
    # ---- the part, in plate millimetres, as one solid
    m = target.matrix("plate")
    R = np.array(m[:9], dtype=np.float64).reshape(3, 3)            # row vectors: plate = local . R + t
    t = np.array(m[9:12], dtype=np.float64)
    local = np.asarray(target.mesh.vertices, dtype=np.float64).reshape(-1, 3)
    plate = local @ R + t
    tris = np.asarray(target.mesh.triangles, dtype=np.int64).reshape(-1, 3)
    flip = np.linalg.det(R) < 0
    if flip:
        tris = tris[:, [0, 2, 1]]
    n0 = len(tris)
    try:
        M = manifold_of(plate, tris, 0)
        # the tap is on the surface to within the phone's picking; the lettering's plane goes through the surface itself
        on = surface_point(M, P, n_tap, 1.5)
        if on is not None:
            P = tuple(float(c) for c in on[0])
        cs = text_section(text, size)
        placed = place(M, cs, P, n_tap, depth, mode, turn_deg=turn, tool_tag=n0)
    except EmbossRefused as e:
        raise ModelEditError(f"The lettering could not go on {target.name} there: {e.reason}.") from None
    # ---- back into the part's own corners, keeping every untouched triangle and its paint
    ov, ot, of = arrays_of(placed.solid)
    paint0, split0, codes0, org0 = target.mesh.paint, target.mesh.split_paint, target.mesh.split_code, target.mesh.origin
    tapped = face["triangle"]
    base_state = paint0[tapped]
    if base_state == 255:
        try:
            base_state = max(leaf_area_shares(codes0[tapped]), key=lambda s: s[1])[0]
        except (KeyError, PaintUnresolved):
            base_state = split0[tapped][0]
    colour = int(extruder) if extruder is not None else int(base_state)
    # which output triangles are an input triangle unchanged: same face id, seen once, the same three corners
    counts = np.bincount(of[of < n0], minlength=n0) if (of < n0).any() else np.zeros(n0, dtype=np.int64)
    orig_pos = plate[tris]                                            # (n0, 3, 3)
    keep_vertex: dict[int, int] = {}                                  # output vertex -> input vertex, for untouched corners
    out_tris: list[tuple[int, int, int]] = []
    out_paint = array("B")
    out_origin = array("i")
    out_split: dict[int, tuple[int, ...]] = {}
    out_code: dict[int, str] = {}
    flattened = 0
    tool_tris = 0
    for k in range(len(ot)):
        f = int(of[k])
        tri = [int(i) for i in ot[k]]
        if 0 <= f < n0:
            src_state = paint0[f]
            if counts[f] == 1:
                corners = ov[tri]
                # the same corners, perhaps starting from a different one: turn the triangle to start where the file's did
                for r in range(3):
                    rot = [tri[(r + j) % 3] for j in range(3)]
                    if np.abs(ov[rot] - orig_pos[f]).max() < 1e-7:
                        for j in range(3):
                            keep_vertex[rot[j]] = int(tris[f][j])
                        out_tris.append(tuple(rot))
                        out_paint.append(src_state)
                        out_origin.append(org0[f] if org0 is not None else f)
                        if src_state == 255:
                            out_split[len(out_tris) - 1] = split0[f]
                            if f in codes0:
                                out_code[len(out_tris) - 1] = codes0[f]
                        break
                else:
                    corners = None
                if corners is not None:
                    continue
            # a piece of an input triangle the lettering cut across
            if src_state == 255:
                try:
                    st = max(leaf_area_shares(codes0[f]), key=lambda s: s[1])[0]
                except (KeyError, PaintUnresolved):
                    st = split0[f][0]
                flattened += 1
                out_tris.append(tuple(tri)); out_paint.append(st); out_origin.append(-1)
            else:
                out_tris.append(tuple(tri)); out_paint.append(src_state)
                out_origin.append(org0[f] if org0 is not None else f)
        else:
            tool_tris += 1
            out_tris.append(tuple(tri)); out_paint.append(colour); out_origin.append(-1)
    # corners: an untouched one keeps its exact place in the part's own frame; a new one is taken back through the placement
    Rinv = np.linalg.inv(R)
    used = sorted({i for tri in out_tris for i in tri})
    remap = {v: j for j, v in enumerate(used)}
    new_v = array("d")
    for v in used:
        if v in keep_vertex:
            i = keep_vertex[v]
            new_v.extend(local[i].tolist())
        else:
            new_v.extend(((ov[v] - t) @ Rinv).tolist())
    flat = array("I")
    for (a, b, c) in out_tris:
        if flip:
            b, c = c, b
        flat.extend((remap[a], remap[b], remap[c]))
    new_mesh = mi.MeshData(new_v, flat, out_paint, out_split, None, out_origin, out_code)
    topo = mi._topology(new_mesh)
    if topo["open_edges"] or topo["inconsistent_edges"] or topo["non_manifold_edges"] > topo0["non_manifold_edges"]:
        raise ModelEditError("The lettering was made, but it left gaps in the model's surface, so the result was thrown away. "
                             "Try another place or size.")
    parts = [dataclasses.replace(p, mesh=new_mesh) if p is target else p for p in model.parts]
    new_model = dataclasses.replace(model, parts=parts, warnings=list(model.warnings))
    warnings = []
    if flattened:
        warnings.append(f"{flattened} triangle(s) painted in several colours were under the lettering's edge; each took the colour "
                        "that covered most of it. Every other triangle kept its colour exactly.")
    return EmbossResult(original, new_model, target.index, text, mode, size, depth, P, tuple(n_tap), colour,
                        placed.added_mm3, warnings)
