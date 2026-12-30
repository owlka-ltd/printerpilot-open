"""Make the prime tower really happen, where there is room for it.

THE FAILURE. The hub asked for a tower (``enable_prime_tower = 1``) and no same-material multi-colour print ever got one,
on the U1, the A1 or the H3C. Both slicers' COMMAND LINES switch the tower off, whatever the settings say, when every
filament preset they load has the same NAME (OrcaSlicer 2.5.1 ``src/OrcaSlicer.cpp:2540, 4328``; Bambu Studio 02.09.01.70
``src/BambuStudio.cpp:2908, 4594``): they take one name to mean one filament. Four spools of the same PLA are four files
with one name. On the A1 a colour change then purged about 4 mm of filament instead of about 46: colour bleed.

THE CURE, measured on three printers. The temporary preset files get names of their own ("... #1",
"... #2"), and ``--filament-settings-id`` puts the real names back last, so the finished G-code and 3MF name the presets
exactly as before. The purge volumes, colours and filament codes are untouched. (``--filament-colour`` also lifts the
switch-off, but it makes the slicer work out its own purge volumes, and it is refused for a colour OBJ.)

WHO DECIDES THERE IS A TOWER. The setting ``enable_prime_tower`` (the vendors ship it on for all three printers) and the
colours really used (``adapt.tower.used_filaments``). Off, or one colour, means nothing here runs. Printing one object at a
time has no tower in either slicer; that is said.

WHERE IT STANDS. Neither slicer keeps it off the model: they warn and print a tower through it. So ``plan`` finds a spot on
the bed, clear of the parts and of the printer's own no-go areas, trying the file's or the customer's spot first, and writes
it into the process settings. When the slicer lays the plate out itself, it keeps this spot and packs the parts round it, provided
the parts start on the plate (``on_the_plate``).
No room anywhere is a REFUSAL before slicing, in words, never a tower quietly dropped.

WHAT IT DOES NOT DO. A file with several plates keeps its own tower positions. A loose model (STL, OBJ, STEP) is not
touched: the switch-off above only happens to projects.

THREAT MODEL: accidents.
"""
from __future__ import annotations

import json
import logging
import math
import re
import shutil
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..adapt import copies, layout, packing
from ..adapt import tower as T
from ..adapt.source import read_extents, read_project_settings

log = logging.getLogger(__name__)

NO_ROOM = "no_room_for_tower"
CELL_MM = 1.0
CLEARANCES_MM = (8.0, 3.0)       # from the tower's brim to the nearest part: comfortable first, then the least
EDGE_MM = 3.0
MAX_CELLS = 4_000_000
Rect = packing.Rect


@dataclass
class Plan:
    """``expected``: this print will have a tower. ``at``: ``wipe_tower_x`` / ``y`` to use, None = leave it to the file.
    ``refusal``: there is no room, in one plain sentence with what to do."""
    expected: bool = False
    at: tuple[float, float] | None = None
    size: tuple[float, float] | None = None
    notes: list[str] = field(default_factory=list)
    refusal: str | None = None


# ---------------------------------------------------------------------------------------------- free space
class _Room:
    """The bed as 1 mm cells, each free or taken, and the question "can this rectangle stand here?" for every place at
    once. A cell a shape touches at all counts as taken."""

    def __init__(self, bed: packing.UsableBed):
        import numpy as np
        self.np = np
        x0, y0, x1, y1 = bed.box
        self.x0, self.y0 = x0, y0
        self.nx, self.ny = max(1, math.floor((x1 - x0) / CELL_MM + 1e-6)), max(1, math.floor((y1 - y0) / CELL_MM + 1e-6))
        if self.nx * self.ny > MAX_CELLS:
            raise ValueError("bed too big to search")
        self.taken = np.zeros((self.nx, self.ny), dtype=bool)
        if not bed.is_rect:                      # a round bed: cells not wholly on it are taken
            self.taken = ~self._cells(packing.convex_hull(bed.poly), -1.0)
        for k in bed.keep_out:
            self.take(packing.dilate(packing.convex_hull(k.poly),
                                     packing.KEEP_OUT_CLEARANCE_MM if k.clearance is None else k.clearance))

    def _cells(self, poly: packing.Poly, side: float) -> Any:
        """Cells touching the convex ``poly`` (side 1), or wholly inside it (side -1)."""
        np = self.np
        cx = self.x0 + (np.arange(self.nx) + 0.5)[:, None] * CELL_MM
        cy = self.y0 + (np.arange(self.ny) + 0.5)[None, :] * CELL_MM
        ok = np.ones((self.nx, self.ny), dtype=bool)
        for i in range(len(poly)):
            (ax, ay), (bx, by) = poly[i], poly[(i + 1) % len(poly)]
            ex, ey = bx - ax, by - ay
            reach = side * (abs(ex) + abs(ey)) * CELL_MM / 2 - 1e-9 * side
            ok &= ex * (cy - ay) - ey * (cx - ax) > -reach
        if side > 0:                             # a long thin sliver passes every edge test well past its ends
            x0, y0, x1, y1 = packing.bbox(poly)
            h = CELL_MM / 2
            ok &= (cx > x0 - h) & (cx < x1 + h) & (cy > y0 - h) & (cy < y1 + h)
        return ok

    def take(self, poly: packing.Poly) -> None:
        if len(poly) >= 3:
            self.taken |= self._cells(poly, 1.0)

    def take_triangles(self, xy: Any) -> bool:
        """The triangles' real shadow (n x 3 x 2), for a model whose outline has room inside it. False if too fine."""
        np = self.np
        for _ in range(12):
            if len(xy) > 6_000_000:
                return False
            edge = np.abs(xy - np.roll(xy, 1, axis=1)).max(axis=(1, 2))
            small = xy[edge <= CELL_MM]
            if len(small):
                p = small.reshape(-1, 2)
                i = np.floor((p[:, 0] - self.x0) / CELL_MM).astype(int)
                j = np.floor((p[:, 1] - self.y0) / CELL_MM).astype(int)
                on = (i >= 0) & (i < self.nx) & (j >= 0) & (j < self.ny)
                self.taken[i[on], j[on]] = True
            xy = xy[edge > CELL_MM]
            if not len(xy):
                return True
            a, b, c = xy[:, 0], xy[:, 1], xy[:, 2]
            ab, bc, ca = (a + b) / 2, (b + c) / 2, (c + a) / 2
            xy = np.concatenate([np.stack(t, axis=1) for t in ((a, ab, ca), (ab, b, bc), (ca, bc, c), (ab, bc, ca))])
        return False

    def spots(self, w: float, d: float) -> Any:
        """[i, j] true where a ``w`` x ``d`` rectangle with its low corner on cell (i, j) stands on free cells."""
        np = self.np
        a, b = math.ceil(w / CELL_MM - 1e-6), math.ceil(d / CELL_MM - 1e-6)
        if a > self.nx or b > self.ny:
            return np.zeros((0, 0), dtype=bool)
        s = np.zeros((self.nx + 1, self.ny + 1), dtype=np.int64)
        s[1:, 1:] = self.taken.cumsum(axis=0).cumsum(axis=1)
        return (s[a:, b:] - s[:-a, b:] - s[a:, :-b] + s[:-a, :-b]) == 0

    def holds(self, r: Rect) -> bool:
        """Is this exact rectangle on the bed and on free cells?"""
        i0, j0 = math.floor((r[0] - self.x0) / CELL_MM + 1e-6), math.floor((r[1] - self.y0) / CELL_MM + 1e-6)
        i1, j1 = math.ceil((r[2] - self.x0) / CELL_MM - 1e-6), math.ceil((r[3] - self.y0) / CELL_MM - 1e-6)
        return i0 >= 0 and j0 >= 0 and i1 <= self.nx and j1 <= self.ny and not self.taken[i0:i1, j0:j1].any()


def _nearest(room: _Room, w: float, d: float, own: Rect, gap: float) -> Rect | None:
    """The free place for a ``w`` x ``d`` tower closest to where it was going to stand, ``gap`` clear of every part and
    ``EDGE_MM`` in from the edge of the bed."""
    import numpy as np
    grown = room.spots(w + 2 * gap, d + 2 * gap)
    # A tower may stand nearer the edge of the bed than it may to a part, so the bed is searched with a free border.
    pad = max(0, math.ceil((gap - EDGE_MM) / CELL_MM))
    if pad:
        big = _Room.__new__(_Room)
        big.np, big.x0, big.y0 = np, room.x0 - pad * CELL_MM, room.y0 - pad * CELL_MM
        big.nx, big.ny = room.nx + 2 * pad, room.ny + 2 * pad
        big.taken = np.pad(room.taken, pad)
        grown, room = big.spots(w + 2 * gap, d + 2 * gap), big
    ij = np.argwhere(grown)
    if not len(ij):
        return None
    xy = ij * CELL_MM + (room.x0 + gap, room.y0 + gap)
    x, y = xy[np.argmin(((xy - own[:2]) ** 2).sum(axis=1))]
    return (float(x), float(y), float(x) + w, float(y) + d)


# ---------------------------------------------------------------------------------------------- the plan
def _refuse(bed: packing.UsableBed, w: float, d: float) -> str:
    return (f"There is no room on {bed.name}'s bed for the prime tower a multi-colour print needs, about {w:.0f} x {d:.0f} "
            "mm, beside what is on the plate, so nothing was sliced. Move, shrink or remove something, or switch Prime tower "
            "off (the colours may then bleed into each other).")


def filaments_used(model: Path, cfg: dict[str, Any], loaded: int) -> int | None:
    """How many of the loaded filaments this print uses, a mixed colour counting as the ones it is mixed from; None when
    the file does not say."""
    used = T.used_filaments(model, cfg)
    if used is None:
        return None
    mixed, parts = cfg.get("filament_is_mixed"), cfg.get("filament_mixed_components")
    out: set[int] = set()
    for f in used:
        if isinstance(mixed, list) and isinstance(parts, list) and f <= min(len(mixed), len(parts)) and T.truthy(mixed[f - 1]):
            out.update(int(c) for c in re.findall(r"\d+", str(parts[f - 1])))
        else:
            out.add(min(f, max(1, loaded)))      # a filament that is not loaded is printed with one that is
    return len(out)


def plan(model: str | Path, cfg: dict[str, Any], loaded: int, bed: packing.UsableBed | None, *, arrange: bool,
         asked: frozenset[str] | set[str] = frozenset(), height: float | None = None) -> Plan:
    """Whether this print gets a tower and where it goes. ``cfg``: every setting the slice will use (``merged``).
    ``arrange``: the slicer lays the plate out. ``asked``: the settings the customer set by hand. ``height``: how tall the
    tower really came out, when it has been sliced once already. Slow on a big model the first time (it measures it); call it
    from a thread."""
    p = Path(model)
    if p.suffix.lower() != ".3mf" or not T.truthy(cfg.get("enable_prime_tower")):
        return Plan()
    n = filaments_used(p, cfg, loaded) if loaded > 1 else 1
    if n is not None and n < 2:
        return Plan(notes=["No prime tower was made, because this print uses one filament."]
                    if "enable_prime_tower" in asked else [])
    feet = layout.object_footprints(p)
    hulls, plates = feet if feet is not None else ([], 1)
    if str(T.first(cfg.get("print_sequence")) or "").strip().lower() == "by object" and len(hulls) > 1:
        return Plan(notes=["This plate prints one object at a time, and a prime tower cannot be made that way, so there is "
                           "none. Print layer by layer if you want one."])
    out = Plan(expected=True)
    ext = read_extents(p)
    if not hulls or plates > 1 or bed is None or ext is None:
        return out
    own = packing.tower_rect(cfg, filaments=n or loaded, height=height or ext.tallest_mm)
    assert own is not None                       # switched on, and two or more filaments
    w, d = own[2] - own[0], own[3] - own[1]
    out.size = (w, d)
    x = T.number(cfg.get("wipe_tower_x"), T.DEFAULT_AT[0])
    y = T.number(cfg.get("wipe_tower_y"), T.DEFAULT_AT[1])
    spread = copies._spread(cfg)[1]              # a brim or skirt round the parts
    try:
        spot = (_beside_arranged(bed, hulls, own, spread, packing.tower_edge(bed, cfg)) if arrange
                else _among_placed(p, bed, hulls, own, spread))
    except ValueError as e:
        log.warning("prime tower not placed for %s: %s", p.name, e)
        return out
    if spot is None:
        if n is None:                            # not certain it changes filament at all: that is no reason to refuse
            return out
        out.refusal = _refuse(bed, w, d)
        return out
    out.at = (round(x + spot[0] - own[0], 3), round(y + spot[1] - own[1], 3))
    if spot != own and asked & {"wipe_tower_x", "wipe_tower_y"}:
        out.notes.append("The prime tower could not stand where you put it, so it was moved to the nearest clear spot.")
    return out


def _among_placed(p: Path, bed: packing.UsableBed, hulls: list[packing.Poly], own: Rect, spread: float) -> Rect | None:
    """A spot for the tower with every part staying exactly where it is."""
    w, d = own[2] - own[0], own[3] - own[1]
    room = _Room(bed)
    for h in hulls:
        room.take(packing.dilate(h, spread) if spread else h)
    least = CLEARANCES_MM[-1]
    if room.holds(own) and _clear_of(room, own, least):
        return own
    for gap in CLEARANCES_MM:
        got = _nearest(room, w, d, own, gap)
        if got is not None:
            return got
    # The outlines leave no room, but an outline is drawn tight round the outside of a part: a frame, or a set of pieces
    # saved as one object, can have plenty inside. Look at the real shadow before saying no.
    import numpy as np
    from .. import preview3mf
    try:
        xyz = np.asarray(preview3mf.read_triangles(p).xyz, dtype=float).reshape(-1, 3, 3)
    except (preview3mf.PreviewError, OSError, ValueError) as e:
        log.warning("could not read the shape of %s to look for room for a prime tower: %s", p.name, e)
        return None
    room = _Room(bed)
    return _nearest(room, w, d, own, least + spread) if room.take_triangles(xyz[:, :, :2]) else None


def _clear_of(room: _Room, r: Rect, gap: float) -> bool:
    i0, j0 = max(0, math.floor((r[0] - gap - room.x0) / CELL_MM)), max(0, math.floor((r[1] - gap - room.y0) / CELL_MM))
    i1, j1 = math.ceil((r[2] + gap - room.x0) / CELL_MM), math.ceil((r[3] + gap - room.y0) / CELL_MM)
    return not room.taken[i0:i1, j0:j1].any()


def _beside_arranged(bed: packing.UsableBed, hulls: list[packing.Poly], own: Rect, spread: float,
                     edge: float) -> Rect | None:
    """A spot that leaves room for every part, when the slicer is going to place the parts itself. Whether they ALL go on
    one plate together is the slicer's answer, as it always was; each one must at least fit beside the tower. ``edge``:
    a slicer that lays the plate out also pushes a tower nearer the edge than this inwards (Bambu Studio: 15 mm). It leaves
    one alone when the parts stay where they are (measured at 3 mm on the H3C and the A1)."""
    gap = CLEARANCES_MM[-1]
    boxes = [packing.bbox(h) for h in hulls]
    sizes = sorted({(round(b[2] - b[0] + 2 * spread, 1), round(b[3] - b[1] + 2 * spread, 1)) for b in boxes}, reverse=True)
    spots = packing.tower_spots(bed, own, EDGE_MM, edge)
    for r in spots:
        room = _Room(bed)
        room.take(packing.rect_poly((r[0] - gap, r[1] - gap, r[2] + gap, r[3] + gap)))
        if all(room.spots(a, b).any() or room.spots(b, a).any() for a, b in sizes):
            return r
    big = max(hulls, key=lambda h: packing.area(h))
    x0, y0, x1, y1 = packing.bbox(big)
    centred = packing.translate(big, -(x0 + x1) / 2, -(y0 + y1) / 2)
    for r in spots:                              # a part that only fits turned to some other angle
        if packing.pack(centred, packing.with_tower(bed, r), gap=2 * gap, margin=1.0 + spread, limit=1):
            return r
    return None


def on_the_plate(src: Path, dst: Path, bed: packing.UsableBed) -> Path | None:
    """Write ``dst``: ``src`` with every part's middle at the middle of the bed, for a plate the slicer is about to lay out.
    None when they all stand on the bed already, or the file's build list is not one we can move.

    WHY (measured on OrcaSlicer 2.5.1): it counts the colours of the parts standing on the plate BEFORE it
    arranges them, so with a part off the bed (a file made for a bigger printer) it saw one colour, kept no room, and then
    printed the tower through the part it had just placed. Overlapping here is fine: arranging separates them."""
    feet = layout.object_footprints(src)
    if feet is None or feet[1] > 1:
        return None
    hulls = feet[0]
    if all(packing.point_in(bed.poly, q) for h in hulls for q in h):
        return None
    x0, y0, x1, y1 = bed.box
    with zipfile.ZipFile(src) as z:
        xml = z.read(copies.MODEL_FILE).decode("utf-8")
        try:
            m, items = copies._build_block(xml)
        except copies.CopiesError:
            return None
        unit = re.search(r'<model\b[^>]*\bunit="([^"]*)"', xml)
        if len(items) != len(hulls) or (unit and unit.group(1) != "millimeter"):
            return None
        body = m.group(2)
        for item, hull in zip(items, hulls):
            a0, b0, a1, b1 = packing.bbox(hull)
            at = packing.Placement(0.0, (x0 + x1) / 2, (y0 + y1) / 2, hull)
            body = body.replace(item, copies._place_item(item, at, ((a0 + a1) / 2, (b0 + b1) / 2), 0), 1)
        xml = xml[:m.start(2)] + body + xml[m.end(2):]
        tmp = dst.with_suffix(".tmp")
        try:
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as out:
                for info in z.infolist():
                    if info.filename == copies.MODEL_FILE:
                        out.writestr(info, xml.encode("utf-8"))
                    else:
                        with z.open(info) as fi, out.open(info, "w", force_zip64=True) as fo:
                            shutil.copyfileobj(fi, fo, 1 << 20)
            tmp.replace(dst)
        finally:
            tmp.unlink(missing_ok=True)
    return dst


# ---------------------------------------------------------------------------------------------- both slicers' files
@dataclass
class Prepared:
    model: Path                                         # what to slice: the file given, or a copy of it
    args: list[str] = field(default_factory=list)       # for the command line, before the model's path
    plan: Plan = field(default_factory=Plan)


def _load(p: Path) -> dict[str, Any]:
    return json.loads(p.read_text(encoding="utf-8"))


def merged(model: Path, machine: dict[str, Any], process: dict[str, Any], fils: list[dict[str, Any]]) -> dict[str, Any]:
    """The settings the slice will use: the project's own, under the presets given to the slicer, which win."""
    cfg = dict(read_project_settings(model) or {}) if model.suffix.lower() == ".3mf" else {}
    cfg.update(machine)
    cfg.update(process)
    for k in ("filament_prime_volume", "filament_adhesiveness_category", "filament_is_mixed", "filament_mixed_components"):
        if any(k in f for f in fils):
            cfg[k] = [T.first(f.get(k)) if f.get(k) else "" for f in fils]
    return cfg


def own_names(files: list[Path]) -> list[str]:
    """Give each temporary filament file a name of its own; -> the option that puts the real names back in the output.
    Nothing to do unless they all carry the same one (the only case the slicers take for a single filament)."""
    docs = [_load(f) for f in files]
    names = [str(d.get("name") or "") for d in docs]
    if len(files) < 2 or len(set(names)) > 1:
        return []
    for i, (f, d) in enumerate(zip(files, docs)):
        d["name"] = f"{names[i]} #{i + 1}"
        f.write_text(json.dumps(d), encoding="utf-8")
    quoted = ['"' + n.replace("\\", "\\\\").replace('"', '\\"') + '"' for n in names]
    return ["--filament-settings-id", ";".join(quoted)]


@dataclass(frozen=True)
class Sturdier:
    """Slice again with a thicker tower: it was ``height`` mm tall, its thinnest side must be ``side`` mm, and that is
    ``grow`` mm more than the ribs of the first one gave."""
    height: float
    side: float
    grow: float


RIB_MM = 300.0                   # the longest extra rib either slicer takes
BRIM_MM = 8.0


def _thicken(p: dict[str, Any], cfg: dict[str, Any], n: int, want: Sturdier, *, studio: bool) -> None:
    """Write a ribbed wall long enough to be ``want.side`` thick into the process settings ``p`` (and ``cfg``). Ribs, not a
    wider block: they hold a tower up for a fraction of the plastic, and both slicers have them."""
    wall, rib = (("prime_tower_rib_wall", "prime_tower_extra_rib_length") if studio
                 else ("wipe_tower_wall_type", "wipe_tower_extra_rib_length"))
    now = str(T.first(cfg.get(wall)) or "").strip().lower()
    new = {wall: "1" if studio else "rib", rib: "0"}
    if now in ("rib", "1", "true"):              # measured on this very print, so better than any estimate
        extra = T.number(cfg.get(rib), 0.0) + want.grow * math.sqrt(2)
    else:                                        # a plain or cone wall becomes a ribbed one
        cfg.update(new)
        extra = (want.side - T.footprint(cfg, n, want.height)[0]) * math.sqrt(2)
    new[rib] = f"{min(RIB_MM, max(0.0, extra)):.1f}"
    cfg.update(new)
    p.update(new)


def prepare(model: Path, machine_file: Path, process_file: Path, filament_files: list[Path], *, bed_name: str,
            arrange: bool, asked: set[str], sturdier: Sturdier | None = None, studio: bool = False) -> Prepared:
    """The one step both slicers take between writing the preset files and starting: plan the tower, write its place into
    the process file, and make the names differ. ``sturdier``: the tower came out too thin (``tower_shape.py``), so make it
    this thick. ``studio``: the slicer is Bambu Studio. Raises OSError / ValueError for files it cannot read back."""
    if model.suffix.lower() != ".3mf":
        if sturdier is not None:                 # a loose model printed in mixed colours; the slicer lays it out itself
            m, p, fils = _load(machine_file), _load(process_file), [_load(f) for f in filament_files]
            _thicken(p, merged(model, m, p, fils), len(fils), sturdier, studio=studio)
            process_file.write_text(json.dumps(p), encoding="utf-8")
        return Prepared(model)
    m, p, fils = _load(machine_file), _load(process_file), [_load(f) for f in filament_files]
    cfg = merged(model, m, p, fils)
    bed = packing.usable_bed(m, cfg={"enable_wrapping_detection": cfg.get("enable_wrapping_detection")}, name=bed_name)
    if sturdier is None:
        got = plan(model, cfg, len(fils), bed, arrange=arrange, asked=asked)
    else:
        _thicken(p, cfg, filaments_used(model, cfg, len(fils)) or len(fils), sturdier, studio=studio)
        own_brim = T.number(cfg.get("prime_tower_brim_width"), 3.0)
        # A wide brim holds a tall tower down best; where there is no room for one, the file's own.
        for brim in ([] if "prime_tower_brim_width" in asked or own_brim >= BRIM_MM else [BRIM_MM]) + [own_brim]:
            cfg["prime_tower_brim_width"] = p["prime_tower_brim_width"] = f"{brim:g}"
            got = plan(model, cfg, len(fils), bed, arrange=arrange, asked=asked, height=sturdier.height)
            if not got.refusal:
                break
        process_file.write_text(json.dumps(p), encoding="utf-8")
    if not got.expected or got.refusal:
        return Prepared(model, plan=got)
    if got.at is not None:
        p["wipe_tower_x"], p["wipe_tower_y"] = [f"{got.at[0]:g}"], [f"{got.at[1]:g}"]
        process_file.write_text(json.dumps(p), encoding="utf-8")
    if arrange and bed is not None:
        model = on_the_plate(model, process_file.parent / "on-the-plate.3mf", bed) or model
    return Prepared(model, own_names(filament_files), got)


def beds_with_room(model: Path, machine_file: Path, process_file: Path, filament_files: list[Path], bed: Any, *,
                   grow: float) -> list[Any]:
    """The beds to lay copies out on (``plate_transform``), best first: with the tower's place kept clear, at each spot it
    could take, then the whole bed (whatever then has no room for a tower is refused by ``plan``). ``grow``: how much taller
    than the file the print will be."""
    if bed is None or model.suffix.lower() != ".3mf":
        return [bed]
    fils = [_load(f) for f in filament_files]
    cfg = merged(model, _load(machine_file), _load(process_file), fils)
    n = filaments_used(model, cfg, len(fils)) if len(fils) > 1 else 1
    ext = read_extents(model) if n is None or n > 1 else None
    own = packing.tower_rect(cfg, filaments=n or len(fils), height=ext.tallest_mm * grow) if ext else None
    if own is None:
        return [bed]
    return [packing.with_tower(bed, r) for r in packing.tower_spots(bed, own, EDGE_MM, packing.tower_edge(bed, cfg))] + [bed]


# ---------------------------------------------------------------------------------------------- the finished file
_TOOL = re.compile(rb"^T(\d{1,2})\s*(?:;.*)?$")


def missing_from(gcode: Path) -> bool:
    """Does this G-code change filament and yet print no prime tower?"""
    tools: set[bytes] = set()
    with open(gcode, "rb") as f:
        for line in f:
            if line[:1] == b";":
                if b"rime tower" in line and (line.startswith(b";TYPE:") or line.startswith(b"; FEATURE:")):
                    return False
            elif line[:1] == b"T" and (m := _TOOL.match(line.rstrip())):
                tools.add(m.group(1))
    return len(tools) > 1


MISSING = ("This print changes filament but the slicer made no prime tower, so the colours may bleed into each other. "
           "Check the preview before printing.")
_REFUSED = re.compile(r"[^\n]*\bprime tower\b[^\n]*(?:require|only supported|not supported|cannot be printed|not meet)[^\n]*"
                      r"|[^\n]*not supported with the prime tower[^\n]*", re.I)


def refused_by_slicer(text: str) -> str | None:
    """The slicer's own sentence when it would not build the tower (objects with different layer heights, say)."""
    m = _REFUSED.search(text)
    return m.group(0).strip()[:300] if m else None


SLICER_REFUSED = ("The slicer cannot make a prime tower for this plate, so nothing was sliced. Its own reason is below. Change "
                  "that, or switch Prime tower off (the colours may then bleed into each other).")
