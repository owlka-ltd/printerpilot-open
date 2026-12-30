"""A 3MF read for LOOKING AT: geometry plus the colour each triangle is meant to be printed in.

WHAT THE SYSTEM FRAMEWORK GIVES US (measured, macOS 26.6.2 and the iOS 26.3 simulator runtime):
``MDLAsset.canImportFileExtension("3mf")`` is **false**. Model I/O does not read 3MF at all, so it does not "drop the colour":
it drops the whole model (``MDLAsset(url:)`` logs "Could not load asset with unknown extension" and returns ``count == 0``). The
phone's preview card therefore showed "This file can't be shown as a 3D view" for every 3MF, coloured or not. There is nothing
to coax colour out of; the 3MF has to be parsed. STL, OBJ and PLY do load (``canImportFileExtension`` is true for all three).

WHERE COLOUR LIVES IN REAL FILES (read from the files named in tests/test_preview3mf.py, not from the spec):
  * Bambu Studio / Orca / MakerWorld: a per-triangle ``paint_color`` attribute ("4" = filament 1, "8" =
    filament 2, "0C" = filament 3, "5C" = filament 8 ...), looked up in ``filament_colour`` in
    ``Metadata/project_settings.config``; plus a per-object / per-part ``extruder`` in
    ``Metadata/model_settings.config`` for everything not painted.
  * 3MF core / materials extension: ``<basematerials><base displaycolor=.../>`` and
    ``<m:colorgroup><m:color color=.../>``, selected by ``pid``/``pindex`` on an object or ``pid``/``p1`` on a
    triangle. Orca's own calibration files (``calib/filament_flow``) use this form.

THE RESOLUTION ORDER for a triangle: its own paint, then its own pid/p1, then its object's pid/pindex, then
the Bambu part/object extruder, then nothing.

THE RULE THAT KEEPS PLAIN FILES PLAIN: colours are reported only when the model uses AT LEAST TWO distinct
looks (an uncoloured triangle counts as a look). A model that is entirely one colour, or has none, comes back
with ``coloured: false`` and every part's ``colour`` null, so the phone draws it with its ordinary material
exactly as it draws an STL. (A one-filament Bambu file would otherwise always turn up in whatever filament 1
happens to be set to.)

KNOWN APPROXIMATION: Bambu/Orca can paint PART of a triangle (the encoding is a tree of sub-triangles). The
mesh is not subdivided here; such a triangle takes the colour that covers most of it. Whole-face painting and
per-object colour are exact; fine detail painted inside one triangle is not reproduced.

Modifier parts, support blockers and non-"model" objects are not geometry you print, so they are not drawn.

THREAT MODEL: ordinary files and ordinary mistakes (a truncated zip, a missing file, an index past the end).
It is bounded (size and triangle caps) so a huge file cannot hang the hub, but it does not claim to resist a
hand-built hostile archive.

A DETAILED MODEL IS SIMPLIFIED, NEVER REFUSED (build 33, opening ``Macaroon_fidget-U1.3mf``: a blank viewer saying "This model
is too detailed to preview on the phone. It has more than two million triangles."). That file has 2,335,132 triangles,
and the old 2,000,000 cap was the dead end: everything after it (the simplifier, ``decimated_from``, the phone's "Simplified"
caption) already existed and never ran. The cap existed because the reader held every triangle as Python tuples (about 450 bytes
each: 1.08 GB peak for that file). Triangles are now held flat (``_Soup``: nine float64 and one colour index, about 76 bytes),
the XML is read with expat callbacks instead of building elements, and the ceiling moves to ``MAX_TRIANGLES`` (8 million), which
is a memory guard for a file no slicer would accept, not a size an ordinary download reaches. MEASURED on the Mac mini against
the real file: see ``tests/test_preview_heavy.py``. The file itself is only ever opened for reading.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import random
import re
import struct
import threading
import time
import xml.etree.ElementTree as ET
import zipfile
import zlib
from array import array
from pathlib import Path
from xml.parsers import expat
from typing import Any

from . import fast_mesh, hostos

# MEMORY GUARDS, not "too detailed for a phone": a phone is never sent more than PREVIEW_TARGET_TRIANGLES, whatever the
# file holds. A Bambu .model costs about 82 bytes of XML per triangle (Macaroon: 190.7 MB for 2.34 M), so the byte cap
# sits just above the triangle cap's worth of XML. At the triangle cap the flat store is about 600 MB, transiently.
MAX_MODEL_BYTES = 4 * 1024 * 1024 * 1024  # uncompressed .model XML we are willing to walk (it is streamed, never held)
MAX_TRIANGLES = 8_000_000                # placed triangles a caller may hold IN FULL (``expand``)
# Distinct triangles a PREVIEW may read (a 12.96-million-triangle two-plate project was refused while Bambu
# Handy opened it). A preview never places them: each mesh is simplified first. About 30 bytes each while held.
MAX_SCENE_TRIANGLES = 24_000_000

log = logging.getLogger("printerpilot.preview3mf")
_UNITS = {"micron": 0.001, "millimeter": 1.0, "centimeter": 10.0, "inch": 25.4, "foot": 304.8, "meter": 1000.0}
_HEX = re.compile(r"^#?([0-9a-fA-F]{6})(?:[0-9a-fA-F]{2})?$")


class PreviewError(Exception):
    def __init__(self, reason: str, fix: str = ""):
        super().__init__(reason)
        self.reason, self.fix = reason, fix


def _tag(e: ET.Element) -> str:
    return e.tag.rsplit("}", 1)[-1]


def norm_colour(s: Any) -> str | None:
    """'#RRGGBB' or '#RRGGBBAA' -> 'RRGGBB' upper-case with a leading '#'; anything else None. Alpha is dropped:
    the preview draws opaque, and a translucent filament is still that colour."""
    m = _HEX.match(str(s).strip()) if s is not None else None
    return "#" + m.group(1).upper() if m else None


# ---------------------------------------------------------------------------------------------------------------
# Bambu / Orca per-triangle paint
def paint_state(code: str) -> int | None:
    """The filament number (1-based, 0 = unpainted) that covers most of a triangle, from its ``paint_color``.

    The string is a run of hex nibbles read from the END. A nibble with the low two bits zero is a whole
    (sub)triangle whose state is ``nibble >> 2``; state 3 means the next nibble holds ``state - 3``. A nibble
    with a non-zero low pair says the triangle is split into ``(low pair) + 1`` children, which follow. The
    children are weighted equally (exact for 1 and 3 split sides, an approximation for 2).
    None when the code does not parse: the caller then ignores the paint rather than guessing."""
    try:
        nibs = [int(c, 16) for c in reversed(code.strip())]
    except ValueError:
        return None
    if not nibs:
        return None
    pos = 0

    def node(depth: int) -> dict[int, float]:
        nonlocal pos
        if depth > 16:
            raise IndexError
        c = nibs[pos]
        pos += 1
        splits = c & 3
        if splits == 0:
            st = c >> 2
            if st == 3:
                st = nibs[pos] + 3
                pos += 1
            return {st: 1.0}
        acc: dict[int, float] = {}
        n = splits + 1
        for _ in range(n):
            for k, v in node(depth + 1).items():
                acc[k] = acc.get(k, 0.0) + v / n
        return acc

    try:
        weights = node(0)
    except IndexError:
        return None
    return max(weights.items(), key=lambda kv: (round(kv[1], 9), -kv[0]))[0]


# ---------------------------------------------------------------------------------------------------------------
# 3MF structure
Affine = tuple[float, ...]       # 12 numbers, 3MF order: m00 m01 m02 m10 m11 m12 m20 m21 m22 tx ty tz
_IDENT: Affine = (1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0)


def _affine(s: str | None) -> Affine:
    if not s:
        return _IDENT
    try:
        v = tuple(float(x) for x in s.split())
    except ValueError:
        return _IDENT
    return v if len(v) == 12 else _IDENT


def _then(a: Affine, b: Affine) -> Affine:
    """Apply ``a`` first, then ``b`` (3MF row-vector convention: p' = p*M + t)."""
    out: list[float] = []
    for r in range(3):
        for c in range(3):
            out.append(sum(a[r * 3 + k] * b[k * 3 + c] for k in range(3)))
    for c in range(3):
        out.append(sum(a[9 + k] * b[k * 3 + c] for k in range(3)) + b[9 + c])
    return tuple(out)


class _Obj:
    __slots__ = ("type", "pid", "pindex", "verts", "tris", "attr", "comps", "blocks", "used")

    def __init__(self) -> None:
        self.type = "model"
        self.pid: str | None = None
        self.pindex: int | None = None
        self.verts: array | None = None          # flat x, y, z (float64), or None for a components-only object
        self.tris = array("i")                   # flat v1, v2, v3
        self.attr = array("I")                   # per triangle: index into _Parsed.attrs, its (pid, p1, paint)
        self.comps: list[tuple[str, str, Affine]] = []
        # Read by the fast reader, the numbers stay there (``fast_mesh``): ``verts``, ``tris`` and ``attr`` are then empty, and
        # these are its block numbers {kind: number} and the ``attrs`` indices its triangles use.
        self.blocks: dict[str, int] = {}
        self.used: set[int] | None = None


class _Parsed:
    def __init__(self) -> None:
        self.objs: dict[tuple[str, str], _Obj] = {}
        self.groups: dict[tuple[str, str], list[str | None]] = {}     # (file, pid) -> colours
        self.items: list[tuple[str, str, Affine]] = []
        self.unit = 1.0
        # A triangle's own colour selectors, interned: a painted model repeats a handful of (pid, p1, paint) values
        # millions of times, so each triangle stores one small index instead of three Python objects.
        self.attrs: list[tuple[str | None, int | None, str | None]] = [(None, None, None)]
        self.attr_ids: dict[tuple[str | None, int | None, str | None], int] = {(None, None, None): 0}


class _Soup:
    """Every printable triangle, flat: ``xyz`` holds nine float64 per triangle (three corners), ``col`` one index into
    ``palette`` (a colour string or None). About 76 bytes a triangle against ~450 for a list of tuples, which is what
    lets a 2-million-triangle model be read at all. Indexing and iterating give the old ``(a, b, c, colour)`` tuples,
    so ``model_preview`` and the tests read it exactly as they read the list."""
    __slots__ = ("xyz", "col", "palette", "_pidx")

    def __init__(self) -> None:
        self.xyz = array("d")
        self.col = array("I")
        self.palette: list[str | None] = []
        self._pidx: dict[str | None, int] = {}

    def colour_index(self, colour: str | None) -> int:
        i = self._pidx.get(colour)
        if i is None:
            i = self._pidx[colour] = len(self.palette)
            self.palette.append(colour)
        return i

    def add(self, a: Any, b: Any, c: Any, colour: str | None) -> None:
        self.xyz.extend((a[0], a[1], a[2], b[0], b[1], b[2], c[0], c[1], c[2]))
        self.col.append(self.colour_index(colour))

    @classmethod
    def of(cls, tris: Any) -> "_Soup":
        if isinstance(tris, _Soup):
            return tris
        s = cls()
        for a, b, c, col in tris:
            s.add(a, b, c, col)
        return s

    def __len__(self) -> int:
        return len(self.col)

    def _one(self, i: int) -> tuple[Any, Any, Any, str | None]:
        x = self.xyz[9 * i: 9 * i + 9]
        return (x[0], x[1], x[2]), (x[3], x[4], x[5]), (x[6], x[7], x[8]), self.palette[self.col[i]]

    def __getitem__(self, i: Any) -> Any:
        if isinstance(i, slice):
            return [self._one(j) for j in range(*i.indices(len(self)))]
        if i < 0:
            i += len(self)
        if not 0 <= i < len(self):
            raise IndexError(i)
        return self._one(i)

    def __iter__(self) -> Any:
        for s, block, cols in self.blocks():
            pal = self.palette
            for j in range(len(cols)):
                x = block[9 * j: 9 * j + 9]
                yield (x[0], x[1], x[2]), (x[3], x[4], x[5]), (x[6], x[7], x[8]), pal[cols[j]]

    def blocks(self, size: int = 65536) -> Any:
        """``(first index, flat coordinates as a Python list, colour indices)`` a block at a time: reading floats out
        of a list is several times faster than indexing the array one value at a time."""
        n = len(self)
        for s in range(0, n, size):
            e = min(n, s + size)
            yield s, self.xyz[9 * s: 9 * e].tolist(), self.col[s:e].tolist()

    def bounds(self) -> tuple[list[float], list[float]]:
        if not len(self):
            return [float("inf")] * 3, [float("-inf")] * 3
        lo, hi = [], []
        for k in range(3):
            axis = self.xyz[k::3]
            lo.append(float(min(axis)))
            hi.append(float(max(axis)))
        return lo, hi


def _int(v: str | None) -> int | None:
    try:
        return int(v) if v is not None else None
    except ValueError:
        return None


class _TooDetailed(PreviewError):
    """Refused for its triangle count (told apart so a fallback with a lower ceiling can say what really happened)."""


def _too_detailed(limit: int | None = None) -> PreviewError:
    return _TooDetailed("This model is too large for the hub to read.",
                        f"It has more than {(limit or MAX_TRIANGLES) // 1_000_000} million triangles. The file itself is fine to print.")


def _local(name: str) -> str:
    return name.rsplit("}", 1)[-1]


# THE FAST PATH THROUGH THE XML. A slicer writes a mesh as millions of identical lines, ``<vertex x=".." y=".." z=".."/>`` and
# ``<triangle v1=".." v2=".." v3=".."/>``, and one Python callback per line was most of the wait (12.6 s on a file of
# 26 million placed triangles). A run of EXACTLY those lines is turned into numbers in one numpy step and replaced, in what
# expat sees, by one marker element. Anything else (paint, pid, another attribute order, a comment, a bad number, a
# namespace prefix) is left as it is and read element by element, so the slow path still decides what is valid.
_BULK_CHUNK = 4 * 1024 * 1024
_BULK = {  # block: (element opening up to the first value, the two separators, numpy dtype)
    b"vertices": (b'<vertex x="', b'" y="', b'" z="', "float64"),
    b"triangles": (b'<triangle v1="', b'" v2="', b'" v3="', "int64"),
}


def _bulk_values(body: bytes, kind: bytes) -> Any:
    """The numbers in ``body`` as a flat array, or None unless ``body`` is nothing but canonical lines of ``kind``."""
    head, s1, s2, dtype = _BULK[kind]
    n = body.count(head)
    if not n or body.count(b'"') != 6 * n or body.count(s1) != n or body.count(s2) != n or body.count(b'"/>') != n \
            or b'""' in body:
        return None
    text = body.replace(head, b"\x00 ").replace(s1, b" ").replace(s2, b" ").replace(b'"/>', b" ")
    words = text.split()
    # Each line must have become: the marker, three numbers. Text between elements would break the pattern.
    if len(words) != 4 * n or words[0::4].count(b"\x00") != n:
        return None
    del words[0::4]
    try:
        import numpy as np
        return np.array(words, dtype=dtype)
    except (ValueError, OverflowError, ImportError):
        return None


def _bulk_chunks(f: Any, blocks: dict[str, Any]) -> Any:
    """``f``'s bytes for expat, with every canonical run replaced by ``<_bulk k="n"/>`` and its numbers put in ``blocks``."""
    buf = b""
    inside: bytes | None = None
    eof = False
    count = 0
    while True:
        if not eof:
            more = f.read(_BULK_CHUNK)
            eof = not more
            buf += more
        while True:
            if inside is None:
                found = [(i, k) for k in _BULK if (i := buf.find(b"<" + k + b">")) >= 0]
                if not found:
                    # keep the last few bytes: an opening tag may be cut in two by the chunk
                    cut = len(buf) if eof else max(0, len(buf) - 16)
                    if cut:
                        yield buf[:cut]
                        buf = buf[cut:]
                    break
                i, inside = min(found)
                i += len(inside) + 2
                yield buf[:i]
                buf = buf[i:]
            end = buf.find(b"</" + inside + b">")
            if end >= 0:
                cut = end
            else:
                last = buf.rfind(b'"/>')
                cut = last + 3 if last >= 0 else 0
            body = buf[:cut]
            values = _bulk_values(body, inside) if body else None
            if values is None:
                if body:
                    yield body
            else:
                count += 1
                blocks[str(count)] = (inside, values)
                yield b'<_bulk k="%d"/>' % count
            buf = buf[cut:]
            if end >= 0:
                inside = None
                continue
            if eof or len(buf) > 8 * _BULK_CHUNK:          # not the shape we know: hand it to expat as it is
                if buf:
                    yield buf
                buf = b""
            break
        if eof:
            if buf:
                yield buf
            return


def _parse_model(z: zipfile.ZipFile, info: zipfile.ZipInfo, out: _Parsed, is_root: bool, budget: list[int],
                 limit: int | None = None) -> None:
    """Walk one .model file with expat callbacks: no element objects are built, vertices and triangles go straight into
    flat arrays, and the triangle cap is checked as each one arrives, so a model past the cap is refused BEFORE it is
    held rather than after."""
    blocks: dict[str, Any] = {}
    try:
        with z.open(info) as f:
            _walk_model(_bulk_chunks(f, blocks), info.filename, out, is_root, budget, limit, blocks)
    except expat.ExpatError:
        raise PreviewError("The model inside this 3MF is not readable.", "Re-export it from the slicer.") from None
    except (zipfile.BadZipFile, EOFError, OSError):
        raise PreviewError("The model inside this 3MF is not readable.", "The file looks damaged; download it again.") from None


def _walk_model(pieces: Any, fname: str, out: _Parsed, is_root: bool, budget: list[int], limit: int | None,
                blocks: dict[str, Any], fast: bool = False) -> None:
    """The XML itself. ``blocks``: what each ``<_bulk k="n"/>`` in it stands for, (kind, numbers); with ``fast`` the fast
    reader's own description of block n, whose numbers it keeps."""
    cur: list[_Obj | None] = [None]
    group: list[Any] = [None]                     # (key, colours) while inside basematerials / colorgroup
    _ids = [""]                                   # the id of the object being read
    attrs, attr_ids = out.attrs, out.attr_ids
    cap = MAX_TRIANGLES if limit is None else limit

    def start(name: str, a: dict[str, str]) -> None:
        t = _local(name)
        o = cur[0]
        if fast and t in ("_bulk", "vertex", "triangle"):
            found = blocks.pop(a.get("k") or "", None)
            if found is None or (o is not None and (o.verts is None or found["kind"] in o.blocks)):
                raise fast_mesh.Unusable("its meshes are not written the usual way")
            if o is not None:
                o.blocks[found["kind"]] = int(a["k"])
                if found["kind"] == "triangles":
                    o.used = set(found["used"])
        elif t == "_bulk":
            kind, values = blocks.pop(a.get("k") or "", (None, None))
            if o is None or kind is None:
                return
            if kind == b"vertices":
                if o.verts is not None:
                    o.verts.frombytes(values.tobytes())
            else:
                n = len(values) // 3
                budget[0] += n
                if budget[0] > cap:
                    raise _too_detailed(cap)
                import numpy as np
                o.tris.frombytes(np.ascontiguousarray(values, dtype=np.dtype(f"i{o.tris.itemsize}")).tobytes())
                o.attr.frombytes(bytes(o.attr.itemsize * n))       # index 0 of ``attrs``: no selector of its own
        elif t == "vertex":
            if o is not None and o.verts is not None:
                try:
                    o.verts.extend((float(a["x"]), float(a["y"]), float(a["z"])))
                except (KeyError, TypeError, ValueError):
                    raise PreviewError("A vertex in this 3MF has no usable position.") from None
        elif t == "triangle":
            if o is None:
                return
            v1, v2, v3 = _int(a.get("v1")), _int(a.get("v2")), _int(a.get("v3"))
            if v1 is None or v2 is None or v3 is None:
                return
            o.tris.extend((v1, v2, v3))
            key = (a.get("pid"), _int(a.get("p1")), a.get("paint_color"))
            k = attr_ids.get(key)
            if k is None:
                k = attr_ids[key] = len(attrs)
                attrs.append(key)
            o.attr.append(k)
            budget[0] += 1
            if budget[0] > cap:
                raise _too_detailed(cap)
        elif t == "object":
            o = cur[0] = _Obj()
            o.type = a.get("type") or "model"
            o.pid, o.pindex = a.get("pid"), _int(a.get("pindex"))
            _ids[0] = a.get("id") or ""
        elif t == "mesh":
            if o is not None:
                o.verts = array("d")
        elif t == "component":
            if o is not None:
                path = next((val for k, val in a.items() if k.endswith("}path") or k == "path"), None)
                o.comps.append(((path or fname).lstrip("/"), a.get("objectid") or "", _affine(a.get("transform"))))
        elif t in ("basematerials", "colorgroup"):
            group[0] = (a.get("id") or "", [])
        elif t in ("base", "color"):
            if group[0] is not None:
                group[0][1].append(norm_colour(a.get("displaycolor") if t == "base" else a.get("color")))
        elif t == "model":
            if is_root:
                out.unit = _UNITS.get(a.get("unit", "millimeter"), 1.0)
        elif t == "item":
            if is_root:
                out.items.append((fname, a.get("objectid") or "", _affine(a.get("transform"))))

    def end(name: str) -> None:
        t = _local(name)
        if t == "object":
            if cur[0] is not None:
                out.objs[(fname, _ids[0])] = cur[0]
            cur[0] = None
        elif t in ("basematerials", "colorgroup"):
            if group[0] is not None:
                out.groups[(fname, group[0][0])] = group[0][1]
            group[0] = None

    parser = expat.ParserCreate(namespace_separator="}")
    parser.buffer_text = True
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    for piece in pieces:
        parser.Parse(piece, False)
    parser.Parse(b"", True)


def _root_model(z: zipfile.ZipFile) -> str:
    try:
        rels = ET.fromstring(z.read("_rels/.rels"))
        for r in rels:
            if r.get("Type", "").endswith("/3dmodel") and r.get("Target"):
                name = r.get("Target", "").lstrip("/")
                if name in z.namelist():
                    return name
    except (KeyError, ET.ParseError):
        pass
    for n in z.namelist():
        if n.lower() == "3d/3dmodel.model":
            return n
    raise PreviewError("This 3MF has no model in it.", "Re-export it from the slicer.")


def _bambu_settings(z: zipfile.ZipFile) -> tuple[list[str | None], dict[str, dict[str, Any]]]:
    """(filament palette, {object id: {"extruder": int, "parts": {part id: {"extruder": int|None, "geometry": bool}}}})."""
    palette: list[str | None] = []
    try:
        cfg = json.loads(z.read("Metadata/project_settings.config"))
        raw = cfg.get("filament_colour")
        if isinstance(raw, list):
            palette = [norm_colour(c) for c in raw]
    except (KeyError, ValueError):
        pass
    objects: dict[str, dict[str, Any]] = {}
    try:
        root = ET.fromstring(z.read("Metadata/model_settings.config"))
    except (KeyError, ET.ParseError):
        return palette, objects

    def meta(e: ET.Element, key: str) -> str | None:
        for m in e:
            if _tag(m) == "metadata" and m.get("key") == key:
                return m.get("value")
        return None

    for o in root:
        if _tag(o) != "object":
            continue
        parts: dict[str, dict[str, Any]] = {}
        for p in o:
            if _tag(p) == "part":
                parts[p.get("id") or ""] = {"extruder": _int(meta(p, "extruder")),
                                            "geometry": (p.get("subtype") or "normal_part") == "normal_part"}
        objects[o.get("id") or ""] = {"extruder": _int(meta(o, "extruder")), "parts": parts}
    return palette, objects


def read_plates(z: zipfile.ZipFile) -> list[tuple[int, str, frozenset[str]]]:
    """The slicer's build plates, from ``Metadata/model_settings.config`` (Bambu Studio, Orca, every MakerWorld download):
    ``(plate number, plate name, the build-item object ids on it)`` in plate order. A file without that config, or with
    nothing readable in it, has none: ``[]``. Never raises for an ordinary bad file."""
    try:
        root = ET.fromstring(z.read("Metadata/model_settings.config"))
    except (KeyError, ET.ParseError, OSError, zipfile.BadZipFile, RuntimeError, ValueError):
        return []

    def meta(e: ET.Element, key: str) -> str | None:
        for m in e:
            if _tag(m) == "metadata" and m.get("key") == key:
                return m.get("value")
        return None

    plates: list[tuple[int, str, frozenset[str]]] = []
    for k, pl in enumerate((e for e in root if _tag(e) == "plate"), start=1):
        n = _int(meta(pl, "plater_id")) or k
        objs = frozenset(v for mi in pl if _tag(mi) == "model_instance" if (v := meta(mi, "object_id")))
        plates.append((n, meta(pl, "plater_name") or "", objs))
    plates.sort(key=lambda p: p[0])
    return plates


def _extruder_colour(n: int | None, palette: list[str | None]) -> str | None:
    if n is None:
        return None
    n = n or 1                     # Bambu writes 0 for "the default filament", which is filament 1
    return palette[n - 1] if 0 < n <= len(palette) else None


# ---------------------------------------------------------------------------------------------------------------
# THE SCENE: each mesh ONCE, and every place it is put.
#
# One slipper mesh of 3,760,276 triangles (plus a 520-triangle hanging loop) is placed 12 times as build items. The file's own count
# is under ``MAX_TRIANGLES``, but the reader copied every placement into the flat store before simplifying, so the third copy crossed
# 8 million and the hub refused a file any slicer prints. Now the file is read as a scene: every distinct mesh in its context (a
# ``_Leaf``) once, and the list of places it goes (``visits``). A preview that needs simplifying simplifies each DISTINCT mesh once,
# to its share of the target, and only then places it: 12 copies cost one simplification, and the flat store never holds more than the
# phone is sent.
class _Leaf:
    """One mesh object as it is drawn in one context: its own vertices and triangles (shared with the parse, never copied)
    and the scene-palette index of each distinct per-triangle selector (``lut``)."""
    __slots__ = ("obj", "lut", "count")

    def __init__(self, obj: _Obj, lut: dict[int, int]) -> None:
        self.obj, self.lut, self.count = obj, lut, -1


# A part this small (in triangles, per copy) is never simplified when a scene is: a hanging loop, a label, a peg is the detail a
# customer looks for, and clustering at the big part's cell size erases it (2.4 mm loop is 520 triangles).
SMALL_PART_TRIANGLES = 2_000
# The fewest triangles a simplified part is asked for, so a medium part beside a huge one keeps a recognisable shape.
MIN_PART_TRIANGLES = 200


class _Scene:
    def __init__(self, palette: list[str | None]) -> None:
        self.palette = palette                            # colour strings; triangles carry indices into it
        self.leaves: dict[tuple[Any, ...], _Leaf] = {}
        self.visits: list[tuple[tuple[Any, ...], Affine, int]] = []      # (leaf key, world affine incl. unit, item index)
        self.items: list[str] = []                       # the object id of each build item, in order
        # The slicer's build plates (Bambu Studio / Orca ``Metadata/model_settings.config``): (plate number, name, the object
        # ids on it), in plate order. Empty for a file that does not say. See ``read_plates``.
        self.plates: list[tuple[int, str, frozenset[str]]] = []
        self._expanded: _Soup | None = None

    def _soup(self) -> _Soup:
        s = _Soup()
        s.palette = list(self.palette)
        s._pidx = {c: i for i, c in reversed(list(enumerate(s.palette)))}
        return s

    @property
    def instanced(self) -> bool:
        seen: set[tuple[Any, ...]] = set()
        for key, _m, _i in self.visits:
            if key in seen:
                return True
            seen.add(key)
        return False

    def leaf_count(self, key: tuple[Any, ...]) -> int:
        """How many of the leaf's triangles name real vertices (a triangle past the end is skipped, as ``expand`` does)."""
        leaf = self.leaves[key]
        if leaf.count < 0:
            import numpy as np
            o = leaf.obj
            n = len(o.verts) // 3 if o.verts is not None else 0
            T = np.frombuffer(o.tris, dtype=np.dtype(f"i{o.tris.itemsize}")).reshape(-1, 3)
            leaf.count = int(((T >= 0) & (T < n)).all(axis=1).sum()) if len(T) else 0
        return leaf.count

    def total(self, visits: list[tuple[tuple[Any, ...], Affine, int]] | None = None) -> int:
        return sum(self.leaf_count(k) for k, _m, _i in (self.visits if visits is None else visits))

    def expand(self) -> _Soup:
        """Every placement of every mesh, in full, in build order: what ``read_triangles`` always returned. Refused past
        ``MAX_TRIANGLES`` (a memory guard); a caller that only needs a preview uses ``preview_soup`` instead."""
        if self._expanded is not None:
            return self._expanded
        soup = self._soup()
        for key, m, _i in self.visits:
            o, lut = self.leaves[key].obj, self.leaves[key].lut
            v = o.verts.tolist()
            m0, m1, m2, m3, m4, m5, m6, m7, m8, m9, m10, m11 = m
            world = [(x * m0 + y * m3 + z * m6 + m9, x * m1 + y * m4 + z * m7 + m10, x * m2 + y * m5 + z * m8 + m11)
                     for x, y, z in zip(v[0::3], v[1::3], v[2::3])]
            del v
            n = len(world)
            xyz_extend, col_append = soup.xyz.extend, soup.col.append
            t = o.tris
            for a, b, c, attr in zip(t[0::3], t[1::3], t[2::3], o.attr):
                if not (0 <= a < n and 0 <= b < n and 0 <= c < n):
                    continue
                xyz_extend(world[a] + world[b] + world[c])
                col_append(lut[attr])
            if len(soup) > MAX_TRIANGLES:       # instancing: 100 copies of a 100k mesh is 10M whatever the file's own count
                raise _too_detailed()
        if not len(soup):
            raise PreviewError("This 3MF has no printable shape in it.")
        self._expanded = soup
        return soup

    def plate_visits(self, plate: int) -> list[tuple[tuple[Any, ...], Affine, int]]:
        """The placements of the build items on slicer plate ``plate`` (its number as the file numbers it, from 1)."""
        objs = next((o for n, _name, o in self.plates if n == plate), None)
        if objs is None:
            return []
        return [v for v in self.visits if 0 <= v[2] < len(self.items) and self.items[v[2]] in objs]

    def bounds(self, visits: list[tuple[tuple[Any, ...], Affine, int]]) -> tuple[list[float], list[float]] | None:
        """The exact extent of ``visits`` (full meshes, never simplified), or None when they place nothing."""
        import numpy as np
        lo = np.full(3, np.inf)
        hi = np.full(3, -np.inf)
        by_key: dict[tuple[Any, ...], list[Affine]] = {}
        for key, m, _i in visits:
            by_key.setdefault(key, []).append(m)
        for key, ms in by_key.items():
            V, T, _C = _leaf_arrays(self.leaves[key])
            if not len(T):
                continue
            used = np.zeros(len(V), dtype=bool)
            used[T.ravel()] = True
            full = V if used.all() else V[used]
            for L, ts in _linear_groups(ms):
                pl = np.empty(3)
                ph = np.empty(3)
                for c in range(3):
                    col = full @ L[:, c]
                    pl[c], ph[c] = col.min(), col.max()
                for t in ts:
                    lo = np.minimum(lo, pl + t)
                    hi = np.maximum(hi, ph + t)
        if not np.isfinite(lo).all():
            return None
        return [float(x) for x in lo], [float(x) for x in hi]

    def plate_list(self) -> list[dict[str, Any]]:
        """The file's slicer plates for the phone, each with its own size: ``[{plate, name, objects, size_mm}]``. Empty
        unless the file has TWO OR MORE plates with something on them (one plate is just "the model", as it always was).

        a MakerWorld nutcracker of 10 plates: every plate's parts were laid out as ONE model, "Size of one 1413 x 1035 x 157 mm",
        strewn round one bed. A plate is the unit a slicer prints, so its size is the one that means anything."""
        out: list[dict[str, Any]] = []
        for n, name, _objs in self.plates:
            vs = self.plate_visits(n)
            if not vs:
                continue
            b = self.bounds(vs)
            if b is None:
                continue
            lo, hi = b
            out.append({"plate": n, "name": name or None, "objects": len({v[2] for v in vs}),
                        "size_mm": [round(hi[k] - lo[k], 1) for k in range(3)]})
        return out if len(out) >= 2 else []

    def one_copy(self) -> list[tuple[tuple[Any, ...], Affine, int]]:
        """The placements of the FIRST build item of the object placed most often: one copy of a plate of copies."""
        if not self.items:
            return list(self.visits)
        counts: dict[str, int] = {}
        for oid in self.items:
            counts[oid] = counts.get(oid, 0) + 1
        best = max(counts.items(), key=lambda kv: kv[1])[0]
        first = self.items.index(best)
        return [v for v in self.visits if v[2] == first]

    def shares(self, target: int, vs: list[tuple[tuple[Any, ...], Affine, int]],
               ) -> tuple[int, dict[tuple[Any, ...], int]]:
        """(how many triangles ``vs`` place, how many each distinct mesh may keep for about ``target`` in all)."""
        total = self.total(vs)
        if total == 0:
            raise PreviewError("This 3MF has no printable shape in it.")
        per: dict[tuple[Any, ...], int] = {}
        for key, _m, _i in vs:
            per[key] = per.get(key, 0) + 1
        small = {k for k in per if self.leaf_count(k) <= SMALL_PART_TRIANGLES}
        small_cost = sum(self.leaf_count(k) * per[k] for k in small)
        if small_cost > target // 2:
            small = set()
            small_cost = 0
        big_cost = total - small_cost
        ratio = 1.0 if total <= target or big_cost == 0 else max(0.0, (target - small_cost) / big_cost)

        def want(key: tuple[Any, ...]) -> int:
            n = self.leaf_count(key)
            return n if (key in small or ratio >= 1.0) else max(min(n, MIN_PART_TRIANGLES), int(n * ratio))
        return total, {key: want(key) for key in per}

    def sameness(self, key: tuple[Any, ...], want: int) -> tuple[Any, ...]:
        """Two leaves with the same one are the same mesh in the same colours at the same detail: simplified once."""
        return id(self.leaves[key].obj), tuple(sorted(self.leaves[key].lut.items())), want

    def reply(self, target: int, visits: list[tuple[tuple[Any, ...], Affine, int]] | None = None,
              coloured_file: bool = False) -> dict[str, Any]:
        """The wire reply (``_preview_from``) for the whole file, or for ``visits`` alone."""
        if visits is not None:
            soup, total, bounds = self.preview_soup(target, visits)
            return _preview_from(soup, target, original=total, bounds=bounds, coloured_file=coloured_file)
        soup, total, whole = scene_soup(self, target)
        return _preview_from(soup, target) if whole is None else _preview_from(soup, target, original=total, bounds=whole)

    def preview_soup(self, target: int, visits: list[tuple[tuple[Any, ...], Affine, int]] | None = None,
                     ) -> tuple[_Soup, int, tuple[list[float], list[float]]]:
        """(triangles, how many the placements really hold, their exact bounds) with at most about ``target`` triangles.

        Each DISTINCT mesh is simplified once, to its share of the target, and then placed: a part placed 12 times gets a
        twelfth of what it would get alone. A part of at most ``SMALL_PART_TRIANGLES`` is kept as it is (unless the small
        parts alone would take more than half the target), so a hanging loop keeps its shape and its own colour.
        The bounds are of the FULL meshes, so a plate-fit verdict never depends on what simplification dropped."""
        import numpy as np
        vs = self.visits if visits is None else visits
        total, wants = self.shares(target, vs)
        meshes: dict[tuple[Any, ...], Any] = {}
        done: dict[tuple[Any, ...], Any] = {}        # one mesh in the same colours is simplified once, whoever places it
        lo = np.full(3, np.inf)
        hi = np.full(3, -np.inf)
        for key, want in wants.items():
            V, T, C = _leaf_arrays(self.leaves[key])
            if len(T):
                used = np.zeros(len(V), dtype=bool)
                used[T.ravel()] = True
                full = V if used.all() else V[used]
                del used
                for L, ts in _linear_groups([m for k, m, _i in vs if k == key]):
                    # one output axis at a time: a column of the product, never the whole transformed copy
                    pl = np.empty(3)
                    ph = np.empty(3)
                    for c in range(3):
                        col = full @ L[:, c]
                        pl[c], ph[c] = col.min(), col.max()
                        del col
                    for t in ts:
                        lo = np.minimum(lo, pl + t)
                        hi = np.maximum(hi, ph + t)
                del full
            same = self.sameness(key, want)
            if same not in done:
                done[same] = _simplify(V, T, C, want) if len(T) > want else _compact(V, T, C)
            meshes[key] = done[same]
        soup = self._soup()
        for key, m, _i in vs:
            V, T, C = meshes[key]
            if not len(T):
                continue
            L, t = _linear(m)
            W = (V @ L + t)[T].reshape(-1)
            soup.xyz.frombytes(np.ascontiguousarray(W, dtype=np.float64).tobytes())
            soup.col.frombytes(np.ascontiguousarray(C, dtype=np.uint32).tobytes())
        if not len(soup):
            raise PreviewError("This 3MF has no printable shape in it.")
        return soup, total, ([float(x) for x in lo], [float(x) for x in hi])


class _FastScene(_Scene):
    """A scene whose meshes are held by the fast reader. Same rules, same answers: it is asked where ``_Scene`` would work it
    out. Any question may raise ``fast_mesh.Unusable``; the caller then reads the file again as a plain ``_Scene``."""

    def __init__(self, palette: list[str | None], engine: "fast_mesh.Engine") -> None:
        super().__init__(palette)
        self.engine = engine

    def _blocks(self, key: tuple[Any, ...]) -> tuple[int, int] | None:
        b = self.leaves[key].obj.blocks
        return (b["vertices"], b["triangles"]) if len(b) == 2 else None

    def leaf_count(self, key: tuple[Any, ...]) -> int:
        leaf = self.leaves[key]
        if leaf.count < 0:
            blocks = self._blocks(key)
            leaf.count = self.engine.ask("count", meshes=[blocks])[0]["counts"][0] if blocks else 0
        return leaf.count

    def bounds(self, visits: list[tuple[tuple[Any, ...], Affine, int]]) -> tuple[list[float], list[float]] | None:
        got = self.engine.ask("bounds", visits=[[*b, m] for k, m, _i in visits if (b := self._blocks(k))])[0]["bounds"]
        return None if got is None else (got[0], got[1])

    def reply(self, target: int, visits: list[tuple[tuple[Any, ...], Affine, int]] | None = None,
              coloured_file: bool = False) -> dict[str, Any]:
        """As ``_Scene.reply``. A reply bigger than ``PREVIEW_TARGET_TRIANGLES`` comes with ``packed``, the deflated
        end of the container for the disk (``_container``), instead of its parts' vertices and indices: nothing in this
        process reads those."""
        vs = self.visits if visits is None else visits
        total, wants = self.shares(target, vs)
        packed = target > PREVIEW_TARGET_TRIANGLES
        meshes: list[dict[str, Any]] = []
        at: dict[tuple[Any, ...], int] = {}
        mesh_of: dict[tuple[Any, ...], int] = {}
        for key, want in wants.items():
            blocks = self._blocks(key)
            if blocks is None or not self.leaf_count(key):
                continue
            same = self.sameness(key, want)
            if same not in at:
                at[same] = len(meshes)
                meshes.append({"vertices": blocks[0], "triangles": blocks[1], "want": want,
                               "lut": list(self.leaves[key].lut.items())})
            mesh_of[key] = at[same]
        said, body = self.engine.ask("draw", meshes=meshes, visits=[[mesh_of[k], m] for k, m, _i in vs if k in mesh_of],
                                     plain=[c is None for c in self.palette], coloured_file=coloured_file, packed=packed)
        parts, taken = [], 0
        for p in said["parts"]:
            colour = None if p["colour"] is None else self.palette[p["colour"]]
            part = {"colour": colour, "vertex_count": p["vertex_count"], "triangle_count": p["triangle_count"]}
            if packed:
                part.update(box_min=p["box_min"], box_max=p["box_max"])
            else:
                v, i = 12 * p["vertex_count"], 12 * p["triangle_count"]
                part["vertices"] = base64.b64encode(body[taken:taken + v]).decode("ascii")
                part["indices"] = base64.b64encode(body[taken + v:taken + v + i]).decode("ascii")
                taken += v + i
            parts.append(part)
        lo, hi = self.bounds(vs) or ([float("inf")] * 3, [float("-inf")] * 3)
        out = _reply_of(said["coloured"], said["triangles"], total, lo, hi, parts)
        if packed:
            out["packed"] = body
        return out


def _linear(m: Affine) -> tuple[Any, Any]:
    import numpy as np
    return np.array(m[:9], dtype=np.float64).reshape(3, 3), np.array(m[9:12], dtype=np.float64)


def _linear_groups(ms: list[Affine]) -> list[tuple[Any, list[Any]]]:
    """Placements grouped by their 3x3 part, so a mesh's full vertex set is transformed once per distinct turn/scale, not
    once per copy (12 copies side by side are ONE matrix product, and twelve translations)."""
    out: dict[tuple[float, ...], tuple[Any, list[Any]]] = {}
    for m in ms:
        k = tuple(round(x, 9) for x in m[:9])
        if k not in out:
            out[k] = (_linear(m)[0], [])
        out[k][1].append(_linear(m)[1])
    return list(out.values())


def _leaf_arrays(leaf: _Leaf) -> tuple[Any, Any, Any]:
    """The leaf as numpy: vertices (n, 3) float64, valid triangles (m, 3) int64, and each triangle's palette index."""
    import numpy as np
    o = leaf.obj
    # Views of the parse's own arrays: no copy of a 3.76-million-triangle mesh is made here.
    V = np.frombuffer(o.verts, dtype=np.float64).reshape(-1, 3) if o.verts is not None and len(o.verts) else np.zeros((0, 3))
    T = np.frombuffer(o.tris, dtype=np.dtype(f"i{o.tris.itemsize}")).reshape(-1, 3) if len(o.tris) else np.zeros((0, 3), np.int32)
    A = np.frombuffer(o.attr, dtype=np.dtype(f"u{o.attr.itemsize}")) if len(o.attr) else np.zeros(0, np.uint32)
    lut = np.zeros(max(leaf.lut, default=0) + 1, dtype=np.int32)
    for a, ci in leaf.lut.items():
        lut[a] = ci
    C = lut[A]
    ok = ((T >= 0) & (T < len(V))).all(axis=1)
    if not ok.all():
        T, C = T[ok], C[ok]
    return V, T, C


def _compact(V: Any, T: Any, C: Any) -> tuple[Any, Any, Any]:
    """Only the vertices the triangles use (a part kept whole still drops its unused vertices before it is placed)."""
    import numpy as np
    if not len(T):
        return V[:0], T, C
    keep, inv = np.unique(T.ravel(), return_inverse=True)
    return V[keep], inv.reshape(-1, 3).astype(np.int32), C


# QUADRIC EDGE COLLAPSE, with vertex clustering behind it.
#
# Clustering moves every vertex to the mean of its cell, which folds thin walls into each other: the dents and holes of the
# old preview. Measured on a 4.49-million-triangle mesh, asked for 690,000: clustering left 15,564 folded
# and 19,527 open edges; quadric (``fast-simplification``, MIT) left 582 and 0, against 657 and 0 in the original, in the
# same two seconds. On painted models it also puts fewer points in the wrong colour (one at a tenth of its triangles: 6% against 17%).
# MEMORY: the library holds about 750 bytes a triangle while it works (2.8 GB measured for 4.49 million), and a Mac may
# end a Python process past 2 GB. So a mesh over QUADRIC_CHUNK_TRIANGLES is collapsed in slabs, each with its borders held
# exactly where they are (``preserve_border``), welded back, and collapsed once more across the joins. Clustering FIRST and
# then quadric was tried and measured: it keeps clustering's damage (33,742 folded, 50,978 open edges).
QUADRIC_CHUNK_TRIANGLES = 750_000
_warned_no_quadric = False


def _simplify(V: Any, T: Any, C: Any, target: int) -> tuple[Any, Any, Any]:
    """One indexed mesh cut to about ``target`` triangles, colour kept per triangle. Quadric; clustering if the library is
    not there, fails, or cannot get near the target (said in the log: the preview is then the rougher one)."""
    global _warned_no_quadric
    try:
        import fast_simplification
    except Exception as e:                                                   # noqa: BLE001 - a broken wheel raises anything
        if not _warned_no_quadric:
            _warned_no_quadric = True
            log.warning("fast-simplification is not available (%s); previews use the rougher clustering", e)
        return _cluster_np(V, T, C, target)
    try:
        out = _quadric(fast_simplification, V, T, C, target)
    except Exception:                                                        # noqa: BLE001
        log.warning("quadric simplification of %d triangles failed; clustering instead", len(T), exc_info=True)
        return _cluster_np(V, T, C, target)
    # A few hundred over on a small part (lettering, many loose pieces) costs nothing; clustering it would cost its shape.
    if len(out[1]) > max(target * 1.5, SMALL_PART_TRIANGLES) or not len(out[1]):
        log.warning("quadric simplification left %d triangles of %d asked for; clustering instead", len(out[1]), target)
        return _cluster_np(V, T, C, target)
    return out


def _quadric(fs: Any, V: Any, T: Any, C: Any, target: int) -> tuple[Any, Any, Any]:
    """The library carries no colour. With more than one colour, its record of which vertex went into which is replayed:
    a triangle that survives keeps the colour of the original face it IS (100% matched on the models measured)."""
    import numpy as np
    V, T, C = _compact(V, T, C)
    centre = (V.min(axis=0) + V.max(axis=0)) / 2                             # float32 keeps its precision near zero
    Vf = (V - centre).astype(np.float32)
    Ti = T.astype(np.int32)
    if len(Ti) > QUADRIC_CHUNK_TRIANGLES:
        Vf, Ti, C = _collapse_in_slabs(fs, Vf, Ti, C, target)
    P, F, out = _collapse(fs, Vf, Ti, C, target)
    return _compact(np.asarray(P, dtype=np.float64) + centre, np.asarray(F, dtype=np.int32), out)


def _collapse(fs: Any, V: Any, T: Any, C: Any, target: int, hold_border: bool = False) -> tuple[Any, Any, Any]:
    """One call of the library: the new vertices, triangles, and each triangle's colour."""
    import numpy as np
    if len(T) <= target:
        return V, T, C
    if bool((C == C[0]).all()):
        P, F = fs.simplify(V, T, target_count=target, agg=5, preserve_border=hold_border)
        return P, F, np.full(len(F), C[0], dtype=C.dtype)
    _p, _f, collapses = fs.simplify(V, T, target_count=target, agg=5, return_collapses=True, preserve_border=hold_border)
    P, F, went = fs.replay_simplification(V, T, collapses)
    return P, F, _colours_after(went[T], C, F, len(P))


def _collapse_in_slabs(fs: Any, V: Any, T: Any, C: Any, target: int) -> tuple[Any, Any, Any]:
    """A mesh too big for one call, part of the way to ``target``: cut across its longest side into slabs of equal
    triangle count, each collapsed with its border held, so neighbouring slabs still meet exactly and weld."""
    import numpy as np
    n = len(T)
    # Where to stop, leaving the pass over the whole mesh something to take out so it can tidy the joins.
    halfway = max(int(target * 1.4), min(2 * target, QUADRIC_CHUNK_TRIANGLES))
    axis = int(np.argmax(V.max(axis=0) - V.min(axis=0)))
    along = V[:, axis]
    order = np.argsort(along[T[:, 0]] + along[T[:, 1]] + along[T[:, 2]], kind="stable")
    points, tris, colours, base = [], [], [], 0
    for idx in np.array_split(order, -(-n // QUADRIC_CHUNK_TRIANGLES)):
        idx = np.sort(idx)                                                  # the file's own order, which packs far smaller
        used, inv = np.unique(T[idx].ravel(), return_inverse=True)
        P, F, col = _collapse(fs, V[used], inv.reshape(-1, 3).astype(np.int32), C[idx],
                              max(1, len(idx) * halfway // n), hold_border=True)
        points.append(np.asarray(P, dtype=np.float32))
        tris.append(np.asarray(F, dtype=np.int32) + base)
        colours.append(col)
        base += len(P)
    P = np.ascontiguousarray(np.concatenate(points)) + 0.0                  # -0.0 and 0.0 are one point
    uniq, inv = np.unique(P.view("V12").ravel(), return_inverse=True)
    F = inv.reshape(-1).astype(np.int32)[np.concatenate(tris)]
    return uniq.view(np.float32).reshape(-1, 3), np.ascontiguousarray(F), np.concatenate(colours)


def _colours_after(mapped: Any, C: Any, F: Any, n: int) -> Any:
    """The colour of each surviving triangle ``F``: that of the original triangle (``mapped`` = its corners' new numbers)
    with the same three corners, else that of a triangle at its first corner."""
    import numpy as np
    alive = (mapped[:, 0] != mapped[:, 1]) & (mapped[:, 1] != mapped[:, 2]) & (mapped[:, 0] != mapped[:, 2])

    def keys(t: Any) -> Any:
        s = np.sort(t, axis=1).astype(np.int64)
        return np.ascontiguousarray(s).view([("a", "<i8"), ("b", "<i8"), ("c", "<i8")]).ravel()

    at_vertex = np.zeros(n, dtype=C.dtype)
    at_vertex[mapped.ravel()] = np.repeat(C, 3)
    out = at_vertex[F[:, 0]]
    old = keys(mapped[alive])
    if len(old):
        order = np.argsort(old, kind="stable")
        old, colours = old[order], C[alive][order]
        new = keys(F)
        at = np.clip(np.searchsorted(old, new), 0, len(old) - 1)
        out = np.where(old[at] == new, colours[at], out)
    return out


def _cluster_np(V: Any, T: Any, C: Any, target: int) -> tuple[Any, Any, Any]:
    """``_decimate`` + ``_cluster`` for ONE indexed mesh, vectorised: each vertex is computed once (not once per triangle
    corner), the cell size is found by binary search on a fixed-seed sample of triangles, then every vertex snaps to its
    cell's mean; triangles that collapse, or repeat with the same colour, go. Colour rides on the triangle."""
    import numpy as np
    n = len(T)
    used = np.zeros(len(V), dtype=bool)
    used[T.ravel()] = True
    every = bool(used.all())
    org = np.array([(V[:, k] if every else V[used, k]).min() for k in range(3)])
    top = np.array([(V[:, k] if every else V[used, k]).max() for k in range(3)])
    del used
    diag = float(max((top - org).max(), 1e-6))
    idx = np.random.default_rng(7).choice(n, size=min(n, 20000), replace=False)
    S = V[T[idx]] - org                                                # (s, 3 corners, 3)

    def alive(cell: float) -> float:
        K = np.floor(S / cell).astype(np.int64)
        a, b, c = K[:, 0], K[:, 1], K[:, 2]
        ok = (a != b).any(axis=1) & (b != c).any(axis=1) & (a != c).any(axis=1)
        return float(ok.sum()) * n / len(idx)

    low, high = diag / 20000, diag / 2
    for _ in range(24):
        mid = (low * high) ** 0.5
        if alive(mid) > target:
            low = mid
        else:
            high = mid
    # The cell key, one axis at a time (an unused vertex outside the box only makes a cell nobody references).
    key = np.zeros(len(V), dtype=np.int64)
    for k in range(3):
        ax = np.floor((V[:, k] - org[k]) / high).astype(np.int64)
        ax -= ax.min()
        key *= int(ax.max()) + 1
        key += ax
        del ax
    cells, inv = np.unique(key, return_inverse=True)
    del key
    inv = inv.astype(np.int32)
    cnt = np.bincount(inv, minlength=len(cells)).astype(np.float64)
    cnt[cnt == 0] = 1.0
    mean = np.stack([np.bincount(inv, weights=V[:, k], minlength=len(cells)) for k in range(3)], axis=1) / cnt[:, None]
    TT = inv[T]
    del inv
    ok = (TT[:, 0] != TT[:, 1]) & (TT[:, 1] != TT[:, 2]) & (TT[:, 0] != TT[:, 2])
    TT, CC = TT[ok], C[ok]
    if len(TT):
        rows = np.column_stack([np.sort(TT, axis=1), CC])
        _u, first = np.unique(rows, axis=0, return_index=True)
        first.sort()
        TT, CC = TT[first], CC[first]
    return _compact(mean, TT, CC)


def _parse_fast(engine: "fast_mesh.Engine", path: str | Path, z: zipfile.ZipFile, infos: list[zipfile.ZipInfo], root: str,
                out: _Parsed, limit: int) -> None:
    """``_parse_model`` for every entry at once, the meshes read and kept by ``engine``."""
    try:
        said, rest = engine.read(path, z, infos, limit)
    except fast_mesh.TooMany:
        raise _too_detailed(limit) from None
    out.attrs = [(pid, _int(p1), paint) for pid, p1, paint in said["attrs"]]
    blocks = {str(k): b for k, b in enumerate(said["blocks"])}
    try:
        for info, xml in zip(infos, rest):
            _walk_model([xml], info.filename, out, info.filename == root, [0], limit, blocks, fast=True)
    except expat.ExpatError as e:
        raise fast_mesh.Unusable(f"its XML is not readable ({e})") from None


def read_scene(path: str | Path, limit: int | None = None, engine: "fast_mesh.Engine | None" = None) -> _Scene:
    """The 3MF as a scene: each printable mesh once with its colours resolved, and every place it is put (build-plate
    millimetres). ``limit`` is how many distinct triangles may be read (``MAX_TRIANGLES`` unless the caller only draws, and
    so passes ``MAX_SCENE_TRIANGLES``). Opens the file for reading only. With ``engine`` the meshes are read and held by it (a
    ``_FastScene``; ``fast_mesh.Unusable`` when it cannot)."""
    try:
        z = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile):
        raise PreviewError("This file is not a 3MF the hub can open.", "A 3MF is a zip file; this one is damaged.") from None
    with z:
        infos = [i for i in z.infolist() if i.filename.lower().endswith(".model")]
        if sum(i.file_size for i in infos) > MAX_MODEL_BYTES:
            raise PreviewError("This model is too large for the hub to read.",
                               f"Its model data is over {MAX_MODEL_BYTES // 2**20} MB. The file itself is fine to print.")
        root = _root_model(z)
        parsed = _Parsed()
        budget = [0]
        if engine is not None:
            _parse_fast(engine, path, z, infos, root, parsed, MAX_TRIANGLES if limit is None else limit)
        else:
            for info in infos:
                _parse_model(z, info, parsed, info.filename == root, budget, limit)
        palette, bambu = _bambu_settings(z)
        plates = read_plates(z)

    if not parsed.items:
        raise PreviewError("This 3MF has nothing on its build plate.")
    scale = parsed.unit
    unit: Affine = (scale, 0, 0, 0, scale, 0, 0, 0, scale, 0, 0, 0)
    scene = _Scene([]) if engine is None else _FastScene([], engine)
    scene.plates = plates
    pal_idx: dict[str | None, int] = {}

    def colour_index(col: str | None) -> int:
        i = pal_idx.get(col)
        if i is None:
            i = pal_idx[col] = len(scene.palette)
            scene.palette.append(col)
        return i

    paint_cache: dict[str, int | None] = {}

    def group_colour(file: str, pid: str | None, idx: int | None) -> str | None:
        if pid is None or idx is None:
            return None
        g = parsed.groups.get((file, pid)) or parsed.groups.get((root, pid))
        return g[idx] if g is not None and 0 <= idx < len(g) else None

    def leaf_for(file: str, oid: str, o: _Obj, top: str, part: str | None,
                 inherit: tuple[str | None, int | None]) -> tuple[Any, ...] | None:
        key = (file, oid, top, part, inherit)
        if key in scene.leaves:
            return key
        cfg = bambu.get(top, {})
        pinfo = cfg.get("parts", {}).get(part or "", {})
        if part is not None and pinfo and not pinfo["geometry"]:
            return None
        ext = pinfo.get("extruder") if pinfo.get("extruder") is not None else cfg.get("extruder")
        fallback = _extruder_colour(ext, palette) if bambu else None
        opid, opindex = (o.pid, o.pindex) if o.pid is not None else inherit
        obj_colour = group_colour(file, opid, opindex if opindex is not None else 0) if opid is not None else None

        def resolve(attr: int) -> int:
            tpid, p1, paint = parsed.attrs[attr]
            col: str | None = None
            if paint:
                st = paint_cache[paint] if paint in paint_cache else paint_cache.setdefault(paint, paint_state(paint))
                if st:
                    col = palette[st - 1] if st <= len(palette) else None
            if col is None and (tpid is not None or p1 is not None):
                col = group_colour(file, tpid if tpid is not None else opid, p1 if p1 is not None else opindex)
            if col is None:
                col = obj_colour
            if col is None:
                col = fallback
            return colour_index(col)

        lut: dict[int, int] = {}
        for attr in (set(o.attr) if o.used is None else o.used):
            lut[attr] = resolve(attr)
        scene.leaves[key] = _Leaf(o, lut)
        return key

    def emit(file: str, oid: str, m: Affine, depth: int, top: str, part: str | None,
             inherit: tuple[str | None, int | None], item: int) -> None:
        o = parsed.objs.get((file, oid))
        if o is None or depth > 8:
            return
        if o.verts is not None:
            if o.type != "model":
                return                                    # a modifier or support shape: not part of the print
            key = leaf_for(file, oid, o, top, part, inherit)
            if key is not None:
                scene.visits.append((key, _then(m, unit), item))
            return
        for cf, cid, cm in o.comps:
            emit(cf, cid, _then(cm, m), depth + 1, top, cid if depth == 0 else part,
                 (o.pid, o.pindex) if o.pid is not None else inherit, item)

    for n, (fname, oid, m) in enumerate(parsed.items):
        scene.items.append(oid)
        emit(fname, oid, m, 0, oid, None, (None, None), n)
    return scene


def read_triangles(path: str | Path) -> _Soup:
    """Every printable triangle in build-plate millimetres with its resolved colour (or None), as a ``_Soup`` (which
    indexes and iterates as ``(a, b, c, colour)`` tuples). Refused past ``MAX_TRIANGLES`` placed triangles; a preview or
    a drawing uses ``read_for_preview`` instead, which never places more than it needs. Opens the file for reading only."""
    return read_scene(path).expand()


def scene_soup(scene: _Scene, target: int) -> tuple[_Soup, int, tuple[list[float], list[float]] | None]:
    """(triangles, how many the file really places, bounds or None) for a preview of about ``target`` triangles.

    Past ``target`` each distinct mesh is simplified BEFORE it is placed (``_Scene.preview_soup``), so a file is never
    refused for how often it places a mesh and never holds every placement in full. At or under it, the whole model."""
    if scene.total() > target:
        soup, total, bounds = scene.preview_soup(target)
        return soup, total, bounds
    soup = scene.expand()
    return soup, len(soup), None


def read_for_preview(path: str | Path, target: int) -> _Soup:
    """Triangles to DRAW (``model_preview``): every one when the placed model is within ``target``, else about ``target``,
    simplified per distinct mesh (small parts kept)."""
    return scene_soup(read_scene(path, MAX_SCENE_TRIANGLES), target)[0]


def copies_of_one(path: str | Path, max_root_bytes: int = 4 * 1024 * 1024) -> int:
    """How many build items place the SAME object when every item does (12 for a plate of 12 slippers), else 0. Streams
    the WHOLE root model (collecting only ``<item>`` object ids), which is a few KB for a slicer project whose meshes live in
    ``3D/Objects/``; a root model over ``max_root_bytes`` (meshes inline) answers 0 without being read, so the cost is
    bounded at that many bytes of XML."""
    try:
        with zipfile.ZipFile(path) as z:
            root = _root_model(z)
            info = z.getinfo(root)
            if info.file_size > max_root_bytes:
                return 0
            ids: list[str] = []

            def start(name: str, a: dict[str, str]) -> None:
                if _local(name) == "item":
                    ids.append(a.get("objectid") or "")

            parser = expat.ParserCreate(namespace_separator="}")
            parser.StartElementHandler = start
            with z.open(info) as f:
                parser.ParseFile(f)
    except (OSError, zipfile.BadZipFile, KeyError, expat.ExpatError, PreviewError, EOFError):
        return 0
    return len(ids) if len(ids) >= 2 and len(set(ids)) == 1 else 0


def build_preview(path: str | Path, target: int | None = None) -> dict[str, Any]:
    """The reply for ``POST /v1/preview/3mf``. See the module docstring for the rules; the wire shape is in
    docs/HUB-API-CONTRACT.md ("Model preview")."""
    return _preview_of_scene(read_scene(path, MAX_SCENE_TRIANGLES), PREVIEW_TARGET_TRIANGLES if target is None else target)


def _preview_of_scene(scene: "_Scene", target: int, plate: int | None = None) -> dict[str, Any]:
    """The preview of the whole file, or of ONE of its slicer plates (``plate``, numbered as the file numbers them).

    A file of two or more plates also says what they are (``plates``: each one's number, name, how many objects and its own
    size), and which one this reply draws (``plate``, null for the whole file), so the phone can show plates as plates."""
    plates = scene.plate_list()
    if plate is not None:
        if not any(p["plate"] == plate for p in plates):
            have = ", ".join(str(p["plate"]) for p in plates)
            raise PreviewError(f"This file has no plate {plate}.",
                               f"Its plates are {have}." if have else "It has only one plate: leave the plate out.")
        whole_looks = {scene.palette[i] for key, _m, _i in scene.visits for i in scene.leaves[key].lut.values()}
        out = scene.reply(target, scene.plate_visits(plate), coloured_file=len(whole_looks) >= 2)
    else:
        out = scene.reply(target)
    if plates:
        out["plates"] = plates
        out["plate"] = plate
    return out


def plate_number(asked: Any) -> int | None:
    """A caller's ``plate``: a whole number from 1, or None (the whole file). Raises ``PreviewError`` for anything else."""
    if asked is None:
        return None
    if isinstance(asked, bool) or not isinstance(asked, int) or asked < 1:
        raise PreviewError("plate must be a plate number: 1, 2, ...", "Leave it out to see the whole file.")
    return asked


PREVIEW_TARGET_TRIANGLES = 150_000        # what a phone draws and downloads instantly; MEASURED, see _decimate
# THE RELAY'S 1 MiB FRAME. At the target above a reply is ~3 MB, which seals past the relay's frame cap, so away from home
# relay_client would answer 413. The phone's relay client therefore asks for ``RELAY_TARGET_TRIANGLES`` instead (the
# ``max_triangles`` field of /v1/preview/model), MEASURED against Macaroon_fidget-U1.3mf in tests/test_preview_heavy.py.
RELAY_TARGET_TRIANGLES = 30_000
MIN_TARGET_TRIANGLES = 5_000
# FULL DETAIL (the viewer looked poor next to Bambu Handy; 19,161 of 976,722 triangles were drawn). A caller
# that asks for this much or more (the apps ask for 3,000,000, which is clamped to it) gets the model as it is up to this many,
# and is simplified only past it. The default for a caller that does not ask stays ``PREVIEW_TARGET_TRIANGLES``.
# CHOSEN BY LOOKING: a file of 25.9 million placed triangles, rendered at 0.8, 1.2, 1.6 and 2.8 million
# with quadric simplification looked the same, and size is what differs: at 1 M that file is about 5 MB to the phone, at
# 2.8 M about 14 MB (29 relay chunks). A model of under a million triangles (the 976,722-triangle one above) is still sent whole.
FULL_DETAIL_TRIANGLES = 1_000_000
# One chunk of a full-detail reply over the relay: raw (deflated) bytes per frame. base64 makes it 4/3 of this, plus a few
# dozen bytes of wrapper, which stays under ``RELAY_REPLY_BYTES`` (500,000 x 4/3 = 666,668).
RELAY_CHUNK_BYTES = 500_000
# The relay frame is 1 MiB less relay_client's 8 KiB margin, measured on the SEALED envelope, which is base64 of the
# ciphertext: about 4/3 of the reply plus a few hundred bytes of wrapping. 700,000 x 4/3 = 933,334, under 1,040,384.
RELAY_REPLY_BYTES = 700_000


def clamp_target(asked: Any) -> int:
    """A caller's ``max_triangles``: an int between MIN_TARGET_TRIANGLES and FULL_DETAIL_TRIANGLES. Anything else
    (missing, not a number, a bool) is the full target, so a malformed field can only ever cost size, never a refusal."""
    if isinstance(asked, bool) or not isinstance(asked, int):
        return PREVIEW_TARGET_TRIANGLES
    return max(MIN_TARGET_TRIANGLES, min(FULL_DETAIL_TRIANGLES, asked))


def _cluster(tris: Any, cell: float, lo: tuple[float, float, float]) -> _Soup:
    """Vertex clustering: every vertex is snapped to the cell of side ``cell`` it falls in, all the vertices of a cell
    become ONE vertex at their mean, and triangles that collapse (two corners in one cell) or repeat are dropped.
    Colour rides on the triangle, so every colour keeps its own geometry."""
    soup = _Soup.of(tris)
    inv = 1.0 / cell
    ox, oy, oz = lo
    sums: dict[tuple[int, int, int], list[float]] = {}
    keyed: list[Any] = []
    for _, block, cols in soup.blocks():
        for j in range(len(cols)):
            x = block[9 * j: 9 * j + 9]
            ks = []
            for q in (0, 3, 6):
                vx, vy, vz = x[q], x[q + 1], x[q + 2]
                k = (int((vx - ox) * inv), int((vy - oy) * inv), int((vz - oz) * inv))
                acc = sums.get(k)
                if acc is None:
                    sums[k] = [vx, vy, vz, 1.0]
                else:
                    acc[0] += vx; acc[1] += vy; acc[2] += vz; acc[3] += 1.0
                ks.append(k)
            if ks[0] != ks[1] and ks[1] != ks[2] and ks[0] != ks[2]:
                keyed.append((ks[0], ks[1], ks[2], cols[j]))
    mean = {k: (a[0] / a[3], a[1] / a[3], a[2] / a[3]) for k, a in sums.items()}
    del sums
    seen: set[Any] = set()
    out = _Soup()
    for k0, k1, k2, ci in keyed:
        ident = (frozenset((k0, k1, k2)), ci)
        if ident in seen:
            continue
        seen.add(ident)
        out.add(mean[k0], mean[k1], mean[k2], soup.palette[ci])
    return out


def _bounds(tris: Any) -> tuple[list[float], list[float]]:
    return _Soup.of(tris).bounds()


def _decimate(tris: Any, lo: list[float], hi: list[float], target: int = PREVIEW_TARGET_TRIANGLES) -> Any:
    """A model with more than ``target`` triangles, simplified to about that many for the phone.

    MEASURED on the user's own ``Robin+Coloured+17cm.3mf``: 999,850 triangles was a 23.5 MB reply and 4.5 s of parsing, which
    is not "instant on a phone". The cell size is found by binary search on a SAMPLE of triangles (each triangle survives or
    collapses independently of the rest, so a sample counts survivors without bias), then one full pass does the work. A
    preview, not the model: thin detail below the cell size goes, and the reply says how many triangles the file really has
    (``decimated_from``) so the phone can say so.

    Quadric (``_simplify``) first; the pure-Python clustering below is the fallback when that raises."""
    n = len(tris)
    if n <= target:
        return tris
    soup = _Soup.of(tris)
    try:
        return _decimate_np(soup, target)
    except ImportError:
        pass
    org = (lo[0], lo[1], lo[2])
    diag = max(hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2], 1e-6)
    # A fixed-seed RANDOM sample: files are written in patterned order, and a regular stride can land on one kind of
    # triangle only (a slab built from two-triangle squares did exactly that and undershot the target by half).
    sample = [soup.xyz[9 * i: 9 * i + 9].tolist() for i in random.Random(7).sample(range(n), min(n, 20000))]
    scale = n / len(sample)

    def survivors(cell: float) -> float:
        inv = 1.0 / cell
        alive = 0
        for x in sample:
            ka = (int((x[0] - org[0]) * inv), int((x[1] - org[1]) * inv), int((x[2] - org[2]) * inv))
            kb = (int((x[3] - org[0]) * inv), int((x[4] - org[1]) * inv), int((x[5] - org[2]) * inv))
            kc = (int((x[6] - org[0]) * inv), int((x[7] - org[1]) * inv), int((x[8] - org[2]) * inv))
            if ka != kb and kb != kc and ka != kc:
                alive += 1
        return alive * scale

    low, high = diag / 4000, diag / 2          # a cell this small keeps everything, this large keeps ~nothing
    for _ in range(18):
        mid = (low * high) ** 0.5
        if survivors(mid) > target:
            low = mid
        else:
            high = mid
    return _cluster(soup, high, org)


def _decimate_np(soup: _Soup, target: int) -> _Soup:
    """A triangle soup (an STL) welded into a mesh, cut to about ``target``, and laid out flat again."""
    import numpy as np
    # Welded and simplified in float32 (an STL stores nothing finer): in float64 a 4-million-triangle weld alone cost 1 GB.
    pts = np.array(np.frombuffer(soup.xyz, dtype=np.float64), dtype=np.float32).reshape(-1, 3)
    pts += 0.0                                                              # -0.0 and 0.0 are one point
    uniq, inv = np.unique(pts.view("V12").ravel(), return_inverse=True)
    del pts
    V = uniq.view(np.float32).reshape(-1, 3)
    T = inv.reshape(-1, 3).astype(np.int32)
    del inv
    C = np.frombuffer(soup.col, dtype=np.dtype(f"u{soup.col.itemsize}")).astype(np.int32)
    V, T, C = _simplify(V, T, C, target)
    out = _Soup()
    out.palette = list(soup.palette)
    out._pidx = dict(soup._pidx)
    out.xyz.frombytes(np.ascontiguousarray(V[T].reshape(-1), dtype=np.float64).tobytes())
    out.col.frombytes(np.ascontiguousarray(C, dtype=np.uint32).tobytes())
    return out


def _indexed_parts(soup: _Soup, coloured: bool) -> list[tuple[str | None, array, array]]:
    """One (colour, float32 vertices, uint32 indices) per colour, in the order the colours first appear, each vertex once
    and in the order it first appears."""
    import numpy as np
    if not len(soup):
        return []
    xyz = np.frombuffer(soup.xyz, dtype=np.float64).reshape(-1, 3, 3)
    col = np.frombuffer(soup.col, dtype=np.dtype(f"u{soup.col.itemsize}"))
    looks: dict[str | None, list[int]] = {}
    used, first = np.unique(col, return_index=True)
    for ci in used[np.argsort(first)]:
        looks.setdefault(soup.palette[int(ci)] if coloured else None, []).append(int(ci))
    out = []
    for colour, indices in looks.items():
        pts = xyz[np.isin(col, indices)].reshape(-1, 3) + 0.0
        _u, at, inv = np.unique(np.ascontiguousarray(pts).view("V24").ravel(), return_index=True, return_inverse=True)
        order = np.argsort(at)
        rank = np.empty(len(order), dtype=np.uint32)
        rank[order] = np.arange(len(order), dtype=np.uint32)
        verts, idx = array("f"), array("I")
        verts.frombytes(pts[at[order]].astype(np.float32).tobytes())
        idx.frombytes(rank[inv.ravel()].astype(np.uint32).tobytes())
        out.append((colour, verts, idx))
    return out


def _preview_from(tris: Any, target: int | None = None, *, original: int | None = None,
                  bounds: tuple[list[float], list[float]] | None = None, coloured_file: bool = False) -> dict[str, Any]:
    """The wire reply for ``tris``. Given ``original`` and ``bounds``, the triangles were ALREADY simplified per distinct
    mesh (``_Scene.preview_soup``): they are sent as they are, with the file's real count and full-model bounds, because a
    second, whole-model pass would erase exactly the small parts the first one kept."""
    soup = _Soup.of(tris)
    if original is None or bounds is None:
        original = len(soup)
        lo, hi = soup.bounds()     # of the WHOLE model: the plate-fit verdict must not depend on what decimation dropped
        soup = _Soup.of(_decimate(soup, lo, hi, PREVIEW_TARGET_TRIANGLES if target is None else target))
    else:
        lo, hi = bounds
    used = sorted(set(soup.col))
    looks = {soup.palette[i] for i in used}
    # ``coloured_file``: ONE PLATE of a file that is coloured keeps its colours even when that plate is all one colour (plate 5 of
    # the nutcracker is all gold; drawn plain it came out white).
    coloured = len(looks) >= 2 or (coloured_file and any(c is not None for c in looks))
    parts = []
    for col, verts, idx in _indexed_parts(soup, coloured):
        if struct.pack("=I", 1) != struct.pack("<I", 1):       # the wire is little-endian whatever the host is
            verts.byteswap()
            idx.byteswap()
        parts.append({"colour": col, "vertex_count": len(verts) // 3, "triangle_count": len(idx) // 3,
                      "vertices": base64.b64encode(verts.tobytes()).decode("ascii"),
                      "indices": base64.b64encode(idx.tobytes()).decode("ascii")})
    return _reply_of(coloured, len(soup), original, lo, hi, parts)


def _reply_of(coloured: bool, count: int, original: int, lo: list[float], hi: list[float],
              parts: list[dict[str, Any]]) -> dict[str, Any]:
    out = {"version": 1, "unit": "mm", "coloured": coloured,
           "colours": sorted({p["colour"] for p in parts if p["colour"]}),
           "triangle_count": count, "bounds": {"min": lo, "max": hi}, "parts": parts}
    if count < original:
        out["decimated_from"] = original
    return out


# ---- STL / any model by path ------------------------------------------------------------------------------------
def read_stl_triangles(path: str | Path) -> _Soup:
    """Every triangle of a binary or ASCII STL, millimetres (STL carries no unit; slicers treat it as mm), colour
    None. Raises PreviewError, never a bare struct/Unicode error, for a file that is not an STL."""
    try:
        data = Path(path).read_bytes()
    except OSError:
        raise PreviewError("The hub could not read this file.", "Check the file is still where it was.") from None
    soup = _Soup()
    soup.colour_index(None)
    # Binary STL is 80 header bytes, a uint32 count, then 50 bytes per triangle. Some ASCII files also START with
    # "solid", so the size is what decides, not the header text.
    if len(data) >= 84:
        (n,) = struct.unpack_from("<I", data, 80)
        if len(data) == 84 + 50 * n:
            if n == 0:
                raise PreviewError("This STL has no triangles in it.")
            if n > MAX_TRIANGLES:
                raise _too_detailed()
            ext = soup.xyz.extend
            for f in struct.iter_unpack("<12fH", memoryview(data)[84:]):
                ext(f[3:12])
            soup.col.extend(array("I", bytes(4 * n)))
            return soup
    text = data.decode("utf-8", "ignore")
    if not text.lstrip().lower().startswith("solid"):
        raise PreviewError("This file is not an STL the hub can read.", "It is neither a binary nor a text STL.")
    verts = [tuple(float(x) for x in m) for m in re.findall(
        r"vertex\s+(\S+)\s+(\S+)\s+(\S+)", text)] if "vertex" in text else []
    if not verts or len(verts) % 3:
        raise PreviewError("This STL has no usable triangles in it.")
    if len(verts) // 3 > MAX_TRIANGLES:
        raise _too_detailed()
    for i in range(0, len(verts), 3):
        soup.add(verts[i], verts[i + 1], verts[i + 2], None)
    return soup


# ---- the cache: in memory, and on disk for a model heavy enough to be worth it -----------------------------------------
_CACHE: dict[tuple[Any, ...], dict[str, Any]] = {}
_FULL_CACHE: dict[tuple[Any, ...], dict[str, Any]] = {}
_CACHE_MAX = 6
_FULL_CACHE_MAX = 2      # a full-detail reply is ~24 MB; two are kept, not six
# A simplified preview is what costs seconds (15 s for Macaroon on the Mac mini before this change), so it is kept on disk
# per FILE VERSION (resolved path + mtime + size + target + this format's version) and survives a hub restart. Only
# simplified replies are written: a small model is quicker to re-read than to look up. Oldest files go first past the cap.
# 2: a plate of copies is simplified per distinct mesh with its small parts kept, so a plate cached the old
# (whole-model) way is built again instead of being served without its hanging loops.
# 3: quadric simplification, so every clustered (dented) preview is built again; and a preview past
# ``PREVIEW_TARGET_TRIANGLES`` is kept as the deflated packed container the phone downloads (``<key>.ppm``, about a fifth
# of the JSON), so the first chunk of a prepared model is a file read.
DISK_CACHE_VERSION = 3
DISK_CACHE_MAX_BYTES = 300 * 1024 * 1024


_ENTRY_PREFIX = f"v{DISK_CACHE_VERSION}-"     # in the file name, so an entry of an older version is known without opening it


def _disk_cache_dir() -> Path:
    from .paths import data_dir
    return data_dir() / "preview-cache"


def preview_key(path: str | Path, target: Any = None, plate: int | None = None) -> tuple[Any, ...] | None:
    """THE ONE KEY a preview is kept under: this version of this file, at this detail, this plate. Everything that looks
    one up or writes one uses it (the head start once built its own, four items long against five, so it never found
    anything and worked every file out again on every run). None when the file cannot be looked at."""
    try:
        st = Path(path).stat()
        return (str(Path(path).resolve()), st.st_mtime_ns, st.st_size, clamp_target(target), plate)
    except OSError:
        return None


def _disk_key(key: tuple[Any, ...]) -> str:
    return hashlib.sha256(json.dumps([DISK_CACHE_VERSION, *key]).encode()).hexdigest()[:32]


def _disk_file(key: tuple[Any, ...]) -> Path:
    packed = key[3] > PREVIEW_TARGET_TRIANGLES
    return _disk_cache_dir() / f"{_ENTRY_PREFIX}{_disk_key(key)}.{'ppm' if packed else 'json'}"


def has_preview(path: str | Path, target: Any = None, plate: int | None = None) -> bool:
    key = preview_key(path, target, plate)
    return key is not None and _disk_file(key).exists()


def _disk_bytes(key: tuple[Any, ...]) -> bytes | None:
    f = _disk_file(key)
    try:
        raw = f.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as e:
        log.warning("preview cache entry %s unreadable (%s); rebuilding it", f.name, e)
        return None
    try:
        os.utime(f)                     # most recently used: the last to be evicted
    except OSError:
        pass
    return raw


def _disk_get(key: tuple[Any, ...]) -> dict[str, Any] | None:
    raw = _disk_bytes(key)
    if raw is None:
        return None
    try:
        out = unpack_reply(zlib.decompress(raw, -15)) if _disk_file(key).suffix == ".ppm" else json.loads(raw)
    except (ValueError, KeyError, TypeError, struct.error, zlib.error) as e:
        log.warning("preview cache entry %s unreadable (%s); rebuilding it", _disk_file(key).name, e)
        return None
    return out if isinstance(out, dict) and out.get("parts") else None


def _deflate(data: bytes) -> bytes:
    c = zlib.compressobj(6, zlib.DEFLATED, -15)
    return c.compress(data) + c.flush()


def _entries() -> list[tuple[float, int, Path]]:
    """(mtime, size, path) of everything kept, newest first. An entry of an older cache version can never be read again, so it
    counts as the oldest there is: the first to be dropped, and never a reason not to prepare a file."""
    out = []
    d = _disk_cache_dir()
    for pattern in ("*.json", "*.ppm"):
        for p in d.glob(pattern):
            try:
                st = p.stat()
            except OSError:
                continue
            out.append((st.st_mtime if p.name.startswith(_ENTRY_PREFIX) else 0.0, st.st_size, p))
    out.sort(key=lambda e: e[0], reverse=True)
    return out


def worth_preparing(path: str | Path) -> bool:
    """Whether a head start on this file would be KEPT: the cache has room, or the file is newer than the oldest entry.
    Without this a folder bigger than the cache is worked out again after every restart, each file pushing out another."""
    try:
        born = Path(path).stat().st_mtime
    except OSError:
        return False
    entries = [e for e in _entries() if e[2].name.startswith(_ENTRY_PREFIX)]
    return not entries or sum(e[1] for e in entries) < DISK_CACHE_MAX_BYTES * 0.85 or born > entries[-1][0]


def _disk_put(key: tuple[Any, ...], reply: dict[str, Any], born: float | None = None) -> None:
    """``born`` is given by the head start: the entry is then as old as its FILE, so what nobody has opened yet is
    dropped oldest file first and never pushes out something the customer has just looked at."""
    d = _disk_cache_dir()
    try:
        d.mkdir(parents=True, exist_ok=True)
        dest = _disk_file(key)
        body = _container(reply) if dest.suffix == ".ppm" else json.dumps(reply, separators=(",", ":")).encode()
        tmp = d / f".{dest.name}.{os.getpid()}.{threading.get_ident()}.part"
        tmp.write_bytes(body)
        if born is not None:
            born = min(born, time.time())
            os.utime(tmp, (born, born))
        hostos.replace(tmp, dest)
        total = 0
        for _mtime, size, p in _entries():
            total += size
            if total > DISK_CACHE_MAX_BYTES and (born is not None or p != dest):
                hostos.unlink(p, missing_ok=True)
    except OSError as e:
        # A full or read-only disk costs the next open its seconds again; it must never cost the customer the preview.
        log.warning("could not keep the model preview on disk (%s); it will be rebuilt next time", e)


def _worth_disk(reply: dict[str, Any], key: tuple[Any, ...]) -> bool:
    """A simplified preview, or any preview of a big file: both cost seconds to make again."""
    from .measured import CHILD_MIN_BYTES
    return "decimated_from" in reply or key[2] >= CHILD_MIN_BYTES


def opening_plate(reply: dict[str, Any]) -> int | None:
    """The plate the viewer opens a file of several on: the one whose contents take the most room, the first on a tie (the
    phone's ``ViewerPlates.biggest``). None for a file of one plate."""
    plates = reply.get("plates") or []
    if len(plates) < 2:
        return None
    return max(plates, key=lambda p: p["size_mm"][0] * p["size_mm"][1] * p["size_mm"][2])["plate"]


class _Source:
    """One model file, read at most once for however many previews are made of it. A 3MF is read and simplified by the fast
    reader (``fast_mesh``); without it, or on a file it cannot do, all of it is done here in Python, and the log says so."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.scene: _Scene | None = None
        self.engine: fast_mesh.Engine | None = None

    def close(self) -> None:
        if self.engine is not None:
            self.engine.close()
        self.scene = self.engine = None

    def preview(self, target: int, plate: int | None) -> dict[str, Any]:
        if self.path.suffix.lower() != ".3mf":
            return _build_preview_for(self.path, target, plate)
        try:
            if self.scene is None:
                binary = fast_mesh.find_binary()
                if binary is None:
                    raise fast_mesh.Unusable("it is not installed")
                self.engine = fast_mesh.Engine(binary)
                self.scene = read_scene(self.path, MAX_SCENE_TRIANGLES, self.engine)
            return _build_preview_for(self.path, target, plate, scene=self.scene)
        except fast_mesh.Unusable as e:
            log.warning("%s: the fast model reader could not be used (%s); doing it in Python, which is slower",
                        self.path.name, e)
            self.close()
            self.scene = read_scene(self.path, MAX_SCENE_TRIANGLES)
            return _build_preview_for(self.path, target, plate, scene=self.scene)


def prepare(path: str | Path, targets: list[int], plate: int | None = None, born: float | None = None,
            open_plate: bool = True) -> None:
    """Build and keep every preview of ``path`` asked for, from ONE read of the file. This is what the child process runs.
    For a file of several plates the plate the viewer opens on is built too, at full detail."""
    source = _Source(path)

    def one(target: int, which: int | None) -> dict[str, Any] | None:
        key = preview_key(path, target, which)
        if key is None:
            raise PreviewError("The hub could not read this file.", "Check the file is still where it was.")
        have = _disk_get(key)
        if have is not None:
            return have
        reply = source.preview(key[3], which)
        if _worth_disk(reply, key):
            _disk_put(key, reply, born)
        return reply

    try:
        for target in targets:
            reply = one(clamp_target(target), plate)
            if open_plate and plate is None and reply is not None and clamp_target(target) == FULL_DETAIL_TRIANGLES:
                first = opening_plate(reply)
                if first is not None:
                    one(FULL_DETAIL_TRIANGLES, first)
    finally:
        source.close()


_LOCKS: dict[tuple[Any, ...], threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def build_preview_for(path: str | Path, target: int | None = None, plate: int | None = None,
                      open_plate: bool = False) -> dict[str, Any]:
    """Cached on ``preview_key``: the second look at a big model is instant, an edited file is re-read, and a preview that
    cost something survives a hub restart. A big file is read and simplified in a CHILD process (``measured``), so the hub
    itself holds none of it and keeps answering.

    ``open_plate`` (the viewer, not yet knowing what the file holds): a file of several plates answers with the plate the
    viewer opens on, so one reply is drawn, once.

    ONE BUILD PER FILE AT A TIME: the print sheet's model picture and the viewer it opens ask for the same file within a
    second of each other, and two concurrent reads of a 2-million-triangle model would double the peak memory for no
    gain. The second caller waits for the first and takes its result from the cache."""
    target = clamp_target(target)
    plate = plate_number(plate)
    if open_plate and plate is None:
        whole = build_preview_for(path, target)
        first = opening_plate(whole)
        return whole if first is None else build_preview_for(path, target, first)
    key = preview_key(path, target, plate)
    if key is None:
        return _build_preview_for(path, target, plate)
    cache, cache_max = (_CACHE, _CACHE_MAX) if target <= PREVIEW_TARGET_TRIANGLES else (_FULL_CACHE, _FULL_CACHE_MAX)
    hit = cache.get(key)
    if hit is not None:
        return hit
    with _LOCKS_GUARD:
        lock = _LOCKS.setdefault(key[:3], threading.Lock())
    try:
        with lock:
            hit = cache.get(key)
            if hit is None:
                hit = _disk_get(key) or _whole_from_full(key)
                if hit is None:
                    hit = _make(path, key)
                while len(cache) >= cache_max:
                    cache.pop(next(iter(cache)))
                cache[key] = hit
            return hit
    finally:
        with _LOCKS_GUARD:
            if _LOCKS.get(key[:3]) is lock and not lock.locked():
                del _LOCKS[key[:3]]


def _whole_from_full(key: tuple[Any, ...]) -> dict[str, Any] | None:
    """A smaller preview asked for when the kept full one is the model ENTIRE and no bigger than that: serve it, rather
    than read the file again to make something no better."""
    if key[3] >= FULL_DETAIL_TRIANGLES:
        return None
    full = _disk_get((*key[:3], FULL_DETAIL_TRIANGLES, key[4]))
    if full is None or "decimated_from" in full or full.get("triangle_count", 0) > key[3]:
        return None
    return full


def _make(path: str | Path, key: tuple[Any, ...]) -> dict[str, Any]:
    from . import measured
    target, plate = key[3], key[4]
    started = time.monotonic()
    limit = None
    if key[2] >= measured.CHILD_MIN_BYTES:
        # The full one comes from the same read: the app that asked for the rough one asks for it next.
        targets = [target] if target == FULL_DETAIL_TRIANGLES else [target, FULL_DETAIL_TRIANGLES]
        if measured.previews_in_child(Path(path), targets, plate):
            hit = _disk_get(key)
            if hit is not None:
                return hit
        limit = MAX_TRIANGLES             # the child could not: what is tried here must not exhaust the hub
    try:
        reply = _build_preview_for(path, target, plate, limit=limit)
    except _TooDetailed:
        if limit is None:
            raise
        # Not too big for the preview process, only for the hub to stand in for it: say that, not a made-up ceiling.
        raise PreviewError("The hub could not finish the 3D preview of this large model just now.",
                           "Try again in a minute. The file itself is fine to print.") from None
    if _worth_disk(reply, key):
        _disk_put(key, reply)
        if "decimated_from" in reply:
            log.info("simplified %s for preview: %d of %d triangles in %.1f s", Path(path).name,
                     reply["triangle_count"], reply["decimated_from"], time.monotonic() - started)
    return reply


def _build_preview_for(path: str | Path, target: int = PREVIEW_TARGET_TRIANGLES, plate: int | None = None,
                       scene: "_Scene | None" = None, limit: int | None = None) -> dict[str, Any]:
    """The reply for ``POST /v1/preview/model``: a 3MF (in colour) or an STL (plain), chosen by extension. Anything
    else, G-code included, is refused in words: G-code is a list of moves and no longer holds a model.

    A caller that asked for LESS than the full target is the relay client, so its reply must also fit the relay frame:
    triangles are only a proxy for bytes (a model in many colours shares fewer vertices per triangle), so the reply is
    measured and simplified further until it fits ``RELAY_REPLY_BYTES`` or reaches ``MIN_TARGET_TRIANGLES``."""
    suffix = Path(path).suffix.lower()
    if suffix == ".3mf":
        if scene is None:
            scene = read_scene(path, MAX_SCENE_TRIANGLES if limit is None else limit)
        reply = _preview_of_scene(scene, target, plate)
        while target < PREVIEW_TARGET_TRIANGLES and target > MIN_TARGET_TRIANGLES \
                and len(json.dumps(reply, separators=(",", ":"))) > RELAY_REPLY_BYTES:
            target = max(MIN_TARGET_TRIANGLES, int(target * 0.6))
            reply = _preview_of_scene(scene, target, plate)
        return reply
    if plate is not None:
        raise PreviewError("Only a 3MF has plates.", "Leave the plate out to see this file.")
    if suffix == ".stl":
        soup = read_stl_triangles(path)
    elif suffix in (".gcode", ".gco", ".gc"):
        raise PreviewError("G-code is a list of printer moves, so there is no model in it to show.",
                           "Open the original 3MF or STL to see the model.")
    else:
        raise PreviewError(f"{Path(path).name} is not a kind of file that can be shown as a model.", "Use a 3MF or STL.")
    reply = _preview_from(soup, target)
    while target < PREVIEW_TARGET_TRIANGLES and target > MIN_TARGET_TRIANGLES \
            and len(json.dumps(reply, separators=(",", ":"))) > RELAY_REPLY_BYTES:
        target = max(MIN_TARGET_TRIANGLES, int(target * 0.6))
        reply = _preview_from(soup, target)
    return reply


# ---- full detail: a compact binary reply, deflated, handed over in frame-sized chunks -------------------------------------
# THE PACKED FORMAT ("PPM1"). The JSON reply spends 4/3 on base64 and 4 bytes on every coordinate. The packed form is:
#   b"PPM1" | u32 header length | header JSON | for each part, in header order:
#       x, y, z as uint16 planes (low bytes of every vertex, then high bytes), quantised across the part's own box
#       indices as uint32 split into four byte planes (the high planes are nearly all zero, which deflate removes)
# and the whole of it is raw-deflated. 65,536 steps across a 370 mm model is 0.006 mm, far below what a screen shows. The
# header carries what the JSON reply carries (colours, bounds, decimated_from) plus each part's colour, counts and box.
PACKED_MAGIC = b"PPM1"


def pack_reply(reply: dict[str, Any]) -> bytes:
    """``reply`` (as ``build_preview_for`` makes it) as the packed, UNcompressed container described above."""
    head: list[dict[str, Any]] = []
    body = []
    for part in reply["parts"]:
        verts = array("f")
        verts.frombytes(base64.b64decode(part["vertices"]))
        idx = array("I")
        idx.frombytes(base64.b64decode(part["indices"]))
        if struct.pack("=I", 1) != struct.pack("<I", 1):
            verts.byteswap()
            idx.byteswap()
        box_lo, box_hi = [], []
        planes = []
        for axis in range(3):
            col = verts[axis::3]
            lo, hi = (min(col), max(col)) if len(col) else (0.0, 0.0)
            scale = 65535.0 / (hi - lo) if hi > lo else 0.0
            q = array("H", [min(65535, int((x - lo) * scale + 0.5)) for x in col]) if scale else array("H", bytes(2 * len(col)))
            if struct.pack("=H", 1) != struct.pack("<H", 1):
                q.byteswap()
            raw = q.tobytes()
            planes += [raw[0::2], raw[1::2]]
            box_lo.append(lo)
            box_hi.append(hi)
        raw = idx.tobytes()
        planes += [raw[k::4] for k in range(4)]
        head.append({"colour": part["colour"], "vertex_count": part["vertex_count"],
                     "triangle_count": part["triangle_count"], "box_min": box_lo, "box_max": box_hi})
        body.append(b"".join(planes))
    return _packed_header(reply, head) + b"".join(body)


def _packed_header(reply: dict[str, Any], parts: list[dict[str, Any]]) -> bytes:
    head = {k: v for k, v in reply.items() if k not in ("parts", "packed")}
    hb = json.dumps({**head, "parts": parts}, separators=(",", ":")).encode()
    return PACKED_MAGIC + struct.pack("<I", len(hb)) + hb


def _container(reply: dict[str, Any]) -> bytes:
    """``reply`` as kept on disk and sent: ``pack_reply``, deflated. The fast reader has already packed and deflated everything
    after the header, as the end of a stream, so there only the header is deflated, up to a whole byte, and put in front."""
    if "packed" not in reply:
        return _deflate(pack_reply(reply))
    c = zlib.compressobj(6, zlib.DEFLATED, -15)
    return c.compress(_packed_header(reply, reply["parts"])) + c.flush(zlib.Z_FULL_FLUSH) + reply["packed"]


def unpack_reply(data: bytes) -> dict[str, Any]:
    """``pack_reply`` backwards: the JSON-shaped reply, its vertices as close as 16 bits across each part allow (0.006 mm
    on a 370 mm model). Raises ``ValueError`` for anything that is not the whole container."""
    import numpy as np
    if data[:4] != PACKED_MAGIC:
        raise ValueError("not a packed preview")
    (n,) = struct.unpack_from("<I", data, 4)
    head = json.loads(data[8:8 + n])
    at = 8 + n

    def take(count: int) -> Any:
        nonlocal at
        out = np.frombuffer(data, dtype=np.uint8, count=count, offset=at)
        at += count
        return out

    parts = []
    for p in head["parts"]:
        nv, nt = p["vertex_count"], p["triangle_count"]
        verts = np.empty((nv, 3), dtype="<f4")
        for axis in range(3):
            q = take(nv).astype(np.float64) + take(nv).astype(np.float64) * 256
            lo, hi = p["box_min"][axis], p["box_max"][axis]
            verts[:, axis] = lo + q * ((hi - lo) / 65535.0)
        idx = np.zeros(nt * 3, dtype="<u4")
        for k in range(4):
            idx |= take(nt * 3).astype("<u4") << (8 * k)
        parts.append({"colour": p["colour"], "vertex_count": nv, "triangle_count": nt,
                      "vertices": base64.b64encode(verts.tobytes()).decode("ascii"),
                      "indices": base64.b64encode(idx.tobytes()).decode("ascii")})
    if at != len(data):
        raise ValueError("packed preview has the wrong length")
    head["parts"] = parts
    return head


_BLOBS: dict[tuple[Any, ...], tuple[bytes, str]] = {}
_BLOBS_MAX = 2
_BLOBS_LOCK = threading.Lock()


_OPENING: dict[tuple[Any, ...], int | None] = {}     # (file version, target) -> the plate the viewer opens on


def _blob_for(path: str | Path, target: int, plate: int | None = None, open_plate: bool = False) -> tuple[bytes, str]:
    """The whole reply for ``path`` as a raw-deflated packed container, and a short fingerprint of it. Kept for the next chunk
    request, and on disk; the build is deterministic, so a rebuild after an eviction is byte-identical and the fingerprint
    (which the phone also uses as its cache key) proves it."""
    st = Path(path).stat()
    if open_plate and plate is None:
        whole_key = (str(Path(path).resolve()), st.st_mtime_ns, st.st_size, target)
        if whole_key not in _OPENING:
            while len(_OPENING) >= 32:
                _OPENING.pop(next(iter(_OPENING)))
            _OPENING[whole_key] = opening_plate(build_preview_for(path, target))
        plate = _OPENING[whole_key]
    key = (str(Path(path).resolve()), st.st_mtime_ns, st.st_size, target, plate)
    with _BLOBS_LOCK:
        hit = _BLOBS.get(key)
    if hit is not None:
        return hit
    packed_on_disk = target > PREVIEW_TARGET_TRIANGLES
    blob = _disk_bytes(key) if packed_on_disk else None
    if blob is None:
        reply = build_preview_for(path, target, plate)
        blob = (_disk_bytes(key) if packed_on_disk else None) or _deflate(pack_reply(reply))
    out = (blob, hashlib.sha256(blob).hexdigest()[:16])
    with _BLOBS_LOCK:
        while len(_BLOBS) >= _BLOBS_MAX:
            _BLOBS.pop(next(iter(_BLOBS)))
        _BLOBS[key] = out
    return out


def build_preview_chunk(path: str | Path, target: Any, chunk: int, plate: Any = None,
                        open_plate: bool = False) -> dict[str, Any]:
    """Chunk ``chunk`` (0-based) of the packed reply for ``path``, for a transport whose frame is 1 MiB. Reassemble: join the
    base64-decoded ``data`` of every chunk, raw-inflate (wbits -15), read the container (see ``pack_reply``)."""
    blob, fp = _blob_for(path, clamp_target(target), plate_number(plate), open_plate)
    n = max(1, -(-len(blob) // RELAY_CHUNK_BYTES))
    if isinstance(chunk, bool) or not isinstance(chunk, int) or not 0 <= chunk < n:
        raise PreviewError(f"That part of the model preview does not exist (asked for {chunk}, there are {n}).")
    piece = blob[chunk * RELAY_CHUNK_BYTES:(chunk + 1) * RELAY_CHUNK_BYTES]
    return {"chunk": chunk, "chunks": n, "bytes": len(blob), "fingerprint": fp, "format": "PPM1",
            "data": base64.b64encode(piece).decode("ascii")}
