"""Stretching a part AFTER a hole was cut in it (cad/model_edit.scale_part on a mesh that cut_hole rebuilt).

THE DEFECT. ``scale_part`` rebuilt the stretched mesh without the per-triangle ``origin`` that ``cut_hole`` leaves, so the
stretched mesh no longer said which triangle of the FILE each triangle grew from and ``save_3mf`` could not write it. The
child hid that behind a refusal ("put the stretch before the hole"); the refusal is gone and these tests are why that is safe.

WHAT HOLE-THEN-STRETCH SHOULD GIVE, AND WHY. The hand-made topper's hole (hexagon 7.8 mm, 9 mm up) cannot be cut first: the
body is 6.94 mm thick before it is stretched and the verb refuses a hole wider than the part. So the 8821.63 / 18439.75 anchor
belongs to stretch-then-hole only. What CAN be asserted for the other order is an identity: a hole that lies wholly BELOW the
stretched band is not moved by the stretch, and one wholly ABOVE it is carried rigidly (11.06 mm up here), so cutting it
first must give the same file as cutting the same hole afterwards, at the height the stretch carried it to. Both orders are
measured against each other, and against the stretch with no hole, so a test that passed with no hole at all would fail.
Numbers were measured on the real garden gnome (brown = extruder 2):
    stretch only ............ 8165.41 mm2 object, 17068.08 plate
    3 mm hex, 1.7 mm up ..... 8361.69 mm2 object, 17478.36 plate  (either order)
    1.5 mm hex, 5.9 mm up ... 8254.39 mm2 object, 17254.06 plate  (either order; 16.96 mm up after the stretch)
"""
from __future__ import annotations

import types
from pathlib import Path

import pytest

from printerpilot_hub.cad.model_edit import ModelEditError, save_3mf, scale_part
from printerpilot_hub.cad.model_hole import cut_hole
from printerpilot_hub.cad.model_import import load_model

FIX = Path(__file__).parent / "fixtures" / "cad_import"
GINGER = FIX / "gardengnome.3mf"
BODY = "Lebkuchenmann v4-SOLID-1"
CARRY = 11.060239390843321                 # mm the stretch lifts everything that sits on the body
STRETCH_ONLY_OBJ, STRETCH_ONLY_PLATE = 8165.41, 17068.08


def brown(model, frame):
    return model.report(frame)["parts"][0]["colours_used"]["2"][f"area_{frame}_mm2"]


@pytest.fixture(scope="module")
def src():
    return load_model(GINGER)


def stretch(model):
    return scale_part(model, BODY, "z", to_size_mm=18, stretch_extruder=2)


def wrap(original, edited_model):
    """What the child hands save_3mf after a stretch: the ORIGINAL file as baseline, the edit so far as the model."""
    return types.SimpleNamespace(original=original, model=edited_model)


def hole_then_stretch(src, at, size):
    h = cut_hole(src, BODY, "y", at=at, shape="hex", size_mm=size, end_mm=120.0, wall_extruder=2)
    return wrap(src, stretch(h.model).model)


def stretch_then_hole(src, at, size):
    return cut_hole(wrap(src, stretch(src).model), BODY, "y", at=at, shape="hex", size_mm=size, end_mm=120.0, wall_extruder=2)


def saved(res, tmp_path, name):
    out = tmp_path / name
    save_3mf(res, out)
    return load_model(out)


@pytest.mark.parametrize("label, at, size, after_at, obj, plate, tris", [
    ("below the band", (128.0, 1.7), 3.0, (128.0, 1.7), 8361.69, 17478.36, 111916),
    ("above the band, carried up", (128.0, 5.9), 1.5, (128.0, 5.9 + CARRY), 8254.39, 17254.06, 111426),
])
def test_hole_then_stretch_saves_reloads_and_matches_stretch_then_hole(src, tmp_path, label, at, size, after_at, obj, plate, tris):
    a = hole_then_stretch(src, at, size)
    b = stretch_then_hole(src, after_at, size)
    wa, wb = saved(a, tmp_path, "hs.3mf"), saved(b, tmp_path, "sh.3mf")          # save_3mf used to fail here for the first
    for w in (wa, wb):                                                          # read back from the FILE, not the edit in memory
        assert brown(w, "object") == pytest.approx(obj, abs=0.01), label
        assert brown(w, "plate") == pytest.approx(plate, abs=0.01), label
        assert w.parts[0].mesh.n_triangles == tris
        assert w.report("plate")["all_watertight"] and w.report("plate")["part_count"] == 15
        assert w.report("plate")["parts"][0]["bbox_plate_mm"]["size"][2] == pytest.approx(18.0, abs=1e-6)
    assert brown(wa, "object") != pytest.approx(STRETCH_ONLY_OBJ, abs=1.0)          # there IS a hole in it: not the plain stretch
    assert wa.report("plate")["parts"][0]["volume_plate_mm3"] == pytest.approx(wb.report("plate")["parts"][0]["volume_plate_mm3"], rel=1e-9)
    assert wa.report("plate")["parts"][0]["surface_area_plate_mm2"] == pytest.approx(
        wb.report("plate")["parts"][0]["surface_area_plate_mm2"], rel=1e-9)


def test_the_plain_stretch_numbers_the_comparison_leans_on(src):
    s = stretch(src).model
    assert brown(s, "object") == pytest.approx(STRETCH_ONLY_OBJ, abs=0.01)
    assert brown(s, "plate") == pytest.approx(STRETCH_ONLY_PLATE, abs=0.01)


def test_the_stretched_mesh_keeps_the_hole_origins_and_a_plain_stretch_still_has_none(src):
    h = cut_hole(src, BODY, "y", at=(128.0, 1.7), shape="hex", size_mm=3.0, end_mm=120.0, wall_extruder=2)
    r = stretch(h.model)
    assert r.model.parts[0].mesh.origin is not None
    assert list(r.model.parts[0].mesh.origin) == list(h.model.parts[0].mesh.origin)
    assert stretch(src).model.parts[0].mesh.origin is None            # the quick path for a stretch alone is still taken


def test_a_band_through_the_hole_is_refused_for_auto_only_and_says_why_while_an_explicit_band_works(src, tmp_path):
    """A 3 mm hex 4 mm up spans the whole 1.3 mm band the auto choice would stretch, so no clean band is left. Auto says so and
    names the hole; the same hole with an explicit band stretches (and the hole's shape stretches with it, as asked)."""
    h = cut_hole(src, BODY, "y", at=(128.0, 4.0), shape="hex", size_mm=3.0, end_mm=120.0, wall_extruder=2)
    with pytest.raises(ModelEditError) as e:
        scale_part(h.model, BODY, "z", to_size_mm=18, stretch_extruder=2)
    assert "A hole cut into it counts as detail" in e.value.reason and "zone=(low, high)" in e.value.reason
    r = scale_part(h.model, BODY, "z", to_size_mm=18, stretch_extruder=2, zone=(3.47, 4.77))
    w = saved(wrap(src, r.model), tmp_path, "band.3mf")
    assert w.report("plate")["all_watertight"] and w.report("plate")["parts"][0]["bbox_plate_mm"]["size"][2] == pytest.approx(18.0, abs=1e-6)
    assert w.parts[0].mesh.n_triangles == h.model.parts[0].mesh.n_triangles


def test_a_refusal_on_a_part_with_no_hole_does_not_blame_a_hole(src):
    with pytest.raises(ModelEditError) as e:
        scale_part(src, BODY, "x", factor=2, stretch_extruder=2)
    assert "no plain, straight stretch" in e.value.reason and " hole" not in e.value.reason       # ("whole" is in the sentence)


def test_a_holed_part_carried_up_by_another_stretch_keeps_its_hole_and_lands_where_the_others_do(src, tmp_path):
    """Part 2 (a decoration resting on the body) gets a 3 mm hole cut down into its top, then the BODY is stretched and part 2
    rides up. The file must hold part 2 with its hole, 11.06 mm higher, and match cutting the same hole after the stretch."""
    def hole2(model_or_res):
        return cut_hole(model_or_res, 2, "z", at=(138.113, 178.242), shape="hex", size_mm=3.0, depth_mm=2.0, direction="-", wall_extruder=1)
    plain = src.report("plate")["parts"][1]
    lifted = stretch(src).model.report("plate")["parts"][1]["bbox_plate_mm"]["min"][2]       # where an unholed part 2 ends up
    assert lifted == pytest.approx(plain["bbox_plate_mm"]["min"][2] + CARRY, abs=1e-3)
    h = hole2(src)
    s = stretch(h.model)
    assert [m["index"] for m in s.moved] == list(range(2, 16))                     # it IS carried, along with the rest
    a = wrap(src, s.model)
    b = hole2(wrap(src, stretch(src).model))
    wa, wb = saved(a, tmp_path, "carried.3mf"), saved(b, tmp_path, "after.3mf")
    for w in (wa, wb):
        p = w.report("plate")["parts"][1]
        assert w.report("plate")["all_watertight"] and p["watertight"]
        assert p["triangles"] == h.model.parts[1].mesh.n_triangles != plain["triangles"]       # the hole survived the file
        assert p["bbox_plate_mm"]["min"][2] == pytest.approx(lifted, abs=1e-6)
        assert p["volume_plate_mm3"] == pytest.approx(h.model.report("plate")["parts"][1]["volume_plate_mm3"], rel=1e-9)
        assert p["volume_plate_mm3"] < plain["volume_plate_mm3"] - 1.0              # material really is missing
    assert wa.report("plate")["parts"][1]["surface_area_plate_mm2"] == pytest.approx(wb.report("plate")["parts"][1]["surface_area_plate_mm2"], rel=1e-9)
    assert wa.report("plate")["parts"][0]["triangles"] == src.report("plate")["parts"][0]["triangles"]   # the body itself: only stretched
