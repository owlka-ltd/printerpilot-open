"""Split a model into its separate PIECES, each its own object, in ONE new 3MF.

    r = split(load_model("plate of parts.stl"))       # 6 loose pieces in one STL
    save_split_3mf(r, "plate of parts (split).3mf")   # one 3MF holding 6 objects, each standing on the bed where it was

WHAT A PIECE IS. Triangles that share a corner belong to the same piece; corners at exactly the same place count as shared
(an STL repeats every corner, and a 3MF may). A part with several loose shells, a "plate" STL of six parts, or a STEP
assembly converted to one STL, comes apart into one object per shell. A part that is already one piece stays one object, so
a 15-part 3MF becomes 15 objects that can be moved, turned and arranged separately. Modifiers, negative parts and supports
belong to an object rather than being something to print, so they are left out, and that is said in ``warnings``.

WHY ONE 3MF WITH SEVERAL OBJECTS, NOT SEVERAL LIBRARY MODELS. The pieces of one download belong together: one Library entry
keeps them together and keeps the Library from filling with "piece 1".."piece 40". A slicer opens a 3MF of several objects
as separate objects it can arrange, turn and assign colours to one by one, which is what splitting is for, and every slicer
reads a 3MF. Several STL entries would lose the colours and scatter the set.

WHAT IS KEPT. Each object keeps its part's name ("Body", or "Body piece 2" when the part came apart), its extruder, and every
triangle's paint text exactly as the file had it (a triangle painted one colour, or brushed with several). The source 3MF's
slicer settings file is copied in so its filament colours come along. Each piece stays where it was across the bed and is
lowered onto it, because a separate object floating in the air cannot print.

WHAT IS NOT KEPT. Everything else the source 3MF carried (its plate layout, per-object slicer settings, its own pictures: a
new one is drawn). The file is written fresh; it is NOT the source file with edits, which is why this is the one verb that
does not go through ``model_edit.save_3mf``. It was NOT opened in a slicer; ``model_import`` reads it back and that is what
the route reports.

THREAT MODEL: honest mistakes (a model that is already one piece, a model of thousands of crumbs). Not a hostile file.
Standard library only, like the other verbs.
"""
from __future__ import annotations

import math
import zipfile
from dataclasses import dataclass, field
from html import escape
from pathlib import Path
from typing import Any

from array import array

from . import model_import as mi
from . import model_preview as mp
from .model_edit import ModelEditError, _encode_state
from .model_import import LoadedModel

MAX_PIECES = 256


@dataclass
class Piece:
    name: str
    extruder: int | None
    vertices: array                 # 'd', the piece's own frame: its footprint's middle at x = y = 0, its lowest point at z = 0
    triangles: array                # 'I'
    codes: list[bytes]              # paint text per triangle (b"" for unpainted)
    at: tuple[float, float]         # where the piece's middle stands on the plate


@dataclass
class SplitResult:
    original: LoadedModel
    model: LoadedModel
    pieces: list[Piece]
    warnings: list[str] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        return {"op": "split", "pieces": len(self.pieces), "objects": [p.name for p in self.pieces], "warnings": list(self.warnings)}


def _find(parent: list[int], i: int) -> int:
    while parent[i] != i:
        parent[i] = parent[parent[i]]
        i = parent[i]
    return i


def split(source: Any) -> SplitResult:
    """Every printing part's separate pieces. Raises ``ModelEditError`` for a model that is already one piece."""
    original, model = getattr(source, "original", source), getattr(source, "model", source)
    pieces: list[Piece] = []
    left_out = [p.name for p in model.parts if not (p.role == "normal_part" and p.printable)]
    for p in model.parts:
        if not (p.role == "normal_part" and p.printable):
            continue
        mesh = p.mesh
        m = p.matrix("plate")
        flip = mi._det(m) < 0
        if flip and mesh.split_paint:
            raise ModelEditError(f"{p.name} is mirrored in the file and has colours brushed onto it in fine detail, which cannot be "
                                 "written out the right way round, so the model was not split. Split it in your slicer instead.")
        vs, tr = mesh.vertices, mesh.triangles
        nv, nt = len(vs) // 3, len(tr) // 3
        weld: dict[tuple[float, float, float], int] = {}
        wid = [weld.setdefault((vs[3 * i], vs[3 * i + 1], vs[3 * i + 2]), len(weld)) for i in range(nv)]
        parent = list(range(len(weld)))
        for t in range(nt):
            a, b, c = _find(parent, wid[tr[3 * t]]), _find(parent, wid[tr[3 * t + 1]]), _find(parent, wid[tr[3 * t + 2]])
            parent[b] = a
            parent[_find(parent, c)] = a
        groups: dict[int, list[int]] = {}
        for t in range(nt):
            groups.setdefault(_find(parent, wid[tr[3 * t]]), []).append(t)
        if len(pieces) + len(groups) > MAX_PIECES:
            raise ModelEditError(f"This model comes apart into more than {MAX_PIECES} separate pieces, which is more than is useful "
                                 "as separate objects (it is usually loose crumbs in a scanned or sculpted model), so it was not split.")
        many = len(groups) > 1
        for k, tris in enumerate(groups.values(), 1):
            used: dict[int, int] = {}
            local_t = array("I")
            codes: list[bytes] = []
            for t in tris:
                corners = [tr[3 * t], tr[3 * t + 2], tr[3 * t + 1]] if flip else [tr[3 * t], tr[3 * t + 1], tr[3 * t + 2]]
                for v in corners:
                    local_t.append(used.setdefault(v, len(used)))
                st = mesh.paint[t]
                if st == 255:
                    code = mesh.split_code.get(t)
                    if code is None:
                        raise ModelEditError(f"The brushed colours of {p.name} could not be carried into its pieces, so the model was "
                                             "not split.")
                    codes.append(code.encode())
                else:
                    codes.append(_encode_state(st))
            world = [mi._apply(m, vs[3 * v], vs[3 * v + 1], vs[3 * v + 2]) for v in used]
            lo = [min(q[i] for q in world) for i in range(3)]
            hi = [max(q[i] for q in world) for i in range(3)]
            cx, cy = (lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2
            loc = array("d")
            for q in world:
                loc.extend((q[0] - cx, q[1] - cy, q[2] - lo[2]))
            pieces.append(Piece(f"{p.name} piece {k}" if many else p.name, p.extruder, loc, local_t, codes, (cx, cy)))
    if len(pieces) < 2:
        raise ModelEditError("This model is already one piece, so there is nothing to split it into.")
    warnings = []
    if left_out:
        warnings.append(f"{len(left_out)} modifier, support or non-printing part(s) were left out ({', '.join(left_out[:5])}"
                        f"{', ...' if len(left_out) > 5 else ''}); they belong to an object rather than being pieces to print.")
    if _overlapping(pieces):
        warnings.append("Some pieces sit over one another on the bed now that each stands on it; use Arrange in your slicer to "
                        "spread them out before printing.")
    return SplitResult(original, model, pieces, warnings)


def _overlapping(pieces: list[Piece]) -> bool:
    boxes = []
    for p in pieces:
        xs, ys = p.vertices[0::3], p.vertices[1::3]
        boxes.append((min(xs) + p.at[0], max(xs) + p.at[0], min(ys) + p.at[1], max(ys) + p.at[1]))
    return any(a[0] < b[1] and b[0] < a[1] and a[2] < b[3] and b[2] < a[3]
               for i, a in enumerate(boxes) for b in boxes[i + 1:])


_CT = ('<?xml version="1.0" encoding="UTF-8"?>\n<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
       '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
       '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
       '<Default Extension="png" ContentType="image/png"/><Default Extension="config" ContentType="text/xml"/></Types>\n')
_RELS = ('<?xml version="1.0" encoding="UTF-8"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
         '<Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>'
         '</Relationships>\n')


def _num(x: float) -> str:
    return repr(x + 0.0)


def save_split_3mf(result: SplitResult, dest: str | Path) -> dict[str, Any]:
    """Write the pieces as one new 3MF, one object per piece. -> {"written": dest, "objects": n}."""
    dst = Path(dest)
    if Path(result.original.path).resolve() == dst.resolve():
        raise ModelEditError("Save the split to a new file; the original is never overwritten.")
    out = ['<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" xml:lang="en-US" '
           'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">\n'
           ' <metadata name="Application">PrinterPilot</metadata>\n <resources>\n']
    for i, p in enumerate(result.pieces, 1):
        out.append(f'  <object id="{i}" type="model" name="{escape(p.name)}">\n   <mesh>\n    <vertices>\n')
        v = p.vertices
        out.extend(f'     <vertex x="{_num(v[j])}" y="{_num(v[j + 1])}" z="{_num(v[j + 2])}"/>\n' for j in range(0, len(v), 3))
        out.append('    </vertices>\n    <triangles>\n')
        t = p.triangles
        for j in range(len(t) // 3):
            code = p.codes[j].decode()
            paint = f' paint_color="{code}"' if code else ""
            out.append(f'     <triangle v1="{t[3 * j]}" v2="{t[3 * j + 1]}" v3="{t[3 * j + 2]}"{paint}/>\n')
        out.append('    </triangles>\n   </mesh>\n  </object>\n')
    out.append(' </resources>\n <build>\n')
    for i, p in enumerate(result.pieces, 1):
        out.append(f'  <item objectid="{i}" transform="1 0 0 0 1 0 0 0 1 {_num(p.at[0])} {_num(p.at[1])} 0"/>\n')
    out.append(' </build>\n</model>\n')
    cfg = ['<?xml version="1.0" encoding="UTF-8"?>\n<config>\n']
    for i, p in enumerate(result.pieces, 1):
        ext = f'<metadata key="extruder" value="{p.extruder}"/>' if p.extruder else ""
        cfg.append(f'  <object id="{i}">\n    <metadata key="name" value="{escape(p.name)}"/>{ext}\n'
                   f'    <part id="{i}" subtype="normal_part">\n      <metadata key="name" value="{escape(p.name)}"/>{ext}\n'
                   f'      <mesh_stat face_count="{len(p.triangles) // 3}"/>\n    </part>\n  </object>\n')
    cfg.append('</config>\n')
    project = None
    if result.original.kind == "3mf":
        with zipfile.ZipFile(result.original.path) as z:
            if "Metadata/project_settings.config" in z.namelist():
                project = z.read("Metadata/project_settings.config")
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", _CT)
        z.writestr("_rels/.rels", _RELS)
        z.writestr("3D/3dmodel.model", "".join(out))
        z.writestr("Metadata/model_settings.config", "".join(cfg))
        if project is not None:
            z.writestr("Metadata/project_settings.config", project)
    # the picture is drawn from the file as WRITTEN, read back, so it shows what a slicer will be given
    written = mi.load_model(dst)
    layers = mp.render_layers(written, "iso", 256, 256)
    png = mp.encode_png(layers["lit"], 256, 256, None)
    with zipfile.ZipFile(dst, "a", zipfile.ZIP_DEFLATED) as z:
        z.writestr("Metadata/plate_1.png", png)
        z.writestr("Auxiliaries/.thumbnails/thumbnail_3mf.png", png)
    return {"written": str(dst), "objects": len(result.pieces)}
