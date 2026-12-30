"""The first CAD editing verb: stretch one part along one axis and carry what is attached (cad/model_edit.py).

ANCHOR. gardengnome.3mf is scaled the way it was by hand (brown body 6.94 mm -> 18 mm in Z) and compared with
gardengnome_PENCIL_TOPPER_v4_FINAL_18mm.3mf, the hand-made result. The hand-made file ALSO has a hex hole and no hanging
loop, which this verb does not make, so only what the verb is responsible for is compared: the decorations exactly, the body's
height and its lowest point, and the part of the body that is far from the hole and the loop (corner-for-corner).
Real fixtures are committed under fixtures/cad_import/. Small synthetic 3MFs (two or three cubes) cover the refusals and the
attachment rule's edges.
"""
from __future__ import annotations

import struct
import zipfile
from pathlib import Path

import pytest

from printerpilot_hub.cad import model_preview as mp
from printerpilot_hub.cad.model_edit import ModelEditError, save_3mf, scale_part
from printerpilot_hub.cad.model_import import load_model

FIX = Path(__file__).parent / "fixtures" / "cad_import"
GINGER, TOPPER = FIX / "gardengnome.3mf", FIX / "gardengnome_PENCIL_TOPPER_v4_FINAL_18mm.3mf"
BODY = "Lebkuchenmann v4-SOLID-1"
HAND_MADE_SHIFT_OBJECT_MM = 7.65        # decorations 1.15 -> 8.8 in the hand-made file's object frame


@pytest.fixture(scope="module")
def src():
    return load_model(GINGER)


@pytest.fixture(scope="module")
def hand():
    return load_model(TOPPER)


@pytest.fixture(scope="module")
def res(src):
    return scale_part(src, BODY, "z", to_size_mm=18, stretch_extruder=2)


def _rep(m, frame="plate"):
    return m.report(frame)


# ------------------------------------------------------------------------------------------ the body
def test_body_becomes_18mm_and_still_sits_on_the_plate(res):
    p = _rep(res.model)["parts"][0]["bbox_plate_mm"]
    assert p["max"][2] - p["min"][2] == pytest.approx(18.0, abs=1e-4)
    assert p["min"][2] == pytest.approx(0.0, abs=1e-4)                  # lowest point stays at Z = 0
    assert res.zone_plate_mm == pytest.approx((3.470, 4.771), abs=1e-3)  # the straight band that was lengthened
    assert res.factor == pytest.approx(9.5, abs=1e-4)


def test_xy_footprint_of_every_part_is_unchanged(src, res):
    for a, b in zip(_rep(src)["parts"], _rep(res.model)["parts"]):
        for i in (0, 1):
            assert a["bbox_plate_mm"]["min"][i] == b["bbox_plate_mm"]["min"][i]
            assert a["bbox_plate_mm"]["max"][i] == b["bbox_plate_mm"]["max"][i]


def test_white_base_below_the_zone_is_not_touched(src, res):
    o, n = src.parts[0], res.model.parts[0]
    lo = res.zone_object_mm[0]
    ov, nv = o.world_points("object"), n.world_points("object")
    below = [(a, b) for a, b in zip(ov, nv) if a[2] <= lo + 1e-9]
    assert len(below) > 20000
    assert all(a == b for a, b in below)                              # exactly equal, not nearly
    # and the white triangles keep their count and area
    ro, rn = _rep(src, "object")["parts"][0]["colours_used"], _rep(res.model, "object")["parts"][0]["colours_used"]
    assert rn["1"]["triangles"] == ro["1"]["triangles"] == 63143
    assert rn["1"]["area_object_mm2"] == pytest.approx(ro["1"]["area_object_mm2"], abs=0.05)


# ------------------------------------------------------------------------------------------ what is attached
def test_every_decoration_rides_up_with_the_surface_and_keeps_its_size(src, res):
    body_top = _rep(res.model)["parts"][0]["bbox_plate_mm"]["max"][2]
    assert len(res.moved) == 14
    for a, b in zip(_rep(src)["parts"][1:], _rep(res.model)["parts"][1:]):
        assert b["bbox_plate_mm"]["size"] == a["bbox_plate_mm"]["size"]            # translated, never scaled
        assert b["volume_plate_mm3"] == a["volume_plate_mm3"]
        assert b["bbox_plate_mm"]["min"][2] == pytest.approx(body_top, abs=1e-3)   # still sitting on the top
        assert b["bbox_plate_mm"]["min"][:2] == a["bbox_plate_mm"]["min"][:2]      # not slid sideways
    assert {round(c["shift_object_mm"], 4) for c in res.moved} == {HAND_MADE_SHIFT_OBJECT_MM}


def test_matches_the_hand_made_file_where_the_verb_is_responsible(res, hand):
    rn, rh = _rep(res.model), _rep(hand)
    for a, b in zip(rn["parts"][1:], rh["parts"][1:]):                  # the 14 decorations: identical placement and shape
        assert a["bbox_plate_mm"] == b["bbox_plate_mm"]
        assert a["volume_plate_mm3"] == b["volume_plate_mm3"]
        assert a["colours_used"] == b["colours_used"]
    assert rn["parts"][0]["bbox_plate_mm"]["min"][2] == rh["parts"][0]["bbox_plate_mm"]["min"][2] == 0.0
    assert rn["parts"][0]["bbox_plate_mm"]["max"][2] == rh["parts"][0]["bbox_plate_mm"]["max"][2] == 18.0


def test_body_far_from_the_hole_and_loop_matches_the_hand_made_one(res, hand):
    """Triangles wholly at object Y < -40 are untouched by the hole and the loop. There the hand-made body and this one
    have the same triangle counts per colour and the same colour areas to 0.01 mm2 (measured: ~0.0002)."""
    def side(m):
        p = m.parts[0]
        pts = p.world_points("object")
        out = {0: [0, 0.0], 2: [0, 0.0]}
        t = p.mesh.triangles
        for i in range(len(t) // 3):
            a, b, c = pts[t[3 * i]], pts[t[3 * i + 1]], pts[t[3 * i + 2]]
            if max(a[1], b[1], c[1]) >= -40:
                continue
            u = [b[k] - a[k] for k in range(3)]; v = [c[k] - a[k] for k in range(3)]
            n = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
            st = p.mesh.paint[i]
            out[st][0] += 1; out[st][1] += 0.5 * (n[0] ** 2 + n[1] ** 2 + n[2] ** 2) ** 0.5
        return out
    mine, theirs = side(res.model), side(hand)
    assert mine[2][0] == theirs[2][0] == 10114 and mine[0][0] == theirs[0][0] == 12486
    assert mine[2][1] == pytest.approx(theirs[2][1], abs=0.01) and mine[0][1] == pytest.approx(theirs[0][1], abs=0.01)
    assert mine[2][1] == pytest.approx(785.54, abs=0.01)                   # and it is a real number, not zero


# ------------------------------------------------------------------------------------------ nothing else lost
def test_watertight_colours_and_names_survive(src, res):
    rn, ro = _rep(res.model), _rep(src)
    assert rn["all_watertight"] and all(p["watertight"] for p in rn["parts"]) and len(rn["parts"]) == 15
    assert [p["name"] for p in rn["parts"]] == [p["name"] for p in ro["parts"]]
    assert [p["extruder"] for p in rn["parts"]] == [p["extruder"] for p in ro["parts"]]
    assert [p["colours_used"].keys() for p in rn["parts"]] == [p["colours_used"].keys() for p in ro["parts"]]
    assert rn["parts"][0]["triangles"] == ro["parts"][0]["triangles"]
    assert rn["parts"][0]["volume_plate_mm3"] > ro["parts"][0]["volume_plate_mm3"] * 2   # thicker, so much more material
    assert "bbox_plate_mm" in rn and "volume_plate_mm3" in rn and "bbox_mm" not in rn      # frame labels intact


def test_the_input_model_is_not_modified(src, res):
    assert src.parts[0].mesh is not res.model.parts[0].mesh
    assert _rep(src)["parts"][0]["bbox_plate_mm"]["size"][2] == pytest.approx(6.94, abs=0.01)


def test_uniform_zone_stretches_the_whole_region_and_moves_decorations_by_that(src):
    r = scale_part(src, BODY, "z", factor=2.0, stretch_extruder=2, zone="uniform")
    assert r.zone_object_mm == pytest.approx((-1.25, 1.15))
    assert {round(c["shift_object_mm"], 4) for c in r.moved} == {2.4}             # (top - bottom) * (k - 1)
    assert _rep(r.model)["parts"][0]["bbox_plate_mm"]["max"][2] == pytest.approx(6.94 + 2.4 * 1.4457834, abs=1e-3)


# ------------------------------------------------------------------------------------------ refusals
@pytest.mark.parametrize("kw,needle", [
    (dict(axis="z"), "either a scale factor or a target"),                            # neither
    (dict(axis="z", factor=2, to_size_mm=9), "either a scale factor or a target"),     # both
    (dict(axis="w", factor=2), "x, y or z"),
    (dict(axis="z", factor=-1), "above zero"),
    (dict(axis="z", to_size_mm=3.0, stretch_extruder=2), "cannot be made as small"),
    (dict(axis="z", factor=2, stretch_extruder=3), "no triangles painted"),
    (dict(axis="z", factor=2, stretch_extruder=2, zone=(100, 200)), "must lie inside"),
])
def test_refusals_are_plain_english(src, kw, needle):
    with pytest.raises(ModelEditError, match=needle):
        scale_part(src, BODY, **kw)


def test_unknown_part_is_refused(src):
    with pytest.raises(ModelEditError, match="no part called"):
        scale_part(src, "nope", "z", factor=2)


# ------------------------------------------------------------------------------------------ synthetic: the attachment rule
def _cube(x0, y0, z0, s):
    v = [(x0 + dx * s, y0 + dy * s, z0 + dz * s) for dz in (0, 1) for dy in (0, 1) for dx in (0, 1)]
    t = [(0, 2, 1), (1, 2, 3), (4, 5, 6), (5, 7, 6), (0, 1, 4), (1, 5, 4), (2, 6, 3), (3, 6, 7), (0, 4, 2), (2, 4, 6), (1, 3, 5), (3, 7, 5)]
    return v, t


def _make_3mf(path, cubes, item=""):
    objs = []
    for i, c in enumerate(cubes, 1):
        v, t = _cube(*c)
        objs.append(f'<object id="{i}" type="model"><mesh><vertices>' + "".join(f'<vertex x="{a}" y="{b}" z="{d}"/>' for a, b, d in v)
                    + "</vertices><triangles>" + "".join(f'<triangle v1="{a}" v2="{b}" v3="{d}"/>' for a, b, d in t) + "</triangles></mesh></object>")
    n = len(cubes) + 1
    comps = "".join(f'<component objectid="{i}"/>' for i in range(1, len(cubes) + 1))
    xml = ('<?xml version="1.0"?><model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"><resources>'
           + "".join(objs) + f'<object id="{n}" type="model"><components>{comps}</components></object></resources>'
           f'<build><item objectid="{n}"{item}/></build></model>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>"); z.writestr("3D/3dmodel.model", xml)


@pytest.fixture()
def cubes(tmp_path):
    p = tmp_path / "c.3mf"
    # 1: base cube 10 mm.  2: rests on its top, inside its footprint.  3: floats 1 mm above the top.  4: beside it, rests on the plate.
    _make_3mf(p, [(0, 0, 0, 10), (2, 2, 10, 3), (6, 6, 11, 3), (20, 0, 0, 3)])
    return load_model(p)


def test_resting_part_is_carried_floating_and_distant_parts_are_not(cubes):
    r = scale_part(cubes, 1, "z", factor=3.0)
    z = {p["index"]: p["bbox_plate_mm"] for p in _rep(r.model)["parts"]}
    assert (z[1]["min"][2], z[1]["max"][2]) == (0.0, 30.0)
    assert (z[2]["min"][2], z[2]["max"][2]) == (30.0, 33.0)            # carried by 20, size kept
    assert (z[3]["min"][2], z[3]["max"][2]) == (11.0, 14.0)            # floating 1 mm up: not attached, left alone
    assert (z[4]["min"][2], z[4]["max"][2]) == (0.0, 3.0)
    assert [c["index"] for c in r.moved] == [2]
    assert any("Object 5 part 3" in w and "NOT moved" in w for w in r.warnings)
    assert not any("part 4" in w for w in r.warnings)                  # the part beside it is out of the span: no noise


def test_tolerance_decides_what_counts_as_resting(cubes):
    r = scale_part(cubes, 1, "z", factor=3.0, attach_tolerance_mm=1.5)
    assert sorted(c["index"] for c in r.moved) == [2, 3]


def test_shrinking_moves_attached_parts_down(cubes):
    r = scale_part(cubes, 1, "z", factor=0.5)
    z = {p["index"]: p["bbox_plate_mm"]["min"][2] for p in _rep(r.model)["parts"]}
    assert z[2] == 5.0


def test_a_part_that_shares_its_mesh_with_another_is_refused(cubes):
    import dataclasses
    twin = dataclasses.replace(cubes.parts[1], mesh=cubes.parts[0].mesh)
    m = dataclasses.replace(cubes, parts=[cubes.parts[0], twin])
    with pytest.raises(ModelEditError, match="shares its shape"):
        scale_part(m, 1, "z", factor=2)


# ------------------------------------------------------------------------------------------ writing the 3MF
@pytest.fixture(scope="module")
def written(res, tmp_path_factory):
    out = tmp_path_factory.mktemp("w") / "topper.3mf"
    info = save_3mf(res, out)
    return out, info


def test_written_file_reloads_as_the_edited_model(res, written):
    out, _ = written
    back = load_model(out)
    a, b = _rep(res.model), _rep(back)
    assert b["all_watertight"] and b["part_count"] == 15
    assert b["bbox_plate_mm"] == a["bbox_plate_mm"]
    for x, y in zip(a["parts"], b["parts"]):
        assert x["bbox_plate_mm"] == y["bbox_plate_mm"] and x["name"] == y["name"] and x["extruder"] == y["extruder"]
        assert x["colours_used"] == y["colours_used"]
    assert b["parts"][0]["bbox_plate_mm"]["size"][2] == pytest.approx(18.0, abs=1e-4)
    assert not b["warnings"]


def test_original_is_untouched_and_unrelated_members_are_copied_byte_for_byte(written):
    out, _ = written
    with zipfile.ZipFile(GINGER) as a, zipfile.ZipFile(out) as b:
        assert a.namelist() == b.namelist()
        same = [n for n in a.namelist() if a.read(n) == b.read(n)]
        for keep in ("Metadata/project_settings.config", "[Content_Types].xml", "_rels/.rels", "Auxiliaries/Model Pictures/lebkuchenmann.webp"):
            assert keep in same
        assert "3D/Objects/object_16.model" not in same and "3D/3dmodel.model" not in same


def test_preview_pictures_are_regenerated_and_show_the_new_shape(res, src, written, tmp_path):
    out, info = written
    assert len(info["previews"]) == 8
    with zipfile.ZipFile(GINGER) as a, zipfile.ZipFile(out) as b:
        for name in info["previews"]:
            assert b.read(name) != a.read(name), name                     # none is the old picture
            w, h, px = mp.decode_png(b.read(name))
            assert (w, h) == struct.unpack(">II", a.read(name)[16:24])              # same size the file had
            assert any(px[i + 3] for i in range(0, len(px), 4))           # not blank
        w, h, px = mp.decode_png(b.read("Metadata/plate_no_light_1.png"))
        colours = {tuple(px[i:i + 3]) for i in range(0, len(px), 4) if px[i + 3] == 255}
        assert (0xBD, 0xA0, 0x71) in colours and (0, 0x80, 0) in colours   # the brown body and the green bow are both drawn
    # the picture is of the EDITED model: drawing the unedited one gives a different image
    old = mp.render_layers(src, "iso", 512, 512)["flat"]
    assert bytes(old) != mp.decode_png(zipfile.ZipFile(out).read("Metadata/plate_no_light_1.png"))[2]
    new = mp.render_layers(res.model, "iso", 512, 512)["flat"]
    assert bytes(new) == mp.decode_png(zipfile.ZipFile(out).read("Metadata/plate_no_light_1.png"))[2]


def test_save_refuses_to_overwrite_the_source(res):
    with pytest.raises(ModelEditError, match="new file"):
        save_3mf(res, GINGER)


def test_held_colour_with_no_corner_in_common_with_the_stretched_colour_does_not_move(tmp_path):
    """One mesh holding two separate solids: a 10 mm block painted extruder 2 (stretched) and a small block, unpainted,
    standing at Z 4..6 beside it. The small block is the 'held colour' and must keep its place and size."""
    va, ta = _cube(0, 0, 0, 10)
    vb, tb = _cube(20, 0, 4, 2)
    v, t = va + vb, ta + [(a + 8, b + 8, c + 8) for a, b, c in tb]
    xml = ('<?xml version="1.0"?><model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"><resources>'
           '<object id="1" type="model"><mesh><vertices>' + "".join(f'<vertex x="{a}" y="{b}" z="{c}"/>' for a, b, c in v)
           + "</vertices><triangles>" + "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"' + (' paint_color="8"' if i < 12 else "") + "/>"
                                                  for i, (a, b, c) in enumerate(t))
           + '</triangles></mesh></object><object id="2" type="model"><components><component objectid="1"/></components></object>'
           '</resources><build><item objectid="2"/></build></model>')
    p = tmp_path / "held.3mf"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>"); z.writestr("3D/3dmodel.model", xml)
    r = scale_part(load_model(p), 1, "z", factor=2.0, stretch_extruder=2, zone="uniform")
    pts = r.model.parts[0].world_points("object")
    assert max(z for x, y, z in pts if x < 15) == 20.0            # the stretched block doubled
    assert sorted({z for x, y, z in pts if x > 15}) == [4.0, 6.0]   # the held block did not move or change size
    assert r.dragged_triangles == 0


# ------------------------------------------------------------------------------------------ review round 2: rules the gardengnome cannot show
def _assemble_z(zf):
    import re
    cfg = zf.read("Metadata/model_settings.config").decode()
    return {int(m.group(1)): float(m.group(2).split()[11]) for m in re.finditer(r'<assemble_item\b[^>]*volume_id="(\d+)"[^>]*transform="([^"]*)"', cfg)}


def test_assemble_list_placements_follow_the_carried_parts(written):
    out, _ = written
    with zipfile.ZipFile(out) as a, zipfile.ZipFile(TOPPER) as h, zipfile.ZipFile(GINGER) as o:
        mine, theirs, before = _assemble_z(a), _assemble_z(h), _assemble_z(o)
    assert len(mine) == 15 and mine[0] == before[0]                    # the body's own entry is not touched
    assert mine[1] == pytest.approx(10.0499976, abs=1e-5) and before[1] == pytest.approx(2.4000001, abs=1e-7)
    for vid in range(1, 15):                                         # every carried part, against the hand-made file
        assert mine[vid] == pytest.approx(theirs[vid], abs=1e-5)


def test_the_real_run_reports_its_one_dragged_triangle(res):
    assert res.dragged_triangles == 1
    assert any(w.startswith("1 triangles of the held colours") for w in res.warnings)


def test_a_part_resting_half_on_the_surface_is_carried_one_corner_is_not(tmp_path):
    p = tmp_path / "half.3mf"
    # base 10 cube.  2: x 8..12, so 2 of its 4 lowest corners are over the base (exactly half).  3: x,y 9..13, 1 of 4.
    _make_3mf(p, [(0, 0, 0, 10), (8, 2, 10, 4), (9, 9, 10, 4)])
    r = scale_part(load_model(p), 1, "z", factor=2.0)
    assert [c["index"] for c in r.moved] == [2]
    assert any("Object 4 part 3" in w and "only 1 of its 4" in w for w in r.warnings)


def _write_raw(path, objects, components):
    def mesh(i, v, t):
        return (f'<object id="{i}" type="model"><mesh><vertices>' + "".join(f'<vertex x="{a}" y="{b}" z="{c}"/>' for a, b, c in v)
                + "</vertices><triangles>" + "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in t) + "</triangles></mesh></object>")
    n = len(objects) + 1
    xml = ('<?xml version="1.0"?><model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"><resources>'
           + "".join(mesh(i, v, t) for i, (v, t) in enumerate(objects, 1))
           + f'<object id="{n}" type="model"><components>' + "".join(f'<component objectid="{i}"/>' for i in components)
           + f'</components></object></resources><build><item objectid="{n}"/></build></model>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>"); z.writestr("3D/3dmodel.model", xml)


def test_a_part_under_an_overhang_rests_on_the_surface_beneath_it_not_the_roof(tmp_path):
    """One mesh holds a base block (Z 0..10) and a roof block (Z 12..22) over it; a small part sits on the base under the roof."""
    va, ta = _cube(0, 0, 0, 10)
    vb, tb = _cube(0, 0, 12, 10)
    p = tmp_path / "roof.3mf"
    _write_raw(p, [(va + vb, ta + [(a + 8, b + 8, c + 8) for a, b, c in tb]), _cube(3, 3, 10, 1.5)], [1, 2])
    r = scale_part(load_model(p), 1, "z", factor=2.0, zone="uniform")
    assert [c["index"] for c in r.moved] == [2]
    assert r.moved[0]["shift_object_mm"] == pytest.approx(10.0)       # carried with the BASE top (10 -> 20), not the roof (22 -> 44)


def test_attachment_tolerance_is_measured_in_the_frame_it_is_given(tmp_path):
    """Build item scaled x2: a part floating 0.15 object mm (0.3 plate mm) above the top."""
    p = tmp_path / "scaled.3mf"
    _make_3mf(p, [(0, 0, 0, 10), (2, 2, 10.15, 3)], item=' transform="2 0 0 0 2 0 0 0 2 0 0 0"')
    m = load_model(p)
    assert scale_part(m, 1, "z", factor=2.0, attach_tolerance_mm=0.2).moved == []                # 0.3 plate > 0.2 plate (0.1 object)
    assert [c["index"] for c in scale_part(m, 1, "z", factor=2.0, attach_tolerance_mm=0.4).moved] == [2]
    assert [c["index"] for c in scale_part(m, 1, "z", factor=2.0, attach_tolerance_mm=0.2, frame="object").moved] == [2]  # 0.2 OBJECT mm > 0.15


def test_split_painted_triangles_count_as_the_stretched_colour(tmp_path):
    """paint_color '081' is a triangle split in two: one half extruder 2, the other unpainted (Bambu's encoding, as decoded
    by model_import). A hand-painted download has many; every triangle here is one."""
    v, tr = _cube(0, 0, 0, 10)
    xml = ('<?xml version="1.0"?><model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"><resources>'
           '<object id="1" type="model"><mesh><vertices>' + "".join(f'<vertex x="{a}" y="{b}" z="{c}"/>' for a, b, c in v)
           + "</vertices><triangles>" + "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}" paint_color="081"/>' for a, b, c in tr)
           + '</triangles></mesh></object><object id="2" type="model"><components><component objectid="1"/></components></object>'
           '</resources><build><item objectid="2"/></build></model>')
    p = tmp_path / "split.3mf"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>"); z.writestr("3D/3dmodel.model", xml)
    m = load_model(p)
    assert len(m.parts[0].mesh.split_paint) == 12 and m.parts[0].mesh.split_paint[0] == (2, 0)
    r = scale_part(m, 1, "z", factor=2.0, stretch_extruder=2, zone="uniform")
    assert r.region_triangles == 12
    assert _rep(r.model)["parts"][0]["bbox_plate_mm"]["size"][2] == 20.0
    with pytest.raises(ModelEditError, match="no triangles painted"):                  # a split with no extruder-3 leaf is not region
        scale_part(m, 1, "z", factor=2.0, stretch_extruder=3, zone="uniform")
