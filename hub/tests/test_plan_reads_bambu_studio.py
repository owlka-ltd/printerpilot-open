"""The plan card's check reads Bambu Studio's G-code: its layers, features, widths and objects, and what really holds a line up.

Every file here is made up by ``studio`` below, in the words Bambu Studio 2.9 writes (measured on real files, none of which is
copied here). THREAT MODEL: accidents. A file nobody could read passing as fine, or so many false warnings nobody reads them.
"""
import zipfile

import pytest

from printerpilot_hub import preflight
from printerpilot_hub.slicer import plan as P

H = 0.2


def box(cx, cy, w, d=None, typ="Outer wall"):
    x0, x1, y0, y1 = cx - w / 2, cx + w / 2, cy - (d or w) / 2, cy + (d or w) / 2
    return typ, [[(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]]


def lines(x0, x1, y0, y1, every, typ):
    n = int((y1 - y0) / every + 1e-9)
    return typ, [[(x0, y0 + k * every), (x1, y0 + k * every)] for k in range(n + 1)]


def studio(path, layers, *, several=False, purge=False):
    """``layers``: one ``{object id: [(feature, [polyline, ...]), ...]}`` per layer, or ``(z, {...})`` to say the height."""
    out = ["; HEADER_BLOCK_START", "; BambuStudio 02.09.01.70", "; HEADER_BLOCK_END", "G90", "M83", "; FEATURE: Custom",
           "G1 X0 Y0 F9000", "G1 X200 Y0 E9"]
    for i, layer in enumerate(layers, 1):
        z, objs = layer if isinstance(layer, tuple) else (i * H, layer)
        out += ["; CHANGE_LAYER", f"; Z_HEIGHT: {z:g}", f"; LAYER_HEIGHT: {H}"]
        for oid, parts in objs.items():
            out.append(f"; OBJECT_ID: {oid}")
            if several:
                out.append(f"; start printing object, unique label id: {oid}")
            for typ, polys in parts:
                out += [f"; FEATURE: {typ}", "; LINE_WIDTH: 0.42"]
                for p in polys:
                    out.append(f"G1 X{p[0][0]:.3f} Y{p[0][1]:.3f} F9000")
                    out += [f"G1 X{x:.3f} Y{y:.3f} E.05" for x, y in p[1:]]
            if several:
                out.append(f"; stop printing object, unique label id: {oid}")
        if purge:                                              # a filament change: the last feature's name is still in force
            out += ["M620 S1A", "T1", "G1 X300 Y300 F9000", "G1 X380 Y300 E20", "M621 S1A"]
    path.write_text("\n".join(out) + "\n")
    return path


def found(path, **cfg):
    out = P.analyze_gcode(path, P.RiskConfig(**cfg))
    assert out["complete"], out["not_checked"]
    return {f["kind"]: f for f in out["flags"]}, out


BLOCK = [box(100, 100, 60), box(100, 100, 59, typ="Inner wall")]
INFILL = lines(71, 129, 71, 129, 6, "Sparse infill")                       # its own infill, 6 mm apart
LID = lines(71, 129, 71, 129, 0.4, "Bridge")                               # 58 mm lines, across or along what is below


# ------------------------------------------------------------------------------------------------ the words
def test_a_thin_tall_wall_and_a_small_foot_are_found(tmp_path):
    f, out = found(studio(tmp_path / "a.gcode", [{47: [box(100, 100, 8)]}] * 130))
    assert out["objects"] == ["Object 1"] and out["layers"] == 130
    m = f["thin_tall_wall"]["measurement"]
    assert m["height_mm"] == 26.0 and 8.0 <= m["thickness_mm"] <= 8.5 and "Object 1" in f["thin_tall_wall"]["message"]
    assert f["small_bed_contact"]["measurement"]["contact_area_mm2"] == 64.0


def test_the_line_width_is_read(tmp_path):
    layers, _ = P.read_toolpaths(studio(tmp_path / "a.gcode", [{47: BLOCK}]))
    assert {s.width for s in layers[0].segs["Object 1"]} == {0.42}


def test_a_stout_block_has_nothing_wrong_with_it(tmp_path):
    f, out = found(studio(tmp_path / "a.gcode", [{47: [*BLOCK, INFILL]}] * 60))
    assert f == {} and out["flag_count"] == 0


def test_several_objects_are_kept_apart_and_numbered_in_order(tmp_path):
    f, out = found(studio(tmp_path / "a.gcode", [{58: [box(40, 40, 8)], 47: [*BLOCK, INFILL]}] * 130, several=True))
    assert out["objects"] == ["Object 1", "Object 2"]
    assert f["thin_tall_wall"]["object"] == "Object 2"                       # label 58: the block (47) comes first


def test_what_is_purged_at_a_filament_change_is_not_part_of_the_object(tmp_path):
    f = studio(tmp_path / "a.gcode", [{47: [*BLOCK, INFILL]}] * 5, purge=True)
    layers, _ = P.read_toolpaths(f)
    assert max(s.x1 for L in layers for s in L.segs["Object 1"]) < 200


def test_orca_slicing_for_a_bambu_printer_keeps_its_own_object_names(tmp_path):
    f = tmp_path / "a.gcode"
    f.write_text("M83\n; CHANGE_LAYER\n; Z_HEIGHT: 0.2\n; LAYER_HEIGHT: 0.2\n; printing object cube.stl id:0 copy 0\n"
                 "; start printing object, unique label id: 25\n; FEATURE: Outer wall\nG1 X10 Y0 E1\n"
                 "; stop printing object cube.stl id:0 copy 0\n; printing object ball.stl id:1 copy 0\n"
                 "; stop printing object, unique label id: 25\n; start printing object, unique label id: 14\nG1 X10 Y9 E1\n")
    assert P.analyze_gcode(f)["objects"] == ["ball.stl", "cube.stl"]


# ------------------------------------------------------------------------------------------------ bridges, both ways
def test_a_flat_ornament_whose_lid_is_laid_over_its_own_infill_is_not_a_bridge(tmp_path):
    """Bambu Studio calls that lid "Bridge" too. Real flat ornaments were told of a 69 mm unsupported bridge."""
    across = ("Sparse infill", [[(y, x) for x, y in p] for p in INFILL[1]])
    f, _ = found(studio(tmp_path / "a.gcode", [{47: [*BLOCK, across]}] * 6 + [{47: [*BLOCK, LID]}]))
    assert f == {}


def test_a_true_bridge_over_nothing_is_still_found_and_measured(tmp_path):
    f, _ = found(studio(tmp_path / "a.gcode", [{47: BLOCK}] * 6 + [{47: [*BLOCK, LID]}]))
    b = f["long_bridge"]
    assert b["layer"] == 7 and 52 <= b["measurement"]["span_mm"] <= 58


# ------------------------------------------------------------------------------------------------ overhangs, both ways
def ledge(*under):
    """A 60 mm block that is suddenly 20 mm wider on every side at layer 11, over ``under`` in the layers before it."""
    low = [{47: [*BLOCK, INFILL, *u]} for u in [()] * (10 - len(under)) + list(under)]
    return [*low, {47: [box(100, 100, 100)]}]


def test_a_ledge_over_nothing_is_found(tmp_path):
    f, _ = found(studio(tmp_path / "a.gcode", ledge()))
    assert f["steep_overhang"]["layer"] == 11 and f["steep_overhang"]["measurement"]["length_mm"] > 300


@pytest.mark.parametrize("what", ["Support", "Support interface", "Top surface"])
def test_a_ledge_held_by_something_two_layers_down_is_not(tmp_path, what):
    """A support stops a layer short of what it holds (top Z distance), and so do separate pieces stacked in one model."""
    pad = lines(48, 152, 48, 152, 2.5 if what == "Support" else 0.8, what)
    f, _ = found(studio(tmp_path / "a.gcode", ledge((pad,), ())))
    assert "steep_overhang" not in f


def test_a_small_step_between_the_part_and_its_support_is_held_by_the_support(tmp_path):
    """1 mm out from the wall below, with support 1.2 mm further out: the wall is nearer, the support is what holds it."""
    def step(*pad):
        return [{47: [*BLOCK, INFILL, *pad]}] * 6 + [{47: [box(100, 100, 62)]}]
    held, _ = found(studio(tmp_path / "a.gcode", step(box(100, 100, 64.4, typ="Support"))))
    bare, _ = found(studio(tmp_path / "b.gcode", step()))
    assert "steep_overhang" not in held and "steep_overhang" in bare


def test_support_that_stops_too_far_below_does_not_hold_it(tmp_path):
    pad = lines(48, 152, 48, 152, 0.8, "Support")
    f, _ = found(studio(tmp_path / "a.gcode", ledge((pad,), (), (), (), ())))
    assert "steep_overhang" in f


def test_a_raised_letter_that_starts_on_top_of_the_infill_is_not_an_overhang(tmp_path):
    f, _ = found(studio(tmp_path / "a.gcode", [{47: [*BLOCK, INFILL]}] * 6 + [{47: [*BLOCK, box(100, 100, 21)]}]))
    assert f == {}


def test_a_wall_over_a_hole_in_the_part_is_an_overhang(tmp_path):
    ring = [box(100, 100, 60), box(100, 100, 40)]                          # a 40 mm hole, and a wall begun inside it
    f, _ = found(studio(tmp_path / "a.gcode", [{47: ring}] * 6 + [{47: [*ring, box(100, 100, 32)]}]))
    assert f["steep_overhang"]["layer"] == 7


def test_objects_printed_one_after_another_are_not_compared_with_each_other(tmp_path):
    """The second object starts again at the bed, after a layer 6 mm up."""
    one = [(k * H, {47: [*BLOCK, INFILL]}) for k in range(1, 31)]
    two = [(k * H, {58: ledge()[k - 1][47]}) for k in range(1, 12)]
    f, out = found(studio(tmp_path / "a.gcode", one + two, several=True))
    assert out["objects"] == ["Object 1", "Object 2"] and f["steep_overhang"]["object"] == "Object 2"


# ------------------------------------------------------------------------------------------------ what was not looked at
def test_bridges_that_were_not_looked_at_for_lack_of_time_are_said(tmp_path, monkeypatch):
    f = studio(tmp_path / "a.gcode", [{47: BLOCK}] * 6 + [{47: [*BLOCK, LID]}])
    layers, _ = P.read_toolpaths(f)
    flags, missed = P._bridges("Object 1", layers, P.RiskConfig(), deadline=0.0)
    assert flags == [] and missed == ["long bridges on Object 1 were looked for only below layer 7 of 7"]


def test_only_a_few_layers_are_kept_while_it_works(tmp_path):
    layers, _ = P.read_toolpaths(studio(tmp_path / "a.gcode", [{47: [*BLOCK, INFILL]}] * 40))
    kept = {}
    for i in range(1, 40):
        P._under("Object 1", layers, i, kept)
    assert len(kept) <= 4


def test_it_does_not_search_back_through_the_object_printed_before(tmp_path):
    one = [(k * H, {47: BLOCK}) for k in range(1, 31)]
    layers, _ = P.read_toolpaths(studio(tmp_path / "a.gcode", [*one, (H, {58: BLOCK}), (2 * H, {58: BLOCK})], several=True))
    assert len(P._under("Object 2", layers, 31, {})) == 1


# ------------------------------------------------------------------------------------------------ projects, and preflight
def project(path, *plates):
    with zipfile.ZipFile(path, "w") as z:
        for k, g in enumerate(plates, 1):
            z.write(g, f"Metadata/plate_{k}.gcode")
    return path


def test_the_plate_inside_a_sliced_project_is_read(tmp_path):
    g = studio(tmp_path / "a.gcode", ledge())
    assert P.analyze_gcode(project(tmp_path / "a.gcode.3mf", g))["flags"] == P.analyze_gcode(g)["flags"] != []
    assert P.analyze_gcode(project(tmp_path / "b.gcode.3mf", g, g))["objects"] == []      # which plate? not guessed


async def test_preflight_reads_it_too_and_never_calls_a_file_it_could_not_read_fine(tmp_path):
    g = studio(tmp_path / "a.gcode", ledge())
    for f in (g, project(tmp_path / "a.gcode.3mf", g)):
        (one,) = await preflight.check_geometry(f)
        assert one.check == "geometry.steep_overhang" and one.severity == preflight.LOOK
    fine = studio(tmp_path / "ok.gcode", [{47: [*BLOCK, INFILL]}] * 6)
    assert [x.severity for x in await preflight.check_geometry(fine)] == [preflight.FINE]
    other = tmp_path / "other.gcode"
    other.write_text("G1 X10 Y0 E1\n" * 20)
    bad = tmp_path / "bad.gcode.3mf"
    bad.write_bytes(b"not a project")
    for f in (other, bad, project(tmp_path / "b.gcode.3mf", g, g)):
        assert [x.severity for x in await preflight.check_geometry(f)] == [preflight.SKIPPED]
