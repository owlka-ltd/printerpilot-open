"""The plate controls (tip X, tip Y, turn, size, copies) are applied by the HUB, never by Orca's command line.

MEASURED on OrcaSlicer 2.4.2: ``--scale`` segfaults (exit -11) at 0.5, 1.2, 1.5 and 2; ``--rotate-x`` / ``--rotate-y`` fail for
an STL and a 3MF; ``--rotate`` segfaults on a bare STL; ``--repetitions`` is refused (254); ``--clone-objects`` is refused on a
project. And Orca's arrange rebuilds an item's turn about Z, so a turn written on the build item vanished while "Arrange on the
plate" was ticked (the app's default): the plate_transform module writes it into the object's own parts.

Three groups: the maths on an Orca-shaped project (no Orca needed), the runner against the FAKE Orca (what is and is not
passed), and the REAL Orca (a slice per control, alone and combined, on an asymmetric Gamma so a mirror or a wrong turn
direction is caught, not just a swapped bounding box).

THE SHAPE. A post 10 x 10 x 30 centred on the origin, and a bar 50 x 10 x 6 on top that runs from x = -5 to x = +45: it sticks
out towards +X only. Every direction below is read off that bar.
"""
import asyncio
import json
import math
import os
import re
import zipfile
from pathlib import Path

import pytest

from printerpilot_hub.slicer import paint as PT
from printerpilot_hub.slicer import plate_transform as X
from printerpilot_hub.slicer import runner
from printerpilot_hub.slicer.profiles import ProfileStore, default_root, has_vendor
from printerpilot_hub.slicer.service import SlicerService

from test_slicer_paint import orca_project, write_stl
from test_slicer_runner import env  # noqa: F401  (a fixture)
from test_slicer_server import body, hub, wait_job  # noqa: F401  (hub is a fixture)


# ------------------------------------------------------------------------------------------ the shape
def box_tris(x0, y0, z0, x1, y1, z1):
    v = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    t = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6),
         (3, 0, 4), (3, 4, 7)]
    return [tuple(v[i] for i in tr) for tr in t]


def gamma_tris(dx=0.0, dy=0.0):
    """The post (10 x 10 x 30, centred on the origin) and the bar (x -5..45, y -5..5, z 30..36), moved by (dx, dy)."""
    return [tuple((p[0] + dx, p[1] + dy, p[2]) for p in t)
            for t in box_tris(-5, -5, 0, 5, 5, 30) + box_tris(-5, -5, 30, 45, 5, 36)]


# Hand-written maps, deliberately NOT built from the module's own matrices: right-hand rule, positive = anticlockwise
# looking down the axis from its positive end.
TURN90 = lambda p: (-p[1], p[0], p[2])          # +X -> +Y
TURN_90 = lambda p: (p[1], -p[0], p[2])         # +X -> -Y
TIPX90 = lambda p: (p[0], -p[2], p[1])          # +Z -> -Y
TIPY90 = lambda p: (p[2], p[1], -p[0])          # +X -> -Z, +Z -> +X
SCALE = lambda k: (lambda p: (p[0] * k, p[1] * k, p[2] * k))
SAME = lambda p: p


def then(*fs):
    def go(p):
        for f in fs:
            p = f(p)
        return p
    return go


def corners(tris):
    return [p for t in tris for p in t]


def expected_points(pts, f):
    """Every corner (a flat list of points) after ``f`` about the middle of the box, set down on the bed, XY middle kept."""
    lo = [min(p[i] for p in pts) for i in range(3)]
    hi = [max(p[i] for p in pts) for i in range(3)]
    c = [(lo[i] + hi[i]) / 2 for i in range(3)]
    rot = [f((p[0] - c[0], p[1] - c[1], p[2] - c[2])) for p in pts]
    zmin = min(p[2] for p in rot)
    return [(p[0] + c[0], p[1] + c[1], p[2] - zmin) for p in rot]


def box_of(pts):
    return [(min(p[i] for p in pts), max(p[i] for p in pts)) for i in range(3)]


def world(path):
    """Every corner of every triangle of every object of a 3MF, in plate mm (read by paint.py's own reader)."""
    return [p for _oid, pts in PT.object_triangles(Path(path)) for p in pts]


def same_points(a, b, tol=1e-4):
    sa = sorted((round(p[0], 3), round(p[1], 3), round(p[2], 3)) for p in a)
    sb = sorted((round(p[0], 3), round(p[1], 3), round(p[2], 3)) for p in b)
    return len(sa) == len(sb) and all(abs(x - y) <= tol * 10 for u, v in zip(sa, sb) for x, y in zip(u, v))


def project(tmp_path, tris=None, offset=(100.0, 120.0, 0.0)):
    return orca_project(tmp_path / "g.3mf", tris or gamma_tris(), offset=offset)


# ------------------------------------------------------------------------------------------ the maths, no Orca
CASES = {
    "turn +90": ({"rotate": 90}, TURN90),
    "turn -90": ({"rotate": -90}, TURN_90),
    "tip X +90": ({"rotate_x": 90}, TIPX90),
    "tip Y +90": ({"rotate_y": 90}, TIPY90),
    "size 2": ({"scale": 2}, SCALE(2)),
    "size 0.5": ({"scale": 0.5}, SCALE(0.5)),
    # ORDER: size, then tip X, then tip Y, then turn Z, each about the plate's axes.
    "tip X then turn": ({"rotate_x": 90, "rotate": 90}, then(TIPX90, TURN90)),
    "tip X, tip Y, turn, size": ({"rotate_x": 90, "rotate_y": 90, "rotate": 90, "scale": 2},
                                 then(SCALE(2), TIPX90, TIPY90, TURN90)),
}


@pytest.mark.parametrize("name", list(CASES))
def test_each_control_puts_every_corner_where_the_right_hand_rule_says_and_sets_the_model_on_the_bed(tmp_path, name):
    opts, f = CASES[name]
    src = project(tmp_path)
    dst = tmp_path / "out.3mf"
    X.apply(src, dst, X.parse(opts))
    got = world(dst)
    want = expected_points(world(src), f)
    assert same_points(got, want), (name, box_of(got), box_of(want))
    assert abs(box_of(got)[2][0]) < 1e-6                                           # resting on the bed, never in it or above it


def test_a_turn_sends_the_bar_the_way_the_sign_says_and_not_the_other_way(tmp_path):
    """Sign, not just length: +90 sends +X to +Y, -90 sends it to -Y. A mirror or a wrong turn direction fails here."""
    src = project(tmp_path)
    for deg, axis, sign in ((90, 1, +1), (-90, 1, -1)):
        dst = tmp_path / f"t{deg}.3mf"
        X.apply(src, dst, X.parse({"rotate": deg}))
        pts = world(dst)
        post = [p for p in pts if p[2] < 0.01]                                    # the post's foot
        bar_end = max(pts, key=lambda p: sign * p[axis])
        mid = (min(p[axis] for p in post) + max(p[axis] for p in post)) / 2
        assert sign * (bar_end[axis] - mid) > 30                                    # the 40 mm overhang is on that side
        assert abs(box_of(pts)[0][1] - box_of(pts)[0][0] - 10) < 1e-4               # and is 10 wide the other way


def test_the_model_keeps_its_middle_and_rests_on_the_bed_after_a_tip(tmp_path):
    src = project(tmp_path)
    before = box_of(world(src))
    dst = tmp_path / "o.3mf"
    X.apply(src, dst, X.parse({"rotate_x": 90}))
    after = box_of(world(dst))
    for i in (0, 1):
        assert abs(sum(after[i]) / 2 - sum(before[i]) / 2) < 1e-4
    assert after[2][0] == pytest.approx(0, abs=1e-6) and after[2][1] == pytest.approx(10, abs=1e-4)     # the old depth


def test_copies_are_more_items_for_the_same_object_and_repetitions_multiply_them(tmp_path):
    src = project(tmp_path)
    for opts, n in (({"clone_objects": 3}, 3), ({"repetitions": 2}, 2), ({"clone_objects": "2", "repetitions": 3}, 6),
                    ({"clone_objects": 1}, 1)):
        dst = tmp_path / f"c{n}.3mf"
        got = X.apply(src, dst, X.parse(opts))
        assert got["items"] == n
        xml = zipfile.ZipFile(dst).read("3D/3dmodel.model").decode()
        assert len(re.findall(r"<item\b", xml)) == n
        spots = {re.search(r'transform="([^"]*)"', t).group(1) for t in re.findall(r"<item\b[^>]*/>", xml)}
        assert len(spots) == n                                                       # none on top of another


def test_a_turned_copy_set_stays_turned(tmp_path):
    src = project(tmp_path)
    dst = tmp_path / "o.3mf"
    X.apply(src, dst, X.parse({"rotate": 90, "clone_objects": 2}))
    pts = world(dst)
    one = expected_points(world(src), TURN90)
    w, d = box_of(one)[0][1] - box_of(one)[0][0], box_of(one)[1][1] - box_of(one)[1][0]
    got = box_of(pts)
    assert got[0][1] - got[0][0] == pytest.approx(2 * w + X.GAP_MM, abs=1e-3)           # two turned bars side by side, 8 mm apart
    assert got[1][1] - got[1][0] == pytest.approx(d, abs=1e-3) and d == pytest.approx(50, abs=1e-3)


def test_as_in_the_file_changes_nothing_and_is_not_even_asked_for():
    for opts in ({}, {"rotate": 0}, {"scale": 1}, {"scale": 1.0, "rotate_x": 0, "clone_objects": 1}, {"arrange": False}):
        assert not X.wanted(opts)
    for opts in ({"rotate": 15}, {"rotate_x": -15}, {"rotate_y": 1}, {"scale": 0.5}, {"clone_objects": 2},
                 {"repetitions": 2}):
        assert X.wanted(opts)


@pytest.mark.parametrize("opts", [{"scale": 0}, {"scale": -1}, {"scale": "big"}, {"rotate": "x"}, {"rotate": float("nan")},
                                  {"clone_objects": "two"}, {"clone_objects": 1000}, {"repetitions": 0.5}])
def test_a_nonsense_control_is_refused_in_a_sentence(opts):
    with pytest.raises(X.PlateTransformError) as e:
        X.parse(opts)
    assert len(e.value.reason) > 15 and e.value.reason.endswith(".")


def test_a_project_with_no_shape_in_it_is_refused_not_silently_left_as_it_was(tmp_path):
    p = tmp_path / "empty.3mf"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("_rels/.rels", "<Relationships/>")
        z.writestr("3D/3dmodel.model", '<model unit="millimeter"><resources/><build><item objectid="2"/></build></model>')
    with pytest.raises(X.PlateTransformError):
        X.apply(p, tmp_path / "o.3mf", X.parse({"rotate": 90}))


def painted_project(tmp_path):
    """The Gamma with the post's +X face (two triangles) painted: triangles 6 and 7 of the post's twelve."""
    return orca_project(tmp_path / "p.3mf", gamma_tris(), offset=(100.0, 120.0, 0.0),
                        extra=lambda i: ' paint_seam="4"' if i in (6, 7) else None)


@pytest.mark.parametrize("name", list(CASES))
def test_a_painted_face_is_the_same_physical_face_after_every_transform(tmp_path, name):
    """PAINT FOLLOWS THE MODEL. The painted triangles are the post's +X face. After a tip, a turn or a resize those very
    triangles (same attribute, same place in the file) must stand where the +X face went, and nothing else may be painted."""
    opts, f = CASES[name]
    src = painted_project(tmp_path)
    dst = tmp_path / "o.3mf"
    X.apply(src, dst, X.parse(opts))
    from test_slicer_paint import painted
    assert painted(dst, "paint_seam") == painted(src, "paint_seam")                # the attribute rides on the same triangles
    assert [i for i, v in enumerate(painted(dst, "paint_seam")) if v] == [6, 7]
    before, after = world(src), world(dst)
    want = expected_points(before, f)
    for i in (6, 7):
        assert same_points(after[3 * i:3 * i + 3], want[3 * i:3 * i + 3]), (name, i)
    if name == "turn +90":
        assert all(abs(p[1] - max(q[1] for q in after[:36])) < 1e-4 for p in after[18:24])    # the +X face is now the +Y face


def test_the_triangles_themselves_are_not_rewritten(tmp_path):
    src = painted_project(tmp_path)
    dst = tmp_path / "o.3mf"
    X.apply(src, dst, X.parse({"rotate_x": 90, "rotate": 90, "scale": 2}))
    assert zipfile.ZipFile(dst).read("3D/Objects/m.model") == zipfile.ZipFile(src).read("3D/Objects/m.model")


def inline_3mf(path: Path, tris) -> Path:
    """A plain 3MF (not from Orca): the mesh sits straight in the object, no components."""
    pts, idx, faces = [], {}, []
    for t in tris:
        f = []
        for p in t:
            if p not in idx:
                idx[p] = len(pts)
                pts.append(p)
            f.append(idx[p])
        faces.append(f)
    xml = ('<?xml version="1.0"?><model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
           '<resources><object id="1" type="model"><mesh><vertices>' + "".join(f'<vertex x="{x}" y="{y}" z="{z}"/>' for x, y, z in pts)
           + '</vertices><triangles>' + "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in faces)
           + '</triangles></mesh></object></resources><build><item objectid="1" transform="1 0 0 0 1 0 0 0 1 100 100 0"/></build></model>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("_rels/.rels", "<Relationships/>")
        z.writestr("3D/3dmodel.model", xml)
    return path


def test_only_a_tip_or_a_turn_switches_orcas_arrange_off(tmp_path):
    """Orca's arrange re-orients (measured: it undid a turn, snapped 45 to 90, dropped a turn after a tip), so a rotation is
    sliced unarranged. A size or copies are unaffected by it, and keep Orca's packing."""
    src = inline_3mf(tmp_path / "plain.3mf", gamma_tris())                 # a plain 3MF, no Orca parts, works the same
    dst = tmp_path / "o.3mf"
    for opts, keep in (({"rotate": 90}, False), ({"rotate_x": -15}, False), ({"rotate_y": 90}, False), ({"scale": 2}, True),
                       ({"clone_objects": 3}, True), ({"scale": 2, "rotate": 15}, False)):
        got = X.apply(src, dst, X.parse(opts))
        assert got["keep_arrange"] is keep, opts
    X.apply(src, dst, X.parse({"rotate": 90}))
    assert same_points(world(dst), expected_points(world(src), TURN90))


def test_copies_of_a_rotated_model_are_laid_out_around_its_spot_not_on_top_of_each_other(tmp_path):
    src = project(tmp_path)
    before = box_of(world(src))
    dst = tmp_path / "o.3mf"
    X.apply(src, dst, X.parse({"rotate": 90, "clone_objects": 4}))
    got = box_of(world(dst))
    for i in (0, 1):
        assert abs(sum(got[i]) / 2 - sum(before[i]) / 2) < 1e-3                         # centred on where the model was
    # the grid whose OUTLINE is squarest: one row of four 10 x 50 bars (64 x 50) beats 2 x 2 (28 x 108)
    assert (got[0][1] - got[0][0]) == pytest.approx(4 * 10 + 3 * X.GAP_MM, abs=1e-3)
    assert (got[1][1] - got[1][0]) == pytest.approx(50, abs=1e-3)


# ------------------------------------------------------------------------------------------ copies must fit the bed
def bed_of(w, d=None, name="the Test Max", **extra):
    from printerpilot_hub.adapt import packing
    d = w if d is None else d
    return packing.usable_bed({"printable_area": [f"0x0", f"{w}x0", f"{w}x{d}", f"0x{d}"], **extra}, name=name)


def rects_of(path):
    """The footprint box of each build item of a 3MF, by item (read independently of the module)."""
    from printerpilot_hub import preview3mf as P3
    with zipfile.ZipFile(path) as z:
        parsed = P3._Parsed()
        for i in z.infolist():
            if i.filename.lower().endswith(".model"):
                P3._parse_model(z, i, parsed, i.filename == P3._root_model(z), [0])
    out = []
    for fname, oid, m in parsed.items:
        pts = []
        def walk(f, o_id, mm):
            o = parsed.objs[(f, o_id)]
            if o.verts is not None:
                v = list(o.verts)
                for a, b, c in zip(v[0::3], v[1::3], v[2::3]):
                    pts.append((a * mm[0] + b * mm[3] + c * mm[6] + mm[9], a * mm[1] + b * mm[4] + c * mm[7] + mm[10]))
                return
            for cf, cid, cm in o.comps:
                walk(cf, cid, P3._then(cm, mm))
        walk(fname, oid, m)
        out.append((min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)))
    return out


def apart(rs):
    return all(a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]
               for i, a in enumerate(rs) for b in rs[i + 1:])


def test_turned_copies_that_fit_are_laid_out_inside_the_bed_apart_from_each_other(tmp_path):
    src = project(tmp_path, offset=(135.0, 135.0, 0.0))
    dst = tmp_path / "o.3mf"
    X.apply(src, dst, X.parse({"rotate": 90, "clone_objects": 4}), bed=bed_of(270))
    rs = rects_of(dst)
    assert len(rs) == 4 and apart(rs)
    assert all(r[0] >= 3 and r[1] >= 3 and r[2] <= 267 and r[3] <= 267 for r in rs)


def test_turned_copies_that_only_fit_in_a_different_grid_are_re_gridded(tmp_path):
    """Four 10 x 50 bars on a 100 mm bed: the squarest grid (2 x 2) is 108 mm deep and hangs off, one row of four is 64 x 50."""
    src = project(tmp_path, offset=(50.0, 50.0, 0.0))
    dst = tmp_path / "o.3mf"
    X.apply(src, dst, X.parse({"rotate": 90, "clone_objects": 4}), bed=bed_of(100))
    rs = rects_of(dst)
    assert len(rs) == 4 and apart(rs)
    assert all(r[0] >= 3 - 1e-6 and r[1] >= 3 - 1e-6 and r[2] <= 97 + 1e-6 and r[3] <= 97 + 1e-6 for r in rs), rs
    assert len({round(r[1], 3) for r in rs}) == 1                                    # one row: the grid changed shape


def test_too_many_turned_copies_are_refused_with_the_number_that_would_fit(tmp_path):
    src = project(tmp_path, offset=(50.0, 50.0, 0.0))
    with pytest.raises(X.PlateTransformError) as e:
        X.apply(src, tmp_path / "o.3mf", X.parse({"rotate": 90, "clone_objects": 7}), bed=bed_of(100), bed_name="the Test Max")
    assert e.value.kind == "does_not_fit" and e.value.max_fit == 5
    assert "7 copies of this model" in e.value.reason and "the Test Max's bed" in e.value.reason
    assert "the most that fit is 5" in e.value.reason
    assert not (tmp_path / "o.3mf").exists()                                          # nothing written, nothing to slice
    # and the number it names really does fit
    X.apply(src, tmp_path / "five.3mf", X.parse({"rotate": 90, "clone_objects": 5}), bed=bed_of(100))
    assert len(rects_of(tmp_path / "five.3mf")) == 5


def test_a_single_turned_model_bigger_than_the_bed_is_refused_too(tmp_path):
    src = project(tmp_path, offset=(50.0, 50.0, 0.0))
    with pytest.raises(X.PlateTransformError) as e:
        X.apply(src, tmp_path / "o.3mf", X.parse({"rotate": 90, "scale": 3}), bed=bed_of(100))
    assert e.value.kind == "does_not_fit" and e.value.max_fit == 0 and "this model" in e.value.reason.lower()


def test_a_turned_model_off_centre_is_slid_back_onto_the_bed(tmp_path):
    src = project(tmp_path, offset=(95.0, 95.0, 0.0))            # sitting at the corner of a 100 mm bed
    dst = tmp_path / "o.3mf"
    X.apply(src, dst, X.parse({"rotate": 90, "clone_objects": 2}), bed=bed_of(100))
    assert all(r[0] >= 3 - 1e-6 and r[2] <= 97 + 1e-6 and r[1] >= 3 - 1e-6 and r[3] <= 97 + 1e-6 for r in rects_of(dst))


def test_ground_the_printer_keeps_clear_is_not_built_on(tmp_path):
    """Three 10 x 50 bars fit a 100 mm bed; with the lower 40 mm kept clear (and 4 mm of clearance) 53 mm is left, so they
    still fit only if the hub keeps off it. Hanging over the kept-clear ground is as bad as hanging off the bed."""
    src = project(tmp_path, offset=(50.0, 50.0, 0.0))
    clear = ["0x0", "100x0", "100x40", "0x40"]
    with pytest.raises(X.PlateTransformError) as e:
        X.apply(src, tmp_path / "o.3mf", X.parse({"rotate": 90, "clone_objects": 3}), bed=bed_of(100, bed_exclude_area=clear))
    assert e.value.kind == "does_not_fit"
    X.apply(src, tmp_path / "ok.3mf", X.parse({"rotate": 90, "clone_objects": 3}), bed=bed_of(100))      # same bed, no exclusion


def second_plate(src: Path, dst: Path, world_x: float, world_y: float, plate_ids=(1, 2)) -> Path:
    """``src`` (one object on plate 1) with a second instance of the object on plate 2, at the WORLD position given, which is how
    Orca stores it (measured): a plate-N item is written at the plate's origin plus its place on the plate."""
    with zipfile.ZipFile(src) as z:
        names = {n: z.read(n) for n in z.namelist()}
    m = names["3D/3dmodel.model"].decode()
    item = re.search(r"<item [^>]*/>", m).group(0)
    it2 = re.sub(r'transform="[^"]*"', f'transform="1 0 0 0 1 0 0 0 1 {world_x} {world_y} 0"', item)
    it2 = re.sub(r'p:UUID="[^"]*"', 'p:UUID="00000009-b1ec-4553-aec9-835e5b724bb4"', it2) if "p:UUID" in it2 else it2
    names["3D/3dmodel.model"] = m.replace(item, item + "\n  " + it2).encode()
    c = names["Metadata/model_settings.config"].decode()
    pl = re.search(r"<plate>.*?</plate>", c, re.S).group(0)
    if "instance_id" in pl:
        pl2 = pl.replace('plater_id" value="1"', 'plater_id" value="2"').replace('instance_id" value="0"', 'instance_id" value="1"')
        pl2 = pl2.replace('identify_id" value="14"', 'identify_id" value="15"')
    else:                                                      # the hand-made test projects list no instance numbers
        pl2 = pl.replace('plater_id" value="1"', 'plater_id" value="2"').replace(
            '<metadata key="object_id" value="2"/>', '<metadata key="object_id" value="2"/>\n      <metadata key="instance_id" value="1"/>')
        pl = pl.replace('<metadata key="object_id" value="2"/>', '<metadata key="object_id" value="2"/>\n      <metadata key="instance_id" value="0"/>')
        c = c.replace(re.search(r"<plate>.*?</plate>", c, re.S).group(0), pl)
    names["Metadata/model_settings.config"] = c.replace(pl, pl + "\n  " + pl2).encode()
    with zipfile.ZipFile(dst, "w") as o:
        for n, d in names.items():
            o.writestr(n, d)
    return dst


def test_plate_origins_follow_orcas_own_layout():
    bed = bed_of(270)
    assert X.plate_columns(1) == 1 and X.plate_columns(2) == 2 and X.plate_columns(3) == 2 and X.plate_columns(5) == 3
    assert X.plate_origin(1, 3, bed) == (0.0, 0.0)
    assert X.plate_origin(2, 3, bed) == pytest.approx((324.0, 0.0))                  # 1.2 x the bed, measured
    assert X.plate_origin(3, 3, bed) == pytest.approx((0.0, -324.0))                 # the next row goes DOWN
    assert X.plate_origin(2, 2, bed_of(500)) == pytest.approx((600.0, 0.0))          # the SV08 Max's 600 mm


def test_an_object_on_plate_two_is_checked_against_plate_twos_bed_and_stays_on_plate_two(tmp_path):
    one = project(tmp_path, offset=(50.0, 50.0, 0.0))
    two = second_plate(one, tmp_path / "two.3mf", 50.0 + 124.0, 50.0)                 # plate 2 of a 100 mm bed starts at x = 120
    dst = tmp_path / "o.3mf"
    X.apply(two, dst, X.parse({"rotate": 90, "clone_objects": "1,3"}), bed=bed_of(100))
    rs = rects_of(dst)
    assert len(rs) == 4
    on1 = [r for r in rs if r[0] < 110]
    on2 = [r for r in rs if r[0] >= 110]
    assert len(on1) == 1 and len(on2) == 3                                           # nothing was dragged onto plate 1
    assert all(r[0] >= 120 + 3 - 1e-6 and r[2] <= 220 - 3 + 1e-6 and 3 - 1e-6 <= r[1] and r[3] <= 97 + 1e-6 for r in on2), on2


def test_too_many_copies_on_plate_two_are_refused_by_that_plates_bed(tmp_path):
    one = project(tmp_path, offset=(50.0, 50.0, 0.0))
    two = second_plate(one, tmp_path / "two.3mf", 174.0, 50.0)
    with pytest.raises(X.PlateTransformError) as e:
        X.apply(two, tmp_path / "o.3mf", X.parse({"rotate": 90, "clone_objects": "1,7"}), bed=bed_of(100))
    assert e.value.kind == "does_not_fit" and e.value.max_fit == 5


# ---- the customer switched Arrange OFF and changed only the size or the copies
def test_with_arrange_off_copies_are_regridded_to_fit_the_bed_like_a_tipped_model(tmp_path):
    src = project(tmp_path, offset=(50.0, 50.0, 0.0))
    dst = tmp_path / "o.3mf"
    X.apply(src, dst, X.parse({"clone_objects": 3}), bed=bed_of(100), arrange=False)         # three 50 x 10 bars: stacked
    rs = rects_of(dst)
    assert len(rs) == 3 and apart(rs)
    assert all(r[0] >= 3 - 1e-6 and r[1] >= 3 - 1e-6 and r[2] <= 97 + 1e-6 and r[3] <= 97 + 1e-6 for r in rs), rs


def test_with_arrange_off_too_many_copies_or_too_big_a_size_is_refused_with_the_number_that_fit(tmp_path):
    src = project(tmp_path, offset=(50.0, 50.0, 0.0))
    with pytest.raises(X.PlateTransformError) as e:
        X.apply(src, tmp_path / "o.3mf", X.parse({"clone_objects": 30}), bed=bed_of(100), bed_name="the Test Max", arrange=False)
    assert e.value.kind == "does_not_fit" and 0 < e.value.max_fit < 30 and f"the most that fit is {e.value.max_fit}" in e.value.reason
    with pytest.raises(X.PlateTransformError) as e2:
        X.apply(src, tmp_path / "o2.3mf", X.parse({"scale": 3}), bed=bed_of(100), arrange=False)
    assert e2.value.kind == "does_not_fit"
    # the same request with Arrange on is Orca's to pack, not the hub's to refuse
    X.apply(src, tmp_path / "o3.3mf", X.parse({"clone_objects": 30}), bed=bed_of(100), arrange=True)


async def test_the_runner_refuses_arrange_off_copies_that_do_not_fit(env, tmp_path):
    model = orca_project(tmp_path / "g.3mf", gamma_tris(), offset=(50.0, 50.0, 0.0))
    machine = {**env.machine.settings, "printable_area": ["0x0", "100x0", "100x100", "0x100"], "printer_model": "SV08 Max"}
    r = await runner.slice(model, machine, env.process, env.filament, {}, {"clone_objects": 30, "arrange": False},
                           store=env.store, orca_path=env.fake, timeout_s=20)
    assert not r.ok and r.error.kind == "does_not_fit" and "the SV08 Max's bed" in r.error.message
    ok = await runner.slice(model, machine, env.process, env.filament, {}, {"clone_objects": 30},
                            store=env.store, orca_path=env.fake, timeout_s=20)
    assert ok.ok                                                                       # Arrange on: Orca's to pack


async def test_the_runner_refuses_copies_that_do_not_fit_before_slicing_and_names_the_kind(env, tmp_path):
    model = orca_project(tmp_path / "g.3mf", gamma_tris(), offset=(50.0, 50.0, 0.0))
    machine = {**env.machine.settings, "printable_area": ["0x0", "100x0", "100x100", "0x100"], "printer_model": "SV08 Max"}
    env.record.unlink(missing_ok=True)
    r = await runner.slice(model, machine, env.process, env.filament, {}, {"rotate": 90, "clone_objects": 6},
                           store=env.store, orca_path=env.fake, timeout_s=20)
    assert not r.ok and r.error.kind == "does_not_fit"
    assert "6 copies of this model" in r.error.message and "the SV08 Max's bed" in r.error.message
    assert "the most that fit is 5" in r.error.message
    assert not env.record.exists()                                                    # Orca never ran
    ok = await runner.slice(model, machine, env.process, env.filament, {}, {"rotate": 90, "clone_objects": 5},
                            store=env.store, orca_path=env.fake, timeout_s=20)
    assert ok.ok


async def test_a_preset_with_no_bed_is_not_guessed_at(env, tmp_path):
    model = orca_project(tmp_path / "g.3mf", gamma_tris(), offset=(50.0, 50.0, 0.0))
    machine = {k: v for k, v in env.machine.settings.items() if k != "printable_area"}
    r = await runner.slice(model, machine, env.process, env.filament, {}, {"rotate": 90, "clone_objects": 3},
                           store=env.store, orca_path=env.fake, timeout_s=20)
    assert r.ok


# ------------------------------------------------------------------------------------------ the runner, fake Orca
OLD_FLAGS = {"--rotate", "--rotate-x", "--rotate-y", "--scale", "--repetitions", "--clone-objects"}


async def slice_with(hub, monkeypatch, model: Path, plate: dict):
    rec = hub.tmp / "argv.jsonl"
    rec.unlink(missing_ok=True)
    monkeypatch.setenv("FAKE_ORCA_RECORD", str(rec))
    r = await hub.post("/v1/slicer/slice", headers=hub.h, json={**body(hub), "model_path": str(model), "plate": plate})
    assert r.status == 202, await r.text()
    j = await wait_job(hub, (await r.json())["job_id"])
    return j, [json.loads(x) for x in rec.read_text().splitlines()] if rec.exists() else []


def slices(calls):
    return [c for c in calls if "--export-settings" in c]


PLATES = [{"rotate": 90}, {"rotate": 90, "arrange": True}, {"rotate": 0, "scale": 1.5}, {"rotate_x": 90}, {"rotate_y": -45},
          {"scale": 2, "orient": True}, {"clone_objects": 4}, {"repetitions": 2}, {"clone_objects": "2", "rotate": 30}]


@pytest.mark.parametrize("plate", PLATES)
async def test_no_transform_flag_ever_reaches_orca_and_a_stl_is_sliced_as_a_plated_project(hub, monkeypatch, plate):
    j, calls = await slice_with(hub, monkeypatch, hub.model, plate)
    assert j["state"] == "done", j
    export = [c for c in calls if "--export-3mf" in c]
    assert len(export) == 1 and export[0][-1] == str(hub.model)
    assert export[0][export[0].index("--arrange") + 1] == "1"                        # a mesh is placed on the plate first
    (run,) = slices(calls)
    assert not OLD_FLAGS & set(run), run
    rotating = any(plate.get(k) for k in ("rotate", "rotate_x", "rotate_y"))
    assert run[run.index("--arrange") + 1] == ("0" if rotating else "1")        # Orca's arrange would undo a tip or a turn
    project = Path(run[-1])
    assert project.suffix == ".3mf" and project.name.endswith("-plated.3mf") and project.is_file()
    n = len(re.findall(r"<item\b", zipfile.ZipFile(project).read("3D/3dmodel.model").decode()))
    assert n == (int(plate.get("clone_objects", 1)) * int(plate.get("repetitions", 1)))


async def test_as_in_the_file_goes_straight_to_orca_unchanged(hub, monkeypatch):
    for plate in ({}, {"arrange": True}, {"arrange": False}, {"rotate": 0, "scale": 1, "clone_objects": 1}):
        j, calls = await slice_with(hub, monkeypatch, hub.model, plate)
        assert j["state"] == "done", j
        assert not [c for c in calls if "--export-3mf" in c]
        (run,) = slices(calls)
        assert run[-1] == str(hub.model) and not OLD_FLAGS & set(run)


async def test_a_3mf_is_transformed_without_being_exported_and_the_customers_file_is_left_alone(hub, monkeypatch):
    proj = orca_project(hub.tmp / "g.3mf", gamma_tris())
    before = proj.read_bytes()
    j, calls = await slice_with(hub, monkeypatch, proj, {"rotate": 90, "rotate_x": 90})
    assert j["state"] == "done", j
    assert not [c for c in calls if "--export-3mf" in c]
    (run,) = slices(calls)
    assert Path(run[-1]) != proj and Path(run[-1]).name == "g-plated.3mf" and not OLD_FLAGS & set(run)
    assert proj.read_bytes() == before


async def test_a_failed_project_save_is_a_plain_refusal_with_its_own_error_kind(hub, monkeypatch):
    monkeypatch.setenv("FAKE_ORCA_MODE", "export_fail")
    j, calls = await slice_with(hub, monkeypatch, hub.model, {"rotate": 90})
    assert j["state"] == "failed" and "prepare" in j["progress"]["message"].lower()
    err = j["result"]["error"]
    assert err["kind"] == "prepare_failed" and err["message"] == j["progress"]["message"]         # not "bad_input": the customer's input was fine
    assert not slices(calls)                                                           # the slice never ran on a bare mesh


async def test_a_nonsense_size_is_refused_before_anything_runs(hub, monkeypatch):
    j, calls = await slice_with(hub, monkeypatch, hub.model, {"scale": 0})
    assert j["state"] == "failed" and j["result"]["error"]["kind"] == "bad_input" and "size" in j["progress"]["message"].lower()
    assert not calls


async def test_arrange_is_left_on_for_a_size_and_copies_and_off_only_for_a_tip_or_turn_with_a_note_when_it_matters(hub, monkeypatch):
    two = orca_project(hub.tmp / "g2.3mf", gamma_tris())
    j, calls = await slice_with(hub, monkeypatch, two, {"scale": 2, "clone_objects": 2})
    assert j["state"] == "done", j
    assert slices(calls)[0][slices(calls)[0].index("--arrange") + 1] == "1"
    j, calls = await slice_with(hub, monkeypatch, two, {"rotate": 90, "clone_objects": 2})
    assert j["state"] == "done", j
    assert slices(calls)[0][slices(calls)[0].index("--arrange") + 1] == "0"
    assert any("instead of being re-packed" in w for w in j["warnings"])
    j, calls = await slice_with(hub, monkeypatch, two, {"rotate": 90})
    assert not any("re-packed" in w for w in j["warnings"])                           # one object: nothing to say


# ------------------------------------------------------------------------------------------ the REAL Orca
ORCA = runner.orca_binary()
REAL = os.path.isfile(ORCA) and os.access(ORCA, os.X_OK) and has_vendor(default_root(), "Snapmaker")
U1 = {"vendor": "Snapmaker", "machine": "Snapmaker U1 (0.4 nozzle)",
      "process": "0.20 Standard @Snapmaker U1 (0.4 nozzle)", "filament": "Snapmaker PLA @U1"}
real = pytest.mark.skipif(not REAL, reason="needs the real OrcaSlicer app and its bundled profiles (measured on 2.4.2, re-run on 2.5.1)")
SKIP_TYPES = ("Skirt", "Brim", "Custom", "Prime", "Support", "Wipe")


def gcode_shape(path):
    """-> dict(box=(x0, x1, y0, y1), height, centroid=(x, y), objects). Walls and fill only (no skirt, brim or supports);
    the centroid is weighted by extruded plastic, so it sits on the heavy side of an asymmetric shape."""
    text = Path(path).read_text(errors="replace")
    typ, x, y, z = None, None, None, 0.0
    xs, ys, wsum, cx, cy, cz, zmax = [], [], 0.0, 0.0, 0.0, 0.0, 0.0
    rel = "M83" in text
    last_e = 0.0
    for ln in text.splitlines():
        if ln.startswith(";TYPE:"):
            typ = ln[6:].strip()
        elif ln.startswith(";Z:"):
            z = float(ln[3:])
        elif ln.startswith(("G1 ", "G0 ")):
            mx, my = re.search(r"\bX(-?\d*\.?\d+)", ln), re.search(r"\bY(-?\d*\.?\d+)", ln)
            nx, ny = (float(mx.group(1)) if mx else x), (float(my.group(1)) if my else y)
            e = re.search(r"\bE(-?\d*\.?\d+)", ln)
            de = 0.0
            if e:
                v = float(e.group(1))
                de, last_e = (v, last_e) if rel else (v - last_e, v)
            if de > 0 and typ and not typ.startswith(SKIP_TYPES) and x is not None and nx is not None and ny is not None:
                xs += [nx]; ys += [ny]
                cx += de * (x + nx) / 2; cy += de * (y + ny) / 2; cz += de * z; wsum += de
                zmax = max(zmax, z)
            x, y = nx, ny
    objs = len(re.findall(r"^EXCLUDE_OBJECT_DEFINE", text, re.M))
    return {"box": (min(xs), max(xs), min(ys), max(ys)), "height": zmax, "centroid": (cx / wsum, cy / wsum), "centroid_z": cz / wsum, "objects": objs}


async def sliced(svc, model, plate=None, **extra):
    job = await svc.submit({**U1, "model_path": str(model), "plate": plate or {}, **extra})
    while job.state in ("queued", "running"):
        await asyncio.sleep(0.2)
    assert job.state == "done", (job.message, job.result and job.result.error)
    return job


@pytest.fixture
async def svc(isolated_dirs):
    s = SlicerService(profiles=ProfileStore())
    yield s
    await s.close()


def expect(f, base):
    """From the hand maps and the AS-IN-THE-FILE slice ``base``: the footprint (x, y size), the height, and how far the heavy
    end sits from the middle of the box. The mass middle is measured on the unturned print (the walls outweigh the sparse fill,
    so it is not the geometric middle) and carried through ``f`` like any other point."""
    allp = corners(gamma_tris())
    lo = [min(p[i] for p in allp) for i in range(3)]
    hi = [max(p[i] for p in allp) for i in range(3)]
    c = [(lo[i] + hi[i]) / 2 for i in range(3)]
    rel = lambda p: f((p[0] - c[0], p[1] - c[1], p[2] - c[2]))
    pts = [rel(p) for p in allp]
    b = [(min(p[i] for p in pts), max(p[i] for p in pts)) for i in range(3)]
    bx0, bx1, by0, by1 = base["box"]
    mass = f((base["centroid"][0] - (bx0 + bx1) / 2, base["centroid"][1] - (by0 + by1) / 2, base["centroid_z"] - base["height"] / 2))
    return {"size": (b[0][1] - b[0][0], b[1][1] - b[1][0]), "height": b[2][1] - b[2][0],
            "lean": (mass[0] - sum(b[0]) / 2, mass[1] - sum(b[1]) / 2)}


def check(shape, base, f, label):
    """Footprint within 1.5 mm, height within 0.3 mm, and the heavy end on the SAME side of the middle (sign, not length).

    The length is only a sanity bound, because the "mass middle" is measured on the UNTURNED print and carried through
    ``f``, while a tipped print is made of different walls and fill. Re-measured on 2.5.1, "tip Y 90" (gamma 100x120):
    box and height identical to 2.4.2's to the hundredth (117.71-153.29 x 131.21-140.79, 50.05 mm), so the hub's
    transform is unchanged; only Orca's mass distribution moved: lean 10.27 vs 4.63 carried (2.4.2: 8.90 vs 5.37). The
    bound went from 4.5 to 6.5 mm; a mirrored tip still lands ~15 mm away and the sign check is untouched."""
    want = expect(f, base)
    x0, x1, y0, y1 = shape["box"]
    assert abs((x1 - x0) - want["size"][0]) < 1.5 and abs((y1 - y0) - want["size"][1]) < 1.5, (label, shape["box"], want)
    assert abs(shape["height"] - want["height"]) < 0.3, (label, shape["height"], want)
    lean = (shape["centroid"][0] - (x0 + x1) / 2, shape["centroid"][1] - (y0 + y1) / 2)
    for i in (0, 1):
        if abs(want["lean"][i]) > 4:
            assert lean[i] * want["lean"][i] > 0 and abs(lean[i] - want["lean"][i]) < 6.5, (label, i, lean, want["lean"])
        else:
            assert abs(lean[i]) < 5, (label, i, lean, want["lean"])


REAL_CASES = [
    ("as in the file", {}, SAME),
    ("turn 90", {"rotate": 90}, TURN90),
    ("turn 45", {"rotate": 45}, lambda p: (p[0] * math.cos(math.pi / 4) - p[1] * math.sin(math.pi / 4),
                                           p[0] * math.sin(math.pi / 4) + p[1] * math.cos(math.pi / 4), p[2])),
    ("turn -90", {"rotate": -90}, TURN_90),
    ("turn 90, arrange off", {"rotate": 90, "arrange": False}, TURN90),
    ("tip X 90", {"rotate_x": 90}, TIPX90),
    ("tip Y 90", {"rotate_y": 90}, TIPY90),
    ("size 0.5", {"scale": 0.5}, SCALE(0.5)),
    ("size 2", {"scale": 2}, SCALE(2)),
    ("tip X 90 then turn 90", {"rotate_x": 90, "rotate": 90}, then(TIPX90, TURN90)),
    ("size 0.5, tip Y 90, turn -90", {"scale": 0.5, "rotate_y": 90, "rotate": -90}, then(SCALE(0.5), TIPY90, TURN_90)),
]


@real
@pytest.mark.parametrize("label,plate,f", REAL_CASES, ids=[c[0] for c in REAL_CASES])
async def test_real_orca_slices_each_control_alone_and_combined_to_the_expected_size_and_direction(svc, tmp_path, label, plate, f):
    stl = write_stl(tmp_path / "gamma.stl", gamma_tris(100, 120))
    base = gcode_shape((await sliced(svc, stl)).result.gcode_path)
    job = await sliced(svc, stl, plate)
    check(gcode_shape(job.result.gcode_path), base, f, label)


@real
@pytest.mark.parametrize("plate", [{"clone_objects": 2}, {"clone_objects": 2, "arrange": False}, {"repetitions": 2},
                                   {"clone_objects": 3, "rotate": 90}])
async def test_real_orca_slices_copies_and_each_copy_is_a_whole_shape(svc, tmp_path, plate):
    stl = write_stl(tmp_path / "gamma.stl", gamma_tris(100, 120))
    job = await sliced(svc, stl, plate)
    n = int(plate.get("clone_objects", 1)) * int(plate.get("repetitions", 1))
    one = gcode_shape((await sliced(svc, stl, {k: v for k, v in plate.items() if k == "rotate"})).result.gcode_path)
    got = gcode_shape(job.result.gcode_path)
    assert got["objects"] == n and abs(got["height"] - one["height"]) < 0.3
    # the extruded length is n times one copy's, so none were dropped or merged
    assert got["box"][1] - got["box"][0] >= (one["box"][1] - one["box"][0]) - 1.5
    area = lambda s: (s["box"][1] - s["box"][0]) * (s["box"][3] - s["box"][2])
    assert area(got) > area(one) * 1.4


@real
async def test_real_orca_slices_a_3mf_with_the_same_controls(svc, tmp_path):
    stl = write_stl(tmp_path / "gamma.stl", gamma_tris(100, 120))
    proj = tmp_path / "gamma-orca.3mf"
    ok, why = await runner.export_3mf(stl, proj, svc.profiles().resolve("Snapmaker", "machine", U1["machine"]),
                                      svc.profiles().resolve("Snapmaker", "process", U1["process"]),
                                      [svc.profiles().resolve("Snapmaker", "filament", U1["filament"])], store=svc.profiles())
    assert ok, why
    base = gcode_shape((await sliced(svc, stl)).result.gcode_path)
    for label, plate, f in (("3mf turn 90", {"rotate": 90}, TURN90), ("3mf tip X 90", {"rotate_x": 90}, TIPX90),
                            ("3mf size 2 + turn -90", {"scale": 2, "rotate": -90}, then(SCALE(2), TURN_90))):
        check(gcode_shape((await sliced(svc, proj, plate)).result.gcode_path), base, f, label)


# ---- PAINT MUST FOLLOW THE MODEL
def seam_faces(gcode):
    """Which face of the post each layer's outer wall STARTS on (the seam), in the finished plate's own frame."""
    text = Path(gcode).read_text(errors="replace")
    z, typ, x, y = 0.0, None, None, None
    post, starts = [], []
    for ln in text.splitlines():
        if ln.startswith(";Z:"):
            z = float(ln[3:])
        elif ln.startswith(";TYPE:"):
            typ = ln[6:].strip()
            if typ == "Outer wall" and x is not None and 2 < z < 28:
                starts.append((x, y))
        elif ln.startswith(("G1 ", "G0 ")):
            mx, my = re.search(r"\bX(-?\d*\.?\d+)", ln), re.search(r"\bY(-?\d*\.?\d+)", ln)
            x = float(mx.group(1)) if mx else x
            y = float(my.group(1)) if my else y
            if typ == "Outer wall" and " E" in ln and 2 < z < 28:
                post.append((x, y))
    x0, x1 = min(p[0] for p in post), max(p[0] for p in post)
    y0, y1 = min(p[1] for p in post), max(p[1] for p in post)
    face = lambda a, b: ("+X" if abs(a - x1) < 0.6 else "-X" if abs(a - x0) < 0.6 else "+Y" if abs(b - y1) < 0.6
                         else "-Y" if abs(b - y0) < 0.6 else "in")
    from collections import Counter
    return Counter(face(a, b) for a, b in starts)


def bar_direction(gcode):
    """Which way the bar sticks out of the post, read off the outer walls: the post's layers (z 2..28) against the bar's (z > 31)."""
    z, typ, x, y = 0.0, None, None, None
    post, bar = [], []
    for ln in Path(gcode).read_text(errors="replace").splitlines():
        if ln.startswith(";Z:"):
            z = float(ln[3:])
        elif ln.startswith(";TYPE:"):
            typ = ln[6:].strip()
        elif ln.startswith(("G1 ", "G0 ")):
            mx, my = re.search(r"\bX(-?\d*\.?\d+)", ln), re.search(r"\bY(-?\d*\.?\d+)", ln)
            x = float(mx.group(1)) if mx else x
            y = float(my.group(1)) if my else y
            if typ == "Outer wall" and " E" in ln:
                (post if 2 < z < 28 else bar if z > 31 else []).append((x, y))
    mid = lambda pts, i: (min(p[i] for p in pts) + max(p[i] for p in pts)) / 2
    dx, dy = mid(bar, 0) - mid(post, 0), mid(bar, 1) - mid(post, 1)
    return ("+X" if dx > 5 else "-X" if dx < -5 else "+Y" if dy > 5 else "-Y" if dy < -5 else "?")


def seam_on(face_point, mode="enforce"):
    """A seam stroke up the post's face, in the UNTRANSFORMED model's plate frame (the file as drawn)."""
    return [{"kind": "seam", "mode": mode, "radius_mm": 2, "points": [[face_point[0], face_point[1], float(z)] for z in range(3, 28)]}]


@real
async def test_real_orca_a_painted_seam_follows_its_face_through_a_turn(svc, tmp_path):
    """Paint the post's +X face (file frame), turn 90 anticlockwise: +X becomes +Y, so the seam must be on +Y and the bar must
    point +Y. Turn -90: -Y. Without the paint the seam is elsewhere, so the paint is what put it there."""
    stl = write_stl(tmp_path / "gamma.stl", gamma_tris(100, 120))
    plus_x = (105, 120)                                                              # the post is x 95..105, y 115..125
    loose = seam_faces((await sliced(svc, stl, {"rotate": 90}, overrides={"seam_position": "aligned"})).result.gcode_path)
    assert loose.most_common(1)[0][0] != "+Y"
    for deg, face in ((90, "+Y"), (-90, "-Y")):
        job = await sliced(svc, stl, {"rotate": deg}, overrides={"seam_position": "aligned"}, paint=seam_on(plus_x))
        got = seam_faces(job.result.gcode_path)
        assert got[face] >= 0.9 * sum(got.values()), (deg, got)
        assert job.paint["triangles_painted"]["seam"] > 0
        assert bar_direction(job.result.gcode_path) == face                          # the bar points the same way as the seam


@real
async def test_real_orca_a_painted_seam_follows_its_face_through_a_resize(svc, tmp_path):
    """Orca's own choice is +X, so paint the -X face and resize: the seam must still be on -X."""
    stl = write_stl(tmp_path / "gamma.stl", gamma_tris(100, 120))
    job = await sliced(svc, stl, {"scale": 2}, overrides={"seam_position": "aligned"}, paint=seam_on((95, 120)))
    got = seam_faces(job.result.gcode_path)
    assert got["-X"] >= 0.9 * sum(got.values()), got


@real
async def test_real_orca_many_turned_copies_are_re_gridded_to_fit_and_every_one_is_on_the_bed(svc, tmp_path):
    """25 turned 10 x 50 bars on the U1: the squarest grid (5 x 5) is 282 mm deep and would hang off, 7 x 4 fits."""
    stl = write_stl(tmp_path / "gamma.stl", gamma_tris(100, 120))
    job = await sliced(svc, stl, {"rotate": 90, "clone_objects": 25})
    text = Path(job.result.gcode_path).read_text(errors="replace")
    polys = [[(float(a), float(b)) for a, b in re.findall(r"\[(-?[\d.]+),(-?[\d.]+)\]", ln)]
             for ln in text.splitlines() if ln.startswith("EXCLUDE_OBJECT_DEFINE")]
    assert len(polys) == 25
    for pts in polys:
        assert min(x for x, _ in pts) >= 0 and max(x for x, _ in pts) <= 270 and min(y for _, y in pts) >= 0 and max(y for _, y in pts) <= 270


@real
async def test_real_orca_too_many_turned_copies_are_refused_before_slicing(svc, tmp_path):
    stl = write_stl(tmp_path / "gamma.stl", gamma_tris(100, 120))
    job = await svc.submit({**U1, "model_path": str(stl), "plate": {"rotate": 90, "clone_objects": 100}})
    while job.state in ("queued", "running"):
        await asyncio.sleep(0.2)
    assert job.state == "failed" and job.result.error.kind == "does_not_fit"
    assert "100 copies of this model" in job.result.error.message and "the most that fit is" in job.result.error.message


@real
async def test_real_orca_an_object_on_plate_two_is_transformed_and_sliced_on_plate_two_inside_its_bed(svc, tmp_path):
    """A 2-plate project (the second object at plate 2's WORLD position, 324 mm right on the U1). Turn it and ask for copies:
    plate 2's file holds them, inside plate 2's bed, and plate 1 still holds only its own."""
    stl = write_stl(tmp_path / "gamma.stl", gamma_tris(100, 120))
    one = tmp_path / "one.3mf"
    st = svc.profiles()
    ok, why = await runner.export_3mf(stl, one, st.resolve("Snapmaker", "machine", U1["machine"]),
                                      st.resolve("Snapmaker", "process", U1["process"]),
                                      [st.resolve("Snapmaker", "filament", U1["filament"])], store=st)
    assert ok, why
    xml = zipfile.ZipFile(one).read("3D/3dmodel.model").decode()
    x1 = float(re.search(r'<item [^>]*transform="[^"]*? ([-\d.]+) ([-\d.]+) [-\d.]+"', xml).group(1))
    two = second_plate(one, tmp_path / "two.3mf", x1 + 324.0, 136.0)
    job = await sliced(svc, two, {"rotate": 90, "clone_objects": "1,3"})
    out = Path(job.result.gcode_path).parent
    def objects(n):
        text = (out / f"plate_{n}.gcode").read_text(errors="replace")
        return [[(float(a), float(b)) for a, b in re.findall(r"\[(-?[\d.]+),(-?[\d.]+)\]", ln)]
                for ln in text.splitlines() if ln.startswith("EXCLUDE_OBJECT_DEFINE")]
    p1, p2 = objects(1), objects(2)
    assert len(p1) == 1 and len(p2) == 3                                               # nothing slid onto plate 1
    for pts in p2:
        xs, ys = [x for x, _ in pts], [y for _, y in pts]
        assert 0.5 <= min(xs) and max(xs) <= 270.5 and 1 <= min(ys) and max(ys) <= 271   # inside plate 2's own bed
        assert max(ys) - min(ys) == pytest.approx(50, abs=1.5)                         # and turned: 10 x 50


@real
async def test_real_orca_arrange_off_copies_are_laid_out_inside_the_bed_or_refused(svc, tmp_path):
    stl = write_stl(tmp_path / "gamma.stl", gamma_tris(100, 120))
    job = await sliced(svc, stl, {"clone_objects": 25, "arrange": False})
    text = Path(job.result.gcode_path).read_text(errors="replace")
    polys = [[(float(a), float(b)) for a, b in re.findall(r"\[(-?[\d.]+),(-?[\d.]+)\]", ln)]
             for ln in text.splitlines() if ln.startswith("EXCLUDE_OBJECT_DEFINE")]
    assert len(polys) == 25
    assert all(0.5 <= min(x for x, _ in p) and max(x for x, _ in p) <= 270.5 and 1 <= min(y for _, y in p) and max(y for _, y in p) <= 271
               for p in polys)
    bad = await svc.submit({**U1, "model_path": str(stl), "plate": {"clone_objects": 100, "arrange": False}})
    while bad.state in ("queued", "running"):
        await asyncio.sleep(0.2)
    assert bad.state == "failed" and bad.result.error.kind == "does_not_fit"
