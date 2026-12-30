"""Load a customer's STL or 3MF as a MODEL OF SEPARATE PARTS, and say what is in it.

Why this exists. ``mesh_child.py`` (cutting into a mesh) and ``meshcheck.py`` (will it print) both flatten a file to one
cloud of triangles. That is right for them and wrong for everything a customer does to a real MakerWorld file: a 15-part
garden gnome is 15 meshes with their own placements and their own colours, and "make the brown body taller, leave the
icing where it is" cannot even be said about one merged blob. This module is the step before any editing verb: it reads
the file WITHOUT merging, keeps every part's triangles, placement and colour, and answers "what IS this file".

PURE PYTHON, STANDARD LIBRARY ONLY, on purpose. The hub's requirements carry no numpy and the CAD kernel lives in a
separate environment a customer may not have (see ``meshcheck.py``). The price is speed: about 8 s (6 s to load, 2.5 s to measure,
measured) for the 1.5-million-triangle Pocket Cat file, a fraction of a second for a normal one. The result keeps the vertices in flat ``array``
objects so a 1.5 M-triangle model costs tens of megabytes, not gigabytes.

WHAT IT READS (and what the numbers mean)
  * STL, binary or ASCII: one part, in millimetres (an STL carries no unit; that is said in ``notes``).
  * 3MF: every mesh object is a PART. Placement is composed as ``vertex . component matrix . build-item matrix``
    (the 3MF row-vector convention: nine numbers of a 3x3 then the shift), then scaled by the file's declared unit.
    Parts keep their names, roles (normal / negative / modifier / support) and slicer extruder from Bambu Studio's
    ``Metadata/model_settings.config``. Colour is the part's extruder, overridden per triangle by Bambu's ``paint_color``
    (the painted regions of the Pocket Cat). The extruder maps to a filament colour through ``project_settings.config``.
  * ALL GEOMETRY COMES FROM ``3D/3dmodel.model``. The ``matrix`` and ``source_in_inches`` that Bambu writes into
    ``model_settings.config`` describe the part's history in the slicer, they are NOT applied again: on the real Pocket Cat
    that matrix is a 312x scale and applying it would make a 44 mm keychain 3.2 metres wide. The flag is reported in
    ``source_in_inches`` as a fact about the file, and ``size_looks_wrong`` is the guard if a file's own transforms do give
    an absurd size.
  * ``Application`` (``BambuStudio-02.08.03.66``) is reported with ``slicer_cli_would_refuse``. Orca's command line exits
    232 on a 3MF saved by Bambu Studio 02.05.00 or newer (``adapt/rewrite.py``). THIS LOADER DOES NOT USE THAT CLI and so
    is not affected; the flag is there so the next step, slicing, knows it needs the version stamp.

WHAT IT REFUSES, IN PLAIN ENGLISH (``ModelImportError``) rather than load a degraded model: a file that is not a zip /
STL, a damaged or truncated mesh, an index that points at a vertex that does not exist, a 3MF that needs an extension
this reader does not implement, colour information it cannot read (per-triangle property groups, textures), more than
``MAX_TRIANGLES``, and a model with no printable part. Anything it can read but that is odd (open edges, a part whose name
could not be matched) is a ``warnings`` entry, never silent.

NOT HERE: any edit (scale, cut, hole), any slicing, any UI.

THREAT MODEL: ordinary mistakes and damaged downloads, plus a size cap so a zip bomb is refused rather than read.
It is not a defence against a file built to attack a parser.
"""
from __future__ import annotations

import json
import math
import re
import struct
import zipfile
from array import array
from dataclasses import dataclass, field
from html import unescape
from pathlib import Path
from typing import Any

MAX_TRIANGLES = 3_000_000                 # Pocket Cat is 1.5 M. One limit, applied to each mesh AND to the whole model; above it the answer is "too detailed"
MAX_MEMBER_BYTES = 600 * 1024 * 1024      # what one file inside the 3MF may expand to
MAX_DEPTH = 16                            # component nesting; a cycle is refused long before this
# Bambu Studio's first version Orca's CLI refuses (adapt/rewrite.py, measured: 02.04.99 passes, 02.05.00 fails).
CLI_REFUSES_FROM = (2, 5, 0)

_UNIT_MM = {"micron": 0.001, "millimeter": 1.0, "centimeter": 10.0, "meter": 1000.0, "inch": 25.4, "foot": 304.8}
Matrix = tuple[float, ...]
IDENTITY: Matrix = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0)


class ModelImportError(Exception):
    """The file could not be loaded as a model. ``reason`` is one plain sentence for the customer."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


# ------------------------------------------------------------------------------------------------ the result
@dataclass
class MeshData:
    """One mesh as stored in the file (local coordinates). Shared by every part that instances it."""
    vertices: array                                   # 'd', x y z flat
    triangles: array                                  # 'I', a b c flat
    paint: array                                      # 'B' per triangle: 0 unpainted, n leaf state n, 255 split
    split_paint: dict[int, tuple[int, ...]] = field(default_factory=dict)   # triangle -> its leaf states
    _topology: dict[str, Any] | None = None
    # Set by an edit that rebuilt the triangle list (a hole): per triangle, the index of the triangle in the FILE it grew from
    # (-1 for a triangle the edit made up). None for a mesh whose triangles are the file's own, in the file's order.
    origin: array | None = None
    # triangle -> the paint_color text it was read from, for the split-painted ones (the leaf states alone cannot say where the
    # colours lie in the triangle). Empty for a mesh not read from a file's paint text.
    split_code: dict[int, str] = field(default_factory=dict)

    @property
    def n_triangles(self) -> int:
        return len(self.triangles) // 3


@dataclass
class Part:
    index: int                    # 1-based, in file order
    name: str
    role: str                     # normal_part | negative_part | modifier | support_blocker | support_enforcer
    printable: bool               # False for a build item marked printable="0"
    mesh: MeshData
    to_object: Matrix             # local -> the object's own frame, in mm (component placements and the file's unit)
    item: Matrix                  # the build item's placement of the whole object (its own scale and position on the plate)
    extruder: int | None          # the part's own extruder; None when the file names none
    source_in_inches: bool = False
    # Where the part came from in the 3MF, so an edit can be written back to the right place. None for an STL.
    src_file: str | None = None        # the .model file holding the mesh object
    src_object: str | None = None      # the mesh object's id in that file
    src_parent: str | None = None      # the object whose <components> placed it (None when the mesh object is itself the build object)
    src_depth: int = 0                 # how many component levels sit between the build item and the mesh

    def matrix(self, frame: str = "plate") -> Matrix:
        """local -> mm. ``plate`` is where the part sits on the build plate (what prints); ``object`` stops before the
        build item's own transform. They differ whenever the slicer scaled or moved the object after it was made."""
        if frame == "object":
            return self.to_object
        if frame != "plate":
            raise ValueError(frame)
        return _compose(self.to_object, self.item)

    def world_points(self, frame: str = "plate") -> list[tuple[float, float, float]]:
        """Every vertex, placed, in mm. For callers that need to look at the geometry itself."""
        m = self.matrix(frame)
        v = self.mesh.vertices
        return [_apply(m, v[i], v[i + 1], v[i + 2]) for i in range(0, len(v), 3)]


@dataclass
class LoadedModel:
    path: str
    kind: str                     # "stl" | "3mf"
    unit: str
    saved_by: str | None
    parts: list[Part]
    filament_colours: list[str]   # '#RRGGBB' per extruder, index 0 = extruder 1; empty when the file has none
    warnings: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    metadata: dict[str, str] = field(default_factory=dict)

    def report(self, frame: str = "plate") -> dict[str, Any]:
        """Everything measured about the model. ``frame="plate"`` (default) is the geometry as it would print;
        ``frame="object"`` leaves out the build item's own scale and placement (areas and volumes then differ by its
        scale squared and cubed)."""
        return _label_frame(_report(self, frame), frame)

    def describe(self) -> str:
        return _describe(self.report())


# ------------------------------------------------------------------------------------------------ matrices
def _matrix(text: str | None, what: str) -> Matrix:
    if text is None or not text.strip():
        return IDENTITY
    try:
        v = tuple(float(x) for x in text.split())
    except ValueError:
        raise ModelImportError(f"The file's placement of {what} is not made of numbers, so it is damaged.") from None
    if len(v) != 12 or not all(math.isfinite(x) for x in v):
        raise ModelImportError(f"The file's placement of {what} is not a valid transform, so it is damaged.")
    return v


def _compose(a: Matrix, b: Matrix) -> Matrix:
    """Apply ``a`` first, then ``b`` (row vectors: p . a . b)."""
    r = []
    for i in range(3):
        for j in range(3):
            r.append(a[3 * i] * b[j] + a[3 * i + 1] * b[3 + j] + a[3 * i + 2] * b[6 + j])
    for j in range(3):
        r.append(a[9] * b[j] + a[10] * b[3 + j] + a[11] * b[6 + j] + b[9 + j])
    return tuple(r)


def _scaled(m: Matrix, s: float) -> Matrix:
    return tuple(x * s for x in m)


def _det(m: Matrix) -> float:
    return (m[0] * (m[4] * m[8] - m[5] * m[7]) - m[1] * (m[3] * m[8] - m[5] * m[6]) + m[2] * (m[3] * m[7] - m[4] * m[6]))


# ------------------------------------------------------------------------------------------------ paint_color
def _decode_paint(code: str) -> tuple[int, ...]:
    """Bambu's per-triangle paint string -> the leaf states it paints (state n = extruder n; 0 = not painted).

    The string is a stream of hex nibbles written BACKWARDS. A node's first nibble has the number of split sides in its low
    two bits (0 = a leaf); a leaf carries its state in bits 2-3, and state 3 means "3 + the next nibble". A split node is
    followed by its split_sides + 1 children. Checked against the real files: '8' is extruder 2, '0C' extruder 3, '1C'
    extruder 4. Raises ValueError on a string that does not parse completely."""
    try:
        nibbles = [int(c, 16) for c in reversed(code)]
    except ValueError:
        raise ValueError(code) from None
    pos = 0
    leaves: list[int] = []

    def node(depth: int) -> None:
        nonlocal pos
        if pos >= len(nibbles) or depth > 12:
            raise ValueError(code)
        n = nibbles[pos]
        pos += 1
        sides = n & 3
        if sides == 0:
            state = n >> 2
            if state == 3:
                if pos >= len(nibbles):
                    raise ValueError(code)
                state = 3 + nibbles[pos]
                pos += 1
            leaves.append(state)
        else:
            for _ in range(sides + 1):
                node(depth + 1)
    node(0)
    if pos != len(nibbles):
        raise ValueError(code)
    return tuple(leaves)


# ------------------------------------------------------------------------------------------------ STL
def _read_stl(data: bytes, label: str) -> MeshData:
    verts: dict[tuple[float, float, float], int] = {}
    vs = array("d")
    tris = array("I")

    def vid(p: tuple[float, float, float]) -> int:
        i = verts.get(p)
        if i is None:
            i = len(verts)
            verts[p] = i
            vs.extend(p)
        return i

    is_binary = len(data) >= 84 and len(data) == 84 + 50 * struct.unpack_from("<I", data, 80)[0]
    if is_binary:
        n = struct.unpack_from("<I", data, 80)[0]
        if n > MAX_TRIANGLES:
            raise _too_detailed(label, n)
        for rec in struct.iter_unpack("<12f2x", data[84:]):
            for k in (3, 6, 9):
                p = (rec[k], rec[k + 1], rec[k + 2])
                if not all(math.isfinite(c) for c in p):
                    raise ModelImportError(f"{label} has a corner that is not a number, so the file is damaged.")
                tris.append(vid(p))
    else:
        text = data.decode("utf-8", errors="replace")
        if not text.lstrip().lower().startswith("solid") or "facet" not in text[:5000].lower():
            raise ModelImportError(f"{label} is not a readable STL file (it is neither a binary nor a text STL), "
                                   "or it was cut short when it was downloaded.")
        pts = re.findall(r"vertex\s+(\S+)\s+(\S+)\s+(\S+)", text)
        if len(pts) % 3 or not pts:
            raise ModelImportError(f"{label} is a text STL whose triangles are incomplete, so it is damaged.")
        if len(pts) // 3 > MAX_TRIANGLES:
            raise _too_detailed(label, len(pts) // 3)
        for a, b, c in pts:
            try:
                p = (float(a), float(b), float(c))
            except ValueError:
                raise ModelImportError(f"{label} has a corner that is not a number, so the file is damaged.") from None
            if not all(math.isfinite(x) for x in p):
                raise ModelImportError(f"{label} has a corner that is not a number, so the file is damaged.")
            tris.append(vid(p))
    if not tris:
        raise ModelImportError(f"{label} has no triangles in it, so there is no model to load.")
    return MeshData(vs, tris, array("B", bytes(len(tris) // 3)))


def _too_detailed(label: str, n: int) -> ModelImportError:
    return ModelImportError(f"{label} has {n:,} triangles, more than the {MAX_TRIANGLES:,} this can load. "
                            "Use a lower-detail copy of the model; most slicers have a Simplify option.")


# ------------------------------------------------------------------------------------------------ 3MF XML
_OBJ_RE = re.compile(rb"<object\b([^>]*?)(/>|>(.*?)</object>)", re.S)
_ATTR_RE = re.compile(rb'([\w:.\-]+)\s*=\s*"([^"]*)"')
_VERT_FAST = re.compile(rb'<vertex x="([^"]+)" y="([^"]+)" z="([^"]+)"\s*/>')
_TRI_FAST = re.compile(rb'<triangle v1="(\d+)" v2="(\d+)" v3="(\d+)"(?: (?:paint_color|slic3rpe:mmu_segmentation)="([^"]*)")?\s*/>')
_TAG_RE = re.compile(rb"<(vertex|triangle)\b([^>]*?)/?>")
_COMP_RE = re.compile(rb"<component\b([^>]*?)/?>")
_ITEM_RE = re.compile(rb"<item\b([^>]*?)/?>")
_META_RE = re.compile(rb'<metadata\s+name="([^"]+)"\s*>(.*?)</metadata>', re.S)


def _attrs(blob: bytes) -> dict[str, str]:
    return {k.decode(): unescape(v.decode("utf-8", "replace")) for k, v in _ATTR_RE.findall(blob)}


_NO_CORNER = 0xFFFFFFFF          # the largest array("I") value; no mesh under MAX_TRIANGLES has this many corners


def _parse_mesh(block: bytes, label: str, warn: list[str], start: int = 0, end: int | None = None) -> MeshData:
    """Vertices and triangles of one ``<mesh>`` block (``block[start:end]``). A fast path for the layout every slicer writes;
    if its count of elements disagrees with the file's own count of ``<vertex``/``<triangle`` it is not trusted, and a slow
    generic path (any attribute order) reads the lot instead.

    MEMORY: the fast path streams (``finditer``) straight into compact arrays and reads the block in place by offsets, never
    copying it. It used to ``findall`` every vertex and triangle into lists of tuples of ``bytes`` and then build a third
    list of rows, all alive at once, on top of two copies of the block: loading the 1.5 M-triangle Pocket Cat 3MF (22 MB)
    peaked at 1.84 GB in the HUB PROCESS, and a model at the 3 M MAX_TRIANGLES would have needed about twice that. The
    answer, and the order the file's problems are reported in, are unchanged."""
    if end is None:
        end = len(block)
    nv_expected = block.count(b"<vertex", start, end)
    # `<triangle` also begins the `<triangles>` CONTAINER, so counting it alone made every real mesh look one triangle
    # short of the fast path's count and the fast path was never trusted: every 3MF went the slow way.
    nt_expected = block.count(b"<triangle", start, end) - block.count(b"<triangles", start, end)
    if nt_expected > MAX_TRIANGLES:
        raise _too_detailed(label, nt_expected)
    vs = array("d")
    tris = array("I")
    paint = array("B")
    split: dict[int, tuple[int, ...]] = {}
    codes: dict[int, str] = {}
    rows: Any
    # Fast path: count as we go; a number that will not parse is only an error if the fast path turns out to be trusted.
    n_fast_v, bad = 0, False
    for m in _VERT_FAST.finditer(block, start, end):
        n_fast_v += 1
        if not bad:
            try:
                x, y, z = m.groups()
                vs.append(float(x)); vs.append(float(y)); vs.append(float(z))
            except ValueError:
                bad = True
    fast_corners = array("I")
    fast_paint: list[bytes] = []
    n_fast_t = 0
    if n_fast_v == nv_expected:
        for m in _TRI_FAST.finditer(block, start, end):
            n_fast_t += 1
            if not bad:
                a, b, c, p = m.groups()
                for v in (a, b, c):
                    i = int(v)          # \d+ always parses
                    # A corner number too big for the array points at no corner at all: keep it out of range, so the
                    # check below says exactly what it said when these were plain ints.
                    fast_corners.append(i if i < _NO_CORNER else _NO_CORNER)
                fast_paint.append(p or b"")
    if n_fast_v == nv_expected and n_fast_t == nt_expected:
        if bad:
            raise ModelImportError(f"{label} has a corner or triangle that is not a number, so the file is damaged.")
        rows = ((fast_corners[3 * i], fast_corners[3 * i + 1], fast_corners[3 * i + 2], fast_paint[i])
                for i in range(n_fast_t))
        n_rows = n_fast_t
    else:
        vs = array("d")
        del fast_corners, fast_paint
        rows = []
        for tag, rest in _TAG_RE.findall(block, start, end):
            a = _attrs(rest)
            try:
                if tag == b"vertex":
                    vs.extend((float(a["x"]), float(a["y"]), float(a["z"])))
                else:
                    if "pid" in a or "p1" in a:
                        raise ModelImportError(f"{label} gives individual triangles their own colour or material "
                                               "(a property group), which this cannot read yet. Loading it would lose "
                                               "those colours, so it was refused.")
                    rows.append((int(a["v1"]), int(a["v2"]), int(a["v3"]),
                                 (a.get("paint_color") or a.get("slic3rpe:mmu_segmentation") or "").encode()))
            except (KeyError, ValueError):
                raise ModelImportError(f"{label} has a corner or triangle that is missing a value, so the file is damaged.") from None
        n_rows = len(rows)
    nv = len(vs) // 3
    if nv == 0 or not n_rows:
        raise ModelImportError(f"{label} has an empty mesh, so there is nothing to load.")
    if not all(math.isfinite(c) for c in vs):
        raise ModelImportError(f"{label} has a corner that is not a finite number, so the file is damaged.")
    for i, (a, b, c, p) in enumerate(rows):
        if a >= nv or b >= nv or c >= nv:
            raise ModelImportError(f"{label} has a triangle that points at a corner that does not exist, so the file is damaged.")
        tris.extend((a, b, c))
        if not p:
            paint.append(0)
            continue
        try:
            leaves = _decode_paint(p.decode())
        except ValueError:
            raise ModelImportError(f"{label} has colour-painting data that cannot be read, so its colours cannot be "
                                   "trusted and the file was refused.") from None
        if len(leaves) == 1:
            if leaves[0] > 254:
                raise ModelImportError(f"{label} paints a colour number that cannot be right, so the file was refused.")
            paint.append(leaves[0])
        else:
            paint.append(255)
            split[i] = leaves
            codes[i] = p.decode()
    return MeshData(vs, tris, paint, split, split_code=codes)


@dataclass
class _Obj:
    id: str
    otype: str
    mesh: MeshData | None
    comps: list[tuple[str | None, str, Matrix]]       # (model file, object id, transform)
    pid: str | None
    pindex: str | None


def _read_model_file(z: zipfile.ZipFile, name: str, warn: list[str]) -> tuple[dict[str, _Obj], dict[str, str], list[tuple[str, Matrix, bool]], dict[str, Any]]:
    """-> (objects by id, metadata, build items, header facts) for one ``.model`` file."""
    try:
        info = z.getinfo(name)
    except KeyError:
        raise ModelImportError(f"The 3MF refers to a model file ({name}) that is not inside it, so it is incomplete.") from None
    if info.file_size > MAX_MEMBER_BYTES:
        raise ModelImportError(f"A model file inside the 3MF ({name}) expands to {info.file_size // (1024 * 1024):,} MB, "
                               "which is more than this can safely load.")
    try:
        data = z.read(name)
    except (zipfile.BadZipFile, OSError, zlib_error()):
        raise ModelImportError("The 3MF is damaged (a file inside it could not be unpacked). Try downloading it again.") from None
    head_end = data.find(b"<resources")
    head = data[: head_end if head_end > 0 else 4096]
    mt = re.search(rb"<model\b([^>]*)>", head, re.S)
    if mt is None:
        raise ModelImportError(f"{name} inside the 3MF is not a 3D model file, so the 3MF is damaged.")
    mattrs = _attrs(mt.group(1))
    found = {t.decode().lower() for t in re.findall(rb"<(?:\w+:)?(texture2d|compositematerials|multiproperties|slice|beamlattice|colorgroup)\b", data, re.I)}
    facts: dict[str, Any] = {"unit": mattrs.get("unit", "millimeter"), "required": mattrs.get("requiredextensions", ""), "found": found}
    meta = {unescape(k.decode()): unescape(v.decode("utf-8", "replace")).strip() for k, v in _META_RE.findall(head)}
    objects: dict[str, _Obj] = {}
    for m in _OBJ_RE.finditer(data):
        a = _attrs(m.group(1))
        oid = a.get("id")
        if oid is None:
            raise ModelImportError(f"{name} has an object with no id, so the file is damaged.")
        # The body is read IN PLACE by offsets: copying it (twice, as this did) held two more copies of the largest thing
        # in the file while it was parsed.
        bstart, bend = (m.start(3), m.end(3)) if m.start(3) >= 0 else (0, 0)
        mesh = None
        comps: list[tuple[str | None, str, Matrix]] = []
        ms = data.find(b"<mesh", bstart, bend) if bend > bstart else -1
        if ms >= 0:
            mesh = _parse_mesh(data, f"Object {oid} of {name}", warn, ms, bend)
        for cm in _COMP_RE.finditer(data, bstart, bend):
            ca = _attrs(cm.group(1))
            if "objectid" not in ca:
                raise ModelImportError(f"{name} has a component with no object id, so the file is damaged.")
            comps.append((ca.get("p:path") or ca.get("path"), ca["objectid"], _matrix(ca.get("transform"), f"a part of object {oid}")))
        objects[oid] = _Obj(oid, a.get("type", "model"), mesh, comps, a.get("pid"), a.get("pindex"))
    items = []
    bs = data.find(b"<build")
    for im in _ITEM_RE.finditer(data[bs:] if bs >= 0 else b""):
        ia = _attrs(im.group(1))
        if "objectid" not in ia:
            raise ModelImportError("The 3MF has a build item with no object id, so it is damaged.")
        items.append((ia["objectid"], _matrix(ia.get("transform"), "a build item"), ia.get("printable", "1") != "0"))
    return objects, meta, items, facts


def zlib_error():
    import zlib
    return zlib.error


# ------------------------------------------------------------------------------------------------ Bambu side files
def _bambu_settings(z: zipfile.ZipFile, warnings: list[str]) -> dict[str, dict[str, Any]]:
    """``Metadata/model_settings.config`` -> {object id: {name, extruder, parts: [{id,name,subtype,extruder,faces,inches}]}}."""
    try:
        raw = z.read("Metadata/model_settings.config").decode("utf-8", "replace")
    except KeyError:
        if "Metadata/Slic3r_PE_model.config" in z.namelist():
            warnings.append("This looks like a PrusaSlicer export. Its part names, roles and extruders are kept in a file this "
                            "reader does not read yet, so every part is shown as a normal part with no name or extruder. "
                            "A modifier or a negative part would NOT be recognised.")
        return {}
    from xml.etree import ElementTree as ET
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        warnings.append("The slicer's part list (Metadata/model_settings.config) is damaged and was not read, so part names, "
                        "roles and extruders are missing. A modifier or a negative part would be treated as a normal part.")
        return {}

    def md(el: Any) -> dict[str, str]:
        return {m.get("key"): m.get("value") for m in el.findall("metadata") if m.get("key")}
    out: dict[str, dict[str, Any]] = {}
    for o in root.findall("object"):
        m = md(o)
        parts = []
        for p in o.findall("part"):
            pm = md(p)
            ms = p.find("mesh_stat")
            parts.append({"id": p.get("id"), "name": pm.get("name"), "subtype": p.get("subtype") or "normal_part",
                          "extruder": int(pm["extruder"]) if (pm.get("extruder") or "").isdigit() else None,
                          "faces": int(ms.get("face_count")) if ms is not None and (ms.get("face_count") or "").isdigit() else None,
                          "inches": pm.get("source_in_inches") == "1"})
        out[o.get("id")] = {"name": m.get("name"), "extruder": int(m["extruder"]) if (m.get("extruder") or "").isdigit() else None,
                            "parts": parts}
    return out


def _filament_colours(z: zipfile.ZipFile, warnings: list[str]) -> list[str]:
    try:
        raw = z.read("Metadata/project_settings.config")
    except KeyError:
        return []                                         # a file that never had slicer settings: nothing was lost
    try:
        cols = json.loads(raw.decode("utf-8", "replace")).get("filament_colour")
    except (ValueError, AttributeError):
        warnings.append("The slicer's settings (Metadata/project_settings.config) are damaged and were not read, so the "
                        "filament colours are missing.")
        return []
    return [str(c).upper() for c in cols] if isinstance(cols, list) else []


def _parse_version(app: str | None) -> tuple[str, tuple[int, ...] | None]:
    m = re.match(r"\s*([A-Za-z][\w ]*?)[- ]?v?(\d+(?:\.\d+)+)\s*$", app or "")
    if not m:
        return app or "", None
    return m.group(1), tuple(int(x) for x in m.group(2).split("."))


_UNSUPPORTED_EXT = {"texture2d": "textures", "compositematerials": "mixed materials", "multiproperties": "multi-property colours",
                    "slice": "pre-sliced layers", "beamlattice": "lattice beams", "colorgroup": "per-triangle colour groups"}


# ------------------------------------------------------------------------------------------------ 3MF
def _load_3mf(path: Path) -> LoadedModel:
    label = path.name
    try:
        z = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError):
        raise ModelImportError(f"{label} is not a valid 3MF file (it is not a zip archive), or it was cut short when it "
                               "was downloaded.") from None
    with z:
        names = set(z.namelist())
        main = "3D/3dmodel.model"
        if main not in names:
            cand = [n for n in names if n.lower().endswith("3dmodel.model")]
            if not cand:
                raise ModelImportError(f"{label} is a zip file but not a 3MF model (there is no 3D/3dmodel.model inside).")
            main = cand[0]
        warnings: list[str] = []
        notes: list[str] = []
        objects, meta, items, facts = _read_model_file(z, main, warnings)
        files: dict[str, dict[str, _Obj]] = {main: objects}

        # extensions that carry data this reader does not understand
        for ext in re.split(r"\s+", facts["required"].strip()):
            if ext and ext not in ("p", "m"):
                raise ModelImportError(f"{label} needs a 3MF extension ('{ext}') that this reader does not implement, so "
                                       "it would not load faithfully.")
        for tag, what in _UNSUPPORTED_EXT.items():
            if tag in facts["found"]:
                raise ModelImportError(f"{label} contains {what}, which this cannot read yet. Loading it would lose them, "
                                       "so it was refused.")

        unit = facts["unit"]
        if unit not in _UNIT_MM:
            raise ModelImportError(f"{label} declares a unit ('{unit}') that is not one of the 3MF units, so its size cannot be trusted.")
        uscale = _UNIT_MM[unit]
        if unit != "millimeter":
            notes.append(f"The file is in {unit}s; sizes here are converted to millimetres.")
        if not items:
            raise ModelImportError(f"{label} has nothing on its build plate (no build items), so there is nothing to load.")

        bambu = _bambu_settings(z, warnings)
        colours = _filament_colours(z, warnings)
        saved_by = meta.get("Application")
        base: dict[str, tuple[str, Matrix]] = {}

        def objects_in(file: str) -> dict[str, _Obj]:
            if file not in files:
                files[file] = _read_model_file(z, file, warnings)[0]
            return files[file]

        parts: list[Part] = []
        mesh_cache: dict[int, MeshData] = {}
        total = [0]

        def walk(file: str, oid: str, mat: Matrix, trail: tuple, out: list) -> None:
            if len(trail) > MAX_DEPTH or (file, oid) in trail:
                raise ModelImportError(f"{label} nests its objects inside each other in a loop, so it is damaged.")
            obj = objects_in(file).get(oid)
            if obj is None:
                raise ModelImportError(f"{label} refers to an object (id {oid}) that is not in the file, so it is damaged.")
            if obj.pid is not None and obj.mesh is not None and re.search(rb"<(?:\w+:)?basematerials\b", z.read(file)):
                raise ModelImportError(f"{label} gives parts their colour through a material list, which this cannot read "
                                       "yet. Loading it would lose those colours, so it was refused.")
            if obj.mesh is not None:
                out.append((obj, mat, file, trail[-1][1] if trail else None, len(trail)))
            for cfile, cid, cm in obj.comps:
                walk((cfile or file).lstrip("/"), cid, _compose(cm, mat), trail + ((file, oid),), out)

        pi = 0
        for item_i, (oid, imat, printable) in enumerate(items):
            found: list[tuple[_Obj, Matrix, str, str | None, int]] = []
            walk(main, oid, IDENTITY, (), found)
            cfg = bambu.get(oid)
            mismatch = False
            if cfg and len(cfg["parts"]) != len(found):
                warnings.append(f"The slicer's part list for object {oid} has {len(cfg['parts'])} parts but the model has "
                                f"{len(found)}; part names and colours from the slicer were NOT used for it.")
                cfg = None
            for k, (obj, mat, sfile, sparent, sdepth) in enumerate(found):
                pi += 1
                mesh = obj.mesh
                total[0] += mesh.n_triangles
                if total[0] > MAX_TRIANGLES:                       # the whole model, each placed instance counted
                    raise _too_detailed(label, total[0])
                spec = cfg["parts"][k] if cfg else None
                if spec and spec["faces"] is not None and spec["faces"] != mesh.n_triangles:
                    warnings.append(f"Part {k + 1} of object {oid}: the slicer recorded {spec['faces']:,} faces but the model "
                                    f"has {mesh.n_triangles:,}; its slicer name and colour were not used.")
                    spec = None
                ext = (spec["extruder"] if spec and spec["extruder"] else None) or (cfg["extruder"] if cfg else None)
                name = (spec["name"] if spec and spec["name"] else None) or (cfg["name"] if cfg and len(found) == 1 else None) \
                    or f"Object {oid}" + (f" part {k + 1}" if len(found) > 1 else "")
                if len(items) > 1:
                    name += f" (build item {item_i + 1})"
                parts.append(Part(pi, name, spec["subtype"] if spec else "normal_part", printable, mesh,
                                  _scaled(mat, uscale), imat, ext, bool(spec and spec["inches"]),
                                  sfile, obj.id, sparent, sdepth))
        if not parts:
            raise ModelImportError(f"{label} has no mesh in it that can be placed on the plate, so there is nothing to load.")
        if not any(p.role == "normal_part" and p.printable for p in parts):
            raise ModelImportError(f"{label} holds only modifiers, supports or non-printing items and no part that prints.")
        # colour sanity: an extruder named by the file but with no filament colour listed is said, not guessed
        used = {p.extruder for p in parts if p.extruder} | {s for p in parts for s in _states(p.mesh)}
        if colours and used and max(used) > len(colours):
            warnings.append(f"The file uses extruder {max(used)} but lists only {len(colours)} filament colours; "
                            "the missing colour is shown as unknown.")
        return LoadedModel(str(path), "3mf", unit, saved_by, parts, colours, warnings, notes,
                           {k: v for k, v in meta.items() if k in ("Title", "Designer", "Application", "License")})


def _states(mesh: MeshData) -> set[int]:
    s = {x for x in set(mesh.paint) if 0 < x < 255}
    for leaves in mesh.split_paint.values():
        s.update(x for x in leaves if x)
    return s


# ------------------------------------------------------------------------------------------------ entry point
def load_model(path: str | Path) -> LoadedModel:
    """Load an STL or 3MF as separate parts. Raises ``ModelImportError`` (plain English) when it cannot."""
    p = Path(path)
    try:
        size = p.stat().st_size
    except OSError:
        raise ModelImportError(f"{p.name or 'That file'} could not be opened. Check it is still where it was.") from None
    if size == 0:
        raise ModelImportError(f"{p.name} is empty (0 bytes), so there is no model in it.")
    suffix = p.suffix.lower()
    if suffix == ".3mf":
        return _load_3mf(p)
    if suffix == ".stl":
        if size > MAX_MEMBER_BYTES:
            raise ModelImportError(f"{p.name} is {size // (1024 * 1024):,} MB, more than this can load.")
        mesh = _read_stl(p.read_bytes(), p.name)
        part = Part(1, p.stem, "normal_part", True, mesh, IDENTITY, IDENTITY, None)
        return LoadedModel(str(p), "stl", "millimeter", None, [part], [],
                           notes=["An STL file carries no unit; its numbers are taken to be millimetres."])
    raise ModelImportError(f"{p.name} is not an STL or 3MF file; those are the only kinds of model this can load.")


# ------------------------------------------------------------------------------------------------ measuring
def _apply(m: Matrix, x: float, y: float, z: float) -> tuple[float, float, float]:
    return (x * m[0] + y * m[3] + z * m[6] + m[9], x * m[1] + y * m[4] + z * m[7] + m[10], x * m[2] + y * m[5] + z * m[8] + m[11])


def _topology(mesh: MeshData) -> dict[str, Any]:
    """Watertightness of the mesh itself (independent of where it is placed). Cached on the mesh."""
    if mesh._topology is not None:
        return mesh._topology
    tris = mesh.triangles
    nt = len(tris) // 3

    def analyse(ids: Any) -> tuple[int, int, int]:
        # numpy, not a Python list of millions of int keys: a 1.5M-triangle mesh needs ~4.5M edge keys, which as Python ints is
        # hundreds of MB at once (the hub's memory watch kills a process over 2 GB). The keys and the counting are unchanged.
        import numpy as np
        a = np.asarray(ids, dtype=np.int64)
        n = int(a.max()) + 1
        a = a[:3 * nt].reshape(-1, 3)
        a, b, c = a[:, 0], a[:, 1], a[:, 2]
        ok = (a != b) & (b != c) & (a != c)               # a degenerate sliver has no area and no edges of its own
        a, b, c = a[ok], b[ok], c[ok]
        u = np.concatenate((a, b, c))
        v = np.concatenate((b, c, a))
        del a, b, c, ok
        keys = (np.minimum(u, v) * n + np.maximum(u, v)) * 2 + (u > v)
        del u, v
        keys.sort()
        if len(keys) == 0:
            return 0, 0, 0
        e = keys >> 1
        starts = np.flatnonzero(np.concatenate(([True], e[1:] != e[:-1])))
        cnt = np.diff(np.append(starts, len(keys)))
        two = starts[cnt == 2]
        bad = int(np.count_nonzero((keys[two] & 1) == (keys[two + 1] & 1)))   # both triangles run the edge the same way
        return int(np.count_nonzero(cnt == 1)), bad, int(np.count_nonzero(cnt > 2))

    open_e, bad, nonman = analyse(tris)
    welded = False
    if open_e or bad or nonman:
        # The file may repeat a corner instead of sharing it (an STL always does). Join corners that are at the same place.
        vs = mesh.vertices
        seen: dict[tuple[float, float, float], int] = {}
        remap = array("I")
        for i in range(len(vs) // 3):
            k = (vs[3 * i], vs[3 * i + 1], vs[3 * i + 2])
            remap.append(seen.setdefault(k, len(seen)))
        if len(seen) < len(vs) // 3:
            w = array("I", (remap[i] for i in tris))
            o2, b2, n2 = analyse(w)
            if (o2 + b2 + n2) < (open_e + bad + nonman):
                open_e, bad, nonman, welded = o2, b2, n2, True
    mesh._topology = {"open_edges": open_e, "inconsistent_edges": bad, "non_manifold_edges": nonman,
                      "watertight": open_e == 0 and bad == 0 and nonman == 0, "welded": welded}
    return mesh._topology


def _part_numbers(p: Part, frame: str) -> dict[str, Any]:
    m = p.matrix(frame)
    vs = p.mesh.vertices
    nv = len(vs) // 3
    wx = array("d"); wy = array("d"); wz = array("d")
    for i in range(nv):
        x, y, z = _apply(m, vs[3 * i], vs[3 * i + 1], vs[3 * i + 2])
        wx.append(x); wy.append(y); wz.append(z)
    tris = p.mesh.triangles
    paint = p.mesh.paint
    vol6 = 0.0
    area = 0.0
    by_state_area: dict[int, float] = {}
    for t in range(len(tris) // 3):
        a, b, c = tris[3 * t], tris[3 * t + 1], tris[3 * t + 2]
        ax, ay, az = wx[a], wy[a], wz[a]
        bx, by, bz = wx[b] - ax, wy[b] - ay, wz[b] - az
        cx, cy, cz = wx[c] - ax, wy[c] - ay, wz[c] - az
        nx, ny, nz = by * cz - bz * cy, bz * cx - bx * cz, bx * cy - by * cx
        ar = 0.5 * math.sqrt(nx * nx + ny * ny + nz * nz)
        area += ar
        # signed volume of the tetrahedron from the origin
        vol6 += ax * (wy[b] * wz[c] - wz[b] * wy[c]) - ay * (wx[b] * wz[c] - wz[b] * wx[c]) + az * (wx[b] * wy[c] - wy[b] * wx[c])
        st = paint[t]
        if st == 255:
            leaves = p.mesh.split_paint[t]
            for s in leaves:                              # a split triangle's area is shared equally: stated as approximate
                by_state_area[s] = by_state_area.get(s, 0.0) + ar / len(leaves)
        else:
            by_state_area[st] = by_state_area.get(st, 0.0) + ar
    sign = 1.0 if _det(m) >= 0 else -1.0
    return {"min": (min(wx), min(wy), min(wz)), "max": (max(wx), max(wy), max(wz)), "area": area,
            "volume": vol6 / 6.0 * sign, "state_area": by_state_area}


def _colour(idx: int | None, colours: list[str]) -> str | None:
    return colours[idx - 1] if idx and 0 < idx <= len(colours) else None


def _r(x: float, n: int = 3) -> float:
    return round(x, n) + 0.0


def _report(model: LoadedModel, frame: str = "plate") -> dict[str, Any]:
    plist = []
    warnings = list(model.warnings)
    cache: dict[int, dict[str, Any]] = {}
    for p in model.parts:
        topo = _topology(p.mesh)
        nums = _part_numbers(p, frame)
        prints = p.role == "normal_part" and p.printable
        # colour: the part's extruder, overridden by triangle painting. Painted state n IS extruder n; state 0 (an
        # unpainted triangle, or an unpainted leaf inside a split one) falls back to the part's own extruder.
        default_ext = p.extruder
        key0: Any = default_ext if default_ext else "unassigned"
        state_area = nums["state_area"]
        count_by: dict[Any, int] = {}
        for s in p.mesh.paint:
            if s != 255:
                k = s if s else key0
                count_by[k] = count_by.get(k, 0) + 1
        for t, leaves in p.mesh.split_paint.items():
            for s in set(leaves):
                k = s if s else key0
                count_by[k] = count_by.get(k, 0) + 1
        area_by: dict[Any, float] = {}
        for s, ar in state_area.items():
            k = s if s else key0
            area_by[k] = area_by.get(k, 0.0) + ar
        used = {k: {"triangles": n, "area_mm2": _r(area_by.get(k, 0.0), 2),
                    "colour": _colour(k, model.filament_colours) if isinstance(k, int) else None}
                for k, n in count_by.items()}
        split_n = len(p.mesh.split_paint)
        volume = _r(nums["volume"], 3) if topo["watertight"] else None
        if topo["watertight"] and nums["volume"] < 0:
            warnings.append(f"{p.name} is inside out (its volume is negative); a slicer may print it wrongly.")
        if not topo["watertight"]:
            bits = []
            if topo["open_edges"]:
                bits.append(f"{topo['open_edges']:,} open edges")
            if topo["non_manifold_edges"]:
                bits.append(f"{topo['non_manifold_edges']:,} edges shared by more than two faces")
            if topo["inconsistent_edges"]:
                bits.append(f"{topo['inconsistent_edges']:,} faces turned the wrong way")
            warnings.append(f"{p.name} is not watertight ({', '.join(bits)}), so its volume is not given.")
        plist.append({
            "index": p.index, "name": p.name, "role": p.role, "printable": p.printable,
            "triangles": p.mesh.n_triangles, "bbox_mm": {"min": [_r(v) for v in nums["min"]], "max": [_r(v) for v in nums["max"]],
                                                         "size": [_r(b - a) for a, b in zip(nums["min"], nums["max"])]},
            "watertight": topo["watertight"], "open_edges": topo["open_edges"], "non_manifold_edges": topo["non_manifold_edges"],
            "inconsistent_edges": topo["inconsistent_edges"],
            "volume_mm3": volume, "surface_area_mm2": _r(nums["area"], 2),
            "extruder": default_ext, "colour": _colour(default_ext, model.filament_colours),
            "colours_used": {str(k): v for k, v in sorted(used.items(), key=lambda kv: str(kv[0]))},
            "area_is_approximate": bool(p.mesh.split_paint),
            "split_painted_triangles": split_n, "source_in_inches": p.source_in_inches,
            "_prints": prints, "_min": nums["min"], "_max": nums["max"], "_vol": nums["volume"],
        })
    pr = [x for x in plist if x["_prints"]]
    lo = [min(x["_min"][i] for x in pr) for i in range(3)]
    hi = [max(x["_max"][i] for x in pr) for i in range(3)]
    size = [h - l for l, h in zip(lo, hi)]
    wt_all = all(x["watertight"] for x in pr)
    size_wrong = max(size) < 1.0 or max(size) > 2000.0
    if size_wrong:
        warnings.append(f"The model measures {max(size):.3g} mm across at its largest, which is almost certainly a units "
                        "mistake in the file. Check its size before using it.")
    name, ver = _parse_version(model.saved_by)
    refuses = bool(ver and name.lower().startswith("bambu") and ver[:3] >= CLI_REFUSES_FROM)
    total_colours: dict[str, dict[str, Any]] = {}
    for x in pr:
        for e, u in x["colours_used"].items():
            t = total_colours.setdefault(e, {"triangles": 0, "area_mm2": 0.0, "colour": u["colour"]})
            t["triangles"] += u["triangles"]
            t["area_mm2"] = _r(t["area_mm2"] + u["area_mm2"], 2)
    notes = list(model.notes)
    if any(x["source_in_inches"] for x in plist):
        notes.append("Bambu Studio recorded part of this model as imported from inches (source_in_inches). The file's own "
                     "placements already include that, so it was not applied a second time; the size above is the size "
                     "the slicer would print.")
    for x in plist:
        for k in ("_prints", "_min", "_max", "_vol"):
            x.pop(k)
    return {
        "file": Path(model.path).name, "frame": frame, "format": model.kind, "unit": model.unit, "saved_by": model.saved_by,
        "slicer_version": ".".join(map(str, ver)) if ver else None, "slicer_cli_would_refuse": refuses,
        "title": model.metadata.get("Title"),
        "part_count": len(plist), "printing_part_count": len(pr),
        "bbox_mm": {"min": [_r(v) for v in lo], "max": [_r(v) for v in hi], "size": [_r(v) for v in size]},
        "triangles": sum(x["triangles"] for x in pr),
        "all_watertight": wt_all,
        "volume_mm3": _r(sum(x["volume_mm3"] for x in pr), 3) if wt_all else None,
        "surface_area_mm2": _r(sum(x["surface_area_mm2"] for x in pr), 2),
        "filament_colours": model.filament_colours, "colours_used": dict(sorted(total_colours.items())),
        "size_looks_wrong": size_wrong, "source_in_inches": any(x["source_in_inches"] for x in plist), "parts": plist, "warnings": warnings, "notes": notes,
    }


_FRAMED = {"bbox_mm": "bbox_{f}_mm", "volume_mm3": "volume_{f}_mm3", "surface_area_mm2": "surface_area_{f}_mm2",
           "area_mm2": "area_{f}_mm2"}


def _label_frame(x: Any, frame: str) -> Any:
    """Put the frame INTO THE NAME of every length, area and volume (``bbox_plate_mm``, ``volume_object_mm3``) so a caller
    cannot read a measurement without also reading which frame it is in. Counts carry no frame and keep their names."""
    if isinstance(x, dict):
        return {(_FRAMED[k].format(f=frame) if k in _FRAMED else k): _label_frame(v, frame) for k, v in x.items()}
    if isinstance(x, list):
        return [_label_frame(v, frame) for v in x]
    return x


def _describe(r: dict[str, Any]) -> str:
    s = r["bbox_plate_mm"]["size"]
    lines = [f"{r['file']} (as it sits on the plate): {r['part_count']} part{'s' if r['part_count'] != 1 else ''}, "
             f"{s[0]:.1f} x {s[1]:.1f} x {s[2]:.1f} mm, {r['triangles']:,} faces."]
    lines.append("Every part is watertight." if r["all_watertight"] else "Some parts are not watertight.")
    if r["colours_used"]:
        lines.append("Colours: " + ", ".join(f"extruder {e} {u['colour'] or '(unknown colour)'}" for e, u in r["colours_used"].items()) + ".")
    if r["slicer_cli_would_refuse"]:
        lines.append(f"Saved by a newer Bambu Studio ({r['slicer_version']}) than Orca's command line accepts; it needs a version stamp before slicing.")
    lines.extend(r["warnings"])
    return " ".join(lines)
