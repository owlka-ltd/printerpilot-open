"""Copies / fill the plate: put N of a model on one plate, laid out to fit THIS printer's bed.

Orca's own ``--repetitions`` was REJECTED (exit 254) for that Bambu project at every count, with or without ``--arrange``,
so this does what worked instead: edit the 3MF.

WHAT IT DOES
* The "set" is everything on the plate now (one object, or a designer's own arrangement of several). Copy k of the set is
  the same build items moved by one shift, so the objects keep their positions relative to each other.
* Every copy points at the SAME object as the original, so each copy keeps its colour assignments, supports and
  per-object settings. Nothing about the objects is rewritten.
* A Bambu project also gets one ``<model_instance>`` per copy in ``Metadata/model_settings.config`` (the hand-made
  recipe), with unique ids.
* The sets are PACKED by ``packing.pack``: footprints as convex outlines, rotations allowed, rows nested as deep as the gap
  allows, inside the bed's edge margin and clear of every keep-out area the printer's own profile implies (excluded areas,
  the priming line, the prime tower). The requested number are taken nearest the middle. The same placements are what
  ``/v1/adapt/fits`` reports, so "Fits 9" and the plate written are one answer.
* An STL is wrapped in a minimal 3MF first, because an STL cannot hold more than one placement.

WHAT IT REFUSES, IN WORDS
Asking for more than fit is a refusal that says how many do (``max_fit``) rather than a plate that quietly overlaps or
fewer copies than asked. A file with several build plates, one we cannot measure, or one whose build list we do not
understand is refused too: copies of something we misread would come out of the printer wrong.

WHERE THE NUMBERS COME FROM. Never hard-coded: the bed is the printer's own machine profile (``printable_area`` and
``bed_exclude_area``), which is what Orca slices against. The prime tower comes from the project's own
``enable_prime_tower`` / ``prime_tower_width`` / ``wipe_tower_x`` / ``wipe_tower_y``. The tower can MOVE
(``packing.pack_beside_tower``): the file's spot is tried first, then the bed's corners, and a spot that differs is written
into the 3MF. A print that uses one filament has none (``tower.used_filaments``).

WHAT THIS DOES NOT KNOW, honestly
* Supports and brims spread past the object by an amount only a slice reveals (Owl Beacon: 9.4 mm of tree support one side
  turned a 12-up into 8). The default gap is ``DEFAULT_GAP_MM``; a brim adds its width on both sides. Anyone who knows
  better passes ``gap_mm``. If a kept layout then fails to slice, the adapt engine already retries arranged and says so.
* The prime tower is reserved at the slicer's own estimate of its size for this height and number of colours
  (``tower.footprint``); the finished one can be a little smaller.
* A set turns about Z only (never tipped over), so supports and painted colours are unchanged.

THREAT MODEL: accidents. A 3MF with a lying build transform is not defended against (same stance as ``layout.py``).
"""
from __future__ import annotations

import json
import math
import re
import shutil
import uuid
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import paths
from . import packing
from . import tower as _tower
from .layout import object_footprints
from .packing import KeepOut, Placement, UsableBed   # KeepOut: callers build beds with it
from .source import Pt, parse_polygon, read_extents

DEFAULT_GAP_MM = 8.0        # between copies; matches the 83 mm pitch of 75 mm macaroons that printed fine on the U1
MIN_EDGE_MARGIN_MM = 3.0    # between a copy and the edge of the bed
MAX_COPIES = 400            # the hat plate was 441; past this a typo is likelier than a plan
MODEL_FILE = "3D/3dmodel.model"
MODEL_SETTINGS = "Metadata/model_settings.config"
PROJECT_SETTINGS = "Metadata/project_settings.config"
MARKER = "Metadata/printerpilot_copies.json"     # says "these were laid out on purpose": the slicer must not rearrange them
_SLICED = re.compile(r"^Metadata/plate_\d+\.gcode(\.md5)?$")

Rect = tuple[float, float, float, float]          # x0, y0, x1, y1


class CopiesError(Exception):
    """A refusal. ``reason`` is one plain sentence the screen can show as is; ``fix`` says what to do next."""

    def __init__(self, reason: str, fix: str = "", **extra: Any):
        super().__init__(reason)
        self.reason, self.fix, self.extra = reason, fix, extra


# The printer's plate as the slicer sees it, with everything copies must keep clear of (packing.UsableBed). Kept under
# this name because the route, the engine and the tests all build one: ``Bed(poly, keep_out, name)``.
Bed = UsableBed


@dataclass
class CopyPlan:
    requested: int | None            # None = "as many as fit"
    placed: int
    max_fit: int
    set_size: tuple[float, float]    # footprint of one set, mm, as the source has it (unturned)
    gap_mm: float
    margin_mm: float
    placements: list[Placement]      # where each copy's set goes, and how far it is turned, front row first
    centre: Pt                       # the set's centre in the source's coordinates (what a placement moves and turns)
    reserved: list[str]              # what was kept clear, in words ("the prime tower", "the priming line ...")
    objects_per_set: int
    bed: UsableBed | None = None
    scale: float = 1.0               # the size asked for, as a factor of the file's own (1 = as authored)
    out_of_reach: bool = False       # one that falls over cannot reach the next (``_out_of_reach``)
    could_topple: bool = False       # taller than its narrow side, and close enough to knock the next one over
    tower_at: Pt | None = None       # wipe_tower_x / y to write, when the file's own would not do

    def to_dict(self) -> dict[str, Any]:
        return {"requested": self.requested, "placed": self.placed, "max_fit": self.max_fit,
                "set_size_mm": [round(self.set_size[0], 1), round(self.set_size[1], 1)], "gap_mm": self.gap_mm,
                "edge_margin_mm": self.margin_mm, "kept_clear": self.reserved,
                "objects_per_copy": self.objects_per_set, "scale": self.scale,
                "layout": [p.to_dict() for p in self.placements],
                "bed": self.bed.to_dict() if self.bed is not None else None}


# ---------------------------------------------------------------------------------------------- bed and reserves
def _first(v: Any) -> Any:
    return v[0] if isinstance(v, list) and v else v


def _num(v: Any, default: float = 0.0) -> float:
    try:
        return float(_first(v))
    except (TypeError, ValueError):
        return default


def bed_from_settings(machine: dict[str, Any], name: str = "your printer") -> Bed | None:
    """The usable plate from a machine profile's settings (``printable_area``, ``bed_exclude_area``, the priming line in
    ``machine_start_gcode``, the wrap-check corner when it is on), or None when it has no usable plate. None is the
    honest answer: a plate guessed from nothing makes everything look like it fits."""
    return packing.usable_bed(machine, name=name)


def bed_from_size(width: float, depth: float, name: str = "your printer") -> Bed:
    """A plain rectangle, for a printer whose profile is missing but whose size is known (catalogue or the printer)."""
    return UsableBed([(0.0, 0.0), (width, 0.0), (width, depth), (0.0, depth)], [], name)


def _spread(cfg: dict[str, Any] | None) -> tuple[float, float]:
    """(extra gap between copies, extra edge margin) for a brim or a skirt the project asks for."""
    if not cfg:
        return 0.0, 0.0
    gap = margin = 0.0
    if str(_first(cfg.get("brim_type")) or "no_brim") not in ("no_brim", "none", ""):
        gap += 2 * _num(cfg.get("brim_width"))
        margin = max(margin, _num(cfg.get("brim_width")))
    loops = _num(cfg.get("skirt_loops"))
    if loops > 0:
        reach = _num(cfg.get("skirt_distance")) + 0.5 * loops
        margin = max(margin, reach)
        if str(_first(cfg.get("skirt_type")) or "") == "perobject":
            gap += 2 * reach
    return gap, margin


# ---------------------------------------------------------------------------------------------- reading the model
@dataclass
class _Source:
    kind: str                                   # "3mf" | "stl"
    footprints: list[list[Pt]]                  # one hull per build item, as placed
    box: Rect                                   # union of the footprints
    stl_triangles: list[Any] | None = None
    laid_flat: str | None = None                # set when an STL modelled on its edge was turned flat (see ``lay_flat``)
    used: set[int] | None = None                # the filaments it prints in; one = no prime tower; None = cannot tell
    height: float | None = None                 # the tallest object, mm: a prime tower grows with it

SLAB_RATIO = 0.2        # an STL is a "slab" when its thinnest side is at most this fraction of the next-thinnest


def lay_flat(tris: Any) -> str | None:
    """Turn an STL that was modelled standing ON EDGE flat onto the plate, in place; return the note, or None if untouched.

    Why: an STL has no "up". The Printables 200 mm Skadis pegboard (model 73926) is modelled upright, 200 x 3 mm on the floor
    and 200 mm tall, so the footprint was a 200 x 3 mm strip and "how many fit" said 29 on a 270 mm bed (and the 360 mm one
    said it was 360 mm tall). A flat board is printed flat.

    THE RULE, kept narrow on purpose: only a SLAB (thinnest side at most ``SLAB_RATIO`` of the middle side) whose thinnest
    side is X or Y is turned, so that side becomes the height. A pen, a ball, a vase, a part already flat (thinnest side is Z)
    and anything chunky are left exactly as authored. The turn is a pure rotation (never a mirror). 3MF files are not
    touched: their placement is the author's decision and the slicer saved it.

    THREAT MODEL: accidents. A tall thin fin deliberately modelled upright to be printed on edge is turned flat too;
    that is the accepted cost, as such a part is rare and a count of copies on edge is not what anyone wants."""
    xyz = getattr(tris, "xyz", None)
    if xyz is None or len(xyz) < 9:
        return None
    ext = [max(xyz[a::3]) - min(xyz[a::3]) for a in range(3)]
    thin = min(range(3), key=lambda a: ext[a])
    if thin == 2:
        return None
    mid = sorted(ext)[1]
    if mid <= 0 or ext[thin] > SLAB_RATIO * mid:
        return None
    from array import array
    out = array("d", bytes(8 * len(xyz)))
    # cyclic axis moves (rotations): thin Y -> (x, y, z) = (old z, old x, old y); thin X -> (old y, old z, old x)
    src = (2, 0, 1) if thin == 1 else (1, 2, 0)
    for new_axis, old_axis in enumerate(src):
        out[new_axis::3] = xyz[old_axis::3]
    tris.xyz = out
    return (f"The file stands the {ext[thin]:g} mm thick side upright, so it was turned flat "
            f"({max(ext):g} x {mid:g} x {ext[thin]:g} mm).")


def _read_source(path: Path) -> _Source:
    ext = path.suffix.lower()
    if ext == ".stl":
        from ..preview3mf import PreviewError, read_stl_triangles
        try:
            tris = read_stl_triangles(path)
        except PreviewError as e:
            raise CopiesError(e.reason if hasattr(e, "reason") else str(e), "Check the file opens in your slicer.") from None
        note = lay_flat(tris)
        xs = [v[0] for t in tris for v in t[:3]]
        ys = [v[1] for t in tris for v in t[:3]]
        box = (min(xs), min(ys), max(xs), max(ys))
        pts = [(v[0], v[1]) for t in tris for v in t[:3]]
        hull = packing.convex_hull(pts)            # the real outline: a round STL is not its bounding square
        zs = tris.xyz[2::3]
        return _Source("stl", [hull], box, tris, note, height=max(zs) - min(zs))
    if ext != ".3mf":
        raise CopiesError(f"{path.name} is not a 3MF or STL, so I cannot make copies of it.",
                          "Copies need the model itself. A sliced G-code file has no model in it.")
    got = object_footprints(path)
    if got is None:
        raise CopiesError("I could not measure where the objects in this file sit, so I cannot lay out copies of it.",
                          "Open it in your slicer and save it again, then try once more.")
    hulls, plates = got
    if plates > 1:
        raise CopiesError(f"This file has {plates} build plates. I will not guess which one to multiply.",
                          "Keep just the plate you want and try again.")
    xs = [p[0] for h in hulls for p in h]
    ys = [p[1] for h in hulls for p in h]
    if not xs:
        raise CopiesError("There is nothing on this plate to copy.")
    used = _tower.used_filaments(path)
    # The height only matters for the size of a tower, and reading it is a second walk of a big file: skip it for one colour.
    ext = read_extents(path) if used is None or len(used) > 1 else None
    return _Source("3mf", hulls, (min(xs), min(ys), max(xs), max(ys)), used=used, height=ext.tallest_mm if ext else None)


def _project_settings(path: Path) -> dict[str, Any] | None:
    if path.suffix.lower() != ".3mf":
        return None
    try:
        with zipfile.ZipFile(path) as z:
            return json.loads(z.read(PROJECT_SETTINGS))
    except (OSError, KeyError, ValueError, zipfile.BadZipFile):
        return None


# ---------------------------------------------------------------------------------------------- the plan
def footprint_of(src: "_Source", scale: float = 1.0) -> tuple[list[Pt], Pt]:
    """The set's outline seen from above, centred on its own middle, and that middle in the source's coordinates."""
    cx, cy = (src.box[0] + src.box[2]) / 2.0, (src.box[1] + src.box[3]) / 2.0
    pts = [((x - cx) * scale, (y - cy) * scale) for h in src.footprints for x, y in h]
    return packing.convex_hull(pts), (cx, cy)


def spacing(cfg: dict[str, Any] | None, gap_mm: float | None) -> tuple[float, float]:
    """(gap between copies, edge margin) for a project: the default or asked-for gap, widened for a brim or skirt."""
    extra_gap, extra_margin = _spread(cfg)
    gap = (DEFAULT_GAP_MM if gap_mm is None else float(gap_mm)) + extra_gap
    if gap < 0:
        raise CopiesError("The space between copies cannot be negative.")
    return gap, max(MIN_EDGE_MARGIN_MM, extra_margin + 1.0)


def tower_for(src: "_Source", cfg: dict[str, Any] | None, scale: float = 1.0) -> Rect | None:
    """The prime tower THIS print builds at ``scale``, where the file puts it, or None (switched off, or one colour)."""
    listed = (cfg or {}).get("filament_colour")
    if not isinstance(listed, list) or len(listed) < 2:
        return None                              # one filament loaded, whatever the model asks for
    featured = _tower.featured(cfg or {})        # the settings the slice will use may not be the file's own
    n = None if src.used is None or featured is None else len(src.used | featured)
    return packing.tower_rect(cfg, filaments=n, height=None if src.height is None else src.height * scale)


def pack_for(src: "_Source", bed: Bed, cfg: dict[str, Any] | None, *, gap: float, margin: float,
             scale: float) -> tuple[list[Placement], Bed, Rect | None]:
    """The one packing behind "how many fit", the size table and the plate that is written (``pack_beside_tower``)."""
    outline, _centre = footprint_of(src, scale)
    return packing.pack_beside_tower(outline, bed, tower_for(src, cfg, scale), gap=gap, margin=margin, limit=MAX_COPIES,
                                     edge=packing.tower_edge(bed, cfg))


def why_none(src: "_Source", bed: Bed, cfg: dict[str, Any] | None, *, gap: float, margin: float, scale: float,
             lead: str = "Not even one fits") -> str:
    """Why not even one copy fits ``bed``, naming the thing that is really in the way."""
    outline, _centre = footprint_of(src, scale)
    x0, y0, x1, y1 = packing.bbox(outline)
    bw, bd = bed.size
    one = f"one copy is {x1 - x0:.0f} x {y1 - y0:.0f} mm"
    size = f"{bed.name}'s bed is {bw:g} x {bd:g} mm"
    tower = tower_for(src, cfg, scale)
    if tower is not None and packing.pack(outline, bed, gap=gap, margin=margin, limit=1):
        return (f"{lead}: {one}, which goes on {bed.name}'s {bw:g} x {bd:g} mm bed by itself, but that leaves "
                f"nowhere for the {tower[2] - tower[0]:.0f} x {tower[3] - tower[1]:.0f} mm prime tower a multi-colour "
                "print needs.")
    bare = UsableBed(bed.poly, [], bed.name)
    if bed.keep_out and packing.pack(outline, bare, gap=gap, margin=margin, limit=1):
        kept = " and ".join(dict.fromkeys(k.what for k in bed.keep_out))
        return f"{lead}: {one}, and {size}, but not once {kept} is kept clear."
    return f"{lead}: {one} with {gap:g} mm around it, and {size}."


KEEP_FOLDERS = 20


def new_folder() -> Path:
    """A path for one new plate of copies, under the hub's own data. The oldest go when there are more than KEEP_FOLDERS."""
    d = paths.data_dir() / "copies"
    d.mkdir(parents=True, exist_ok=True)
    old = sorted((p for p in d.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime)
    for p in old[:max(0, len(old) - KEEP_FOLDERS)]:
        shutil.rmtree(p, ignore_errors=True)
    return d / uuid.uuid4().hex[:12]


EDGE_KEEP_MM = 30.0       # tall copies stay this far in from the edge when there is room: a bed grips least at its rim


def _topples(p: Path, src: "_Source") -> float | None:
    """The model's height when it is taller than its narrow side (one could come loose and fall over), else None."""
    height = src.height
    if height is None:
        ext = read_extents(p) if src.kind == "3mf" else None
        height = ext.tallest_mm if ext else None
    return height if height and height > min(src.box[2] - src.box[0], src.box[3] - src.box[1]) else None


def _out_of_reach(height: float, src: "_Source", bed: Bed, cfg: dict[str, Any] | None, count: int, *, margin: float,
                  scale: float) -> tuple[float, tuple[list[Placement], Bed, Rect | None]] | None:
    """The wide layout for copies that could FALL OVER, or None when it does not fit. The gap is the copy's own height, so one that comes loose and topples cannot reach the next.
    First kept in from the edge, then right up to it."""
    gap = math.ceil(height * scale) + _spread(cfg)[0]
    for edge in dict.fromkeys((max(EDGE_KEEP_MM, margin), margin)):
        packed = pack_for(src, bed, cfg, gap=gap, margin=edge, scale=scale)
        if len(packed[0]) >= count:
            return gap, packed
    return None


def plan_copies(path: str | Path, bed: Bed, count: int | None, *, cfg: dict[str, Any] | None = None,
                gap_mm: float | None = None, source: _Source | None = None, scale: float = 1.0) -> CopyPlan:
    """Work out where ``count`` copies (None = as many as fit) go. Raises ``CopiesError`` when they cannot.

    ``cfg`` is the project's settings (prime tower, brim, skirt); read from the file itself when not given. With no
    ``gap_mm`` asked for, copies that could fall over go out of each other's reach when the plate has room for that."""
    p = Path(path)
    if count is not None and (isinstance(count, bool) or not isinstance(count, int) or count < 1):
        raise CopiesError("The number of copies has to be a whole number, one or more.")
    if count is not None and count > MAX_COPIES:
        raise CopiesError(f"{count} copies is more than I will lay out at once ({MAX_COPIES}).",
                          "Ask for fewer, or use fill the plate.")
    if not bed.poly:
        raise CopiesError(f"I do not know the shape of {bed.name}'s bed, so I cannot say how many fit.",
                          "Update the hub or add the printer's bed size, then try again.")
    src = source or _read_source(p)
    cfg = cfg if cfg is not None else _project_settings(p)
    if isinstance(scale, bool) or not isinstance(scale, (int, float)) or not 0.05 <= scale <= 20:
        raise CopiesError("The size has to be a factor between 0.05 and 20 (1 is the file's own size).")
    gap, margin = spacing(cfg, gap_mm)
    w, d = (src.box[2] - src.box[0]) * scale, (src.box[3] - src.box[1]) * scale
    _outline, centre = footprint_of(src, scale)
    places, here, tower = pack_for(src, bed, cfg, gap=gap, margin=margin, scale=scale)
    reserved = list(dict.fromkeys(k.what for k in here.keep_out))
    n_obj = len(src.footprints)
    bw, bd = bed.size
    one = f"one copy is {w:.0f} x {d:.0f} mm"
    if not places:
        raise CopiesError(why_none(src, bed, cfg, gap=gap, margin=margin, scale=scale, lead="Not even one copy fits"),
                          "Print a smaller model, or scale it down.", max_fit=0, set_size_mm=[round(w, 1), round(d, 1)])
    if count is not None and count > len(places):
        raise CopiesError(
            f"Only {len(places)} of the {count} copies fit on {bed.name}'s {bw:g} x {bd:g} mm bed: {one}, "
            f"with {gap:g} mm between them" + (f" and {' and '.join(reserved)} kept clear" if reserved else "") + ".",
            f"Ask for {len(places)} or fewer, or use fill the plate.",
            max_fit=len(places), set_size_mm=[round(w, 1), round(d, 1)], gap_mm=gap)
    max_fit = len(places)
    tall = _topples(p, src) if gap_mm is None and len(places) > 1 and count != 1 else None
    apart = _out_of_reach(tall, src, bed, cfg, count, margin=margin, scale=scale) if tall and count is not None else None
    if apart is not None:
        gap, (places, here, tower) = apart
        reserved = list(dict.fromkeys(k.what for k in here.keep_out))
    chosen = packing.nearest_middle(places, count if count is not None else len(places))
    plan = CopyPlan(count, len(chosen), max_fit, (w, d), gap, margin, chosen, centre, reserved, n_obj, here, float(scale),
                    out_of_reach=apart is not None, could_topple=tall is not None and apart is None)
    # THE FILE MUST SAY WHERE THE TOWER WENT, or a slicer builds it where the source file had it, through a copy. Written
    # when it moved, and when the file names no spot at all (the slicer's own default is not where we reserved it).
    own = tower_for(src, cfg, scale)
    if tower is not None and own is not None and (tower != own or "wipe_tower_x" not in cfg or "wipe_tower_y" not in cfg):
        x = _tower.number(cfg.get("wipe_tower_x"), _tower.DEFAULT_AT[0])
        y = _tower.number(cfg.get("wipe_tower_y"), _tower.DEFAULT_AT[1])
        plan.tower_at = (round(x + tower[0] - own[0], 3), round(y + tower[1] - own[1], 3))
    return plan


# ---------------------------------------------------------------------------------------------- writing the file
_ITEM = re.compile(r"<item\b[^>]*/>")
_ITEM_OPEN = re.compile(r"<item\b[^>]*[^/]>")
_BUILD = re.compile(r"(<build\b[^>]*>)(.*?)(</build>)", re.S)
_TRANSFORM = re.compile(r'\btransform="([^"]*)"')
_UUID = re.compile(r'\b((?:p:)?UUID)="([^"]*)"')
_OBJECTID = re.compile(r'\bobjectid="([^"]*)"')
_NS = uuid.UUID("5d1e6d3a-9a54-4a4e-8c32-3d7a1a0c2f11")


def _place_matrix(v: list[float], pl: Placement, centre: Pt, scale: float = 1.0) -> list[float]:
    """A 3MF build transform (row-vector convention, x' = x*m0 + y*m3 + z*m6 + m9) turned by ``pl.angle`` about the
    set's ``centre`` and moved so that centre lands on (pl.x, pl.y). Z only changes with ``scale`` (the whole item, height
    included, grows or shrinks about the plate's origin, so a part that sat on the bed still sits on it). Copies only ever
    turn flat."""
    a = math.radians(pl.angle)
    c, s = math.cos(a), math.sin(a)
    out = list(v)
    for r in (0, 3, 6):                           # each row of the 3x3 part times the turn
        x, y = v[r], v[r + 1]
        out[r], out[r + 1] = x * c - y * s, x * s + y * c
    u, w = v[9] - centre[0], v[10] - centre[1]
    out[9], out[10] = (u * c - w * s) * scale + pl.x, (u * s + w * c) * scale + pl.y
    if scale != 1.0:
        for i in (0, 1, 2, 3, 4, 5, 6, 7, 8, 11):
            out[i] *= scale
    return out


def _place_item(text: str, pl: Placement, centre: Pt, k: int, scale: float = 1.0) -> str:
    m = _TRANSFORM.search(text)
    if m:
        v = [float(x) for x in m.group(1).split()]
        if len(v) != 12:
            raise CopiesError("A part of this file has a placement I do not understand, so I cannot copy it.")
    else:
        v = [1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0]
    v = _place_matrix(v, pl, centre, scale)
    new = 'transform="' + " ".join(f"{0.0 if abs(x) < 1e-12 else x:.9g}" for x in v) + '"'
    text = _TRANSFORM.sub(lambda _m: new, text, count=1) if m else text.replace("/>", f" {new}/>", 1)
    if k:
        text = _UUID.sub(lambda mm: f'{mm.group(1)}="{uuid.uuid5(_NS, mm.group(2) + "#" + str(k))}"', text)
    return text


def _build_block(model_xml: str) -> tuple[re.Match, list[str]]:
    m = _BUILD.search(model_xml)
    if not m:
        raise CopiesError("This file lists nothing to print, so there is nothing to copy.")
    if _ITEM_OPEN.search(m.group(2)):
        raise CopiesError("This file describes its parts in a way I cannot copy safely.",
                          "Open it in your slicer and save it again, then try once more.")
    items = _ITEM.findall(m.group(2))
    if not items:
        raise CopiesError("This file lists nothing to print, so there is nothing to copy.")
    return m, items


def _copy_model_xml(model_xml: str, plan: CopyPlan, items_expected: int) -> tuple[str, list[str]]:
    """The build list with ``plan.placed`` sets of items. -> (xml, object id of every new item in order)."""
    m, items = _build_block(model_xml)
    if len(items) != items_expected:
        raise CopiesError("This file's parts do not match what I measured, so I will not copy it.")
    out: list[str] = []
    ids: list[str] = []
    for k, pl in enumerate(plan.placements):
        for it in items:
            out.append(_place_item(it, pl, plan.centre, k, plan.scale))
            ids.append((_OBJECTID.search(it) or [None, ""])[1])
    body = m.group(2)
    first = body.index(items[0])
    indent = body[:first]
    block = m.group(1) + indent + ("\n" + indent.lstrip("\n")).join(out) + "\n " + m.group(3)
    return model_xml[:m.start()] + block + model_xml[m.end():], ids


_INSTANCE = re.compile(r"<model_instance>.*?</model_instance>", re.S)


def _copy_model_settings(text: str, ids: list[str], per_set: int) -> str:
    """One <model_instance> per item. No plate section (a plain 3MF): left alone, Orca works it out."""
    insts = list(_INSTANCE.finditer(text))
    if not insts:
        return text
    old_ident = [int(m.group(1)) for i in insts if (m := re.search(r'key="identify_id" value="(\d+)"', i.group(0)))]
    nxt = (max(old_ident) if old_ident else 0) + 1
    seen: dict[str, int] = {}
    blocks: list[str] = []
    for i, oid in enumerate(ids):
        inst = seen.get(oid, 0)
        seen[oid] = inst + 1
        if i < per_set and len(old_ident) == per_set:
            ident = old_ident[i]
        else:
            ident, nxt = nxt, nxt + 1
        blocks.append("<model_instance>\n"
                      f'      <metadata key="object_id" value="{oid}" />\n'
                      f'      <metadata key="instance_id" value="{inst}" />\n'
                      f'      <metadata key="identify_id" value="{ident}" />\n'
                      "    </model_instance>")
    head, tail = insts[0].start(), insts[-1].end()
    return text[:head] + "\n    ".join(blocks) + text[tail:]


def is_laid_out(path: str | Path) -> bool:
    """Was this 3MF written by ``make_copies``? Then its positions are a decision and a slice keeps them."""
    try:
        with zipfile.ZipFile(path) as z:
            return MARKER in z.namelist()
    except (OSError, zipfile.BadZipFile):
        return False


def _marker(plan: CopyPlan) -> str:
    return json.dumps({"copies": plan.placed, "set_size_mm": [round(plan.set_size[0], 1), round(plan.set_size[1], 1)],
                       "gap_mm": plan.gap_mm, "scale": plan.scale}, indent=1)


def _move_tower(raw: bytes, at: Pt) -> bytes:
    """Project settings with the prime tower at ``at``; every other setting as it was."""
    cfg = json.loads(raw)
    for key, v in zip(("wipe_tower_x", "wipe_tower_y"), at):
        cfg[key] = [f"{v:g}"] if isinstance(cfg.get(key, []), list) else f"{v:g}"
    return json.dumps(cfg, indent=4, ensure_ascii=False).encode("utf-8")


def _state_the_bed(raw: bytes, bed: UsableBed | None) -> bytes:
    """The project's settings with THIS printer's plate as ``printable_area``.

    ORCA SHIFTS EVERY OBJECT when the project's own plate is another size than the printer's: by half the difference, to keep
    the middle in the middle. The copies are laid out for this printer already, so 20 fidgets from an A1 project (256 mm)
    landed 122 mm off, in the back corner of the SV08 Max (500 mm), and a full plate would have hung over the edge."""
    area = (bed.printable or bed.poly) if bed is not None else None
    try:
        cfg = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return raw
    if not area or not isinstance(cfg, dict):
        return raw
    cfg["printable_area"] = [f"{x:g}x{y:g}" for x, y in area]
    return json.dumps(cfg, indent=4, ensure_ascii=False).encode("utf-8")


def _write_3mf(src: Path, dst: Path, plan: CopyPlan, n_items: int) -> None:
    tmp = dst.with_suffix(dst.suffix + ".tmp")
    try:
        with zipfile.ZipFile(src) as zin:
            names = zin.namelist()
            if MODEL_FILE not in names:
                raise CopiesError("This 3MF has no model list I recognise, so I cannot copy it.")
            xml, ids = _copy_model_xml(zin.read(MODEL_FILE).decode("utf-8"), plan, n_items)
            settings = (_copy_model_settings(zin.read(MODEL_SETTINGS).decode("utf-8"), ids, n_items)
                        if MODEL_SETTINGS in names else None)
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as out:
                for info in zin.infolist():
                    name = info.filename
                    if _SLICED.match(name) or name == MARKER:
                        continue                   # a finished slice of ONE copy is wrong for the plate
                    if name == MODEL_FILE:
                        out.writestr(info, xml.encode("utf-8"))
                    elif name == MODEL_SETTINGS and settings is not None:
                        out.writestr(info, settings.encode("utf-8"))
                    elif name == PROJECT_SETTINGS:
                        raw = zin.read(name)
                        out.writestr(info, _state_the_bed(
                            _move_tower(raw, plan.tower_at) if plan.tower_at is not None else raw, plan.bed))
                    else:                          # everything else byte for byte, streamed (one object file is 190 MB)
                        with zin.open(info) as fi, out.open(info, "w", force_zip64=True) as fo:
                            shutil.copyfileobj(fi, fo, 1 << 20)
                out.writestr(MARKER, _marker(plan))
        tmp.replace(dst)
    finally:
        tmp.unlink(missing_ok=True)


# ---------------------------------------------------------------------------------------------- STL -> 3MF
_CONTENT_TYPES = ('<?xml version="1.0" encoding="UTF-8"?>\n'
                  '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\n'
                  ' <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>\n'
                  ' <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>\n'
                  '</Types>')
_ROOT_RELS = ('<?xml version="1.0" encoding="UTF-8"?>\n'
              '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
              ' <Relationship Target="/3D/3dmodel.model" Id="rel-1" '
              'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>\n</Relationships>')


def _write_stl_as_3mf(src: _Source, dst: Path, plan: CopyPlan, name: str) -> None:
    """One mesh object, ``plan.placed`` build items. The mesh sits with its lowest point on the plate."""
    tris = src.stl_triangles or []
    index: dict[tuple[float, float, float], int] = {}
    verts: list[tuple[float, float, float]] = []
    faces: list[tuple[int, int, int]] = []
    zmin = min(v[2] for t in tris for v in t[:3])
    for t in tris:
        f = []
        for v in t[:3]:
            key = (round(v[0], 5), round(v[1], 5), round(v[2] - zmin, 5))
            i = index.get(key)
            if i is None:
                i = index[key] = len(verts)
                verts.append(key)
            f.append(i)
        if len(set(f)) == 3:
            faces.append((f[0], f[1], f[2]))
    # The mesh keeps the STL's own X/Y (only Z is dropped onto the plate), so the source centre is the turning point.
    def tf(pl: Placement) -> str:
        v = _place_matrix([1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0], pl, plan.centre, plan.scale)
        return " ".join(f"{0.0 if abs(x) < 1e-12 else x:.9g}" for x in v)
    items = [f'  <item objectid="1" transform="{tf(pl)}" printable="1"/>' for pl in plan.placements]
    xml = ('<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" xml:lang="en-US" '
           'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">\n'
           ' <metadata name="Application">PrinterPilot</metadata>\n'
           f' <metadata name="Title">{re.sub(r"[^A-Za-z0-9 _.-]", "", name)}</metadata>\n'
           ' <resources>\n  <object id="1" type="model"><mesh><vertices>\n'
           + "".join(f'   <vertex x="{x:.6g}" y="{y:.6g}" z="{z:.6g}"/>\n' for x, y, z in verts)
           + '  </vertices><triangles>\n'
           + "".join(f'   <triangle v1="{a}" v2="{b}" v3="{c}"/>\n' for a, b, c in faces)
           + '  </triangles></mesh></object>\n </resources>\n <build>\n' + "\n".join(items) + '\n </build>\n</model>\n')
    tmp = dst.with_suffix(dst.suffix + ".tmp")
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("[Content_Types].xml", _CONTENT_TYPES)
            z.writestr("_rels/.rels", _ROOT_RELS)
            z.writestr(MODEL_FILE, xml)
            z.writestr(MARKER, _marker(plan))
        tmp.replace(dst)
    finally:
        tmp.unlink(missing_ok=True)


# ---------------------------------------------------------------------------------------------- the one entry point
def _sentence(plan: CopyPlan, bed: Bed, wanted_fill: bool) -> str:
    n = plan.placed
    w, d = plan.set_size
    bw, bd = bed.size
    head = (f"{n} {'copy' if n == 1 else 'copies'} on {bed.name}'s {bw:g} x {bd:g} mm bed" if not wanted_fill
            else f"Filled the plate: {n} {'copy' if n == 1 else 'copies'} fit on {bed.name}'s {bw:g} x {bd:g} mm bed")
    tail = f" Each is {w:.0f} x {d:.0f} mm" + (f" (at {plan.scale * 100:.0f}% size)" if plan.scale != 1.0 else "") \
        + f" with {plan.gap_mm:g} mm between them" + (", so one that falls over cannot reach the next." if plan.out_of_reach else ".")
    if plan.could_topple:
        tail += " They are tall and close together, so one that comes loose could knock over the next; fewer on the plate can stand further apart."
    if plan.reserved:
        tail += f" I kept {' and '.join(plan.reserved)} clear."
    return head + "." + tail


def make_copies(src: str | Path, dst: str | Path, bed: Bed, count: int | None, *, cfg: dict[str, Any] | None = None,
                gap_mm: float | None = None, scale: float = 1.0) -> dict[str, Any]:
    """Write ``dst`` (a 3MF) holding ``count`` copies of what is on ``src``'s plate, or as many as fit when ``count`` is
    None. Raises ``CopiesError`` (nothing written) when they do not fit. -> the answer the route returns.

    The model is not sliced and not previewed here: the caller shows the plate and the customer decides about slicing."""
    s, d = Path(src), Path(dst)
    source = _read_source(s)
    plan = plan_copies(s, bed, count, cfg=cfg, gap_mm=gap_mm, source=source, scale=scale)
    d.parent.mkdir(parents=True, exist_ok=True)
    if source.kind == "stl":
        _write_stl_as_3mf(source, d, plan, s.stem)
    else:
        _write_3mf(s, d, plan, len(source.footprints))
    out = plan.to_dict()
    out.update({"ok": True, "path": str(d), "bed_mm": list(bed.size), "headline": _sentence(plan, bed, count is None),
                "filled": count is None})
    return out
