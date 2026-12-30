"""The skipped-objects correction: the user's rule, and the traps either side of it.

Two errors are possible and they point in OPPOSITE directions, which is why both halves
are pinned here:

* ignore the exclusion and the expectation is too high, so a healthy print looks
  under-extruding and gets paused at 95% done;
* subtract the whole object and the expectation is too low, so a real restriction is
  hidden -- the far worse failure, because the watcher then says nothing.
"""
from __future__ import annotations

import pytest

from printerpilot_hub.extrusion import (Plan, UnknownExclusionLayer, expected_mm,
                                        plan, ratio)


def gcode(objects: int, layers: int, mm_per_object_per_layer: float = 1.0,
          relative: bool = False, skirt: float = 0.0) -> list[str]:
    """A plate of identical objects, written the way a real slicer writes it."""
    out = ["M83" if relative else "M82", "G92 E0"]
    names = [f"obj_{i}" for i in range(objects)]
    out += [f"EXCLUDE_OBJECT_DEFINE NAME={n} CENTER=0,0 POLYGON=[[0,0]]" for n in names]
    e = 0.0
    if skirt:
        e += skirt
        out.append("; LAYER:0")
        out.append(f"G1 X1 Y1 E{skirt if relative else e:.5f}")
    for layer in range(1, layers + 1):
        out.append(f"; LAYER:{layer}")
        for n in names:
            out.append(f"EXCLUDE_OBJECT_START NAME={n}")
            e += mm_per_object_per_layer
            out.append(f"G1 X1 Y1 E{mm_per_object_per_layer if relative else e:.5f}")
            out.append("EXCLUDE_OBJECT_END")
    return out


def test_the_file_is_parsed_per_object_and_per_layer():
    p = plan(gcode(objects=3, layers=4))
    assert p.total_mm == pytest.approx(12.0)
    assert p.objects == ["obj_0", "obj_1", "obj_2"]
    assert p.layers == 4
    assert p.object_total("obj_1") == pytest.approx(4.0)
    assert p.by_object["obj_1"] == {1: 1.0, 2: 1.0, 3: 1.0, 4: 1.0}


def test_relative_and_absolute_extrusion_give_the_same_answer():
    """M83 is what Orca and PrusaSlicer actually emit. MUTATION: treat relative E as
    absolute -- the totals then disagree wildly and this fails."""
    a = plan(gcode(objects=3, layers=4, relative=False))
    r = plan(gcode(objects=3, layers=4, relative=True))
    assert a.total_mm == pytest.approx(r.total_mm)
    assert a.by_object == r.by_object


def test_a_retraction_SUBTRACTS_because_the_un_retract_pushes_the_same_plastic():
    """The bug the first version of this parser had, and it mattered.

    Skipping negative E double-counts every retraction pair. Measured on the real file: positives
    alone gave 321,729 mm against the slicer's own 257,648 mm, +24.87%, over 80,105 retractions worth
    64,082 mm -- and the watcher then reported a healthy print at 80% of expectation. The false alarm
    was inside the thing built to prevent false alarms.

    Net is also the only comparable figure: `print_stats.filament_used` is net.

    MUTATION: restore `if delta <= 0: continue`. This reads 20.0 instead of 15.0.
    """
    p = plan(["M82", "G92 E0", "; LAYER:1", "EXCLUDE_OBJECT_START NAME=a",
              "G1 X0 Y0 E10", "G1 X0 Y0 E5", "G1 X0 Y0 E15", "EXCLUDE_OBJECT_END"])
    assert p.total_mm == pytest.approx(15.0)        # +10, -5, +10 net
    assert p.object_total("a") == pytest.approx(15.0)


def test_a_retract_unretract_pair_nets_to_nothing():
    """The shape that actually appears 80,105 times in a real file. MUTATION: skip
    negatives -- each pair then adds a phantom 0.8 mm."""
    lines = ["M83", "; LAYER:1", "EXCLUDE_OBJECT_START NAME=a", "G1 X0 Y0 E5"]
    for _ in range(100):
        lines += ["G1 E-0.8", "G1 X9 Y9", "G1 E0.8"]
    lines += ["EXCLUDE_OBJECT_END"]
    assert plan(lines).total_mm == pytest.approx(5.0)


def test_a_g92_reset_moves_the_datum_without_extruding():
    """A slicer that re-zeros E mid-print must not read as a huge negative or a huge
    positive. MUTATION: delete the G92 branch -- the following G1 then counts 100 mm."""
    p = plan(["M82", "G92 E0", "; LAYER:1", "EXCLUDE_OBJECT_START NAME=a",
              "G1 X0 Y0 E100", "G92 E0", "G1 X0 Y0 E5", "EXCLUDE_OBJECT_END"])
    assert p.total_mm == pytest.approx(105.0)


def test_skirt_and_purge_are_counted_but_not_blamed_on_an_object():
    """Extrusion outside any object still happened and still belongs in the total.
    MUTATION: attribute it to the last-seen object -- `unattributed_mm` goes to 0 and
    excluding that object would then wrongly subtract the skirt."""
    p = plan(gcode(objects=2, layers=2, skirt=7.0))
    assert p.unattributed_mm == pytest.approx(7.0)
    assert p.total_mm == pytest.approx(11.0)
    assert p.object_total("obj_0") == pytest.approx(2.0)


def test_with_nothing_excluded_the_expectation_is_just_the_file():
    p = plan(gcode(objects=4, layers=10))
    assert expected_mm(p, 0.5) == pytest.approx(p.total_mm * 0.5)
    assert expected_mm(p, 0.0) == 0.0
    assert expected_mm(p, 1.0) == pytest.approx(p.total_mm)


def test_only_the_layers_above_the_exclusion_are_subtracted():
    """THE USER'S RULE, and the half that is easy to get wrong. An object skipped at layer 5 of 10 printed
    normally for 5 layers; only the remaining 5 are saved.

    MUTATION: subtract the object's whole total regardless of the layer. The expectation
    drops too far, the measured ratio RISES above 1.0, and a genuine restriction hides
    behind it -- which is the failure that matters, because the watcher then says nothing.
    """
    p = plan(gcode(objects=4, layers=10))           # 40 mm total, 10 mm per object
    # At the end of the print, with obj_0 excluded from layer 5 onwards:
    got = expected_mm(p, 1.0, {"obj_0": 5}, layer=10)
    assert got == pytest.approx(35.0), "only layers 6..10 of obj_0 are saved"
    # Subtracting the whole object would give 30.0, and the whole-object answer is wrong:
    assert got != pytest.approx(30.0)


def test_an_exclusion_saves_nothing_for_layers_not_yet_reached():
    """An object skipped at layer 5 has not yet saved layer 9's plastic when the printer
    is only on layer 7. MUTATION: drop the `layer` cap -- the expectation falls early,
    the ratio is flattered, and the check goes quiet exactly when it is needed."""
    p = plan(gcode(objects=4, layers=10))
    at7 = expected_mm(p, 0.7, {"obj_0": 5}, layer=7)
    assert at7 == pytest.approx(40.0 * 0.7 - 2.0), "layers 6 and 7 only"


def test_an_unknown_exclusion_layer_makes_the_question_UNANSWERABLE():
    """The correction this module got wrong first, measured on the user's live print.

    Treating "I do not know when it was skipped" as "skipped from the start" looked like
    the cautious choice and was the dangerous one. At layer 175 of 188, with eight objects
    skipped late, it gave a corrected ratio of 112.2% against a true 100.2%. A
    twelve-point cushion is exactly enough to swallow a real restriction and say nothing.

    There is no safe guess: subtract nothing and a healthy print looks starved, subtract
    everything and a starved print looks healthy. So it refuses.

    MUTATION: treat None as "from the start" again (`if from_layer is not None and ...`).
    `ratio` then returns a number instead of None and this fails.
    """
    p = plan(gcode(objects=4, layers=10))
    with pytest.raises(UnknownExclusionLayer):
        expected_mm(p, 1.0, {"obj_0": None}, layer=10)
    assert ratio(40.0, p, 1.0, {"obj_0": None}, layer=10) is None, \
        "unanswerable must read as None, never as a ratio and never as 1.0"


def test_one_unknown_layer_poisons_the_whole_comparison():
    """Three exclusions, two recorded and one not: the sum is still unanswerable, because
    the missing one could account for any shortfall. MUTATION: skip only the unknown
    objects and carry on -- a plausible-looking number comes back and this fails."""
    p = plan(gcode(objects=4, layers=10))
    with pytest.raises(UnknownExclusionLayer) as e:
        expected_mm(p, 1.0, {"obj_0": 5, "obj_1": None, "obj_2": 7}, layer=10)
    assert "obj_1" in str(e.value) and "obj_0" not in str(e.value)


def test_the_refusal_names_what_is_missing_in_plain_terms():
    """A refusal the customer may see must say which objects, not just that it failed."""
    p = plan(gcode(objects=6, layers=4))
    with pytest.raises(UnknownExclusionLayer) as e:
        expected_mm(p, 1.0, {f"obj_{i}": None for i in range(5)}, layer=4)
    msg = str(e.value)
    assert "5 skipped object(s)" in msg and "and others" in msg


def test_the_correction_can_never_exceed_the_expectation():
    """Early in a print, almost nothing is expected yet, but two objects skipped at layer 0
    have "saved" their whole height. The correction must clamp at zero rather than report a
    negative expectation, which would make the ratio meaningless instead of visibly wrong.

    MUTATION: remove the min()/max() clamp -- this returns a negative number."""
    p = plan(gcode(objects=2, layers=10))
    assert expected_mm(p, 0.01, {"obj_0": 0, "obj_1": 0}, layer=10) == 0.0


def test_an_unknown_object_name_is_ignored_rather_than_guessed():
    """Klipper reports names upper-cased; a name we do not hold must subtract nothing."""
    p = plan(gcode(objects=2, layers=10))
    assert expected_mm(p, 1.0, {"not_on_this_plate": 0}, layer=10) == pytest.approx(20.0)


def test_names_match_whatever_case_klipper_reports():
    """The live printer answers with `OWL_NIGHTLIGHT_SQUARE.STL_ID_0_COPY_0` while the
    file defines `Owl_Nightlight_square.stl_id_0_copy_0`. MUTATION: compare without
    lower-casing -- every exclusion is then silently ignored and the whole correction
    does nothing, which is the bug wearing a fix."""
    p = plan(["M83", "EXCLUDE_OBJECT_DEFINE NAME=Owl_Nightlight_square.stl_id_0_copy_0",
              "; LAYER:1", "EXCLUDE_OBJECT_START NAME=Owl_Nightlight_square.stl_id_0_copy_0",
              "G1 X0 Y0 E4", "EXCLUDE_OBJECT_END"])
    assert p.object_total("OWL_NIGHTLIGHT_SQUARE.STL_ID_0_COPY_0") == pytest.approx(4.0)
    assert expected_mm(p, 1.0, {"OWL_NIGHTLIGHT_SQUARE.STL_ID_0_COPY_0": 0}, layer=1) == 0.0


def test_no_expectation_yet_is_None_and_never_one():
    """'I cannot tell' and 'on target' must not be the same value. MUTATION: return 1.0
    when the expectation is zero -- a caller then resumes a paused print on the strength
    of a division it could not do."""
    p = plan(gcode(objects=2, layers=10))
    assert ratio(0.0, p, 0.0) is None
    assert ratio(10.0, p, 0.5) == pytest.approx(1.0)


def test_owners_own_print_shape_stops_drifting_once_it_is_corrected():
    """The measurement that produced this module. 75 objects, 8 skipped; a perfectly
    healthy printer extruding exactly what the remaining objects need.

    UNCORRECTED the ratio sags further the longer the print runs -- 98.6% at the halfway
    point, 98.2% near the end -- which is what tripped a fixed tolerance on a good print.
    CORRECTED it sits at 1.0 throughout. That difference is the whole feature.
    """
    p = plan(gcode(objects=75, layers=200))         # 15,000 mm, 200 mm per object
    skipped = {f"obj_{i}": 50 for i in range(8)}    # all skipped at layer 50, as the user did

    def healthy_used(progress: float, layer: int) -> float:
        return expected_mm(p, progress, skipped, layer)

    uncorrected = [healthy_used(x, int(200 * x)) / (p.total_mm * x) for x in (0.5, 0.75, 0.95)]
    assert uncorrected[0] > uncorrected[-1], "uncorrected, a healthy print looks worse over time"
    assert uncorrected[-1] < 0.99, "and far enough off to trip a tolerance"
    for x in (0.5, 0.75, 0.95):
        layer = int(200 * x)
        assert ratio(healthy_used(x, layer), p, x, skipped, layer) == pytest.approx(1.0), \
            "corrected, a healthy print reads as on target at every point"


def test_arc_moves_count_as_extrusion():
    """G2/G3 carry E exactly as G1 does. Leaving them out makes the expectation come out
    LOW, so a starved print reads as healthy -- the dangerous direction, and rare enough
    (Klipper needs `gcode_arcs`) that it would go unnoticed for a long time.

    MUTATION: narrow `_MOVE` back to `^G[01]` -- the arc's 3 mm vanishes and this fails.
    """
    p = plan(["M83", "; LAYER:1", "EXCLUDE_OBJECT_START NAME=a",
              "G1 X0 Y0 E2", "G2 X1 Y1 I1 J1 E3", "G3 X2 Y2 I1 J1 E1",
              "EXCLUDE_OBJECT_END"])
    assert p.total_mm == pytest.approx(6.0)
    assert p.object_total("a") == pytest.approx(6.0)


def test_an_e_inside_a_comment_is_not_an_extrusion():
    """A TRAVEL move with no E, whose comment happens to contain one.

    The case had to be chosen carefully: on `G1 X0 Y0 E2 ; E99 old` the comment is already
    harmless, because `re.search` returns the LEFTMOST match and finds the real `E2` first.
    That version of this test passed with and without the fix, which proved nothing. The
    real exposure is a line with no E in the code at all -- then the comment's number is
    the only match there is, and a pure travel move is counted as 40 mm of plastic.

    MUTATION: search the whole line again -- this reads 42.0 instead of 2.0.
    """
    p = plan(["M83", "; LAYER:1", "EXCLUDE_OBJECT_START NAME=a",
              "G1 X0 Y0 E2",
              "G1 X50 Y50 F9000 ; travel, was e40 before the retune",
              "EXCLUDE_OBJECT_END"])
    assert p.total_mm == pytest.approx(2.0)


def test_correcting_without_saying_which_layer_is_REFUSED():
    """The unsafe direction, caught. With no `layer` there is no cap, so every layer above
    the exclusion is subtracted -- including ones the printer has not reached. The
    expectation collapses and a starved print reads as healthy.

    MUTATION: default `layer` back to None and skip the cap when it is None. This then
    returns 30.0 for a print only a tenth of the way through, instead of refusing.
    """
    p = plan(gcode(objects=4, layers=10))
    with pytest.raises(UnknownExclusionLayer) as e:
        expected_mm(p, 0.1, {"obj_0": 1})
    assert "current layer is required" in str(e.value)
    assert ratio(4.0, p, 0.1, {"obj_0": 1}) is None
    # and with the layer stated it answers normally
    assert expected_mm(p, 0.1, {"obj_0": 1}, layer=1) == pytest.approx(4.0)


def test_nothing_excluded_still_needs_no_layer():
    """The refusal above must not break the ordinary case: with no exclusions there is
    nothing to cap, so `layer` is irrelevant and must stay optional."""
    p = plan(gcode(objects=4, layers=10))
    assert expected_mm(p, 0.5) == pytest.approx(20.0)
    assert ratio(20.0, p, 0.5) == pytest.approx(1.0)
