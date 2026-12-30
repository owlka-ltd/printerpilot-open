"""The ``hole`` step's "printed thread" and the ``threaded_post`` catalogue shape, against the real pinned kernel: a modelled
ISO thread that builds as one sound solid, removes about what a thread should, is refused in words where it cannot work,
and takes a printed post of the same size with clearance all round (and only in the right phase, which is what proves the
clearance check can see an interference)."""
import math

import pytest

from cad_helpers import part, require_inprocess_kernel

require_inprocess_kernel(module_level=True)
import build123d as bd     # noqa: E402
from printerpilot_hub.cad import builder, holes, schema     # noqa: E402
from printerpilot_hub.cad.shapes import builders     # noqa: E402
from printerpilot_hub.cad.shapes.build_mech import post_thread_base     # noqa: E402
from printerpilot_hub.cad.shapes.catalogue import CATALOGUE     # noqa: E402
from printerpilot_hub.cad.shapes.model import check_params     # noqa: E402

BLOCK = {"id": "p", "op": "box", "size": [20, 20, 20]}         # 8000 mm3, top face at z = 20


def thread(**kw):
    return {"id": "h", "op": "hole", "size": "M8", "fit": "printed thread", "face": "top", **kw}


def build(*ops):
    return builder.build(schema.parse(part(*ops))).shape


def fail(*ops) -> str:
    with pytest.raises(builder.BuildError) as e:
        build(*ops)
    return e.value.reason


def sound(s):
    assert s.is_valid and len(s.solids()) == 1
    m = builder.mesh_edges(s)
    assert m["open_edges"] == 0 and m["overshared_edges"] == 0, m


def post(**kw):
    clean, problems = check_params(CATALOGUE.by_id["threaded_post"], {"size": "m8", **kw})
    assert not problems, problems
    return builders.build_shape("threaded_post", clean), clean


@pytest.fixture(scope="module")
def through_m8():
    return build(BLOCK, thread())


def test_an_m8_printed_thread_right_through_a_20mm_block_is_one_sound_solid(through_m8):
    """MUTATION: drop the PRINTED branch from _hole_plan -> the hole is the plain clearance cylinder and its volume is
    outside the band below; build it with thread_rod's default sweep order -> fine here but see the post test."""
    sound(through_m8)
    removed = 8000 - through_m8.volume
    pilot = math.pi * (holes.PILOT["M8"] / 2) ** 2 * 20
    clearance = math.pi * ((holes.CLEARANCE["M8"] + holes.FDM_HOLE_COMP) / 2) ** 2 * 20
    assert pilot < removed < clearance, (pilot, removed, clearance)
    # and it is a thread, not a cylinder: far more faces than a plain hole's handful
    assert len(through_m8.faces()) > 8


def test_the_removed_volume_lies_between_a_tapped_pilot_and_a_plain_clearance_hole_at_every_size():
    """MUTATION: grow the groove by 0.6 instead of THREAD_CLEARANCE -> over the clearance volume; cut at the minor diameter
    only (no thread) -> under the pilot's."""
    for size in holes.THREAD_SIZES:
        s = build(BLOCK, thread(size=size, depth=12))
        sound(s)
        removed = 8000 - s.volume
        pilot = math.pi * (holes.PILOT[size] / 2) ** 2 * 12
        clearance = math.pi * ((holes.CLEARANCE[size] + holes.FDM_HOLE_COMP) / 2) ** 2 * 12
        assert pilot < removed < clearance, (size, pilot, removed, clearance)


def test_a_blind_printed_thread_has_a_flat_floor_at_its_depth_and_a_lead_in_at_its_mouth():
    """MUTATION: drop the lead-in cone -> no conical face reaching the surface at lead_in()'s diameter."""
    s = build(BLOCK, thread(depth=12))
    floors = [f for f in s.faces() if f.geom_type == bd.GeomType.PLANE and f.normal_at().Z > 0.999 and f.center().Z < 19.99]
    assert len(floors) == 1 and floors[0].center().Z == pytest.approx(8.0, abs=1e-6)
    cones = [f for f in s.faces() if f.geom_type == bd.GeomType.CONE]
    assert cones, "no lead-in"
    top_d, depth = holes.lead_in("M8")
    lead = max(cones, key=lambda f: f.bounding_box().max.Z)
    bb = lead.bounding_box()
    assert bb.max.Z == pytest.approx(20.0, abs=1e-3) and bb.size.X == pytest.approx(top_d, abs=0.02)
    assert bb.size.Z == pytest.approx(depth, abs=0.3)          # 45 degrees: as deep as it is wide over the crests


def test_a_through_thread_longer_than_the_kernel_builds_is_refused_in_words():
    """The schema cannot see how thick the part is, so right through the BUILDER applies the turn limit to the measured
    thickness. MUTATION: skip thread_refusal in _thread_cutter -> a 60-turn sweep is attempted instead of a sentence."""
    why = fail({"id": "p", "op": "box", "size": [20, 20, 60]}, thread())
    assert "more than I can build" in why and "how thick the part is" in why, why
    why = fail({"id": "p", "op": "box", "size": [20, 20, 4]}, thread())
    assert "at least 5.3 mm deep" in why, why


def test_a_thread_too_deep_for_the_part_is_refused():
    assert "would break out of the part" in fail(BLOCK, thread(depth=22))


def test_the_post_fits_the_hole_with_clearance_all_round(through_m8):
    """The M8 post, screwed into the M8 printed hole (its thread's phase brought to the groove's: both start a whole number
    of turns apart), never touches it: the nearest the two surfaces come is a positive gap, about 0.2 mm across the 60
    degree flank. CONTROL: half a turn out of phase the same two solids DO touch, so the distance check can see an
    interference. MUTATION: THREAD_CLEARANCE = 0 -> the gap is 0; MATCHED_MODES = SWEEP_MODES (the non-Frenet sweep first)
    -> the tooth turns as it climbs and the post cuts into the groove's walls."""
    p = holes.THREAD_PITCH["M8"]
    for kw in ({"thread_length": 12, "base_height": 0}, {"thread_length": 18, "base_height": 5}):
        shape, clean = post(**kw)
        sound(shape)
        dz = -1.0 - post_thread_base(clean)              # the groove's rod starts THREAD_OVER below the block, at z = -1
        while dz + clean["base_height"] > -1e-6:          # keep the base clear below the block
            dz -= p
        gap = through_m8.distance_to(bd.Pos(0, 0, dz) * shape)
        assert 0.05 < gap < 0.25, (kw, gap)
        assert through_m8.distance_to(bd.Pos(0, 0, dz + p / 2) * shape) < 1e-9, "the control: out of phase they touch"


def test_the_post_is_refused_in_words_where_it_cannot_work():
    clean, problems = check_params(CATALOGUE.by_id["threaded_post"], {"size": "m8", "base_diameter": 9, "base_height": 3})
    assert problems and "at least 10 mm across" in problems[0], problems
    shape, _ = post(thread_length=30)                   # the longest it offers builds
    sound(shape)
    assert shape.bounding_box().max.Z == pytest.approx(30 + 5, abs=1e-3)
