"""Will a downloaded mesh print? Plain sentences, from facts measured on the triangles themselves.

Why this exists. A model made by an AI generator (Meshy) is usually NOT ready to print: thin parts, holes in the surface,
no flat place to sit on the bed, the wrong size. The CAD engine's checks (``cad/checks.py``) answer the same questions for
a design the hub built itself, but they are fed by the CAD kernel, which holds the design as a solid. An imported mesh
has no solid, so this module measures the triangles directly and then speaks in the CAD engine's own words and shapes
(``cad.checks.fits_bed``, the same four answers, the same ``{"ready","checks","summary"}`` result).

PURE PYTHON ON PURPOSE. The hub's requirements carry no numpy, and the CAD kernel lives in a separate environment that
a customer may not have installed. A check that needs either would be "unknown" on most Macs. The cost is speed: about a
second per 100,000 triangles, and a mesh over ``MAX_TRIANGLES`` is reported as "too big to check", never as a pass.

WHAT IT DOES NOT DO. It does not measure WALL THICKNESS. The CAD engine does that by casting a ray from every triangle,
which in pure Python is minutes on a generated model. The answer is therefore always "unknown" for that one check, said
in so many words, and the summary never says "it should print well" while that is true. Nor does it try other
orientations: the base and overhang checks are for the model as it came.

THREAT MODEL: this guards against an ordinary mistake (printing a generated model that was never going to work). It is a
measurement, not a promise: "no problem found" never reads as "it will print".
"""
from __future__ import annotations

import math
import re
import struct
import zipfile
import zlib
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from .cad import checks
from .cad.checks import FAIL, PASS, UNKNOWN, WARN, Bed

MAX_TRIANGLES = 1_500_000
MAX_3MF_XML_BYTES = 200 * 1024 * 1024       # what one model part may decompress to; a bomb is refused, not read
# A few open edges are what slicers routinely patch; a surface torn open over more than this share of its edges is
# not a "small gap" any more, and the part is called unprintable as it is.
TORN_SHARE = 0.02
# More than 45 degrees off vertical is the usual line where a layer is no longer held up by the one below it.
OVERHANG_NZ = -0.7071
OVERHANG_MIN_HEIGHT_MM = 0.3                # an underside this close to the bed is the bed's own first layer
SMALL_MM = 5.0                              # a whole model smaller than this in every direction is a units mistake


class MeshError(Exception):
    """The file could not be read as a mesh. ``reason`` is one plain sentence."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class _Weld:
    """Vertices shared by position. An STL repeats every corner once per triangle; the copies are bit-identical, so an
    exact match is the right weld (a tolerance would join corners that really are apart)."""

    def __init__(self) -> None:
        self.pts: list[tuple[float, float, float]] = []
        self._ix: dict[tuple[float, float, float], int] = {}

    def add(self, x: float, y: float, z: float) -> int:
        if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
            raise MeshError("The file contains coordinates that are not numbers, so it cannot be a sound model.")
        k = (x, y, z)
        i = self._ix.get(k)
        if i is None:
            i = self._ix[k] = len(self.pts)
            self.pts.append(k)
        return i


def _too_many(n: int) -> MeshError:
    return MeshError(f"The model has {n:,} triangles, more than the {MAX_TRIANGLES:,} I can check, so I have not "
                     "checked it.")


def _read_stl(data: bytes) -> tuple[list[tuple[float, float, float]], list[tuple[int, int, int]]]:
    w, tris = _Weld(), []
    if len(data) >= 84 and len(data) == 84 + 50 * struct.unpack_from("<I", data, 80)[0]:
        n = struct.unpack_from("<I", data, 80)[0]
        if n > MAX_TRIANGLES:
            raise _too_many(n)
        for r in struct.iter_unpack("<12fH", memoryview(data)[84:]):
            tris.append((w.add(r[3], r[4], r[5]), w.add(r[6], r[7], r[8]), w.add(r[9], r[10], r[11])))
        return w.pts, tris
    text = data.decode("utf-8", errors="replace")
    if not text.lstrip().lower().startswith("solid") or "vertex" not in text:
        raise MeshError("This is not an STL file I can read.")
    nums = re.findall(r"vertex\s+(\S+)\s+(\S+)\s+(\S+)", text)
    if not nums or len(nums) % 3:
        raise MeshError("This STL file is damaged: its triangles are incomplete.")
    if len(nums) // 3 > MAX_TRIANGLES:
        raise _too_many(len(nums) // 3)
    try:
        ids = [w.add(float(a), float(b), float(c)) for a, b, c in nums]
    except ValueError:
        raise MeshError("This STL file is damaged: a coordinate is not a number.") from None
    return w.pts, [(ids[i], ids[i + 1], ids[i + 2]) for i in range(0, len(ids), 3)]


def _tag(el_tag: str) -> str:
    return el_tag.rsplit("}", 1)[-1]


def _attr(el: Any, name: str) -> str | None:
    """An attribute by local name, so the production extension's ``p:path`` is found whatever prefix the file uses."""
    for k, v in el.attrib.items():
        if k == name or k.rsplit("}", 1)[-1] == name:
            return v
    return None


def _matrix(text: str | None) -> tuple[float, ...] | None:
    """A 3MF transform: twelve numbers, the first nine a 3x3 applied to a ROW vector, the last three the shift."""
    if not text:
        return None
    try:
        m = tuple(float(x) for x in text.split())
    except ValueError:
        raise MeshError("This 3MF file is damaged: a placement in it is unreadable.") from None
    if len(m) != 12 or not all(math.isfinite(x) for x in m):
        raise MeshError("This 3MF file is damaged: a placement in it is unreadable.")
    return m


def _compose(inner: tuple[float, ...] | None, outer: tuple[float, ...] | None) -> tuple[float, ...] | None:
    """Apply ``inner`` first, then ``outer`` (row-vector convention)."""
    if inner is None:
        return outer
    if outer is None:
        return inner
    a, b = inner, outer
    rows = [[a[3 * r + c] for c in range(3)] for r in range(4)]
    mo = [[b[3 * r + c] for c in range(3)] for r in range(4)]
    out: list[float] = []
    for r in range(3):
        for c in range(3):
            out.append(sum(rows[r][k] * mo[k][c] for k in range(3)))
    for c in range(3):
        out.append(sum(rows[3][k] * mo[k][c] for k in range(3)) + mo[3][c])
    return tuple(out)


def _det(m: tuple[float, ...] | None) -> float:
    if m is None:
        return 1.0
    return (m[0] * (m[4] * m[8] - m[5] * m[7]) - m[1] * (m[3] * m[8] - m[5] * m[6]) + m[2] * (m[3] * m[7] - m[4] * m[6]))


def _parse_model_part(z: "zipfile.ZipFile", name: str) -> dict[str, Any]:
    """One ``.model`` file -> {"objects": {id: ("mesh", verts, tris) | ("comps", [(path|None, id, matrix)])}, "items":
    [(id, matrix)]}. Streamed, so a 100 MB part is never held as a tree."""
    info = z.getinfo(name)
    if info.file_size > MAX_3MF_XML_BYTES:
        raise MeshError("This 3MF file is too large to check.")
    objects: dict[str, tuple] = {}
    items: list[tuple[str, tuple[float, ...] | None]] = []
    cur: str | None = None
    verts: list[tuple[float, float, float]] = []
    tris: list[tuple[int, int, int]] = []
    comps: list[tuple[str | None, str, tuple[float, ...] | None]] = []
    is_mesh = False
    try:
        with z.open(info) as f:
            for ev, el in ET.iterparse(f, events=("start", "end")):
                t = _tag(el.tag)
                if ev == "start":
                    if t == "object":
                        cur, verts, tris, comps, is_mesh = _attr(el, "id"), [], [], [], False
                    continue
                if t == "vertex":
                    verts.append((float(el.get("x")), float(el.get("y")), float(el.get("z"))))
                    el.clear()
                elif t == "triangle":
                    tris.append((int(el.get("v1")), int(el.get("v2")), int(el.get("v3"))))
                    el.clear()
                elif t == "mesh":
                    is_mesh = True
                elif t == "component":
                    comps.append((_attr(el, "path"), el.get("objectid"), _matrix(el.get("transform"))))
                elif t == "object" and cur is not None:
                    objects[cur] = ("mesh", verts, tris) if is_mesh else ("comps", comps)
                    cur = None
                    el.clear()
                elif t == "item":
                    items.append((el.get("objectid"), _matrix(el.get("transform"))))
    except (ET.ParseError, TypeError, ValueError):
        raise MeshError("This 3MF file is damaged: a point or triangle in it is unreadable.") from None
    return {"objects": objects, "items": items}


def _read_3mf(path: Path) -> tuple[list[tuple[float, float, float]], list[tuple[int, int, int]]]:
    """Every part on the plate, placed where the file puts it. A slicer project (Bambu, Orca, Prusa) keeps its geometry in
    separate ``.model`` files inside the zip and lists the plate as transformed INSTANCES of them; a generator's file is one
    model holding the mesh directly. Both are read. An instance whose placement mirrors it is turned the right way out, and the
    triangle total is checked BEFORE the copies are expanded, so a plate of repeated copies is refused, not built."""
    try:
        with zipfile.ZipFile(path) as z:
            names = [n for n in z.namelist() if n.lower().endswith(".model")]
            if not names:
                raise MeshError("This 3MF file has no model inside it.")
            main = sorted(names, key=lambda n: ("3dmodel" not in n.lower(), n))[0]
            parts: dict[str, dict[str, Any]] = {}

            def part(n: str) -> dict[str, Any]:
                key = n.lstrip("/")
                if key not in parts:
                    match = next((x for x in names if x.lstrip("/") == key), None)
                    if match is None:
                        raise MeshError("This 3MF file is damaged: it refers to a part that is not in the file.")
                    parts[key] = _parse_model_part(z, match)
                return parts[key]

            root = part(main)
            roots: list[tuple[str, str, tuple[float, ...] | None]] = [(main.lstrip("/"), i, m) for i, m in root["items"]]
            if not roots:                                   # no plate listed: every mesh object, as before
                roots = [(main.lstrip("/"), i, None) for i, o in root["objects"].items() if o[0] == "mesh"]
            counts: dict[tuple[str, str], int] = {}

            def count(pn: str, oid: str, depth: int = 0) -> int:
                if depth > 8:
                    raise MeshError("This 3MF file is damaged: its parts are nested inside each other without end.")
                k = (pn, oid)
                if k not in counts:
                    obj = part(pn)["objects"].get(oid)
                    if obj is None:
                        raise MeshError("This 3MF file is damaged: it refers to an object that is not in the file.")
                    counts[k] = len(obj[2]) if obj[0] == "mesh" else sum(count((c[0] or pn).lstrip("/"), c[1], depth + 1)
                                                                          for c in obj[1])
                return counts[k]

            total = sum(count(pn, oid) for pn, oid, _m in roots)
            if total > MAX_TRIANGLES:
                raise _too_many(total)
            w, out = _Weld(), []

            def emit(pn: str, oid: str, mat: tuple[float, ...] | None) -> None:
                obj = part(pn)["objects"][oid]
                if obj[0] == "comps":
                    for cpath, cid, cmat in obj[1]:
                        emit((cpath or pn).lstrip("/"), cid, _compose(cmat, mat))
                    return
                flip = _det(mat) < 0
                ids: list[int] = []
                for x, y, zc in obj[1]:
                    if mat is not None:
                        x, y, zc = (x * mat[0] + y * mat[3] + zc * mat[6] + mat[9],
                                    x * mat[1] + y * mat[4] + zc * mat[7] + mat[10],
                                    x * mat[2] + y * mat[5] + zc * mat[8] + mat[11])
                    ids.append(w.add(x, y, zc))
                try:
                    for a, b, c in obj[2]:
                        if min(a, b, c) < 0:
                            raise IndexError(a)
                        out.append((ids[a], ids[c], ids[b]) if flip else (ids[a], ids[b], ids[c]))
                except IndexError:
                    raise MeshError("This 3MF file is damaged: a triangle in it points at a point that is not there.") from None

            for pn, oid, mat in roots:
                emit(pn, oid, mat)
    except (zipfile.BadZipFile, ET.ParseError, zlib.error, EOFError, RuntimeError):
        raise MeshError("This 3MF file is damaged, so I could not read it.") from None
    return w.pts, out


def read_mesh(path: str | Path, suffix: str | None = None) -> tuple[list[tuple[float, float, float]], list[tuple[int, int, int]]]:
    """``suffix`` says what the file is when its name does not (a download still being staged ends in ``.part``)."""
    p = Path(path)
    kind = (suffix or p.suffix).lower()
    try:
        if kind == ".3mf":
            pts, tris = _read_3mf(p)
        elif kind == ".stl":
            pts, tris = _read_stl(p.read_bytes())
        else:
            raise MeshError(f"I can check STL and 3MF models, not {kind or 'this kind of file'}.")
    except OSError:
        raise MeshError("I could not open the downloaded file to check it.") from None
    # Triangles with a repeated corner have no area and no direction; they are not part of the surface.
    tris = [t for t in tris if t[0] != t[1] and t[1] != t[2] and t[0] != t[2]]
    if not tris:
        raise MeshError("The model has no surface in it.")
    return pts, tris


def measure(pts: list[tuple[float, float, float]], tris: list[tuple[int, int, int]]) -> dict[str, Any]:
    """Every fact the checks need, as plain numbers, so the policy below can be tested without a mesh."""
    xs, ys, zs = zip(*pts)
    lo = (min(xs), min(ys), min(zs))
    hi = (max(xs), max(ys), max(zs))
    vol = 0.0
    parts = []      # (area, nz, centroid z) per triangle
    count: dict[tuple[int, int], int] = {}
    heading: dict[tuple[int, int], int] = {}
    parent = list(range(len(pts)))

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for a, b, c in tris:
        (ax, ay, az), (bx, by, bz), (cx, cy, cz) = pts[a], pts[b], pts[c]
        vol += (ax * (by * cz - bz * cy) - ay * (bx * cz - bz * cx) + az * (bx * cy - by * cx)) / 6.0
        ux, uy, uz, vx, vy, vz = bx - ax, by - ay, bz - az, cx - ax, cy - ay, cz - az
        nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
        ln = math.sqrt(nx * nx + ny * ny + nz * nz)
        parts.append((ln / 2.0, nz / ln if ln > 0 else 0.0, (az + bz + cz) / 3.0))
        for p, q in ((a, b), (b, c), (c, a)):
            k = (p, q) if p < q else (q, p)
            count[k] = count.get(k, 0) + 1
            heading[k] = heading.get(k, 0) + (1 if p < q else -1)
        ra, rb, rc = find(a), find(b), find(c)
        parent[rb] = ra
        parent[find(rc)] = ra
    # The signed volume says which way the windings run: negative means they all point inward, so flip the normals.
    sign = -1.0 if vol < 0 else 1.0
    area = sum(p[0] for p in parts)
    base = sum(p[0] for p in parts if sign * p[1] < -0.99 and p[2] - lo[2] < 0.1)
    over = [p[0] for p in parts if sign * p[1] < OVERHANG_NZ and p[2] - lo[2] > OVERHANG_MIN_HEIGHT_MM]
    pieces = len({find(i) for i in {v for t in tris for v in t}})
    two = [k for k, n in count.items() if n == 2]
    return {
        "triangles": len(tris), "size_mm": [round(hi[i] - lo[i], 3) for i in range(3)],
        "min_mm": [round(v, 3) for v in lo], "max_mm": [round(v, 3) for v in hi],
        "volume_mm3": round(abs(vol), 3), "area_mm2": round(area, 3), "pieces": pieces,
        "edges": len(count), "open_edges": sum(1 for n in count.values() if n == 1),
        "overshared_edges": sum(1 for n in count.values() if n > 2),
        "flipped_edges": sum(1 for k in two if heading[k] != 0),
        "base_area_mm2": round(base, 2), "overhang_area_mm2": round(sum(over), 1)}


def evaluate(m: dict[str, Any], bed: Bed | None) -> dict[str, Any]:
    """-> {"ready": bool, "checks": [...], "summary": sentence}: the CAD engine's shape (cad/checks.py ``evaluate``)."""
    c = checks._c
    mm = checks._mm
    out: list[dict[str, Any]] = []
    bad = m["open_edges"] + m["overshared_edges"]
    if m["volume_mm3"] <= 0:
        out.append(c("solid", FAIL, "The surface does not enclose any space, so there is nothing solid to print."))
    elif bad == 0:
        out.append(c("watertight", PASS, "The surface is sealed, with no holes or doubled edges.", triangles=m["triangles"]))
    elif bad > TORN_SHARE * m["edges"]:
        out.append(c("watertight", FAIL, f"The surface is badly torn: {m['open_edges']:,} open and {m['overshared_edges']:,} "
                     "doubled edges. A slicer cannot tell what is inside, so it will not print as it is.",
                     open_edges=m["open_edges"], overshared_edges=m["overshared_edges"]))
    else:
        out.append(c("watertight", WARN, f"The surface has {m['open_edges']:,} open and {m['overshared_edges']:,} doubled "
                     "edges. A slicer can often patch small gaps like this, but check the preview before you print.",
                     open_edges=m["open_edges"], overshared_edges=m["overshared_edges"]))
    if m["flipped_edges"] and bad == 0:
        out.append(c("facing", WARN, f"Some faces point the wrong way ({m['flipped_edges']:,} edges). Most slicers put "
                     "this right themselves, but it can leave a patch of the print missing.", flipped_edges=m["flipped_edges"]))
    if m["pieces"] != 1:
        out.append(c("one_piece", WARN, f"It is {m['pieces']:,} separate pieces, not one. A piece that floats above the bed "
                     "will not stick, so look for loose bits in the preview.", pieces=m["pieces"]))
    else:
        out.append(c("one_piece", PASS, "It is one piece."))
    size = m["size_mm"]
    if max(size) < SMALL_MM:
        out.append(c("scale", WARN, f"The whole model is only {mm(size[0])} x {mm(size[1])} x {mm(size[2])} mm. Generated "
                     "models do not always come in real-world units, so it probably needs scaling up in the slicer.",
                     size_mm=size))
    out.append(checks.fits_bed(size, bed))
    out.append(c("walls", UNKNOWN, "I cannot measure how thick the thin parts are on a downloaded model, and generated "
                 "models often have fingers, horns or fine detail that is too thin to print. Look for those in the preview "
                 "before you print."))
    base = m["base_area_mm2"]
    if base < checks.MIN_BASE_MM2:
        out.append(c("base", FAIL, f"Only {mm(base)} mm² of it touches the bed in the way it came; it needs at least "
                     f"{mm(checks.MIN_BASE_MM2)} mm² to stay put. It needs a flat cut or a base added before it will print.",
                     base_area_mm2=base))
    else:
        out.append(c("base", PASS, f"{mm(base)} mm² sits flat on the bed.", base_area_mm2=base))
    oh = m["overhang_area_mm2"]
    if oh >= checks.SUPPORT_AREA_MM2:
        out.append(c("overhang", WARN, f"About {mm(oh)} mm² of its surface leans out more than 45 degrees over empty "
                     "space, which will need support material.", overhang_area_mm2=oh))
    else:
        out.append(c("overhang", PASS, "Nothing leans out far enough to need support material."))
    failed = [x for x in out if x["status"] == FAIL]
    warned = [x for x in out if x["status"] == WARN]
    bed_unknown = any(x["check"] == "bed" and x["status"] == UNKNOWN for x in out)
    unmeasured = [x for x in out if x["status"] == UNKNOWN]
    if failed:
        summary = "It will not print as it is: " + " ".join(x["sentence"] for x in failed)
    else:
        summary = ("No problem that would stop it printing was found, but I could not measure everything. "
                   if unmeasured else "No problem that would stop it printing was found. ")
        if warned:
            summary += "Note: " + " ".join(x["sentence"] for x in warned) + " "
        summary += " ".join(x["sentence"] for x in unmeasured)
    return {"ready": not failed and not bed_unknown, "checks": out, "summary": summary.strip()}


def check_file(path: str | Path, bed: Bed | None, suffix: str | None = None) -> dict[str, Any]:
    """Read and judge one file. Raises ``MeshError`` when it cannot be read; the caller says so rather than guessing."""
    pts, tris = read_mesh(path, suffix)
    m = measure(pts, tris)
    out = evaluate(m, bed)
    out["measured"] = {"size_mm": m["size_mm"], "triangles": m["triangles"], "volume_cm3": round(m["volume_mm3"] / 1000, 2)}
    out["bed"] = bed.to_dict() if bed else None
    return out
