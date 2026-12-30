"""The sliced G-code as TOOLPATHS, layer by layer, for the phone's Preview screen.

THIS READS THE G-CODE AND NEVER WRITES IT. The file is opened for reading only, nothing in this module can change it,
and ``tests/test_toolpaths.py`` proves it (the file's bytes and modified time are the same before and after).
It sends no printer command: it is a parser and a serialiser.

WHAT ORCA ACTUALLY WRITES, measured on real files Orca 2.3.1 sliced for a Sovol SV08 Max (the SV08-Max profile, klipper flavour, 4
filaments, 750 layers, 35 MB) and on a fresh slice by the installed 2.4.2:

  ``;LAYER_CHANGE`` then ``;Z:<top of the layer, mm>`` then ``;HEIGHT:<layer height>``   once per layer
  ``;TYPE:<feature>``   before each run of one feature. The names seen on that file: Skirt, Brim, Outer wall, Inner
                        wall, Overhang wall, Sparse infill, Internal solid infill, Top surface, Bottom surface, Bridge,
                        Internal Bridge, Gap infill, Custom. A file with supports also has Support, Support
                        interface, Support transition and Prime tower; those are Orca's names for them
                       , NOT seen on the SV08 file.
  ``;WIDTH:<mm>`` the extrusion width of the moves that follow. BAMBU STUDIO's dialect (read; before it a `.gcode.3mf` had no
  feature names, no widths, no layer heights and a spurious first layer): ``; CHANGE_LAYER`` / ``; Z_HEIGHT: <top z>`` / ``;
  LAYER_HEIGHT: <h>`` per layer, ``; FEATURE: <name>`` for the type and ``; LINE_WIDTH: <mm>`` for the width. ``T<n>`` alone on a
  line the tool/extruder in use (``T0`` ... ``T3``). ``M83`` relative extrusion (``use_relative_e_distances = 1``) and plain ``G1
  X Y E`` moves. This file has no
                        ``G2``/``G3`` arcs at all (arc fitting is off), but arcs are handled when they appear.
  ``;WIPE_START`` / ``;WIPE_END`` around the wipe moves after a retraction.
  ``; printable_area = 0x0,500x0,500x500,0x500`` and ``; filament_colour = #26A69A;#00C1AE;...`` in the config
                        block at the END of the file (about 100 KB from the end on this file; the tail is read).

WHAT HAPPENS WHEN A COMMENT IS ABSENT (nothing is guessed; each case is a stated fallback):
  * No ``;TYPE:`` before an extruding move  -> its type is ``None`` ("Unknown"), drawn as unknown. It is NEVER put
    into a category. A ``;TYPE:`` whose name the phone has no colour for keeps ITS OWN NAME (the slicer said it);
    the phone draws it in a neutral colour and the legend shows the slicer's own word.
  * No ``;LAYER_CHANGE`` anywhere in the file -> layers are split where an extruding move changes Z. If even that
    never happens the whole file is one layer.
  * No ``;Z:`` for a layer -> that layer's Z is the Z the toolhead actually had at its first extruding move, read from
    the file's own ``G1 Z`` words. If there was none, Z is ``None`` and the phone says "unknown", never 0.
  * No ``;HEIGHT:`` -> ``height`` is ``None``.
  * No ``T<n>`` -> ``tool`` is ``None`` (we do not assume tool 0).
  * No ``printable_area`` -> ``bed`` is ``None`` and the phone centres the toolpaths instead of aligning them to a bed.
  * No ``filament_colour`` -> no tool colours, and the phone says so when asked to colour by filament.

WHAT IS DRAWN AS WHAT. Extruding XY moves become runs of their feature. Non-extruding XY moves are ``travel``, except
inside ``;WIPE_START``..``;WIPE_END`` where they are ``wipe``. Retracts, unretracts and Z-only moves are not
geometry and are left out. A layer whose moves are all travel therefore has runs of type ``travel`` and nothing
else; it is still a layer, with its number and Z. Everything in a layer is placed at that layer's Z (a Z hop during
a travel is not drawn).

WHAT EACH RUN ALSO CARRIES (Orca's other preview colourings). While reading, the parser follows the feedrate (``F`` on a move),
the part-cooling fan (``M106 S<0-255>`` with no ``P`` or ``P0``; ``M107``), each tool's nozzle target (``M104``/``M109 S<t>
[T<n>]``) and the filament diameter (``filament_diameter`` in the config block, else 1.75 mm). A run is split where any of those
change, and carries:

  ``speed``  the commanded feedrate, mm/s (``F`` / 60). The PLANNED speed: Klipper's acceleration makes short moves slower.
  ``fan``    part-cooling fan, percent of full, or None before any fan command.
  ``temp``   the nozzle target of the run's tool, degrees C, or None before any temperature command for that tool.
  ``flow``   volumetric flow, mm3/s: filament pushed (E x the filament's cross-section) over the time the moves take at
             their feedrate. Printing runs only.

Per layer: ``time_s``, an ESTIMATE of how long the layer takes, and ``retractions`` (times the filament was pulled back).
The estimate is every XY move's length over its feedrate, travel included. That alone reads LOW, because it ignores
acceleration (measured: 2.09 h against Orca's own 4 h 5 m on a 20-up macaroon plate), so when the file carries Orca's
``; estimated printing time (normal mode) = ...`` every layer is scaled by the same factor to add up to Orca's total.
The split between layers is ours; the total is Orca's. ``time_source`` says which happened.
The summary's ``ranges`` give each scalar's lowest and highest value over printing runs, so every client colours by the same
scale. ``features: ["scalars"]`` in the summary says this hub can send them; a WINDOW carries them only when the request
asks (``scalars: true``), as a per-layer ``styles`` table the runs index, so an app that does not ask gets byte-for-byte
the reply it always had.

NOT MEASURED, NOT CLAIMED: print time per feature, and weight per feature. The legend shows LENGTH and its share, which are sums over every move in the FILE (taken before any
simplification for the phone, so thinning never understates them) and are whole-print figures, not per layer.

THE SIZE WALL. The relay refuses a frame over 1 MiB (``relay_client.RELAY_MAX_FRAME_BYTES``; the hub refuses to send above ``relay_client.MAX_FRAME_BYTES``, which is that minus a margin) and a sealed reply is
about a third bigger than its JSON, so one reply carries at most ``WINDOW_JSON_BYTES`` of JSON. The model viewer
found this wall late (a 3.3 MB reply that could not cross the relay); this route is built to it: points are 16 bits
each, a layer or a window of layers is the unit, and the reply says where to continue (``next``). A whole print
cannot cross a frame, so the phone fetches window by window.

THREAT MODEL: ordinary G-code from a slicer. It is bounded (file size, point count, a time budget) so a huge file
cannot hang the hub, but it does not claim to resist hostile input.
"""
from __future__ import annotations

import base64
import math
import re
import struct
import threading
import time
from array import array
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .plan import _WORD, _arc

MAX_GCODE_BYTES = 400 * 1024 * 1024    # the BLOCKING path (an app that does not send wait:false): unchanged since build 10
# THE BACKGROUND PATH (``wait: false``). The user's own folder holds 455, 472 and 505 MB prints, which the blocking path refuses. In
# the background the whole file is read, with no time budget, so the top layers are never cut, and the app is told how far it has
# got. (MAX_BACKGROUND_BYTES, below, says how big and why.)
MAX_BACKGROUND_BYTES = 640 * 1024 * 1024
# MEMORY, measured. Reading a 505 MB print peaks at about 1.3 GB in this process (3.5 M runs, each a small object), on
# top of the hub's own ~130 MB. A process much larger than that risks being stopped on a small Mac, taking the hub with
# it. 640 MiB covers every file measured so far with headroom; a bigger file is refused in words rather than risking the
# hub. Raising it needs the per-layer packed storage that would make a run cost tens of bytes.
MAX_TOTAL_POINTS = 2_000_000          # past this the whole print is simplified (and the reply says so)
# MEASURED, not guessed, on the user's own files on this Mac: 35 MB (750 layers) 2.2 s cold parse +
#   first summary, 61 MB peak 311 MB (519 layers, 8.35M moves) 50.8 s cold parse + first summary, 528
#   MB peak
#
# At 60 s the 311 MB file had under 10 s of headroom, so a slower or busier Mac would hit the budget
# and return a TRUNCATED print. Truncation drops the TOP layers -- which are the ones you open a
# preview to check. The screen does say "the top layers may be missing", so it is honest, but honest
# and useless is still useless.
#
# 90 s is bounded by the PHONE, not by this: the parse runs inside the request and the app gives up at
# 120 s, so this leaves about 30 s for the rest of the round trip. Do not raise it further without
# raising that timeout first, or the phone will abandon a parse that was going to succeed.
#
# The real answer for very large files is to parse in the background and report progress. That is a
# bigger change and this constant is the stopgap.
PARSE_BUDGET_S = 90.0
WINDOW_JSON_BYTES = 400_000           # JSON per reply; sealed (x ~1.34) this is ~540 KB against the relay's 1 MiB
MAX_WINDOW_LAYERS = 60
TRAVEL, WIPE = "travel", "wipe"
_TOOL = re.compile(r"^T(\d+)\s*(?:;.*)?$")
_MWORD = re.compile(r"([STP])\s*(-?\d*\.?\d+)")
_EST = re.compile(r"^;\s*estimated printing time \(normal mode\)\s*=\s*(.+)$")
_DUR = re.compile(r"(\d+)\s*([dhms])")


def _duration_s(text: str) -> float | None:
    parts = _DUR.findall(text)
    if not parts:
        return None
    mult = {"d": 86400, "h": 3600, "m": 60, "s": 1}
    return float(sum(int(n) * mult[u] for n, u in parts))
DEFAULT_FILAMENT_DIAMETER = 1.75
#: g/cm3 when the file names no density: PLA, the common case. A weight worked out with it is marked as an estimate.
DEFAULT_FILAMENT_DENSITY = 1.24


class ToolpathError(Exception):
    def __init__(self, reason: str, fix: str = ""):
        super().__init__(reason)
        self.reason, self.fix = reason, fix


# slots: a 505 MB print holds millions of runs, and a dict per run was most of the hub's memory (see MEMORY below)
@dataclass(slots=True)
class Run:
    typ: str | None               # the slicer's ;TYPE: name, "travel", "wipe", or None = unknown
    tool: int | None
    width: float | None
    pts: array = field(default_factory=lambda: array("f"))      # x0 y0 x1 y1 ... (mm, bed coordinates)
    speed: float | None = None    # mm/s, the commanded feedrate
    fan: int | None = None        # part-cooling fan, percent
    temp: float | None = None     # nozzle target of this run's tool, degrees C
    flow: float | None = None     # mm3/s, printing runs only (set when the run closes)
    e_mm3: float = 0.0            # filament volume pushed, for ``flow``
    offset: int | None = None     # byte offset of the line that started this run (with the printer's file_position:
                                  # which move is printing now, inside the layer)
    secs: float = 0.0             # time at feedrate, for ``flow``

    @property
    def count(self) -> int:
        return len(self.pts) // 2


@dataclass(slots=True)
class ToolLayer:
    number: int                   # 1-based, as a slicer's slider counts them
    z: float | None
    height: float | None
    runs: list[Run] = field(default_factory=list)
    offset: int | None = None     # byte offset in the file of the line that started this layer
    time_s: float = 0.0           # an estimate: XY length over feedrate, acceleration ignored
    timed: bool = False           # some move in this layer had a known feedrate; otherwise time_s is unknown, not 0
    retractions: int = 0
    retract_pts: array = field(default_factory=lambda: array("f"))   # x y of each retraction, for the markers


@dataclass
class Toolpaths:
    layers: list[ToolLayer]
    bed: list[float] | None       # [min x, min y, max x, max y] from the file's own printable_area
    filament_colours: list[str]
    complete: bool                # False when the time budget ran out before the end of the file
    moves_seen: int               # extruding moves read, before any simplification
    simplified_from: int | None = None
    # per feature, over the whole print: type -> [length mm, move count]
    totals: dict[str | None, list[float]] = field(default_factory=dict)
    # per tool, over the whole print: XY length of the lines it drew (geometry, NOT filament: about 30x the filament)
    tool_length: dict[int | None, float] = field(default_factory=dict)
    # per tool: millimetres of FILAMENT pushed (the sum of E), and the slicer's own figures when the file states them
    tool_filament: dict[int | None, float] = field(default_factory=dict)
    use: "FilamentUse | None" = None
    shown_moves: int = 0                   # extruding segments actually in the layers (after any simplification)
    bounds: list[float] | None = None      # [min x, min y, max x, max y] over extruding moves only
    # unit/origin for the 16-bit points, fixed once for the whole print so every window agrees
    origin: tuple[float, float] = (0.0, 0.0)
    unit: float = 0.01
    time_source: str | None = None
    file_bytes: int | None = None         # "orca_scaled" | "feedrate" | None (no feedrate anywhere)
    # scalar -> [lowest, highest] over printing runs (speed, fan, temp, flow, width, height, layer_time)
    ranges: dict[str, list[float]] = field(default_factory=dict)


@dataclass
class FilamentUse:
    """What the SLICER says each filament uses, read from the file's own text. Index = the tool number (T<n>)."""
    grams: dict[int, float] = field(default_factory=dict)
    mm: dict[int, float] = field(default_factory=dict)
    total_g: float | None = None
    densities: list[float] = field(default_factory=list)      # g/cm3 per filament, in filament order
    diameters: list[float] = field(default_factory=list)


_NUM = re.compile(r"-?\d+(?:\.\d+)?")
# Orca / PrusaSlicer, in the block at the END: "; filament used [g] = 36.89, 125.51" (one per extruder, by tool number)
_ORCA_G = re.compile(r"^; filament used \[g\]\s*=\s*(.+)$", re.M)
_ORCA_MM = re.compile(r"^; filament used \[mm\]\s*=\s*(.+)$", re.M)
_ORCA_TOTAL_G = re.compile(r"^; total filament used \[g\]\s*=\s*([\d.]+)", re.M)
# Bambu Studio, in the HEADER_BLOCK at the TOP: one value per filament USED, in the order of "; filament: 2,4" (1-based
# filament numbers, which are tool T1 and T3).
_BAMBU_G = re.compile(r"^; total filament weight \[g\]\s*:\s*(.+)$", re.M)
_BAMBU_MM = re.compile(r"^; total filament length \[mm\]\s*:\s*(.+)$", re.M)
_BAMBU_IDS = re.compile(r"^; filament:\s*([\d,\s]+)$", re.M)
_DENSITY = re.compile(r"^; filament_density\s*[=:]\s*(.+)$", re.M)
_DIAMETER = re.compile(r"^; filament_diameter\s*[=:]\s*(.+)$", re.M)


def _nums(s: str) -> list[float]:
    return [float(x) for x in _NUM.findall(s)]


def read_filament_use(path: Path) -> FilamentUse:
    """The slicer's own grams and lengths per tool. Orca and PrusaSlicer write them at the end of the file, Bambu Studio
    in the header at the start, so both ends are read. Nothing found is an empty answer, never a guess."""
    size = path.stat().st_size
    with path.open("rb") as f:
        head = f.read(64 * 1024).decode("utf-8", "replace")
        f.seek(max(0, size - 512 * 1024))
        tail = f.read().decode("utf-8", "replace")
    use = FilamentUse()
    for text in (tail, head):          # the end block is the complete config; the header is the fallback
        if not use.densities and (m := _DENSITY.search(text)):
            use.densities = [d for d in _nums(m.group(1)) if 0.3 < d < 25]
        if not use.diameters and (m := _DIAMETER.search(text)):
            use.diameters = [d for d in _nums(m.group(1)) if 0.5 < d < 5]
    g = _ORCA_G.search(tail) or _ORCA_G.search(head)
    if g:
        mm = _ORCA_MM.search(tail) or _ORCA_MM.search(head)
        use.grams = dict(enumerate(_nums(g.group(1))))
        use.mm = dict(enumerate(_nums(mm.group(1)))) if mm else {}
        t = _ORCA_TOTAL_G.search(tail) or _ORCA_TOTAL_G.search(head)
        use.total_g = float(t.group(1)) if t else None
    elif (g := _BAMBU_G.search(head)):
        vals = _nums(g.group(1))
        ids = _BAMBU_IDS.search(head)
        tools = [int(x) - 1 for x in _nums(ids.group(1))] if ids else []
        if len(tools) != len(vals):
            tools = list(range(len(vals)))
        use.grams = dict(zip(tools, vals))
        mm = _BAMBU_MM.search(head)
        if mm and len(_nums(mm.group(1))) == len(tools):
            use.mm = dict(zip(tools, _nums(mm.group(1))))
    if use.grams and use.total_g is None:
        use.total_g = round(sum(use.grams.values()), 2)
    return use


def _hex_colours(s: str) -> list[str]:
    return [c.upper() for c in re.findall(r"#[0-9a-fA-F]{6}", s)]


def read_config(path: Path) -> tuple[list[float] | None, list[str]]:
    """printable_area and filament_colour from the config block Orca writes at the end of the file."""
    bed, colours, _ = read_config_full(path)
    return bed, colours


def read_config_full(path: Path) -> tuple[list[float] | None, list[str], list[float]]:
    """printable_area, filament_colour and filament_diameter (per tool) from the config block at the end of the file."""
    size = path.stat().st_size
    with path.open("rb") as f:
        f.seek(max(0, size - 512 * 1024))
        tail = f.read().decode("utf-8", "replace")
    bed = None
    m = re.search(r"^; printable_area = (.+)$", tail, re.M)
    if m:
        pts = [(float(a), float(b)) for a, b in re.findall(r"(-?[\d.]+)x(-?[\d.]+)", m.group(1))]
        if len(pts) >= 3:
            bed = [min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)]
    colours: list[str] = []
    m = re.search(r"^; filament_colour = (.+)$", tail, re.M)
    if m:
        colours = _hex_colours(m.group(1))
    diameters: list[float] = []
    m = re.search(r"^; filament_diameter = (.+)$", tail, re.M)
    if m:
        for v in re.split(r"[,;]", m.group(1)):
            try:
                d = float(v)
            except ValueError:
                continue
            if 0.5 < d < 5:
                diameters.append(d)
    return bed, colours, diameters


def _merge_collinear(pts: array, tol: float = 0.005) -> array:
    """Drop a point that lies on the straight line between its neighbours (within ``tol`` mm). A wall written as 40
    tiny moves along a straight edge becomes one segment; nothing visible changes."""
    n = len(pts) // 2
    if n < 3:
        return pts
    out = array("f", pts[0:2])
    for i in range(1, n - 1):
        ax, ay = out[-2], out[-1]
        bx, by = pts[2 * i], pts[2 * i + 1]
        cx, cy = pts[2 * i + 2], pts[2 * i + 3]
        dx, dy = cx - ax, cy - ay
        d = math.hypot(dx, dy)
        if d > 0 and abs(dx * (by - ay) - dy * (bx - ax)) / d <= tol:
            continue
        out.append(bx)
        out.append(by)
    out.append(pts[-2])
    out.append(pts[-1])
    return out


def rdp(pts: array, tol: float) -> array:
    """Ramer-Douglas-Peucker on one polyline (iterative: a long wall must not recurse)."""
    n = len(pts) // 2
    if n < 3 or tol <= 0:
        return pts
    keep = bytearray(n)
    keep[0] = keep[n - 1] = 1
    stack = [(0, n - 1)]
    while stack:
        a, b = stack.pop()
        ax, ay, bx, by = pts[2 * a], pts[2 * a + 1], pts[2 * b], pts[2 * b + 1]
        dx, dy = bx - ax, by - ay
        d = math.hypot(dx, dy)
        best, bi = -1.0, -1
        for i in range(a + 1, b):
            px, py = pts[2 * i], pts[2 * i + 1]
            dist = abs(dx * (py - ay) - dy * (px - ax)) / d if d > 0 else math.hypot(px - ax, py - ay)
            if dist > best:
                best, bi = dist, i
        if best > tol:
            keep[bi] = 1
            stack.append((a, bi))
            stack.append((bi, b))
    out = array("f")
    for i in range(n):
        if keep[i]:
            out.append(pts[2 * i])
            out.append(pts[2 * i + 1])
    return out


def parse(path: str | Path, budget_s: float | None = PARSE_BUDGET_S, *, max_bytes: int | None = None,
          progress: Callable[[float], None] | None = None) -> Toolpaths:
    """``budget_s`` None reads the whole file however long it takes (the background path). ``progress`` is called with
    the share of the file read so far, 0..1, every 20,000 lines."""
    p = Path(path)
    try:
        size = p.stat().st_size
    except OSError:
        raise ToolpathError("The hub could not read this file.", "Check the file is still where it was.") from None
    if size > (MAX_GCODE_BYTES if max_bytes is None else max_bytes):
        raise ToolpathError("This G-code is too large to preview.", "Print it from the Mac.")
    bed, colours, diameters = read_config_full(p)
    layers: list[ToolLayer] = []
    cur: ToolLayer | None = None
    run: Run | None = None
    typ: str | None = None
    width: float | None = None
    tool: int | None = None
    wiping = False
    saw_layer_change = False
    x = y = z = e = 0.0
    z_known = False
    rel_e, absolute_xy = False, True
    feed: float | None = None          # mm/min, as the G-code writes it
    fan: int | None = None
    temps: dict[int | None, float] = {}
    retracted = False
    # MEMORY. A 505 MB print has 3.5 million runs, and each run's own float objects for its width and speed were ~50 bytes
    # of it; a run now points at one shared float per distinct value instead (there are a few hundred).
    floats: dict[float, float] = {}
    tool_e: dict[int | None, float] = {}
    orca_total: float | None = None
    moves = 0
    complete = True
    deadline = time.monotonic() + budget_s if budget_s is not None else math.inf
    read_bytes = 0

    def area(t: int | None) -> float:
        d = diameters[t] if t is not None and 0 <= t < len(diameters) else (diameters[0] if diameters else DEFAULT_FILAMENT_DIAMETER)
        return math.pi * d * d / 4

    def close_run() -> None:
        nonlocal run
        if run is not None and run.secs > 0 and run.e_mm3 > 0 and run.typ not in (TRAVEL, WIPE):
            run.flow = run.e_mm3 / run.secs
        if run is not None and run.count >= 2:
            run.pts = _merge_collinear(run.pts)
            if cur is not None:
                cur.runs.append(run)
        run = None

    line_start = 0

    def new_layer(z_value: float | None) -> ToolLayer:
        nonlocal cur
        close_run()
        cur = ToolLayer(number=len(layers) + 1, z=z_value, height=None, offset=line_start)
        layers.append(cur)
        return cur

    # BINARY, decoded per line: a layer's byte offset must match the printer's own count (Moonraker's file_position), and
    # text mode counts characters and folds \r\n, so a degree sign or a Windows line ending would shift every offset.
    with p.open("rb") as f:
        for n, rawb in enumerate(f):
            line_start = read_bytes
            read_bytes += len(rawb)
            raw = rawb.decode("utf-8", "replace")
            if n % 20000 == 0:
                if time.monotonic() > deadline:
                    complete = False
                    break
                if progress is not None and size:
                    # reading is the first 90%; thinning a very big print afterwards is the rest (measured: 34 s of
                    # reading then 50 s of thinning on a 505 MB file), so the bar never sits at 99% for most of a minute
                    progress(min(read_bytes / size, 1.0) * 0.9)
            line = raw.strip()
            if not line:
                continue
            c0 = line[0]
            if c0 == ";":
                if line.startswith((";TYPE:", "; FEATURE:")):
                    # `; FEATURE:` is Bambu Studio's (and the H3C/A1 slices') spelling of Orca's `;TYPE:`.
                    t = line.split(":", 1)[1].strip()
                    typ = t or None       # the slicer's own spelling, kept: the legend shows it as written
                    close_run()
                elif line.startswith((";WIDTH:", "; LINE_WIDTH:")):
                    try:
                        width = float(line.split(":", 1)[1])
                        width = floats.setdefault(width, width)      # one shared object per distinct value
                    except ValueError:
                        width = None
                    close_run()
                elif line.startswith((";LAYER_CHANGE", "; CHANGE_LAYER")):
                    if not saw_layer_change:
                        # Whatever was read before the first layer marker is the START G-CODE (homing, heating, the
                        # purge line), not a layer of the model. Orca's own "total layer number" counts the markers.
                        close_run()
                        layers.clear()
                    saw_layer_change = True
                    new_layer(None)
                elif line.startswith((";Z:", "; Z_HEIGHT:")) and cur is not None:
                    try:
                        cur.z = float(line.split(":", 1)[1])
                    except ValueError:
                        pass
                elif line.startswith((";HEIGHT:", "; LAYER_HEIGHT:")) and cur is not None:
                    try:
                        cur.height = float(line.split(":", 1)[1])
                    except ValueError:
                        pass
                elif orca_total is None and line.startswith("; estimated printing time"):
                    m = _EST.match(line)
                    if m:
                        orca_total = _duration_s(m.group(1))
                elif line.startswith(";WIPE_START"):
                    wiping = True
                    close_run()
                elif line.startswith(";WIPE_END"):
                    wiping = False
                    close_run()
                continue
            if c0 == "T":
                m = _TOOL.match(line)
                if m:
                    tool = int(m.group(1))
                    close_run()
                continue
            code = line.split(";", 1)[0].split()
            if not code:
                continue
            c = code[0]
            if c in ("M106", "M107", "M104", "M109"):
                mw = {k: float(v) for k, v in _MWORD.findall(line.split(";", 1)[0][len(c):])}
                if c == "M107":
                    if mw.get("P", 0) == 0:
                        fan = 0
                elif c == "M106":
                    if mw.get("P", 0) == 0 and "S" in mw:
                        fan = int(round(max(0.0, min(255.0, mw["S"])) / 255 * 100))
                elif "S" in mw:
                    temps[int(mw["T"]) if "T" in mw else tool] = mw["S"]
                close_run()
                continue
            if c == "M83":
                rel_e = True
            elif c == "M82":
                rel_e = False
            elif c == "G90":
                absolute_xy = True
            elif c == "G91":
                absolute_xy = False
            elif c == "G92":
                w = {k: float(v) for k, v in _WORD.findall(line.split(";", 1)[0])}
                if "E" in w:
                    e = w["E"]
            elif c in ("G0", "G1", "G2", "G3"):
                w = {k: float(v) for k, v in _WORD.findall(line.split(";", 1)[0])}
                nx = (w["X"] if absolute_xy else x + w["X"]) if "X" in w else x
                ny = (w["Y"] if absolute_xy else y + w["Y"]) if "Y" in w else y
                if "Z" in w:
                    z = w["Z"] if absolute_xy else z + w["Z"]
                    z_known = True
                if "F" in w and w["F"] > 0:
                    feed = w["F"]
                extruding = False
                de = 0.0
                if "E" in w:
                    de = w["E"] if rel_e else w["E"] - e
                    extruding = de > 0
                    # net filament per tool: a retract and its unretract cancel, as in the slicer's own count
                    tool_e[tool] = tool_e.get(tool, 0.0) + de
                    e = e + w["E"] if rel_e else w["E"]
                    if de < 0 and not retracted:
                        retracted = True
                        if cur is not None:
                            cur.retractions += 1
                            cur.retract_pts.extend((x, y))
                    elif de > 0:
                        retracted = False
                moved = nx != x or ny != y
                if moved:
                    if cur is None:
                        new_layer(None)
                    kind: str | None = typ if extruding else (WIPE if wiping else TRAVEL)
                    if extruding and not saw_layer_change and z_known and cur is not None:
                        # no ;LAYER_CHANGE in this file: a new layer starts where extrusion changes Z
                        if cur.z is not None and abs(z - cur.z) > 1e-6:
                            new_layer(z)
                        elif cur.z is None:
                            cur.z = z
                    spd = round(feed / 60, 1) if feed else None
                    if spd is not None:
                        spd = floats.setdefault(spd, spd)
                    rfan = fan if extruding else None
                    rtemp = (temps.get(tool, temps.get(None)) if extruding else None)
                    if (run is None or run.typ != kind or run.tool != tool or run.width != (width if extruding else None)
                            or run.speed != spd or run.fan != rfan or run.temp != rtemp):
                        close_run()
                        run = Run(kind, tool, width if extruding else None, speed=spd, fan=rfan, temp=rtemp,
                                  offset=line_start)
                        run.pts.extend((x, y))
                    pts = [(nx, ny)] if c in ("G0", "G1") else _arc(
                        x, y, nx, ny, w.get("I", 0.0), w.get("J", 0.0), c == "G2")
                    seg = 0.0
                    px, py = x, y
                    for qx, qy in pts:
                        run.pts.extend((qx, qy))
                        seg += math.hypot(qx - px, qy - py)
                        px, py = qx, qy
                    if feed and cur is not None:
                        secs = seg / (feed / 60)
                        cur.time_s += secs
                        cur.timed = True
                        if extruding:
                            run.secs += secs
                            run.e_mm3 += de * area(tool)
                    if extruding:
                        moves += 1
                x, y = nx, ny
        close_run()
    if orca_total is None and complete:
        orca_total = _tail_estimate(p)
    _scale_times(layers, orca_total if complete else None)
    tp = _finish(layers, bed, colours, complete, moves)
    tp.file_bytes = size
    tp.tool_filament = tool_e
    try:
        tp.use = read_filament_use(p)
    except OSError:
        tp.use = None
    tp.time_source = ("orca_scaled" if orca_total and complete else "feedrate") if any(L.timed for L in layers) else None
    return tp


def _tail_estimate(p: Path) -> float | None:
    """Orca also writes its estimate in the block at the END of the file; the parse reads it there if the head had none."""
    size = p.stat().st_size
    with p.open("rb") as f:
        f.seek(max(0, size - 512 * 1024))
        for raw in f.read().decode("utf-8", "replace").splitlines():
            m = _EST.match(raw.strip())
            if m:
                return _duration_s(m.group(1))
    return None


def _scale_times(layers: list[ToolLayer], orca_total: float | None) -> None:
    ours = sum(L.time_s for L in layers if L.timed)
    if orca_total and ours > 0:
        k = orca_total / ours
        for L in layers:
            L.time_s *= k


def _finish(layers: list[ToolLayer], bed: list[float] | None, colours: list[str], complete: bool,
            moves: int) -> Toolpaths:
    tp = Toolpaths(layers=layers, bed=bed, filament_colours=colours, complete=complete, moves_seen=moves)
    _measure(tp)
    if sum(r.count for L in layers for r in L.runs if r.typ not in (TRAVEL, WIPE)) > MAX_TOTAL_POINTS:
        # The legend's lengths and the per-tool lengths are taken from the FULL geometry, above, and kept: simplifying
        # drops runs of infill and thins curves, and a length measured afterwards would understate them. Only the frame
        # and bounds are re-measured, because they describe what is actually sent.
        exact_totals, exact_tools = tp.totals, tp.tool_length
        _simplify_all(tp)
        _measure(tp)
        tp.totals, tp.tool_length = exact_totals, exact_tools
    tp.shown_moves = sum(max(r.count - 1, 0) for L in layers for r in L.runs if r.typ not in (TRAVEL, WIPE))
    tp.ranges = _ranges(tp)
    return tp


def _ranges(tp: Toolpaths) -> dict[str, list[float]]:
    """Each scalar's lowest and highest value over PRINTING runs (and layer time over layers that print), so every client
    draws the same scale. A scalar no run carries is absent rather than [0, 0]."""
    acc: dict[str, list[float]] = {}

    def see(k: str, v: float | None) -> None:
        if v is None:
            return
        a = acc.get(k)
        if a is None:
            acc[k] = [v, v]
        else:
            a[0], a[1] = min(a[0], v), max(a[1], v)

    for L in tp.layers:
        printed = False
        for r in L.runs:
            if r.typ in (TRAVEL, WIPE):
                continue
            printed = True
            see("speed", r.speed)
            see("fan", None if r.fan is None else float(r.fan))
            see("temp", r.temp)
            see("flow", None if r.flow is None else round(r.flow, 2))
            see("width", r.width)
        if printed:
            see("height", L.height)
            see("layer_time", round(L.time_s, 1) if L.timed else None)
    return acc


def _measure(tp: Toolpaths) -> None:
    """Totals, bounds, and the fixed 16-bit frame, all over EXTRUDING runs (travel is not part of the model)."""
    totals: dict[str | None, list[float]] = {}
    tool_len: dict[int | None, float] = {}
    lo_x = lo_y = math.inf
    hi_x = hi_y = -math.inf
    for L in tp.layers:
        for r in L.runs:
            if r.typ in (TRAVEL, WIPE):
                continue
            ln = 0.0
            for i in range(1, r.count):
                ln += math.hypot(r.pts[2 * i] - r.pts[2 * i - 2], r.pts[2 * i + 1] - r.pts[2 * i - 1])
            t = totals.setdefault(r.typ, [0.0, 0])
            t[0] += ln
            t[1] += r.count - 1
            tool_len[r.tool] = tool_len.get(r.tool, 0.0) + ln
            for i in range(r.count):
                px, py = r.pts[2 * i], r.pts[2 * i + 1]
                lo_x, hi_x, lo_y, hi_y = min(lo_x, px), max(hi_x, px), min(lo_y, py), max(hi_y, py)
    tp.totals, tp.tool_length = totals, tool_len
    tp.bounds = [lo_x, lo_y, hi_x, hi_y] if lo_x != math.inf else None
    # The frame must also hold travel and wipe points, which can sit outside the model (a purge line, a wipe tower).
    fx0, fy0, fx1, fy1 = (tp.bounds or [0.0, 0.0, 0.0, 0.0])
    for L in tp.layers:
        for r in L.runs:
            if r.typ in (TRAVEL, WIPE):
                for i in range(r.count):
                    px, py = r.pts[2 * i], r.pts[2 * i + 1]
                    fx0, fx1, fy0, fy1 = min(fx0, px), max(fx1, px), min(fy0, py), max(fy1, py)
    if tp.bed:
        fx0, fy0, fx1, fy1 = min(fx0, tp.bed[0]), min(fy0, tp.bed[1]), max(fx1, tp.bed[2]), max(fy1, tp.bed[3])
    extent = max(fx1 - fx0, fy1 - fy0, 0.01)
    tp.unit = max(0.01, math.ceil(extent / 65535 * 100) / 100)
    tp.origin = (fx0, fy0)


def _simplify_all(tp: Toolpaths) -> None:
    """The whole print is over ``MAX_TOTAL_POINTS``: thin every run with growing tolerance until it fits. Lines of
    infill are single segments and cannot thin, so a model made mostly of them also loses runs (every other one) as a
    last step. The reply says how many moves the file really has (``simplified_from``)."""
    tp.simplified_from = tp.moves_seen
    for tol in (0.02, 0.05, 0.1, 0.2, 0.4, 0.8):
        for L in tp.layers:
            for r in L.runs:
                if r.count > 2:
                    r.pts = rdp(r.pts, tol)
        if sum(r.count for L in tp.layers for r in L.runs if r.typ not in (TRAVEL, WIPE)) <= MAX_TOTAL_POINTS:
            return
    for L in tp.layers:
        ex = [r for r in L.runs if r.typ not in (TRAVEL, WIPE)]
        drop = {id(r) for r in ex[1::2]}
        L.runs = [r for r in L.runs if id(r) not in drop]


# --------------------------------------------------------------------------------------------------- the wire
def _quantise(tp: Toolpaths, pts: array) -> bytes:
    ox, oy, u = tp.origin[0], tp.origin[1], tp.unit
    out = array("H")
    for i in range(0, len(pts), 2):
        out.append(min(65535, max(0, int(round((pts[i] - ox) / u)))))
        out.append(min(65535, max(0, int(round((pts[i + 1] - oy) / u)))))
    if struct.pack("=H", 1) != struct.pack("<H", 1):
        out.byteswap()
    return out.tobytes()


def type_table(tp: Toolpaths) -> list[str | None]:
    """The feature names in this print, in a stable order, with None (unknown) last when present. A run's ``type`` on
    the wire is an index into this list; travel and wipe are not in it (they are index -1 and -2)."""
    # From the whole-print totals AS WELL AS the surviving runs: a feature simplification removed every run of is still a
    # row in the legend (with its true length), not a feature that silently vanished.
    names = sorted({r.typ for L in tp.layers for r in L.runs if r.typ not in (None, TRAVEL, WIPE)}
                   | {k for k in tp.totals if k is not None})
    if any(r.typ is None for L in tp.layers for r in L.runs) or None in tp.totals:
        names.append(None)
    return names


def filament_rows(tp: Toolpaths) -> tuple[list[dict[str, Any]], float | None, bool]:
    """One row per tool the print drew with: its colour, the FILAMENT it uses in millimetres, and its weight in grams.

    Grams are the slicer's own figure when the file states one for that tool (Orca, PrusaSlicer, Bambu Studio all do).
    Otherwise they are worked out from the filament the G-code pushes (the sum of E) times the filament's cross-section and
    density (the file's, or PLA's 1.24 g/cm3), and the row says ``grams_estimated``. ``length_mm`` was once the nozzle's
    path length, about 30 times the filament (a 191 g print read as 1.8 km); it is the filament now. Returns (rows, total
    grams, whether any figure is an estimate)."""
    use = tp.use or FilamentUse()
    keys = sorted(tp.tool_length, key=lambda k: (k is None, k or 0))
    rows: list[dict[str, Any]] = []
    estimated = False
    for k in keys:
        mm = use.mm.get(k) if k is not None else None
        if mm is None:
            mm = max(tp.tool_filament.get(k, 0.0), 0.0)
        g = use.grams.get(k) if k is not None else None
        if g is None and k is None and len(keys) == 1 and use.total_g is not None:
            g = use.total_g                 # a one-tool file that never names a tool (no T<n>): the file's own total
        est = g is None
        if est:
            i = k if k is not None else 0
            d = use.diameters[i] if i < len(use.diameters) else (use.diameters[0] if use.diameters else DEFAULT_FILAMENT_DIAMETER)
            rho = use.densities[i] if i < len(use.densities) else (use.densities[0] if use.densities else DEFAULT_FILAMENT_DENSITY)
            g = mm * math.pi * d * d / 4 * rho / 1000      # mm3 -> cm3 -> g
            estimated = True
        rows.append({"index": k,
                     "colour": (tp.filament_colours[k] if k is not None and k < len(tp.filament_colours) else None),
                     "length_mm": round(mm, 1), "grams": round(g, 2), "grams_estimated": est})
    total: float | None = round(sum(r["grams"] for r in rows), 2) if rows else None
    if rows and not estimated and use.total_g is not None and set(use.grams) <= {r["index"] for r in rows}:
        total = use.total_g                 # the slicer's own total, when every tool it counted has a row
    return rows, total, estimated


def summary(tp: Toolpaths, source: dict[str, Any]) -> dict[str, Any]:
    types = type_table(tp)
    tool_rows, grams_total, estimated = filament_rows(tp)
    total_len = sum(v[0] for v in tp.totals.values()) or 1.0
    out: dict[str, Any] = {
        "version": 1, "source": source, "layer_count": len(tp.layers), "complete": tp.complete,
        "layers": [[L.z, L.height, round(L.time_s, 1) if L.timed else None, L.retractions] for L in tp.layers],
        # Where each layer starts in the file, in bytes, and the file's size: with the printer's own file_position and
        # file_size, a client can tell which layer is printing NOW and how far into it, the way Mainsail's viewer does.
        # Only meaningful when the printer's file_size equals file_bytes (the same file, byte for byte).
        "layer_offsets": [L.offset for L in tp.layers],
        "file_bytes": tp.file_bytes,
        "unit": tp.unit, "origin": list(tp.origin),
        "bed": tp.bed, "bounds": tp.bounds,
        "types": [{"name": t, "length_mm": round(tp.totals.get(t, [0.0, 0])[0], 1),
                   "share": round(tp.totals.get(t, [0.0, 0])[0] / total_len, 4),
                   "moves": int(tp.totals.get(t, [0.0, 0])[1])} for t in types],
        "tools": tool_rows,
        "grams_total": grams_total,
        "grams_estimated": estimated,
        "filament_colours": tp.filament_colours,
        "has_travel": any(r.typ in (TRAVEL, WIPE) for L in tp.layers for r in L.runs),
        "window_json_bytes": WINDOW_JSON_BYTES,
        "features": ["scalars"],
        "ranges": tp.ranges,
        "estimated_time_s": round(sum(L.time_s for L in tp.layers), 1) if any(L.timed for L in tp.layers) else None,
        "time_source": tp.time_source,
    }
    # `moves` is what the reply shows; `simplified_from` is what the file has, and is present only when they differ.
    out["moves"] = tp.shown_moves
    if tp.simplified_from:
        out["simplified_from"] = tp.simplified_from
    return out


def _layer_wire(tp: Toolpaths, L: ToolLayer, types: list[str | None], travel: bool, tol: float,
                scalars: bool = False) -> tuple[dict[str, Any], int]:
    runs, blob, simplified = [], bytearray(), False
    styles: list[list[Any]] = []
    style_index: dict[tuple, int] = {}
    for r in L.runs:
        if r.typ in (TRAVEL, WIPE) and not travel:      # Orca hides both by default, and so do we
            continue
        pts = r.pts
        if tol > 0 and r.count > 2:
            thin = rdp(pts, tol)
            simplified = simplified or len(thin) < len(pts)
            pts = thin
        if len(pts) < 4:
            continue
        idx = -1 if r.typ == TRAVEL else -2 if r.typ == WIPE else types.index(r.typ)
        row: list[Any] = [idx, -1 if r.tool is None else r.tool, r.width, len(pts) // 2]
        if scalars:
            # ASKED FOR (``scalars: true``), so an app that does not ask gets exactly the four fields it always had. The
            # fifth field indexes the layer's ``styles`` table, [speed, fan, temp, flow]: most runs in a layer share a
            # handful of those, so a table is far smaller than four numbers on every run (measured on a 368 MB file).
            st = (r.speed, r.fan, None if r.temp is None else round(r.temp, 1),
                  None if r.flow is None else round(r.flow, 1))
            si = style_index.get(st)
            if si is None:
                si = style_index[st] = len(styles)
                styles.append(list(st))
            row.append(si)
            # sixth: where in the file this run starts, in bytes from the layer's own start (layer_offsets), so the
            # printer's file_position says which run of the layer is printing now (Mainsail's live toolhead)
            row.append(r.offset - L.offset if r.offset is not None and L.offset is not None else None)
        runs.append(row)
        blob += _quantise(tp, pts)
    d = {"n": L.number, "runs": runs, "points": base64.b64encode(bytes(blob)).decode("ascii")}
    if scalars:
        d["styles"] = styles
        if len(L.retract_pts) >= 2:
            d["retracts"] = base64.b64encode(_quantise(tp, L.retract_pts)).decode("ascii")
    if simplified:
        d["simplified"] = True
    return d, (len(d["points"]) + (36 if scalars else 24) * len(runs) + 30 * len(styles) + len(d.get("retracts", ""))
               + 48)


def _fit_by_dropping(tp: Toolpaths, L: ToolLayer, types: list[str | None], travel: bool, scalars: bool,
                     budget: int) -> tuple[dict[str, Any], int]:
    """The last resort for one huge layer: keep the longest runs that fit, in FILE order. LINEAR: each run's cost is measured
    once on its own. (It used to rebuild the whole trial layer for every run, which is quadratic: measured, 234 s for one
    10,000-run layer of the user's 505 MB Borealis once the scalar fields made it not fit.) A run measured alone also pays
    for its own style-table entry, so the sum over-estimates and the result fits."""
    def layer(runs: list[Run], retracts: bool) -> ToolLayer:
        return ToolLayer(L.number, L.z, L.height, runs, offset=L.offset,
                         retract_pts=L.retract_pts if retracts else array("f"))
    base = _layer_wire(tp, layer([], True), types, travel, 3.2, scalars)[1]
    cost = {id(r): _layer_wire(tp, layer([r], False), types, travel, 3.2, scalars)[1] - 48 for r in L.runs}
    room, chosen = budget - base, set()
    for r in sorted(L.runs, key=lambda r: -r.count):
        c = cost[id(r)]
        if c <= room:
            chosen.add(id(r))
            room -= c
    keep = [r for r in L.runs if id(r) in chosen]
    d, size = _layer_wire(tp, layer(keep, True), types, travel, 3.2, scalars)
    for _ in range(3):
        # The measured-alone costs over-state (shared style entries, JSON commas), so use the room that is really
        # left, scaled by how far the estimate was out, to take more of the remaining runs.
        est = sum(cost[i] for i in chosen)
        if size >= budget * 0.95 or est <= 0 or size <= base:
            break
        room = (budget * 0.98 - size) * est / (size - base)
        added = False
        for r in sorted(L.runs, key=lambda r: -r.count):
            if id(r) not in chosen and cost[id(r)] <= room:
                chosen.add(id(r))
                room -= cost[id(r)]
                added = True
        if not added:
            break
        trial = [r for r in L.runs if id(r) in chosen]
        td, tsize = _layer_wire(tp, layer(trial, True), types, travel, 3.2, scalars)
        if tsize > budget:
            break
        keep, d, size = trial, td, tsize
    while size > budget and keep:                 # never expected; a guard so the reply always fits
        keep = keep[: len(keep) * 9 // 10]
        d, size = _layer_wire(tp, layer(keep, True), types, travel, 3.2, scalars)
    d["simplified"] = True
    return d, size


def _split_layer(tp: Toolpaths, L: ToolLayer, types: list[str | None], travel: bool, scalars: bool,
                 budget: int) -> list[dict[str, Any]]:
    """ONE LAYER TOO BIG FOR A REPLY, SENT WHOLE IN SEVERAL PARTS instead of thinned.

    A dense top layer is not big in POINTS but in RUNS: the 8,433 two-point top-surface lines and the variable-width gap-fill beads
    of a name tile each carry a ~40-byte row, so a 15,000-run layer is ~740 KB however little it is thinned. Thinning
    (Douglas-Peucker up to 3.2 mm) cannot shrink a two-point run, so it only flattened every curve of the lettering into long
    straight chords (AB_name_tiles_U1: "spidery, broken" letters on a good file). The parts keep every move: the layer's runs, in
    file order, cut into consecutive pieces that each fit ``budget``. Each piece is a complete layer dict with ``part`` (0-based)
    and ``parts``; the retraction markers ride on part 0."""
    runs = [r for r in L.runs if not (r.typ in (TRAVEL, WIPE) and not travel)]
    row = 36 if scalars else 24
    est = {id(r): row + int(len(r.pts) // 2 * 5.4) + 8 for r in runs}

    def layer(rs: list[Run], retracts: bool) -> ToolLayer:
        return ToolLayer(L.number, L.z, L.height, rs, offset=L.offset,
                         retract_pts=L.retract_pts if retracts else array("f"))

    chunks: list[list[Run]] = []
    cur: list[Run] = []
    used = 0
    target = int(budget * 0.8)
    for r in runs:
        if cur and used + est[id(r)] > target:
            chunks.append(cur)
            cur, used = [], 0
        cur.append(r)
        used += est[id(r)]
    if cur or not chunks:
        chunks.append(cur)
    out: list[dict[str, Any]] = []
    todo = list(reversed(chunks))
    while todo:
        rs = todo.pop()
        d, size = _layer_wire(tp, layer(rs, not out), types, travel, 0.0, scalars)
        if size > budget and len(rs) > 1:          # the estimate was low: halve it and try again
            h = len(rs) // 2
            todo.append(rs[h:])
            todo.append(rs[:h])
            continue
        out.append(d)
    for k, d in enumerate(out):
        d["part"] = k
        d["parts"] = len(out)
    return out


def window(tp: Toolpaths, first: int, count: int, *, travel: bool = False,
           budget: int = WINDOW_JSON_BYTES, scalars: bool = False, part: int = 0,
           parts: bool = False) -> dict[str, Any]:
    """Layers ``first`` .. up to ``count`` of them (1-based), stopping when the JSON would pass ``budget``.

    ``next`` is the first layer NOT in this reply (None at the end of the print), so a caller loops until it is None.
    A layer that cannot fit even alone is thinned (Douglas-Peucker with growing tolerance, then dropped runs) until
    it does, and marked ``simplified``: it is still the layer, with fewer points. At least one layer is always
    returned, so the loop always advances."""
    types = type_table(tp)
    n = len(tp.layers)
    if first < 1 or first > n:
        raise ToolpathError(f"This print has {n} layers, so layer {first} does not exist.",
                            "Ask for a layer between 1 and %d." % n)
    count = max(1, min(count, MAX_WINDOW_LAYERS))
    out: list[dict[str, Any]] = []
    used = 0
    i = first
    while i <= n and len(out) < count:
        L = tp.layers[i - 1]
        d, size = _layer_wire(tp, L, types, travel, 0.0, scalars)
        if size > budget and parts:
            # A client that can put a layer back together asks for it in parts rather than thinned (see `_split_layer`).
            # The oversize layer starts a reply of its own: whatever came before it goes out first.
            if out:
                break
            pieces = _split_layer(tp, L, types, travel, scalars, budget)
            k = max(0, min(part, len(pieces) - 1))
            if k + 1 < len(pieces):
                return {"version": 1, "from": first, "layers": [pieces[k]], "next": i, "next_part": k + 1}
            return {"version": 1, "from": first, "layers": [pieces[k]], "next": i + 1 if i + 1 <= n else None}
        if size > budget:
            for tol in (0.02, 0.05, 0.1, 0.2, 0.4, 0.8, 1.6, 3.2):
                d, size = _layer_wire(tp, L, types, travel, tol, scalars)
                if size <= budget:
                    break
            if size > budget:                   # still too big: keep fewer runs, longest first
                d, size = _fit_by_dropping(tp, L, types, travel, scalars, budget)
        if out and used + size > budget:
            break
        out.append(d)
        used += size
        i += 1
    return {"version": 1, "from": first, "layers": out, "next": i if i <= n else None}


# ---------------------------------------------------------------------------------------------------- the cache
_CACHE: dict[tuple[str, int, int], Toolpaths] = {}
_CACHE_MAX = 3


def _key(path: str | Path) -> tuple[str, int, int] | None:
    try:
        st = Path(path).stat()
    except OSError:
        return None
    return (str(Path(path).resolve()), st.st_mtime_ns, st.st_size)


@dataclass
class _Job:
    progress: float = 0.0
    error: ToolpathError | None = None
    done: bool = False


_JOBS: dict[tuple[str, int, int], _Job] = {}
_LOCK = threading.Lock()
# ONE big read at a time: a 505 MB print peaks at 1.6 GB while it is read, and three opened at once would be three of
# those. A second file waits its turn (its progress stays at 0 until it starts).
_ONE_AT_A_TIME = threading.Semaphore(1)


def cached(path: str | Path) -> Toolpaths | None:
    k = _key(path)
    return _CACHE.get(k) if k else None


def _remember(k: tuple[str, int, int], tp: Toolpaths) -> None:
    with _LOCK:
        while len(_CACHE) >= _CACHE_MAX:
            _CACHE.pop(next(iter(_CACHE)))
        _CACHE[k] = tp


def background(path: str | Path) -> tuple[Toolpaths | None, float]:
    """THE BACKGROUND PATH. The parsed print if it is ready, else (None, share read so far) after making sure ONE thread is
    reading it. A file that could not be read raises its ToolpathError (once; asking again starts a fresh attempt).
    The whole file is read with no time budget, so the answer is never a print with its top layers cut off."""
    k = _key(path)
    if k is None:
        raise ToolpathError("The hub could not read this file.", "Check the file is still where it was.")
    with _LOCK:
        hit = _CACHE.get(k)
        if hit is not None and hit.complete:
            return hit, 1.0
        job = _JOBS.get(k)
        if job is not None and job.done:
            _JOBS.pop(k, None)
            if job.error is not None:
                raise job.error
            job = None
        if job is None:
            job = _JOBS[k] = _Job()

            def work(j: _Job = job) -> None:
                def tick(f: float) -> None:
                    j.progress = f
                try:
                    with _ONE_AT_A_TIME:
                        tp = parse(path, None, max_bytes=MAX_BACKGROUND_BYTES, progress=tick)
                    _remember(k, tp)
                    j.progress = 1.0
                except ToolpathError as e:
                    j.error = e
                except Exception as e:                       # noqa: BLE001 -- reported to the app, never swallowed
                    j.error = ToolpathError("The hub could not read this G-code.", f"It stopped with: {type(e).__name__}.")
                finally:
                    j.done = True

            threading.Thread(target=work, name="toolpaths-parse", daemon=True).start()
        progress = job.progress
    hit = _CACHE.get(k)
    if hit is not None and hit.complete:
        return hit, 1.0
    return None, progress


def toolpaths_for(path: str | Path) -> Toolpaths:
    """Parsed once per (path, mtime, size): scrubbing a 750-layer print is dozens of window requests, and each must
    not re-read 35 MB. An edited or re-sliced file is re-read."""
    try:
        st = Path(path).stat()
        key = (str(Path(path).resolve()), st.st_mtime_ns, st.st_size)
    except OSError:
        return parse(path)
    hit = _CACHE.get(key)
    if hit is None:
        hit = parse(path)
        _remember(key, hit)
    return hit
