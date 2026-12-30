"""Does this model fall apart along lines the designer never drew: `fuse/detect.py` and `fuse/contact.py`.

THE RULES THESE TESTS PIN (each names the MUTATION that must turn it red):
  * six pieces of ONE colour standing a hair apart are at risk; five are not (mutation: MIN_CLUSTER to 1 / to 99);
  * pieces further apart than REACH_MM are separate on purpose (mutation: REACH_MM to 50);
  * pieces that already overlap are fused by the slicer and are not the fault (mutation: overlaps() -> False);
  * pieces stacked one on another are not side by side (mutation: drop the shared-height test);
  * the colour body is the unit: six pieces of THREE colours, two each, are not a mosaic (mutation: pool all colours);
  * identical objects are answered once and reported together (mutation: no signature grouping);
  * what could not be measured is said, never counted as no contact (mutation: swallow TooHeavy as no contact).
"""
import pytest

from fuse_helpers import box, diamond, row_of_boxes, write_bambu_3mf, write_plain_3mf
from printerpilot_hub.fuse import contact, detect, pieces


def _bambu(tmp_path, meshes, extruders=None, **kw):
    parts = [{"mesh": m, "extruder": (extruders[i] if extruders else 9)} for i, m in enumerate(meshes)]
    return write_bambu_3mf(tmp_path / "m.3mf", [{"id": "10", "name": "toy", "parts": parts}], **kw)


def test_six_pieces_a_hair_apart_are_at_risk(tmp_path):
    rep = detect.inspect_file(str(_bambu(tmp_path, row_of_boxes(6, gap=0.3))))
    b = rep.objects[0].bodies[0]
    assert rep.at_risk and b.at_risk and b.largest_cluster == 6 and b.seam_pairs == 5
    assert b.gap_min_mm == pytest.approx(0.3, abs=0.1)         # a measurement, high by at most the sampling step


def test_five_pieces_are_not_a_mosaic(tmp_path):
    assert not detect.inspect_file(str(_bambu(tmp_path, row_of_boxes(5, gap=0.3)))).at_risk


def test_pieces_further_apart_than_reach_are_separate_on_purpose(tmp_path):
    rep = detect.inspect_file(str(_bambu(tmp_path, row_of_boxes(8, gap=1.5))))
    assert not rep.at_risk and rep.measured_all and rep.objects[0].bodies[0].seam_pairs == 0


def test_exactly_touching_faces_are_a_seam_too(tmp_path):
    rep = detect.inspect_file(str(_bambu(tmp_path, row_of_boxes(6, gap=0.0))))
    assert rep.at_risk and rep.objects[0].bodies[0].gap_min_mm == pytest.approx(0.0, abs=0.05)


def test_pieces_that_overlap_are_not_the_fault(tmp_path):
    """Each box sinks 0.5 mm into the next: the slicer fuses these on its own."""
    rep = detect.inspect_file(str(_bambu(tmp_path, row_of_boxes(8, gap=-0.5))))
    b = rep.objects[0].bodies[0]
    assert not rep.at_risk and b.seam_pairs == 0


def test_pieces_stacked_one_on_another_are_not_side_by_side(tmp_path):
    stack = [box(0, 0, i * 1.0, 4, 4, i * 1.0 + 1.0) for i in range(8)]
    assert not detect.inspect_file(str(_bambu(tmp_path, stack))).at_risk


def test_the_colour_body_is_the_unit(tmp_path):
    """Six touching pieces in three colours are two per colour: nothing to fuse inside any one colour."""
    rep = detect.inspect_file(str(_bambu(tmp_path, row_of_boxes(6, gap=0.3), extruders=[1, 2, 3, 1, 2, 3])))
    assert not rep.at_risk
    rep = detect.inspect_file(str(_bambu(tmp_path, row_of_boxes(12, gap=0.3), extruders=[1, 2] * 6)))
    assert not rep.at_risk            # interleaved colours never neighbour their own colour


def test_a_negative_part_is_not_a_piece(tmp_path):
    meshes = row_of_boxes(5, gap=0.3)
    parts = [{"mesh": m, "extruder": 9} for m in meshes]
    parts.append({"mesh": box(21.6, 0, 0, 25.6, 4, 1), "extruder": 9, "subtype": "negative_part"})
    f = write_bambu_3mf(tmp_path / "m.3mf", [{"id": "10", "parts": parts}])
    assert not detect.inspect_file(str(f)).at_risk       # five plastic pieces + a hole cutter that is not counted


def test_tip_to_tip_diamonds_are_found(tmp_path):
    """The paddle's own arrangement: rotated squares meeting at their corners."""
    ds = [diamond(0, i * 6.4, 3.0, 0, 1) for i in range(7)]       # corners 0.4 mm apart along y
    rep = detect.inspect_file(str(_bambu(tmp_path, ds)))
    assert rep.at_risk and rep.objects[0].bodies[0].largest_cluster == 7


def test_identical_objects_are_answered_once_and_reported_together(tmp_path):
    parts = [{"mesh": m, "extruder": 9} for m in row_of_boxes(6, gap=0.3)]
    f = write_bambu_3mf(tmp_path / "m.3mf", [{"id": "10", "name": "a", "parts": parts}, {"id": "11", "name": "a", "parts": parts}])
    rep = detect.inspect_file(str(f))
    assert len(rep.objects) == 1 and rep.objects[0].same_as == ["11"]


def test_a_one_mesh_object_is_read_by_its_shells(tmp_path):
    f = write_plain_3mf(tmp_path / "p.3mf", [row_of_boxes(7, gap=0.3)])
    rep = detect.inspect_file(str(f))
    assert rep.at_risk and rep.objects[0].bodies[0].pieces == 7


def test_what_could_not_be_measured_is_said(tmp_path, monkeypatch):
    def too_heavy(*a, **k):
        raise contact.TooHeavy()
    monkeypatch.setattr(contact, "gap", too_heavy)
    rep = detect.inspect_file(str(_bambu(tmp_path, row_of_boxes(6, gap=0.3))))
    b = rep.objects[0].bodies[0]
    assert not rep.measured_all and not b.measured and b.why_not and not rep.at_risk


def test_the_gap_is_measured_in_the_objects_own_units_and_reported_in_print_millimetres(tmp_path):
    """A build item scaled to 0.5: a 0.8 mm gap in the file is 0.4 mm on the plate, inside reach."""
    f = _bambu(tmp_path, row_of_boxes(6, gap=0.8), scale=0.5)
    b = detect.inspect_file(str(f)).objects[0].bodies[0]
    assert b.at_risk and b.gap_min_mm == pytest.approx(0.4, abs=0.1)


def test_gap_and_overlap_on_two_boxes():
    a = pieces.Piece(0, "", *box(0, 0, 0, 4, 4, 1), None, "all", True, False)
    b = pieces.Piece(1, "", *box(4.3, 0, 0, 8.3, 4, 1), None, "all", True, False)
    c = pieces.Piece(2, "", *box(3.5, 0, 0, 7.5, 4, 1), None, "all", True, False)
    for p in (a, b, c):
        lo = tuple(min(v[i] for v in p.verts) for i in range(3))
        hi = tuple(max(v[i] for v in p.verts) for i in range(3))
        p.bbox = (lo, hi)
    assert contact.gap(a, b, 0.5, 0.1) == pytest.approx(0.3, abs=0.06)
    assert contact.gap(a, b, 0.2, 0.1) is None
    assert contact.overlaps(a, c) and not contact.overlaps(a, b)
