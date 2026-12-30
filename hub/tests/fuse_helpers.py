"""Builders for the fuse tests: small 3MF files shaped like a MakerWorld/Bambu download, with every number chosen so a
test can say what the right answer is. No slicer, no printer, no kernel needed to BUILD them.

``pixel_object`` is the shape that snapped for us: N little pieces of one colour standing side by side, ``gap`` mm apart,
one piece per component, each part carrying its own extruder in ``Metadata/model_settings.config``.
"""
from __future__ import annotations

import math
import zipfile
from pathlib import Path

NS = ('xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
      'xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06" requiredextensions="p"')


def box(x0, y0, z0, x1, y1, z1):
    """A closed, outward-wound box: (verts, tris)."""
    v = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    t = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6),
         (3, 0, 4), (3, 4, 7)]
    return v, t


def diamond(cx, cy, r, z0, z1):
    """A square turned 45 degrees (a pixel as the paddle's are): corners at +-r on both axes."""
    v = [(cx - r, cy, z0), (cx, cy - r, z0), (cx + r, cy, z0), (cx, cy + r, z0),
         (cx - r, cy, z1), (cx, cy - r, z1), (cx + r, cy, z1), (cx, cy + r, z1)]
    t = [(0, 3, 2), (0, 2, 1), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6),
         (3, 0, 4), (3, 4, 7)]
    return v, t


def mesh_xml(oid, v, t):
    vx = "".join(f'    <vertex x="{x}" y="{y}" z="{z}"/>\n' for x, y, z in v)
    tr = "".join(f'    <triangle v1="{a}" v2="{b}" v3="{c}"/>\n' for a, b, c in t)
    return f'  <object id="{oid}" type="model">\n   <mesh>\n    <vertices>\n{vx}    </vertices>\n    <triangles>\n{tr}    </triangles>\n   </mesh>\n  </object>\n'


def write_bambu_3mf(path: Path, objects, *, scale=1.0, copies=1, settings_extra="", palette=None, app="BambuStudio-02.08.03.66"):
    """``objects``: list of dicts {id, name, parts: [{mesh: (v, t), extruder: int|None, subtype: str, name: str}]}.
    Each part becomes one component whose mesh lives in ``3D/Objects/object_1.model`` (the production layout), and one
    ``<part>`` in model_settings.config, whose id equals the component's object id (the layout real files use).
    ``copies`` repeats each object as separate build items."""
    sub = ""
    comps = ""
    nxt = 1
    out_objs = ""
    parts_cfg = ""
    for o in objects:
        comp_xml = ""
        part_xml = ""
        for p in o["parts"]:
            sub += mesh_xml(nxt, *p["mesh"])
            comp_xml += (f'    <component p:path="/3D/Objects/object_1.model" objectid="{nxt}" '
                         f'p:UUID="0000{nxt:04d}-b206-40ff-9872-83e8017abed1"/>\n')
            ex = f'      <metadata key="extruder" value="{p["extruder"]}"/>\n' if p.get("extruder") is not None else ""
            part_xml += (f'    <part id="{nxt}" subtype="{p.get("subtype", "normal_part")}">\n'
                         f'      <metadata key="name" value="{p.get("name", "part " + str(nxt))}"/>\n{ex}    </part>\n')
            nxt += 1
        out_objs += (f'  <object id="{o["id"]}" p:UUID="0000{int(o["id"]):04d}-61cb-4c03-9d28-80fed5dfa1dc" type="model">\n'
                     f'   <components>\n{comp_xml}   </components>\n  </object>\n')
        parts_cfg += (f'  <object id="{o["id"]}">\n    <metadata key="name" value="{o.get("name", "model")}"/>\n'
                      f'    <metadata key="extruder" value="1"/>\n{part_xml}  </object>\n')
    items = "".join(f'  <item objectid="{o["id"]}" transform="{scale} 0 0 0 {scale} 0 0 0 1 100 100 0" printable="1"/>\n'
                    for o in objects for _ in range(copies))
    root = (f'<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" {NS}>\n'
            f' <metadata name="Application">{app}</metadata>\n <resources>\n{out_objs} </resources>\n <build>\n{items} </build>\n</model>\n')
    sub_model = f'<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" {NS}>\n <resources>\n{sub} </resources>\n <build/>\n</model>\n'
    cfg = f'<?xml version="1.0" encoding="UTF-8"?>\n<config>\n{parts_cfg}{settings_extra}</config>\n'
    import json
    proj = json.dumps({"filament_colour": palette or ["#FFFFFF"] * 12, "xy_contour_compensation": "0", "xy_hole_compensation": "0.25"})
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="model" ContentType="x"/></Types>')
        z.writestr("_rels/.rels", '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Target="/3D/3dmodel.model" Id="rel-1" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')
        z.writestr("3D/3dmodel.model", root)
        z.writestr("3D/Objects/object_1.model", sub_model)
        z.writestr("3D/_rels/3dmodel.model.rels", '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Target="/3D/Objects/object_1.model" Id="rel-1" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')
        z.writestr("Metadata/model_settings.config", cfg)
        z.writestr("Metadata/project_settings.config", proj)
    return path


def write_plain_3mf(path: Path, meshes_by_object, unit="millimeter"):
    """A 3MF with no Bambu settings at all: ``meshes_by_object`` is a list of lists of (v, t) shells; each inner list
    is ONE mesh object (its shells are merged into a single mesh)."""
    objs = ""
    items = ""
    for n, shells in enumerate(meshes_by_object, 1):
        v, t = [], []
        for sv, st in shells:
            base = len(v)
            v += sv
            t += [(a + base, b + base, c + base) for a, b, c in st]
        objs += mesh_xml(n, v, t)
        items += f'  <item objectid="{n}"/>\n'
    root = (f'<?xml version="1.0" encoding="UTF-8"?>\n<model unit="{unit}" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">\n'
            f' <resources>\n{objs} </resources>\n <build>\n{items} </build>\n</model>\n')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="model" ContentType="x"/></Types>')
        z.writestr("_rels/.rels", '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Target="/3D/3dmodel.model" Id="rel-1" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')
        z.writestr("3D/3dmodel.model", root)
    return path


def row_of_boxes(n, size=4.0, gap=0.3, z0=0.0, z1=1.0, y0=0.0, x0=0.0):
    """``n`` boxes side by side along x with ``gap`` mm between them."""
    return [box(x0 + i * (size + gap), y0, z0, x0 + i * (size + gap) + size, y0 + size, z1) for i in range(n)]


def stl_bytes(shells):
    import struct
    tris = []
    for v, t in shells:
        tris += [(v[a], v[b], v[c]) for a, b, c in t]
    data = bytearray(80) + struct.pack("<I", len(tris))
    for a, b, c in tris:
        data += struct.pack("<12fH", 0, 0, 0, *a, *b, *c, 0)
    return bytes(data)


def gcode(layers):
    """Sliced-file text: ``layers`` is a list of lists of (kind, [(x0, y0, x1, y1), ...]) extrusion runs."""
    out = ["M83"]
    for n, runs in enumerate(layers):
        out.append(";LAYER_CHANGE")
        out.append(f";Z:{0.2 * (n + 1):.2f}")
        for kind, segs in runs:
            out.append(f";TYPE:{kind}")
            for x0, y0, x1, y1 in segs:
                out.append(f"G1 X{x0} Y{y0} F6000")
                out.append(f"G1 X{x1} Y{y1} E0.5")
    return "\n".join(out) + "\n"


def square_loop(x, y, s):
    """The four walls of a square, as extruding segments."""
    return [(x, y, x + s, y), (x + s, y, x + s, y + s), (x + s, y + s, x, y + s), (x, y + s, x, y)]
