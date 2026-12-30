"""WHERE EACH COPY SITS ON THE PLATE. The user, build 38 for `16x_Wyverns_60pct_SV08Max.gcode`.

A print of sixteen copies is linked to a source model that holds ONE dragon, so the picture and the 3D view showed one.
The G-code knows better: its header has one ``EXCLUDE_OBJECT_DEFINE NAME=... CENTER=x,y POLYGON=[[x,y],...]`` line per
copy (the footprint of that copy over all layers, in the printer's own plate coordinates: origin at the bed's front-left
corner, x right, y toward the BACK). This module reads those lines and works out, for each copy, where the source model's
mesh goes: its footprint centre, one scale, and a rotation about Z.

THE REPLY (``GET /v1/print-files/plate``, docs/HUB-API-CONTRACT.md): ``{"available": true, "scale", "height", "source",
"instances": [{"name", "x", "y", "rotation_deg", "scale", "skipped", "polygon"}]}`` or ``{"available": false, "why"}``.
The mesh is the one ``POST /v1/preview/model`` returns for ``source.path``, UNCHANGED. To draw one instance: move the mesh
so the centre of its XY bounding box is the origin, scale by ``scale``, rotate ``rotation_deg`` anticlockwise about Z
(seen from above, x right, y back), put the lowest point on the plate (z = 0), then move it to (x, y).

THE SCALE IS RELATIVE TO THE MESH THE VIEWER DRAWS, NOT TO THE FILE ON DISK. A 3MF carries a build transform (the
Borealis project places its dragon at 0.9), and ``preview3mf`` applies it. The link's own ``scale`` (0.6, "you confirmed
this is the original at 60%") is relative to the raw mesh, so applying it to the viewer's mesh draws the dragon 0.9 times
too large. The scale here is therefore measured against the viewer's own mesh (0.6667 for that file) and the link's scale
is used only when it, converted, agrees. It never guesses: if the measurements disagree by more than 12% it says so.

WHAT IT DEFENDS AGAINST: honest mistakes (a model that already holds every copy, a link to a different model). It is not
a proof the model is the one that was printed. COST: the G-code is read for its first ``HEAD_BYTES`` only; the mesh is the
preview the viewer already caches; the answer is cached by file identity so a repeat ask is instant.
"""
from __future__ import annotations

import math
import re
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any

from .object_names import is_tower

HEAD_BYTES = 4 * 1024 * 1024
MAX_INSTANCES = 400
SCALE_TOLERANCE = 0.12          # footprint and height must agree within this share of each other
LINK_TOLERANCE = 0.03           # the link's own scale is preferred only when it agrees this closely with the measurement
POLYGON_POINTS_MAX = 64         # a copy's outline is thinned to this many points: the relay carries 1 MiB a frame
RASTER = 160                    # pixels a side for the rotation comparison
MIN_IOU = 0.35                  # a best rotation worse than this is not trusted: the bounding boxes decide instead
TIE = 0.02                      # rotations this close in IoU are the same shape seen four ways: prefer the common one
PLATE_MIN = 2

_DEFINE_LINE = re.compile(rb"^EXCLUDE_OBJECT_DEFINE\s+(.*)$", re.M)
_NAME = re.compile(rb"NAME=(\S+)")
_CENTER = re.compile(rb"CENTER=(-?[\d.]+),(-?[\d.]+)")
_POLYGON = re.compile(rb"POLYGON=(\[\[.*\]\])")
_POINT = re.compile(rb"\[(-?[\d.]+),(-?[\d.]+)\]")
_MAX_Z = re.compile(rb"^;\s*max_z_height\s*[:=]\s*([\d.]+)", re.M)

NO_COPIES = "This print has only one object on its plate, so there is nothing to lay out."
NO_MODEL = "The model this print was made from is not linked yet, so the hub cannot draw each copy."
NOT_KEPT = "The hub does not have this print's file yet, so it cannot tell where each copy sits."
ALREADY = "The model already holds every copy in place."


def _unavailable(why: str) -> dict[str, Any]:
    return {"available": False, "why": why}


# ------------------------------------------------------------------------------------------------ the G-code header
def parse_header(gcode: Path) -> tuple[list[dict[str, Any]], float | None]:
    """([{"name", "polygon": [[x, y]...], "center": (x, y) | None}], max_z_height) from the first HEAD_BYTES. Never raises:
    unreadable is no instances. Copies without a polygon are listed with an empty one."""
    try:
        with gcode.open("rb") as f:
            head = f.read(HEAD_BYTES)
    except OSError:
        return [], None
    out: list[dict[str, Any]] = []
    for m in _DEFINE_LINE.finditer(head):
        line = m.group(1)
        n = _NAME.search(line)
        if not n or is_tower(n.group(1)):
            continue
        c, p = _CENTER.search(line), _POLYGON.search(line)
        pts = [(float(a), float(b)) for a, b in _POINT.findall(p.group(1))] if p else []
        out.append({"name": n.group(1).decode("utf-8", "replace"), "polygon": pts,
                    "center": (float(c.group(1)), float(c.group(2))) if c else None})
        if len(out) >= MAX_INSTANCES:
            break
    z = _MAX_Z.search(head)
    return out, (float(z.group(1)) if z else None)


def _bbox(pts: list[tuple[float, float]]) -> tuple[float, float, float, float]:
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def _thin(pts: list[tuple[float, float]]) -> list[list[float]]:
    if len(pts) > POLYGON_POINTS_MAX:
        step = len(pts) / POLYGON_POINTS_MAX
        pts = [pts[int(i * step)] for i in range(POLYGON_POINTS_MAX)]
    return [[round(x, 3), round(y, 3)] for x, y in pts]


# ------------------------------------------------------------------------------------------------ the mesh
def _mesh(source: Path) -> tuple[Any, Any, float]:
    """(the mesh's XY outline points (n, 2), its XY bounding box [x0, y0, x1, y1], its height) exactly as the 3D viewer
    gets it (``build_preview_for``, which caches). Raises ``PreviewError`` when the file cannot be read."""
    import base64

    import numpy as np

    from .preview3mf import build_preview_for
    reply = build_preview_for(source)
    pts = []
    for part in reply.get("parts") or []:
        v = np.frombuffer(base64.b64decode(part["vertices"]), dtype="<f4").reshape(-1, 3)
        pts.append(v[:, :2])
    lo, hi = reply["bounds"]["min"], reply["bounds"]["max"]
    xy = np.concatenate(pts) if pts else np.zeros((0, 2), dtype="<f4")
    return xy.astype(np.float64), [lo[0], lo[1], hi[0], hi[1]], float(hi[2] - lo[2])


def _hull(pts: Any) -> Any:
    """Convex hull of (n, 2) points, anticlockwise (Andrew's monotone chain). The printer's polygon is a hull too, so a
    hull is what to compare it with: a dragon's silhouette is full of holes the polygon does not have."""
    import numpy as np
    p = np.unique(np.round(pts, 2), axis=0)
    if len(p) < 3:
        return p

    def half(seq: Any) -> list[Any]:
        h: list[Any] = []
        for q in seq:
            while len(h) >= 2 and (h[-1][0] - h[-2][0]) * (q[1] - h[-2][1]) - (h[-1][1] - h[-2][1]) * (q[0] - h[-2][0]) <= 0:
                h.pop()
            h.append(q)
        return h
    lower, upper = half(p.tolist()), half(p[::-1].tolist())
    return np.array(lower[:-1] + upper[:-1])


def _mask(poly: Any, half_mm: float) -> Any:
    """A RASTER x RASTER boolean image of a polygon centred on the origin, `half_mm` from centre to edge."""
    import numpy as np
    from PIL import Image, ImageDraw
    k = (RASTER - 1) / (2 * half_mm)
    img = Image.new("L", (RASTER, RASTER), 0)
    ImageDraw.Draw(img).polygon([((x * k) + (RASTER - 1) / 2, (RASTER - 1) / 2 - (y * k)) for x, y in poly], fill=1)
    return np.asarray(img, dtype=bool)


def _rotate(pts: Any, deg: int) -> Any:
    import numpy as np
    a = math.radians(deg)
    c, s = round(math.cos(a)), round(math.sin(a))              # only ever a multiple of 90
    return pts @ np.array([[c, s], [-s, c]])


def _iou(a: Any, b: Any) -> float:
    u = (a | b).sum()
    return float((a & b).sum() / u) if u else 0.0


def rotation_by_bbox(mesh_w: float, mesh_h: float, poly_w: float, poly_h: float) -> int:
    """The fallback when the outlines cannot be compared: the model is turned a quarter when its long side runs the other
    way from the copy's. 0 or 90 only (a box looks the same turned 180)."""
    return 0 if (mesh_w >= mesh_h) == (poly_w >= poly_h) else 90


def best_rotations(hull: Any, scale: float, centred_polys: list[Any]) -> list[int]:
    """For each copy (its outline centred on its own bounding-box centre), the quarter-turn whose outline fits it best,
    found by IoU. One common turn is chosen for the whole plate first (the slicer's copies are the same object), and a
    copy departs from it only when another turn is clearly better for that copy alone."""
    import numpy as np
    half = max(float(np.abs(hull).max()) * scale, max(float(np.abs(p).max()) for p in centred_polys)) * 1.08
    masks = {d: _mask(_rotate(hull, d) * scale, half) for d in (0, 90, 180, 270)}
    scores = [{d: _iou(masks[d], _mask(p, half)) for d in masks} for p in centred_polys]
    totals = {d: sum(s[d] for s in scores) for d in masks}
    common = max(masks, key=lambda d: (round(totals[d] / len(scores), 3), -d))
    out = []
    for s in scores:
        own = max(s, key=lambda d: (s[d], -d))
        out.append(own if s[own] - s[common] > 0.05 else common)
    return out


# ------------------------------------------------------------------------------------------------ the layout
def _fit(gcode: Path, source: Path, link_scale: float | None, raw_z: float | None) -> dict[str, Any]:
    import numpy as np

    from .preview3mf import PreviewError
    found, height = parse_header(gcode)
    if len(found) < PLATE_MIN:
        return _unavailable(NO_COPIES)
    if any(len(f["polygon"]) < 3 for f in found):
        return _unavailable("The print file does not say what outline each copy has, so the hub cannot place them.")
    try:
        xy, box, mesh_h = _mesh(source)
    except PreviewError as e:
        return _unavailable(f"The model could not be read to place each copy ({e.reason}).")
    mw, md = box[2] - box[0], box[3] - box[1]
    if mw <= 0 or md <= 0 or mesh_h <= 0 or not len(xy):
        return _unavailable("The model has no usable shape to place each copy.")
    boxes = [_bbox(f["polygon"]) for f in found]
    pw = float(np.median([b[2] - b[0] for b in boxes]))
    ph = float(np.median([b[3] - b[1] for b in boxes]))

    # ---- the scale: footprint (either way round) and height must agree
    def agree(a: float, b: float) -> bool:
        return a > 0 and b > 0 and abs(a - b) <= SCALE_TOLERANCE * max(a, b)
    turns = [((pw / mw, ph / md), 0), ((pw / md, ph / mw), 90)]
    ok = [(abs(a - b) / max(a, b), (a + b) / 2, t) for (a, b), t in turns if agree(a, b)]
    if not ok:
        return _unavailable("The model's footprint is not in proportion to the printed copies (it may be a different model, "
                            "or the link's scale is wrong), so the hub will not guess where to draw each copy.")
    _, measured, _ = min(ok)
    if height:
        if not agree(measured, height / mesh_h):
            return _unavailable("The model's height and footprint do not both match the printed copies at one scale, so the "
                                "hub will not guess where to draw each copy.")
        measured = (measured + height / mesh_h) / 2
    scale, chosen = measured, "measured"
    for label, cand in (("link", link_scale * raw_z / mesh_h if link_scale and raw_z else None), ("raw", link_scale)):
        if cand and abs(cand - measured) <= LINK_TOLERANCE * measured:
            scale, chosen = cand, label                      # the customer's own confirmed scale outranks the measurement
            break

    # ---- the quarter-turn of each copy
    centres = [((b[0] + b[2]) / 2, (b[1] + b[3]) / 2) for b in boxes]
    centred = [np.array(f["polygon"], dtype=np.float64) - np.array(c) for f, c in zip(found, centres)]
    hull = _hull(xy - np.array([(box[0] + box[2]) / 2, (box[1] + box[3]) / 2]))
    if len(hull) >= 3:
        turns_each = best_rotations(hull, scale, centred)
        half = max(float(np.abs(hull).max()) * scale, max(float(np.abs(p).max()) for p in centred)) * 1.08
        fit = [_iou(_mask(_rotate(hull, d) * scale, half), _mask(p, half)) for d, p in zip(turns_each, centred)]
        if min(fit) < MIN_IOU:
            turns_each = [rotation_by_bbox(mw, md, b[2] - b[0], b[3] - b[1]) for b in boxes]
    else:
        turns_each = [rotation_by_bbox(mw, md, b[2] - b[0], b[3] - b[1]) for b in boxes]

    instances = [{"name": f["name"], "x": round(c[0], 3), "y": round(c[1], 3), "rotation_deg": int(r),
                  "scale": round(scale, 5), "skipped": False, "polygon": _thin(f["polygon"])}
                 for f, c, r in zip(found, centres, turns_each)]
    return {"available": True, "scale": round(scale, 5), "height": round(height if height else mesh_h * scale, 3),
            "instances": instances, "_scale_from": chosen}


_CACHE: "OrderedDict[tuple, dict[str, Any]]" = OrderedDict()
_CACHE_MAX = 16
_LOCK = threading.Lock()
_BUILDING = threading.Lock()          # one fit at a time: each reads a mesh, and a second ask waits for the first's answer


def _ident(p: Path) -> tuple[str, int, int] | None:
    try:
        st = p.stat()
    except OSError:
        return None
    return str(p), st.st_size, st.st_mtime_ns


def source_object_count(source: Path) -> int:
    """How many objects the source model holds: the 3MF's own objects, NOT their parts (one when it cannot tell; an STL is one). Counting
    parts made a one-macaroon model of twelve colours look like thirteen objects (U1).

    A plate of COPIES of one object (12 slippers: one object in ``model_settings.config``, twelve build items) counts its copies: it
    already holds every copy, and drawing the print's twelve at each of them would show 144. (Such a file could not be previewed at all
    before this change, so the layout used to fall back to the model alone.)"""
    from . import print_files
    from .preview3mf import copies_of_one
    return max(1, print_files.model_object_count(source), copies_of_one(source) if source.suffix.lower() == ".3mf" else 0)


def layout(gcode: Path, source: Path, link_scale: float | None = None, raw_z: Any = None) -> dict[str, Any]:
    """The plate layout for one kept G-code and its linked model, WITHOUT skipped marks (see ``mark_skipped``). Cached by the
    identity (path, size, mtime) of both files, so an edited file is worked out again and an untouched one never is.
    `raw_z` is the source model's height as the file itself holds it (before any build transform), or a function that
    returns it: asked for only once there is a plate to lay out, because measuring a big model is not free."""
    gi, si = _ident(gcode), _ident(source)
    if gi is None:
        return _unavailable(NOT_KEPT)
    if si is None:
        return _unavailable(NO_MODEL)
    key = (gi, si, link_scale)
    with _LOCK:
        hit = _CACHE.get(key)
        if hit is not None:
            _CACHE.move_to_end(key)
            return hit
    with _BUILDING:
        with _LOCK:
            hit = _CACHE.get(key)
        if hit is not None:
            return hit
        found, _ = parse_header(gcode)
        if len(found) < PLATE_MIN:
            res = _unavailable(NO_COPIES)
        elif source_object_count(source) >= len(found):
            res = _unavailable(ALREADY)
        else:
            res = _fit(gcode, source, link_scale, raw_z() if callable(raw_z) else raw_z)
        with _LOCK:
            _CACHE[key] = res
            while len(_CACHE) > _CACHE_MAX:
                _CACHE.popitem(last=False)
        return res


def mark_skipped(res: dict[str, Any], skipped_names: list[str] | None) -> dict[str, Any]:
    """A copy of `res` for the reply: ``source`` filled in by the caller, and each instance whose name the printer lists as
    skipped marked. Names match as the printer spells them (Klipper upper-cases: ``D60_09.STL_ID_8_COPY_0``); when only
    the object's name matches and several copies share it, nothing is guessed. The cached `res` is never changed."""
    from .print_files import object_key
    if not res.get("available"):
        return dict(res)
    skip = {str(n).casefold() for n in (skipped_names or [])}
    skip_keys = {object_key(str(n)) for n in (skipped_names or [])} - {""}
    insts = res["instances"]
    by_key: dict[str, int] = {}
    for i in insts:
        by_key[object_key(i["name"])] = by_key.get(object_key(i["name"]), 0) + 1
    out = []
    for i in insts:
        hit = i["name"].casefold() in skip or (object_key(i["name"]) in skip_keys and by_key[object_key(i["name"])] == 1)
        out.append({**i, "skipped": bool(hit)})
    return {**{k: v for k, v in res.items() if not k.startswith("_")}, "instances": out}


def plate_for_view(view: dict[str, Any], skipped_names: list[str] | None = None, raw_z: Any = None) -> dict[str, Any]:
    """The route's whole answer from a print's ``print_files`` view. Never raises."""
    g, src = view.get("gcode") or {}, view.get("source")
    if not g.get("path"):
        return _unavailable(g.get("sentence") or NOT_KEPT)
    if not src or not src.get("path"):
        return _unavailable(NO_MODEL)
    try:
        res = layout(Path(g["path"]), Path(src["path"]), src.get("scale"), raw_z)
    except Exception as e:                              # noqa: BLE001 - a layout that cannot be worked out is a sentence
        return _unavailable(f"The hub could not work out where each copy sits ({type(e).__name__}).")
    if not res.get("available"):
        return dict(res)
    out = mark_skipped(res, skipped_names)
    out["source"] = {"path": src["path"], "name": src.get("name") or Path(src["path"]).name}
    return out
