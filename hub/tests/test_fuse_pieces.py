"""Reading a 3MF as pieces and colour bodies: `fuse/pieces.py`.

THE RULES THESE TESTS PIN (each names the MUTATION that must turn it red):
  * a build item is a COPY: two items of one object give one object read once, ``copies`` 2;
  * the colour body of a piece is its PART's extruder (mutation: group by the object's extruder instead);
  * a negative part is not plastic (mutation: treat every part as printable);
  * a one-mesh object is split into the shells it is made of, and an STL too (mutation: return one piece per mesh);
  * a painted piece is flagged so nothing rebuilds it.
"""
import pytest

from fuse_helpers import (box, diamond, row_of_boxes, stl_bytes, write_bambu_3mf, write_plain_3mf)
from printerpilot_hub.fuse import pieces


def test_a_part_carries_its_own_colour_not_the_objects(tmp_path):
    f = write_bambu_3mf(tmp_path / "m.3mf", [{"id": "10", "name": "toy", "parts": [
        {"mesh": box(0, 0, 0, 4, 4, 1), "extruder": 9},
        {"mesh": box(5, 0, 0, 9, 4, 1), "extruder": 5},
        {"mesh": box(10, 0, 0, 14, 4, 1)},                     # no part extruder: the object's (1)
    ]}])
    o = pieces.read_layout(f).objects[0]
    assert [p.body for p in o.pieces] == ["extruder 9", "extruder 5", "extruder 1"]
    assert [p.part for p in o.pieces] == ["1", "2", "3"]


def test_two_build_items_are_one_object_read_once(tmp_path):
    f = write_bambu_3mf(tmp_path / "m.3mf", [{"id": "10", "parts": [{"mesh": box(0, 0, 0, 4, 4, 1), "extruder": 2}]}], copies=2)
    lay = pieces.read_layout(f)
    assert len(lay.objects) == 1 and lay.objects[0].copies == 2 and len(lay.objects[0].pieces) == 1


def test_a_negative_part_is_not_plastic(tmp_path):
    f = write_bambu_3mf(tmp_path / "m.3mf", [{"id": "10", "parts": [
        {"mesh": box(0, 0, 0, 4, 4, 1), "extruder": 2},
        {"mesh": box(1, 1, -1, 2, 2, 2), "extruder": 2, "subtype": "negative_part"}]}])
    ps = pieces.read_layout(f).objects[0].pieces
    assert [p.printable for p in ps] == [True, False]


def test_the_build_items_scale_reaches_the_millimetre_figure(tmp_path):
    f = write_bambu_3mf(tmp_path / "m.3mf", [{"id": "10", "parts": [{"mesh": box(0, 0, 0, 4, 4, 1), "extruder": 2}]}], scale=0.8)
    assert pieces.read_layout(f).objects[0].mm_per_unit == pytest.approx(0.8)


def test_one_mesh_is_split_into_its_shells(tmp_path):
    f = write_plain_3mf(tmp_path / "p.3mf", [row_of_boxes(5, gap=1.0)])
    o = pieces.read_layout(f).objects[0]
    assert o.direct_mesh and len(o.pieces) == 5 and {p.body for p in o.pieces} == {"all"}
    assert all(len(p.tris) == 12 for p in o.pieces)


def test_an_stl_is_split_into_shells_too(tmp_path):
    p = tmp_path / "s.stl"
    p.write_bytes(stl_bytes(row_of_boxes(3, gap=2.0)))
    assert len(pieces.read_layout(p).objects[0].pieces) == 3


def test_touching_shells_that_share_corners_are_one_shell(tmp_path):
    """Two boxes sharing a face's corners are joined by position, not by index: the fault needs them apart."""
    a = box(0, 0, 0, 4, 4, 1)
    b = box(4, 0, 0, 8, 4, 1)           # shares four corner positions with a
    f = write_plain_3mf(tmp_path / "p.3mf", [[a, b]])
    assert len(pieces.read_layout(f).objects[0].pieces) == 1


def test_a_painted_piece_is_flagged(tmp_path):
    f = write_bambu_3mf(tmp_path / "m.3mf", [{"id": "10", "parts": [{"mesh": box(0, 0, 0, 4, 4, 1), "extruder": 2}]}])
    import zipfile
    with zipfile.ZipFile(f) as z:
        files = {n: z.read(n) for n in z.namelist()}
    files["3D/Objects/object_1.model"] = files["3D/Objects/object_1.model"].replace(b'<triangle v1="0" v2="2" v3="1"/>', b'<triangle v1="0" v2="2" v3="1" paint_color="4"/>')
    with zipfile.ZipFile(f, "w") as z:
        for n, d in files.items():
            z.writestr(n, d)
    assert pieces.read_layout(f).objects[0].pieces[0].painted is True


def test_a_file_that_is_not_a_3mf_is_a_sentence_not_a_traceback(tmp_path):
    p = tmp_path / "x.3mf"
    p.write_bytes(b"not a zip")
    with pytest.raises(pieces.PieceError) as e:
        pieces.read_layout(p)
    assert "3MF" in e.value.reason
