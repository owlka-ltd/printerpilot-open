"""A picture for every G-code file.

THREE SOURCES, in this order, and the order is the design:

1. **The picture the slicer embedded in the file** -- `thumbnails.from_gcode`. Exact, free, already there.
2. **The picture in the project the G-code came from**, when that 3MF is sitting in the same folder -- `find_source`.
   Exact and cheap. It is matched by the customer's own name for the thing (`file_verdict.slice_stem`), never by
   guessing, and only when exactly ONE 3MF in the folder carries that name: two candidates is "I cannot tell",
   which draws nothing rather than the wrong model.
3. **A drawing of the toolpaths** -- `render`. Works for any file. Slow on the big ones (about 20 s for a 437 MB
   file, measured), so it NEVER runs inside the request that asked for it and never inside the hub process: see
   `PreviewService`.

A file with none of the three is not given a blank box. `PreviewService.state` says which of "rendering",
"too large to draw" or "could not be drawn" it is, in a sentence, so the screen can say why.

MEMORY. The render streams the file line by line twice (once for its extent, once to draw) and holds one layer's worth of
segments at a time. A 437 MB file peaks at the same few tens of MB as a 4 KB one; `test_gcode_preview` pins that against a
synthetic 150 MB file and the measurement on the real ones is in the commit message.

WHAT THE DRAWING IS, and is not. THE OBJECT, as a lit solid: every extruded point goes into a depth buffer seen from
`model_preview`'s camera, the nearest surface is shaded from its own slope with `model_preview`'s light, and it is painted in
the filament's colour from the file's settings footer (neutral grey when the file names none, or only Orca's stock #F2754E).
Supports, prime/wipe towers, skirts, brims and the start-G-code purge are left out. It is
NEVER coloured by height (it must look like the actual object); colour-by modes belong in the Layers view only. It is not a simulation: arcs (`G2`/`G3`)
are straight lines to their end points, and nothing is shown for a print the file does not move the nozzle for.

THREAT MODEL: ordinary files and ordinary mistakes (a truncated file, a non-G-code file named `.gcode`, a 1 GB
plate). Not a hostile file engineered to be slow: a wall-clock budget bounds that anyway.
"""
from __future__ import annotations

import asyncio
import collections
import hashlib
import json
import logging
import math
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from . import hostos, paths, thumbnails
from .file_verdict import slice_stem

log = logging.getLogger("printerpilot.gcode_preview")

# The picture is a tile in a list and a hero on a detail screen: one size serves both over a relay.
SIZE = 512
SUPERSAMPLE = 2
# Bumped whenever the drawing itself changes, and part of the cache key (`_key`), so pictures drawn the old way are drawn again
# instead of being served for ever. 2: thicker lines and the picture cropped to the print. 4: a lit solid in the filament colour,
# supports left out; never the old height rainbow. 5: a plate of copies is read per distinct mesh (preview3mf scene) instead of
# refused past 8 million placed triangles, and its large picture is one copy close up. Bumping the key also orphans every failure
# marker written by the old reader (12 slippers were refused at the cap), so those files are drawn again rather than replayed as
# failed.
RENDER_VERSION = 5
# A failure marker (`<key>.fail.json`) is honoured for this long, then the file may be tried again: a refusal can be
# fixed by a hub update or a quieter Mac, and must not outlive it for ever. Long enough that a file that really cannot
# be drawn costs one attempt per quarter-day, not one per screen open.
FAILURE_TTL_S = 6 * 3600
# Line width in the FINAL picture, in pixels. At 1 px a sparse plate (19 pairs of glasses on the SV08, all thin
# perimeters) shrank to a dark square with faint threads in a 46-point list row and read as "no picture" on build 33.
LINE_PX = 2
# Space left around the print once the picture is cropped to it, as a share of the side.
CROP_MARGIN = 0.06
# Wall-clock ceiling for one drawing. 437 MB takes ~20-40 s on this Mac; this is for a file that is far bigger or
# a Mac that is far busier, and it ends in an honest "too large to draw" rather than a hub that is busy for ever.
RENDER_BUDGET_S = 300.0
# Beyond this the drawing is not attempted: a file this size is not a print a hobby printer makes.
MAX_RENDER_BYTES = 2 * 1024 * 1024 * 1024
CACHE_KEEP = 400
# At most this many drawings are started or waiting at once. The app asks for a picture for EVERY row of a folder as
# soon as it opens, and a drawing is 40-50 s of one core for a big file, so an unbounded queue is twenty files of work
# nobody is waiting for once the screen has moved on. A request over the cap is told to come back (`waiting`), and
# the app's own retry starts it when there is room, which is only while somebody is still looking.
MAX_PENDING = 4
_CHUNK = 2 * 1024 * 1024
# A 1 mm column or row holding fewer extrusion moves than this share of the file (and fewer than 30) is the slicer's
# purge/prime line, not the model, and does not get to shrink the picture of the model. Deliberately tiny: a keychain
# printed beside a big model is a few hundred moves per column and must still be drawn.
_THIN_SHARE = 0.00002

BACKGROUND = (20, 22, 26)
# NO HEIGHT COLOURING, EVER (the U1 helmet on the printer card and "This print": a blue-to-red rainbow that looked nothing
# like the object, shown to him before and "fixed" before). The picture is the OBJECT: a solid, lit surface in the
# filament's own colour, or this neutral material grey when the file does not say one. Colour-by-height belongs in the
# Layers view only. Pinned by tests/test_gcode_picture_is_the_object.py.
NEUTRAL = (182, 186, 192)
# Extrusion width used to give each toolpath its thickness in the picture, in mm (a 0.4 nozzle's usual line).
LINE_MM = 0.45
# Features that are not the object: never in the picture. Matched on the start of the slicer's own feature name, so
# "Support interface", "Support transition" and Prusa's "Support material" are all supports. "Custom" is the start
# G-code (the purge line); "Prime tower"/"Wipe tower" the colour-change tower.
_NOT_THE_OBJECT = (b"support", b"prime tower", b"wipe tower", b"skirt", b"brim", b"custom")
# Segments rasterised together. Bounds memory whatever the file's size (the streaming test pins the peak).
_CHUNK_SEGS = 20_000
_MAX_POINTS = 200_000


# ------------------------------------------------------------------------------------------------ source: the project
def find_source(gcode: Path) -> Path | None:
    """The 3MF this G-code was sliced from, if it is in the same folder and unambiguous. Else ``None``.

    A match is the customer's own name for the thing: `Sovol SV08 MAX_Owl_raft_PLA_0.2_3d7h4m.gcode` and
    `Owl_raft.3mf` both reduce to `owl raft` once the slicer-written tokens are dropped (`slice_stem`). Short stems
    are refused because they match everything, and several candidates are refused because a wrong picture is worse
    than none. Never raises."""
    try:
        from .file_facts import read_facts
        made_for = read_facts(gcode).printer_name
        want = slice_stem(gcode.name, made_for)
        if len(want) < 4:
            return None
        hits = [p for p in gcode.parent.iterdir()
                if p.is_file() and p.suffix.lower() == ".3mf" and slice_stem(p.name, made_for) == want]
    except OSError:
        return None
    return hits[0] if len(hits) == 1 else None


def from_source(gcode: Path, prefer: str = thumbnails.PREFER_LARGE) -> tuple[bytes, Path] | None:
    """(picture, the 3MF it came from) or ``None``."""
    src = find_source(gcode)
    if src is None:
        return None
    pic = thumbnails.from_3mf(src, prefer)
    return (pic, src) if pic else None


# ------------------------------------------------------------------------------------------------ the drawing
_XY_E = re.compile(rb"^G[01]\b[^;\n]*?\bX(-?\d*\.?\d+)[^;\n]*?\bY(-?\d*\.?\d+)[^;\n]*?\bE-?\d*\.?\d*[1-9]", re.M)
_LAYER_Z = re.compile(rb"^;\s*Z:\s*(-?\d*\.?\d+)", re.M)
_MAX_Z_HEADER = re.compile(rb"^;\s*max_z_height\s*[:=]\s*(-?\d*\.?\d+)", re.M)
_G1_Z = re.compile(rb"^G[01]\b[^;\n]*?\bZ(-?\d*\.?\d+)", re.M)


class RenderError(Exception):
    """The file cannot be drawn, with a sentence saying why that a customer can read."""


def _whole(num: bytes) -> int:
    """The whole millimetre a coordinate is in, from its text. `-0.5` is in millimetre -1, which is what `floor` says."""
    i = num.split(b".", 1)[0]
    v = int(i) if i not in (b"", b"-") else 0
    return v - 1 if num[:1] == b"-" and b"." in num and num.split(b".", 1)[1].strip(b"0") else v


def _extent(path: Path, deadline: float) -> tuple[float, float, float, float, float, float] | None:
    """Pass one: the box the extrusion occupies. C-speed regex over big chunks, so it costs a few seconds and
    holds one chunk."""
    z0 = math.inf
    z1 = -math.inf
    hx: collections.Counter = collections.Counter()
    hy: collections.Counter = collections.Counter()
    zs_extruded = -math.inf
    header_z: float | None = None
    with path.open("rb") as f:
        tail = b""
        first = True
        while True:
            if time.monotonic() > deadline:
                raise RenderError("This file is too large to draw in the time the hub allows.")
            block = f.read(_CHUNK)
            if not block:
                break
            data = tail + block
            # Cut at the last newline so a line is never split between two chunks.
            cut = data.rfind(b"\n")
            if cut < 0:
                tail, data = data, b""
            else:
                tail, data = data[cut + 1:], data[:cut + 1]
            if first:
                m = _MAX_Z_HEADER.search(data)
                header_z = float(m.group(1)) if m else None
                first = False
            pairs = _XY_E.findall(data)
            if pairs:
                hx.update(_whole(a) for a, _ in pairs)
                hy.update(_whole(b) for _, b in pairs)
            for m in _LAYER_Z.finditer(data):
                v = float(m.group(1))
                zs_extruded = max(zs_extruded, v)
                z0 = min(z0, v)
            if header_z is None and zs_extruded == -math.inf:
                # No layer markers and no header height: fall back to every Z word. Z-hops inflate this a little,
                # which only costs a slightly smaller picture.
                for m in _G1_Z.finditer(data):
                    v = float(m.group(1))
                    z1 = max(z1, v)
                    z0 = min(z0, v)
    if not hx:
        return None
    n = sum(hx.values())
    keep = max(30, int(n * _THIN_SHARE))
    xk = [k for k, c in hx.items() if c >= keep] or list(hx)
    yk = [k for k, c in hy.items() if c >= keep] or list(hy)
    x0, x1, y0, y1 = min(xk), max(xk) + 1, min(yk), max(yk) + 1
    top = header_z if header_z is not None else (zs_extruded if zs_extruded > -math.inf else z1)
    if top == -math.inf or top < 0:
        top = 0.0
    return x0, y0, max(z0, 0.0) if z0 != math.inf else 0.0, x1, y1, top


def _hex_rgb(s: str) -> tuple[int, int, int] | None:
    h = s.strip().strip('"').lstrip("#")
    if len(h) < 6:
        return None
    try:
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    except ValueError:
        return None


def filament_colours(path: Path) -> list[tuple[int, int, int]]:
    """The colour of each filament the file was sliced with, by tool number, from its own settings footer
    (``filament_colour``, else ``extruder_colour``, entry by entry). Orca's stock ``#F2754E`` is what it writes for a
    filament nobody gave a colour (``slicer.paint.ORCA_DEFAULT_COLOUR``), so it is NOT a colour: that tool is drawn in
    ``NEUTRAL``. Never empty; never raises."""
    try:
        from . import gcode_settings
        s = gcode_settings.read_settings_from_file(path)
    except Exception:                                          # noqa: BLE001 - no settings is "neutral", not an error
        s = {}
    fil = [c for c in str(s.get("filament_colour") or "").split(";")]
    ext = [c for c in str(s.get("extruder_colour") or "").split(";")]
    out: list[tuple[int, int, int]] = []
    for i in range(max(len(fil), len(ext), 1)):
        picked = None
        for raw in ((fil[i] if i < len(fil) else ""), (ext[i] if i < len(ext) else "")):
            rgb = _hex_rgb(raw)
            if rgb is not None and raw.strip().strip('"').upper() != "#F2754E":
                picked = rgb
                break
        out.append(picked or NEUTRAL)
    return out


def _box3(a: Any) -> Any:
    """3x3 box sum, same shape, zero outside."""
    import numpy as np
    p = np.pad(a, 1)
    return (p[:-2, :-2] + p[:-2, 1:-1] + p[:-2, 2:] + p[1:-1, :-2] + p[1:-1, 1:-1] + p[1:-1, 2:]
            + p[2:, :-2] + p[2:, 1:-1] + p[2:, 2:])


class _Surface:
    """A depth buffer for one picture: every extruded point keeps only the one nearest the camera, with its tool.
    The picture is then LIT from the shape of that nearest surface, so it reads as a solid object, not as lines."""

    def __init__(self, big: int, scale: float, offx: float, offy: float, right: Any, up: Any, toward: Any,
                 radius_px: float) -> None:
        import numpy as np
        self.np = np
        self.big, self.scale, self.offx, self.offy = big, scale, offx, offy
        self.right, self.up, self.toward = right, up, toward
        self.near = np.full(big * big, -np.inf, dtype=np.float32)
        self.tool = np.zeros(big * big, dtype=np.uint8)
        r = max(0.5, radius_px)
        k = int(math.ceil(r))
        self.offsets = [(dx, dy) for dx in range(-k, k + 1) for dy in range(-k, k + 1) if dx * dx + dy * dy <= r * r + 0.25]

    def add(self, segs: Any, tools: Any) -> None:
        """``segs`` (n, 6) float32 world coordinates of each extruded move's two ends; ``tools`` (n,) uint8."""
        np = self.np
        a, b = segs[:, :3].astype(np.float64), segs[:, 3:].astype(np.float64)
        ax = a @ self.right * self.scale + self.offx
        ay = -(a @ self.up) * self.scale + self.offy
        bx = b @ self.right * self.scale + self.offx
        by = -(b @ self.up) * self.scale + self.offy
        ad, bd = a @ self.toward, b @ self.toward
        n = np.minimum(np.ceil(np.hypot(bx - ax, by - ay) / 0.7).astype(np.int64) + 1, 4096)
        start = 0
        while start < len(n):
            # A sub-batch of segments whose points fit the memory bound.
            cum = np.cumsum(n[start:])
            stop = start + max(1, int(np.searchsorted(cum, _MAX_POINTS, side="right")))
            sl = slice(start, stop)
            cnt = n[sl]
            idx = np.repeat(np.arange(stop - start), cnt)
            first = np.repeat(np.cumsum(cnt) - cnt, cnt)
            t = (np.arange(len(idx)) - first) / np.maximum(cnt - 1, 1)[idx]
            px = ax[sl][idx] + (bx[sl] - ax[sl])[idx] * t
            py = ay[sl][idx] + (by[sl] - ay[sl])[idx] * t
            dz = (ad[sl][idx] + (bd[sl] - ad[sl])[idx] * t).astype(np.float32)
            tl = tools[sl][idx]
            xi0, yi0 = np.rint(px).astype(np.int64), np.rint(py).astype(np.int64)
            for dx, dy in self.offsets:
                xi, yi = xi0 + dx, yi0 + dy
                ok = (xi >= 0) & (xi < self.big) & (yi >= 0) & (yi < self.big)
                flat = yi[ok] * self.big + xi[ok]
                d = dz[ok]
                np.maximum.at(self.near, flat, d)
                won = d >= self.near[flat]
                self.tool[flat[won]] = tl[ok][won]
            start = stop

    def image(self, palette: list[tuple[int, int, int]]) -> Any:
        """The lit picture: Lambert plus a little specular, from the same light as ``model_preview``. float32 and
        freed as it goes: at 1024 x 1024 every float64 temporary is 8 MB and this ran to 500 MB before."""
        np = self.np
        from PIL import Image
        big = self.big
        f32 = np.float32
        near = self.near.reshape(big, big)
        tool_grid = self.tool.reshape(big, big)
        have = np.isfinite(near)
        # Close pin-holes between toolpaths (an empty pixel almost surrounded by surface takes its nearest neighbour).
        for _ in range(2):
            filled = have.astype(f32)
            hole = ~have & ((_box3(filled) - filled) >= 5)
            del filled
            if not hole.any():
                break
            p = np.pad(near, 1, constant_values=-np.inf)
            pt = np.pad(tool_grid, 1)
            best = np.full((big, big), -np.inf, dtype=f32)
            best_tool = np.zeros((big, big), dtype=np.uint8)
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    cand = p[1 + dy:1 + dy + big, 1 + dx:1 + dx + big]
                    better = cand > best
                    best[better] = cand[better]
                    best_tool[better] = pt[1 + dy:1 + dy + big, 1 + dx:1 + dx + big][better]
            near[hole] = best[hole]
            tool_grid[hole] = best_tool[hole]
            del p, pt, best, best_tool
            have = np.isfinite(near)
        # Smoothed depth (only over the surface), then its slope: the surface's normal, facing the camera.
        w = have.astype(f32)
        den = np.maximum(_box3(w), f32(1e-6))
        z = np.where(have, near, f32(0)).astype(f32)
        for _ in range(2):
            z = np.where(have, _box3(z * w) / den, f32(0)).astype(f32)
        del w, den

        def slope(axis: int) -> Any:
            fwd = np.roll(z, -1, axis=axis)
            back = np.roll(z, 1, axis=axis)
            hf = np.roll(have, -1, axis=axis)
            hb = np.roll(have, 1, axis=axis)
            out = np.where(hf & hb, (fwd - back) * f32(0.5), np.where(hf, fwd - z, np.where(hb, z - back, f32(0))))
            return out.astype(f32)

        nx = slope(1) * f32(-self.scale)
        ny = slope(0) * f32(self.scale)
        del z
        inv = f32(1) / np.sqrt(nx * nx + ny * ny + f32(1))
        nx *= inv
        ny *= inv
        nz = inv
        light = self.toward * 0.8 + self.up * 0.5 + self.right * -0.3
        light = light / np.linalg.norm(light)
        L = [f32(light @ self.right), f32(light @ self.up), f32(light @ self.toward)]
        hv = np.array([L[0], L[1], L[2] + 1.0])
        hv = (hv / np.linalg.norm(hv)).astype(f32)
        spec = np.clip(nx * hv[0] + ny * hv[1] + nz * hv[2], 0, 1) ** 24 * f32(0.22 * 255)
        lit = np.clip(nx * L[0] + ny * L[1] + nz * L[2], 0, 1) * f32(0.66) + f32(0.38)
        del nx, ny, nz, inv
        pal = np.array(palette[:256] + [NEUTRAL] * (256 - min(len(palette), 256)), dtype=f32)
        rgb = np.empty((big, big, 3), dtype=np.uint8)
        for c in range(3):
            ch = pal[tool_grid, c] * lit + spec
            ch[~have] = BACKGROUND[c]
            rgb[..., c] = np.clip(ch, 0, 255).astype(np.uint8)
        return Image.fromarray(rgb, "RGB")


def render(path: str | Path, out_png: str | Path, *, budget_s: float = RENDER_BUDGET_S,
           size: int = SIZE) -> dict[str, Any]:
    """Draw the object ``path`` prints into ``out_png``: a solid, lit surface in the filament's colour, seen from the
    same front-left, 35-degrees-above camera as ``model_preview``. Supports, towers, skirts, brims and the purge line
    are left out. Returns a small report (segments, layers, seconds).

    Raises ``RenderError`` with a customer-readable sentence when it cannot: no extrusion found, over the time
    budget, or over the size cap. Streaming throughout; nothing proportional to the file size is held."""
    import array

    import numpy as np

    p = Path(path)
    started = time.monotonic()
    deadline = started + budget_s
    try:
        total = p.stat().st_size
    except OSError as e:
        raise RenderError("The hub cannot read this file.") from e
    if total > MAX_RENDER_BYTES:
        raise RenderError(f"This file is {total / 2**30:.1f} GB, which is too large for the hub to draw.")
    ext = _extent(p, deadline)
    if ext is None:
        raise RenderError("This file does not move the nozzle to print anything, so there is nothing to draw.")
    x0, y0, z0, x1, y1, z1 = ext
    z1 = max(z1, z0 + 0.2)

    # The camera and light are model_preview's, so a G-code and its model read as one set.
    az, el = math.radians(-35.0), math.radians(35.0)
    ca, sa, ce, se = math.cos(az), math.sin(az), math.cos(el), math.sin(el)
    right = np.array([ca, -sa, 0.0])
    up = np.array([sa * se, ca * se, ce])
    toward = np.array([-sa * ce, -ca * ce, se])

    corners = np.array([[x, y, z] for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)])
    sx, sy = corners @ right, -(corners @ up)
    minx, maxx, miny, maxy = sx.min(), sx.max(), sy.min(), sy.max()
    big = size * SUPERSAMPLE
    margin = 0.06 * big
    scale = (big - 2 * margin) / max(maxx - minx, maxy - miny, 1e-6)
    offx = (big - (maxx - minx) * scale) / 2 - minx * scale
    offy = (big - (maxy - miny) * scale) / 2 - miny * scale
    surface = _Surface(big, scale, offx, offy, right, up, toward,
                       radius_px=max(LINE_PX * SUPERSAMPLE / 2, LINE_MM * scale / 2))
    palette = filament_colours(p)

    segs = layers = 0
    cx = cy = cz = 0.0
    absolute_xyz, absolute_e = True, False
    last_e = 0.0
    layer_key = None
    skip = False
    tool = 0
    buf = array.array("f")
    tbuf = array.array("B")

    def flush() -> None:
        if tbuf:
            surface.add(np.frombuffer(buf, dtype=np.float32).reshape(-1, 6), np.frombuffer(tbuf, dtype=np.uint8))
            del buf[:]
            del tbuf[:]

    lines = 0
    with p.open("rb") as f:
        for line in f:
            lines += 1
            if (lines & 0x3FFFF) == 0 and time.monotonic() > deadline:
                raise RenderError("This file is too large to draw in the time the hub allows.")
            c0 = line[:1]
            if c0 == b";":
                if line.startswith(b";TYPE:") or line.startswith(b"; FEATURE:"):
                    kind = line.split(b":", 1)[1].strip().lower()
                    skip = kind.startswith(_NOT_THE_OBJECT)
                continue
            if c0 == b"T":
                m = re.match(rb"T(\d+)\s*(?:;|$)", line)
                if m:
                    tool = min(int(m.group(1)), 255)
                continue
            if c0 != b"G" and c0 != b"M":
                continue
            word = line.split(None, 1)[0] if line.strip() else b""
            if word == b"G1" or word == b"G0" or word == b"G2" or word == b"G3":
                nx, ny, nz, e = cx, cy, cz, None
                code = line.split(b";", 1)[0]
                for tok in code.split()[1:]:
                    t = tok[:1]
                    try:
                        if t == b"X":
                            v = float(tok[1:]); nx = v if absolute_xyz else nx + v
                        elif t == b"Y":
                            v = float(tok[1:]); ny = v if absolute_xyz else ny + v
                        elif t == b"Z":
                            v = float(tok[1:]); nz = v if absolute_xyz else nz + v
                        elif t == b"E":
                            e = float(tok[1:])
                    except ValueError:
                        continue
                extruding = False
                if e is not None:
                    if absolute_e:
                        extruding = e > last_e
                        last_e = e
                    else:
                        extruding = e > 0
                if (extruding and not skip and (nx != cx or ny != cy)
                        and x0 - 1 <= nx <= x1 + 1 and y0 - 1 <= ny <= y1 + 1
                        and x0 - 1 <= cx <= x1 + 1 and y0 - 1 <= cy <= y1 + 1):
                    if nz != layer_key:
                        layer_key = nz
                        layers += 1
                    buf.extend((cx, cy, cz, nx, ny, nz))
                    tbuf.append(tool)
                    segs += 1
                    if len(tbuf) >= _CHUNK_SEGS:
                        flush()
                cx, cy, cz = nx, ny, nz
            elif word == b"G90":
                absolute_xyz = True
            elif word == b"G91":
                absolute_xyz = False
            elif word == b"M82":
                absolute_e = True
            elif word == b"M83":
                absolute_e = False
            elif word == b"G92":
                for tok in line.split(b";", 1)[0].split()[1:]:
                    if tok[:1] == b"E":
                        try:
                            last_e = float(tok[1:])
                        except ValueError:
                            pass
    flush()
    if segs == 0:
        raise RenderError("This file does not move the nozzle to print anything, so there is nothing to draw.")
    from PIL import Image
    img = surface.image(palette)
    small = fill_frame(img, BACKGROUND).resize((size, size), Image.LANCZOS)
    out = Path(out_png)
    fd, tmp = tempfile.mkstemp(dir=out.parent, prefix=out.name + ".", suffix=".part")
    os.close(fd)
    try:
        small.save(tmp, "PNG", optimize=True)
        hostos.replace(tmp, out)
    finally:
        if os.path.exists(tmp):
            hostos.unlink(tmp)
    return {"segments": segs, "layers": layers, "seconds": round(time.monotonic() - started, 1), "lines": lines,
            "colours": ["#%02X%02X%02X" % c for c in palette]}


def fill_frame(img: Any, background: tuple[int, int, int], margin: float = CROP_MARGIN) -> Any:
    """The drawing cropped to what was actually drawn, as a square with a small margin, so the print fills the tile.

    The projection frames the print's EXTENT (all its layers' corners), which for a low, sparse plate leaves most of
    the square empty background; at list-row size that was a dark tile. A drawing that is already full is unchanged
    apart from the margin. Pure; nothing is written."""
    from PIL import Image, ImageChops

    box = ImageChops.difference(img, Image.new("RGB", img.size, background)).getbbox()
    if not box:
        return img
    l, t, r, b = box
    side = max(r - l, b - t)
    side = int(side * (1 + 2 * margin)) + 2
    out = Image.new("RGB", (side, side), background)
    out.paste(img.crop(box), ((side - (r - l)) // 2, (side - (b - t)) // 2))
    return out


# ------------------------------------------------------------------------------------------------ the cache + service
def cache_dir() -> Path:
    return paths.data_dir() / "gcode_previews"


# The key is path + size + mtime + RENDER_VERSION (added; it had no renderer version before, so a change to the
# drawing was never seen for a file already drawn).
def _key(path: Path) -> str | None:
    try:
        st = path.stat()
    except OSError:
        return None
    return hashlib.sha1(f"{path.resolve()}|{st.st_size}|{st.st_mtime_ns}|r{RENDER_VERSION}".encode()).hexdigest()[:24]


def _drawer_module(path: Path) -> str:
    """Which program draws this file: toolpaths for G-code, a shaded mesh for a 3MF or STL."""
    if path.suffix.lower() in (".3mf", ".stl"):
        return "printerpilot_hub.model_preview"
    return "printerpilot_hub.gcode_preview"


class PreviewService:
    """Drawings, made once and kept. The cache key includes size and mtime, so an edited file is drawn again and
    an untouched one never is.

    A drawing runs in a SEPARATE, low-priority process, one at a time. In-process it would hold the GIL against
    the loop that is reporting three live prints, and a 460 MB file would cost the hub its responsiveness for the
    length of the drawing. A failed or over-budget drawing leaves a note beside the cache so the same file is not
    retried on every screen open; the note is keyed the same way, so changing the file retries it."""

    def __init__(self, root: Path | None = None, *, budget_s: float = RENDER_BUDGET_S, max_pending: int = MAX_PENDING):
        self._root = root
        self.budget_s = budget_s
        self.max_pending = max_pending
        self._running: dict[str, asyncio.Task] = {}
        self._sem: asyncio.Semaphore | None = None

    @property
    def root(self) -> Path:
        return self._root or cache_dir()

    def cached(self, path: Path) -> bytes | None:
        k = _key(path)
        return None if k is None else self.cached_key(k)

    def failure(self, path: Path) -> str | None:
        k = _key(path)
        return None if k is None else self.failure_key(k)

    # Keyed by the CALLER, for a file that is not kept on this Mac: the hub's drawing of a printer's own copy of a
    # G-code (server ``_printer_drawing``) is keyed to that copy's printer, name, size and time, because the downloaded
    # file is deleted once it is drawn and so has no path to key by.
    def cached_key(self, k: str) -> bytes | None:
        try:
            return (self.root / f"{k}.png").read_bytes()
        except OSError:
            return None

    def failure_key(self, k: str) -> str | None:
        """The reason the drawing under ``k`` failed, or None when it has not failed, or failed more than
        ``FAILURE_TTL_S`` ago (then it may be tried again). A marker without its own time is aged by the file's mtime."""
        f = self.root / f"{k}.fail.json"
        try:
            j = json.loads(f.read_text())
            at = j.get("at") if isinstance(j, dict) else None
            at = float(at) if isinstance(at, (int, float)) else f.stat().st_mtime
        except (OSError, ValueError):
            return None
        if time.time() - at > FAILURE_TTL_S:
            return None
        return str(j.get("reason") or "")

    # THE PLATE PICTURE: one model drawn at every copy's place (model_preview.render_plate). Keyed by the caller from the
    # G-code, the model and the layout, so an edited file or a different layout is drawn again; runs in the same
    # separate low-priority process, one at a time, as every other drawing.
    @staticmethod
    def plate_key(gcode: Path, model: Path, instances: list[dict[str, Any]]) -> str | None:
        try:
            gs, ms = gcode.stat(), model.stat()
        except OSError:
            return None
        lay = [(i["x"], i["y"], i.get("rotation_deg", 0), i.get("scale", 1)) for i in instances]
        raw = f"plate|{gcode.resolve()}|{gs.st_size}|{gs.st_mtime_ns}|{model.resolve()}|{ms.st_size}|{ms.st_mtime_ns}|{lay}|r{RENDER_VERSION}"
        return "plate-" + hashlib.sha1(raw.encode()).hexdigest()[:24]

    def ensure_plate(self, model: Path, instances: list[dict[str, Any]], k: str) -> str:
        """Start the plate drawing under key ``k`` unless one exists, runs, or has failed. ``ready`` / ``rendering`` /
        ``failed`` / ``waiting``. Must be called with a running event loop."""
        if self.cached_key(k) is not None:
            return "ready"
        if k in self._running:
            return "rendering"
        if self.failure_key(k):
            return "failed"
        if len(self._running) >= self.max_pending:
            return "waiting"
        slim = [{"x": i["x"], "y": i["y"], "rotation_deg": i.get("rotation_deg", 0), "scale": i.get("scale", 1)}
                for i in instances]
        task = asyncio.get_running_loop().create_task(self._draw(model, k, slim), name=f"plate-preview-{k}")
        self._running[k] = task
        task.add_done_callback(lambda _t, k=k: self._running.pop(k, None))
        return "rendering"

    # ONE COPY, CLOSE UP (model_preview.render_closeup): the detail picture of a 3MF whose build plate holds many copies of
    # one object. Keyed by the file's identity, so an edited file is drawn again; same queue and process as every drawing.
    @staticmethod
    def closeup_key(model: Path) -> str | None:
        try:
            st = model.stat()
        except OSError:
            return None
        raw = f"closeup|{model.resolve()}|{st.st_size}|{st.st_mtime_ns}|r{RENDER_VERSION}"
        return "closeup-" + hashlib.sha1(raw.encode()).hexdigest()[:24]

    def ensure_closeup(self, model: Path, k: str) -> str:
        """Start the close-up drawing under key ``k`` unless one exists, runs, or has failed. ``ready`` / ``rendering`` /
        ``failed`` / ``waiting``. Must be called with a running event loop."""
        if self.cached_key(k) is not None:
            return "ready"
        if k in self._running:
            return "rendering"
        if self.failure_key(k):
            return "failed"
        if len(self._running) >= self.max_pending:
            return "waiting"
        task = asyncio.get_running_loop().create_task(self._draw(model, k, closeup=True), name=f"closeup-preview-{k}")
        self._running[k] = task
        task.add_done_callback(lambda _t, k=k: self._running.pop(k, None))
        return "rendering"

    async def draw_keyed(self, path: Path, k: str) -> None:
        """Draw ``path`` into the cache under the caller's key, one drawing at a time like every other."""
        await self._draw(path, k)

    def state(self, path: Path) -> dict[str, Any]:
        """One of ``ready`` / ``rendering`` / ``failed`` / ``none`` with a sentence the screen can show. (``waiting``,
        which `ensure` returns when the queue is full, is `none` here: nothing is being drawn for this file yet.)"""
        if self.cached(path) is not None:
            return {"state": "ready", "sentence": "A picture drawn by the hub from this file."}
        k = _key(path)
        if k and k in self._running:
            return {"state": "rendering", "sentence": "The hub is drawing a picture of this file. Look again shortly."}
        why = self.failure(path)
        if why:
            return {"state": "failed", "sentence": why}
        return {"state": "none", "sentence": "This file has no picture inside it and none has been drawn yet."}

    def ensure(self, path: Path) -> str:
        """Start a drawing if none exists, is running, or has already failed for this exact file. Returns the state.
        Must be called with a running event loop."""
        if self.cached(path) is not None:
            return "ready"
        k = _key(path)
        if k is None:
            return "none"
        if k in self._running:
            return "rendering"
        if self.failure(path):
            return "failed"
        if len(self._running) >= self.max_pending:
            return "waiting"
        task = asyncio.get_running_loop().create_task(self._draw(path, k), name=f"gcode-preview-{k}")
        self._running[k] = task
        task.add_done_callback(lambda _t, k=k: self._running.pop(k, None))
        return "rendering"

    async def _draw(self, path: Path, k: str, plate: list[dict[str, Any]] | None = None, *, closeup: bool = False) -> None:
        if self._sem is None:
            self._sem = asyncio.Semaphore(1)
        async with self._sem:
            self.root.mkdir(parents=True, exist_ok=True)
            out = self.root / f"{k}.png"
            # The child lowers its own priority (`_main`): `preexec_fn` is unsafe in a multithreaded hub.
            cmd = [sys.executable, "-m", _drawer_module(path), str(path), str(out), str(self.budget_s)]
            layout_file: Path | None = None
            if closeup:
                cmd = [sys.executable, "-m", "printerpilot_hub.model_preview", "--closeup", str(path), str(out)]
            if plate is not None:
                layout_file = self.root / f"{k}.layout.json"
                try:
                    layout_file.write_text(json.dumps({"instances": plate}))
                except OSError as e:
                    log.warning("plate preview could not start for %s: %s", path, e)
                    self._note_failure(k, "The hub could not draw this file.")
                    return
                cmd = [sys.executable, "-m", "printerpilot_hub.model_preview", "--plate", str(layout_file), str(path), str(out)]
            proc = None
            try:
                # Its own Job Object on Windows (background priority, ended with everything it starts); a plain child on a Mac.
                proc = await hostos.spawn(
                    *cmd, group=False, background=True, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                    cwd=str(Path(__file__).resolve().parent.parent))
                try:
                    so, se = await asyncio.wait_for(proc.communicate(), timeout=self.budget_s + 30)
                except asyncio.CancelledError:
                    # The hub is shutting down (or the service was dropped): a drawing nobody will read is not
                    # left running on its own.
                    hostos.kill_child(proc)
                    await proc.wait()
                    raise
                except asyncio.TimeoutError:
                    hostos.kill_child(proc)
                    await proc.wait()
                    log.warning("the drawer for %s ran past %.0f s and was stopped", path, self.budget_s + 30)
                    self._note_failure(k, "This file is too large to draw in the time the hub allows.")
                    await asyncio.to_thread(self._prune)
                    return
                if proc.returncode != 0:
                    reason = (so or b"").decode("utf-8", "replace").strip().splitlines()
                    self._note_failure(k, reason[-1] if reason else "The hub could not draw this file.")
                    log.warning("gcode preview failed for %s: %s", path, (se or b"")[-300:])
                elif not out.is_file():
                    # Exit 0 but no picture: say so, since nothing else will (the caller sees only "no drawing")
                    log.warning("the drawer exited 0 for %s but wrote no picture (stdout %r, stderr %r)", path,
                                (so or b"")[-200:], (se or b"")[-200:])
            except OSError as e:
                log.warning("gcode preview could not start for %s: %s", path, e)
                self._note_failure(k, "The hub could not draw this file.")
            finally:
                hostos.release(proc)
                if layout_file is not None:
                    await asyncio.to_thread(hostos.unlink, layout_file, missing_ok=True)
            await asyncio.to_thread(self._prune)

    def _note_failure(self, k: str, reason: str) -> None:
        try:
            (self.root / f"{k}.fail.json").write_text(json.dumps({"reason": reason, "at": time.time()}))
        except OSError:
            pass

    def _prune(self) -> None:
        try:
            items = []
            for p in self.root.iterdir():
                if p.name.endswith((".png", ".fail.json")):          # never an in-flight `.part`
                    try:
                        items.append((p.stat().st_mtime, p))
                    except OSError:
                        continue                                       # vanished between listing and stat
            for _, p in sorted(items, reverse=True)[CACHE_KEEP:]:
                hostos.unlink(p, missing_ok=True)
        except OSError:
            pass


def _main(argv: list[str]) -> int:
    """``python -m printerpilot_hub.gcode_preview IN OUT [BUDGET]``. Prints the reason on its last stdout line when
    it cannot draw, which is what `PreviewService` shows the customer."""
    if len(argv) < 3:
        print("usage: gcode_preview IN OUT [BUDGET_S]")
        return 2
    hostos.lower_own_priority(15)          # a drawing is never urgent, and the hub is watching live prints
    try:
        report = render(argv[1], argv[2], budget_s=float(argv[3]) if len(argv) > 3 else RENDER_BUDGET_S)
    except RenderError as e:
        print(str(e))
        return 1
    except Exception as e:                                     # noqa: BLE001 - a crash must still give a sentence
        print("The hub could not draw this file.")
        print(f"{type(e).__name__}: {e}", file=sys.stderr)
        return 1
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv))


# ------------------------------------------------------------------------------------------------ drawing ahead of time
# WHY THIS EXISTS. A drawing used to be started only by a request for that file's picture, and the phone only makes that
# request from a screen that shows pictures. The user's `_dragon` folder (nine G-code files, 340-460 MB, none with an embedded
# picture and no 3MF beside them) was opened in a browser that never asked, so after four days the cache held three drawings.
# Waiting to be asked is the defect: so the hub now looks for files with no picture and draws them itself, a few at a time,
# when it is not busy.
#
# COST, MEASURED on the user's largest file (464 MB): 36 s of ONE core at nice 15 and 64 MB resident, once per file (the cache
# key is path + size + mtime). Nine such files are about five and a half minutes of one core in total. A 3MF or STL is about a
# second. The limits below keep that from ever landing on the hub in one go.
PREWARM_SUFFIXES = (".gcode", ".gco", ".gc", ".3mf", ".stl")
PREWARM_EVERY_S = 300.0
PREWARM_FIRST_DELAY_S = 60.0
PREWARM_PER_SWEEP = 3
PREWARM_MAX_FILES = 5000
PREWARM_MAX_DEPTH = 6
# Skip a sweep while the 1-minute load average is above this share of the cores: the hub is watching live prints.
PREWARM_LOAD_SHARE = 0.75


def _has_own_picture(p: Path) -> bool:
    """Whether a picture exists without drawing one: embedded by the slicer, or in the 3MF it was sliced from."""
    try:
        if thumbnails.extract(p, thumbnails.PREFER_SMALL):
            return True
        if p.suffix.lower() in (".gcode", ".gco", ".gc") and find_source(p) is not None:
            return True
    except Exception:                                                     # noqa: BLE001 - a bad file must not stop the sweep
        return False
    return False


def wanting_a_drawing(root: Path, svc: "PreviewService") -> list[Path]:
    """Files under ``root`` that have no picture of any kind and have not already failed, newest first. Blocking;
    call it from a thread. Hidden folders and files are skipped, and the walk is bounded."""
    found: list[tuple[float, Path]] = []
    seen = 0
    stack = [(root, 0)]
    while stack:
        folder, depth = stack.pop()
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for e in entries:
            if e.name.startswith("."):
                continue
            seen += 1
            if seen > PREWARM_MAX_FILES:
                break
            try:
                if e.is_dir(follow_symlinks=False):
                    if depth < PREWARM_MAX_DEPTH:
                        stack.append((Path(e.path), depth + 1))
                    continue
                if not e.is_file(follow_symlinks=False) or not e.name.lower().endswith(PREWARM_SUFFIXES):
                    continue
                st = e.stat()
            except OSError:
                continue
            p = Path(e.path)
            if st.st_size > MAX_RENDER_BYTES or svc.cached(p) is not None or svc.failure(p):
                continue
            if _has_own_picture(p):
                continue
            found.append((st.st_mtime, p))
    found.sort(key=lambda t: t[0], reverse=True)
    return [p for _, p in found]


def hub_is_busy() -> bool:
    return hostos.machine_is_busy(PREWARM_LOAD_SHARE)


async def prewarm_once(svc: "PreviewService", root: Path, limit: int = PREWARM_PER_SWEEP) -> int:
    """Draw up to ``limit`` of the files under ``root`` that have no picture, one after another. Returns how many
    were started. Does nothing while the machine is busy."""
    if hub_is_busy():
        return 0
    started = 0
    for p in await asyncio.to_thread(wanting_a_drawing, root, svc):
        if started >= limit:
            break
        if svc.ensure(p) != "rendering":
            continue                                                      # queue full, or it settled meanwhile
        started += 1
        k = _key(p)
        task = svc._running.get(k) if k else None
        if task is not None:
            await asyncio.wait([task])
    return started


async def prewarm_loop(svc: "PreviewService", root_fn: Any, *, every_s: float = PREWARM_EVERY_S,
                       first_delay_s: float = PREWARM_FIRST_DELAY_S) -> None:
    """Runs for the life of the hub; only ever ends by being cancelled. A sweep that fails is logged and the next
    one still happens: the pictures are a courtesy and must never take anything else down."""
    await asyncio.sleep(first_delay_s)
    while True:
        try:
            n = await prewarm_once(svc, Path(root_fn()))
            if n:
                log.info("drew %d picture(s) ahead of being asked", n)
        except asyncio.CancelledError:
            raise
        except Exception:                                                 # noqa: BLE001
            log.exception("drawing pictures ahead of time failed; will try again")
        await asyncio.sleep(every_s)
