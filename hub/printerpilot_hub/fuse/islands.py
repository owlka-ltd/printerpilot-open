"""Count the separate pieces of plastic on a sliced layer. This is the measurement that diagnosed the fault and the one
that proves the fix.

An "island" is a connected patch of extruded plastic on one layer. A solid keychain has one island per layer (per
colour part); a keychain built from 32 loose pixels has dozens, and every boundary between two islands is a place two
extrusions lie side by side with nothing joining them. Counting them before and after is therefore both the diagnosis
and the proof.

HOW. Every extruding move in a layer is drawn as a line one nozzle-width thick on a fine grid; two lines that come
within a width of each other merge, just as two beads of plastic fuse. Connected patches are then counted by walking the
RUNS of filled cells in each row (a run is a stretch of consecutive filled cells) and joining runs that touch the runs in
the row above, which is a few thousand steps for a layer rather than the millions of cells in it. Pure Python plus Pillow
(already a hub dependency): no numpy, no scipy.

The line width matters: the nozzle's, not the slicer's setting for it. 0.42 mm reproduces the counts measured by hand
(152 islands on the unfixed paddle plate).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from statistics import median
from typing import Any

from PIL import Image, ImageDraw

LINE_MM = 0.42
RES_MM = 0.05
SMALL_MM = 6.0
MAX_LAYERS = 5000

_X = re.compile(r"X(-?[\d.]+)")
_Y = re.compile(r"Y(-?[\d.]+)")
_E = re.compile(r"E(-?[\d.]+)")


def layers(path: str | Path, walls_only: bool = False) -> list[list[tuple[float, float, float, float]]]:
    """The extruding segments (x0, y0, x1, y1) of every layer, in file order. With ``walls_only`` only the wall loops
    (and gap fill, which joins them) count, when the file labels its moves with ``;TYPE:``; a file without labels keeps
    every move, since there is nothing to tell them apart by."""
    out: list[list[tuple[float, float, float, float]]] = []
    cur: list[tuple[float, float, float, float]] | None = None
    x = y = 0.0
    absolute_e = False
    last_e = 0.0
    kind = ""
    with open(path, errors="replace") as fh:
        for line in fh:
            if line.startswith(";LAYER_CHANGE"):
                cur = []
                out.append(cur)
                if len(out) > MAX_LAYERS:
                    break
                continue
            if line.startswith(";TYPE:"):
                kind = line[6:].strip().lower()
                continue
            if line.startswith("M82"):
                absolute_e = True
            elif line.startswith("M83"):
                absolute_e = False
            elif line.startswith(("G92",)) and "E" in line:
                m = _E.search(line)
                last_e = float(m.group(1)) if m else 0.0
            elif line.startswith(("G1", "G0")):
                mx, my, me = _X.search(line), _Y.search(line), _E.search(line)
                nx = float(mx.group(1)) if mx else x
                ny = float(my.group(1)) if my else y
                if me:
                    e = float(me.group(1))
                    extruding = (e > last_e) if absolute_e else e > 0
                    if absolute_e:
                        last_e = e
                    if extruding and cur is not None and (mx or my) and (not walls_only or not kind or "wall" in kind
                                                                           or "gap" in kind):
                        cur.append((x, y, nx, ny))
                x, y = nx, ny
    return out


def _runs(row: bytes, filled: bool) -> list[tuple[int, int]]:
    return [(m.start(), m.end()) for m in re.finditer(rb"[^\x00]+" if filled else rb"\x00+", row)]


def _overlapping(p: list[tuple[int, int]], q: list[tuple[int, int]]):
    """Pairs (i, j) of runs, one from each of two rows, that share at least one column."""
    j = 0
    for i, (a, b) in enumerate(p):
        while j < len(q) and q[j][1] <= a:
            j += 1
        k = j
        while k < len(q) and q[k][0] < b:
            yield i, k
            k += 1


def _label(rows: list[list[tuple[int, int]]], track_box: bool) -> tuple[list[list[int]], list[int], list[list[int]]]:
    """Connect runs row to row. -> (id of every run, union-find parent, bounding box [x0, y0, x1, y1] per run id)."""
    parent: list[int] = []
    box: list[list[int]] = []
    ids: list[list[int]] = []

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for r, runs in enumerate(rows):
        mine = []
        for a, b in runs:
            parent.append(len(parent))
            if track_box:
                box.append([a, r, b, r + 1])
            mine.append(len(parent) - 1)
        ids.append(mine)
        if r:
            for i, k in _overlapping(runs, rows[r - 1]):
                ra, rb = find(mine[i]), find(ids[r - 1][k])
                if ra != rb:
                    parent[rb] = ra
                    if track_box:
                        ba, bb = box[ra], box[rb]
                        ba[0], ba[1], ba[2], ba[3] = min(ba[0], bb[0]), min(ba[1], bb[1]), max(ba[2], bb[2]), max(ba[3], bb[3])
    for i in range(len(parent)):                    # flatten, so callers can read the root without a function
        parent[i] = find(i)
    return ids, parent, box


def count(segs: list[tuple[float, float, float, float]], res: float = RES_MM) -> list[float]:
    """The size (longest side of its box, mm) of every island on a layer.

    An island enclosed by another (the wall around a small void in the middle of a fused solid) is part of that solid and is
    not counted: only patches that touch the OUTSIDE, the empty region reaching the edge of the picture, are."""
    if not segs:
        return []
    pad = LINE_MM
    x0 = min(min(s[0], s[2]) for s in segs) - pad
    y0 = min(min(s[1], s[3]) for s in segs) - pad
    x1 = max(max(s[0], s[2]) for s in segs) + pad
    y1 = max(max(s[1], s[3]) for s in segs) + pad
    w, h = max(1, int((x1 - x0) / res) + 1), max(1, int((y1 - y0) / res) + 1)
    im = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(im)
    wpx = max(1, int(LINE_MM / res))
    for xa, ya, xb, yb in segs:
        d.line([((xa - x0) / res, (ya - y0) / res), ((xb - x0) / res, (yb - y0) / res)], fill=255, width=wpx)
    data = im.tobytes()
    filled = [_runs(data[r * w:(r + 1) * w], True) for r in range(h)]
    empty = [_runs(data[r * w:(r + 1) * w], False) for r in range(h)]
    f_ids, f_root, f_box = _label(filled, True)
    e_ids, e_root, _ = _label(empty, False)
    outside = {e_root[i] for i in e_ids[0] + e_ids[h - 1]}      # the picture is padded: row 0 is empty and is outside
    outer: set[int] = set()
    for r in range(h):
        for dr in (-1, 1):
            if 0 <= r + dr < h:
                for i, k in _overlapping(filled[r], empty[r + dr]):
                    if e_root[e_ids[r + dr][k]] in outside:
                        outer.add(f_root[f_ids[r][i]])
        for i, (a, b) in enumerate(filled[r]):                  # an empty run directly left or right in the same row
            for k, (ea, eb) in enumerate(empty[r]):
                if (eb == a or ea == b) and e_root[e_ids[r][k]] in outside:
                    outer.add(f_root[f_ids[r][i]])
    sizes: list[float] = []
    for root in outer:
        bx = f_box[root]
        sizes.append(max(bx[2] - bx[0], bx[3] - bx[1]) * res)
    return sizes


@dataclass
class Comparison:
    layer: int | None             # the layer compared (a typical busy one), None when no layer had a second island
    before: int | None            # islands on that layer in the unfixed slice
    after: int | None             # islands on that layer in the fixed slice
    layers_before: int
    layers_after: int

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


def series(path: str | Path) -> list[int]:
    """Island count on every layer of a sliced file (wall loops only)."""
    return [len(count(s)) for s in layers(path, walls_only=True)]


def pick_layer(before: list[int]) -> int | None:
    """A TYPICAL busy layer: of the half of layers with the most islands, the one at the median count. (The single busiest
    layer is often a first layer or a tool-change layer and says little; the middle of the busy stretch says what the
    print is like.) None when no layer has more than one island, because then there is nothing to fuse."""
    busy = [i for i, n in enumerate(before) if n > 1]
    if not busy:
        return None
    top = sorted(busy, key=lambda i: (-before[i], i))[:max(1, (len(before) + 1) // 2)]
    target = median(before[i] for i in top)
    return min(top, key=lambda i: (abs(before[i] - target), i))


def compare(before_gcode: str | Path, after_gcode: str | Path) -> Comparison:
    """Island counts on the same layer of the unfixed and the fixed slice."""
    nb, na = series(before_gcode), series(after_gcode)
    pick = pick_layer(nb[:min(len(nb), len(na))])
    if pick is None:
        return Comparison(None, None, None, len(nb), len(na))
    return Comparison(pick, nb[pick], na[pick], len(nb), len(na))
