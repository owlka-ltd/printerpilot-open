"""The four steps that work on what is already there: copies in a row, copies around a circle, a mirrored copy, a hollowed
part. Against the real pinned kernel, with volumes worked out by hand so the numbers do not come from the code under test."""
import math
import re

import pytest

bd = pytest.importorskip("build123d", reason="the CAD kernel's Python packages are not installed (Windows: slice W7)")

from cad_helpers import part, require_inprocess_kernel      # noqa: E402

require_inprocess_kernel(module_level=True)
from printerpilot_hub.cad import builder, schema            # noqa: E402
from printerpilot_hub.cad.schema import PartError, parse    # noqa: E402

PLATE = {"id": "plate", "op": "box", "size": [120, 120, 6]}


def build(*ops):
    return builder.build(parse(part(*ops))).shape


def bbox(s):
    b = s.bounding_box()
    return ([round(b.min.X, 3), round(b.min.Y, 3), round(b.min.Z, 3)], [round(b.max.X, 3), round(b.max.Y, 3), round(b.max.Z, 3)])


def refused(*ops):
    with pytest.raises(PartError) as e:
        parse(part(*ops))
    return e.value.reason


def fail(*ops):
    with pytest.raises(builder.BuildError) as e:
        build(*ops)
    return e.value


def hole(at, d=4.0):
    return {"id": "hole", "op": "cylinder", "diameter": d, "height": 20, "at": at, "mode": "cut"}


# ------------------------------------------------------------------------------------ copies in a row
def test_a_row_of_added_copies_is_n_shapes_spaced_by_the_step():
    s = build({"id": "peg", "op": "cylinder", "diameter": 10, "height": 5},
              {"id": "row", "op": "repeat_row", "copies": 5, "step": [20, 0, 0]})
    assert s.volume == pytest.approx(5 * math.pi * 25 * 5, rel=1e-6)
    assert bbox(s) == ([-5, -5, 0], [85, 5, 5]) and len(s.solids()) == 5


def test_a_row_of_cut_copies_makes_every_hole():
    s = build(PLATE, hole([-45, 0, -5]), {"id": "row", "op": "repeat_row", "copies": 10, "step": [10, 0, 0]})
    assert s.volume == pytest.approx(120 * 120 * 6 - 10 * math.pi * 4 * 6, rel=1e-6)


def test_a_row_can_run_in_any_direction_not_only_across():
    s = build({"id": "peg", "op": "cylinder", "diameter": 4, "height": 5},
              {"id": "row", "op": "repeat_row", "copies": 3, "step": [0, 10, 15]})
    assert bbox(s) == ([-2, -2, 0], [2, 22, 35])


def test_a_hole_that_would_miss_the_part_is_named_not_silently_dropped():
    e = fail(PLATE, hole([-55, 0, -5]), {"id": "row", "op": "repeat_row", "copies": 14, "step": [10, 0, 0]})
    assert "copies 13, 14 would not touch the part, so they would cut nothing" in e.reason and e.step == "row"
    e = fail(PLATE, hole([-55, 0, -5]), {"id": "row", "op": "repeat_row", "copies": 13, "step": [10, 0, 0]})
    assert "copy 13 would not touch the part, so it would cut nothing" in e.reason


# ------------------------------------------------------------------------------------ copies around a circle
def test_twenty_four_bolt_holes_are_two_steps_not_twenty_four():
    s = build(PLATE, hole([50, 0, -5]), {"id": "ring", "op": "repeat_circle", "copies": 24})
    assert s.volume == pytest.approx(120 * 120 * 6 - 24 * math.pi * 4 * 6, rel=1e-6)
    assert len(parse(part(PLATE, hole([50, 0, -5]), {"id": "ring", "op": "repeat_circle", "copies": 24}) ).ops) == 3
    # each hole is where the angle says: 15 degrees apart, 50 mm out; halfway between two holes the plate is solid
    def solid_at(deg):
        r = math.radians(deg)
        return builder._overlap(s, bd.Pos(50 * math.cos(r), 50 * math.sin(r), 3) * bd.Box(1, 1, 1)) > 0.99
    assert not solid_at(0) and not solid_at(90) and not solid_at(15) and not solid_at(345)
    assert solid_at(7.5) and solid_at(22.5)


def test_a_circle_turns_each_copy_to_face_outward():
    bar = {"id": "bar", "op": "divider", "length": 20, "thickness": 2, "height": 4, "at": [30, 0, 0]}
    s = build(bar, {"id": "ring", "op": "repeat_circle", "copies": 4})
    assert bbox(s) == ([-40, -40, 0], [40, 40, 4])           # un-turned copies would reach only 31 at the back
    assert s.volume == pytest.approx(4 * 20 * 2 * 4, rel=1e-6)


def test_a_circle_about_another_middle():
    peg = {"id": "peg", "op": "cylinder", "diameter": 4, "height": 5, "at": [110, 100, 0]}
    s = build(peg, {"id": "ring", "op": "repeat_circle", "copies": 2, "centre_x": 100, "centre_y": 100})
    assert bbox(s) == ([88, 98, 0], [112, 102, 5])


def test_a_shape_on_the_middle_of_its_own_circle_is_refused_in_words():
    e = fail({"id": "peg", "op": "cylinder", "diameter": 4, "height": 5}, {"id": "ring", "op": "repeat_circle", "copies": 6})
    assert "sits on the middle of the circle" in e.reason


# ------------------------------------------------------------------------------------ what a copies step may follow
def test_copies_repeat_a_shape_not_rounding_lettering_a_mirror_or_other_copies():
    peg = {"id": "peg", "op": "cylinder", "diameter": 4, "height": 5, "at": [10, 0, 0]}
    row = {"id": "row", "op": "repeat_row", "copies": 3, "step": [10, 0, 0]}
    for before in ({"id": "f", "op": "fillet", "edges": "top", "radius": 0.5}, {"id": "m", "op": "mirror", "across": "left and right"}, row):
        assert "repeats the step just before it" in refused(PLATE, peg, {**before, "id": "mid"}, {**row, "id": "again"})
    assert "no step before it to copy" in refused({**row, "id": "again"})


def test_the_numbers_of_a_row_and_a_circle_are_ranged_in_plain_words():
    peg = {"id": "peg", "op": "cylinder", "diameter": 4, "height": 5}
    assert "how many in total, counting the first must be between 2 and 100" in refused(
        peg, {"id": "r", "op": "repeat_row", "copies": 1, "step": [5, 0, 0]})
    assert "must be between 2 and 100" in refused(peg, {"id": "r", "op": "repeat_circle", "copies": 101})
    assert "at least 0.5 mm in some direction" in refused(peg, {"id": "r", "op": "repeat_row", "copies": 3, "step": [0.1, 0, 0]})
    assert "whole number" in refused(peg, {"id": "r", "op": "repeat_row", "copies": 2.5, "step": [5, 0, 0]})
    assert "I do not know what 'angle' means here" in refused(peg, {"id": "r", "op": "repeat_circle", "copies": 3, "angle": 90})


# ------------------------------------------------------------------------------------ a mirrored copy
def test_mirror_adds_the_reflection_across_the_named_pair_of_sides():
    one = {"id": "b", "op": "box", "size": [20, 10, 6], "at": [20, 5, 0]}
    lr = build(one, {"id": "m", "op": "mirror", "across": "left and right"})
    assert bbox(lr) == ([-30, 0, 0], [30, 10, 6]) and lr.volume == pytest.approx(2 * 20 * 10 * 6)
    fb = build(one, {"id": "m", "op": "mirror", "across": "front and back"})
    assert bbox(fb) == ([10, -10, 0], [30, 10, 6])
    tb = build(one, {"id": "m", "op": "mirror", "across": "top and bottom"})
    assert bbox(tb) == ([10, 0, -6], [30, 10, 6])


def test_mirror_can_stand_off_the_middle():
    one = {"id": "b", "op": "box", "size": [10, 10, 6], "at": [5, 0, 0]}
    s = build(one, {"id": "m", "op": "mirror", "across": "left and right", "position": 20})
    assert bbox(s) == ([0, -5, 0], [40, 5, 6]) and len(s.solids()) == 2


def test_mirroring_a_part_that_is_already_symmetrical_says_so():
    e = fail({"id": "b", "op": "box", "size": [20, 10, 6]}, {"id": "m", "op": "mirror", "across": "left and right"})
    assert "already looks the same on both sides" in e.reason


def test_mirror_is_in_the_parts_own_words_and_cannot_come_first():
    assert "has to make something solid" in refused({"id": "m", "op": "mirror", "across": "left and right"})
    assert "must be one of left and right, front and back, top and bottom" in refused(
        {"id": "b", "op": "box", "size": [10, 10, 10]}, {"id": "m", "op": "mirror", "across": "diagonally"})


# ------------------------------------------------------------------------------------ a hollowed part
def test_hollow_leaves_a_wall_all_round_and_the_named_side_open():
    box = {"id": "b", "op": "box", "size": [40, 30, 20]}
    top = build(box, {"id": "h", "op": "hollow", "wall": 2, "open_side": "top"})
    inside = (40 - 4) * (30 - 4) * (20 - 2)                    # open top: the floor is 2, the four walls are 2
    assert top.volume == pytest.approx(40 * 30 * 20 - inside, rel=1e-6)
    bottom = build(box, {"id": "h", "op": "hollow", "wall": 2, "open_side": "bottom"})
    assert bottom.volume == pytest.approx(top.volume, rel=1e-6)
    # open at the bottom means the roof is there and the floor is not: a probe just under the top is solid, just over the base is not
    assert builder._overlap(bottom, bd.Pos(0, 0, 19) * bd.Box(2, 2, 1.5)) > 0
    assert builder._overlap(bottom, bd.Pos(0, 0, 1) * bd.Box(2, 2, 1.5)) == pytest.approx(0, abs=1e-6)
    assert builder._overlap(top, bd.Pos(0, 0, 1) * bd.Box(2, 2, 1.5)) > 0
    side = build(box, {"id": "h", "op": "hollow", "wall": 2, "open_side": "front"})
    assert builder._overlap(side, bd.Pos(0, -14, 10) * bd.Box(2, 2, 2)) == pytest.approx(0, abs=1e-6)


def test_a_hollowed_part_can_be_worked_on_after():
    s = build({"id": "b", "op": "box", "size": [40, 30, 20]}, {"id": "h", "op": "hollow", "wall": 2, "open_side": "top"},
              {"id": "f", "op": "fillet", "edges": "vertical", "radius": 1})
    assert s.is_valid and s.volume < 40 * 30 * 20 * 0.4


def test_a_wall_too_thick_for_the_part_is_a_sentence_not_a_crash():
    e = fail({"id": "b", "op": "box", "size": [10, 10, 10]}, {"id": "h", "op": "hollow", "wall": 6, "open_side": "top"})
    assert "a wall of 6 mm will not fit inside this part" in e.reason and e.step == "h"


def test_a_round_part_has_no_front_to_leave_open():
    e = fail({"id": "s", "op": "cylinder", "diameter": 30, "height": 30}, {"id": "h", "op": "hollow", "wall": 2, "open_side": "front"})
    assert "no flat front on this part" in e.reason


def test_a_turned_pot_style_part_hollows_through_its_top():
    s = build({"id": "c", "op": "cylinder", "diameter": 40, "height": 50}, {"id": "h", "op": "hollow", "wall": 2, "open_side": "top"})
    assert s.volume == pytest.approx(math.pi * (20 ** 2 * 50 - 18 ** 2 * 48), rel=1e-6)


def test_hollow_cannot_come_first_and_its_numbers_are_ranged():
    assert "has to make something solid" in refused({"id": "h", "op": "hollow", "wall": 2, "open_side": "top"})
    box = {"id": "b", "op": "box", "size": [40, 30, 20]}
    assert "the wall thickness must be between 0.4 and 30 mm" in refused(box, {"id": "h", "op": "hollow", "wall": 0.1, "open_side": "top"})
    assert "which side to leave open must be one of top, bottom, front, back, left, right" in refused(
        box, {"id": "h", "op": "hollow", "wall": 2, "open_side": "inside"})


# ------------------------------------------------------------------------------------ the surface
NEW = ("repeat_row", "repeat_circle", "mirror", "hollow")
JARGON = ("instance", "pattern", "axial", "radial", "revolve", "draft", "orthogonal", "extrude", "boolean", "vector", "offset",
          "array", "plane", "axis", "normal", "shell", "fillet")


def test_every_label_a_customer_sees_is_plain():
    v = schema.vocabulary()["steps"]
    words = []
    for op in NEW:
        assert op in v
        words += [v[op]["what"]] + [f["what"] for f in v[op]["fields"]] + [c for f in v[op]["fields"] for c in f.get("choices", [])]
    bad = [(w, j) for w in words for j in JARGON if re.search(rf"\b{j}", w.lower())]
    assert not bad, bad


def test_every_new_field_is_a_kind_the_app_already_draws_and_has_a_starting_value():
    for op in NEW:
        for f in schema.OPS[op]:
            assert f.kind in ("num", "int", "choice", "vec3"), (op, f.name)
            assert f.default is not None, (op, f.name)          # the app starts a new step from these


def test_copies_are_editable_numbers_so_chat_can_change_how_many():
    p = parse(part({"id": "peg", "op": "cylinder", "diameter": 4, "height": 5, "at": [10, 0, 0]},
                   {"id": "ring", "op": "repeat_circle", "copies": 6}))
    keys = schema.editable_values(p)
    assert keys["ring.copies"] == 6 and keys["ring.centre_x"] == 0.0


def test_the_same_part_gives_the_same_file_every_time(tmp_path):
    ops = (PLATE, hole([50, 0, -5]), {"id": "ring", "op": "repeat_circle", "copies": 12},
           {"id": "h", "op": "hollow", "wall": 2, "open_side": "top"})
    def digest(n):
        s = build(*ops)
        out = builder.write_formats(s, {"step": str(tmp_path / f"a{n}.step"), "3mf": str(tmp_path / f"a{n}.3mf")})
        return out["step"]["sha256"], out["3mf"]["sha256"]
    assert digest(1) == digest(2)
