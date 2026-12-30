"""Draw a loaded model to PNG, so a 3MF that was edited can carry preview pictures of what it NOW is.

Why this exists. A 3MF carries pictures of itself (``Metadata/plate_1.png`` and friends) that file managers, Bambu Studio's
plate list and MakerWorld show before the model is opened. An edit that leaves them alone produces a file whose icon shows
the OLD shape. ``model_edit.save_3mf`` regenerates them with this.

PURE PYTHON, STANDARD LIBRARY ONLY, for the same reason ``model_import`` is: the hub carries no imaging library.
It is a plain orthographic z-buffer drawing, flat-shaded, in each part's filament colour. It is a preview, not a render:
no shadows, no anti-aliasing beyond the box filter used when a picture is made smaller. About 6 s for the 200 000-triangle
garden gnome.

WHAT IS DRAWN: the parts that print (normal parts on a printable build item), in the plate frame, so the picture shows the
model as the slicer will place it. Colour is the part's extruder overridden per triangle by Bambu's paint, the same rule
``model_import`` reports with. An extruder with no listed filament colour is drawn mid-grey, not guessed.
"""
from __future__ import annotations

import math
import struct
import zlib
from array import array
from typing import Any

from .model_import import LoadedModel, Part, _states

GREY = (176, 176, 176)
# (unit camera-position direction from the model, screen-right, screen-up). Z is up on the plate.
_ISO_C = (-0.5, -0.7, 0.55)
VIEWS = ("iso", "top")


def _norm(v: tuple[float, float, float]) -> tuple[float, float, float]:
    n = math.sqrt(v[0] ** 2 + v[1] ** 2 + v[2] ** 2)
    return (v[0] / n, v[1] / n, v[2] / n)


def _cross(a: tuple[float, ...], b: tuple[float, ...]) -> tuple[float, float, float]:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _dot(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _camera(view: str) -> tuple[tuple, tuple, tuple]:
    if view == "top":
        return (0.0, 0.0, 1.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)
    if view != "iso":
        raise ValueError(view)
    c = _norm(_ISO_C)
    d = (-c[0], -c[1], -c[2])
    right = _norm(_cross(d, (0.0, 0.0, 1.0)))
    up = _cross(right, d)
    return c, right, up


def _hex(h: str | None) -> tuple[int, int, int]:
    if h and len(h) >= 7 and h[0] == "#":
        try:
            return int(h[1:3], 16), int(h[3:5], 16), int(h[5:7], 16)
        except ValueError:
            pass
    return GREY


def _triangle_colours(p: Part, colours: list[str]) -> list[tuple[int, int, int]]:
    """One RGB per triangle: the part's extruder, overridden by Bambu paint (state n IS extruder n; 0 = the part's own)."""
    def rgb(ext: int | None) -> tuple[int, int, int]:
        return _hex(colours[ext - 1]) if ext and 0 < ext <= len(colours) else GREY
    base = rgb(p.extruder)
    table = {s: rgb(s) for s in _states(p.mesh)}
    out = []
    for t, st in enumerate(p.mesh.paint):
        if st == 255:
            leaves = p.mesh.split_paint[t]
            pick = next((s for s in leaves if s), 0)            # a split triangle is drawn in its first painted leaf
            out.append(table.get(pick, base))
        else:
            out.append(table[st] if st else base)
    return out


def render_layers(model: LoadedModel, view: str, width: int, height: int) -> dict[str, Any]:
    """Depth-tested drawing of the printing parts. -> per-pixel layers (``lit``, ``flat``, ``pick``: RGBA ``bytearray``s)."""
    c, right, up = _camera(view)
    light = _norm((c[0] + 0.3 * right[0] + 0.4 * up[0], c[1] + 0.3 * right[1] + 0.4 * up[1], c[2] + 0.3 * right[2] + 0.4 * up[2]))
    parts = [p for p in model.parts if p.role == "normal_part" and p.printable]
    projected = []
    lo = [math.inf, math.inf]
    hi = [-math.inf, -math.inf]
    for p in parts:
        pts = p.world_points("plate")
        sx = array("d"); sy = array("d"); sz = array("d")
        for x, y, z in pts:
            a = x * right[0] + y * right[1] + z * right[2]
            b = -(x * up[0] + y * up[1] + z * up[2])
            sx.append(a); sy.append(b); sz.append(x * c[0] + y * c[1] + z * c[2])
        lo[0] = min(lo[0], min(sx)); hi[0] = max(hi[0], max(sx))
        lo[1] = min(lo[1], min(sy)); hi[1] = max(hi[1], max(sy))
        projected.append((p, pts, sx, sy, sz))
    margin = 0.06 * min(width, height)
    scale = min((width - 2 * margin) / max(hi[0] - lo[0], 1e-9), (height - 2 * margin) / max(hi[1] - lo[1], 1e-9))
    ox = (width - scale * (hi[0] + lo[0])) / 2
    oy = (height - scale * (hi[1] + lo[1])) / 2
    n = width * height
    zbuf = [-math.inf] * n
    tri_rgb = [None] * n                                   # (r, g, b, shade 0..1, part index)
    for p, pts, sx, sy, sz in projected:
        colours = _triangle_colours(p, model.filament_colours)
        tris = p.mesh.triangles
        px = [ox + scale * v for v in sx]
        py = [oy + scale * v for v in sy]
        for t in range(len(tris) // 3):
            ia, ib, ic = tris[3 * t], tris[3 * t + 1], tris[3 * t + 2]
            x0, y0, x1, y1, x2, y2 = px[ia], py[ia], px[ib], py[ib], px[ic], py[ic]
            minx = int(math.floor(min(x0, x1, x2))); maxx = int(math.floor(max(x0, x1, x2)))
            miny = int(math.floor(min(y0, y1, y2))); maxy = int(math.floor(max(y0, y1, y2)))
            if maxx < 0 or maxy < 0 or minx >= width or miny >= height:
                continue
            a, b, cc = pts[ia], pts[ib], pts[ic]
            e1 = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
            e2 = (cc[0] - a[0], cc[1] - a[1], cc[2] - a[2])
            nrm = _cross(e1, e2)
            ln = math.sqrt(nrm[0] ** 2 + nrm[1] ** 2 + nrm[2] ** 2)
            shade = 0.35 + 0.65 * abs(_dot(nrm, light) / ln) if ln > 0 else 0.35
            r, g, bl = colours[t]
            rec = (r, g, bl, shade, p.index)
            if maxx == minx and maxy == miny:              # smaller than a pixel: one dot at its middle
                if 0 <= minx < width and 0 <= miny < height:
                    d = (sz[ia] + sz[ib] + sz[ic]) / 3
                    k = miny * width + minx
                    if d > zbuf[k]:
                        zbuf[k] = d; tri_rgb[k] = rec
                continue
            den = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
            if abs(den) < 1e-12:
                continue
            minx = max(minx, 0); miny = max(miny, 0); maxx = min(maxx, width - 1); maxy = min(maxy, height - 1)
            za, zb_, zc = sz[ia], sz[ib], sz[ic]
            for yy in range(miny, maxy + 1):
                cy = yy + 0.5
                row = yy * width
                for xx in range(minx, maxx + 1):
                    cx = xx + 0.5
                    l1 = ((y1 - y2) * (cx - x2) + (x2 - x1) * (cy - y2)) / den
                    l2 = ((y2 - y0) * (cx - x2) + (x0 - x2) * (cy - y2)) / den
                    l3 = 1.0 - l1 - l2
                    if l1 < -1e-9 or l2 < -1e-9 or l3 < -1e-9:
                        continue
                    d = l1 * za + l2 * zb_ + l3 * zc
                    k = row + xx
                    if d > zbuf[k]:
                        zbuf[k] = d; tri_rgb[k] = rec
    lit = bytearray(4 * n); flat = bytearray(4 * n); pick = bytearray(4 * n)
    for k, rec in enumerate(tri_rgb):
        if rec is None:
            continue
        r, g, bl, shade, idx = rec
        o = 4 * k
        lit[o:o + 4] = bytes((int(r * shade), int(g * shade), int(bl * shade), 255))
        flat[o:o + 4] = bytes((r, g, bl, 255))
        h = (idx * 67) % 256
        pick[o:o + 4] = bytes((h, (idx * 131 + 40) % 256, (idx * 29 + 90) % 256, 255))
    return {"lit": lit, "flat": flat, "pick": pick, "width": width, "height": height}


def resize(rgba: bytes | bytearray, w: int, h: int, nw: int, nh: int) -> bytearray:
    """Area-average resize of an RGBA picture (alpha-weighted so the transparent background does not tint the edge)."""
    out = bytearray(4 * nw * nh)
    for j in range(nh):
        y0 = j * h / nh; y1 = (j + 1) * h / nh
        for i in range(nw):
            x0 = i * w / nw; x1 = (i + 1) * w / nw
            sr = sg = sb = sa = tot = 0.0
            for yy in range(int(y0), min(h, int(math.ceil(y1)))):
                wy = min(yy + 1, y1) - max(yy, y0)
                for xx in range(int(x0), min(w, int(math.ceil(x1)))):
                    wt = wy * (min(xx + 1, x1) - max(xx, x0))
                    o = 4 * (yy * w + xx)
                    a = rgba[o + 3] * wt
                    sr += rgba[o] * a; sg += rgba[o + 1] * a; sb += rgba[o + 2] * a; sa += a; tot += wt
            if sa > 0:
                q = 4 * (j * nw + i)
                out[q:q + 4] = bytes((int(sr / sa), int(sg / sa), int(sb / sa), int(sa / tot)))
    return out


def encode_png(rgba: bytes | bytearray, w: int, h: int, opaque_on: tuple[int, int, int] | None = None) -> bytes:
    """RGBA -> PNG. With ``opaque_on`` the picture is flattened onto that colour and written as RGB (the 3MF's designer
    thumbnails are RGB, not RGBA)."""
    raw = bytearray()
    if opaque_on is None:
        ctype, bpp = 6, 4
        for y in range(h):
            raw.append(0); raw += rgba[4 * y * w:4 * (y + 1) * w]
    else:
        ctype = 2
        br, bg, bb = opaque_on
        for y in range(h):
            raw.append(0)
            for x in range(w):
                o = 4 * (y * w + x); a = rgba[o + 3] / 255
                raw += bytes((int(rgba[o] * a + br * (1 - a)), int(rgba[o + 1] * a + bg * (1 - a)), int(rgba[o + 2] * a + bb * (1 - a))))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, ctype, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(raw), 6)) + chunk(b"IEND", b""))


def decode_png(data: bytes) -> tuple[int, int, bytes]:
    """Read back a PNG THIS MODULE wrote (8-bit RGB/RGBA, filter 0). -> (width, height, rgba). For tests and checks."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    pos = 8
    idat = b""
    w = h = ctype = 0
    while pos < len(data):
        ln, tag = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + ln]
        if tag == b"IHDR":
            w, h, depth, ctype = struct.unpack(">IIBB", body[:10])
            if depth != 8 or ctype not in (2, 6):
                raise ValueError("only 8-bit RGB/RGBA")
        elif tag == b"IDAT":
            idat += body
        pos += 12 + ln
    bpp = 4 if ctype == 6 else 3
    raw = zlib.decompress(idat)
    out = bytearray()
    stride = w * bpp
    for y in range(h):
        row = raw[y * (stride + 1):(y + 1) * (stride + 1)]
        if row[0] != 0:
            raise ValueError("this reader only handles filter 0")
        px = row[1:]
        if bpp == 4:
            out += px
        else:
            for x in range(w):
                out += px[3 * x:3 * x + 3] + b"\xff"
    return w, h, bytes(out)
