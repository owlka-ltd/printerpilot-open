"""Every catalogue entry, BUILT, against the real pinned kernel: at its defaults and at the extremes of its ranges.

An entry that is in the catalogue but cannot build is worse than one that is absent, because the customer finds it by
dragging a slider. So each entry is built from `shape_sweep.cases`: its defaults, each parameter alone at both ends of its
range, each choice and switch, and the corners of the whole range box. Every one must either be REFUSED in a plain
sentence by the entry's own rule (a clean refusal, counted) or build a sound solid: valid, one piece, positive volume, a
watertight triangle mesh, resting on the bed. Nothing may crash and nothing may come out broken."""
import math

import pytest

from cad_helpers import require_inprocess_kernel
from shape_sweep import cases

require_inprocess_kernel(module_level=True)
from printerpilot_hub.cad import builder, checks, schema, worker                    # noqa: E402
from printerpilot_hub.cad.shapes import builders                                     # noqa: E402
from printerpilot_hub.cad.shapes.catalogue import CATALOGUE                          # noqa: E402
from printerpilot_hub.cad.shapes.kit import REGISTRY, ShapeError                     # noqa: E402
from printerpilot_hub.cad.shapes.model import check_params                           # noqa: E402

SHAPES = CATALOGUE.shapes
IDS = [s.id for s in SHAPES]
MAX_REFUSED_SHARE = 0.5          # an entry whose extremes are mostly refused has a range that lies


def sound(shape):
    assert shape.is_valid and shape.volume > 0
    assert len(shape.solids()) == 1, "one piece"
    m = builder.mesh_edges(shape)
    assert m["open_edges"] == 0 and m["overshared_edges"] == 0, m
    assert abs(shape.bounding_box().min.Z) < 1e-6, "resting on the bed"
    return m


def make(shape_id, params):
    clean, problems = check_params(CATALOGUE.by_id[shape_id], params)
    assert not problems, problems
    return builders.build_shape(shape_id, clean)


def test_every_catalogue_entry_has_a_builder_and_every_builder_has_an_entry():
    assert set(REGISTRY) == set(IDS)


@pytest.mark.parametrize("shape", SHAPES, ids=IDS)
def test_the_entry_builds_a_sound_solid_at_its_defaults_and_at_every_extreme(shape):
    built = refused = 0
    for label, raw in cases(shape):
        clean, problems = check_params(shape, raw)
        if problems:
            assert label != "defaults", f"the defaults are refused: {problems}"
            assert all(isinstance(p, str) and p.endswith(".") and len(p) > 20 for p in problems), problems
            refused += 1
            continue
        try:
            s = builders.build_shape(shape.id, clean)
        except ShapeError as e:                                  # the kernel could not, and said why in a sentence
            pytest.fail(f"{shape.id} [{label}] could not be built although its own rule accepted it: {e.reason}")
        try:
            sound(s)
        except AssertionError as e:
            pytest.fail(f"{shape.id} [{label}] built something unsound: {e}")
        built += 1
    assert built >= 3
    assert refused <= MAX_REFUSED_SHARE * (built + refused), f"{shape.id}: {refused} of {built + refused} extremes refused"


BED = checks.Bed(256.0, 256.0, 256.0, "A1")
EDGE_DEFAULTS = ("cone", "bolt", "nut", "threaded_rod", "threaded_post")


def _default_evaluations():
    out = {}
    for shape in SHAPES:
        s = builders.build_shape(shape.id, shape.defaults())
        out[shape.id] = checks.evaluate(builder.measure(s, 1.2), BED)
    return out


def test_every_default_is_a_part_the_checker_lets_a_customer_print():
    """The default is what a customer sees first, and 'It will not print as it is' on the very first tap is a bad start
    when it is not even true. Nothing in the catalogue may FAIL any check at its defaults and every entry must be `ready`.

    The cone, the bolt, the nut and the threaded rod used to FAIL the wall check: a cone's base rim and a screw thread's
    crest taper to an edge, which is thin only because it is a point. That is a delicate edge (a warning), not a wall too
    thin to print. A genuinely thin wall still fails: see test_a_genuinely_thin_wall_still_fails."""
    evals = _default_evaluations()
    failed = {k: [c["check"] for c in e["checks"] if c["status"] == checks.FAIL] for k, e in evals.items()}
    assert not {k: v for k, v in failed.items() if v}, failed
    assert all(e["ready"] for e in evals.values()), [k for k, e in evals.items() if not e["ready"]]


def test_a_sharp_edge_is_a_warning_in_words_that_say_what_it_is():
    evals = _default_evaluations()
    for sid in EDGE_DEFAULTS:
        walls = next(c for c in evals[sid]["checks"] if c["check"] == "walls")
        assert walls["status"] in (checks.WARN, checks.PASS), (sid, walls)
    for sid in ("cone", "bolt", "nut"):
        walls = next(c for c in evals[sid]["checks"] if c["check"] == "walls")
        assert walls["status"] == checks.WARN and "sharp edge or a fine ridge" in walls["sentence"], (sid, walls)
        assert "lettering" not in walls["sentence"], "the old text blamed lettering, which was never the cause"


def test_a_genuinely_thin_wall_still_fails():
    """The control for the above. A 0.2 mm plate and a 0.3 mm wall are walls, not edges, and must still be refused."""
    import build123d as bd
    plate = bd.Box(40, 40, 0.2, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
    ev = checks.evaluate(builder.measure(plate, 1.2), BED)
    walls = next(c for c in ev["checks"] if c["check"] == "walls")
    assert walls["status"] == checks.FAIL and not ev["ready"], walls
    tube = bd.Cylinder(15, 20, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN)) - bd.Cylinder(14.7, 22)
    ev = checks.evaluate(builder.measure(tube, 1.2), BED)
    assert next(c for c in ev["checks"] if c["check"] == "walls")["status"] == checks.FAIL, "a 0.3 mm tube wall is a wall"
    wedge = bd.Cone(20, 0, 40, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
    assert next(c for c in checks.evaluate(builder.measure(wedge, 1.2), BED)["checks"] if c["check"] == "walls")["status"] == checks.WARN


def test_a_thin_flange_at_the_bed_beside_a_solid_base_still_fails():
    """THE CASE THE END-FACE FORGIVENESS MUST NOT SWALLOW. A real 0.2 mm brim at z = 0 shares the bed plane with a big solid
    block; its rays leave through a face that looks straight back, so it is a wall however small a share of the plane it is.
    Only slanted flanks (a thread's cut tooth) are forgiven near an end plane. Same for a flange at the top."""
    import build123d as bd
    block = bd.Box(20, 20, 20, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
    brim = bd.Pos(0, 0, 0) * bd.Box(60, 60, 0.2, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
    for part in (block + brim, block + bd.Pos(0, 0, 19.8) * bd.Box(60, 60, 0.2, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))):
        ev = checks.evaluate(builder.measure(part, 1.2), BED)
        walls = next(c for c in ev["checks"] if c["check"] == "walls")
        assert walls["status"] == checks.FAIL and not ev["ready"], walls


# ------------------------------------------------------------------------------------------------ the geometry is right
def vol(shape_id, **p):
    return make(shape_id, p).volume


def size(shape_id, **p):
    s = make(shape_id, p).bounding_box().size
    return [round(s.X, 3), round(s.Y, 3), round(s.Z, 3)]


def test_primitives_have_exactly_the_volume_their_numbers_say():
    assert vol("box", width=40, depth=30, height=20) == pytest.approx(24000)
    assert vol("cube", size=10) == pytest.approx(1000)
    assert vol("cylinder", diameter=20, height=10) == pytest.approx(math.pi * 100 * 10, rel=1e-6)
    assert vol("cone", bottom_diameter=20, top_diameter=0, height=30) == pytest.approx(math.pi * 100 * 30 / 3, rel=1e-6)
    assert vol("cone", bottom_diameter=20, top_diameter=10, height=30) == pytest.approx(
        math.pi * 30 / 3 * (100 + 50 + 25), rel=1e-6)
    assert vol("pyramid", sides=4, base_diameter=40, top_diameter=0, height=30) == pytest.approx(800 * 30 / 3, rel=1e-6)
    assert vol("ramp", width=10, length=20, height=6) == pytest.approx(10 * 20 * 6 / 2)
    assert vol("roof", width=10, length=20, height=6) == pytest.approx(10 * 20 * 6 / 2)
    assert vol("tube", outer_diameter=30, wall=2, height=10) == pytest.approx(math.pi * (225 - 169) * 10, rel=1e-6)
    assert vol("torus", outer_diameter=50, ring_thickness=10, flat_base=False) == pytest.approx(
        2 * math.pi ** 2 * 20 * 25, rel=1e-5)
    assert vol("sphere", diameter=40, flat_base=False) == pytest.approx(4 / 3 * math.pi * 8000, rel=1e-5)
    assert vol("dome", diameter=40, hollow=False) == pytest.approx(2 / 3 * math.pi * 8000, rel=1e-5)
    assert vol("half_cylinder", diameter=20, length=10) == pytest.approx(math.pi * 100 * 10 / 2, rel=1e-6)
    assert vol("capsule", diameter=20, straight_length=30, flat_base=False) == pytest.approx(
        math.pi * 100 * 30 + 4 / 3 * math.pi * 1000, rel=1e-5)
    assert vol("stairs", steps=3, step_rise=10, step_run=20, width=5) == pytest.approx(5 * 20 * (10 + 20 + 30))


def test_the_sizes_a_customer_types_are_the_sizes_they_get():
    assert size("box", width=40, depth=30, height=20) == [40, 30, 20]
    assert size("keychain_tag", width=50, height=25, thickness=3) == [50, 25, 3]
    assert size("prism", sides=6, diameter=30, measure="flats", height=10) == pytest.approx([34.641, 30, 10], abs=1e-3)
    assert size("prism", sides=4, diameter=30, measure="corners", height=10)[0] == pytest.approx(21.213, abs=1e-3)
    assert size("standoff", shape="hex", outer_diameter=8, height=10) == pytest.approx([9.238, 8, 10], abs=1e-3)
    assert size("flange", diameter=80, thickness=6) == [80, 80, 6]
    assert size("bearing_seat", bearing="608", wall=3, floor=2)[2] == pytest.approx(9)             # 7 mm bearing + 2 mm floor
    assert size("nema_plate", motor="nema17", margin=6, thickness=5) == pytest.approx([54.3, 54.3, 5], abs=1e-3)
    assert size("l_bracket", leg_a=40, leg_b=50, width=20)[0:3:2] == [40, 50]
    assert size("tetrahedron", edge_length=30)[2] == pytest.approx(30 * math.sqrt(2 / 3), abs=1e-3)
    assert size("cube", size=12) == [12, 12, 12]


def test_a_gear_has_the_outside_diameter_its_tooth_size_and_count_give_and_meshes_with_its_rack():
    g = make("spur_gear", {"module": 2, "teeth": 20, "thickness": 8, "bore": 5}).bounding_box().size
    assert g.X == pytest.approx(2 * (20 + 2), abs=0.2) and g.Z == pytest.approx(8)
    rack = make("gear_rack", {"module": 2, "teeth": 10}).bounding_box().size
    assert rack.X == pytest.approx(10 * math.pi * 2, abs=1e-3)           # pitch = pi x module, the rack's own teeth
    # more teeth, bigger gear
    assert make("spur_gear", {"teeth": 40}).bounding_box().size.X > g.X * 1.8


def test_a_bolt_and_its_nut_do_not_touch_so_the_nut_can_turn():
    """The nut's thread is cut from the bolt's thread grown by the 'extra room', so the two cannot overlap."""
    import build123d as bd
    from printerpilot_hub.cad.shapes.build_mech import thread_rod
    n = make("nut", {"diameter": 8, "pitch": 1.25, "fit": 0.2})
    rod = bd.Pos(0, 0, -1.0) * thread_rod(8, 1.25, 6.4 + 2.0)          # the rod, in the nut's own phase
    common = n & rod                                     # None when nothing is shared, which is the pass
    assert (common is None or common.volume < 1e-6) and n.volume > 100


@pytest.mark.parametrize("d,pitch,length", [(5, 0.8, 20), (6, 1.0, 20), (8, 1.25, 20), (8, 1.25, 30)])
def test_the_catalogue_bolt_screwed_into_the_catalogue_nut_never_touches_it(d, pitch, length):
    """The customer's case: print the catalogue bolt and the catalogue nut at their defaults and screw one onto the other.
    The nut is placed near the top of the shank, in the bolt's phase (the bolt's thread starts 1 mm inside the head, the
    nut's cutter 1 mm below the nut, so their bases a whole number of turns apart mesh). The nearest the two surfaces come
    must be a positive gap: the 'extra room' across the flank. 30 mm is the long case: 31 mm of thread under the nut.
    CONTROL: half a turn out of phase the same two solids touch, so the distance check can see an interference.
    MUTATION: bolt/nut/threaded_rod back on thread_rod's default sweep order -> the tooth turns as it climbs and the gap is
    0 at M5, M6 and M8 x 30 (M8 x 30 overlaps by 0.5 mm3) and 0.035 at M8 x 20, all under the bound below."""
    import build123d as bd
    bolt = make("bolt", {"diameter": d, "pitch": pitch, "length": length})
    nut = make("nut", {"diameter": d, "pitch": pitch, "fit": 0.2})
    head_h, nut_h = 0.65 * d, 0.8 * d
    z = head_h + math.floor((length - nut_h) / pitch) * pitch       # nut's base: whole turns above the bolt's thread base
    gap = bolt.distance_to(bd.Pos(0, 0, z) * nut)
    assert gap > 0.08, (d, pitch, length, gap)
    assert bolt.distance_to(bd.Pos(0, 0, z + pitch / 2) * nut) < 1e-9, "the control: out of phase they touch"


def test_the_bolt_and_threaded_rod_keep_their_promised_length():
    """The matched thread is built rounded UP to a length the sweep can make; the extra is trimmed, so a 20 mm bolt is
    still 20 mm under the head and a 21.3 mm rod is still 21.3 mm. MUTATION: drop the trim in fitted_thread -> taller."""
    for length in (20, 21.3, 27.7):
        b = make("bolt", {"diameter": 8, "pitch": 1.25, "length": length}).bounding_box()
        assert b.max.Z == pytest.approx(0.65 * 8 + length, abs=1e-3), length
        r = make("threaded_rod", {"diameter": 8, "pitch": 1.25, "length": length}).bounding_box()
        assert r.max.Z == pytest.approx(length, abs=1e-3) and r.min.Z == pytest.approx(0, abs=1e-6), length


def test_a_cut_through_a_catalogue_shape_and_a_fillet_after_it_work_like_any_other_step():
    doc = {"schema": 1, "name": "Cup holder", "ops": [
        {"id": "body", "op": "shape", "kind": "prism", "params": {"sides": 6, "diameter": 40, "height": 20}},
        {"id": "hole", "op": "shape", "kind": "cylinder", "params": {"diameter": 20, "height": 30}, "at": [0, 0, 5],
         "mode": "cut"},
        {"id": "soft", "op": "fillet", "edges": "top", "radius": 1}]}
    s = builder.build(schema.parse(doc)).shape
    assert s.is_valid and len(s.solids()) == 1 and s.volume < 40 * 40 * 0.866 * 20


def test_each_shape_is_placed_by_at_and_rotate_z_like_every_other_step():
    doc = {"schema": 1, "name": "Moved", "ops": [
        {"id": "body", "op": "shape", "kind": "box", "params": {"width": 40, "depth": 10, "height": 5},
         "at": [10, 20, 3], "rotate_z": 90}]}
    bb = builder.build(schema.parse(doc)).shape.bounding_box()
    assert (round(bb.min.X, 3), round(bb.max.X, 3), round(bb.min.Y, 3), round(bb.max.Y, 3), round(bb.min.Z, 3)) == (5, 15, 0, 40, 3)


def test_the_same_shape_is_the_same_bytes_every_time(tmp_path):
    for sid in ("spur_gear", "vase", "heart", "bolt"):
        doc = {"schema": 1, "name": "x", "ops": [{"id": "body", "op": "shape", "kind": sid, "params": {}}]}
        shas = []
        for i in range(2):
            s = builder.build(schema.parse(doc)).shape
            out = builder.write_formats(s, {"stl": str(tmp_path / f"{sid}{i}.stl"), "step": str(tmp_path / f"{sid}{i}.step")})
            shas.append((out["stl"]["sha256"], out["step"]["sha256"]))
        assert shas[0] == shas[1], sid


# ------------------------------------------------------------------------------------------------ through the worker
def test_the_worker_builds_a_shape_part_end_to_end_with_the_checks_and_the_files(tmp_path):
    doc = {"schema": 1, "name": "Gear", "ops": [{"id": "body", "op": "shape", "kind": "spur_gear", "params": {"teeth": 24}}]}
    r = worker.handle({"cmd": "build", "part": doc, "min_wall": 1.2, "out": {"stl": str(tmp_path / "g.stl")}})
    assert r["ok"] and r["metrics"]["solids"] == 1 and r["metrics"]["valid"]
    assert r["metrics"]["size_mm"][0] == pytest.approx(2 * 26, abs=0.2)
    assert checks.evaluate(r["metrics"], None)["checks"][0]["status"] == "pass"


def test_the_worker_refuses_a_bad_shape_in_the_shapes_own_words_and_builds_nothing(tmp_path):
    doc = {"schema": 1, "name": "Gear", "ops": [{"id": "body", "op": "shape", "kind": "spur_gear",
                                                  "params": {"module": 1, "teeth": 8, "bore": 20}}]}
    r = worker.handle({"cmd": "build", "part": doc, "min_wall": 1.2, "out": {"stl": str(tmp_path / "g.stl")}})
    assert not r["ok"] and "the spur gear" in r["error"]["reason"] and "leaves too little gear" in r["error"]["reason"]
    assert not (tmp_path / "g.stl").exists()


def test_the_preview_is_a_light_mesh_with_the_size_and_a_thicker_wall_changes_it(tmp_path):
    def preview(wall):
        doc = {"schema": 1, "name": "p", "ops": [{"id": "body", "op": "shape", "kind": "tube",
                                                   "params": {"outer_diameter": 30, "wall": wall, "height": 20}}]}
        out = tmp_path / f"p{wall}.stl"
        r = worker.handle({"cmd": "preview", "part": doc, "out": str(out)})
        assert r["ok"]
        return r["preview"], out
    thin, f1 = preview(1)
    thick, f2 = preview(5)
    assert thin["size_mm"] == [30, 30, 20] and thin["bytes"] == f1.stat().st_size and thin["bytes"] < 300_000
    assert thick["volume_cm3"] > thin["volume_cm3"] and f1.read_bytes()[:5] != b"solid"        # binary STL


def test_a_preview_of_the_heaviest_shapes_stays_under_its_size_cap(tmp_path):
    for sid in ("spur_gear", "bolt", "vase", "tslot", "draw_smooth"):
        doc = {"schema": 1, "name": "p", "ops": [{"id": "body", "op": "shape", "kind": sid, "params": {}}]}
        r = worker.handle({"cmd": "preview", "part": doc, "out": str(tmp_path / f"{sid}.stl")})
        assert r["ok"] and r["preview"]["bytes"] <= 300_000, (sid, r)


def test_thumbnails_are_built_one_by_one_and_a_failure_costs_only_its_own_picture(tmp_path):
    items = [{"id": "box", "part": {"schema": 1, "name": "Box", "ops": [{"id": "body", "op": "shape", "kind": "box", "params": {}}]},
              "out": str(tmp_path / "box.stl")},
             {"id": "broken", "part": {"schema": 1, "name": "Broken", "ops": [{"id": "body", "op": "shape", "kind": "box",
                                                                                  "params": {"width": 1}}]},
              "out": str(tmp_path / "broken.stl")},
             {"id": "heart", "part": {"schema": 1, "name": "Heart", "ops": [{"id": "body", "op": "shape", "kind": "heart", "params": {}}]},
              "out": str(tmp_path / "heart.stl")}]
    r = worker.handle({"cmd": "thumbnails", "items": items})["results"]
    assert r["box"]["ok"] and r["heart"]["ok"] and not r["broken"]["ok"] and "between 2 and 300" in r["broken"]["reason"]
    assert (tmp_path / "box.stl").is_file() and not (tmp_path / "broken.stl").exists()


def test_a_drawn_outline_builds_what_was_drawn():
    house = [[-25, -20], [25, -20], [25, 10], [0, 30], [-25, 10]]
    s = make("draw_outline", {"outline": house, "height": 10})
    assert s.volume == pytest.approx((50 * 30 + 0.5 * 50 * 20) * 10, rel=1e-6)          # the square plus the roof triangle
    stroke = make("draw_stroke", {"line": [[0, 0], [40, 0]], "line_width": 6, "height": 5})
    assert stroke.volume == pytest.approx((40 * 6 + math.pi * 9) * 5, rel=1e-4)         # a bar with two round ends
    spun = make("draw_spin", {"profile": [[0, 0], [10, 0], [10, 20], [0, 20]], "angle": 360})
    assert spun.volume == pytest.approx(math.pi * 100 * 20, rel=1e-6)
    half = make("draw_spin", {"profile": [[0, 0], [10, 0], [10, 20], [0, 20]], "angle": 180})
    assert half.volume == pytest.approx(math.pi * 100 * 20 / 2, rel=1e-6)
