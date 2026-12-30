"""How many copies fit, and where (adapt/packing.py): real packing with rotation, on the printer's real usable bed.

These pin the COUNTS on known plates (worked out by hand in each test), that no placement ever overlaps another or leaves the bed or
touches a keep-out area, that the packer beats a rectangle grid where the shape allows and never loses to it, and that the usable bed
is read from the printer's own profile: the U1's and A1's priming lines from their real start G-code, the wrap-check corner only when
it is on, and a per-head reach when a profile declares one. Pure geometry: no Orca, no printer."""
import math
import random
import zipfile
from pathlib import Path

import pytest

from adapt_helpers import CONTENT_TYPES, ROOT_RELS
from printerpilot_hub.adapt import copies as C
from printerpilot_hub.adapt import layout
from printerpilot_hub.adapt import packing as P


def rect(w, d):
    return [(-w / 2, -d / 2), (w / 2, -d / 2), (w / 2, d / 2), (-w / 2, d / 2)]


def disc(r, n=64):
    return [(r * math.cos(2 * math.pi * i / n), r * math.sin(2 * math.pi * i / n)) for i in range(n)]


def tri(s):
    h = s * math.sqrt(3) / 2
    return [(-s / 2, -h / 3), (s / 2, -h / 3), (0, 2 * h / 3)]


def bed(w, d, *keep, name="bed"):
    return P.UsableBed(P.rect_poly((0, 0, w, d)), [P.KeepOut(P.rect_poly(k), "kept") for k in keep], name)


U1 = P.UsableBed(P.rect_poly((0.5, 1, 270.5, 271)), [], "the U1")
SV08 = bed(500, 500, name="the SV08 Max")
A1 = bed(256, 256, name="the A1")


def assert_valid(places, b, gap, margin=3.0):
    """Every copy on the bed inside the edge margin, at least ``gap`` from every other, clear of every keep-out."""
    x0, y0, x1, y1 = b.box
    for p in places:
        bx0, by0, bx1, by1 = P.bbox(p.poly)
        assert bx0 >= x0 + margin - 1e-6 and by0 >= y0 + margin - 1e-6 and bx1 <= x1 - margin + 1e-6 \
            and by1 <= y1 - margin + 1e-6, f"copy off the bed or inside the edge margin: {P.bbox(p.poly)}"
        for k in b.keep_out:
            assert not P.overlap(p.poly, k.poly), f"a copy sits on {k.what}"
    for i, a in enumerate(places):
        ga = P.dilate(a.poly, gap / 2 - 0.01)
        for c in places[i + 1:]:
            assert not P.overlap(ga, P.dilate(c.poly, gap / 2 - 0.01)), "two copies closer than the gap"


def grid_count(w, d, b, gap, margin=3.0):
    """The old answer: axis-aligned rectangles on a grid, either way round."""
    x0, y0, x1, y1 = b.box
    W, D = x1 - x0 - 2 * margin, y1 - y0 - 2 * margin

    def n(span, size):
        return 0 if span < size else int((span - size) // (size + gap)) + 1
    return max(n(W, w) * n(D, d), n(W, d) * n(D, w))


# ---------------------------------------------------------------------------------------------- counts on known plates
@pytest.mark.parametrize("shape,b,want", [
    (rect(75, 75), U1, 9),        # 3 x 3: 3*75 + 2*8 = 241 inside 264
    (rect(75, 75), SV08, 36),     # 6 x 6: 6*75 + 5*8 = 490 inside 494
    (rect(75, 75), A1, 9),        # 3 x 3 inside 250
    (rect(78, 75), SV08, 30),     # 5 across (422) x 6 deep (490); turned it is 6 x 5: still 30
    (rect(10, 10), U1, 225),      # 15 x 15: 15*10 + 14*8 = 262 inside 264
    (disc(37.5), U1, 9),          # a 75 mm disc is no better than its square at three across
])
def test_counts_on_known_plates(shape, b, want):
    places = P.pack(shape, b, gap=8, margin=3)
    assert len(places) == want
    assert_valid(places, b, 8)


def test_round_parts_nest_in_staggered_rows_and_beat_the_grid():
    """40 mm discs: a grid holds 5 x 5 = 25 on the U1; staggered rows (each row slid half a pitch) hold more."""
    places = P.pack(disc(20), U1, gap=8, margin=3)
    assert grid_count(40, 40, U1, 8) == 25
    assert len(places) >= 29
    assert_valid(places, U1, 8)


def test_triangles_pair_up_turned_half_way_round():
    """A triangle tiles with its half-turned twin; on its own it wastes half its bounding box."""
    places = P.pack(tri(60), U1, gap=8, margin=3)
    angles = {round(p.angle) % 360 for p in places}
    assert len(angles) >= 2, "some copies are turned"
    assert len(places) > grid_count(60, 60 * math.sqrt(3) / 2, U1, 8)
    assert_valid(places, U1, 8)


def test_a_part_longer_than_the_bed_fits_turned_across_the_diagonal():
    """300 x 20 mm will not go on a 256 mm bed square-on, but the diagonal is 362 mm."""
    places = P.pack(rect(300, 20), A1, gap=8, margin=3)
    assert len(places) >= 1 and 20 < places[0].angle % 180 < 70
    assert_valid(places, A1, 8)


def test_never_fewer_than_the_rectangle_grid_it_replaced():
    rng = random.Random(20261020)
    for _ in range(12):
        w, d = rng.uniform(8, 140), rng.uniform(8, 140)
        for b in (U1, A1):
            places = P.pack(rect(w, d), b, gap=8, margin=3)
            assert len(places) >= grid_count(w, d, b, 8), (w, d, b.name)
            assert_valid(places, b, 8)


def test_the_limit_caps_the_count_and_the_layout_is_in_plate_order():
    places = P.pack(rect(10, 10), SV08, gap=8, margin=3, limit=50)
    assert len(places) == 50
    keys = [(round(p.y, 1), p.x) for p in places]
    assert keys == sorted(keys), "front row first, left to right: the order the skip-object numbers follow"


def test_a_layout_with_room_to_spare_sits_in_the_middle():
    places = P.pack(rect(75, 75), SV08, gap=8, margin=3, limit=400)
    few = P.nearest_middle(places, 4)
    cx = sum(p.x for p in few) / 4
    cy = sum(p.y for p in few) / 4
    assert abs(cx - 250) < 50 and abs(cy - 250) < 50


# ---------------------------------------------------------------------------------------------- keep-out areas
def test_copies_stay_off_a_keep_out_area():
    b = bed(270, 270, (0, 0, 120, 10))          # a strip along the front-left, like the U1's priming line
    places = P.pack(rect(30, 30), b, gap=8, margin=3)
    assert_valid(places, b, 8)
    assert all(P.bbox(p.poly)[1] >= 10 or P.bbox(p.poly)[0] >= 120 for p in places)
    assert len(places) < len(P.pack(rect(30, 30), bed(270, 270), gap=8, margin=3))


def test_nothing_fits_is_an_empty_answer_not_an_overlap():
    assert P.pack(rect(300, 300), U1, gap=8, margin=3) == []


# ---------------------------------------------------------------------------------------------- the usable bed
U1_START = """SET_PRINT_AUTO_BED_LEVELING ENABLE=1
PRINT_START
G90
G1 Z1.5
G0 X10 Y3 Z2 F18000
M109 S{nozzle_temperature_initial_layer[initial_extruder]}
G1 Z0.2
M83
G1 X110 E15 F360
G1 Z1.5
"""
A1_START = """G1 X-28.5 F30000 ;wipe and shake
M83
G1 X-48.2 Y0 Z10 F10000
G1 E10 F300
G90
G1 X108.000 Y1.000 F30000
G91
G1 Z-0.700 F1200
G90
M83
G0 X128 E10  F{outer_wall_volumetric_speed/(24/20)    * 60}
G0 X133 E.3742  F{outer_wall_volumetric_speed/(0.3*0.5)/4     * 60}
G0 X153 E.3742  F{outer_wall_volumetric_speed/(0.3*0.5)/4     * 60}
;G1 X168 E4.989 F6000
G1 X{first_layer_x} Y5 E2
"""


def test_the_u1_priming_line_is_read_from_its_start_gcode():
    lines = P.prime_lines(U1_START, (0.5, 1, 270.5, 271))
    assert len(lines) == 1
    x0, y0, x1, y1 = lines[0]
    assert x0 == pytest.approx(9) and x1 == pytest.approx(111) and y0 == pytest.approx(2) and y1 == pytest.approx(4)


def test_the_a1_flow_line_is_read_even_with_bare_decimals_and_the_off_bed_purge_is_dropped():
    lines = P.prime_lines(A1_START, (0, 0, 256, 256))
    assert len(lines) == 1, "the purge at X-48 is off the plate; a commented line is not G-code; a templated X is unknown"
    x0, _y0, x1, _y1 = lines[0]
    assert x0 == pytest.approx(107) and x1 == pytest.approx(154), "E.3742 is an extrusion (it is the A1's own spelling)"


def test_relative_moves_are_followed():
    g = "G90\nG1 X50 Y50\nM83\nG91\nG1 X20 E2\nG90\n"
    assert P.prime_lines(g, (0, 0, 200, 200)) == [(49.0, 49.0, 71.0, 51.0)]


def test_usable_bed_from_a_real_shaped_u1_profile_keeps_its_priming_line_clear():
    b = P.usable_bed({"printable_area": ["0.5x1", "270.5x1", "270.5x271", "0.5x271"], "bed_exclude_area": ["0x0"],
                      "machine_start_gcode": U1_START}, name="the U1")
    assert [k.what for k in b.keep_out] == ["the priming line the printer draws before every print"]
    places = P.pack(rect(30, 30), b, gap=8, margin=3)
    assert_valid(places, b, 8)


def test_the_wrap_check_corner_is_kept_clear_only_when_wrap_detection_is_on():
    m = {"printable_area": ["0x0", "256x0", "256x256", "0x256"],
         "head_wrap_detect_zone": ["226x224", "256x224", "256x256", "226x256"]}
    off = P.usable_bed(m, name="the A1")
    assert off.keep_out == [] and "wrap detection is off" in off.notes[0]
    on = P.usable_bed({**m, "enable_wrapping_detection": "1"}, name="the A1")
    assert [k.what for k in on.keep_out] == ["the corner the printer uses to check its nozzle"]
    assert P.usable_bed(m, cfg={"enable_wrapping_detection": ["1"]}).keep_out, "the project can switch it on too"


def test_a_per_head_reach_narrows_the_bed_to_where_every_head_reaches():
    b = P.usable_bed({"printable_area": ["0x0", "300x0", "300x300", "0x300"],
                      "extruder_printable_area": ["0x0,280x0,280x300,0x300", "20x0,300x0,300x300,20x300"]})
    assert b.box == (20, 0, 280, 300)


def test_the_prime_tower_is_a_keep_out_only_when_one_will_be_built():
    cfg = {"enable_prime_tower": "1", "filament_colour": ["#f00", "#0f0"], "prime_tower_width": "35",
           "wipe_tower_x": ["200"], "wipe_tower_y": ["200"]}
    assert P.tower_rect(cfg) == (197.0, 197.0, 238.0, 238.0)
    assert P.tower_rect({**cfg, "filament_colour": ["#f00"]}) is None
    assert P.tower_rect({**cfg, "enable_prime_tower": "0"}) is None


# ---------------------------------------------------------------------------------------------- the file written
NS = 'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"'


def long_bar(path: Path, w=300.0, d=20.0, h=5.0) -> Path:
    """A 300 x 20 mm bar: on a 256 mm bed it only fits turned across the diagonal."""
    v = [(0, 0, 0), (w, 0, 0), (w, d, 0), (0, d, 0), (0, 0, h), (w, 0, h), (w, d, h), (0, d, h)]
    t = [(0, 1, 2), (0, 2, 3), (4, 6, 5), (4, 7, 6), (0, 4, 5), (0, 5, 1), (1, 5, 6), (1, 6, 2), (2, 6, 7), (2, 7, 3),
         (3, 7, 4), (3, 4, 0)]
    xml = (f'<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" {NS}><resources><object id="1" type="model">'
           '<mesh><vertices>' + "".join(f'<vertex x="{a}" y="{b}" z="{c}"/>' for a, b, c in v) + '</vertices><triangles>'
           + "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in t) + '</triangles></mesh></object>'
           '</resources><build><item objectid="1" transform="1 0 0 0 1 0 0 0 1 10 40 0"/></build></model>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", CONTENT_TYPES)
        z.writestr("_rels/.rels", ROOT_RELS)
        z.writestr("3D/3dmodel.model", xml)
    return path


def test_a_turned_copy_is_written_turned_and_lands_where_the_plan_put_it(tmp_path):
    a1 = C.bed_from_size(256, 256, "the A1")
    r = C.make_copies(long_bar(tmp_path / "bar.3mf"), tmp_path / "out.3mf", a1, None)
    assert r["placed"] >= 1 and any(20 < (p["angle"] % 180) < 70 for p in r["layout"])
    hulls, _ = layout.object_footprints(tmp_path / "out.3mf")
    assert len(hulls) == r["placed"]
    for h, p in zip(hulls, r["layout"]):
        xs, ys = [q[0] for q in h], [q[1] for q in h]
        assert min(xs) >= 3 - 1e-3 and min(ys) >= 3 - 1e-3 and max(xs) <= 253 + 1e-3 and max(ys) <= 253 + 1e-3
        cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        assert cx == pytest.approx(p["x"], abs=0.5) and cy == pytest.approx(p["y"], abs=0.5), \
            "the written transform puts the copy where the plan (and the preview) says"
    assert layout.judge(tmp_path / "out.3mf", P.rect_poly((0, 0, 256, 256))).action == "kept", \
        "the slicer is told to keep it: the copies are on the bed and apart"


def test_a_turned_stl_copy_is_written_turned(tmp_path):
    import struct
    w, d, h = 300.0, 20.0, 5.0
    v = [(0, 0, 0), (w, 0, 0), (w, d, 0), (0, d, 0), (0, 0, h), (w, 0, h), (w, d, h), (0, d, h)]
    t = [(0, 1, 2), (0, 2, 3), (4, 6, 5), (4, 7, 6), (0, 4, 5), (0, 5, 1), (1, 5, 6), (1, 6, 2), (2, 6, 7), (2, 7, 3),
         (3, 7, 4), (3, 4, 0)]
    stl = tmp_path / "bar.stl"
    with open(stl, "wb") as f:
        f.write(b"\0" * 80 + struct.pack("<I", len(t)))
        for a, b, c in t:
            f.write(struct.pack("<3f", 0, 0, 0) + b"".join(struct.pack("<3f", *v[i]) for i in (a, b, c)) + b"\0\0")
    r = C.make_copies(stl, tmp_path / "out.3mf", C.bed_from_size(256, 256, "the A1"), 1)
    hulls, _ = layout.object_footprints(tmp_path / "out.3mf")
    xs, ys = [q[0] for q in hulls[0]], [q[1] for q in hulls[0]]
    assert min(xs) >= 3 - 1e-3 and max(xs) <= 253 + 1e-3 and min(ys) >= 3 - 1e-3 and max(ys) <= 253 + 1e-3
    assert r["placed"] == 1


def test_an_stl_is_packed_by_its_real_outline_not_its_bounding_box(tmp_path):
    """A triangular STL: its bounding box tiles as a grid, its real outline pairs up and holds more."""
    import struct
    s, h = 60.0, 8.0
    r = s / math.sqrt(3)
    base = [(r * math.cos(math.radians(a)) + 40, r * math.sin(math.radians(a)) + 40) for a in (90, 210, 330)]
    v = [(x, y, 0.0) for x, y in base] + [(x, y, h) for x, y in base]
    t = [(0, 2, 1), (3, 4, 5), (0, 1, 4), (0, 4, 3), (1, 2, 5), (1, 5, 4), (2, 0, 3), (2, 3, 5)]
    stl = tmp_path / "tri.stl"
    with open(stl, "wb") as f:
        f.write(b"\0" * 80 + struct.pack("<I", len(t)))
        for a, b, c in t:
            f.write(struct.pack("<3f", 0, 0, 0) + b"".join(struct.pack("<3f", *v[i]) for i in (a, b, c)) + b"\0\0")
    got = C.make_copies(stl, tmp_path / "out.3mf", C.bed_from_size(270, 270, "the U1"), None)
    assert got["placed"] > grid_count(60, 60 * math.sqrt(3) / 2, bed(270, 270), 8)


@pytest.mark.parametrize("shape", [rect(1, 1), tri(30), rect(200, 20), disc(8)])
def test_packing_work_is_bounded_even_for_tiny_parts_on_the_biggest_bed(shape, monkeypatch):
    """/v1/adapt/fits packs once per printer, so each must take a moment, not a minute (a 1 mm part took 69 s once).
    Counted in WORK, not seconds, so a busy Mac cannot make this pass or fail: the placements tried and the exact
    overlap tests made are both capped."""
    tried, exact = [0], [0]
    real_ok, real_overlap = P._Ctx.ok_at, P.overlap
    monkeypatch.setattr(P._Ctx, "ok_at", lambda self, *a: tried.__setitem__(0, tried[0] + 1) or real_ok(self, *a))
    monkeypatch.setattr(P, "overlap", lambda *a: exact.__setitem__(0, exact[0] + 1) or real_overlap(*a))
    places = P.pack(shape, SV08, gap=8, margin=3)
    assert 1 <= len(places) <= 400
    assert tried[0] < 600_000, tried[0]      # about a second of work on this Mac
    assert exact[0] < P.FILL_EXACT_BUDGET + 2_000, exact[0]


def test_turned_asymmetric_copies_are_written_exactly_where_the_preview_draws_them(tmp_path):
    """The plate preview draws each layout polygon; the file must hold the same outlines, turned triangles included."""
    import struct
    s, h = 60.0, 8.0
    r = s / math.sqrt(3)
    base = [(r * math.cos(math.radians(a)) + 40, r * math.sin(math.radians(a)) + 40) for a in (90, 210, 330)]
    v = [(x, y, 0.0) for x, y in base] + [(x, y, h) for x, y in base]
    t = [(0, 2, 1), (3, 4, 5), (0, 1, 4), (0, 4, 3), (1, 2, 5), (1, 5, 4), (2, 0, 3), (2, 3, 5)]
    stl = tmp_path / "tri.stl"
    with open(stl, "wb") as f:
        f.write(b"\0" * 80 + struct.pack("<I", len(t)))
        for a, b, c in t:
            f.write(struct.pack("<3f", 0, 0, 0) + b"".join(struct.pack("<3f", *v[i]) for i in (a, b, c)) + b"\0\0")
    got = C.make_copies(stl, tmp_path / "out.3mf", C.bed_from_size(270, 270, "the U1"), None)
    assert len({round(p["angle"]) % 360 for p in got["layout"]}) >= 2
    hulls, _ = layout.object_footprints(tmp_path / "out.3mf")
    for hull, plan in zip(sorted(hulls, key=lambda q: (round(P.bbox(q)[1], 0), P.bbox(q)[0])),
                          sorted(got["layout"], key=lambda q: (round(P.bbox(q["polygon"])[1], 0), P.bbox(q["polygon"])[0]))):
        drawn = [tuple(pt) for pt in plan["polygon"]]
        for pt in hull:
            assert min(math.hypot(pt[0] - q[0], pt[1] - q[1]) for q in drawn) < 0.05, "written != previewed"
