"""The plate controls the HUB applies itself: tip (X, Y), turn (Z), size, and copies.

WHY THE HUB DOES THIS AND NOT ORCA (measured on OrcaSlicer 2.4.2). Orca's command line SEGFAULTS on ``--scale`` (exit -11,
at 0.5, 1.2, 1.5 and 2) and on ``--rotate-x`` / ``--rotate-y``, for an STL and for a project alike; ``--rotate`` segfaults
on a bare STL; ``--repetitions`` is refused (exit 254) for everything; ``--clone-objects`` is refused on a project. So every
one of the slice screen's "Tip forward (X)", "Tip sideways (Y)", "Size" and "Turn on the plate" failed for some file.
Nothing here asks Orca to do any of them: the hub writes the answer into a project and Orca slices a project that is already
the shape the customer asked for.

HOW. Orca's own project (3MF) puts every object in the build as an ITEM: a mesh, and a 12-number matrix saying where on
the plate the mesh sits. Changing that matrix moves, turns, tips or resizes the object without touching one triangle, so
nothing that hangs off a triangle (painted seams, supports, colours, per-object settings) can come loose: a painted face is
the same face after the tip because it is the same triangle. Copies are more build items pointing at the same object.
Measured: Orca honours an edited item matrix exactly with Arrange off, and with Arrange on for a size or copies; it does NOT
for a tip or a turn (see ``apply``), so those slice with Arrange off.

THE MEANING OF EACH CONTROL (unchanged from the screen, the phone and the desktop):

* Degrees, positive is anticlockwise looking down the axis from its positive end (right-hand rule): turn +90 sends +X to +Y.
* Order: size first, then tip about X, then tip about Y, then turn about Z, each about the PLATE's axes (so "turn" is
  always about the vertical, however the model was tipped).
* The object is rotated and resized about the middle of its own bounding box, keeps that middle's X and Y, and is then set
  down so its lowest point is on the bed (min Z = 0). A tip never leaves it floating or buried.
* A tip or a turn is sliced with Arrange OFF (Orca's arrange re-orients, measured), so the model stays in the middle of its
  own spot, which for a single object is where the export already centred it; copies are then laid out here, in a grid
  around that spot. A size or copies on their own still go through Orca's packing.

THREAT MODEL: accidents (a mesh with the wrong centre, a tip that sinks the model, a copy on top of another). Not a hostile
file: a project the hub cannot read is refused in a sentence rather than guessed at.
"""
from __future__ import annotations

import math
import re
import uuid
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from .. import preview3mf as P

TRANSFORM_KEYS = ("rotate", "rotate_x", "rotate_y", "scale", "repetitions", "clone_objects")
MAX_COPIES = 100
GAP_MM = 8.0                       # between copies the hub lays out itself (Arrange off)
EDGE_MM = 3.0                      # between a copy and the edge of the bed


class PlateTransformError(Exception):
    """A plate control the hub cannot apply. ``reason`` is a sentence for the customer."""

    def __init__(self, reason: str, fix: str = "", kind: str = "bad_input") -> None:
        super().__init__(reason)
        self.reason, self.fix, self.kind = reason, fix, kind
        self.max_fit: int | None = None


@dataclass
class Transform:
    rot_x: float = 0.0
    rot_y: float = 0.0
    rot_z: float = 0.0
    scale: float = 1.0
    clones: list[int] = field(default_factory=list)     # per build item, in order; missing = 1
    repetitions: int = 1

    @property
    def moves_shape(self) -> bool:
        return bool(self.rot_x or self.rot_y or self.rot_z or self.scale != 1.0)

    @property
    def multiplies(self) -> bool:
        return self.repetitions > 1 or any(c > 1 for c in self.clones)


def wanted(opts: Mapping[str, Any]) -> bool:
    """Does this plate ask for anything the hub applies? (Zero, 1 and 1.0 are "as in the file".)"""
    try:
        t = parse(opts)
    except PlateTransformError:
        return True                    # a bad value is still ours to refuse in a sentence
    return t.moves_shape or t.multiplies


def _num(opts: Mapping[str, Any], key: str, label: str) -> float | None:
    v = opts.get(key)
    if v is None or v == "":
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise PlateTransformError(f"{label} must be a number, and {v!r} is not.") from None
    if not math.isfinite(f):
        raise PlateTransformError(f"{label} must be a number, and {v!r} is not.")
    return f


def parse(opts: Mapping[str, Any]) -> Transform:
    t = Transform()
    t.rot_z = _num(opts, "rotate", "The turn") or 0.0
    t.rot_x = _num(opts, "rotate_x", "The forward tip") or 0.0
    t.rot_y = _num(opts, "rotate_y", "The sideways tip") or 0.0
    s = _num(opts, "scale", "The size")
    if s is not None:
        if s <= 0 or s > 100:
            raise PlateTransformError(f"A size of {s:g} times is not possible.", "Pick a size between 10% and 1000%.")
        t.scale = s
    reps = _num(opts, "repetitions", "The repetitions")
    if reps is not None:
        if reps != int(reps) or not 0 <= reps <= MAX_COPIES:
            raise PlateTransformError(f"{reps:g} repetitions is not possible.", f"Pick a whole number up to {MAX_COPIES}.")
        t.repetitions = max(1, int(reps))
    cl = opts.get("clone_objects")
    if cl not in (None, ""):
        try:
            t.clones = [int(x) for x in str(cl).split(",") if x.strip()]
        except ValueError:
            raise PlateTransformError(f"{cl!r} is not a number of copies.", "Pick a whole number of copies.") from None
        if any(c < 0 or c > MAX_COPIES for c in t.clones):
            raise PlateTransformError(f"{cl!r} copies is not possible.", f"Pick between 1 and {MAX_COPIES} copies.")
    return t


# ------------------------------------------------------------------------------------------ the maths
Mat = list[list[float]]


def _rx(d: float) -> Mat:
    c, s = math.cos(math.radians(d)), math.sin(math.radians(d))
    return [[1, 0, 0], [0, c, -s], [0, s, c]]


def _ry(d: float) -> Mat:
    c, s = math.cos(math.radians(d)), math.sin(math.radians(d))
    return [[c, 0, s], [0, 1, 0], [-s, 0, c]]


def _rz(d: float) -> Mat:
    c, s = math.cos(math.radians(d)), math.sin(math.radians(d))
    return [[c, -s, 0], [s, c, 0], [0, 0, 1]]


def _mul(a: Mat, b: Mat) -> Mat:
    return [[sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]


def linear(t: Transform) -> Mat:
    """The 3x3 (column-vector) matrix: size, then tip X, then tip Y, then turn Z: A = Rz Ry Rx S."""
    s = t.scale
    a = [[s, 0, 0], [0, s, 0], [0, 0, s]]
    for r in (_rx(t.rot_x), _ry(t.rot_y), _rz(t.rot_z)):
        a = _mul(r, a)
    return a


# ------------------------------------------------------------------------------------------ the project
_ITEM_RE = re.compile(r"<item\b[^>]*?/>|<item\b[^>]*?>.*?</item>", re.S)
_BUILD_RE = re.compile(r"(<build\b[^>]*>)(.*?)(</build>)", re.S)
_TRANSFORM_ATTR = re.compile(r'\stransform\s*=\s*"[^"]*"')
_UUID_ATTR = re.compile(r'(\s[\w]*:?UUID\s*=\s*")[^"]*(")')


def _fmt(x: float) -> str:
    if abs(x) < 1e-12:
        x = 0.0
    return repr(round(x, 9)).rstrip("0").rstrip(".") if "." in repr(round(x, 9)) else repr(round(x, 9))


def _affine_text(m: tuple[float, ...]) -> str:
    return " ".join(_fmt(x) for x in m)


def _item_points(z: zipfile.ZipFile, parsed: Any, bambu: dict, fname: str, oid: str, m: tuple) -> Any:
    """Every printed vertex of one build item in plate mm, as an (n, 3) array."""
    import numpy as np
    chunks = []

    def walk(f: str, o_id: str, mm: tuple, depth: int, top: str, part: str | None) -> None:
        o = parsed.objs.get((f, o_id))
        if o is None or depth > 8:
            return
        if o.verts is not None:
            if o.type != "model":
                return
            pinfo = bambu.get(top, {}).get("parts", {}).get(part or "", {})
            if part is not None and pinfo and not pinfo["geometry"]:
                return                                   # a modifier or blocker shape: not printed
            v = np.frombuffer(o.verts, dtype=np.float64).reshape(-1, 3)
            M = np.array(mm[:9]).reshape(3, 3)
            chunks.append((v @ M + np.array(mm[9:12])) * parsed.unit)
            return
        for cf, cid, cm in o.comps:
            walk(cf, cid, P._then(cm, mm), depth + 1, top, cid if depth == 0 else part)

    walk(fname, oid, m, 0, oid, None)
    return np.concatenate(chunks) if chunks else np.zeros((0, 3))


# ------------------------------------------------------------------------------------------ which plate, and where it is
PLATE_GAP = 0.2        # Orca's gap between plates, as a fraction of the bed's size (LOGICAL_PART_PLATE_GAP)


def plate_columns(count: int) -> int:
    """How many plates Orca lays side by side before starting a new row: sqrt(count) rounded, up when it rounded down."""
    v = math.sqrt(max(1, count))
    r = round(v)
    return int(r + 1 if v > r else r)


def plate_origin(plate: int, count: int, bed: Any) -> tuple[float, float]:
    """Where plate ``plate`` (1 = first) starts in the project's WORLD coordinates. MEASURED on 2.4.2 (U1 270 mm bed, SV08 Max
    500 mm bed): a build item's position is a world position, not a position on its plate. Plate 2 of a 270 mm bed starts 324
    mm (1.2 x the bed) to the right, and the SV08 Max's starts 600 mm right; the third plate of a 2-column grid is the next
    ROW, which goes DOWN (negative Y). An item written with a plate-local position was refused by Orca (exit 206). Without a
    known bed there is no stride and the origin is (0, 0)."""
    if bed is None or plate <= 1:
        return (0.0, 0.0)
    # THE STRIDE IS THE WHOLE PLATE (``printable_area``), NOT THE USABLE BOX: a printer whose heads reach different parts of the
    # plate shrinks the usable box, and the second plate would then start too near (a copy would land on plate 1).
    x0, y0, x1, y1 = getattr(bed, "plate_box", None) or bed.box
    cols = plate_columns(count)
    idx = plate - 1
    return ((idx % cols) * (x1 - x0) * (1 + PLATE_GAP), -(idx // cols) * (y1 - y0) * (1 + PLATE_GAP))


def plates_of_items(items: list[tuple[str, str, tuple]], cfg: str | None) -> tuple[list[int], int]:
    """-> (the plate number of each build item, how many plates there are), from Orca's settings file: each plate lists its
    ``model_instance``s as (object id, instance number), and the Nth build item for an object is that object's instance N - 1.
    No plate list (a plain 3MF) means everything is on plate 1."""
    if not cfg:
        return [1] * len(items), 1
    try:
        root = ET.fromstring(cfg)
    except ET.ParseError:
        return [1] * len(items), 1
    where: dict[tuple[str, int], int] = {}
    count = 0
    for n, pl in enumerate(root.findall("plate"), start=1):
        meta = {m.get("key"): m.get("value") for m in pl.findall("metadata")}
        try:
            pid = int(meta.get("plater_id") or n)
        except ValueError:
            pid = n
        count = max(count, pid)
        for mi in pl.findall("model_instance"):
            mm = {m.get("key"): m.get("value") for m in mi.findall("metadata")}
            try:
                where[(str(mm.get("object_id")), int(mm.get("instance_id") or 0))] = pid
            except ValueError:
                continue
    seen: dict[str, int] = {}
    out = []
    for _f, oid, _m in items:
        k = seen.get(oid, 0)
        seen[oid] = k + 1
        out.append(where.get((oid, k), 1))
    return out, max(count, max(out, default=1), 1)


# ------------------------------------------------------------------------------------------ copies on the bed
def _fits(rects: list[tuple[float, float, float, float]], bed: Any) -> bool:
    """Is every rectangle (x0, y0, x1, y1) inside the usable bed, EDGE_MM from its edge, and clear of what it keeps clear?"""
    from ..adapt import packing as K
    inner = bed.poly
    bx0, by0, bx1, by1 = bed.box
    for x0, y0, x1, y1 in rects:
        if x0 < bx0 + EDGE_MM - 1e-6 or y0 < by0 + EDGE_MM - 1e-6 or x1 > bx1 - EDGE_MM + 1e-6 or y1 > by1 - EDGE_MM + 1e-6:
            return False
        if not bed.is_rect and not all(K.point_in(inner, p) for p in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))):
            return False
        for ko in bed.keep_out:
            r = ko.clearance if ko.clearance is not None else GAP_MM / 2
            if K.overlap(K.rect_poly((x0 - r, y0 - r, x1 + r, y1 + r)), ko.poly):
                return False
    return True


def lay_out(n: int, w: float, d: float, cx: float, cy: float, bed: Any) -> list[tuple[float, float]] | None:
    """Centres for ``n`` copies of a ``w`` x ``d`` footprint, GAP_MM apart, all on ``bed``, or None if they cannot.
    The squarest grid centred on (cx, cy) is tried first; then other shapes of grid (more rows than columns, or the other
    way); a grid hanging past the edge is slid back onto the bed before it is given up on. ``bed`` None means the bed is
    unknown: the squarest grid, unchecked."""
    cols_try = sorted(range(1, n + 1), key=lambda c: (abs(c * (w + GAP_MM) - math.ceil(n / c) * (d + GAP_MM)),
                                                      math.ceil(n / c) * c - n))
    for cols in cols_try:
        rows = math.ceil(n / cols)
        gw, gd = cols * w + (cols - 1) * GAP_MM, rows * d + (rows - 1) * GAP_MM
        if bed is not None:
            bx0, by0, bx1, by1 = bed.box
            if gw > bx1 - bx0 - 2 * EDGE_MM + 1e-6 or gd > by1 - by0 - 2 * EDGE_MM + 1e-6:
                continue
        # slide the grid onto the bed if centring it on the old spot would hang it off an edge
        gx, gy = cx, cy
        if bed is not None:
            gx = min(max(gx, bx0 + EDGE_MM + gw / 2), bx1 - EDGE_MM - gw / 2)
            gy = min(max(gy, by0 + EDGE_MM + gd / 2), by1 - EDGE_MM - gd / 2)
        spots = []
        for k in range(n):
            r, c = divmod(k, cols)
            spots.append((gx - gw / 2 + w / 2 + c * (w + GAP_MM), gy - gd / 2 + d / 2 + r * (d + GAP_MM)))
        if bed is None or _fits([(x - w / 2, y - d / 2, x + w / 2, y + d / 2) for x, y in spots], bed):
            return spots
    return None


def most_that_fit(n: int, w: float, d: float, cx: float, cy: float, bed: Any) -> int:
    bx0, by0, bx1, by1 = bed.box
    area = (bx1 - bx0) * (by1 - by0)
    for k in range(n, 0, -1):
        if k * w * d > area:
            continue
        if lay_out(k, w, d, cx, cy, bed):
            return k
    return 0


def _set_transform(tag: str, m: tuple[float, ...]) -> str:
    tag = _TRANSFORM_ATTR.sub("", tag, count=1)
    return re.sub(r"(<item\b)", lambda mo: f'{mo.group(1)} transform="{_affine_text(m)}"', tag, count=1)


def apply(src: str | Path, dst: str | Path, t: Transform, *, bed: Any = None, bed_name: str = "the printer",
          arrange: bool = True) -> dict[str, Any]:
    """Write ``dst``: ``src`` (a 3MF) with ``t`` applied to every object on its plate. -> ``{"items", "sizes_mm",
    "keep_arrange"}``: how many things are now on the plate, each one's size in mm, and whether Orca's own arrange may still
    run. Raises ``PlateTransformError``.

    ``keep_arrange`` is False whenever anything is TIPPED OR TURNED. MEASURED on 2.4.2: Orca's arrange does not only move an
    object, it re-orients it. A turn written into the build item vanished (the slice came out unturned: turn 90 gave the
    unturned footprint), 45 degrees came out as 90, and a tip followed by a turn came out tipped but not turned, each only
    while Arrange was on, which is the app's default. The same files sliced with arrange off came out exactly as written.
    So the runner then slices with arrange off and the model stays where it was set down, in the middle of its own old spot,
    which for a single object (already placed on the bed by the export) IS the arranged place. A size or copies alone are
    unaffected by arrange (measured), so those still go through Orca's packing."""
    import numpy as np
    src, dst = Path(src), Path(dst)
    try:
        with zipfile.ZipFile(src) as z:
            root = P._root_model(z)
            parsed = P._Parsed()
            budget = [0]
            for info in [i for i in z.infolist() if i.filename.lower().endswith(".model")]:
                P._parse_model(z, info, parsed, info.filename == root, budget)
            _palette, bambu = P._bambu_settings(z)
            text = z.read(root).decode("utf-8")
            cfg = z.read("Metadata/model_settings.config").decode("utf-8", "replace") \
                if "Metadata/model_settings.config" in z.namelist() else None
            others = [(i, z.read(i)) for i in z.infolist() if i.filename != root]
            root_info = z.getinfo(root)
    except (P.PreviewError, zipfile.BadZipFile, OSError, KeyError, UnicodeDecodeError) as e:
        raise PlateTransformError("The hub could not read this project to tip, turn, resize or copy it.",
                                  getattr(e, "fix", "") or "Open it in OrcaSlicer, save it again, and use that file.") from None
    bm = _BUILD_RE.search(text)
    if bm is None:
        raise PlateTransformError("This project has nothing on its plate.", "Open it in OrcaSlicer and save it again.")
    tags = _ITEM_RE.findall(bm.group(2))
    if not tags or len(tags) != len(parsed.items):
        raise PlateTransformError("The hub could not tell which objects are on this project's plate.",
                                  "Open it in OrcaSlicer, save it as a project, and use that file.")
    A = np.array(linear(t))
    At = A.T
    u = parsed.unit
    placed: list[tuple[str, tuple, list[float]]] = []        # item tag, transform, [x0, y0, z0, x1, y1, z1] in mm
    empty = 0
    for tag, (fname, oid, m) in zip(tags, parsed.items):
        pts = _item_points(None, parsed, bambu, fname, oid, m)
        if not len(pts):
            empty += 1
            placed.append((tag, m, [0.0] * 6))
            continue
        lo, hi = pts.min(axis=0), pts.max(axis=0)
        if not t.moves_shape:
            placed.append((tag, m, [float(x) for x in (*lo, *hi)]))
            continue
        # World map: w' = (w - c) A^T + c', about the middle c of the object's box; c' keeps c's X and Y and puts the lowest
        # point on the bed. The item is row-vector (p' = p M + t, in 3MF units), so M' = M A^T and t' = ((t u - c) A^T + c') / u.
        c = (lo + hi) / 2
        rot = (pts - c) @ At
        r_lo, r_hi = rot.min(axis=0), rot.max(axis=0)
        c2 = np.array([c[0], c[1], -r_lo[2]])
        M, tv = np.array(m[:9]).reshape(3, 3), np.array(m[9:12])
        nm = tuple(float(x) for x in (*(M @ At).reshape(-1), *(((tv * u - c) @ At + c2) / u)))
        size = r_hi - r_lo
        placed.append((_set_transform(tag, nm), nm, [float(c[0] - size[0] / 2), float(c[1] - size[1] / 2), 0.0,
                                                    float(c[0] + size[0] / 2), float(c[1] + size[1] / 2), float(size[2])]))
    if empty == len(tags):
        raise PlateTransformError("There is no model shape in this project for the hub to tip, turn, resize or copy.",
                                  "Open it in OrcaSlicer, save it again, and use that file.")
    # Copies: more build items for the same object. With Orca's arrange running it packs them; without, they are laid out
    # here in a grid around the original spot, GAP_MM apart.
    rotated = bool(t.rot_x or t.rot_y or t.rot_z)
    # THE HUB PLACES THE OBJECTS whenever Orca's arrange is not going to: after a tip or turn (arrange is switched off, see
    # above), and when the customer switched Arrange off themselves and changed the size or the copies.
    hub_places = rotated or (not arrange and (t.moves_shape or t.multiplies))
    plate_of, n_plates = plates_of_items(parsed.items, cfg)
    final: list[str] = []
    sizes: list[list[float]] = []
    for idx, (tag, m, box) in enumerate(placed):
        n = (t.clones[idx] if idx < len(t.clones) else 1) * t.repetitions
        w, d = max(box[3] - box[0], 1.0), max(box[4] - box[1], 1.0)
        sizes.append([round(box[3] - box[0], 3), round(box[4] - box[1], 3), round(box[5] - box[2], 3)])
        if not hub_places:
            final.append(tag)                                  # Orca's own arrange packs these
            for k in range(1, n):
                nm = (*m[:9], m[9] + (k % max(1, math.ceil(math.sqrt(n)))) * (w + GAP_MM) / u,
                      m[10] + (k // max(1, math.ceil(math.sqrt(n)))) * (d + GAP_MM) / u, m[11])
                final.append(_UUID_ATTR.sub(lambda mo: f"{mo.group(1)}{uuid.uuid4()}{mo.group(2)}", _set_transform(tag, nm)))
            continue
        # Arrange is off, so THE HUB places them, and a plate with anything hanging off the bed is never sliced. Positions are
        # world positions, so the bed is checked on the object's OWN plate: its centre less that plate's origin.
        ox, oy = plate_origin(plate_of[idx], n_plates, bed)
        cx, cy = (box[0] + box[3]) / 2, (box[1] + box[4]) / 2
        spots = lay_out(n, w, d, cx - ox, cy - oy, bed)
        if spots is None:
            fit = most_that_fit(n, w, d, cx - ox, cy - oy, bed)
            what = "this model" if n == 1 else f"{n} copies of this model"
            err = PlateTransformError(
                f"{what.capitalize()} as you have tipped, turned or sized {'it' if n == 1 else 'them'} "
                f"{'does' if n == 1 else 'do'} not fit on {bed_name}'s bed"
                + (f"; the most that fit is {fit}." if fit else "."),
                "Ask for fewer copies, a smaller size, or a different turn." if fit else "Make it smaller or turn it another way.",
                kind="does_not_fit")
            err.max_fit = fit
            raise err
        for k, (sx, sy) in enumerate(spots):
            nm = (*m[:9], m[9] + (sx + ox - cx) / u, m[10] + (sy + oy - cy) / u, m[11])
            cp = _set_transform(tag, nm)
            if k:
                cp = _UUID_ATTR.sub(lambda mo: f"{mo.group(1)}{uuid.uuid4()}{mo.group(2)}", cp)
            final.append(cp)
    new_build = bm.group(1) + "\n  " + "\n  ".join(final) + "\n " + bm.group(3)
    text = text[:bm.start()] + new_build + text[bm.end():]
    dst.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as out:
        for info, data in others:
            out.writestr(info, data)
        out.writestr(root_info, text.encode("utf-8"))
    return {"items": len(final), "sizes_mm": sizes, "keep_arrange": not rotated}
