"""A flat multicolour logo, split into one aligned part per colour: the half that needs no geometry kernel.

WHAT IT IS FOR. A customer has a logo (an SVG, or a PNG made of a few flat colours) and a printer with several heads (the
Snapmaker U1 has four). The ``logo`` design step turns the picture into a plaque where every colour is its own body, all in
one frame, each body assigned the head whose loaded reel is nearest in colour. The idea is the one in opoeta's MIT-licensed
OrcaSlicer plugin (split a multicolour SVG into aligned parts); nothing of that plugin's code is used or run here.

THIS MODULE holds everything that is plain data, so it is tested without the kernel:

  * ``cluster``: which colours of the picture are "the same colour" (CIEDE2000 within ``merge``, the metric
    ``colour_match`` already uses for reels) and which are kept when there are more than ``max_colours``;
  * ``label_png``: a PNG reduced to one colour number per pixel. Anti-aliased edge pixels, which sit BETWEEN two colours,
    are given the colour of their neighbours rather than becoming a thin ring of a third colour;
  * ``trace``: the outline of every patch of one colour, as polygons with holes, in pixel units;
  * ``plan_heads``: which head prints which colour (CIEDE2000 from ``colour_match``, one-to-one where it fits, weighted by
    area), or the customer's own choice, with a plain-English line for each;
  * ``write_parts_3mf``: ONE object made of several parts, each part carrying its own extruder, in Orca's own project
    layout, so the file slices as it is (see the comment above it for what was measured).

The geometry itself (extruding, subtracting one colour from another so no two parts share volume) is in ``builder.py``.

THE SMALLEST FEATURE. A 0.4 mm nozzle lays a line about 0.4 mm wide, and a feature needs two lines to exist at all, so a
patch of one colour narrower than ``MIN_FEATURE_MM`` (0.8 mm) everywhere, or smaller in area than a 0.8 mm square, is
dropped and counted, never silently printed as a smear. That is said to the customer in ``notes``.

THREAT MODEL: honest mistakes (a photo instead of a logo, a picture with hundreds of colours, a colour nobody loaded).
Not a hostile file: the picture is parsed by the same readers the existing picture step uses, inside the CAD sandbox.
"""
from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass, field
from html import escape
from typing import Any, Iterable, Sequence

from .. import colour_match

NOZZLE_MM = 0.4
MIN_FEATURE_MM = 2 * NOZZLE_MM            # two lines wide: the narrowest thing a 0.4 mm nozzle can print as a shape
MIN_AREA_MM2 = MIN_FEATURE_MM ** 2        # a speck smaller than a 0.8 mm square is dropped
MAX_PNG_PX = 400                          # the long side a PNG is worked at; 80 mm wide is 0.2 mm a pixel
CONFIDENT_DE = 6.0                        # a pixel this near a kept colour IS that colour; further is an edge blend
SEED_SHARE = 0.002                        # a PNG colour must cover this share of the picture to count as a colour
MAX_PICTURE_PX = 40_000_000             # a picture's declared canvas, checked before it is decoded
MAX_SVG_SHAPES = 400
MAX_LOOP_POINTS = 4000
SIMPLIFY_PX = 0.75                        # a traced staircase is straightened to within this many pixels: just over the
                                          # 0.71 px a 45-degree pixel staircase's corners stand off its true line


def hex_of(rgb: Sequence[float]) -> str:
    return "#%02X%02X%02X" % tuple(max(0, min(255, round(c))) for c in rgb[:3])


def over_white(r: float, g: float, b: float, a: float) -> tuple[float, float, float]:
    """A see-through colour as it looks on white paper (0..255 channels, alpha 0..1)."""
    return (r * a + 255 * (1 - a), g * a + 255 * (1 - a), b * a + 255 * (1 - a))


# ------------------------------------------------------------------------------------------------ which colours
@dataclass
class Clustering:
    colours: list[str]                     # kept colours, most area first: colour 1 is the biggest
    weights: list[float]                   # how much of the picture each covers (same units as the input weights)
    index_of: dict[str, int]               # every input colour -> its kept colour's index
    notes: list[str] = field(default_factory=list)


def cluster(weighted: Iterable[tuple[str, float]], merge: float, max_colours: int) -> Clustering:
    """Group colours that look the same and keep at most ``max_colours``.

    Heaviest first: each colour joins the first kept colour within ``merge`` (CIEDE2000), or starts a new one. A kept colour is
    REPRESENTED by its heaviest member, never an average, so a brand's exact pink stays that pink. Past ``max_colours``, the
    smallest colours are printed in the nearest kept one and that is said."""
    totals: dict[str, float] = {}
    for h, w in weighted:
        totals[h] = totals.get(h, 0.0) + float(w)
    order = sorted(totals, key=lambda h: (-totals[h], h))
    reps: list[str] = []
    rep_w: list[float] = []
    member: dict[str, int] = {}
    for h in order:
        hit = next((i for i, r in enumerate(reps) if (colour_match.delta_e(h, r) or 0.0) <= merge), None)
        if hit is None:
            reps.append(h)
            rep_w.append(0.0)
            hit = len(reps) - 1
        member[h] = hit
        rep_w[hit] += totals[h]
    notes: list[str] = []
    rank = sorted(range(len(reps)), key=lambda i: (-rep_w[i], i))
    keep, drop = rank[:max_colours], rank[max_colours:]
    if drop:
        notes.append(f"The picture has {len(reps)} colours and at most {max_colours} were asked for, so the "
                     f"{len(drop)} smallest {'is' if len(drop) == 1 else 'are'} printed in the nearest of the ones kept.")
    new_index = {old: k for k, old in enumerate(keep)}
    for old in drop:
        near = min(keep, key=lambda k: (colour_match.delta_e(reps[old], reps[k]) or 0.0, k))
        new_index[old] = new_index[near]
    weights = [0.0] * len(keep)
    for i, w in enumerate(rep_w):
        weights[new_index[i]] += w
    return Clustering([reps[i] for i in keep], weights, {h: new_index[i] for h, i in member.items()}, notes)


# ------------------------------------------------------------------------------------------------ a PNG, pixel by pixel
@dataclass
class Labelled:
    width: int
    height: int
    labels: list[list[int]]                # [row][col] -> kept colour index, or -1 for nothing (transparent)
    clustering: Clustering


def label_png(data: bytes, merge: float, max_colours: int) -> Labelled:
    """One kept colour per pixel. Transparent pixels are NOTHING (no material), not white."""
    from PIL import Image
    im = Image.open(io.BytesIO(data))
    # MEMORY IS BOUNDED BEFORE THE PIXELS ARE DECODED. A 1 MB PNG of one flat colour can declare a huge canvas; the size is
    # read from the header and refused past MAX_PICTURE_PX, and a JPEG is decoded straight at a reduced size (``draft``).
    if im.width * im.height > MAX_PICTURE_PX:
        raise ValueError(f"that picture is {im.width} x {im.height} pixels, more than a logo needs; save it smaller "
                         "(a few thousand pixels across is plenty)")
    im.draft("RGB", (MAX_PNG_PX, MAX_PNG_PX))
    im.load()
    # NOT ``reduce``: it averages blocks of pixels, which makes a band of blended colour along every edge, and on a flat
    # logo that band is big enough to count as a colour of its own (measured: a red box on white came back with a pink
    # third colour). Nearest-pixel resizing keeps only colours the picture really has.
    im = im.convert("RGBA")
    scale = min(1.0, MAX_PNG_PX / max(im.size))
    if scale < 1.0:
        im = im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))), Image.NEAREST)
    w, h = im.size
    px = list(im.get_flattened_data()) if hasattr(im, "get_flattened_data") else list(im.getdata())
    seen: dict[tuple[int, int, int, int], int] = {}
    for p in px:
        seen[p] = seen.get(p, 0) + 1
    solid = {p: hex_of(over_white(p[0], p[1], p[2], p[3] / 255)) for p in seen if p[3] >= 128}
    counts: dict[str, int] = {}
    for p, n in seen.items():
        if p in solid:
            counts[solid[p]] = counts.get(solid[p], 0) + n
    total = sum(counts.values())
    if not total:
        raise ValueError("every pixel of that picture is see-through, so there is nothing to print")
    # Only colours that cover a real share of the picture are colours; the rest are edge blends and noise.
    seeds = [(c, n) for c, n in counts.items() if n >= SEED_SHARE * total] or [max(counts.items(), key=lambda t: t[1])]
    cl = cluster(seeds, merge, max_colours)
    nearest: dict[str, tuple[int, float]] = {}
    for c in counts:
        dists = [(colour_match.delta_e(c, k) or 0.0, i) for i, k in enumerate(cl.colours)]
        d, i = min(dists)
        nearest[c] = (i, d)
    sure = min(CONFIDENT_DE, merge) if merge > 0 else CONFIDENT_DE
    labels = [[-1] * w for _ in range(h)]
    unsure: list[tuple[int, int, int]] = []
    for y in range(h):
        row = labels[y]
        for x in range(w):
            p = px[y * w + x]
            c = solid.get(p)
            if c is None:
                continue
            i, d = nearest[c]
            if d <= sure:
                row[x] = i
            else:
                row[x] = -2
                unsure.append((x, y, i))
    # Edge blends take the colour most of their sure neighbours have, working inwards; any left over take their nearest.
    while unsure:
        settled: list[tuple[int, int, int]] = []
        rest: list[tuple[int, int, int]] = []
        for x, y, i in unsure:
            votes: dict[int, int] = {}
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    xx, yy = x + dx, y + dy
                    if (dx or dy) and 0 <= xx < w and 0 <= yy < h and labels[yy][xx] >= 0:
                        votes[labels[yy][xx]] = votes.get(labels[yy][xx], 0) + 1
            if votes:
                settled.append((x, y, max(votes, key=lambda k: (votes[k], k == i, -k))))
            else:
                rest.append((x, y, i))
        if not settled:
            for x, y, i in rest:
                labels[y][x] = i
            break
        for x, y, i in settled:
            labels[y][x] = i
        unsure = rest
    _remove_hairlines(labels, w, h)
    return Labelled(w, h, labels, cl)


def _remove_hairlines(labels: list[list[int]], w: int, h: int, passes: int = 3) -> None:
    """A pixel with at most two neighbours of its own colour is a one-pixel line or a stray dot: give it the colour most of its
    neighbours have. It is what an anti-aliased edge leaves when its blend happens to equal a real third colour (a 30% blue
    over white IS the light blue of the PrinterPilot icon), which no per-pixel test can tell apart. A corner of a real shape
    has three neighbours of its own colour, so shapes keep their corners."""
    for _ in range(passes):
        changes = []
        for y in range(h):
            for x in range(w):
                me = labels[y][x]
                if me < 0:
                    continue
                same, votes = 0, {}
                for dy in (-1, 0, 1):
                    for dx in (-1, 0, 1):
                        xx, yy = x + dx, y + dy
                        if not (dx or dy) or not (0 <= xx < w and 0 <= yy < h):
                            continue
                        v = labels[yy][xx]
                        if v == me:
                            same += 1
                        elif v >= 0:
                            votes[v] = votes.get(v, 0) + 1
                if same <= 2 and votes:
                    changes.append((x, y, max(votes, key=lambda k: (votes[k], -k))))
        if not changes:
            return
        for x, y, v in changes:
            labels[y][x] = v


# ------------------------------------------------------------------------------------------------ outlines
Loop = list[tuple[float, float]]


def _area(loop: Sequence[tuple[float, float]]) -> float:
    return sum(loop[i][0] * loop[(i + 1) % len(loop)][1] - loop[(i + 1) % len(loop)][0] * loop[i][1]
               for i in range(len(loop))) / 2.0


def _inside(pt: tuple[float, float], loop: Sequence[tuple[float, float]]) -> bool:
    x, y = pt
    hit = False
    n = len(loop)
    for i in range(n):
        x1, y1 = loop[i]
        x2, y2 = loop[(i + 1) % n]
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            hit = not hit
    return hit


def _corners_only(loop: Loop) -> Loop:
    """Drop points in the middle of a straight run."""
    out: Loop = []
    n = len(loop)
    for i in range(n):
        a, b, c = loop[i - 1], loop[i], loop[(i + 1) % n]
        if (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0]) != 0:
            out.append(b)
    return out


def _dp(pts: Loop, tol: float) -> Loop:
    """Douglas-Peucker on an open run, keeping both ends."""
    if len(pts) < 3:
        return list(pts)
    keep = [False] * len(pts)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        i, j = stack.pop()
        (x1, y1), (x2, y2) = pts[i], pts[j]
        dx, dy = x2 - x1, y2 - y1
        norm = (dx * dx + dy * dy) ** 0.5
        best, at = -1.0, -1
        for k in range(i + 1, j):
            px, py = pts[k]
            d = abs(dy * (px - x1) - dx * (py - y1)) / norm if norm else ((px - x1) ** 2 + (py - y1) ** 2) ** 0.5
            if d > best:
                best, at = d, k
        if at >= 0 and best > tol:
            keep[at] = True
            stack.append((i, at))
            stack.append((at, j))
    return [p for p, k in zip(pts, keep) if k]


def simplify(loop: Loop, tol: float = SIMPLIFY_PX) -> Loop:
    """A traced pixel staircase straightened to within ``tol``. Split at the point farthest from the first, so a closed loop
    keeps its extremes. Returns the loop unchanged when straightening would leave fewer than three corners."""
    if len(loop) < 5:
        return loop
    far = max(range(len(loop)), key=lambda k: (loop[k][0] - loop[0][0]) ** 2 + (loop[k][1] - loop[0][1]) ** 2)
    a = _dp(loop[: far + 1], tol)
    b = _dp(loop[far:] + [loop[0]], tol)
    out = a[:-1] + b[:-1]
    return out if len(out) >= 3 and abs(_area(out)) > 0 else loop


@dataclass
class Region:
    """One patch of one colour: an outer outline and the holes in it, in PIXEL units with y DOWN (as the picture is)."""
    outer: Loop
    holes: list[Loop]
    pixels: int


def trace(labels: list[list[int]], label: int) -> list[Region]:
    """Every separate patch of ``label`` as an outline with holes, following pixel edges exactly.

    Each boundary edge is directed so the patch is on its right (y down); at a corner where two patches touch only
    diagonally the walk turns towards the patch it is on, so the two become separate outlines rather than one figure-8."""
    h, w = len(labels), len(labels[0]) if labels else 0

    def on(x: int, y: int) -> bool:
        return 0 <= x < w and 0 <= y < h and labels[y][x] == label

    out: dict[tuple[int, int], list[tuple[int, int]]] = {}
    count = 0
    for y in range(h):
        for x in range(w):
            if labels[y][x] != label:
                continue
            count += 1
            if not on(x, y - 1):
                out.setdefault((x + 1, y), []).append((x, y))
            if not on(x - 1, y):
                out.setdefault((x, y), []).append((x, y + 1))
            if not on(x, y + 1):
                out.setdefault((x, y + 1), []).append((x + 1, y + 1))
            if not on(x + 1, y):
                out.setdefault((x + 1, y + 1), []).append((x + 1, y))
    if not count:
        return []
    loops: list[Loop] = []
    while out:
        start = next(iter(out))
        loop: list[tuple[int, int]] = [start]
        prev = start
        cur = out[start].pop()
        if not out[start]:
            del out[start]
        while cur != start:
            loop.append(cur)
            nxt = out[cur]
            if len(nxt) == 1:
                choice = nxt[0]
            else:
                # Two ways on from a diagonal touch: take the RIGHT turn (y down), which keeps hugging the same pixel.
                dx, dy = cur[0] - prev[0], cur[1] - prev[1]
                choice = max(nxt, key=lambda q: -(dx * (q[1] - cur[1]) - dy * (q[0] - cur[0])))
            nxt.remove(choice)
            if not nxt:
                del out[cur]
            prev, cur = cur, choice
        loops.append(_corners_only([(float(a), float(b)) for a, b in loop]))
    outers = [lp for lp in loops if _area(lp) < 0]         # with y down and the patch on the right, outlines run "negative"
    holes = [lp for lp in loops if _area(lp) > 0]
    regions = [Region(o, [], 0) for o in outers]
    for hole in holes:
        # A point just inside the patch, beside the hole's first edge: a pixel centre, so never on any outline.
        (x1, y1), (x2, y2) = hole[0], hole[1]
        mx, my = (x1 + x2) / 2, (y1 + y2) / 2
        nx, ny = (-(y2 - y1), (x2 - x1))                    # the patch side of a hole edge
        ln = (nx * nx + ny * ny) ** 0.5 or 1.0
        probe = (mx + 0.5 * nx / ln, my + 0.5 * ny / ln)
        owners = [r for r in regions if _inside(probe, r.outer)]
        if owners:
            min(owners, key=lambda r: abs(_area(r.outer))).holes.append(hole)
    for r in regions:
        r.pixels = round(abs(_area(r.outer)) - sum(abs(_area(hh)) for hh in r.holes))
    return regions


# ------------------------------------------------------------------------------------------------ which head prints which colour
@dataclass(frozen=True)
class Head:
    tool: int                  # 0-based, as the printer numbers its heads; the 3MF's extruder is tool + 1
    colour_hex: str | None
    type: str | None = None
    name: str | None = None


def heads_from_materials(materials: Iterable[dict[str, Any]]) -> list[Head]:
    """The loaded reels a printer reported (``Printer.materials``) as heads a colour can go to. An empty slot is not one."""
    out = []
    for m in materials or []:
        if not isinstance(m, dict):
            continue
        t = m.get("tool", m.get("slot"))
        if not isinstance(t, int) or isinstance(t, bool) or t < 0:
            continue
        if not (m.get("colour_hex") or m.get("type")):
            continue
        out.append(Head(t, m.get("colour_hex"), m.get("type"), m.get("name")))
    return sorted(out, key=lambda hd: hd.tool)


def parse_heads_text(text: str | None, n: int) -> list[int] | None:
    """The customer's own choice, "2,1,4" (head numbers counted from 1, one per colour in the order shown). None for "auto".
    Raises ValueError with a plain sentence."""
    if text is None or text.strip().lower() in ("", "auto"):
        return None
    bits = [b.strip() for b in text.replace(";", ",").replace(" ", ",").split(",") if b.strip()]
    if not all(b.isdigit() and 1 <= int(b) <= 16 for b in bits):
        raise ValueError("the heads must be 'auto' or head numbers from 1 to 16, one per colour, like 2,1,4")
    if len(bits) != n:
        raise ValueError(f"the logo has {n} colour{'s' if n != 1 else ''}, so it needs {n} head number"
                         f"{'s' if n != 1 else ''} (or 'auto'), not {len(bits)}")
    return [int(b) for b in bits]


FAR_BANDS = ("same_family", "look")   # CIEDE2000 over 25: a visibly different colour, said so in words
MAX_ASSIGNMENTS = 200_000          # one-to-one assignments tried exactly; past this, each colour takes its nearest reel


def plan_heads(colours: Sequence[str], heads: Sequence[Head] | None, explicit: Sequence[int] | None,
               areas: Sequence[float] | None = None) -> list[dict[str, Any]]:
    """One row per colour: which head (``extruder``, counted from 1) prints it, the reel there, and how near it is.

    The customer's own numbers win. Otherwise one colour per head where there are enough heads, choosing the assignment with the least
    total CIEDE2000 distance (``colour_match.delta_e``) WEIGHTED BY AREA: a logo's backing covers most of it, so a near miss there
    shows far more than on a thin stripe. Measured on the PrinterPilot icon against a Snapmaker U1 reels (black, white, blue, yellow):
    the unweighted best put the cream backing on the YELLOW reel and the light-blue stripes on white; weighted, the backing goes on
    white. A colour type is not considered: a logo has no material of its own. With more colours than heads, colours share; with no
    printer named, colour 1 goes on head 1 and so on, and the row says the match was not checked."""
    by_tool = {hd.tool: hd for hd in heads or []}
    rows: list[dict[str, Any]] = []
    if explicit is not None:
        for i, (c, e) in enumerate(zip(colours, explicit)):
            hd = by_tool.get(e - 1)
            rows.append(_row(i, c, e, hd, "chosen", colour_match.nearness(colour_match.delta_e(c, hd.colour_hex))
                             if hd else None))
        return rows
    if not heads:
        return [_row(i, c, i + 1, None, "unchecked", None) for i, c in enumerate(colours)]
    hs = list(heads)
    total = sum(areas or []) or 0.0
    weight = [0.5 + (a / total if total else 0.0) for a in (areas or [0.0] * len(colours))]
    dist = [[colour_match.delta_e(c, hd.colour_hex) for hd in hs] for c in colours]
    cost = [[(100.0 if d is None else d) * weight[i] for d in dist[i]] for i in range(len(colours))]
    import itertools
    import math
    pick: list[int] | None = None
    if len(colours) <= len(hs) and math.perm(len(hs), len(colours)) <= MAX_ASSIGNMENTS:
        best = min(itertools.permutations(range(len(hs)), len(colours)),
                   key=lambda perm: (sum(cost[i][perm[i]] for i in range(len(colours))), perm))
        pick, how = list(best), "nearest loaded"
    else:
        pick, how = [min(range(len(hs)), key=lambda h: (cost[i][h], h)) for i in range(len(colours))], "shared"
    for i, (c, h) in enumerate(zip(colours, pick)):
        rows.append(_row(i, c, hs[h].tool + 1, hs[h], how, colour_match.nearness(dist[i][h])))
    return rows


def _row(i: int, colour: str, extruder: int, hd: Head | None, how: str, match: dict[str, Any] | None) -> dict[str, Any]:
    reel = (hd.name or hd.type or hd.colour_hex) if hd else None
    if how == "unchecked":
        words = f"Colour {i + 1} ({colour}) prints on head {extruder}. No printer was named, so this is not matched to a reel."
    elif hd is None:
        words = f"Colour {i + 1} ({colour}) prints on head {extruder}, which has nothing loaded."
    else:
        shared = " It shares that head with another colour, because there are more colours than loaded reels." \
            if how == "shared" else ""
        if match and match.get("band") in FAR_BANDS:
            # colour_match's own phrase for this band ("the same colour but a clearly different shade") was written for a
            # slicer's nominal colour against a reel of that colour; between two colours of a logo, pink against blue, it
            # would be false. So a far match is said as what it is.
            words = (f"Colour {i + 1} ({colour}) prints on head {extruder}: {reel} ({hd.colour_hex}), which is a different "
                     f"colour (nothing loaded is close). Load a reel nearer {colour}, or choose another head.{shared}")
        else:
            near = f", {match['phrase']}" if match and match.get("phrase") else ""
            words = f"Colour {i + 1} ({colour}) prints on head {extruder}: {reel} ({hd.colour_hex}){near}.{shared}"
    return {"colour": i + 1, "hex": colour, "extruder": extruder, "head": extruder,
            "far": bool(match and match.get("band") in FAR_BANDS),
            "reel": ({"hex": hd.colour_hex, "type": hd.type, "name": hd.name} if hd else None),
            "match": match, "how": how, "words": words}


# ------------------------------------------------------------------------------------------------ the file
# THE FORMAT IS ORCA'S OWN PROJECT LAYOUT, AND THAT WAS MEASURED, NOT ASSUMED (OrcaSlicer 2.4.2 command line):
#   * a plain 3MF (one object of parts, extruders in ``model_settings.config``) is read as "a 3mf from another vendor": the
#     parts arrive, but EVERY part prints from filament 1. So is a PrusaSlicer-style ``Slic3r_PE_model.config``;
#   * marked as a project (``BambuStudio:3mfVersion``) with parts in ``3D/Objects`` and a ``<plate>``, it crashes (exit -11)
#     unless ``Metadata/project_settings.config`` names six things: ``printer_settings_id``, ``print_settings_id``,
#     ``filament_settings_id``, ``printable_height``, ``nozzle_diameter`` and ``filament_colour``, found by removing keys
#     one at a time from a project Orca wrote itself. ``filament_colour`` must have one entry per filament the slice loads
#     ("filament_is_support's count 4 not equal to filament_colour's size 1", exit 251), so it is written for ``filaments``.
# The preset NAMES are placeholders: a slice always loads the printer's real presets with ``--load-settings``, which win.
# ``Application`` says PrinterPilot; Orca accepts that once the ``OrcaSlicer`` tag says which format version it is written in.
ORCA_FORMAT = "2.4.2"
_NS = ('xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" xmlns:BambuStudio="http://schemas.bambulab.com/package/2021" '
       'xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06" requiredextensions="p"')
_CT = ('<?xml version="1.0" encoding="UTF-8"?>\n<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\n'
       ' <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>\n'
       ' <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>\n'
       ' <Default Extension="png" ContentType="image/png"/>\n'
       ' <Default Extension="config" ContentType="text/xml"/>\n</Types>\n')
_RELS = ('<?xml version="1.0" encoding="UTF-8"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
         ' <Relationship Target="/3D/3dmodel.model" Id="rel-1" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>\n'
         '</Relationships>\n')
_OBJ_PATH = "3D/Objects/logo_parts.model"
_MODEL_RELS = ('<?xml version="1.0" encoding="UTF-8"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
               f' <Relationship Target="/{_OBJ_PATH}" Id="rel-1" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>\n'
               '</Relationships>\n')


@dataclass
class MeshPart:
    name: str
    extruder: int
    points: Sequence[Sequence[float]]
    triangles: Sequence[Sequence[int]]


def write_parts_3mf(parts: Sequence[MeshPart], path: Any, object_name: str = "Logo",
                    colours: Sequence[str] | None = None, filaments: int | None = None,
                    loaded: dict[int, str] | None = None) -> None:
    """ONE object of several parts, every part with its own extruder, as an Orca project. Deterministic: same parts, same bytes.

    ``colours`` is the colour of each part (in part order), written as the colour of the filament its extruder uses so the
    slicer's preview shows the logo in its colours. ``loaded`` (extruder -> the reel colour on that head) fills the heads the
    logo does not use. ``filaments`` is how many filaments the file declares: at least the
    highest extruder used; a printer's head count when it is known, because Orca refuses a project whose filament colours do
    not match the number of filaments it loads."""
    n = len(parts)
    count = max([filaments or 0] + [p.extruder for p in parts] + [1])
    # A head the logo does not use still needs a filament colour (Orca wants one per filament). It gets the colour of the reel
    # that is ON that head when the printer said, so the print-start colour check sees a perfect match and stays quiet;
    # otherwise the last real colour of the logo. A made-up white used to read as "nothing loaded is close to colour 4".
    fil_colour: list[str | None] = [None] * count
    for p, c in zip(parts, colours or []):
        fil_colour[p.extruder - 1] = c
    last = next((c for c in reversed(fil_colour) if c), None) or (list(colours or []) or ["#FFFFFF"])[-1]
    for k in range(count):
        if fil_colour[k] is None:
            fil_colour[k] = (loaded or {}).get(k + 1) or last
    sub = ['<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" xml:lang="en-US" ' + _NS + '>\n'
           ' <metadata name="BambuStudio:3mfVersion">1</metadata>\n <resources>\n']
    for i, p in enumerate(parts, 1):
        sub.append(f'  <object id="{i}" type="model" name="{escape(p.name)}">\n   <mesh>\n    <vertices>\n')
        sub.extend(f'     <vertex x="{x:.5f}" y="{y:.5f}" z="{z:.5f}"/>\n' for x, y, z in p.points)
        sub.append('    </vertices>\n    <triangles>\n')
        sub.extend(f'     <triangle v1="{a}" v2="{b}" v3="{c}"/>\n' for a, b, c in p.triangles)
        sub.append('    </triangles>\n   </mesh>\n  </object>\n')
    sub.append(' </resources>\n <build/>\n</model>\n')
    oid = n + 1
    model = ['<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" xml:lang="en-US" ' + _NS + '>\n'
             ' <metadata name="Application">PrinterPilot</metadata>\n'
             f' <metadata name="OrcaSlicer">{ORCA_FORMAT}</metadata>\n'
             ' <metadata name="BambuStudio:3mfVersion">1</metadata>\n'
             f' <metadata name="Title">{escape(object_name)}</metadata>\n <resources>\n'
             f'  <object id="{oid}" type="model">\n   <components>\n']
    model.extend(f'    <component p:path="/{_OBJ_PATH}" objectid="{i}" transform="1 0 0 0 1 0 0 0 1 0 0 0"/>\n'
                 for i in range(1, n + 1))
    model.append('   </components>\n  </object>\n </resources>\n <build>\n'
                 f'  <item objectid="{oid}" transform="1 0 0 0 1 0 0 0 1 0 0 0" printable="1"/>\n </build>\n</model>\n')
    cfg = ['<?xml version="1.0" encoding="UTF-8"?>\n<config>\n',
           f'  <object id="{oid}">\n    <metadata key="name" value="{escape(object_name)}"/>\n'
           f'    <metadata key="extruder" value="{parts[0].extruder if parts else 1}"/>\n']
    for i, p in enumerate(parts, 1):
        cfg.append(f'    <part id="{i}" subtype="normal_part">\n      <metadata key="name" value="{escape(p.name)}"/>\n'
                   f'      <metadata key="extruder" value="{p.extruder}"/>\n'
                   f'      <mesh_stat face_count="{len(p.triangles)}"/>\n    </part>\n')
    cfg.append('  </object>\n  <plate>\n    <metadata key="plater_id" value="1"/>\n    <metadata key="plater_name" value=""/>\n'
               '    <metadata key="locked" value="false"/>\n    <model_instance>\n'
               f'      <metadata key="object_id" value="{oid}"/>\n      <metadata key="instance_id" value="0"/>\n'
               '      <metadata key="identify_id" value="1"/>\n    </model_instance>\n  </plate>\n</config>\n')
    import json
    project = json.dumps({"name": "project_settings", "from": "project", "printer_settings_id": "PrinterPilot logo",
                          "print_settings_id": "PrinterPilot logo", "filament_settings_id": ["PrinterPilot logo"] * count,
                          "printable_height": "250", "nozzle_diameter": [str(NOZZLE_MM)] * count,
                          "filament_colour": fil_colour}, indent=4, sort_keys=True) + "\n"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in (("[Content_Types].xml", _CT), ("_rels/.rels", _RELS), ("3D/3dmodel.model", "".join(model)),
                           ("3D/_rels/3dmodel.model.rels", _MODEL_RELS), (_OBJ_PATH, "".join(sub)),
                           ("Metadata/model_settings.config", "".join(cfg)), ("Metadata/project_settings.config", project)):
            zi = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            zi.compress_type, zi.external_attr = zipfile.ZIP_DEFLATED, 0o644 << 16
            z.writestr(zi, text)


def read_part_extruders(path: Any) -> dict[str, int]:
    """Part name -> extruder, read back from a file ``write_parts_3mf`` wrote (what a slicer will be told)."""
    import re
    with zipfile.ZipFile(path) as z:
        cfg = z.read("Metadata/model_settings.config").decode()
    return {m.group(1): int(m.group(2)) for m in re.finditer(
        r'<part id="\d+" subtype="normal_part">\s*<metadata key="name" value="([^"]*)"/>\s*'
        r'<metadata key="extruder" value="(\d+)"/>', cfg)}
