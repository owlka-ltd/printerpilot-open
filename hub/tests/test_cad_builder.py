"""The builder, against the real pinned kernel: each step makes the geometry it says, deterministically, and a
step the kernel cannot do is a plain sentence, never a quiet wrong shape."""
import math
import re
import struct
import time
import zipfile

import pytest

from cad_helpers import SVG, TRAY, part, png_bytes, require_inprocess_kernel    # noqa: E402

require_inprocess_kernel(module_level=True)
from printerpilot_hub.cad import builder, schema     # noqa: E402

BOX = {"id": "b", "op": "box", "size": [40, 30, 20]}


def build(*ops, assets=None):
    return builder.build(schema.parse(part(*ops)), assets).shape


def bbox(s):
    b = s.bounding_box()
    return ([round(b.min.X, 3), round(b.min.Y, 3), round(b.min.Z, 3)], [round(b.max.X, 3), round(b.max.Y, 3), round(b.max.Z, 3)])


def fail(*ops, assets=None):
    with pytest.raises(builder.BuildError) as e:
        build(*ops, assets=assets)
    return e.value


def reader(**files):
    def read(sha):
        return files[sha]
    return read


# ------------------------------------------------------------------------------------ the primitives
def test_box_sits_where_at_says_with_its_bottom_centre():
    s = build({**BOX, "at": [5, 6, 2]})
    assert bbox(s) == ([-15, -9, 2], [25, 21, 22]) and s.volume == pytest.approx(24000)


def test_cylinder_and_rotation():
    s = build({"id": "c", "op": "cylinder", "diameter": 20, "height": 10})
    assert s.volume == pytest.approx(math.pi * 100 * 10, rel=1e-6) and bbox(s)[1][2] == 10
    r = build({"id": "b", "op": "box", "size": [40, 10, 5], "rotate_z": 90})
    assert bbox(r) == ([-5, -20, 0], [5, 20, 5])


def test_rounded_box_loses_exactly_the_corner_material():
    s = build({**BOX, "corner_radius": 5})
    assert s.volume == pytest.approx((40 * 30 - 4 * 25 * (1 - math.pi / 4)) * 20, rel=1e-6)


def test_prism_from_a_polygon_and_a_regular_shape():
    tri = build({"id": "p", "op": "prism", "profile": {"kind": "polygon", "points": [[0, 0], [10, 0], [0, 10]]}, "height": 4})
    assert tri.volume == pytest.approx(200) and bbox(tri) == ([0, 0, 0], [10, 10, 4])
    hexa = build({"id": "p", "op": "prism", "profile": {"kind": "regular_polygon", "sides": 6, "diameter": 20}, "height": 5})
    assert hexa.volume == pytest.approx(0.5 * 6 * 100 * math.sin(math.pi / 3) * 5, rel=1e-6)
    rr = build({"id": "p", "op": "prism", "profile": {"kind": "rounded_rect", "width": 20, "depth": 10, "radius": 2}, "height": 3})
    assert rr.volume == pytest.approx((200 - 4 * 4 * (1 - math.pi / 4)) * 3, rel=1e-6)


def test_tray_is_a_walled_box_with_a_floor_and_an_open_top():
    s = build({**TRAY, "corner_radius": 0})
    assert s.volume == pytest.approx(120 * 60 * 30 - 115.2 * 55.2 * 28, rel=1e-9)
    assert bbox(s) == ([-60, -30, 0], [60, 30, 30])
    assert len(s.solids()) == 1


def test_pot_round_polygonal_and_open_ended():
    rnd = build({"id": "p", "op": "pot", "outer_diameter": 40, "height": 50, "wall": 2, "floor": 3})
    exp = math.pi * 20 ** 2 * 50 - math.pi * 18 ** 2 * 47
    assert rnd.volume == pytest.approx(exp, rel=1e-6)
    hexa = build({"id": "p", "op": "pot", "outer_diameter": 40, "height": 50, "wall": 2, "sides": 6})
    ro, ri = 20, 20 - 2 / math.cos(math.pi / 6)
    area = lambda r: 0.5 * 6 * r * r * math.sin(math.pi / 3)       # noqa: E731
    assert hexa.volume == pytest.approx(area(ro) * 50 - area(ri) * 48, rel=1e-6)       # default floor is 2
    tube = build({"id": "p", "op": "pot", "outer_diameter": 40, "height": 50, "wall": 2, "floor": 0})
    assert tube.volume == pytest.approx(math.pi * (400 - 324) * 50, rel=1e-6)          # open at both ends


def test_divider_and_union_of_overlapping_steps_is_one_solid():
    s = build(TRAY, {"id": "d", "op": "divider", "length": 50, "thickness": 2, "height": 20, "at": [0, 0, 2]})
    assert len(s.solids()) == 1 and s.volume > build(TRAY).volume


def test_a_cut_takes_material_away_and_a_cut_that_misses_is_refused():
    s = build(BOX, {"id": "h", "op": "cylinder", "diameter": 10, "height": 30, "at": [0, 0, -5], "mode": "cut"})
    assert s.volume == pytest.approx(24000 - math.pi * 25 * 20, rel=1e-6)
    e = fail(BOX, {"id": "miss", "op": "box", "size": [5, 5, 5], "at": [200, 0, 0], "mode": "cut"})
    assert "'miss'" in e.reason and "cuts nothing" in e.reason and e.step == "miss"


# ------------------------------------------------------------------------------------ rounding and bevelling
def test_fillet_and_chamfer_remove_the_expected_material():
    f = build(BOX, {"id": "f", "op": "fillet", "edges": "vertical", "radius": 3})
    assert f.volume == pytest.approx((40 * 30 - 4 * 9 * (1 - math.pi / 4)) * 20, rel=1e-6)
    c = build(BOX, {"id": "c", "op": "chamfer", "edges": "top", "length": 2})
    assert c.volume < 24000 and c.is_valid and bbox(c) == bbox(build(BOX))
    top = build(BOX, {"id": "f", "op": "fillet", "edges": "top", "radius": 2})
    bottom = build(BOX, {"id": "f", "op": "fillet", "edges": "bottom", "radius": 2})
    assert top.volume == pytest.approx(bottom.volume, rel=1e-9) and top.volume < 24000


def test_a_rounding_too_big_for_the_part_is_a_plain_sentence_naming_the_step():
    e = fail({"id": "t", "op": "box", "size": [10, 10, 4]}, {"id": "round", "op": "fillet", "edges": "all", "radius": 5})
    assert "'round'" in e.reason and "5 mm is too big for every edge" in e.reason and e.step == "round"


# ------------------------------------------------------------------------------------ lettering
def text_step(**kw):
    return {"id": "t", "op": "emboss_text", "text": "Kim T", "size": 6, "face": "back", **kw}


def test_raised_lettering_stands_proud_of_the_back_by_its_depth_and_stays_one_piece():
    base = build(BOX)
    s = build(BOX, text_step(depth=0.8))
    assert bbox(s)[1][1] == pytest.approx(15.8) and bbox(s)[0] == bbox(base)[0]
    assert bbox(s)[1][0] == bbox(base)[1][0] and bbox(s)[1][2] == bbox(base)[1][2]
    assert len(s.solids()) == 1 and s.is_valid and s.volume > base.volume


def test_engraved_lettering_cuts_in_and_changes_nothing_outside():
    base = build(BOX)
    s = build(BOX, text_step(mode="engraved", depth=0.6))
    assert bbox(s) == bbox(base) and s.volume < base.volume and len(s.solids()) == 1


def test_lettering_goes_on_the_side_named_and_reads_the_right_way():
    for face, axis, sign in (("front", 1, -1), ("back", 1, 1), ("left", 0, -1), ("right", 0, 1), ("top", 2, 1)):
        s = build(BOX, text_step(face=face, text="Hi", size=5))
        lo, hi = bbox(s)
        grew = (hi[axis] - bbox(build(BOX))[1][axis]) if sign > 0 else (bbox(build(BOX))[0][axis] - lo[axis])
        assert grew == pytest.approx(0.8), face


def test_the_back_of_a_part_turned_corner_to_corner_is_its_long_wall_and_the_text_follows_it():
    """MUTATION: require the face to look EXACTLY back. A slot turned 45 degrees would then have no back at all, and
    the lettering would land on whatever small axis-aligned wall was left."""
    turned = {"id": "slot", "op": "tray", "size": [100, 20, 40], "wall": 2.4, "floor": 2.4, "rotate_z": 45}
    base = build(turned)
    s = build(turned, text_step(text="Hi", size=6))
    letters = (s - base).bounding_box().center()
    assert letters.X < -5 and letters.Y > 5 and s.volume > base.volume and len(s.solids()) == 1


def test_the_offset_moves_the_lettering_on_its_face():
    a = build(BOX, text_step(text="Hi", size=5, offset=[0, 0]))
    b = build(BOX, text_step(text="Hi", size=5, offset=[6, -4]))
    base = build(BOX)
    ca, cb = (a - base).bounding_box().center(), (b - base).bounding_box().center()      # the letters alone
    # seen from the back, "right" is world minus X, so an offset of +6 across moves the letters 6 mm towards minus X
    assert (cb.X - ca.X, cb.Z - ca.Z) == (pytest.approx(-6, abs=0.2), pytest.approx(-4, abs=0.2))
    assert b.volume == pytest.approx(a.volume, rel=0.01)               # same letters, same material


def test_lettering_hanging_off_the_edge_is_refused_with_the_share_that_would_be_supported():
    """MUTATION: drop the backing test. A 100 mm sign on a 40 mm wall would be accepted as floating letters."""
    e = fail(BOX, text_step(text="Sample Meadow Primary School", size=10))
    assert re.search(r"only \d+% of it would sit on the back of the part", e.reason), e.reason
    assert "Make it smaller, shorter or move it" in e.reason and e.step == "t"
    e2 = fail(BOX, text_step(text="Hi", size=5, offset=[19, 0]))                    # half off the right edge
    assert "would sit on the back" in e2.reason


def test_engraving_deeper_than_the_wall_is_refused():
    thin = {"id": "w", "op": "tray", "size": [60, 40, 20], "wall": 0.8, "floor": 0.8, "at": [0, 0, 0]}
    e = fail(thin, text_step(text="Hi", size=5, mode="engraved", depth=2.0, offset=[0, 0]))
    assert "cut through" in e.reason


def test_there_must_be_a_flat_side_to_put_it_on():
    e = fail({"id": "p", "op": "pot", "outer_diameter": 30, "height": 40, "wall": 2}, text_step())
    assert "no flat back on this part to put it on" in e.reason


# ------------------------------------------------------------------------------------ pictures
def pic(**kw):
    return {"id": "logo", "op": "emboss_image", "asset": "a" * 64, "width": 20, "face": "back", **kw}


def test_a_raster_picture_is_raised_as_relief_and_invert_swaps_light_and_dark():
    png = png_bytes()
    rd = reader(**{"a" * 64: png})
    base = build(BOX)
    ring = build(BOX, pic(), assets=rd)
    inv = build(BOX, pic(invert=True), assets=rd)
    assert bbox(ring)[1][1] == pytest.approx(15.8) and len(ring.solids()) == 1
    # the ring is dark on white; inverted, the raised area is the (larger) white background instead
    assert (inv.volume - base.volume) > (ring.volume - base.volume) * 1.1 > 0


def test_picture_failures_are_plain_sentences():
    rd = lambda data: reader(**{"a" * 64: data})      # noqa: E731
    assert "nothing in that picture is dark enough" in fail(BOX, pic(), assets=rd(png_bytes(shape="blank"))).reason
    assert "too detailed" in fail(BOX, pic(), assets=rd(png_bytes(size=100, shape="noise"))).reason
    assert "not a picture I can read" in fail(BOX, pic(), assets=rd(b"not an image at all")).reason
    assert "no pictures are available" in fail(BOX, pic()).reason
    missing = fail(BOX, pic(), assets=reader())
    assert "not stored with this design" in missing.reason and missing.step == "logo"
    assert "over 1 MB" in fail(BOX, pic(), assets=rd(b"x" * 1_000_001)).reason


def test_an_svg_logo_is_raised_to_the_width_asked():
    s = build(BOX, pic(width=16), assets=reader(**{"a" * 64: SVG}))
    assert bbox(s)[1][1] == pytest.approx(15.8) and len(s.solids()) == 1 and s.volume > build(BOX).volume


# ------------------------------------------------------------------------------------ determinism
def export(shape, tmp, tag):
    return builder.write_formats(shape, {f: str(tmp / f"{tag}.{f}") for f in ("step", "stl", "3mf", "glb")})


DESK = (TRAY, {"id": "pot", "op": "pot", "outer_diameter": 46, "height": 90, "wall": 2.4, "sides": 6, "at": [-40, -40, 0]},
        text_step(text="Kim", size=7))


def test_the_same_description_gives_byte_identical_files_twice_even_across_seconds(tmp_path):
    """MUTATION: remove the STEP header normalisation (step files then differ by a second) or swap the 3MF writer
    for the kernel's (it stamps a fresh id and time into every file)."""
    a = export(build(*DESK), tmp_path, "a")
    time.sleep(1.1)
    b = export(build(*DESK), tmp_path, "b")
    for fmt in ("step", "stl", "3mf", "glb"):
        assert a[fmt]["sha256"] == b[fmt]["sha256"], fmt
        assert a[fmt]["bytes"] > 1000


def test_many_exports_in_one_process_give_the_same_step_file_every_time(tmp_path):
    """MUTATION: remove the renumbering of the assembly-usage ids. The kernel keeps a counter for the life of the
    process and writes it into every STEP file, so a long-running worker would give a new file for the same part on
    every export (found when two designs from one description differed at byte 62,683)."""
    shas = {export(build(TRAY), tmp_path, f"n{i}")["step"]["sha256"] for i in range(4)}
    assert len(shas) == 1
    text = open(tmp_path / "n3.step").read()
    ids = re.findall(r"NEXT_ASSEMBLY_USAGE_OCCURRENCE\('(\d+)'", text)
    assert ids and ids == [str(i) for i in range(1, len(ids) + 1)]


def test_the_step_header_carries_the_fixed_time_not_the_clock(tmp_path):
    out = export(build(BOX), tmp_path, "a")
    head = open(out["step"]["path"]).read(600)
    assert builder.FIXED_STEP_TIME in head and str(time.gmtime().tm_year) not in head.split("FILE_NAME")[1][:80]


def test_exports_are_what_a_slicer_expects(tmp_path):
    out = export(build(*DESK), tmp_path, "a")
    stl = open(out["stl"]["path"], "rb").read()
    n = struct.unpack("<I", stl[80:84])[0]
    assert len(stl) == 84 + 50 * n and n > 1000                    # binary STL, count matches the bytes
    z = zipfile.ZipFile(out["3mf"]["path"])
    assert z.namelist() == ["[Content_Types].xml", "_rels/.rels", "3D/3dmodel.model"]
    assert all(i.date_time == (1980, 1, 1, 0, 0, 0) for i in z.infolist())
    model = z.read("3D/3dmodel.model").decode()
    assert 'unit="millimeter"' in model and model.count("<triangle ") > 1000
    assert open(out["glb"]["path"], "rb").read(4) == b"glTF"
    assert open(out["step"]["path"]).read(14) == "ISO-10303-21;\n"
    with pytest.raises(builder.BuildError, match="cannot export"):
        builder.write_formats(build(BOX), {"obj": str(tmp_path / "x.obj")})


def test_the_stamp_names_the_exact_kernel_and_font():
    st = builder.kernel_stamp()
    assert st["kernel_version"] == schema.KERNEL_PIN == "0.13.0"
    assert st["font"]["file"] and len(st["font"]["sha256"]) == 64 and st["schema_version"] == 1


def test_no_font_means_no_lettering_rather_than_a_silent_substitute(monkeypatch):
    monkeypatch.setattr(builder, "FONT_CANDIDATES", ())
    monkeypatch.delenv("PRINTERPILOT_CAD_FONT", raising=False)
    assert "no font on this computer" in fail(BOX, text_step()).reason


# ------------------------------------------------------------------------------------ measuring
def test_mesh_edges_counts_a_sealed_solid_as_sealed_and_an_open_shell_as_open():
    ok = builder.mesh_edges(build(BOX))
    assert ok["open_edges"] == 0 and ok["overshared_edges"] == 0 and ok["triangles"] == 12
    face = builder.bd.Face.make_rect(10, 10) if hasattr(builder.bd.Face, "make_rect") else builder.bd.Rectangle(10, 10).face()
    assert builder.mesh_edges(face)["open_edges"] == 4


def test_thin_walls_flags_a_half_millimetre_wall_and_passes_a_normal_one():
    """MUTATION: change the comparison to `thick > min_wall`, or make the ray start on the far side."""
    thin = builder.thin_walls(build({**TRAY, "wall": 0.5, "floor": 2.0}), 0.8)
    assert thin["checked"] and thin["min_mm"] == pytest.approx(0.5, abs=0.05) and thin["thin_area_mm2"] > 100
    fine = builder.thin_walls(build(TRAY), 1.2)
    assert fine["checked"] and fine["min_mm"] >= 1.9 and fine["thin_area_mm2"] == 0.0
    assert fine["at"] is not None and fine["samples"] > 10


def test_thin_lettering_strokes_are_found():
    small = builder.thin_walls(build(BOX, text_step(text="Kim", size=3.2)), 0.8)
    big = builder.thin_walls(build(BOX, text_step(text="Kim", size=10)), 0.8)
    assert small["thin_area_mm2"] > big["thin_area_mm2"] and small["min_mm"] < 0.8


BIG_TRAY = {"id": "big", "op": "tray", "size": [200, 150, 40], "wall": 2.4, "floor": 2.0, "at": [0, 0, 0]}
LONG_TEXT = {"id": "t", "op": "emboss_text", "text": "Sample Meadow School, Exampletown, Countyshire EX4",
             "size": 3, "face": "back", "depth": 0.8}


def test_a_big_mesh_with_fine_lettering_is_measured_completely_and_the_thin_strokes_are_found():
    """MUTATION: sample instead of measuring every triangle, or sum only the sampled triangles' own areas. On this part
    (about 23,000 triangles) the old area-spread used 232 samples and reported 1.1 mm2 of thin surface against a true
    ~150 mm2, which read as noise: it passed a fragile part as 'every wall is at least 1.2 mm thick'."""
    shape = build(BIG_TRAY, LONG_TEXT)
    assert builder._welded_mesh(shape, 0.05, 0.3)[1].shape[0] > 6000       # bigger than the old cap
    t = builder.thin_walls(shape, 1.2)
    assert t["checked"] and t["samples"] == builder._welded_mesh(shape, 0.05, 0.3)[1].shape[0]   # every triangle
    assert t["min_mm"] < 0.4 and t["thin_area_mm2"] > 250        # measured 297 mm2 over every triangle
    from printerpilot_hub.cad import checks
    ev = checks.evaluate({**builder.measure(shape, 1.2)}, checks.Bed(256, 256, 256, "A1"))
    walls = next(c for c in ev["checks"] if c["check"] == "walls")
    assert walls["status"] in (checks.WARN, checks.FAIL) and "every wall is at least" not in walls["sentence"].lower()


def test_a_part_with_more_triangles_than_it_will_measure_is_unknown_never_a_pass(monkeypatch):
    """The rule: no partial evidence may become a PASS."""
    from printerpilot_hub.cad import checks
    monkeypatch.setattr(builder, "MAX_SAMPLES", 50)
    m = builder.measure(build(BIG_TRAY, LONG_TEXT), 1.2)
    assert m["thin"]["checked"] is False and "will not report a thickness from part of it" in m["thin"]["error"]
    ev = checks.evaluate(m, checks.Bed(256, 256, 256, "A1"))
    walls = next(c for c in ev["checks"] if c["check"] == "walls")
    assert walls["status"] == checks.UNKNOWN and not ev["ready"]


def test_a_wall_of_exactly_the_warning_thickness_is_not_called_thin():
    """The ray starts 1 mm/1000 inside the surface; that offset is added back, so 1.2 mm measures 1.2, not 1.196."""
    from printerpilot_hub.cad import checks
    flat = builder.thin_walls(build({**TRAY, "wall": 1.2, "corner_radius": 0}), 1.2)        # no faceted corners
    assert flat["min_mm"] == pytest.approx(1.2, abs=0.0006), "the 0.001 start offset must be added back"
    ok = builder.thin_walls(build({**TRAY, "wall": 1.2}), 1.2)
    assert ok["min_mm"] == pytest.approx(1.2, abs=0.01) and ok["thin_area_mm2"] == 0.0
    m = builder.measure(build({**TRAY, "wall": 1.2}), 1.2)
    assert next(c for c in checks.evaluate(m, checks.Bed(256, 256, 256, "A1"))["checks"] if c["check"] == "walls")["status"] == checks.PASS
    least = builder.thin_walls(build({**TRAY, "wall": 0.4, "floor": 2.0}), 1.2)       # the schema's own minimum
    assert least["min_mm"] == pytest.approx(0.4, abs=0.01)
    from printerpilot_hub.cad.checks import evaluate
    assert next(c for c in evaluate(builder.measure(build({**TRAY, "wall": 0.4}), 1.2), checks.Bed(256, 256, 256, "A1"))["checks"]
                if c["check"] == "walls")["status"] == checks.WARN                     # one line prints: warn, not fail


def test_base_and_overhang_are_measured():
    flat = builder.surfaces(build(BOX))
    assert flat["base_area_mm2"] == pytest.approx(1200) and flat["overhang_area_mm2"] == 0
    shelf = build({"id": "post", "op": "box", "size": [10, 10, 40]},
                  {"id": "shelf", "op": "box", "size": [60, 60, 3], "at": [0, 0, 30]})
    s = builder.surfaces(shelf)
    assert s["base_area_mm2"] == pytest.approx(100) and s["overhangs"][0]["height_mm"] == 30.0
    assert s["overhang_area_mm2"] == pytest.approx(60 * 60 - 100)


def test_measure_reports_everything_the_checks_need_as_plain_data():
    m = builder.measure(build(*DESK), 1.2)
    assert {"volume_mm3", "size_mm", "min_mm", "solids", "valid", "mesh", "thin", "base_area_mm2", "overhang_area_mm2"} <= set(m)
    assert m["solids"] == 1 and m["valid"] and m["mesh"]["open_edges"] == 0
    import json
    json.dumps(m)                                                  # plain data only: it crosses a process boundary


def test_open_edges_are_located_so_a_failed_check_can_say_where():
    """A face has four open edges; their midpoints are reported. MUTATION: drop the `open_edge_points` block in mesh_edges."""
    face = builder.bd.Rectangle(10, 10).face()
    m = builder.mesh_edges(face)
    assert m["open_edges"] == 4 and len(m["open_edge_points"]) == 4
    assert sorted(map(tuple, m["open_edge_points"]))[0] in {(-5.0, 0.0, 0.0), (0.0, -5.0, 0.0), (0.0, 5.0, 0.0), (5.0, 0.0, 0.0)}
    assert "open_edge_points" not in builder.mesh_edges(build(BOX))
