"""Read a 3MF as the PIECES it is made of, and which colour body each piece belongs to.

Why this exists. A print can snap along lines that the designer never drew: a model built from many small meshes that
sit edge to edge (a pixel-art keychain is 32 of them) slices to many separate islands per layer, and two extrusions laid
side by side with no overlap peel apart. To find that, and to fix it, the file has to be read as the designer built it,
not as one cloud of triangles.

Two traps this reader is built around (both cost real time):

* A BUILD ITEM IS A COPY, NOT A PART. Four items on a plate are four copies of one object; the parts are the
  components inside the object. Pieces are therefore read per OBJECT, and an object that several items copy is
  read once.
* THE COLOUR OF A PIECE IS ITS PART'S EXTRUDER. Bambu/Orca store it in ``Metadata/model_settings.config`` per part,
  not in the mesh. Pieces are grouped into BODIES by that extruder so a later fix can work inside one body and never
  across two (fusing across colours turns a three-colour plate into a one-colour plate).

A piece whose triangles are painted (``paint_color``) or carry material colours is flagged ``painted``: its colour
lives in its triangles, and rebuilding the mesh would erase it, so nothing downstream rebuilds it.

THREAT MODEL: ordinary files and ordinary mistakes; bounded by the preview reader's size and triangle caps. Not
hardened against a hand-built hostile archive.
"""
from __future__ import annotations

import math
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import preview3mf as p3

Vec = tuple[float, float, float]
Tri = tuple[int, int, int]


class PieceError(Exception):
    """The file could not be read as pieces. ``reason`` is one plain sentence."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass
class Piece:
    index: int                   # position among the object's pieces, in file order
    part: str                    # the part id the file's settings use for it ("" when the file has none)
    verts: list[Vec]             # in the OBJECT's own space (component transforms applied, the build item's not)
    tris: list[Tri]
    extruder: int | None         # the part's extruder, falling back to the object's; None when the file names none
    body: str                    # the colour body: "extruder 9", or "all" for a file that names no colours
    printable: bool              # False for a negative part, a modifier or a support shape (a hole is not plastic)
    painted: bool                # its colour lives in its triangles; it must never be rebuilt
    shell: int | None = None     # for a piece cut out of ONE mesh: which shell of it; None for a true component
    comp: int | None = None      # which top-level component of its object it came from (None for a shell)
    bbox: tuple[Vec, Vec] = field(default=((0.0, 0.0, 0.0), (0.0, 0.0, 0.0)))

    def size(self) -> float:
        lo, hi = self.bbox
        return max(hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2])


@dataclass
class ObjectPieces:
    id: str
    pieces: list[Piece]
    mm_per_unit: float           # object-space unit -> printed millimetres (file unit x the build item's x/y scale)
    copies: int                  # how many build items copy this object
    direct_mesh: bool            # True when the object is ONE mesh (its pieces are shells), False when it has components
    name: str = ""


@dataclass
class Layout:
    path: str
    objects: list[ObjectPieces]
    has_settings: bool           # the file carries Bambu/Orca per-part settings (extruders)
    unit: float


def _bbox(verts: list[Vec]) -> tuple[Vec, Vec]:
    xs, ys, zs = zip(*verts)
    return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))


def _apply(m: p3.Affine, v: Vec) -> Vec:
    return (v[0] * m[0] + v[1] * m[3] + v[2] * m[6] + m[9],
            v[0] * m[1] + v[1] * m[4] + v[2] * m[7] + m[10],
            v[0] * m[2] + v[1] * m[5] + v[2] * m[8] + m[11])


def _shells(verts: list[Vec], tris: list[Tri]) -> list[list[int]]:
    """Triangle indices grouped into shells: triangles that share a corner, by POSITION (an STL-style mesh repeats
    every corner, so shared indices alone would call every triangle its own shell)."""
    weld: dict[Vec, int] = {}
    parent: list[int] = []

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    ids: list[int] = []
    for v in verts:
        k = (round(v[0], 5), round(v[1], 5), round(v[2], 5))
        i = weld.get(k)
        if i is None:
            i = weld[k] = len(parent)
            parent.append(i)
        ids.append(i)
    for a, b, c in tris:
        ra, rb, rc = find(ids[a]), find(ids[b]), find(ids[c])
        parent[rb] = ra
        parent[find(rc)] = ra
    groups: dict[int, list[int]] = {}
    for t, (a, _b, _c) in enumerate(tris):
        groups.setdefault(find(ids[a]), []).append(t)
    return list(groups.values())


def _scale_of(m: p3.Affine) -> float:
    sx = math.sqrt(m[0] ** 2 + m[1] ** 2 + m[2] ** 2)
    sy = math.sqrt(m[3] ** 2 + m[4] ** 2 + m[5] ** 2)
    s = (sx + sy) / 2
    return s if s > 1e-9 else 1.0


def _stl_layout(p: Path) -> Layout:
    """An STL is one mesh: its pieces are its separate shells, all one colour. It can be examined but not rewritten
    (``fuse.apply`` writes 3MF files and only edits a 3MF)."""
    from .. import meshcheck
    try:
        pts, tris = meshcheck.read_mesh(p)
    except meshcheck.MeshError as e:
        raise PieceError(e.reason) from None
    verts = [tuple(v) for v in pts]
    pieces: list[Piece] = []
    for n, grp in enumerate(_shells(verts, tris)):       # type: ignore[arg-type]
        used = sorted({i for t in grp for i in tris[t]})
        remap = {old: new for new, old in enumerate(used)}
        pc = Piece(len(pieces), "", [verts[i] for i in used],        # type: ignore[misc]
                   [(remap[tris[t][0]], remap[tris[t][1]], remap[tris[t][2]]) for t in grp],
                   None, "all", True, False, shell=n)
        pc.bbox = _bbox(pc.verts)
        pieces.append(pc)
    return Layout(str(p), [ObjectPieces("1", pieces, 1.0, 1, True, p.stem)], False, 1.0)


def read_layout(path: str | Path) -> Layout:
    p = Path(path)
    if p.suffix.lower() == ".stl":
        return _stl_layout(p)
    try:
        z = zipfile.ZipFile(p)
    except (OSError, zipfile.BadZipFile):
        raise PieceError("This is not a 3MF file I can open.") from None
    with z:
        infos = [i for i in z.infolist() if i.filename.lower().endswith(".model")]
        if sum(i.file_size for i in infos) > p3.MAX_MODEL_BYTES:
            raise PieceError("This model is too large for me to examine.")
        try:
            root = p3._root_model(z)
        except p3.PreviewError as e:
            raise PieceError(e.reason) from None
        parsed = p3._Parsed()
        budget = [0]
        try:
            for info in infos:
                p3._parse_model(z, info, parsed, info.filename == root, budget)
        except p3.PreviewError as e:
            raise PieceError(e.reason) from None
        palette, bambu = p3._bambu_settings(z)
        names = _object_names(z)
    if not parsed.items:
        raise PieceError("This 3MF has nothing on its build plate.")

    out: dict[str, ObjectPieces] = {}
    for fname, oid, item_m in parsed.items:
        if oid in out:
            out[oid].copies += 1
            continue
        top = parsed.objs.get((fname, oid))
        if top is None:
            continue
        cfg = bambu.get(oid, {})
        obj_ext = cfg.get("extruder")
        pieces: list[Piece] = []
        mpu = parsed.unit * _scale_of(item_m)

        def add(file: str, leaf: str, m: p3.Affine, part: str, comp: int | None = None) -> None:
            o = parsed.objs.get((file, leaf))
            if o is None:
                return
            if o.verts is None:
                for cf, cid, cm in o.comps:
                    add(cf, cid, p3._then(cm, m), part, comp)
                return
            pinfo = cfg.get("parts", {}).get(part, {}) if part else {}
            printable = o.type == "model" and (not pinfo or bool(pinfo.get("geometry", True)))
            ext = pinfo.get("extruder") if pinfo.get("extruder") is not None else obj_ext
            if bambu and ext is not None:
                ext = ext or 1                      # Bambu writes 0 for "the default filament", which is filament 1
            body = f"extruder {ext}" if (bambu and ext is not None) else "all"
            # preview3mf stores geometry flat: verts as x,y,z floats, tris as v1,v2,v3 ints, and one interned (pid,
            # p1, paint) index per triangle in parsed.attrs. Rebuild the triples this module works in.
            nv = len(o.verts) // 3
            flat, attr = o.tris, o.attr
            tris_ok = [(flat[3 * k], flat[3 * k + 1], flat[3 * k + 2], k) for k in range(len(flat) // 3)
                       if all(0 <= flat[3 * k + j] < nv for j in range(3))]
            painted = o.pid is not None or any(
                parsed.attrs[attr[k]][0] is not None or parsed.attrs[attr[k]][2] for *_, k in tris_ok)
            verts = [_apply(m, (o.verts[3 * i], o.verts[3 * i + 1], o.verts[3 * i + 2])) for i in range(nv)]
            tris = [(t[0], t[1], t[2]) for t in tris_ok]
            if not tris:
                return
            pieces.append(Piece(len(pieces), part, verts, tris, ext if bambu else None, body, printable, painted,
                                comp=comp))

        direct = top.verts is not None
        if direct:
            add(fname, oid, p3._IDENT, "")
            if pieces:                              # one mesh: its separate shells are the pieces
                base = pieces.pop()
                for n, grp in enumerate(_shells(base.verts, base.tris)):
                    used = sorted({i for t in grp for i in base.tris[t]})
                    remap = {old: new for new, old in enumerate(used)}
                    sv = [base.verts[i] for i in used]
                    st = [(remap[base.tris[t][0]], remap[base.tris[t][1]], remap[base.tris[t][2]]) for t in grp]
                    pieces.append(Piece(len(pieces), "", sv, st, base.extruder, base.body, base.printable,
                                        base.painted, shell=n))
        else:
            for n, (cf, cid, cm) in enumerate(top.comps):
                add(cf, cid, cm, cid, n)
        for pc in pieces:
            pc.bbox = _bbox(pc.verts)
        out[oid] = ObjectPieces(oid, pieces, mpu, 1, direct, names.get(oid, ""))
    objs = [o for o in out.values() if o.pieces]
    if not objs:
        raise PieceError("This 3MF has no printable shape in it.")
    return Layout(str(p), objs, bool(bambu), parsed.unit)


def _object_names(z: zipfile.ZipFile) -> dict[str, str]:
    try:
        root = ET.fromstring(z.read("Metadata/model_settings.config"))
    except (KeyError, ET.ParseError):
        return {}
    names: dict[str, str] = {}
    for o in root:
        if p3._tag(o) != "object":
            continue
        for m in o:
            if p3._tag(m) == "metadata" and m.get("key") == "name":
                names[o.get("id") or ""] = m.get("value") or ""
                break
    return names
