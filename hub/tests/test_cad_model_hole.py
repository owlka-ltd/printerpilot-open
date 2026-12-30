"""The second CAD editing verb: cut a blind hole into one part (cad/model_hole.py).

ANCHOR. gardengnome.3mf is stretched (brown body to 18 mm, see test_cad_model_edit.py) and then given the pencil hole the
hand-made topper has: a hexagon 7.8 mm across flats, centred 9.0 mm up and on the middle of the model, running along Y from
the crotch to Y = 133.871. The hand-made file (gardengnome_PENCIL_TOPPER_v4_FINAL_18mm.3mf) is compared for the hole
only: the headline is the brown surface area, which the hole walls and end add to, 8821.63 mm2 in the object frame.

SYNTHETIC. The gardengnome has one hole shape, one direction, one axis, a curved entrance and no split-painted triangles, so
everything that depends on those is checked on small boxes built here: a hole in every axis and direction, a round hole,
a turned hexagon, a face made of many small triangles (so the cut has to repair the neighbours it did not touch), colour of
the walls, every refusal, a hole cut after a stretch, two holes, and a saved file read back.
"""
from __future__ import annotations

import math
import re
import zipfile
from pathlib import Path

import pytest

from printerpilot_hub.cad import model_import as mi
from printerpilot_hub.cad import model_preview as mp
from printerpilot_hub.cad.model_edit import ModelEditError, save_3mf, scale_part
from printerpilot_hub.cad.model_hole import cut_hole
from printerpilot_hub.cad.model_import import load_model

FIX = Path(__file__).parent / "fixtures" / "cad_import"
GINGER, TOPPER = FIX / "gardengnome.3mf", FIX / "gardengnome_PENCIL_TOPPER_v4_FINAL_18mm.3mf"
BODY = "Lebkuchenmann v4-SOLID-1"
HAND_BROWN_OBJECT_MM2 = 8821.63          # the hand-made file's brown surface area, object frame (stated in the job; re-read below)
HAND_BROWN_PLATE_MM2 = 18439.75


def _rep(m, frame="plate"):
    return m.report(frame)


# ------------------------------------------------------------------------------------------ the real file
@pytest.fixture(scope="module")
def src():
    return load_model(GINGER)


@pytest.fixture(scope="module")
def hand():
    return load_model(TOPPER)


@pytest.fixture(scope="module")
def stretched(src):
    return scale_part(src, BODY, "z", to_size_mm=18, stretch_extruder=2)


@pytest.fixture(scope="module")
def holed(stretched):
    return cut_hole(stretched, BODY, "y", at=(128.0, 9.0), shape="hex", size_mm=7.8, end_mm=133.8709)


def test_hand_made_numbers_are_what_the_job_says(hand):
    brown = _rep(hand, "object")["parts"][0]["colours_used"]["2"]["area_object_mm2"]
    assert brown == HAND_BROWN_OBJECT_MM2
    assert _rep(hand)["parts"][0]["colours_used"]["2"]["area_plate_mm2"] == HAND_BROWN_PLATE_MM2


def test_brown_area_after_stretch_then_cut_lands_on_the_hand_made_number(stretched, holed, hand):
    before = _rep(stretched.model, "object")["parts"][0]["colours_used"]["2"]["area_object_mm2"]
    after = _rep(holed.model, "object")["parts"][0]["colours_used"]["2"]["area_object_mm2"]
    theirs = _rep(hand, "object")["parts"][0]["colours_used"]["2"]["area_object_mm2"]
    assert before == pytest.approx(8165.41, abs=0.01)                    # the stretch alone: the number the last round accounted for
    assert after == pytest.approx(theirs, abs=0.01) == pytest.approx(HAND_BROWN_OBJECT_MM2, abs=0.01)
    assert _rep(holed.model)["parts"][0]["colours_used"]["2"]["area_plate_mm2"] == pytest.approx(HAND_BROWN_PLATE_MM2, abs=0.01)


def test_all_fifteen_meshes_stay_watertight_and_nothing_else_changed(stretched, holed):
    r, s = _rep(holed.model), _rep(stretched.model)
    assert r["part_count"] == 15 and r["all_watertight"] and all(p["watertight"] for p in r["parts"])
    assert not r["warnings"] or r["warnings"] == s["warnings"]
    for a, b in zip(s["parts"][1:], r["parts"][1:]):                     # the other 14 parts are the very same meshes
        assert b == a
    assert [p["name"] for p in r["parts"]] == [p["name"] for p in s["parts"]]
    assert [p["extruder"] for p in r["parts"]] == [p["extruder"] for p in s["parts"]]
    assert r["bbox_plate_mm"] == s["bbox_plate_mm"]                      # a hole inside the body does not change its extent


def test_colours_survive_the_cut(stretched, holed):
    a = _rep(stretched.model, "object")["parts"][0]["colours_used"]
    b = _rep(holed.model, "object")["parts"][0]["colours_used"]
    assert set(a) == set(b) == {"1", "2"}
    assert b["1"]["area_object_mm2"] == pytest.approx(a["1"]["area_object_mm2"], abs=0.01)     # the white base is untouched
    assert holed.wall_state == 2                                                                # the walls took the colour that was cut away


def test_the_hole_is_where_the_hand_made_one_is(holed, hand):
    """Along the middle of the hole the surfaces are: the crotch, then the hole's end. Same two places, same Y, in the hand-made file."""
    from printerpilot_hub.cad.model_hole import _hits

    def line(model):
        p = model.parts[0]
        pts = p.world_points("object")
        t = [tuple(p.mesh.triangles[3 * i:3 * i + 3]) for i in range(p.mesh.n_triangles)]
        return _hits([q[1] for q in pts], [q[0] for q in pts], [q[2] for q in pts], t, 0.0013, 2.5751)
    mine, theirs = line(holed.model), line(hand)
    assert mine == pytest.approx(theirs, abs=2e-3) and len(mine) == 2
    assert holed.end_plate_mm == pytest.approx(133.871, abs=1e-3)
    assert holed.entry_plate_mm == pytest.approx(83.687, abs=1e-3) and holed.depth_plate_mm == pytest.approx(50.183, abs=1e-3)


def test_the_hex_is_7_8_across_flats_9_007_across_corners_and_centred_9_mm_up(holed):
    p = holed.model.parts[0]
    end = [q for q in p.world_points("plate") if abs(q[1] - 133.8709) < 1e-4 and abs(q[0] - 128) < 5 and 4 < q[2] < 14]
    assert len(end) == 7                                                 # the six corners and the middle of the flat end
    zs, xs = sorted(q[2] for q in end), sorted(q[0] for q in end)
    assert zs[-1] - zs[0] == pytest.approx(7.8, abs=1e-6)                # across flats (up and down)
    assert xs[-1] - xs[0] == pytest.approx(9.0067, abs=1e-3)             # across corners
    assert (zs[-1] + zs[0]) / 2 == pytest.approx(9.0, abs=1e-6) and (xs[-1] + xs[0]) / 2 == pytest.approx(128.0, abs=1e-6)


def test_depth_and_end_give_the_same_hole(stretched, holed):
    again = cut_hole(stretched, BODY, "y", at=(128.0, 9.0), shape="hex", size_mm=7.8, depth_mm=holed.depth_plate_mm)
    assert again.model.parts[0].mesh.n_triangles == holed.model.parts[0].mesh.n_triangles
    assert _rep(again.model)["parts"][0]["volume_plate_mm3"] == pytest.approx(_rep(holed.model)["parts"][0]["volume_plate_mm3"], abs=0.01)


def test_the_input_model_is_not_modified(stretched, holed):
    assert holed.model.parts[0].mesh is not stretched.model.parts[0].mesh
    assert _rep(stretched.model, "object")["parts"][0]["colours_used"]["2"]["area_object_mm2"] == pytest.approx(8165.41, abs=0.01)


def test_the_volume_taken_out_is_the_hex_times_its_length(stretched, holed):
    """Hex area 0.866 * 7.8^2 = 52.69 mm2 over 50.18 mm is 2644; the cut also takes a little where the entrance is curved."""
    a = _rep(stretched.model)["parts"][0]["volume_plate_mm3"]
    b = _rep(holed.model)["parts"][0]["volume_plate_mm3"]
    assert a - b == pytest.approx(holed.volume_removed_plate_mm3, rel=1e-4)
    assert 2640 < a - b < 2700


# ------------------------------------------------------------------------------------------ writing it
@pytest.fixture(scope="module")
def written(holed, tmp_path_factory):
    out = tmp_path_factory.mktemp("h") / "topper_hole.3mf"
    return out, save_3mf(holed, out)


def test_the_saved_file_reloads_as_the_same_model_with_no_warnings(holed, written):
    out, _ = written
    back = load_model(out)
    a, b = _rep(holed.model), _rep(back)
    assert not back.warnings                                             # includes "the slicer recorded N faces but the model has M"
    assert b["all_watertight"] and b["part_count"] == 15 and b["triangles"] == a["triangles"]
    assert b["bbox_plate_mm"] == a["bbox_plate_mm"]
    for x, y in zip(a["parts"], b["parts"]):
        assert x["bbox_plate_mm"] == y["bbox_plate_mm"] and x["name"] == y["name"] and x["colours_used"] == y["colours_used"]
        assert x["volume_plate_mm3"] == pytest.approx(y["volume_plate_mm3"], abs=1e-3)
    assert b["parts"][0]["colours_used"]["2"]["area_plate_mm2"] == pytest.approx(HAND_BROWN_PLATE_MM2, abs=0.01)


def test_the_slicers_face_counts_follow_the_cut(holed, written):
    out, _ = written
    cfg = zipfile.ZipFile(out).read("Metadata/model_settings.config").decode()
    n_body = holed.model.parts[0].mesh.n_triangles
    assert f'<mesh_stat face_count="{n_body}"' in cfg
    assert f'<metadata face_count="{sum(p.mesh.n_triangles for p in holed.model.parts)}"/>' in cfg
    assert 'face_count="111264"' not in cfg


def test_the_original_is_untouched_and_the_previews_are_new(holed, written):
    out, info = written
    with zipfile.ZipFile(GINGER) as a, zipfile.ZipFile(out) as b:
        assert a.namelist() == b.namelist()
        assert b.read("Metadata/project_settings.config") == a.read("Metadata/project_settings.config")
        assert len(info["previews"]) == 8 and all(b.read(n) != a.read(n) for n in info["previews"])
        w, h, px = mp.decode_png(b.read("Metadata/plate_no_light_1.png"))
        assert bytes(mp.render_layers(holed.model, "iso", w, h)["flat"]) == px


# ------------------------------------------------------------------------------------------ synthetic parts
def _box(x0, y0, z0, sx, sy, sz, n=1):
    """A closed box, each face an n x n grid of quads (two triangles each), outward-facing, corners shared. -> (verts, tris, face id per tri)."""
    lo, size = (x0, y0, z0), (sx, sy, sz)
    verts, index, tris, face = [], {}, [], []

    def vid(p):
        k = tuple(round(c, 9) for c in p)
        if k not in index:
            index[k] = len(verts)
            verts.append(k)
        return index[k]
    for d in range(3):
        u_ax, v_ax = (d + 1) % 3, (d + 2) % 3
        for side in (0, 1):
            def pt(i, j):
                p = [0.0, 0.0, 0.0]
                p[d] = lo[d] + side * size[d]
                p[u_ax] = lo[u_ax] + size[u_ax] * i / n
                p[v_ax] = lo[v_ax] + size[v_ax] * j / n
                return vid(p)
            for i in range(n):
                for j in range(n):
                    a, b, c, e = pt(i, j), pt(i + 1, j), pt(i + 1, j + 1), pt(i, j + 1)
                    for t in (((a, b, c), (a, c, e)) if side else ((a, c, b), (a, e, c))):
                        tris.append(t)
                        face.append("xyz"[d] + str(side))
    return verts, tris, face


def _write(path, objects, item="", config=None, filament=None):
    """objects: [(verts, tris, paint per triangle: '' or paint_color text)]. They are the parts of one build object."""
    def mesh(i, v, t, pc):
        return (f'<object id="{i}" type="model"><mesh><vertices>' + "".join(f'<vertex x="{a}" y="{b}" z="{c}"/>' for a, b, c in v)
                + "</vertices><triangles>" + "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"' + (f' paint_color="{p}"' if p else "") + "/>"
                                                     for (a, b, c), p in zip(t, pc)) + "</triangles></mesh></object>")
    n = len(objects) + 1
    xml = ('<?xml version="1.0"?><model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"><resources>'
           + "".join(mesh(i, *o) for i, o in enumerate(objects, 1))
           + f'<object id="{n}" type="model"><components>' + "".join(f'<component objectid="{i}"/>' for i in range(1, n))
           + f'</components></object></resources><build><item objectid="{n}"{item}/></build></model>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>"); z.writestr("3D/3dmodel.model", xml)
        if config is not None:
            z.writestr("Metadata/model_settings.config", config)
        if filament is not None:
            z.writestr("Metadata/project_settings.config", '{"filament_colour": %s}' % filament)


def _cube(tmp_path, n=4, name="c.3mf", paint=None, item="", size=20.0):
    v, t, face = _box(0, 0, 0, size, size, size, n)
    pc = [paint(f) if paint else "" for f in face]
    p = tmp_path / name
    _write(p, [(v, t, pc)], item=item)
    return load_model(p), face


def _vol(model, i=0, frame="object"):
    return _rep(model, frame)["parts"][i][f"volume_{frame}_mm3"]


def _end_points(model, axis, end, centre, R, part=0, frame="object"):
    a = "xyz".index(axis)
    b, c = [i for i in range(3) if i != a]
    return [q for q in model.parts[part].world_points(frame) if abs(q[a] - end) < 1e-6
            and math.hypot(q[b] - centre[0], q[c] - centre[1]) <= R + 1e-6]


HEX_AREA = lambda af: math.sqrt(3) / 2 * af * af


@pytest.mark.parametrize("axis,at", [("x", (10, 10)), ("y", (10, 10)), ("z", (10, 10))])
def test_a_hex_hole_in_every_axis_takes_out_exactly_the_hexagon_times_the_depth(tmp_path, axis, at):
    m, _ = _cube(tmp_path)
    r = cut_hole(m, 1, axis, at=at, shape="hex", size_mm=6.0, depth_mm=8.0)
    rep = _rep(r.model, "object")
    assert rep["all_watertight"]
    assert rep["parts"][0]["volume_object_mm3"] == pytest.approx(8000.0 - HEX_AREA(6.0) * 8.0, abs=2e-3)
    assert (r.entry_plate_mm, r.end_plate_mm, r.depth_plate_mm) == pytest.approx((0.0, 8.0, 8.0))
    assert r.removed_triangles >= 2 and r.volume_removed_plate_mm3 == pytest.approx(HEX_AREA(6.0) * 8.0, abs=2e-3)


def test_direction_minus_enters_from_the_high_side(tmp_path):
    m, _ = _cube(tmp_path)
    r = cut_hole(m, 1, "z", at=(10, 10), shape="hex", size_mm=6.0, depth_mm=5.0, direction="-")
    assert (r.entry_plate_mm, r.end_plate_mm) == pytest.approx((20.0, 15.0))
    assert _vol(r.model) == pytest.approx(8000.0 - HEX_AREA(6.0) * 5.0, abs=2e-3)
    assert _rep(r.model)["all_watertight"] and len(_end_points(r.model, "z", 15.0, (10, 10), 3.5)) == 7


def test_end_mm_and_depth_mm_agree_and_end_mm_is_a_coordinate(tmp_path):
    m, _ = _cube(tmp_path)
    a = cut_hole(m, 1, "x", at=(10, 10), shape="hex", size_mm=6.0, end_mm=11.0)
    assert a.depth_plate_mm == pytest.approx(11.0) and _vol(a.model) == pytest.approx(8000.0 - HEX_AREA(6.0) * 11.0, abs=2e-3)


def test_a_round_hole_is_a_96_sided_polygon_on_the_circle(tmp_path):
    m, _ = _cube(tmp_path)
    r = cut_hole(m, 1, "z", at=(10, 10), shape="round", size_mm=7.0, depth_mm=6.0)
    area = 0.5 * 96 * 3.5 ** 2 * math.sin(2 * math.pi / 96)
    assert _vol(r.model) == pytest.approx(8000.0 - area * 6.0, abs=2e-3)
    assert (math.pi * 3.5 ** 2 - area) / (math.pi * 3.5 ** 2) < 1e-3          # within 0.1% of a true circle
    ends = _end_points(r.model, "z", 6.0, (10, 10), 3.6)
    assert len(ends) == 97 and all(abs(math.hypot(q[0] - 10, q[1] - 10) - 3.5) < 1e-9 for q in ends if q[0] != 10 or q[1] != 10)
    assert _rep(r.model)["all_watertight"]


def test_rotation_turns_the_hexagon(tmp_path):
    m, _ = _cube(tmp_path)
    ext = {}
    for rot in (0.0, 30.0):
        r = cut_hole(m, 1, "z", at=(10, 10), shape="hex", size_mm=6.0, depth_mm=5.0, rotation_deg=rot)
        pts = _end_points(r.model, "z", 5.0, (10, 10), 4.0)
        ext[rot] = (max(q[0] for q in pts) - min(q[0] for q in pts), max(q[1] for q in pts) - min(q[1] for q in pts))
    R = 6.0 / math.sqrt(3)
    assert ext[0.0] == pytest.approx((2 * R, 6.0), abs=1e-9)             # corners on the first sideways axis (x), flats facing y
    assert ext[30.0] == pytest.approx((6.0, 2 * R), abs=1e-9)


def test_the_hole_can_be_put_anywhere_on_the_face_and_close_to_an_edge(tmp_path):
    m, _ = _cube(tmp_path)
    r = cut_hole(m, 1, "z", at=(4.0, 15.5), shape="hex", size_mm=6.0, depth_mm=4.0)
    assert _vol(r.model) == pytest.approx(8000.0 - HEX_AREA(6.0) * 4.0, abs=2e-3) and _rep(r.model)["all_watertight"]
    r = cut_hole(m, 1, "z", at=(3.5, 10), shape="hex", size_mm=6.0, depth_mm=4.0, rotation_deg=30.0)   # 0.5 mm of wall left on one side
    assert _rep(r.model)["all_watertight"]


def test_a_face_of_many_small_triangles_is_cut_and_its_neighbours_stitched(tmp_path):
    """On a 12 x 12 grid the triangles the cut crosses have neighbours the cut does not reach. Those neighbours must be
    split along the new points or the mesh is left with cracks."""
    m, _ = _cube(tmp_path, n=12, name="grid.3mf")
    r = cut_hole(m, 1, "z", at=(9.3, 10.7), shape="hex", size_mm=6.0, depth_mm=8.0, rotation_deg=17.0)
    rep = _rep(r.model, "object")
    assert rep["all_watertight"]
    assert rep["parts"][0]["volume_object_mm3"] == pytest.approx(8000.0 - HEX_AREA(6.0) * 8.0, abs=2e-3)
    m2 = r.model.parts[0].mesh
    assert mi._topology(m2)["watertight"] and m2.origin is not None and sum(1 for o in m2.origin if o < 0) == r.added_triangles


def test_a_slope_in_the_way_is_followed(tmp_path):
    """A wedge: the face the hole enters is tilted 45 degrees, so the opening is a slanted ellipse-like loop."""
    v = [(0, 0, 0), (20, 0, 0), (20, 20, 0), (0, 20, 0), (0, 0, 20), (20, 0, 20)]
    # prism with a triangular cross-section in x-z: bottom z=0, back x=0, hypotenuse from (20,0,0) to (0,0,20)... as a closed mesh
    v = [(0, 0, 0), (20, 0, 0), (0, 0, 20), (0, 20, 0), (20, 20, 0), (0, 20, 20)]
    t = [(0, 1, 2), (3, 5, 4), (0, 4, 1), (0, 3, 4), (1, 5, 2), (1, 4, 5), (0, 2, 5), (0, 5, 3)]
    p = tmp_path / "wedge.3mf"
    _write(p, [(v, t, [""] * len(t))])
    m = load_model(p)
    assert _rep(m, "object")["all_watertight"] and _vol(m) == pytest.approx(4000.0)
    # the hole comes in from the high-x side through the slanted face (x + z = 20) at height 4, going -x, and stops at x = 6
    r = cut_hole(m, 1, "x", at=(10, 4.0), shape="hex", size_mm=4.0, end_mm=6.0, direction="-")
    assert _rep(r.model, "object")["all_watertight"]
    assert r.entry_plate_mm == pytest.approx(16.0, abs=5e-3)                # the first surface on the centre line (20 - 4), read within 0.1% of the hole's size of the middle
    # the slant is a straight line and the hexagon is centred on height 4, so the length it runs (from the slant to x = 6) averages
    # exactly 10 over the hexagon: the volume taken is the hexagon times 10
    assert _vol(r.model) == pytest.approx(4000.0 - HEX_AREA(4.0) * 10.0, abs=5e-3)


# ------------------------------------------------------------------------------------------ colour
def test_walls_take_the_colour_that_was_cut_away_and_wall_extruder_overrides(tmp_path):
    colour = lambda f: "8" if f == "z0" else ""                          # the entry face is extruder 2, the rest unpainted
    m, face = _cube(tmp_path, paint=colour)
    r = cut_hole(m, 1, "z", at=(10, 10), shape="hex", size_mm=6.0, depth_mm=8.0)
    assert r.wall_state == 2
    area = _rep(r.model, "object")["parts"][0]["colours_used"]
    wall = 6 * 6.0 / math.sqrt(3) * 8.0 + HEX_AREA(6.0) * 3 / 3     # six walls of side R and length 8, plus the end hexagon
    base_face = 400.0 - HEX_AREA(6.0)                                 # the painted face minus the hole's mouth
    assert area["2"]["area_object_mm2"] == pytest.approx(base_face + 6 * (6.0 / math.sqrt(3)) * 8.0 + HEX_AREA(6.0), abs=0.01)
    r3 = cut_hole(m, 1, "z", at=(10, 10), shape="hex", size_mm=6.0, depth_mm=8.0, wall_extruder=3)
    a3 = _rep(r3.model, "object")["parts"][0]["colours_used"]
    assert a3["3"]["area_object_mm2"] == pytest.approx(6 * (6.0 / math.sqrt(3)) * 8.0 + HEX_AREA(6.0), abs=0.01)
    assert a3["2"]["area_object_mm2"] == pytest.approx(base_face, abs=0.01)


def test_the_majority_colour_decides_when_the_cut_surface_has_two(tmp_path):
    # entry face painted 2 on one half of its triangles and 3 ("0C") on the rest: the hole mouth straddles both
    n = 4
    v, t, face = _box(0, 0, 0, 20, 20, 20, n)
    pc = []
    for tri, f in zip(t, face):
        cx = sum(v[i][0] for i in tri) / 3
        pc.append(("8" if cx < 12 else "0C") if f == "z0" else "")
    p = tmp_path / "two.3mf"
    _write(p, [(v, t, pc)])
    m = load_model(p)
    r = cut_hole(m, 1, "z", at=(10, 10), shape="hex", size_mm=6.0, depth_mm=5.0)
    assert r.wall_state == 2                                              # more of the mouth is on the x < 12 side (centre 10, reaches 13.5)
    r2 = cut_hole(m, 1, "z", at=(14, 10), shape="hex", size_mm=6.0, depth_mm=5.0)
    assert r2.wall_state == 3


def test_split_painted_triangles_away_from_the_hole_keep_their_colour_text_in_the_saved_file(tmp_path):
    split = lambda f: "081" if f == "x1" else ""                          # one whole face painted in split colours (a half extruder 2, a half none)
    m, face = _cube(tmp_path, paint=split, name="split.3mf")
    assert len(m.parts[0].mesh.split_paint) == face.count("x1")
    r = cut_hole(m, 1, "z", at=(10, 10), shape="hex", size_mm=6.0, depth_mm=5.0)
    assert len(r.model.parts[0].mesh.split_paint) == face.count("x1")
    out = tmp_path / "split_out.3mf"
    save_3mf(r, out)
    back = load_model(out)
    assert len(back.parts[0].mesh.split_paint) == face.count("x1") and all(v == (2, 0) for v in back.parts[0].mesh.split_paint.values())
    assert _rep(back, "object")["parts"][0]["colours_used"] == _rep(r.model, "object")["parts"][0]["colours_used"]


# test_a_cut_that_would_subdivide_a_split_painted_triangle_is_refused was here. It pinned the REFUSAL this branch removes; its case
# (a face of '081') is now cut, and is the subject of test_the_old_refusal_case_now_cuts_and_keeps_the_halves in
# test_cad_hole_split_paint.py, which also covers the cases that still refuse.


@pytest.mark.parametrize("state", [1, 2, 3, 4, 7, 18])
def test_state_text_round_trips_through_the_loader(state):
    from printerpilot_hub.cad.model_edit import _encode_state
    assert mi._decode_paint(_encode_state(state).decode()) == (state,)


# ------------------------------------------------------------------------------------------ refusals
def _holes(m, **kw):
    base = dict(axis="z", at=(10, 10), shape="hex", size_mm=6.0, depth_mm=8.0)
    base.update(kw)
    return cut_hole(m, 1, base.pop("axis"), **base)


@pytest.mark.parametrize("kw,needle", [
    (dict(depth_mm=25.0), "end outside the material"),                    # runs out of the far side
    (dict(depth_mm=None, end_mm=19.9999), None),                          # just inside the far side is fine (checked separately)
    (dict(depth_mm=None), "either how deep"),                              # neither
    (dict(end_mm=5.0), "either how deep"),                                 # both
    (dict(size_mm=25.0), "wider than"),                                    # bigger than the part
    (dict(at=(2.0, 10)), "stick out"),                                     # off the edge
    (dict(at=(50.0, 10)), "stick out"),                                    # nowhere near it
    (dict(shape="square"), "'hex' or 'round'"),
    (dict(axis="w"), "x, y or z"),
    (dict(direction="up"), r"'\+' or '-'"),
    (dict(size_mm=-1.0), "above zero"),
    (dict(depth_mm=0.0), "before it reaches"),
    (dict(frame="world"), "'plate' or 'object'"),
])
def test_refusals_say_what_is_wrong_in_plain_english(tmp_path, kw, needle):
    m, _ = _cube(tmp_path)
    if needle is None:
        assert _rep(_holes(m, **kw).model)["all_watertight"]
        return
    with pytest.raises(ModelEditError, match=needle):
        _holes(m, **kw)


def test_a_hole_whose_centre_line_misses_the_part_is_refused(tmp_path):
    # an L: the wide base 20 x 20 x 5 and a 6 x 6 tower on one corner. Aim at the empty corner but with a footprint that fits the part's box.
    v1, t1, _ = _box(0, 0, 0, 20, 20, 5)
    v2, t2, _ = _box(0, 0, 5, 6, 6, 15)
    # two separate solids in ONE mesh: the base and a separate pillar (not touching), so the middle of the footprint has nothing along z at (15, 15) for the pillar line
    verts = v1 + v2
    tris = t1 + [(a + len(v1), b + len(v1), c + len(v1)) for a, b, c in t2]
    p = tmp_path / "l.3mf"
    _write(p, [(verts, tris, [""] * len(tris))])
    m = load_model(p)
    with pytest.raises(ModelEditError, match="(never meets|stick out)"):
        cut_hole(m, 1, "x", at=(15.0, 12.0), shape="hex", size_mm=4.0, depth_mm=5.0)


def test_a_hole_that_would_run_into_another_part_is_refused(tmp_path):
    v, t, _ = _box(0, 0, 0, 20, 20, 20, 2)
    v2, t2, _ = _box(8, 8, 3, 4, 4, 2)                                    # a separate part sitting inside the hole's path
    p = tmp_path / "two.3mf"
    _write(p, [(v, t, [""] * len(t)), (v2, t2, [""] * len(t2))])
    m = load_model(p)
    with pytest.raises(ModelEditError, match="run into another part"):
        cut_hole(m, 1, "z", at=(10, 10), shape="hex", size_mm=6.0, depth_mm=8.0)
    ok = cut_hole(m, 1, "z", at=(10, 10), shape="hex", size_mm=6.0, depth_mm=2.0)       # shorter: stops before it (it starts at z = 3)
    assert _rep(ok.model)["all_watertight"] and len(ok.model.parts) == 2


def test_a_part_with_gaps_is_refused(tmp_path):
    v, t, _ = _box(0, 0, 0, 20, 20, 20)
    t = t[:-1]
    p = tmp_path / "gap.3mf"
    _write(p, [(v, t, [""] * len(t))])
    m = load_model(p)
    with pytest.raises(ModelEditError, match="gaps"):
        cut_hole(m, 1, "z", at=(10, 10), shape="hex", size_mm=6.0, depth_mm=8.0)


def test_a_hole_that_crosses_an_internal_void_is_refused_not_left_half_cut(tmp_path):
    v, t, _ = _box(0, 0, 0, 20, 20, 20)
    iv, it, _ = _box(4, 4, 4, 12, 12, 4)                                  # an air pocket: the same box turned inside out
    verts = v + iv
    tris = t + [(a + len(v), c + len(v), b + len(v)) for a, b, c in it]
    p = tmp_path / "void.3mf"
    _write(p, [(verts, tris, [""] * len(tris))])
    m = load_model(p)
    assert _rep(m, "object")["all_watertight"] and _vol(m) == pytest.approx(8000.0 - 576.0)
    with pytest.raises(ModelEditError, match="3 places"):
        cut_hole(m, 1, "z", at=(10, 10), shape="hex", size_mm=6.0, depth_mm=12.0)         # ends in the material beyond the void
    with pytest.raises(ModelEditError, match="outside the material"):
        cut_hole(m, 1, "z", at=(10, 10), shape="hex", size_mm=6.0, depth_mm=6.0)          # ends inside the void


def test_a_shared_mesh_is_refused(tmp_path):
    import dataclasses
    m, _ = _cube(tmp_path)
    twin = dataclasses.replace(m.parts[0], index=2)
    two = dataclasses.replace(m, parts=[m.parts[0], twin])
    with pytest.raises(ModelEditError, match="shares its shape"):
        cut_hole(two, 1, "z", at=(10, 10), shape="hex", size_mm=6.0, depth_mm=8.0)


def test_unknown_part_is_refused(tmp_path):
    m, _ = _cube(tmp_path)
    with pytest.raises(ModelEditError, match="no part"):
        cut_hole(m, 9, "z", at=(10, 10), shape="hex", size_mm=6.0, depth_mm=8.0)


# ------------------------------------------------------------------------------------------ frames
def test_position_size_and_depth_are_in_the_frame_given(tmp_path):
    """The build item scales x2 and shifts by (100, 50, 7): the cube is 40 mm on the plate."""
    item = ' transform="2 0 0 0 2 0 0 0 2 100 50 7"'
    m, _ = _cube(tmp_path, item=item, name="scaled.3mf")
    r = cut_hole(m, 1, "z", at=(120.0, 70.0), shape="hex", size_mm=12.0, depth_mm=16.0)       # plate mm: the middle, 12 across flats, 16 deep
    assert (r.entry_plate_mm, r.end_plate_mm, r.depth_plate_mm) == pytest.approx((7.0, 23.0, 16.0))
    assert r.centre_plate_mm == pytest.approx((120.0, 70.0))
    assert _vol(r.model, frame="plate") == pytest.approx(40 ** 3 - HEX_AREA(12.0) * 16.0, abs=0.05)
    ro = cut_hole(m, 1, "z", at=(10.0, 10.0), shape="hex", size_mm=6.0, depth_mm=8.0, frame="object")   # the same hole, in object mm
    assert _vol(ro.model, frame="plate") == pytest.approx(_vol(r.model, frame="plate"), abs=0.05)
    assert ro.end_plate_mm == pytest.approx(23.0)
    r2 = cut_hole(m, 1, "z", at=(120.0, 70.0), shape="hex", size_mm=12.0, end_mm=23.0)
    assert r2.depth_plate_mm == pytest.approx(16.0)


# ------------------------------------------------------------------------------------------ composition and saving
def test_a_hole_is_cut_on_the_stretched_geometry_not_the_original(tmp_path):
    m, _ = _cube(tmp_path)
    with pytest.raises(ModelEditError, match="outside the material"):
        cut_hole(m, 1, "z", at=(10, 10), shape="hex", size_mm=6.0, depth_mm=30.0)               # too deep for the 20 mm cube
    st = scale_part(m, 1, "z", factor=2.0, zone="uniform")                                      # now 40 mm tall
    r = cut_hole(st, 1, "z", at=(10, 10), shape="hex", size_mm=6.0, depth_mm=30.0)
    assert r.original is m and _vol(r.model) == pytest.approx(16000.0 - HEX_AREA(6.0) * 30.0, abs=5e-3)
    assert _rep(r.model)["all_watertight"]
    out = tmp_path / "stretched_holed.3mf"
    save_3mf(r, out)
    back = load_model(out)
    assert _rep(back, "object")["all_watertight"] and _vol(back) == pytest.approx(_vol(r.model), abs=1e-3)
    assert _rep(back)["bbox_plate_mm"]["size"][2] == pytest.approx(40.0)


def test_two_holes_one_after_the_other_and_the_file_they_make(tmp_path):
    colour = lambda f: "8" if f in ("z0", "x0") else ("0C" if f == "y1" else "")
    m, _ = _cube(tmp_path, n=6, paint=colour, name="two_holes.3mf")
    a = cut_hole(m, 1, "z", at=(10, 10), shape="hex", size_mm=6.0, depth_mm=8.0)
    b = cut_hole(a, 1, "y", at=(10, 14), shape="round", size_mm=4.0, depth_mm=-1 if False else 5.0, direction="-")
    assert b.original is m
    assert _rep(b.model)["all_watertight"] and b.model.parts[0].mesh.n_triangles > a.model.parts[0].mesh.n_triangles
    assert _vol(b.model) < _vol(a.model) < 8000.0
    out = tmp_path / "two_holes_out.3mf"
    save_3mf(b, out)
    back = load_model(out)
    assert _rep(back, "object")["parts"][0]["colours_used"] == _rep(b.model, "object")["parts"][0]["colours_used"]    # each colour on the right faces
    assert _rep(back, "object")["parts"][0]["volume_object_mm3"] == pytest.approx(_vol(b.model), abs=1e-3)
    assert not back.warnings


def test_face_counts_in_the_slicer_config_are_rewritten_for_a_small_file(tmp_path):
    v, t, _ = _box(0, 0, 0, 20, 20, 20, 3)
    n = len(t)
    cfg = ('<config><object id="2"><metadata key="name" value="A"/><metadata key="extruder" value="1"/><metadata face_count="%d"/>'
           '<part id="1" subtype="normal_part"><metadata key="name" value="Block"/><metadata key="extruder" value="1"/>'
           '<mesh_stat face_count="%d"/></part></object></config>') % (n, n)
    p = tmp_path / "cfg.3mf"
    _write(p, [(v, t, [""] * n)], config=cfg, filament='["#FFFFFF","#BDA071"]')
    m = load_model(p)
    assert not m.warnings
    r = cut_hole(m, 1, "z", at=(10, 10), shape="hex", size_mm=6.0, depth_mm=8.0)
    out = tmp_path / "cfg_out.3mf"
    save_3mf(r, out)
    new_n = r.model.parts[0].mesh.n_triangles
    assert new_n != n
    text = zipfile.ZipFile(out).read("Metadata/model_settings.config").decode()
    assert f'<mesh_stat face_count="{new_n}"' in text and f'<metadata face_count="{new_n}"/>' in text
    back = load_model(out)
    assert not back.warnings and back.parts[0].name == "Block"


def test_save_writes_no_stale_vertices(tmp_path):
    m, _ = _cube(tmp_path, n=3)
    r = cut_hole(m, 1, "z", at=(10, 10), shape="hex", size_mm=6.0, depth_mm=8.0)
    mesh = r.model.parts[0].mesh
    assert sorted(set(mesh.triangles)) == list(range(len(mesh.vertices) // 3))            # every corner is used by some triangle


# ------------------------------------------------------------------------------------------ more refusals found by mutating
def test_a_build_item_scaled_differently_along_the_sideways_axes_is_refused(tmp_path):
    m, _ = _cube(tmp_path, item=' transform="2 0 0 0 3 0 0 0 1 0 0 0"', name="aniso.3mf")
    with pytest.raises(ModelEditError, match="differently"):
        cut_hole(m, 1, "z", at=(20, 30), shape="round", size_mm=6.0, depth_mm=8.0)


def test_a_modifier_part_is_not_cut(tmp_path):
    v, t, _ = _box(0, 0, 0, 20, 20, 20, 2)
    v2, t2, _ = _box(30, 0, 0, 10, 10, 10)
    cfg = ('<config><object id="3"><metadata key="name" value="o"/><part id="1" subtype="normal_part"><metadata key="name" value="Body"/>'
           '</part><part id="2" subtype="modifier"><metadata key="name" value="Mod"/></part></object></config>')
    p = tmp_path / "mod.3mf"
    _write(p, [(v, t, [""] * len(t)), (v2, t2, [""] * len(t2))], config=cfg)
    m = load_model(p)
    assert [q.role for q in m.parts] == ["normal_part", "modifier"]
    with pytest.raises(ModelEditError, match="modifier"):
        cut_hole(m, 2, "z", at=(35, 5), shape="hex", size_mm=4.0, depth_mm=3.0)


# ------------------------------------------------------------------------------------------ the last checks, made to fire
def test_a_wall_wound_the_wrong_way_is_caught_before_the_result_is_returned(tmp_path, monkeypatch):
    """The last check on the finished mesh exists for the day a wall comes out backwards. Make one and see it refused."""
    from printerpilot_hub.cad import model_hole
    real = model_hole._ear_clip
    monkeypatch.setattr(model_hole, "_ear_clip", lambda cycle, pos: [(c, b, a) for a, b, c in real(cycle, pos)])
    m, _ = _cube(tmp_path)
    with pytest.raises(ModelEditError, match="left gaps in the part's surface"):
        cut_hole(m, 1, "z", at=(10, 10), shape="hex", size_mm=6.0, depth_mm=8.0)


def test_a_cut_that_took_no_material_is_thrown_away(tmp_path, monkeypatch):
    from printerpilot_hub.cad import model_hole
    monkeypatch.setattr(model_hole, "_volume", lambda mesh, m: 1000.0)
    m, _ = _cube(tmp_path)
    with pytest.raises(ModelEditError, match="did not lose any material"):
        cut_hole(m, 1, "z", at=(10, 10), shape="hex", size_mm=6.0, depth_mm=8.0)
