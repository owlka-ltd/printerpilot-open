"""The ``hole`` step against the real pinned kernel: each choice cuts the hole the table says, and a hole that cannot work
(too deep, off the edge, too little plastic round an insert) is refused in a sentence rather than built."""
import math

import pytest

from cad_helpers import part, require_inprocess_kernel

require_inprocess_kernel(module_level=True)
import build123d as bd     # noqa: E402
from printerpilot_hub.cad import builder, holes, schema     # noqa: E402

PLATE = {"id": "p", "op": "box", "size": [30, 30, 10]}
BLOCK = {"id": "p", "op": "box", "size": [40, 20, 10]}


def hole(**kw):
    return {"id": "h", "op": "hole", "size": "M3", "face": "top", **kw}


def build(*ops):
    return builder.build(schema.parse(part(*ops))).shape


def fail(*ops) -> str:
    with pytest.raises(builder.BuildError) as e:
        build(*ops)
    return e.value.reason


def test_an_m3_clearance_hole_through_a_10mm_plate_removes_exactly_its_cylinder():
    """MUTATION: drop FDM_HOLE_COMP, change CLEARANCE["M3"], or cut the pilot instead -> off by far more than 0.5%."""
    r = (holes.CLEARANCE["M3"] + holes.FDM_HOLE_COMP) / 2
    s = build(PLATE, hole())
    assert 9000 - s.volume == pytest.approx(math.pi * r * r * 10, rel=0.005)
    assert r == pytest.approx(1.8)


def test_a_heat_set_insert_hole_is_the_tables_diameter_and_depth():
    """Depth 0 for an insert means the insert's own depth (6 mm for M3), not right through. MUTATION: change INSERT_HOLE, or
    treat 0 as through -> the floor is not at 10 - 6 and the volume is wrong."""
    dia, depth, _wall = holes.INSERT_HOLE["M3"]
    s = build(BLOCK, hole(fit="heat-set insert"))
    assert 8000 - s.volume == pytest.approx(math.pi * (dia / 2) ** 2 * depth, rel=0.005)
    floors = [f for f in s.faces() if f.geom_type == bd.GeomType.PLANE and f.normal_at().Z > 0.999 and f.center().Z < 9.99]
    assert len(floors) == 1 and floors[0].center().Z == pytest.approx(10 - depth, abs=1e-6)
    assert floors[0].area == pytest.approx(math.pi * (dia / 2) ** 2, rel=1e-3)


def test_a_nut_trap_is_a_six_sided_pocket_over_the_clearance_hole():
    """MUTATION: draw the pocket round, or skip it -> not 6 side faces, and the volume is the plain hole's."""
    s = build(PLATE, hole(fit="nut trap"))
    sides = [f for f in s.faces() if f.geom_type == bd.GeomType.PLANE and abs(f.normal_at().Z) < 1e-6
             and math.hypot(f.center().X, f.center().Y) < 5]
    assert len(sides) == 6
    af, nd = holes.nut_pocket("M3")
    hexa = math.sqrt(3) / 2 * af * af
    r = holes.hole_diameter("M3", holes.NUT_TRAP) / 2
    assert 9000 - s.volume == pytest.approx(hexa * nd + math.pi * r * r * (10 - nd), rel=0.005)


def test_counterbore_and_countersink():
    r = 1.8
    cd, cdep = holes.head_recess("M3", holes.COUNTERBORE)
    s = build(PLATE, hole(head="socket-cap counterbore"))
    assert 9000 - s.volume == pytest.approx(math.pi * (cd / 2) ** 2 * cdep + math.pi * r * r * (10 - cdep), rel=0.005)
    kd, kdep = holes.head_recess("M3", holes.COUNTERSINK)
    cone = math.pi * kdep / 3 * ((kd / 2) ** 2 + kd / 2 * r + r * r)
    s = build(PLATE, hole(head="countersunk (90°)"))
    assert 9000 - s.volume == pytest.approx(cone + math.pi * r * r * (10 - kdep), rel=0.005)


def test_a_hole_in_a_side_and_a_blind_depth():
    s = build(PLATE, hole(face="front", depth=12))
    assert 9000 - s.volume == pytest.approx(math.pi * 1.8 ** 2 * 12, rel=0.005)


def test_holes_that_cannot_work_are_refused_in_words():
    assert "would break out of the part" in fail(PLATE, hole(depth=12))
    assert "hangs off the edge" in fail(PLATE, hole(offset=[14.5, 0]))
    assert "no part at that place" in fail(PLATE, hole(offset=[40, 0]))
    assert "12.7 mm deep hole there would break out" in fail(PLATE, hole(size="M8", fit="heat-set insert"))
    # 2 mm from the edge: an M3 insert needs 1.6 mm of plastic round a 4 mm hole, so the centre must be 3.6 mm in
    assert "1.6 mm of plastic all round" in fail(BLOCK, hole(fit="heat-set insert", offset=[0, 10 - 3.0]))
    build(BLOCK, hole(fit="heat-set insert", offset=[0, 10 - 3.7]))


def test_copies_of_a_hole():
    s = build(PLATE, hole(offset=[-10, 0]), {"id": "r", "op": "repeat_row", "copies": 3, "step": [10, 0, 0]})
    assert 9000 - s.volume == pytest.approx(3 * math.pi * 1.8 ** 2 * 10, rel=0.005)
