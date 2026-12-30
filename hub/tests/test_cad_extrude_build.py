"""``extrude`` and ``revolve`` against the real pinned kernel: a sketch's outlines become a face (outer minus the outlines
inside it), stood up or spun round, with true arcs and circles rather than the flattened points the checks use."""
import math

import pytest

from cad_helpers import part, require_inprocess_kernel

require_inprocess_kernel(module_level=True)
from printerpilot_hub.cad import builder, schema     # noqa: E402


def rect(x0=-20.0, y0=-10.0, w=40.0, d=20.0):
    return schema._rect_sketch(x0, y0, w, d)


def with_circle(sk, cx, cy, r, cid="h"):
    sk["points"][f"{cid}c"] = [cx, cy]
    sk["entities"].append({"id": cid, "type": "circle", "centre": f"{cid}c", "r": r})
    return sk


def build(*ops):
    return builder.build(schema.parse(part(*ops))).shape


def bbox(s):
    b = s.bounding_box()
    return [round(b.min.X, 3), round(b.min.Y, 3), round(b.min.Z, 3)], [round(b.max.X, 3), round(b.max.Y, 3), round(b.max.Z, 3)]


def test_a_40_by_20_rectangle_stood_up_10_is_8000_cubic_mm():
    """MUTATION: extrude by anything but ``height`` -> wrong volume."""
    s = build({"id": "e", "op": "extrude", "sketch": rect(), "height": 10})
    assert s.volume == pytest.approx(8000, rel=1e-9)
    assert bbox(s) == ([-20, -10, 0], [20, 10, 10])
    assert build({"id": "e", "op": "extrude", "sketch": rect(), "height": 7}).volume == pytest.approx(5600, rel=1e-9)


def test_an_outline_inside_another_is_a_hole_and_a_true_circle():
    """MUTATION: build the face without its inner wires -> 8000, not 8000 minus the hole. The circle is the kernel's own, so
    the volume is exact (the 25-sided flattening the checks use would be ~1% short)."""
    s = build({"id": "e", "op": "extrude", "sketch": with_circle(rect(), 0, 0, 3), "height": 10})
    assert s.volume == pytest.approx(8000 - math.pi * 9 * 10, rel=1e-9)
    assert len(s.solids()) == 1


def test_an_island_inside_a_hole_is_solid_again():
    sk = with_circle(with_circle(rect(), 0, 0, 8, "h"), 0, 0, 4, "i")
    s = build({"id": "e", "op": "extrude", "sketch": sk, "height": 10})
    assert s.volume == pytest.approx(8000 - math.pi * (64 - 16) * 10, rel=1e-9)


def test_two_separate_outlines_make_two_solids():
    sk = with_circle(with_circle({"plane": "flat", "points": {}, "entities": [], "constraints": []}, -10, 0, 4, "a"), 10, 0, 4, "b")
    s = build({"id": "e", "op": "extrude", "sketch": sk, "height": 5})
    assert s.volume == pytest.approx(2 * math.pi * 16 * 5, rel=1e-9)


def test_an_arc_is_built_as_a_true_arc():
    """A 20 x 10 slot: two half circles of radius 5 joined by two straight sides (anticlockwise arcs from a to b)."""
    pts = {"a": [-10.0, -5.0], "b": [10.0, -5.0], "c": [10.0, 5.0], "d": [-10.0, 5.0], "rc": [10.0, 0.0], "lc": [-10.0, 0.0]}
    ents = [{"id": "s1", "type": "line", "a": "a", "b": "b"}, {"id": "r", "type": "arc", "centre": "rc", "a": "b", "b": "c"},
            {"id": "s2", "type": "line", "a": "c", "b": "d"}, {"id": "l", "type": "arc", "centre": "lc", "a": "d", "b": "a"}]
    s = build({"id": "e", "op": "extrude", "sketch": {"plane": "flat", "points": pts, "entities": ents, "constraints": []},
               "height": 2})
    assert s.volume == pytest.approx((20 * 10 + math.pi * 25) * 2, rel=1e-9)


def test_position_and_turn_move_the_sketchs_middle():
    s = build({"id": "e", "op": "extrude", "sketch": rect(), "height": 10, "at": [5, 6, 2], "rotate_z": 90})
    assert bbox(s) == ([-5, -14, 2], [15, 26, 12])


def test_a_sketch_can_cut_and_be_repeated():
    base = {"id": "b", "op": "box", "size": [60, 20, 5]}
    slot = {"id": "s", "op": "extrude", "sketch": with_circle({"plane": "flat", "points": {}, "entities": [], "constraints": []},
                                                               -20, 0, 2), "height": 10, "at": [0, 0, -1], "mode": "cut"}
    s = build(base, slot, {"id": "row", "op": "repeat_row", "copies": 3, "step": [20, 0, 0]})
    assert s.volume == pytest.approx(6000 - 3 * math.pi * 4 * 5, rel=1e-9)


def test_a_radius_10_height_20_rectangle_spun_360_is_a_cylinder():
    """The brief's number: pi * 10^2 * 20 within 0.1%. MUTATION: spin on the flat plane (Plane.XY) -> the kernel refuses or
    the volume is wrong; spin by a fixed 360 -> the quarter below fails."""
    s = build({"id": "r", "op": "revolve", "sketch": rect(0.0, 0.0, 10.0, 20.0)})
    assert s.volume == pytest.approx(math.pi * 100 * 20, rel=1e-3)
    assert bbox(s) == ([-10, -10, 0], [10, 10, 20])
    q = build({"id": "r", "op": "revolve", "sketch": rect(0.0, 0.0, 10.0, 20.0), "angle": 90})
    assert q.volume == pytest.approx(math.pi * 100 * 20 / 4, rel=1e-3)


def test_a_ring_section_spun_round_is_a_tube():
    s = build({"id": "r", "op": "revolve", "sketch": rect(6.0, 0.0, 4.0, 20.0), "at": [0, 0, 3]})
    assert s.volume == pytest.approx(math.pi * (100 - 36) * 20, rel=1e-3)
    assert bbox(s)[0][2] == 3
