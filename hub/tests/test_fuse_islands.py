"""Counting separate patches of plastic on a sliced layer: `fuse/islands.py`.

THE RULES THESE TESTS PIN (each names the MUTATION that must turn it red):
  * loops 5 mm apart are separate islands, loops touching are one (mutation: LINE_MM -> 0.05 / -> 9);
  * a loop sitting inside a hole of another is part of it (mutation: count every filled region);
  * infill is not a wall: with the type labels present only walls count (mutation: ignore walls_only);
  * the layer compared is a typical busy one, not the busiest (mutation: pick the maximum);
  * a file with no labels keeps every move (mutation: drop the not-kind clause);
  * absolute extrusion (M82) counts a move as extruding when E rises, not when E is positive.
"""
import pytest

from fuse_helpers import gcode, square_loop
from printerpilot_hub.fuse import islands


def _write(tmp_path, layers, name="a.gcode"):
    p = tmp_path / name
    p.write_text(gcode(layers))
    return p


def _count(tmp_path, runs):
    p = _write(tmp_path, [runs])
    return len(islands.count(islands.layers(p, walls_only=True)[0]))


def test_loops_apart_are_separate_and_loops_touching_are_one(tmp_path):
    assert _count(tmp_path, [("Outer wall", square_loop(0, 0, 4) + square_loop(9, 0, 4) + square_loop(18, 0, 4))]) == 3
    assert _count(tmp_path, [("Outer wall", square_loop(0, 0, 4) + square_loop(4.2, 0, 4))]) == 1


def test_a_loop_inside_a_hole_is_part_of_the_solid_not_a_piece(tmp_path):
    outer = square_loop(0, 0, 30)
    inner = square_loop(12, 12, 4)               # a void's wall in the middle of the big loop
    assert _count(tmp_path, [("Outer wall", outer + inner)]) == 1


def test_infill_is_not_a_wall(tmp_path):
    runs = [("Outer wall", square_loop(0, 0, 4)), ("Sparse infill", [(20, 20, 24, 20), (30, 30, 34, 30)])]
    assert _count(tmp_path, runs) == 1
    p = _write(tmp_path, [runs])
    assert len(islands.count(islands.layers(p, walls_only=False)[0])) == 3


def test_a_file_with_no_type_labels_keeps_every_move(tmp_path):
    p = tmp_path / "n.gcode"
    p.write_text("M83\n;LAYER_CHANGE\nG1 X0 Y0 F6000\nG1 X4 Y0 E0.5\nG1 X20 Y0 F6000\nG1 X24 Y0 E0.5\n")
    assert len(islands.count(islands.layers(p, walls_only=True)[0])) == 2


def test_absolute_extrusion_counts_a_rising_e(tmp_path):
    p = tmp_path / "abs.gcode"
    p.write_text("M82\n;LAYER_CHANGE\nG1 X0 Y0 F6000\nG1 X4 Y0 E0.5\nG1 X20 Y0 F6000\nG1 X24 Y0 E1.0\nG1 X30 Y0 E1.0\n")
    segs = islands.layers(p)[0]
    assert segs == [(0.0, 0.0, 4.0, 0.0), (20.0, 0.0, 24.0, 0.0)]      # the last move does not raise E: travel


def test_the_layer_compared_is_a_typical_busy_one_not_the_busiest():
    before = [1, 1, 40, 12, 12, 12, 12, 12, 300, 2]
    assert islands.pick_layer(before) in (3, 4, 5, 6, 7)
    assert islands.pick_layer([1, 1, 1]) is None


def test_compare_reports_before_and_after_on_the_same_layer(tmp_path):
    many = [("Outer wall", sum((square_loop(i * 6, 0, 4) for i in range(10)), []))] 
    one = [("Outer wall", [(0, 0, 58, 0), (58, 0, 58, 4), (58, 4, 0, 4), (0, 4, 0, 0)])]
    b = _write(tmp_path, [many] * 4 + [one], "b.gcode")
    a = _write(tmp_path, [one] * 5, "a.gcode")
    c = islands.compare(b, a)
    assert (c.before, c.after) == (10, 1) and c.layer in range(0, 4)
