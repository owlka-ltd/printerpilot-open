"""``loft`` and ``sweep`` against the real pinned kernel: a loft's volume is the frustum's, a sweep's is area x path length
(Pappus), and an attempt the kernel returns as sound but the wrong size is never used."""
import copy
import math

import pytest

from cad_helpers import part, require_inprocess_kernel

require_inprocess_kernel(module_level=True)
from printerpilot_hub.cad import builder, schema     # noqa: E402


def default(op, name):
    return copy.deepcopy(schema.SPECS[op][name].default)


def square(side, turn_deg=0.0, start=0):
    """A square of this side round (0, 0), turned anticlockwise by ``turn_deg``, its corners drawn from corner ``start``."""
    h, t = side / 2, math.radians(turn_deg)
    corners = [(-h, -h), (h, -h), (h, h), (-h, h)]
    corners = corners[start:] + corners[:start]
    pts = {f"p{i}": [x * math.cos(t) - y * math.sin(t), x * math.sin(t) + y * math.cos(t)] for i, (x, y) in enumerate(corners)}
    ents = [{"id": f"l{i}", "type": "line", "a": f"p{i}", "b": f"p{(i + 1) % 4}"} for i in range(4)]
    return {"plane": "flat", "points": pts, "entities": ents, "constraints": []}


def polyline(*pts):
    names = [f"p{i}" for i in range(len(pts))]
    return {"plane": "flat", "points": dict(zip(names, [list(p) for p in pts])),
            "entities": [{"id": f"l{i}", "type": "line", "a": names[i], "b": names[i + 1]} for i in range(len(pts) - 1)],
            "constraints": []}


def loft(**kw):
    return {"id": "lo", "op": "loft", "bottom": default("loft", "bottom"), "top": default("loft", "top"), "height": 30, **kw}


def sweep(**kw):
    return {"id": "sw", "op": "sweep", "profile": default("sweep", "profile"), "path": default("sweep", "path"), **kw}


def build(*ops):
    return builder.build(schema.parse(part(*ops))).shape


def bbox(s):
    b = s.bounding_box()
    return [round(b.min.X, 3), round(b.min.Y, 3), round(b.min.Z, 3)], [round(b.max.X, 3), round(b.max.Y, 3), round(b.max.Z, 3)]


def frustum(a1, a2, h):
    return h / 3 * (a1 + a2 + math.sqrt(a1 * a2))


# ------------------------------------------------------------------------------------------ loft
def test_a_40_square_lofted_to_a_20_square_is_the_frustum():
    """The brief's number: h/3 (A1 + A2 + sqrt(A1 A2)) within 0.5%. MUTATION: put the top at height / 2, or loft the bottom
    to itself -> the volume is wrong."""
    s = build(loft())
    assert s.volume == pytest.approx(frustum(1600, 400, 30), rel=5e-3)
    assert bbox(s) == ([-20, -20, 0], [20, 20, 30])
    assert len(s.solids()) == 1
    tall = build(loft(height=12))
    assert tall.volume == pytest.approx(frustum(1600, 400, 12), rel=5e-3)


def test_a_twisted_loft_builds_and_the_twist_is_real():
    """A 40 mm square at the bottom, the same square turned 45 degrees at the top: one sound solid, and NOT the 48,000 mm3
    straight prism. (There is no smooth/ruled switch: with only two outlines the kernel's two joins are the same surface,
    measured, so it was left out until a loft can have middle outlines.)"""
    s = build(loft(bottom=square(40), top=square(40, 45), height=30))
    assert len(s.solids()) == 1 and s.is_valid
    assert 30_000 < s.volume < 48_000 * 0.95


def test_a_square_lofts_to_a_circle_and_both_ends_are_where_they_should_be():
    top = {"plane": "flat", "points": {"c": [0.0, 0.0]}, "entities": [{"id": "c1", "type": "circle", "centre": "c", "r": 10}],
           "constraints": []}
    s = build(loft(top=top, at=[5, -5, 2]))
    assert len(s.solids()) == 1
    assert frustum(1600, math.pi * 100, 30) * 0.97 < s.volume < 1600 * 30
    assert bbox(s) == ([-15, -25, 2], [25, 15, 32])


def test_a_bottom_drawn_clockwise_lofts_the_same_as_one_drawn_anticlockwise():
    """A customer draws round either way. The kernel's face faces up whichever way its outline runs, so nothing here turns
    it round; this pins that the outcome stays right if that ever changes."""
    cw = square(40)
    cw["entities"] = [{"id": f"l{i}", "type": "line", "a": f"p{(i + 1) % 4}", "b": f"p{i}"} for i in range(4)]
    s = build(loft(bottom=cw, top=square(20)))
    assert s.volume == pytest.approx(frustum(1600, 400, 30), rel=5e-3)


def test_a_loft_cuts_and_is_repeated():
    base = {"id": "b", "op": "box", "size": [100, 50, 20]}
    s = build(base, loft(mode="cut", at=[-25, 0, 10], height=10, bottom=square(10), top=square(20)),
              {"id": "row", "op": "repeat_row", "copies": 2, "step": [50, 0, 0]})
    assert s.volume == pytest.approx(100 * 50 * 20 - 2 * frustum(100, 400, 10), rel=5e-3)


# ------------------------------------------------------------------------------------------ sweep
def test_a_circle_swept_along_the_default_l_is_area_times_length():
    """Radius 3 round a path of 20 up, a quarter bend of radius 10, 20 across: pi 3^2 (40 + 5 pi), within 1% (the brief's
    number)."""
    s = build(sweep())
    assert s.volume == pytest.approx(math.pi * 9 * (40 + 5 * math.pi), rel=1e-2)
    assert len(s.solids()) == 1
    assert bbox(s) == ([-3, -3, 0], [30, 3, 33])        # stands on the bed: the path starts straight up from (0, 0)


def test_a_sharp_l_is_mitred_and_still_area_times_length():
    """A right-angle corner is mitred, which keeps area x length exactly. The kernel's "transformed" corner returns a sound
    solid of HALF this volume (measured): MUTATION: try that first, or drop the volume check -> 848 mm3."""
    s = build(sweep(path=polyline((0, 0), (0, 30), (30, 30))))
    assert s.volume == pytest.approx(math.pi * 9 * 60, rel=1e-2)


def test_a_swept_profile_keeps_its_drawn_shape_and_sits_where_it_is_put():
    """A 6 x 2 rectangle carried up a straight 20 mm path is a 6 x 2 x 20 block: across stays X, back stays Y."""
    rect = schema._rect_sketch(-3.0, -1.0, 6.0, 2.0)
    s = build(sweep(profile=rect, path=polyline((0, 0), (0, 20)), at=[10, 5, 1]))
    assert s.volume == pytest.approx(240, rel=1e-6)
    assert bbox(s) == ([7, 4, 1], [13, 6, 21])


def test_a_sweep_can_cut_a_channel():
    base = {"id": "b", "op": "box", "size": [60, 20, 10]}
    groove = sweep(profile=default("sweep", "profile"), path=polyline((0, 0), (40, 0)), at=[-20, 0, 10], mode="cut")
    s = build(base, groove)
    assert s.volume == pytest.approx(60 * 20 * 10 - math.pi * 9 * 40 / 2, rel=1e-2)


def test_a_linked_measurement_changes_the_built_sweep():
    doc = part(sweep())
    doc["variables"] = [{"name": "rise", "value": 40}]
    doc["links"] = {"sw.path.d1": "rise"}
    s = builder.build(schema.parse(doc)).shape
    assert s.volume == pytest.approx(math.pi * 9 * (60 + 5 * math.pi), rel=1e-2)
    assert bbox(s)[1][2] == 53


# ------------------------------------------------------------------------------------------ the retry ladders
def test_when_the_kernel_will_not_join_the_true_outlines_it_lofts_them_cut_into_matching_corners(monkeypatch):
    """The fallback rung: both outlines cut into the same number of evenly spaced corners. MUTATION: drop the second
    attempt -> refused; resample with the wrong top height -> wrong volume."""
    real, calls = builder.bd.loft, []

    def first_fails(faces):
        calls.append(len(faces[0].edges()))
        if len(calls) == 1:
            raise RuntimeError("the kernel said no")
        return real(faces)
    monkeypatch.setattr(builder.bd, "loft", first_fails)
    s = build(loft())
    assert calls == [4, builder.LOFT_RESAMPLE]
    assert s.volume == pytest.approx(frustum(1600, 400, 30), rel=5e-3)


def test_a_loft_or_sweep_the_kernel_cannot_make_is_refused_in_a_sentence(monkeypatch):
    def no(*a, **k):
        raise RuntimeError("the kernel said no")
    monkeypatch.setattr(builder.bd, "loft", no)
    monkeypatch.setattr(builder.bd, "sweep", no)
    with pytest.raises(builder.BuildError) as e:
        build(loft())
    assert "'lo'" in e.value.reason and "could not be joined to the top one" in e.value.reason
    with pytest.raises(builder.BuildError) as e:
        build(sweep())
    assert "'sw'" in e.value.reason and "could not be carried along this path" in e.value.reason
