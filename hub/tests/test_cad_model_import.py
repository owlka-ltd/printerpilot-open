"""Importing a customer's model as separate parts (printerpilot_hub/cad/model_import.py).

FIXTURES. The garden gnome (15 meshes, painted colours) and the 18 mm pencil-topper hand-made from it are the REAL files,
committed. The Pocket Cat properties (two parts, four filaments, source_in_inches, the 312x matrix, a too-new Bambu Studio
tag) are carried by cat_like.3mf, a 10 KB stand-in written by fixtures/cad_import/make_cat_like.py. The real 22 MB,
1.5 M-face Pocket Cat is kept out of git: its tests read it from pp-models/ and skip, saying why, where it is absent.
Everything else is built in the test from a few lines of XML. Numbers asserted for the real files were decoded by this
module and checked against the files' own records or the figures noted when the topper was made by hand.

Each test asserts a VALUE ARRIVING (a part's colour, a measured size), not that a field exists. Each was also checked by
changing the source and watching it go red; that table is in the review hand-off, not in this file.
"""
from __future__ import annotations

import math
import struct
import zipfile
from pathlib import Path

import pytest

from printerpilot_hub.cad import model_import as mi
from printerpilot_hub.cad.model_import import ModelImportError, load_model

FIX = Path(__file__).parent / "fixtures" / "cad_import"
GINGER = FIX / "gardengnome.3mf"
TOPPER = FIX / "gardengnome_PENCIL_TOPPER_v4_FINAL_18mm.3mf"
BUILD_SCALE = 1.4457834            # the topper's build-item scale, read from its 3D/3dmodel.model


@pytest.fixture(scope="module")
def ginger():
    m = load_model(GINGER)
    return m, m.report()


@pytest.fixture(scope="module")
def topper():
    m = load_model(TOPPER)
    return m, m.report(), m.report(frame="object")


# ------------------------------------------------------------------------------------------ parts stay parts
def test_gardengnome_loads_as_fifteen_separate_parts_not_one_blob(ginger):
    _, r = ginger
    assert r["part_count"] == 15
    assert [p["name"] for p in r["parts"]][:3] == ["Lebkuchenmann v4-SOLID-1", "Lebkuchenmann v4-SOLID-2", "Lebkuchenmann v4-SOLID-3"]
    # the slicer recorded 208,436 faces for the object; the 15 meshes add up to exactly that
    assert sum(p["triangles"] for p in r["parts"]) == 208436 == r["triangles"]
    assert r["parts"][0]["triangles"] == 111264          # the base/body is one mesh among the rest


def test_each_part_keeps_its_own_placement(ginger):
    _, r = ginger
    p2, p3 = r["parts"][1], r["parts"][2]
    # parts 2 and 3 are the two hanging-loop-side decorations: same size, mirrored positions on the plate
    assert p2["bbox_plate_mm"]["size"] == p3["bbox_plate_mm"]["size"] == [10.12, 10.12, 3.614]
    assert p2["bbox_plate_mm"]["min"][0] == pytest.approx(133.053, abs=1e-3)
    assert p3["bbox_plate_mm"]["min"][0] == pytest.approx(112.812, abs=1e-3)


def test_painted_colours_arrive_per_part_with_the_filament_colour(ginger):
    _, r = ginger
    assert r["filament_colours"] == ["#FFFFFF", "#BDA071", "#FF0000", "#008000"]
    body = r["parts"][0]["colours_used"]
    # '8' paint = extruder 2 = the brown: 48,121 painted triangles in the file; the rest fall back to white (extruder 1)
    assert body["2"]["triangles"] == 48121 and body["2"]["colour"] == "#BDA071"
    assert body["1"]["triangles"] == 111264 - 48121 and body["1"]["colour"] == "#FFFFFF"
    # a decoration painted '0C' is red (extruder 3), '1C' green (extruder 4)
    assert r["parts"][10]["colours_used"]["3"]["colour"] == "#FF0000" and r["parts"][10]["colours_used"]["3"]["triangles"] == 6014
    assert r["parts"][11]["colours_used"]["4"]["colour"] == "#008000" and r["parts"][11]["colours_used"]["4"]["triangles"] == 2723
    # a part nobody painted is plain white and says so
    assert list(r["parts"][1]["colours_used"]) == ["1"]


def test_gardengnome_real_numbers(ginger):
    _, r = ginger
    assert r["all_watertight"] and all(p["watertight"] for p in r["parts"])
    assert r["bbox_plate_mm"]["size"] == [120.0, 162.648, 6.94 + 3.614]
    assert r["bbox_plate_mm"]["min"][2] == 0.0
    assert r["parts"][0]["volume_plate_mm3"] == pytest.approx(67314.943, abs=0.01)


# ------------------------------------------------------------------------------------------ the hand-made topper
def test_topper_is_18mm_thick_and_sits_on_zero(topper):
    m, r, _ = topper
    body = r["parts"][0]
    assert body["bbox_plate_mm"]["size"][2] == pytest.approx(18.0, abs=1e-3)
    assert min(z for p in m.parts for (_, _, z) in p.world_points()) == pytest.approx(0.0, abs=1e-5)


def test_topper_all_fifteen_meshes_are_watertight(topper):
    _, r, _ = topper
    assert r["part_count"] == 15 and r["all_watertight"]
    assert [p["watertight"] for p in r["parts"]] == [True] * 15
    assert all(p["open_edges"] == 0 and p["non_manifold_edges"] == 0 and p["inconsistent_edges"] == 0 for p in r["parts"])


def test_topper_hex_hole_measures_7_8_across_flats_9_007_across_corners_9_up(topper):
    m, _, _ = topper
    pts = m.parts[0].world_points()
    flats_lo = [z for (_, _, z) in pts if abs(z - 5.1) < 0.01]
    flats_hi = [z for (_, _, z) in pts if abs(z - 12.9) < 0.01]
    assert max(flats_hi) - min(flats_lo) == pytest.approx(7.800, abs=1e-3)
    corners = [x for (x, _, z) in pts if abs(z - 9.0) < 1e-3]
    assert len(corners) == 4
    assert max(corners) - min(corners) == pytest.approx(9.007, abs=1e-3)
    assert sum(abs(z - 9.0) < 1e-3 for (_, _, z) in pts) == 4 and (min(flats_lo) + max(flats_hi)) / 2 == pytest.approx(9.0, abs=1e-3)


def test_topper_brown_area_is_8821_63_in_the_object_frame_and_scaled_on_the_plate(topper):
    _, plate, obj = topper
    # 8821.63 is the figure recorded when the topper was made by hand. It is the area BEFORE the build item's 144.58 % scale:
    # on the plate the same brown is 18,439.75 mm2 = 8821.63 x 1.4457834^2. The two frames are both reported, not merged.
    assert obj["colours_used"]["2"]["area_object_mm2"] == pytest.approx(8821.63, abs=0.01)
    assert plate["colours_used"]["2"]["area_plate_mm2"] == pytest.approx(8821.63 * BUILD_SCALE ** 2, rel=2e-6)
    assert plate["frame"] == "plate" and obj["frame"] == "object"


def test_the_original_and_the_topper_differ_by_the_edit_the_importer_must_see(ginger, topper):
    # the hand edit stretched the body: its thickness went from 6.94 to 18.0 and the importer reports both
    assert ginger[1]["parts"][0]["bbox_plate_mm"]["size"][2] == pytest.approx(6.94, abs=1e-3)
    assert topper[1]["parts"][0]["bbox_plate_mm"]["size"][2] == pytest.approx(18.0, abs=1e-3)


# ------------------------------------------------------------------------------------------ frames are in the names
def test_every_length_area_and_volume_names_its_frame_and_none_is_unlabelled(topper):
    _, plate, obj = topper

    def keys(x, out):
        if isinstance(x, dict):
            for k, v in x.items():
                out.add(k)
                keys(v, out)
        elif isinstance(x, list):
            for v in x:
                keys(v, out)
        return out
    kp, ko = keys(plate, set()), keys(obj, set())
    for k in kp | ko:
        assert not k.endswith(("_mm", "_mm2", "_mm3")) or "_plate_" in k or "_object_" in k, k
    assert {"bbox_plate_mm", "volume_plate_mm3", "surface_area_plate_mm2", "area_plate_mm2"} <= kp
    assert {"bbox_object_mm", "volume_object_mm3", "surface_area_object_mm2", "area_object_mm2"} <= ko
    assert not any("_object_" in k for k in kp) and not any("_plate_" in k for k in ko)
    assert plate["frame"] == "plate" and obj["frame"] == "object"
    # and the numbers really are different between the frames: the object frame is the plate frame divided by the build scale
    assert obj["parts"][0]["bbox_object_mm"]["size"][2] == pytest.approx(18.0 / BUILD_SCALE, abs=1e-3)
    assert obj["volume_object_mm3"] == pytest.approx(plate["volume_plate_mm3"] / BUILD_SCALE ** 3, rel=1e-6)


def test_describe_says_which_frame_it_is_in(topper):
    assert "as it sits on the plate" in topper[0].describe()


# ------------------------------------------------------------------------------------------ the Pocket Cat properties
# cat_like.3mf is a 10 KB stand-in built by make_cat_like.py (committed beside it). The REAL 22 MB, 1.5 M-face file is
# not in git; its tests run only where it exists.
KITTY_LIKE = FIX / "cat_like.3mf"
REAL_KITTY = Path("/Users/alex/code/pp-models/pocketcat/PocketCat.3mf")
needs_real_kitty = pytest.mark.skipif(
    not REAL_KITTY.is_file(),
    reason=f"the real Pocket Cat keychain is not at {REAL_KITTY}. It is the MakerWorld 'HELLO KITTY KEYCHAIN' 3MF "
           "(22 MB, 1.5 M faces), downloaded by hand and kept out of git on purpose; copy it there to run this test.")


@pytest.fixture(scope="module")
def kitty():
    m = load_model(KITTY_LIKE)
    return m, m.report()


@pytest.fixture(scope="module")
def real_kitty():
    m = load_model(REAL_KITTY)
    return m, m.report()


def test_the_generated_fixture_is_exactly_what_its_script_makes():
    import importlib.util
    spec = importlib.util.spec_from_file_location("make_cat_like", FIX / "make_cat_like.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.build() == KITTY_LIKE.read_bytes()


def test_cat_like_keeps_two_parts_and_four_filaments(kitty):
    _, r = kitty
    assert [p["triangles"] for p in r["parts"]] == [352, 576] and r["triangles"] == 928
    assert [p["name"] for p in r["parts"]] == ["cat_like.stl", "Generic-Torus"]       # the key ring is its own part
    assert r["filament_colours"] == ["#FFFFFF", "#F7D959", "#000000", "#FA7EC2"]
    assert sorted(r["colours_used"]) == ["1", "2", "3", "4"]
    assert [r["colours_used"][k]["colour"] for k in "1234"] == ["#FFFFFF", "#F7D959", "#000000", "#FA7EC2"]
    assert r["colours_used"]["4"]["triangles"] == 88 and r["colours_used"]["3"]["triangles"] == 87
    assert r["parts"][0]["split_painted_triangles"] == 2 and r["parts"][0]["area_is_approximate"] is True
    assert r["parts"][1]["colours_used"] == {"1": {"triangles": 576, "area_plate_mm2": 55.63, "colour": "#FFFFFF"}}


def test_cat_like_inch_flag_and_312x_matrix_are_not_applied_to_the_geometry(kitty):
    _, r = kitty
    # the file's model_settings.config carries a 312.06x matrix and source_in_inches. Applied it would make a ~4.6 m ball.
    # The real placement (component 4.2030132 x build item 0.5833) makes a sphere of radius 3 -> 14.711 mm across.
    assert r["source_in_inches"] is True and r["parts"][0]["source_in_inches"] is True and r["parts"][1]["source_in_inches"] is False
    assert r["parts"][0]["bbox_plate_mm"]["size"] == [14.711, 14.711, 14.711]
    assert r["bbox_plate_mm"]["size"] == [14.711, 14.711, 18.366] and r["size_looks_wrong"] is False
    assert any("not applied a second time" in n for n in r["notes"])


def test_cat_like_volumes_match_the_analytic_shapes(kitty):
    _, r = kitty
    s = 4.2030132 * 0.583333334
    assert r["parts"][0]["volume_plate_mm3"] == pytest.approx(4 / 3 * math.pi * 27 * s ** 3, rel=0.06)       # tessellated sphere
    t = 0.75 * 0.583333334
    assert r["parts"][1]["volume_plate_mm3"] == pytest.approx(2 * math.pi ** 2 * 5 * 1.5 ** 2 * t ** 3, rel=0.08)
    assert r["all_watertight"]


def test_cat_like_is_flagged_as_saved_by_a_newer_slicer_than_orcas_command_line(kitty):
    _, r = kitty
    assert r["saved_by"] == "BambuStudio-02.08.03.66" and r["slicer_version"] == "2.8.3.66"
    assert r["slicer_cli_would_refuse"] is True          # and it LOADED anyway: this reader does not use that command line


@needs_real_kitty
def test_real_kitty_keeps_two_parts_and_four_filaments(real_kitty):
    _, r = real_kitty
    assert [p["triangles"] for p in r["parts"]] == [1499938, 3072] and r["triangles"] == 1503010
    assert r["filament_colours"] == ["#FFFFFF", "#F7D959", "#000000", "#FA7EC2"]
    assert sorted(r["colours_used"]) == ["1", "2", "3", "4"]
    assert r["colours_used"]["4"] == {"triangles": 402770, "area_plate_mm2": 2290.34, "colour": "#FA7EC2"}
    assert r["parts"][1]["name"] == "Generic-Torus"
    assert r["parts"][0]["split_painted_triangles"] == 13507 and r["parts"][0]["area_is_approximate"] is True


@needs_real_kitty
def test_real_kitty_is_a_keychain_not_three_metres_wide(real_kitty):
    _, r = real_kitty
    assert r["source_in_inches"] is True and r["parts"][0]["source_in_inches"] is True
    assert r["bbox_plate_mm"]["size"] == [47.27, 44.744, 70.0] and r["size_looks_wrong"] is False
    assert r["all_watertight"] and r["parts"][0]["volume_plate_mm3"] == pytest.approx(64083.637, abs=0.01)
    assert r["saved_by"] == "BambuStudio-02.08.03.66" and r["slicer_cli_would_refuse"] is True


# ------------------------------------------------------------------------------------------ the version tag
@pytest.mark.parametrize("app,refuses", [("BambuStudio-02.04.99.55", False), ("BambuStudio-02.05.00.66", True),
                                          ("BambuStudio-02.08.03.66", True), ("OrcaSlicer-2.3.0", False), (None, False)])
def test_orca_cli_threshold_matches_what_was_measured(app, refuses):
    name, ver = mi._parse_version(app)
    assert bool(ver and name.lower().startswith("bambu") and ver[:3] >= mi.CLI_REFUSES_FROM) is refuses


# ------------------------------------------------------------------------------------------ paint decoder
@pytest.mark.parametrize("code,leaves", [("4", (1,)), ("8", (2,)), ("0C", (3,)), ("1C", (4,)), ("2C", (5,))])
def test_paint_strings_decode_to_their_extruder(code, leaves):
    assert mi._decode_paint(code) == leaves


def test_a_split_triangle_decodes_to_its_leaves_in_order():
    # the stream is written backwards: '841' is [split-in-2][extruder 1][extruder 2]; '88443' is a 4-way split
    assert mi._decode_paint("841") == (1, 2)
    assert mi._decode_paint("88443") == (1, 1, 2, 2)
    # and a split whose second child is itself split (nested), with an extended state: 1, [3+0, 2]
    assert mi._decode_paint("0C8141") == (1, 2, 3)


@pytest.mark.parametrize("bad", ["", "Z", "5", "x4", "841X"])
def test_a_damaged_paint_string_is_an_error_not_a_guess(bad):
    with pytest.raises(ValueError):
        mi._decode_paint(bad)


# ------------------------------------------------------------------------------------------ fail loudly
def _cube_mesh_xml(open_top=False, flip=False, scale=1.0):
    v = [(0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0), (0, 0, 10), (10, 0, 10), (10, 10, 10), (0, 10, 10)]
    t = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    if open_top:
        t = t[:2] + t[4:]
    if flip:
        t = [(a, c, b) for a, b, c in t]
    vx = "".join(f'<vertex x="{x * scale}" y="{y * scale}" z="{z * scale}"/>' for x, y, z in v)
    tx = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in t)
    return f"<mesh><vertices>{vx}</vertices><triangles>{tx}</triangles></mesh>"


def _write_3mf(path, mesh=None, unit="millimeter", item_tf="", head_extra="", obj_attr="", extra_files=None, body=None):
    model = (f'<?xml version="1.0"?><model unit="{unit}" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"{head_extra}>'
             f'<resources><object id="1" type="model"{obj_attr}>{mesh if mesh is not None else _cube_mesh_xml()}</object></resources>'
             f'<build><item objectid="1"{item_tf}/></build></model>') if body is None else body
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("3D/3dmodel.model", model)
        for n, d in (extra_files or {}).items():
            z.writestr(n, d)
    return path


def test_a_plain_cube_3mf_measures_exactly(tmp_path):
    r = load_model(_write_3mf(tmp_path / "c.3mf")).report()
    assert r["bbox_plate_mm"]["size"] == [10.0, 10.0, 10.0] and r["volume_plate_mm3"] == 1000.0 and r["surface_area_plate_mm2"] == 600.0
    assert r["all_watertight"] and r["filament_colours"] == []
    # no slicer colour data: the triangles are reported as belonging to no extruder, with no colour made up
    assert r["colours_used"] == {"unassigned": {"triangles": 12, "area_plate_mm2": 600.0, "colour": None}}


def test_the_files_declared_unit_is_converted(tmp_path):
    r = load_model(_write_3mf(tmp_path / "i.3mf", unit="inch")).report()
    assert r["bbox_plate_mm"]["size"] == [254.0, 254.0, 254.0]
    assert any("inch" in n for n in r["notes"])


def test_a_mirrored_build_item_does_not_turn_the_volume_negative(tmp_path):
    tf = ' transform="-1 0 0 0 1 0 0 0 1 0 0 0"'
    r = load_model(_write_3mf(tmp_path / "m.3mf", item_tf=tf)).report()
    assert r["volume_plate_mm3"] == 1000.0 and r["bbox_plate_mm"]["min"][0] == -10.0


def test_a_mesh_with_a_hole_is_not_watertight_and_gives_no_volume(tmp_path):
    r = load_model(_write_3mf(tmp_path / "o.3mf", mesh=_cube_mesh_xml(open_top=True))).report()
    assert r["all_watertight"] is False and r["volume_plate_mm3"] is None
    assert r["parts"][0]["open_edges"] == 4
    assert any("not watertight" in w and "4 open edges" in w for w in r["warnings"])


def test_an_inside_out_mesh_is_called_out(tmp_path):
    r = load_model(_write_3mf(tmp_path / "f.3mf", mesh=_cube_mesh_xml(flip=True))).report()
    assert r["parts"][0]["watertight"] is True and r["volume_plate_mm3"] == -1000.0
    assert any("inside out" in w for w in r["warnings"])


def test_a_part_with_the_attributes_in_another_order_loads_the_same(tmp_path):
    odd = _cube_mesh_xml().replace('<vertex x=', '<vertex z="0" x=', 1).replace('z="0" x="0" y="0" z="0"', 'z="0" x="0" y="0"')
    r = load_model(_write_3mf(tmp_path / "a.3mf", mesh=odd)).report()
    assert r["triangles"] == 12 and r["bbox_plate_mm"]["size"] == [10.0, 10.0, 10.0]


def test_a_size_that_is_clearly_a_units_mistake_is_warned(tmp_path):
    r = load_model(_write_3mf(tmp_path / "t.3mf", mesh=_cube_mesh_xml(scale=0.01))).report()
    assert r["size_looks_wrong"] is True and any("units mistake" in w for w in r["warnings"])


def _refused(path, fragment):
    with pytest.raises(ModelImportError) as e:
        load_model(path)
    assert fragment in e.value.reason, e.value.reason
    return e.value.reason


def test_a_cut_short_download_is_refused_in_plain_english(tmp_path):
    cut = tmp_path / "cut.3mf"
    cut.write_bytes(GINGER.read_bytes()[:200_000])
    _refused(cut, "not a valid 3MF")


def test_a_file_that_is_not_a_3mf_is_refused(tmp_path):
    p = tmp_path / "x.3mf"
    p.write_bytes(b"this is not a zip")
    _refused(p, "not a valid 3MF")


def test_an_empty_file_and_a_missing_file_and_a_wrong_kind_are_refused(tmp_path):
    e = tmp_path / "e.stl"
    e.write_bytes(b"")
    _refused(e, "empty")
    _refused(tmp_path / "nope.3mf", "could not be opened")
    w = tmp_path / "a.obj"
    w.write_text("v 0 0 0")
    _refused(w, "not an STL or 3MF")


def test_a_zip_without_a_model_is_refused(tmp_path):
    p = tmp_path / "z.3mf"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("readme.txt", "hi")
    _refused(p, "no 3D/3dmodel.model")


def test_a_triangle_pointing_at_a_missing_corner_is_refused(tmp_path):
    bad = _cube_mesh_xml().replace('v3="7"', 'v3="99"', 1)
    _refused(_write_3mf(tmp_path / "b.3mf", mesh=bad), "does not exist")


def test_an_empty_build_plate_is_refused(tmp_path):
    body = '<model unit="millimeter"><resources><object id="1">' + _cube_mesh_xml() + "</object></resources><build></build></model>"
    _refused(_write_3mf(tmp_path / "n.3mf", body=body), "nothing on its build plate")


def test_a_missing_object_is_refused(tmp_path):
    body = '<model unit="millimeter"><resources></resources><build><item objectid="7"/></build></model>'
    _refused(_write_3mf(tmp_path / "m.3mf", body=body), "not in the file")


def test_colour_features_it_cannot_read_are_refused_rather_than_dropped(tmp_path):
    cg = '<resources><m:colorgroup id="5"><m:color color="#FF0000"/></m:colorgroup>'
    body = ('<model unit="millimeter" xmlns:m="http://schemas.microsoft.com/3dmanufacturing/material/2015/02">' + cg +
            f'<object id="1">{_cube_mesh_xml()}</object></resources><build><item objectid="1"/></build></model>')
    _refused(_write_3mf(tmp_path / "c.3mf", body=body), "per-triangle colour groups")
    tri = _cube_mesh_xml().replace('<triangle v1="0"', '<triangle p1="0" v1="0"', 1)
    _refused(_write_3mf(tmp_path / "p.3mf", mesh=tri.replace('<vertex x="0" y="0" z="0"/>', '<vertex z="0" y="0" x="0"/>', 1)), "own colour")


def test_an_extension_it_does_not_implement_is_refused(tmp_path):
    _refused(_write_3mf(tmp_path / "e.3mf", head_extra=' requiredextensions="s"'), "extension ('s')")


def test_damaged_colour_painting_is_refused_not_ignored(tmp_path):
    mesh = _cube_mesh_xml().replace('<triangle v1="0" v2="2" v3="1"/>', '<triangle v1="0" v2="2" v3="1" paint_color="Q9"/>')
    _refused(_write_3mf(tmp_path / "pc.3mf", mesh=mesh), "colours cannot be trusted")


def test_a_model_that_is_too_detailed_is_refused_not_hung(tmp_path, monkeypatch):
    monkeypatch.setattr(mi, "MAX_TRIANGLES", 5)
    _refused(_write_3mf(tmp_path / "big.3mf"), "more than the 5")


def test_objects_nested_in_a_loop_are_refused(tmp_path):
    body = ('<model unit="millimeter"><resources><object id="1"><components><component objectid="2"/></components></object>'
            '<object id="2"><components><component objectid="1"/></components></object></resources>'
            '<build><item objectid="1"/></build></model>')
    _refused(_write_3mf(tmp_path / "loop.3mf", body=body), "loop")


# ------------------------------------------------------------------------------------------ STL
def _binary_stl(tris):
    out = bytearray(b"\0" * 80) + struct.pack("<I", len(tris))
    for t in tris:
        out += struct.pack("<12fH", 0, 0, 0, *[c for v in t for c in v], 0)
    return bytes(out)


CUBE_TRIS = [((0, 0, 0), (10, 10, 0), (10, 0, 0)), ((0, 0, 0), (0, 10, 0), (10, 10, 0)), ((0, 0, 10), (10, 0, 10), (10, 10, 10)),
             ((0, 0, 10), (10, 10, 10), (0, 10, 10)), ((0, 0, 0), (10, 0, 0), (10, 0, 10)), ((0, 0, 0), (10, 0, 10), (0, 0, 10)),
             ((10, 0, 0), (10, 10, 0), (10, 10, 10)), ((10, 0, 0), (10, 10, 10), (10, 0, 10)),
             ((10, 10, 0), (0, 10, 0), (0, 10, 10)), ((10, 10, 0), (0, 10, 10), (10, 10, 10)),
             ((0, 10, 0), (0, 0, 0), (0, 0, 10)), ((0, 10, 0), (0, 0, 10), (0, 10, 10))]


def test_binary_stl_cube_has_the_right_volume_and_one_part(tmp_path):
    p = tmp_path / "cube.stl"
    p.write_bytes(_binary_stl(CUBE_TRIS))
    m = load_model(p)
    r = m.report()
    assert r["part_count"] == 1 and r["parts"][0]["name"] == "cube" and r["volume_plate_mm3"] == 1000.0 and r["all_watertight"]
    assert any("no unit" in n for n in r["notes"])


def test_ascii_stl_cube_matches_the_binary_one(tmp_path):
    txt = "solid c\n" + "".join("facet normal 0 0 0\nouter loop\n" + "".join(f"vertex {x} {y} {z}\n" for x, y, z in t) + "endloop\nendfacet\n"
                                for t in CUBE_TRIS) + "endsolid c\n"
    p = tmp_path / "a.stl"
    p.write_text(txt)
    assert load_model(p).report()["volume_plate_mm3"] == 1000.0


def test_a_truncated_binary_stl_is_refused(tmp_path):
    p = tmp_path / "t.stl"
    p.write_bytes(_binary_stl(CUBE_TRIS)[:-30])
    _refused(p, "not a readable STL")


# ------------------------------------------------------------------------------------------ the slicer's part list
def _two_part_3mf(path, faces=12, subtype2="normal_part", far=1000):
    comps = ('<components><component objectid="2"/>'
             f'<component objectid="3" transform="1 0 0 0 1 0 0 0 1 {far} 0 0"/></components>')
    body = ('<model unit="millimeter"><resources>'
            f'<object id="2">{_cube_mesh_xml()}</object><object id="3">{_cube_mesh_xml()}</object>'
            f'<object id="1">{comps}</object></resources><build><item objectid="1"/></build></model>')
    cfg = ('<config><object id="1"><metadata key="name" value="Thing"/><metadata key="extruder" value="2"/>'
           f'<part id="1" subtype="normal_part"><metadata key="name" value="Body"/><mesh_stat face_count="{faces}"/></part>'
           f'<part id="2" subtype="{subtype2}"><metadata key="name" value="Hole"/><metadata key="extruder" value="3"/>'
           '<mesh_stat face_count="12"/></part></object></config>')
    return _write_3mf(path, body=body, extra_files={"Metadata/model_settings.config": cfg})


def test_a_negative_part_is_listed_but_does_not_count_as_the_model(tmp_path):
    r = load_model(_two_part_3mf(tmp_path / "n.3mf", subtype2="negative_part")).report()
    assert [(p["name"], p["role"]) for p in r["parts"]] == [("Body", "normal_part"), ("Hole", "negative_part")]
    assert r["part_count"] == 2 and r["printing_part_count"] == 1
    assert r["bbox_plate_mm"]["size"] == [10.0, 10.0, 10.0] and r["triangles"] == 12 and r["volume_plate_mm3"] == 1000.0
    assert [p["extruder"] for p in r["parts"]] == [2, 3]            # per-part extruder beats the object's


def test_two_normal_parts_are_both_counted(tmp_path):
    r = load_model(_two_part_3mf(tmp_path / "t.3mf")).report()
    assert r["printing_part_count"] == 2 and r["bbox_plate_mm"]["size"][0] == 1010.0 and r["volume_plate_mm3"] == 2000.0


def test_a_slicer_name_that_does_not_match_the_mesh_is_not_trusted_and_says_so(tmp_path):
    r = load_model(_two_part_3mf(tmp_path / "w.3mf", faces=99)).report()
    assert r["parts"][0]["name"] != "Body" and r["parts"][0]["name"].startswith("Object 1")
    assert any("recorded 99 faces" in w for w in r["warnings"])


# ------------------------------------------------------------------------------------------ one limit, applied to the whole model
def test_the_limit_applies_to_the_whole_model_not_only_to_each_mesh(tmp_path, monkeypatch):
    # two meshes of 12 triangles: each is UNDER a limit of 20, together (24) they are over it
    p = _two_part_3mf(tmp_path / "two.3mf")
    monkeypatch.setattr(mi, "MAX_TRIANGLES", 20)
    reason = _refused(p, "24 triangles, more than the 20")
    assert "24" in reason
    monkeypatch.setattr(mi, "MAX_TRIANGLES", 24)
    assert load_model(p).report()["triangles"] == 24


# ------------------------------------------------------------------------------------------ never silent
def test_a_damaged_part_list_is_said_not_swallowed(tmp_path):
    p = _two_part_3mf(tmp_path / "d.3mf", subtype2="negative_part")
    q = tmp_path / "d2.3mf"
    with zipfile.ZipFile(p) as zin, zipfile.ZipFile(q, "w") as zout:
        for n in zin.namelist():
            zout.writestr(n, "<config><object" if n == "Metadata/model_settings.config" else zin.read(n))
    r = load_model(q).report()
    assert any("part list" in w and "damaged" in w and "negative part" in w for w in r["warnings"])
    assert r["printing_part_count"] == 2                     # and that is exactly the wrong answer the warning is for


def test_damaged_slicer_settings_are_said_not_swallowed(tmp_path):
    p = _write_3mf(tmp_path / "s.3mf", extra_files={"Metadata/project_settings.config": "{not json"})
    r = load_model(p).report()
    assert any("project_settings" in w and "filament colours are missing" in w for w in r["warnings"])


def test_a_file_with_no_slicer_settings_at_all_has_nothing_to_warn_about(tmp_path):
    assert load_model(_write_3mf(tmp_path / "plain.3mf")).report()["warnings"] == []


def test_a_prusaslicer_export_says_its_names_and_extruders_were_not_read(tmp_path):
    p = _write_3mf(tmp_path / "prusa.3mf", extra_files={"Metadata/Slic3r_PE_model.config": "<config/>"})
    r = load_model(p).report()
    assert any("PrusaSlicer" in w and "not read" in w for w in r["warnings"])


# ---- memory: the importer runs in the HUB process (cad/meshwork.py) -------------------------------------------------------
class _NoSlowPath:
    def findall(self, *a, **k):
        raise AssertionError("the generic (slow) path ran on a file in the layout every slicer writes")


def test_a_file_in_the_slicer_layout_takes_the_fast_path(tmp_path, monkeypatch):
    """`<triangle` also begins the `<triangles>` container, and counting it made EVERY real mesh look one triangle short of the
    fast path's count, so the fast path was never trusted and every 3MF went the slow way (found: the real Pocket Cat
    peaked at 1.84 GB loading; 0.32 GB on the fast path). MUTATION: count `<triangle` alone in `_parse_mesh` -> fails."""
    mesh = _cube_mesh_xml().replace('<triangle v1="0" v2="2" v3="1"/>', '<triangle v1="0" v2="2" v3="1" paint_color="8"/>')
    monkeypatch.setattr(mi, "_TAG_RE", _NoSlowPath())
    r = load_model(_write_3mf(tmp_path / "fast.3mf", mesh=mesh)).report()
    assert r["triangles"] == 12 and r["volume_plate_mm3"] == 1000.0


def test_a_file_the_fast_path_cannot_read_still_goes_the_slow_way(tmp_path, monkeypatch):
    """The other half: attributes in another order are not the fast layout, so the counts disagree and the generic path reads it."""
    odd = _cube_mesh_xml().replace('<triangle v1="0" v2="2" v3="1"/>', '<triangle v3="1" v1="0" v2="2"/>')
    monkeypatch.setattr(mi, "_TAG_RE", _NoSlowPath())
    with pytest.raises(AssertionError, match="slow"):
        load_model(_write_3mf(tmp_path / "slow.3mf", mesh=odd))
    monkeypatch.undo()
    assert load_model(_write_3mf(tmp_path / "slow2.3mf", mesh=odd)).report()["triangles"] == 12


@needs_real_kitty
def test_loading_the_real_kitty_stays_well_under_the_per_process_memory_ceiling():
    """The Mac mini SIGTERMs any Python over 2,000 MB, and a customer's hub does this load in its own process. Measured in a
    fresh interpreter: 1,840 MB (slow path, three copies of the 131 MB model text), 319 MB after."""
    import subprocess
    import sys
    code = ("import resource, sys; from printerpilot_hub.cad.model_import import load_model; "
            f"m = load_model({str(REAL_KITTY)!r}); assert sum(p.mesh.n_triangles for p in m.parts) == 1503010; "
            "print(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)")
    out = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, check=True)
    peak = int(out.stdout.strip())
    peak_mb = peak / (1024 * 1024) if sys.platform == "darwin" else peak / 1024          # bytes on macOS, KiB on Linux
    assert peak_mb < 700, f"loading the real Pocket Cat peaked at {peak_mb:.0f} MB"
