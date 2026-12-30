"""The plan card: a reviewable diff between a baseline slice and a candidate slice (SPEC-PRINTERPILOT-2 section 4).

Everything here is COMPUTED from the two slices and their G-code, not guessed:

* changes   - every setting whose RESOLVED value differs between the two slices, with the ``why`` its proposer
              gave. A change nobody explained is shown as unexplained rather than hidden.
* deltas    - predicted time, grams, cost (only when a filament price is known) and layer count.
* risks     - measured from the toolpaths: steep overhangs, thin tall walls, small bed contact, long bridges.
              Each flag names the object, the layer and the measurement ("26 mm tall and only 8 mm thick"),
              because that sentence is the product and "risky" is not.
* locks     - a locked setting may not change. A proposal touching one is rejected up front with a plain reason,
              and a locked key that nevertheless differs between the slices is reported as a violation.

HONEST LIMITS: risk flags are derived from the toolpath geometry in the G-code (arcs are linearised, supports
count as support). They are heuristics with stated thresholds (``RiskConfig``), tuned to catch the owl-nightlight
failure class, not a structural simulation. Large G-code is analysed with a time budget; if the budget is hit
the card says the analysis is partial.
"""
from __future__ import annotations

import io
import math
import re
import struct
import time
import zipfile
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any, Iterable, Mapping

from . import intent as intent_mod

IGNORED_DIFF_KEYS = frozenset({
    "name", "from", "version", "type", "inherits", "setting_id", "print_settings_id", "printer_settings_id",
    "filament_settings_id", "different_settings_to_system", "compatible_printers", "compatible_prints",
    "compatible_printers_condition", "compatible_prints_condition", "filament_id", "instantiation"})
SUPPORT_TYPES = {"support", "support interface", "support transition", "prime tower"}
WALL_TYPES = {"outer wall", "inner wall", "overhang wall"}
BRIDGE_TYPES = {"bridge"}                    # Orca's "Internal bridge" spans over its own infill: not a risk
# Bambu Studio only. What holds a line up is anything this close below it, not only the layer right under it: supports stop a
# layer or two short of what they hold, and so do separate pieces stacked in one model. Measured on real prints: support
# interface 0.48 mm under a brim, a solid top 0.32 mm under a 94 mm "bridge". An outward slope gains nothing from this: the
# layers further down are further in.
UNDER_MM = 0.6
SUPPORT_PITCH_MM = 1.5                       # and support holds up what is BETWEEN its lines, which are up to 2.5 to 3 mm apart


# ------------------------------------------------------------------------------ proposals and locks
@dataclass(frozen=True)
class Proposal:
    key: str
    value: Any
    why: str = ""


@dataclass(frozen=True)
class Rejection:
    key: str
    reason: str
    kind: str                     # locked | not_allowed | out_of_range | no_reason

    def to_dict(self) -> dict[str, Any]:
        return {"key": self.key, "reason": self.reason, "kind": self.kind}


def check_proposals(proposals: Iterable[Proposal], locks: Iterable[str] = (), *,
                    intent: intent_mod.IntentMap | None = None, printer_class: str | None = None,
                    filament_class: str | None = None, labels: Mapping[str, str] | None = None,
                    clamp: bool = False, require_why: bool = True) -> tuple[list[Proposal], list[Rejection]]:
    """Split proposals into accepted and rejected BEFORE anything is sliced.

    Order matters and is deliberate: a locked key is refused first, whatever else is true of it. With an intent
    map, a key outside the map or outside its range is refused too (``clamp=True`` pulls a value into range
    instead, and the accepted proposal carries the clamped value)."""
    locks = set(locks)
    labels = labels or {}
    accepted: list[Proposal] = []
    rejected: list[Rejection] = []
    for p in proposals:
        name = labels.get(p.key) or p.key
        if p.key in locks:
            rejected.append(Rejection(p.key, f"{name} is locked, so it cannot be changed. Unlock it first if you "
                                      "want it to change.", "locked"))
            continue
        if require_why and not (p.why or "").strip():
            rejected.append(Rejection(p.key, f"No reason was given for changing {name}; every change needs one.", "no_reason"))
            continue
        if intent is not None:
            v = intent.check(p.key, p.value, printer_class, filament_class, clamp=clamp)
            if not v.ok:
                kind = "not_allowed" if not intent.allows(p.key) else "out_of_range"
                rejected.append(Rejection(p.key, v.reason, kind))
                continue
            p = Proposal(p.key, v.value, p.why)
        accepted.append(p)
    return accepted, rejected


# ------------------------------------------------------------------------------ geometry
Pt = tuple[float, float]


def _dist_pt_seg(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _hull(points: list[Pt]) -> list[Pt]:
    pts = sorted(set(points))
    if len(pts) <= 2:
        return pts

    def cross(o: Pt, a: Pt, b: Pt) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lo: list[Pt] = []
    for p in pts:
        while len(lo) >= 2 and cross(lo[-2], lo[-1], p) <= 0:
            lo.pop()
        lo.append(p)
    up: list[Pt] = []
    for p in reversed(pts):
        while len(up) >= 2 and cross(up[-2], up[-1], p) <= 0:
            up.pop()
        up.append(p)
    return lo[:-1] + up[:-1]


def min_width(points: list[Pt]) -> float:
    """Minimum width of a point set (convex hull, rotating edge test). 0 for fewer than 2 distinct points."""
    h = _hull(points)
    if len(h) < 3:
        return 0.0
    best = float("inf")
    for i in range(len(h)):
        ax, ay = h[i]
        bx, by = h[(i + 1) % len(h)]
        L = math.hypot(bx - ax, by - ay)
        if L == 0:
            continue
        far = max(abs((bx - ax) * (py - ay) - (by - ay) * (px - ax)) / L for px, py in h)
        best = min(best, far)
    return 0.0 if best == float("inf") else best


def poly_area(points: list[Pt]) -> float:
    return abs(sum(points[i][0] * points[(i + 1) % len(points)][1] - points[(i + 1) % len(points)][0] * points[i][1]
                   for i in range(len(points)))) / 2 if len(points) >= 3 else 0.0


def _inside(pt: Pt, poly: list[Pt]) -> bool:
    x, y, c = pt[0], pt[1], False
    n = len(poly)
    for i in range(n):
        x1, y1, x2, y2 = poly[i][0], poly[i][1], poly[(i + 1) % n][0], poly[(i + 1) % n][1]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            c = not c
    return c


def _centroid(points: list[Pt]) -> Pt:
    return (sum(p[0] for p in points) / len(points), sum(p[1] for p in points) / len(points))


# ------------------------------------------------------------------------------ gcode toolpaths
@dataclass(slots=True)
class Seg:
    typ: str
    x0: float
    y0: float
    x1: float
    y1: float
    width: float

    @property
    def length(self) -> float:
        return math.hypot(self.x1 - self.x0, self.y1 - self.y0)


@dataclass
class Layer:
    index: int
    z: float
    height: float
    segs: dict[str, list[Seg]] = field(default_factory=lambda: defaultdict(list))   # object -> segments
    bambu: bool = False                      # written in Bambu Studio's words (``; CHANGE_LAYER``), see ``_held_up``


_WORD = re.compile(r"([XYZEIJF])\s*(-?\d*\.?\d+)")


def _arc(x0: float, y0: float, x1: float, y1: float, i: float, j: float, cw: bool) -> list[Pt]:
    cx, cy = x0 + i, y0 + j
    r = math.hypot(x0 - cx, y0 - cy)
    a0, a1 = math.atan2(y0 - cy, x0 - cx), math.atan2(y1 - cy, x1 - cx)
    if cw:
        if a1 >= a0:
            a1 -= 2 * math.pi
    elif a1 <= a0:
        a1 += 2 * math.pi
    n = max(2, int(abs(a1 - a0) * r / 1.0))
    return [(cx + r * math.cos(a0 + (a1 - a0) * k / n), cy + r * math.sin(a0 + (a1 - a0) * k / n)) for k in range(1, n + 1)]


_UNNAMED = "\0"                                  # a label with no name yet; numbered once every label is known


def _open_text(path: Path) -> IO[str]:
    """The G-code as text: the file itself, or the one plate inside a sliced Bambu project (``.gcode.3mf``). A project with
    several plates is not guessed at: it reads as empty, so nothing is recognised and the caller says so."""
    if path.suffix.lower() != ".3mf":
        return path.open("r", errors="replace")
    try:
        with zipfile.ZipFile(path) as z:
            plates = [n for n in z.namelist() if re.fullmatch(r"Metadata/plate_\d+\.gcode", n)]
            if len(plates) != 1:
                return io.StringIO("")
            return io.TextIOWrapper(z.open(plates[0]), encoding="utf-8", errors="replace")
    except zipfile.BadZipFile as e:
        raise ValueError(f"{path.name} is not a readable project: {e}") from None


def _number(line: str, otherwise: float) -> float:
    """The number after the colon of a comment, or ``otherwise`` when there is none."""
    try:
        return float(line.split(":", 1)[1])
    except ValueError:
        return otherwise


def _number_the_unnamed(layers: list[Layer], labels: Iterable[str]) -> None:
    ids = sorted(int(n[1:]) for n in labels if n.startswith(_UNNAMED))
    for k, i in enumerate(ids, 1):
        for L in layers:
            if f"{_UNNAMED}{i}" in L.segs:
                L.segs[f"Object {k}"] = L.segs.pop(f"{_UNNAMED}{i}")


# Every line read is held in memory, about 160 bytes each (measured: 8.9 million lines of a 308 MB file, 1.4 GB). Past this the
# rest is not read, and the answer says so: a check must never be what runs the computer out of memory.
MAX_LINES = 10_000_000


def read_toolpaths(path: Path, budget_s: float | None = None) -> tuple[list[Layer], bool]:
    """Parse OrcaSlicer or Bambu Studio G-code into layers of extrusion segments per object. -> (layers, complete).

    The two spell the same facts differently (``toolpaths.py`` lists both, measured on real files). Bambu Studio marks an
    object only by a number, ``; OBJECT_ID: 47``, on every layer and again after every filament change, and writes no name,
    so its objects are "Object 1", "Object 2" in that order. (Its ``; start printing object`` lines are only there when the
    plate has several objects.) Orca slicing for a Bambu printer writes its own named comment and the start line.
    ``complete`` is False if ``budget_s`` ran out, or ``MAX_LINES`` were read, before the end of the file."""
    layers: list[Layer] = []
    cur: Layer | None = None
    obj: str | None = None
    named: str | None = None                     # the last "; printing object NAME", waiting for the label after it
    labels: dict[int, str] = {}                  # label id -> name ("" until known)
    typ, width = "", 0.45
    x = y = e = 0.0
    rel_e, absolute_xy = False, True
    held = 0
    deadline = time.monotonic() + budget_s if budget_s else None
    with _open_text(Path(path)) as f:
        for n, raw in enumerate(f):
            if held >= MAX_LINES or (deadline and n % 5000 == 0 and time.monotonic() > deadline):
                _number_the_unnamed(layers, labels.values())
                return layers, False
            line = raw.strip()
            if not line:
                continue
            if line[0] == ";":
                if line.startswith((";TYPE:", "; FEATURE:")):
                    typ = line.split(":", 1)[1].strip().lower()
                elif line.startswith((";WIDTH:", "; LINE_WIDTH:")):
                    width = _number(line, width)
                elif line.startswith((";LAYER_CHANGE", "; CHANGE_LAYER")):
                    cur = Layer(index=len(layers) + 1, z=0.0, height=0.0, bambu=line[1] == " ")
                    layers.append(cur)
                elif line.startswith((";Z:", "; Z_HEIGHT:")) and cur is not None:
                    cur.z = _number(line, cur.z)
                elif line.startswith((";HEIGHT:", "; LAYER_HEIGHT:")) and cur is not None:
                    cur.height = _number(line, cur.height)
                elif line.startswith("; printing object "):
                    m = re.match(r"; printing object (.+?) id:(\d+) copy (\d+)", line)
                    obj = (m.group(1) + (f" copy {m.group(3)}" if m.group(3) != "0" else "")) if m else line[18:].strip()
                    named = obj
                elif line.startswith(("; OBJECT_ID:", "; start printing object, unique label id:")):
                    label = int(_number(line, -1))
                    obj = labels.setdefault(label, named or f"{_UNNAMED}{label}")
                    named = None
                elif line.startswith("; stop printing object"):
                    obj = None
                continue
            code = line.split(";", 1)[0].split()
            if not code:
                continue
            c = code[0]
            if c == "M620" and labels:
                obj = None                       # a filament change: what is purged now is not the object
            elif c == "M83":
                rel_e = True
            elif c == "M82":
                rel_e = False
            elif c == "G90":
                absolute_xy = True
            elif c == "G91":
                absolute_xy = False
            elif c == "G92":
                w = dict((k, float(v)) for k, v in _WORD.findall(line.split(";", 1)[0]))
                if "E" in w:
                    e = w["E"]
            elif c in ("G0", "G1", "G2", "G3"):
                w = dict((k, float(v)) for k, v in _WORD.findall(line.split(";", 1)[0]))
                nx = (w["X"] if absolute_xy else x + w["X"]) if "X" in w else x
                ny = (w["Y"] if absolute_xy else y + w["Y"]) if "Y" in w else y
                extruding = False
                if "E" in w:
                    extruding = (w["E"] > 0) if rel_e else (w["E"] > e)
                    e = e + w["E"] if rel_e else w["E"]
                if extruding and (nx != x or ny != y) and cur is not None and obj is not None and typ:
                    pts = [(nx, ny)] if c in ("G0", "G1") else _arc(x, y, nx, ny, w.get("I", 0.0), w.get("J", 0.0), c == "G2")
                    px, py = x, y
                    for qx, qy in pts:
                        cur.segs[obj].append(Seg(typ, px, py, qx, qy, width))
                        px, py = qx, qy
                    held += len(pts)
                x, y = nx, ny
    _number_the_unnamed(layers, labels.values())
    return layers, True


# ------------------------------------------------------------------------------ risk flags
@dataclass(frozen=True)
class RiskConfig:
    overhang_deg: float = 60.0            # steeper than this (from vertical) is flagged
    overhang_min_run_mm: float = 4.0      # ... if at least this much wall length is that steep on one layer
    thin_mm: float = 10.0                 # a feature thinner than this (true thickness) can be a thin wall
    tall_mm: float = 15.0                 # ... if it stands at least this tall
    tall_aspect: float = 2.5              # ... and at least this many times taller than thick
    min_contact_mm2: float = 100.0        # first-layer footprint smaller than this is small bed contact
    contact_min_height_mm: float = 10.0   # ... when the object is at least this tall
    long_bridge_mm: float = 30.0          # an unsupported bridge span at least this long
    max_flags: int = 40
    budget_s: float = 20.0                # time to read the file, and again to look for overhangs (plan_check gives minutes)


@dataclass
class RiskFlag:
    kind: str                    # steep_overhang | thin_tall_wall | small_bed_contact | long_bridge
    object: str
    layer: int                   # first layer affected (1-based)
    z_mm: float
    measurement: dict[str, Any]
    message: str                 # plain English, with the numbers
    layer_end: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "object": self.object, "layer": self.layer, "layer_end": self.layer_end or self.layer,
                "z_mm": round(self.z_mm, 2), "measurement": self.measurement, "message": self.message}


def _loops(segs: list[Seg], types: set[str]) -> list[list[Pt]]:
    """Maximal runs of consecutive same-type extrusion segments, as point lists."""
    out: list[list[Pt]] = []
    cur: list[Pt] = []
    last: Seg | None = None
    for s in segs:
        if s.typ not in types:
            if cur:
                out.append(cur)
                cur, last = [], None
            continue
        if last is not None and (abs(last.x1 - s.x0) > 1e-3 or abs(last.y1 - s.y0) > 1e-3 or last.typ != s.typ):
            out.append(cur)
            cur = []
        if not cur:
            cur = [(s.x0, s.y0)]
        cur.append((s.x1, s.y1))
        last = s
    if cur:
        out.append(cur)
    return [c for c in out if len(c) >= 3]


def _non_hole_loops(loops: list[list[Pt]]) -> list[list[Pt]]:
    """Drop loops whose centroid sits inside a bigger loop: those are hole boundaries, not features."""
    areas = [poly_area(p) for p in loops]
    keep = []
    for i, p in enumerate(loops):
        c = _centroid(p)
        if any(j != i and areas[j] > areas[i] and _inside(c, loops[j]) for j in range(len(loops))):
            continue
        keep.append(p)
    return keep


def analyze_gcode(path: Path, cfg: RiskConfig | None = None) -> dict[str, Any]:
    """-> {"flags": [RiskFlag.to_dict ...], "complete": bool, "not_checked": [...], "layers": n, "objects": [...]}.

    ``complete`` is True only when every layer of every object was looked at by every scan. Anything skipped is a phrase in
    ``not_checked`` saying how far it got. Reading the file can stop early (every scan then sees only that part), and so
    can the overhang scan and, in a Bambu Studio file, the bridge scan. The footprint and thin-wall scans, and the bridge scan
    of an Orca file, have no time limit and always see every layer read."""
    cfg = cfg or RiskConfig()
    layers, complete = read_toolpaths(Path(path), cfg.budget_s)
    deadline = time.monotonic() + cfg.budget_s
    not_checked = [] if complete else [f"only the first {len(layers)} layers of the file were read"]
    flags: list[RiskFlag] = []
    objects = sorted({o for L in layers for o in L.segs})
    for ob in objects:
        flags += _bed_contact(ob, layers, cfg)
        flags += _thin_tall(ob, layers, cfg)
        for scan in (_bridges, _overhangs):
            found, missed = scan(ob, layers, cfg, deadline)
            flags += found
            not_checked += missed
    order = {"thin_tall_wall": 0, "steep_overhang": 1, "small_bed_contact": 2, "long_bridge": 3}
    flags.sort(key=lambda f: (order.get(f.kind, 9), f.object, f.layer))
    return {"flags": [f.to_dict() for f in flags[:cfg.max_flags]], "flag_count": len(flags),
            "complete": not not_checked, "not_checked": not_checked, "layers": len(layers), "objects": objects}


def _object_height(ob: str, layers: list[Layer]) -> float:
    zs = [L.z for L in layers if ob in L.segs]
    return max(zs) if zs else 0.0


def _bed_contact(ob: str, layers: list[Layer], cfg: RiskConfig) -> list[RiskFlag]:
    first = next((L for L in layers if ob in L.segs), None)
    if first is None:
        return []
    loops = _non_hole_loops(_loops(first.segs[ob], {"outer wall"}))
    holes = [p for p in _loops(first.segs[ob], {"outer wall"}) if p not in loops]
    area = sum(poly_area(p) for p in loops) - sum(poly_area(p) for p in holes)
    height = _object_height(ob, layers)
    if not loops or area >= cfg.min_contact_mm2 or height < cfg.contact_min_height_mm:
        return []
    width = min(min_width(p) for p in loops)
    return [RiskFlag("small_bed_contact", ob, first.index, first.z,
                     {"contact_area_mm2": round(area, 1), "height_mm": round(height, 1),
                      "height_to_base_width": round(height / max(width, 0.1), 1)},
                     f"{ob} touches the bed over only {area:.0f} mm² but stands {height:.0f} mm tall, "
                     "so it may peel off or topple. A brim would help.")]


def _thin_tall(ob: str, layers: list[Layer], cfg: RiskConfig) -> list[RiskFlag]:
    tracks: list[dict[str, Any]] = []        # open tracks
    done: list[dict[str, Any]] = []
    for L in layers:
        if ob not in L.segs:
            continue
        loops = _non_hole_loops(_loops(L.segs[ob], {"outer wall"}))
        w = next((s.width for s in L.segs[ob] if s.typ == "outer wall"), 0.45)
        thin = []
        for p in loops:
            t = min_width(p) + w                  # the wall centreline sits half a line inside the true surface
            if t <= cfg.thin_mm:
                thin.append((p, t))
        nxt: list[dict[str, Any]] = []
        for p, t in thin:
            c = _centroid(p)
            match = next((tr for tr in tracks if math.hypot(c[0] - tr["c"][0], c[1] - tr["c"][1]) <= max(t, 2.0)), None)
            if match is not None:
                tracks.remove(match)
                match["end"], match["z_end"], match["h"] = L.index, L.z, L.height
                match["t"].append(t)
                match["c"] = c
                nxt.append(match)
            else:
                nxt.append({"start": L.index, "z_start": L.z - L.height, "end": L.index, "z_end": L.z, "h": L.height,
                            "t": [t], "c": c, "ext": max(max(q[0] for q in p) - min(q[0] for q in p),
                                                          max(q[1] for q in p) - min(q[1] for q in p))})
        done += tracks
        tracks = nxt
    done += tracks
    flags = []
    for tr in done:
        height = tr["z_end"] - tr["z_start"]
        thick = sorted(tr["t"])[len(tr["t"]) // 2]
        if height >= cfg.tall_mm and height >= cfg.tall_aspect * thick:
            flags.append(RiskFlag(
                "thin_tall_wall", ob, tr["start"], tr["z_start"],
                {"height_mm": round(height, 1), "thickness_mm": round(thick, 1), "first_layer": tr["start"],
                 "last_layer": tr["end"], "aspect": round(height / max(thick, 0.1), 1)},
                f"A thin feature on {ob} is {height:.0f} mm tall and only {thick:.0f} mm thick "
                f"(layers {tr['start']} to {tr['end']}). It can wobble or snap while printing.", layer_end=tr["end"]))
    return flags


CELL_MM = 2.0
Grid = dict[tuple[int, int], list[Seg]]


def _grid(segs: Iterable[Seg]) -> Grid:
    """The lines something can rest on, by 2 mm cell."""
    grid: Grid = defaultdict(list)
    for s in segs:
        if (s.typ in WALL_TYPES or s.typ in SUPPORT_TYPES or "infill" in s.typ or "surface" in s.typ
                or s.typ in ("bridge", "floating vertical shell")):
            for ci in range(int(min(s.x0, s.x1) // CELL_MM), int(max(s.x0, s.x1) // CELL_MM) + 1):
                for cj in range(int(min(s.y0, s.y1) // CELL_MM), int(max(s.y0, s.y1) // CELL_MM) + 1):
                    grid[(ci, cj)].append(s)
    return grid


def _dist_to(px: float, py: float, grid: Grid) -> tuple[float, float, float]:
    """-> how far this point is from the nearest line, the nearest OUTER WALL and the nearest support in ``grid`` (5 mm at most)."""
    ci, cj = int(px // CELL_MM), int(py // CELL_MM)
    best = edge = support = 5.0
    for di in (-2, -1, 0, 1, 2):
        for dj in (-2, -1, 0, 1, 2):
            for q in grid.get((ci + di, cj + dj), ()):
                d = _dist_pt_seg(px, py, q.x0, q.y0, q.x1, q.y1)
                if d < best:
                    best = d
                if q.typ.startswith("support"):
                    support = min(support, d)
                elif q.typ in ("outer wall", "overhang wall"):
                    edge = min(edge, d)
    return best, edge, support


def _under(ob: str, layers: list[Layer], i: int, kept: dict[int, Grid]) -> list[Grid]:
    """What is within ``UNDER_MM`` below ``layers[i]``, nearest layer first. ``kept`` holds the grids already made."""
    out: list[Grid] = []
    for k in range(i - 1, -1, -1):
        if k < i - 1 and not 0 < layers[i].z - layers[k].z <= UNDER_MM + 1e-6:
            break                                            # too far down, or another object's higher layer (printed in turn)
        if k not in kept:
            kept[k] = _grid(layers[k].segs.get(ob, ()))
        out.append(kept[k])
    for k in [k for k in kept if k < i - len(out)]:
        del kept[k]                                          # only ever a few layers are held
    return out


def _open_span(s: Seg, under: list[Grid], at_least: float) -> float:
    """The longest stretch of this line with nothing under it. Looked at every 5 mm first, and closely only when that leaves
    room for a stretch of ``at_least``: a flat lid has thousands of these lines and none of them is open."""
    def longest(step: float) -> float:
        n = max(1, int(s.length / step))
        run = worst = 0
        for k in range(n + 1):
            px, py = s.x0 + (s.x1 - s.x0) * k / n, s.y0 + (s.y1 - s.y0) * k / n
            held = False
            for grid in under:
                best, _edge, support = _dist_to(px, py, grid)
                if best <= 0.6 or support <= SUPPORT_PITCH_MM:
                    held = True
                    break
            run = 0 if held else run + 1
            worst = max(worst, run)
        return worst * s.length / n
    coarse = longest(5.0)
    return coarse if coarse + 10.0 < at_least else min(longest(0.5), s.length)


def _bridges(ob: str, layers: list[Layer], cfg: RiskConfig, deadline: float) -> tuple[list[RiskFlag], list[str]]:
    """-> (flags, what was not looked at). Only a Bambu Studio file takes measuring, so only there can time run out."""
    flags: list[RiskFlag] = []
    missed: list[str] = []
    kept: dict[int, Grid] = {}
    for i, L in enumerate(layers):
        spans = [s.length for s in L.segs.get(ob, []) if s.typ in BRIDGE_TYPES]
        if L.bambu and spans and max(spans) >= cfg.long_bridge_mm:
            # Orca has two names; Bambu Studio says "Bridge" for a line over a gap AND for one laid over its own sparse infill
            # (every flat lid has those). So what is really under each long one is measured. On real prints the longest open
            # stretch was 3 to 17 mm over infill and 77 mm over a real gap (a print that failed there).
            if time.monotonic() >= deadline:
                missed.append(f"long bridges on {ob} were looked for only below layer {L.index} of {len(layers)}")
                break
            under = _under(ob, layers, i, kept)
            spans = [_open_span(s, under, cfg.long_bridge_mm) for s in L.segs[ob] if s.typ in BRIDGE_TYPES and s.length >= cfg.long_bridge_mm]
        if spans and max(spans) >= cfg.long_bridge_mm:
            flags.append(RiskFlag("long_bridge", ob, L.index, L.z, {"span_mm": round(max(spans), 1)},
                                  f"{ob} has an unsupported bridge {max(spans):.0f} mm long at layer {L.index}; "
                                  "long bridges sag."))
    return _merge_runs(flags, "span_mm", lambda r: f"{r.object} has unsupported bridges up to "
                       f"{r.measurement['span_mm']:.0f} mm long (layers {r.layer} to {r.layer_end}); long bridges sag."), missed


def _merge_runs(flags: list[RiskFlag], key: str, msg) -> list[RiskFlag]:
    """Fold flags on consecutive layers of the same object into one flag keeping the worst measurement."""
    out: list[RiskFlag] = []
    for f in flags:
        last = out[-1] if out else None
        if last and last.kind == f.kind and last.object == f.object and (last.layer_end or last.layer) + 1 >= f.layer:
            last.layer_end = f.layer
            if f.measurement[key] > last.measurement[key]:
                last.measurement = {**f.measurement}
            last.message = msg(last)
        else:
            f.layer_end = f.layer
            out.append(f)
    return out


def _held_up(px: float, py: float, under: list[Grid], steep_at: float) -> bool:
    """Whether something close below holds this point up (Bambu Studio files). Three ways: a line right under it; support, which
    holds what is between its lines too; or the INSIDE of the part. From outside a layer, or over a hole in it, its nearest line
    is always an outer wall, so when the nearest is anything else the point is over the inside: a colour boundary or a raised
    letter that starts on top of the infill. Those were most of the false flags on real multi-colour prints."""
    for grid in under:
        best, edge, support = _dist_to(px, py, grid)
        if best < steep_at or support <= SUPPORT_PITCH_MM or best < edge:
            return True
    return False


def _overhangs(ob: str, layers: list[Layer], cfg: RiskConfig, deadline: float) -> tuple[list[RiskFlag], list[str]]:
    """-> (flags, what was not looked at). A layer that is skipped, for time or because the file does not say how tall it
    is, is always reported: no flags means none found only when nothing was skipped."""
    flags: list[RiskFlag] = []
    missed: list[str] = []
    no_height = 0
    cell = CELL_MM
    prev: Grid | None = None
    kept: dict[int, Grid] = {}
    for i, L in enumerate(layers):
        segs = L.segs.get(ob)
        if not segs:
            prev = None
            continue
        if prev is not None and time.monotonic() >= deadline:
            missed.append(f"overhangs on {ob} were looked for only below layer {L.index} of {len(layers)}")
            break
        if prev is not None and L.height <= 0:
            no_height += 1
        elif prev is not None:
            steep_len, worst = 0.0, 0.0
            under = _under(ob, layers, i, kept) if L.bambu else []
            for s in segs:
                if s.typ != "outer wall" and s.typ != "overhang wall":
                    continue
                n = max(1, int(s.length / 1.0))
                for k in range(n):
                    t = (k + 0.5) / n
                    px, py = s.x0 + (s.x1 - s.x0) * t, s.y0 + (s.y1 - s.y0) * t
                    ci, cj = int(px // cell), int(py // cell)
                    best = 5.0
                    for di in (-2, -1, 0, 1, 2):
                        for dj in (-2, -1, 0, 1, 2):
                            for q in prev.get((ci + di, cj + dj), ()):
                                d = _dist_pt_seg(px, py, q.x0, q.y0, q.x1, q.y1)
                                if d < best:
                                    best = d
                    ang = math.degrees(math.atan2(best, L.height))
                    if ang >= cfg.overhang_deg and _held_up(px, py, under, L.height * math.tan(math.radians(cfg.overhang_deg))):
                        continue
                    if ang >= cfg.overhang_deg:
                        steep_len += s.length / n
                        worst = max(worst, ang)
            if steep_len >= cfg.overhang_min_run_mm:
                flags.append(RiskFlag("steep_overhang", ob, L.index, L.z,
                                      {"angle_deg": round(worst, 0), "length_mm": round(steep_len, 1)},
                                      f"{ob} has an overhang about {worst:.0f}° from vertical over "
                                      f"{steep_len:.0f} mm at layer {L.index} with nothing under it. "
                                      "Without supports it can droop or fail."))
        prev = _grid(segs)                               # this layer becomes the next one's "below"
        if L.bambu:
            kept[i] = prev
    if no_height:
        missed.append(f"{no_height} layers of {ob} do not say how tall they are, so their overhangs were not measured")
    return _merge_runs(flags, "angle_deg", lambda r: f"{r.object} has an overhang about "
                       f"{r.measurement['angle_deg']:.0f}° from vertical over {r.measurement['length_mm']:.0f} mm "
                       f"(layers {r.layer} to {r.layer_end}) with nothing under it. Without supports it can droop or fail."
                       ), missed


def stl_bounds(path: Path) -> dict[str, float] | None:
    """Bounding box of an STL (binary or ASCII): the one model fact we can read without a mesh library."""
    p = Path(path)
    if p.suffix.lower() != ".stl" or not p.is_file():
        return None
    data = p.read_bytes()
    pts: list[tuple[float, float, float]] = []
    if len(data) >= 84 and 84 + struct.unpack("<I", data[80:84])[0] * 50 == len(data):
        n = struct.unpack("<I", data[80:84])[0]
        for i in range(n):
            vals = struct.unpack_from("<12f", data, 84 + i * 50)
            pts += [(vals[3 + 3 * k], vals[4 + 3 * k], vals[5 + 3 * k]) for k in range(3)]
    else:
        for m in re.finditer(rb"vertex\s+(\S+)\s+(\S+)\s+(\S+)", data):
            try:
                pts.append((float(m.group(1)), float(m.group(2)), float(m.group(3))))
            except ValueError:
                return None
    if not pts:
        return None
    lo = [min(q[i] for q in pts) for i in range(3)]
    hi = [max(q[i] for q in pts) for i in range(3)]
    return {"x_mm": round(hi[0] - lo[0], 2), "y_mm": round(hi[1] - lo[1], 2), "z_mm": round(hi[2] - lo[2], 2)}


# ------------------------------------------------------------------------------ the card
def _canon(v: Any) -> str:
    return repr(v) if not isinstance(v, str) else v


def diff_settings(base: Mapping[str, Any], cand: Mapping[str, Any]) -> list[tuple[str, Any, Any]]:
    keys = sorted((set(base) | set(cand)) - IGNORED_DIFF_KEYS)
    return [(k, base.get(k), cand.get(k)) for k in keys if _canon(base.get(k)) != _canon(cand.get(k))]


def _delta(before: float | None, after: float | None, nd: int = 2) -> dict[str, Any]:
    d = None if before is None or after is None else round(after - before, nd)
    pct = None if d is None or not before else round(100.0 * d / before, 1)
    return {"before": before, "after": after, "delta": d, "percent": pct}


def _price_per_kg(settings: Mapping[str, Any]) -> float | None:
    v = settings.get("filament_cost")
    try:
        f = float(v[0] if isinstance(v, list) else v)
    except (TypeError, ValueError, IndexError):
        return None
    return f if f > 0 else None


def fmt_duration(s: int | None) -> str:
    if s is None:
        return "unknown"
    h, rem = divmod(int(s), 3600)
    m = rem // 60
    return f"{h} h {m} min" if h else f"{m} min"


def build_plan_card(baseline: Any, candidate: Any, proposals: Iterable[Proposal] = (), locks: Iterable[str] = (),
                    *, labels: Mapping[str, str] | None = None, price_per_kg: float | None = None,
                    model_path: Path | None = None, risks: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build the reviewable card from two ``SliceResult``s (both must be ok). Raises ValueError otherwise: a
    card is never built on top of a failed slice.

    ``risks`` is what ``plan_check`` found in the CANDIDATE's finished file. It is worked out there, in its own process, and
    never here: this runs inside the hub. The baseline is not checked, because no app shows it."""
    for name, r in (("baseline", baseline), ("candidate", candidate)):
        if not getattr(r, "ok", False):
            raise ValueError(f"The {name} slice did not succeed, so there is nothing to compare.")
    labels = labels or {}
    locks = set(locks)
    proposals = list(proposals)
    why = {p.key: p.why for p in proposals}
    changes, violations = [], []
    for k, old, new in diff_settings(baseline.resolved_settings, candidate.resolved_settings):
        row = {"key": k, "label": labels.get(k) or k, "old": old, "new": new, "why": why.get(k) or None,
               "unexplained": k not in why}
        if k in locks:
            violations.append({"key": k, "label": row["label"], "old": old, "new": new,
                               "reason": f"{row['label']} is locked but the candidate changed it."})
        changes.append(row)
    # THE ORDER OF WHAT MATTERS: what was asked for first, in the order the proposer put it (the assistant is told to
    # lead with the change that matters most), then everything else that moved, which nobody asked for and so reads
    # last and is marked `unexplained`. Alphabetical order put "Bridge flow" ahead of "Wall count" for a strength ask.
    rank = {p.key: i for i, p in enumerate(proposals)}
    changes.sort(key=lambda c: (rank.get(c["key"], len(rank)), c["key"]))
    changed = {c["key"] for c in changes}
    not_applied = [{"key": p.key, "requested": p.value, "why": p.why,
                    "reason": "The candidate's resolved settings do not differ from the baseline for this key; "
                              "the change had no effect."} for p in proposals if p.key not in changed]
    price = price_per_kg or _price_per_kg(candidate.resolved_settings) or _price_per_kg(baseline.resolved_settings)

    def cost(g: float | None) -> float | None:
        return None if price is None or g is None else round(g * price / 1000.0, 2)
    deltas = {"time_s": _delta(baseline.predicted_time_s, candidate.predicted_time_s, 0),
              "grams": _delta(baseline.filament_g, candidate.filament_g),
              "cost": _delta(cost(baseline.filament_g), cost(candidate.filament_g)),
              "layers": _delta(baseline.layer_count, candidate.layer_count, 0)}
    deltas["cost"]["known"] = price is not None
    card: dict[str, Any] = {
        "ok": not violations, "changes": changes, "not_applied": not_applied, "lock_violations": violations,
        "deltas": deltas, "risks": {"baseline": None, "candidate": risks}, "locked": sorted(locks),
        "model": stl_bounds(model_path) if model_path else None}
    card["summary"] = _summary(card)
    return card


def _summary(card: dict[str, Any]) -> str:
    d = card["deltas"]
    parts = [f"{len(card['changes'])} setting(s) changed"]
    t = d["time_s"]
    if t["delta"] is not None:
        parts.append(f"time {fmt_duration(t['before'])} to {fmt_duration(t['after'])}")
    g = d["grams"]
    if g["delta"] is not None:
        parts.append(f"{g['before']} g to {g['after']} g")
    if d["cost"]["known"] and d["cost"]["delta"] is not None:
        parts.append(f"cost {d['cost']['before']} to {d['cost']['after']}")
    cand = (card["risks"] or {}).get("candidate")
    if cand and cand.get("error"):
        parts.append("the check for thin walls, overhangs and long bridges could not run")
    elif cand and not cand["complete"]:
        parts.append("the check for thin walls, overhangs and long bridges only got part way"
                     + (f", with {cand['flag_count']} risk flag(s) so far" if cand["flag_count"] else ""))
    elif cand:
        parts.append(f"{cand['flag_count']} risk flag(s)")
    if card["lock_violations"]:
        parts.append("a locked setting changed")
    return "; ".join(parts) + "."
