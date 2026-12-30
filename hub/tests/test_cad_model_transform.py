"""Turning, mirroring, laying flat, splitting and measuring a model the customer already has (cad/model_transform.py,
cad/model_split.py), in-process, on real small meshes and the committed real 3MFs.

Every result is SAVED and READ BACK from disk (with ``model_import`` for a 3MF, and with ``mesh_helpers``' own STL reader,
which shares no code with the writer, for an STL), because what matters is the file the slicer will be given.

THREAT MODEL: a customer's honest mistakes and ordinary files. Mutation notes are on the tests that pin a rule.
"""
from __future__ import annotations

import math
import re
import zipfile
from pathlib import Path

import pytest

np = pytest.importorskip("numpy", reason="the CAD kernel's Python packages are not installed (Windows: slice W7)")

import mesh_helpers as M
from printerpilot_hub.cad import model_split as SP
from printerpilot_hub.cad import model_transform as T
from printerpilot_hub.cad.model_edit import ModelEditError, save_3mf
from printerpilot_hub.cad.model_import import load_model

FIX = Path(__file__).parent / "fixtures" / "cad_import"
GINGER, KITTY = FIX / "gardengnome.3mf", FIX / "cat_like.3mf"


def outward(v, t):
    """Wind every triangle of a CONVEX mesh to face away from its middle."""
    v = np.asarray(v, float)
    c = v.mean(axis=0)
    out = []
    for a, b, d in t:
        n = np.cross(v[b] - v[a], v[d] - v[a])
        out.append((a, b, d) if np.dot(n, v[a] - c) > 0 else (a, d, b))
    return v, np.array(out)


def wedge():
    """A 20 (x) by 10 (y) by 10 (z) right-angled wedge: upright wall at x = 0, a slope x + 2z = 20 running down to x = 20."""
    v = [(0, 0, 0), (20, 0, 0), (0, 0, 10), (0, 10, 0), (20, 10, 0), (0, 10, 10)]
    t = [(0, 1, 2), (3, 4, 5), (0, 1, 4), (0, 4, 3), (0, 2, 5), (0, 5, 3), (1, 2, 5), (1, 5, 4)]
    return outward(v, t)


def two_cubes():
    """A 10 mm cube and, apart from it, a 5 mm one: two pieces in one STL."""
    v1, t1 = M.cube(10.0)
    v2, t2 = M.cube(5.0, at=(20.0, 0.0, 0.0))
    return np.concatenate([v1, v2]), np.concatenate([t1, t2 + len(v1)])


@pytest.fixture
def wedge_stl(tmp_path):
    return M.write_stl(tmp_path / "wedge.stl", *wedge())


def saved_stl(r, tmp_path, name="out.stl"):
    p = tmp_path / name
    T.save_stl(r.model, p)
    return p, M.solid_facts(p)


# ------------------------------------------------------------------------------------------------ rotate
def test_a_quarter_turn_swaps_the_sizes_and_the_model_still_stands_on_the_bed(wedge_stl, tmp_path):
    """MUTATION: drop the settle (``d``) -> the turned wedge hangs 5 mm below the bed; turn the wrong way -> the upright wall
    puts the slope's foot at y = 0 instead of y = 10."""
    r = T.rotate(load_model(wedge_stl), "x", 90)
    p, f = saved_stl(r, tmp_path)
    assert f["closed"] and f["volume"] == pytest.approx(1000.0, abs=1e-3)            # 20 x 10 x 10 / 2, still outward
    assert list(f["max"] - f["min"]) == pytest.approx([20, 10, 10], abs=1e-4)
    assert f["min"][2] == pytest.approx(0.0, abs=1e-5)
    # footprint middle kept: x 0..20, y 0..10 before; after a turn about x the y extent is the old z extent, re-centred on y = 5
    assert (f["min"][0], f["max"][0], f["min"][1], f["max"][1]) == pytest.approx((0, 20, 0, 10), abs=1e-4)
    v, _t = M.read_stl(p)
    # +90 about x takes +z to -y, so the slope's foot (old x = 20, z = 0) ends on the HIGH y side, the tip of the wedge on the low
    foot = v[np.abs(v[:, 0] - 20) < 1e-4]
    assert len(foot) == 2 and np.allclose(foot[:, 1], 10.0, atol=1e-4)


def test_a_full_turn_and_a_wrong_axis_are_refused_in_words(wedge_stl):
    m = load_model(wedge_stl)
    with pytest.raises(ModelEditError, match="all the way round"):
        T.rotate(m, "z", 360)
    with pytest.raises(ModelEditError, match="x, y or z"):
        T.rotate(m, "w", 90)
    with pytest.raises(ModelEditError, match="number of degrees"):
        T.rotate(m, "z", float("nan"))


def test_turning_a_painted_3mf_keeps_every_triangle_and_its_paint_byte_for_byte(tmp_path):
    """The kitty-like file has split-painted (brushed) triangles, whose paint text depends on corner ORDER. A turn must leave
    the triangle list as it was in the file. MUTATION: reorder corners in ``_apply_whole`` for a turn (``flip = True``) ->
    the triangle block differs; drop ``_topology=None`` -> no effect on this test (pinned below by the watertight read-back)."""
    src = load_model(KITTY)
    before = src.report()
    r = T.rotate(src, "y", 30)
    out = tmp_path / "kitty turned.3mf"
    save_3mf(r, out)
    after = load_model(out).report()
    assert after["all_watertight"] and after["part_count"] == before["part_count"]
    assert after["colours_used"] == before["colours_used"]
    assert after["volume_plate_mm3"] == pytest.approx(before["volume_plate_mm3"], rel=1e-6)
    assert after["bbox_plate_mm"]["min"][2] == pytest.approx(0.0, abs=1e-6)

    def tris(p):
        with zipfile.ZipFile(p) as z:
            body = z.read("3D/Objects/object_1.model")
        return re.findall(rb"<triangles>.*?</triangles>", body, re.S)
    assert tris(out) == tris(KITTY)                       # every triangle line, paint text included, unchanged


@pytest.fixture(scope="module")
def ginger():
    return load_model(GINGER)


def test_the_real_gardengnome_man_stood_up_keeps_all_fifteen_parts_and_their_colours(ginger, tmp_path):
    before = ginger.report()
    r = T.rotate(ginger, "x", 90)
    out = tmp_path / "standing.3mf"
    save_3mf(r, out)
    after = load_model(out).report()
    assert after["part_count"] == 15 and after["all_watertight"]
    s0, s1 = before["bbox_plate_mm"]["size"], after["bbox_plate_mm"]["size"]
    assert s1 == pytest.approx([s0[0], s0[2], s0[1]], abs=1e-3)                    # lying flat -> standing up
    assert after["bbox_plate_mm"]["min"][2] == pytest.approx(0.0, abs=1e-6)
    assert after["volume_plate_mm3"] == pytest.approx(before["volume_plate_mm3"], rel=1e-6)
    assert {k: v["triangles"] for k, v in after["colours_used"].items()} == {k: v["triangles"] for k, v in before["colours_used"].items()}


# ------------------------------------------------------------------------------------------------ mirror
def test_a_mirror_puts_left_on_the_right_and_stays_a_solid_facing_outward(wedge_stl, tmp_path):
    """MUTATION: skip the corner-order reversal for a mirror -> the read-back volume is NEGATIVE (inside out)."""
    r = T.mirror(load_model(wedge_stl), "x")
    p, f = saved_stl(r, tmp_path)
    assert f["closed"] and f["volume"] == pytest.approx(1000.0, abs=1e-3)
    v, _t = M.read_stl(p)
    top = v[np.abs(v[:, 2] - 10) < 1e-4]
    assert len(top) == 2 and np.allclose(top[:, 0], 20.0, atol=1e-4)               # the upright wall moved from x = 0 to x = 20
    assert (f["min"][0], f["max"][0]) == pytest.approx((0, 20), abs=1e-4)


def test_mirroring_the_real_3mf_keeps_its_volume_and_colours(ginger, tmp_path):
    before = ginger.report()
    out = tmp_path / "mirrored.3mf"
    save_3mf(T.mirror(ginger, "y"), out)
    after = load_model(out).report()
    assert after["all_watertight"] and not [w for w in after["warnings"] if "inside out" in w]
    assert after["volume_plate_mm3"] == pytest.approx(before["volume_plate_mm3"], rel=1e-6)
    assert after["colours_used"].keys() == before["colours_used"].keys()


def test_brushed_colours_are_refused_for_a_mirror_rather_than_scrambled():
    """MUTATION: drop the split-paint refusal -> the mirror is made and the brushed colours are silently wrong."""
    with pytest.raises(ModelEditError, match="brushed onto it") as e:
        T.mirror(load_model(KITTY), "x")
    assert "turning it here keeps its colours" in e.value.reason


# ------------------------------------------------------------------------------------------------ lay flat
def test_lay_flat_puts_the_tapped_slope_on_the_bed(wedge_stl, tmp_path):
    """The slope's four corners must end on the bed. MUTATION: point the face UP (target (0, 0, 1) in ``_down_rotation``) ->
    the bbox is the same size but only two corners touch the bed."""
    n = (1 / math.sqrt(5), 0.0, 2 / math.sqrt(5))
    r = T.lay_flat(load_model(wedge_stl), [10.0, 5.0, 5.0], list(n))
    p, f = saved_stl(r, tmp_path)
    assert f["closed"] and f["volume"] == pytest.approx(1000.0, abs=1e-3)
    assert f["max"][2] - f["min"][2] == pytest.approx(20 / math.sqrt(5), abs=1e-4)  # the wedge's height above its slope
    v, _t = M.read_stl(p)
    assert (np.abs(v[:, 2]) < 1e-4).sum() == 4
    assert r.info["face_height_plate_mm"] == pytest.approx(0.0, abs=1e-4) and r.warnings == []


def test_lay_flat_refuses_a_point_off_the_model_and_a_direction_that_does_not_match(wedge_stl):
    m = load_model(wedge_stl)
    with pytest.raises(ModelEditError, match="not on the model's surface"):
        T.lay_flat(m, [100.0, 100.0, 100.0], [0, 0, 1])
    with pytest.raises(ModelEditError, match="does not match"):
        T.lay_flat(m, [10.0, 5.0, 5.0], [-1, 0, 0])                                # the slope faces +x/+z, not -x
    with pytest.raises(ModelEditError, match="zero length"):
        T.lay_flat(m, [10.0, 5.0, 5.0], [0, 0, 0])


def test_lay_flat_says_when_the_chosen_face_cannot_reach_the_bed(tmp_path):
    """The small cube's top is turned down, but the big cube is taller, so after the half-turn the small cube's top sits 5 mm up.
    MUTATION: drop the warning -> it is silent."""
    stl = M.write_stl(tmp_path / "two.stl", *two_cubes())
    r = T.lay_flat(load_model(stl), [22.5, 2.5, 5.0], [0, 0, 1])
    assert r.info["face_height_plate_mm"] == pytest.approx(5.0, abs=1e-6)
    assert r.warnings and "5.00 mm above the bed" in r.warnings[0]


# ------------------------------------------------------------------------------------------------ measure
def test_measure_is_arithmetic_and_snap_moves_each_point_to_the_nearest_corner(tmp_path):
    """MUTATION: return the snapped points but measure the unsnapped ones -> the distance is not 20 * sqrt(3)."""
    cube = load_model(M.write_stl(tmp_path / "c.stl", *M.cube(20.0)))
    plain = T.measure(None, [0, 0, 0], [3, 4, 12])
    assert plain["distance_mm"] == 13.0 and (plain["dx_mm"], plain["dy_mm"], plain["dz_mm"]) == (3, 4, 12)
    s = T.measure(cube, [0.3, -0.2, 0.1], [19.6, 20.2, 19.9], snap=True)
    assert s["a"] == [0, 0, 0] and s["b"] == [20, 20, 20]
    assert s["distance_mm"] == pytest.approx(20 * math.sqrt(3), abs=1e-6)
    assert s["snapped"]["a"]["moved_mm"] == pytest.approx(math.sqrt(0.09 + 0.04 + 0.01), abs=1e-6)
    with pytest.raises(ModelEditError, match="three numbers"):
        T.measure(None, [0, 0], [1, 1, 1])


# ------------------------------------------------------------------------------------------------ split
def test_split_makes_each_loose_piece_its_own_object_standing_on_the_bed(tmp_path):
    """MUTATION: group triangles by part instead of by connected corners -> one object; drop the lowering -> fine here (both
    already stand on the bed), pinned by the next test."""
    stl = M.write_stl(tmp_path / "two.stl", *two_cubes())
    r = SP.split(load_model(stl))
    out = tmp_path / "two (split).3mf"
    SP.save_split_3mf(r, out)
    rep = load_model(out).report()
    assert rep["part_count"] == 2 and rep["all_watertight"]
    vols = sorted(p["volume_plate_mm3"] for p in rep["parts"])
    assert vols == pytest.approx([125.0, 1000.0], abs=1e-6)
    assert [p["bbox_plate_mm"]["min"][0] for p in rep["parts"]] == pytest.approx([0.0, 20.0], abs=1e-6)   # where they were
    assert [p["name"] for p in rep["parts"]] == ["two piece 1 (build item 1)", "two piece 2 (build item 2)"]
    with zipfile.ZipFile(out) as z:
        assert "Metadata/plate_1.png" in z.namelist() and z.testzip() is None


def test_split_lowers_a_floating_piece_and_keeps_colours_of_a_painted_file(tmp_path):
    """Every part of the garden gnome is one piece, so it splits into its 15 parts as 15 objects, each now on the bed, with
    exactly the paint it had. MUTATION: write every triangle unpainted -> the colour counts differ."""
    src = load_model(GINGER)
    r = SP.split(src)
    out = tmp_path / "g.3mf"
    SP.save_split_3mf(r, out)
    rep = load_model(out).report()
    before = src.report()
    assert rep["part_count"] == 15
    assert all(p["bbox_plate_mm"]["min"][2] == pytest.approx(0.0, abs=1e-6) for p in rep["parts"])
    assert {k: v["triangles"] for k, v in rep["colours_used"].items()} == {k: v["triangles"] for k, v in before["colours_used"].items()}
    assert rep["filament_colours"] == before["filament_colours"]                    # the slicer settings came along
    assert any("Arrange" in w for w in r.warnings)                                   # decorations now sit over the body


def test_split_keeps_brushed_paint_text_exactly(tmp_path):
    src = load_model(KITTY)
    out = tmp_path / "k.3mf"
    SP.save_split_3mf(SP.split(src), out)
    rep = load_model(out).report()
    assert rep["colours_used"] == src.report()["colours_used"]
    assert sum(p["split_painted_triangles"] for p in rep["parts"]) == sum(p["split_painted_triangles"] for p in src.report()["parts"]) > 0


def test_a_model_that_is_one_piece_is_refused_for_split(wedge_stl):
    with pytest.raises(ModelEditError, match="already one piece"):
        SP.split(load_model(wedge_stl))


def test_a_3mf_whose_meshes_are_its_build_objects_can_be_turned_and_saved(tmp_path):
    """PrusaSlicer and most CAD programs write each mesh AS its build object (no components). ``save_3mf`` used to refuse
    every such part. The split's own output is exactly that layout. MUTATION: restore ``src_depth != 1`` as an outright
    refusal in ``save_3mf`` -> 'not a direct component'."""
    split_out = tmp_path / "s.3mf"
    SP.save_split_3mf(SP.split(load_model(M.write_stl(tmp_path / "two.stl", *two_cubes()))), split_out)
    m = load_model(split_out)
    assert all(p.src_depth == 0 for p in m.parts)
    out = tmp_path / "s turned.3mf"
    save_3mf(T.rotate(m, "z", 90), out)
    rep = load_model(out).report()
    assert rep["all_watertight"] and rep["bbox_plate_mm"]["size"][0] == pytest.approx(10.0, abs=1e-6)   # was 25 across x
