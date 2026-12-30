"""3MF colour for the phone's preview: `preview3mf.py` and `POST /v1/preview/3mf`.

WHY THIS EXISTS: Model I/O cannot read 3MF at all (`MDLAsset.canImportFileExtension("3mf")` is false,
measured), so the hub parses the file and hands the phone geometry plus the colour of each part.

FIXTURES, and which are real:
  * REAL, committed: `fixtures/makerworld_h2c_reduced.3mf`, a MakerWorld download from Bambu Studio 02.05.00.66
    reduced to a painted cube (per-triangle `paint_color` "4" / "8", a nine-colour `filament_colour` palette).
  * REAL, read from the OrcaSlicer install when present (the tests say so when it is not, they do not pass
    silently): `calib/pressure_advance/auto_pa_line_dual.3mf` (eight objects, each its own filament via
    `extruder`, plus modifier parts that must not be drawn) and `calib/filament_flow/flowrate-test-pass1.3mf`
    (core `colorgroup` + object `pid`, one colour throughout).
  * CONSTRUCTED here (built by `make_3mf` below, not downloaded): basematerials, per-triangle colorgroup, Bambu
    extruder without paint, split-triangle paint, a colourless file, a one-colour file, a translated and an
    inch-unit file. Each is a minimal valid package; none claims to be a slicer export.

Every assertion is on a COLOUR or a COUNT that comes out, never on "it did not raise".
"""
import base64
import json
import struct
import time
import zipfile
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.executor import Executor
from printerpilot_hub.manager import Manager
from printerpilot_hub.preview3mf import PreviewError, build_preview, paint_state, read_triangles
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app

MAKERWORLD = Path(__file__).parent / "fixtures" / "makerworld_h2c_reduced.3mf"
ORCA = Path("/Applications/OrcaSlicer.app/Contents/Resources/calib")
NS = ('xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
      'xmlns:m="http://schemas.microsoft.com/3dmanufacturing/material/2015/02" '
      'xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06"')

# A unit cube: 8 vertices, 12 triangles (two per face).
CUBE_V = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)]
CUBE_T = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
          (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]


def mesh_xml(oid, attrs="", tri_attrs=None, otype="model", scale=1.0):
    verts = "".join(f'<vertex x="{x * scale}" y="{y * scale}" z="{z * scale}"/>' for x, y, z in CUBE_V)
    tris = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}" {(tri_attrs or {}).get(i, "")}/>'
                   for i, (a, b, c) in enumerate(CUBE_T))
    return (f'<object id="{oid}" type="{otype}" {attrs}><mesh><vertices>{verts}</vertices>'
            f'<triangles>{tris}</triangles></mesh></object>')


def make_3mf(path, resources, build, unit="millimeter", extra=None):
    """A minimal 3MF at ``path``. ``resources`` is raw XML for <resources>, ``build`` for <build>, ``extra`` a
    {zip name: text} for Metadata/*.config."""
    model = (f'<?xml version="1.0" encoding="UTF-8"?><model unit="{unit}" {NS}><resources>{resources}</resources>'
             f'<build>{build}</build></model>')
    rels = ('<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Target="/3D/3dmodel.model" Id="rel-1" '
            'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("_rels/.rels", rels)
        z.writestr("3D/3dmodel.model", model)
        for name, text in (extra or {}).items():
            z.writestr(name, text)
    return path


def colours_by_triangle(path):
    return [t[3] for t in read_triangles(path)]


# ---------------------------------------------------------------------------------------------------------------
# The paint code. Mutation: read the nibbles from the front, or drop the "extended state" nibble -> red.
@pytest.mark.parametrize("code,state", [("4", 1), ("8", 2), ("0C", 3), ("1C", 4), ("5C", 8), ("9C", 12), ("0", 0)])
def test_paint_code_names_the_filament(code, state):
    assert paint_state(code) == state


def test_a_split_triangle_takes_the_colour_covering_most_of_it():
    # read from the END: 3 = split into four children; then children 4,4,4,8 -> filament 1 covers three quarters.
    assert paint_state("84443") == 1
    # two of four children each: a tie goes to the lower filament, deterministically.
    assert paint_state("88443") == 1


@pytest.mark.parametrize("junk", ["", "ZZ", "3", "33"])
def test_unreadable_paint_is_ignored_not_guessed(junk):
    assert paint_state(junk) is None


# ---------------------------------------------------------------------------------------------------------------
# REAL multi-colour files
def test_real_makerworld_file_comes_out_in_its_two_filament_colours():
    """The painted cube alternates filament 1 (#FFFFFF) and filament 2 (#000000) triangle by triangle."""
    cols = colours_by_triangle(MAKERWORLD)
    assert cols == ["#FFFFFF", "#000000"] * 6
    r = build_preview(MAKERWORLD)
    assert r["coloured"] is True
    assert r["colours"] == ["#000000", "#FFFFFF"]
    assert {p["colour"]: p["triangle_count"] for p in r["parts"]} == {"#FFFFFF": 6, "#000000": 6}


@pytest.mark.skipif(not (ORCA / "pressure_advance/auto_pa_line_dual.3mf").exists(), reason="OrcaSlicer is not installed here")
def test_real_orca_dual_file_uses_each_objects_extruder_and_skips_modifiers():
    """Eight cubes, one per extruder 1-8, taken from that file's own `filament_colour`. Each object also carries a
    modifier part (12 triangles); drawing those would make 192 triangles, not 96."""
    r = build_preview(ORCA / "pressure_advance/auto_pa_line_dual.3mf")
    assert r["triangle_count"] == 96
    assert r["coloured"] is True
    assert r["colours"] == sorted(["#0080C0", "#7C4B00", "#800080", "#400040", "#FFFF00", "#FF0000", "#0000FF", "#00FFFF"])
    assert all(p["triangle_count"] == 12 for p in r["parts"])


@pytest.mark.skipif(not (ORCA / "filament_flow/flowrate-test-pass1.3mf").exists(), reason="OrcaSlicer is not installed here")
def test_real_orca_one_colour_file_stays_plain():
    """Nine objects, each `pid`/`pindex` to a colorgroup, all #F6F6F3: one look, so no colour is reported."""
    r = build_preview(ORCA / "filament_flow/flowrate-test-pass1.3mf")
    assert r["coloured"] is False and r["colours"] == []
    assert [p["colour"] for p in r["parts"]] == [None]
    assert r["triangle_count"] == 7136


# ---------------------------------------------------------------------------------------------------------------
# CONSTRUCTED: each colour route on its own
def test_basematerials_by_object(tmp_path):
    res = ('<basematerials id="1"><base name="r" displaycolor="#FF0000FF"/><base name="b" displaycolor="#0000FF"/></basematerials>'
           + mesh_xml(2, 'pid="1" pindex="0"') + mesh_xml(3, 'pid="1" pindex="1"'))
    p = make_3mf(tmp_path / "a.3mf", res, '<item objectid="2"/><item objectid="3" transform="1 0 0 0 1 0 0 0 1 5 0 0"/>')
    r = build_preview(p)
    assert r["coloured"] and r["colours"] == ["#0000FF", "#FF0000"]      # alpha dropped, upper-cased
    assert {x["colour"]: x["triangle_count"] for x in r["parts"]} == {"#FF0000": 12, "#0000FF": 12}


def test_colorgroup_per_triangle_beats_the_objects_colour(tmp_path):
    res = ('<m:colorgroup id="7"><m:color color="#00FF00"/><m:color color="#FFFF00"/></m:colorgroup>'
           + mesh_xml(2, 'pid="7" pindex="0"', {0: 'pid="7" p1="1"', 1: 'pid="7" p1="1"'}))
    p = make_3mf(tmp_path / "b.3mf", res, '<item objectid="2"/>')
    cols = colours_by_triangle(p)
    assert cols[:2] == ["#FFFF00", "#FFFF00"] and cols[2:] == ["#00FF00"] * 10


def test_bambu_extruder_colours_objects_without_any_paint(tmp_path):
    res = mesh_xml(2) + mesh_xml(3)
    cfg = ('<config><object id="2"><metadata key="extruder" value="1"/></object>'
           '<object id="3"><metadata key="extruder" value="2"/></object></config>')
    proj = json.dumps({"filament_colour": ["#111111", "#EEEEEE"]})
    p = make_3mf(tmp_path / "c.3mf", res, '<item objectid="2"/><item objectid="3"/>',
                 extra={"Metadata/model_settings.config": cfg, "Metadata/project_settings.config": proj})
    r = build_preview(p)
    assert {x["colour"]: x["triangle_count"] for x in r["parts"]} == {"#111111": 12, "#EEEEEE": 12}


def test_paint_beats_the_extruder_and_unpainted_triangles_take_the_extruder(tmp_path):
    res = mesh_xml(2, tri_attrs={0: 'paint_color="8"'})        # filament 2 on one triangle
    cfg = '<config><object id="2"><metadata key="extruder" value="1"/></object></config>'
    proj = json.dumps({"filament_colour": ["#111111", "#EEEEEE"]})
    p = make_3mf(tmp_path / "d.3mf", res, '<item objectid="2"/>',
                 extra={"Metadata/model_settings.config": cfg, "Metadata/project_settings.config": proj})
    cols = colours_by_triangle(p)
    assert cols[0] == "#EEEEEE" and cols[1:] == ["#111111"] * 11


def test_a_modifier_part_is_not_drawn(tmp_path):
    comp = ('<object id="9" type="model"><components><component objectid="1"/><component objectid="2"/></components></object>')
    res = mesh_xml(1) + mesh_xml(2, otype="other") + comp
    cfg = ('<config><object id="9"><part id="1" subtype="normal_part"/>'
           '<part id="2" subtype="modifier_part"/></object></config>')
    p = make_3mf(tmp_path / "e.3mf", res, '<item objectid="9"/>', extra={"Metadata/model_settings.config": cfg})
    assert len(read_triangles(p)) == 12


def test_a_core_non_model_object_is_not_drawn_without_any_bambu_config(tmp_path):
    comp = '<object id="9"><components><component objectid="1"/><component objectid="2"/></components></object>'
    p = make_3mf(tmp_path / "e1.3mf", mesh_xml(1) + mesh_xml(2, otype="solidsupport") + comp, '<item objectid="9"/>')
    assert len(read_triangles(p)) == 12


def test_a_bambu_modifier_subtype_is_skipped_even_if_typed_model(tmp_path):
    comp = '<object id="9"><components><component objectid="1"/><component objectid="2"/></components></object>'
    res = mesh_xml(1) + mesh_xml(2) + comp
    cfg = '<config><object id="9"><part id="1"/><part id="2" subtype="negative_part"/></object></config>'
    p = make_3mf(tmp_path / "e2.3mf", res, '<item objectid="9"/>', extra={"Metadata/model_settings.config": cfg})
    assert len(read_triangles(p)) == 12


def test_build_transform_and_unit_place_the_geometry(tmp_path):
    res = mesh_xml(2)
    p = make_3mf(tmp_path / "f.3mf", res, '<item objectid="2" transform="1 0 0 0 1 0 0 0 1 10 20 30"/>', unit="inch")
    r = build_preview(p)
    # a 1 inch cube whose corner is at (10,20,30) inches
    assert r["bounds"]["min"] == pytest.approx([254.0, 508.0, 762.0], abs=1e-3)
    assert r["bounds"]["max"] == pytest.approx([279.4, 533.4, 787.4], abs=1e-3)


def test_component_transform_composes_with_the_build_transform(tmp_path):
    res = mesh_xml(1) + '<object id="2"><components><component objectid="1" transform="2 0 0 0 2 0 0 0 2 0 0 0"/></components></object>'
    p = make_3mf(tmp_path / "g.3mf", res, '<item objectid="2" transform="1 0 0 0 1 0 0 0 1 100 0 0"/>')
    r = build_preview(p)
    assert r["bounds"]["min"][0] == pytest.approx(100.0) and r["bounds"]["max"][0] == pytest.approx(102.0)


# ---------------------------------------------------------------------------------------------------------------
# CONSTRUCTED: the files that must stay plain
def test_colourless_file_is_plain(tmp_path):
    p = make_3mf(tmp_path / "h.3mf", mesh_xml(2), '<item objectid="2"/>')
    r = build_preview(p)
    assert r["coloured"] is False and r["colours"] == []
    assert [x["colour"] for x in r["parts"]] == [None] and r["triangle_count"] == 12


def test_single_colour_file_is_plain(tmp_path):
    res = '<basematerials id="1"><base name="r" displaycolor="#FF0000"/></basematerials>' + mesh_xml(2, 'pid="1" pindex="0"')
    r = build_preview(make_3mf(tmp_path / "i.3mf", res, '<item objectid="2"/>'))
    assert r["coloured"] is False and [x["colour"] for x in r["parts"]] == [None]


def test_one_filament_bambu_file_does_not_turn_up_in_filament_ones_colour(tmp_path):
    cfg = '<config><object id="2"><metadata key="extruder" value="1"/></object></config>'
    proj = json.dumps({"filament_colour": ["#FFFFFF", "#000000"]})
    p = make_3mf(tmp_path / "j.3mf", mesh_xml(2), '<item objectid="2"/>',
                 extra={"Metadata/model_settings.config": cfg, "Metadata/project_settings.config": proj})
    r = build_preview(p)
    assert r["coloured"] is False and [x["colour"] for x in r["parts"]] == [None]


def test_coloured_and_uncoloured_triangles_together_count_as_two_looks(tmp_path):
    p = make_3mf(tmp_path / "k.3mf",
                 '<basematerials id="1"><base name="r" displaycolor="#FF0000"/></basematerials>'
                 + mesh_xml(2, tri_attrs={0: 'pid="1" p1="0"'}), '<item objectid="2"/>')
    r = build_preview(p)
    assert r["coloured"] is True
    assert {x["colour"]: x["triangle_count"] for x in r["parts"]} == {"#FF0000": 1, None: 11}


# ---------------------------------------------------------------------------------------------------------------
# The wire shape the phone decodes
def test_wire_arrays_decode_to_the_triangles_they_claim(tmp_path):
    r = build_preview(MAKERWORLD)
    total = 0
    for part in r["parts"]:
        verts = base64.b64decode(part["vertices"])
        idx = base64.b64decode(part["indices"])
        nv, nt = part["vertex_count"], part["triangle_count"]
        assert len(verts) == nv * 12 and len(idx) == nt * 12
        ids = struct.unpack(f"<{nt * 3}I", idx)
        assert max(ids) < nv
        floats = struct.unpack(f"<{nv * 3}f", verts)
        assert min(floats[0::3]) >= 165.0 and max(floats[0::3]) <= 185.0       # inside the cube's own x extent
        total += nt
    assert total == r["triangle_count"] == 12


@pytest.mark.parametrize("make", ["garbage", "empty_build", "no_shape"])
def test_unreadable_files_are_refused_in_words(tmp_path, make):
    p = tmp_path / "bad.3mf"
    if make == "garbage":
        p.write_bytes(b"not a zip")
    elif make == "empty_build":
        make_3mf(p, mesh_xml(2), "")
    else:
        make_3mf(p, '<object id="2" type="model"><components/></object>', '<item objectid="2"/>')
    with pytest.raises(PreviewError) as e:
        build_preview(p)
    assert e.value.reason


# ---------------------------------------------------------------------------------------------------------------
# The route
@pytest.fixture
async def hub(isolated_dirs):
    store = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=store)
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=store, tokens=TokenStore(), started=time.time())
    token = ctx.tokens.create("test")
    c = TestClient(TestServer(build_app(ctx)))
    await c.start_server()
    c.h = {"Authorization": f"Bearer {token}"}
    yield c
    await ctx.cameras.close()
    await c.close()
    store.close()


async def test_route_returns_the_colours_of_a_real_file(hub):
    r = await hub.post("/v1/preview/3mf", data=MAKERWORLD.read_bytes(), headers=hub.h)
    assert r.status == 200
    body = await r.json()
    assert body["coloured"] is True and body["colours"] == ["#000000", "#FFFFFF"]
    assert sorted(p["triangle_count"] for p in body["parts"]) == [6, 6]


async def test_route_needs_the_token(hub):
    r = await hub.post("/v1/preview/3mf", data=MAKERWORLD.read_bytes())
    assert r.status == 401


async def test_route_refuses_garbage_and_an_empty_body_in_words(hub):
    r = await hub.post("/v1/preview/3mf", data=b"not a 3mf", headers=hub.h)
    assert r.status == 422 and (await r.json())["reason"]
    r = await hub.post("/v1/preview/3mf", data=b"", headers=hub.h)
    assert r.status == 422 and "file" in (await r.json())["reason"].lower()


# ---------------------------------------------------------------------------------------------------------------
# The triangle cap, in the two places an ordinary big file reaches it
def test_the_cap_is_enforced_while_parsing_not_after_the_object_is_built(tmp_path, monkeypatch):
    """A 12-triangle mesh against a cap of 5, followed by XML that is cut off. Counting triangles as they arrive
    refuses at the sixth, with the cap's own words. Checking after the object is built (the old shape) has to read
    to the end of the object first, hits the truncation and reports 'not readable' instead. MUTATION: move the
    check back after the element tree is built -> this reports the wrong refusal."""
    monkeypatch.setattr("printerpilot_hub.preview3mf.MAX_SCENE_TRIANGLES", 5)
    p = make_3mf(tmp_path / "big.3mf", mesh_xml(2), '<item objectid="2"/>')
    with zipfile.ZipFile(p) as z:
        model = z.read("3D/3dmodel.model").decode()
        rels = z.read("_rels/.rels")
    cut = model[: model.index("</triangles>")]                  # truncated mid-mesh
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("_rels/.rels", rels)
        z.writestr("3D/3dmodel.model", cut)
    with pytest.raises(PreviewError) as e:
        build_preview(p)
    assert "too large for the hub" in e.value.reason


def test_the_cap_counts_instances_not_just_the_mesh(tmp_path, monkeypatch):
    """One 12-triangle mesh placed on the plate 10 times is 120 triangles to draw. The file's own count is 12, so a
    cap that looks only at the file passes it. MUTATION: remove the check in the emit loop -> the 10-copy plate is
    accepted."""
    monkeypatch.setattr("printerpilot_hub.preview3mf.MAX_TRIANGLES", 100)
    res = mesh_xml(1) + '<object id="2"><components><component objectid="1"/></components></object>'

    def plate(copies):
        return make_3mf(tmp_path / f"plate{copies}.3mf", res,
                        "".join(f'<item objectid="2" transform="1 0 0 0 1 0 0 0 1 {i * 3} 0 0"/>' for i in range(copies)))

    assert build_preview(plate(8))["triangle_count"] == 96          # under the cap: drawn
    with pytest.raises(PreviewError) as e:
        build_preview(plate(10))
    assert "too large for the hub" in e.value.reason
