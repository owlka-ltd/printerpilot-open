"""Regenerate ``cat_like.3mf``: a SMALL stand-in for the Pocket Cat keychain that keeps the properties that matter.

Run:  python3 make_cat_like.py            (writes cat_like.3mf next to this script; deterministic, byte-identical each run)

What it reproduces from the real MakerWorld file (pp-models/pocketcat/PocketCat.3mf, 22 MB, 1.5 M faces, kept out of git):
  * ONE build object made of TWO parts: a painted body and a separate torus (the key ring), each its own mesh;
  * FOUR filaments (#FFFFFF #F7D959 #000000 #FA7EC2) with per-triangle paint using states 1..4 (state 3 and 4 need the
    two-nibble form '0C' / '1C'), including split triangles ('841' = a 2-way split, extruder 1 and 2);
  * ``source_in_inches`` = 1 on the body, with the 312.06x scale matrix in Metadata/model_settings.config that must NOT be
    applied to the geometry (the real placement is in 3D/3dmodel.model: a component scale and a build-item scale);
  * a build item with two negative scale terms (a half-turn) and a positive determinant;
  * ``Application`` = BambuStudio-02.08.03.66, newer than Orca's command line accepts (exit 232).
It does NOT reproduce the 1.5 M faces. The meshes are a lat/long sphere and a torus, so every number is analytic.
"""
from __future__ import annotations

import json
import math
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "cat_like.3mf"
BODY_R, TORUS_R, TORUS_r = 3.0, 5.0, 1.5
LAT, LON, TU, TV = 12, 16, 24, 12
COLOURS = ["#FFFFFF", "#F7D959", "#000000", "#FA7EC2"]


def _volume(v, t):
    return sum(sum(a * b for a, b in zip(v[i], _cross(v[j], v[k]))) for i, j, k in t) / 6.0


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _outward(v, t):
    return t if _volume(v, t) > 0 else [(a, c, b) for a, b, c in t]


def sphere():
    v = [(0.0, 0.0, BODY_R)]
    for i in range(1, LAT):
        th = math.pi * i / LAT
        for j in range(LON):
            ph = 2 * math.pi * j / LON
            v.append((BODY_R * math.sin(th) * math.cos(ph), BODY_R * math.sin(th) * math.sin(ph), BODY_R * math.cos(th)))
    v.append((0.0, 0.0, -BODY_R))
    south = len(v) - 1
    ring = lambda i, j: 1 + (i - 1) * LON + (j % LON)
    t = [(0, ring(1, j), ring(1, j + 1)) for j in range(LON)]
    for i in range(1, LAT - 1):
        for j in range(LON):
            t += [(ring(i, j), ring(i + 1, j), ring(i + 1, j + 1)), (ring(i, j), ring(i + 1, j + 1), ring(i, j + 1))]
    t += [(south, ring(LAT - 1, j + 1), ring(LAT - 1, j)) for j in range(LON)]
    return v, _outward(v, t)


def torus():
    v = []
    for i in range(TU):
        u = 2 * math.pi * i / TU
        for j in range(TV):
            w = 2 * math.pi * j / TV
            v.append(((TORUS_R + TORUS_r * math.cos(w)) * math.cos(u), (TORUS_R + TORUS_r * math.cos(w)) * math.sin(u), TORUS_r * math.sin(w)))
    ix = lambda i, j: (i % TU) * TV + (j % TV)
    t = []
    for i in range(TU):
        for j in range(TV):
            t += [(ix(i, j), ix(i + 1, j), ix(i + 1, j + 1)), (ix(i, j), ix(i + 1, j + 1), ix(i, j + 1))]
    return v, _outward(v, t)


def mesh_xml(v, t, paint=None):
    vx = "".join(f'     <vertex x="{x:.8g}" y="{y:.8g}" z="{z:.8g}"/>\n' for x, y, z in v)
    tx = ""
    for n, (a, b, c) in enumerate(t):
        p = f' paint_color="{paint[n]}"' if paint and paint[n] else ""
        tx += f'     <triangle v1="{a}" v2="{b}" v3="{c}"{p}/>\n'
    return f"   <mesh>\n    <vertices>\n{vx}    </vertices>\n    <triangles>\n{tx}    </triangles>\n   </mesh>\n"


def body_paint(t):
    """Longitude sectors painted extruder 1, 2, 3, 4 (so '4' '8' '0C' '1C'); two triangles are split ('841')."""
    codes = ["4", "8", "0C", "1C"]
    out = []
    for n in range(len(t)):
        out.append(codes[(n * 4) // len(t)])
    out[0] = "841"
    out[len(t) // 2] = "841"
    return out


def build() -> bytes:
    sv, st = sphere()
    tv, tt = torus()
    paint = body_paint(st)
    NS = 'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" xmlns:BambuStudio="http://schemas.bambulab.com/package/2021" xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06" requiredextensions="p"'
    obj_model = (f'<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" xml:lang="en-US" {NS}>\n <resources>\n'
                 f'  <object id="1" type="model">\n{mesh_xml(sv, st, paint)}  </object>\n'
                 f'  <object id="2" type="model">\n{mesh_xml(tv, tt)}  </object>\n </resources>\n <build/>\n</model>\n')
    main = (f'<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" xml:lang="en-US" {NS}>\n'
            ' <metadata name="Application">BambuStudio-02.08.03.66</metadata>\n <metadata name="Title">KITTY-LIKE FIXTURE</metadata>\n'
            ' <resources>\n  <object id="3" type="model">\n   <components>\n'
            '    <component p:path="/3D/Objects/object_1.model" objectid="1" transform="4.2030132 0 0 0 4.2030132 0 0 0 4.2030132 0 0 0"/>\n'
            '    <component p:path="/3D/Objects/object_1.model" objectid="2" transform="0.75 0 0 0 0 0.75 0 -0.75 0 2.5 0 14"/>\n'
            '   </components>\n  </object>\n </resources>\n <build>\n'
            '  <item objectid="3" transform="-0.583333334 -7.143773e-17 0 7.143773e-17 -0.583333334 0 0 0 0.583333334 128 128 35" printable="1"/>\n'
            ' </build>\n</model>\n')
    cfg = ('<?xml version="1.0" encoding="UTF-8"?>\n<config>\n  <object id="3">\n    <metadata key="name" value="cat_like.stl"/>\n'
           '    <metadata key="extruder" value="1"/>\n'
           '    <part id="1" subtype="normal_part">\n      <metadata key="name" value="cat_like.stl"/>\n'
           '      <metadata key="matrix" value="312.06352954623316 0 0 0 0 312.06352954623316 0 0 0 0 312.06352954623316 0 0 0 0 1"/>\n'
           '      <metadata key="source_in_inches" value="1"/>\n'
           f'      <mesh_stat face_count="{len(st)}"/>\n    </part>\n'
           '    <part id="2" subtype="normal_part">\n      <metadata key="name" value="Generic-Torus"/>\n'
           '      <metadata key="extruder" value="1"/>\n'
           f'      <mesh_stat face_count="{len(tt)}"/>\n    </part>\n  </object>\n</config>\n')
    proj = json.dumps({"filament_colour": COLOURS, "filament_type": ["PLA"] * 4, "printer_model": "Bambu Lab A1"}, indent=4)
    files = [("[Content_Types].xml", "<Types/>"), ("3D/3dmodel.model", main), ("3D/Objects/object_1.model", obj_model),
             ("Metadata/model_settings.config", cfg), ("Metadata/project_settings.config", proj)]
    import io
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files:
            zi = zipfile.ZipInfo(name, date_time=(2026, 10, 16, 0, 0, 0))     # fixed stamp: the output is reproducible
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.create_system = 3     # zipfile defaults this to 0 on Windows and 3 elsewhere; pinned so the bytes match everywhere
            z.writestr(zi, data)
    return buf.getvalue()


if __name__ == "__main__":
    OUT.write_bytes(build())
    print(f"wrote {OUT} ({OUT.stat().st_size} bytes)", file=sys.stderr)
