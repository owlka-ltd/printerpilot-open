"""Painting on the model: support and seam enforcers/blockers (slicer/paint.py, and `paint` on POST /v1/slicer/slice).

The format pinned here is the one the REAL OrcaSlicer 2.4.2 reads (see the module docstring). The last tests drive the
real binary, through the hub's own slice service, and skip where there is none: a blocker removes the support under it,
"support here" with support off supports only the painted place, and a seam enforcer/blocker moves the seam."""
import asyncio
import hashlib
import math
import os
import re
import struct
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

import pytest

from printerpilot_hub.cad import model_import, model_paint
from printerpilot_hub.slicer import paint as PT
from printerpilot_hub.slicer import runner
from printerpilot_hub.slicer import orca_choice
from printerpilot_hub.slicer.profiles import ProfileStore, default_root, has_vendor
from printerpilot_hub.slicer.service import SlicerService

from test_slicer_server import BODY, body, hub, wait_job  # noqa: F401  (hub is a fixture)


# ------------------------------------------------------------------------------------------ geometry for the tests
def write_stl(path: Path, tris) -> Path:
    with path.open("wb") as f:
        f.write(b"\0" * 80 + struct.pack("<I", len(tris)))
        for t in tris:
            f.write(struct.pack("<3f", 0, 0, 0))
            for p in t:
                f.write(struct.pack("<3f", *p))
            f.write(b"\0\0")
    return path


def tee_tris():
    """A T, 40 mm wide and 25 mm tall, 10 mm deep: a 10 mm pillar under a 5 mm slab, so each side has a 15 mm overhang
    at z = 20 (x -20..-5 on the left, 5..20 on the right)."""
    P = [(-20, 20), (-5, 20), (-5, 0), (5, 0), (5, 20), (20, 20), (20, 25), (-20, 25)]
    caps = [(1, 2, 3), (1, 3, 4), (0, 1, 7), (1, 4, 7), (4, 6, 7), (4, 5, 6)]

    def ar(t):
        (ax, az), (bx, bz), (cx, cz) = [P[i] for i in t]
        return (bx - ax) * (cz - az) - (bz - az) * (cx - ax)
    caps = [t if ar(t) > 0 else (t[0], t[2], t[1]) for t in caps]

    def v(i, y):
        return (P[i][0], y, P[i][1])
    tris = []
    for a, b, c in caps:
        tris += [(v(a, 0), v(b, 0), v(c, 0)), (v(a, 10), v(c, 10), v(b, 10))]
    for i in range(len(P)):
        j = (i + 1) % len(P)
        tris += [(v(i, 0), v(i, 10), v(j, 10)), (v(i, 0), v(j, 10), v(j, 0))]

    def vol(t):
        a, b, c = t
        return a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0]) + a[2] * (b[0] * c[1] - b[1] * c[0])
    return tris if sum(map(vol, tris)) > 0 else [(a, c, b) for a, b, c in tris]


def cylinder_tris(r=10.0, h=10.0, n=64):
    ring = [(r * math.cos(2 * math.pi * i / n), r * math.sin(2 * math.pi * i / n)) for i in range(n)]
    tris = []
    for i in range(n):
        (x0, y0), (x1, y1) = ring[i], ring[(i + 1) % n]
        tris += [((0, 0, 0), (x1, y1, 0), (x0, y0, 0)), ((0, 0, h), (x0, y0, h), (x1, y1, h)),
                 ((x0, y0, 0), (x1, y1, 0), (x1, y1, h)), ((x0, y0, 0), (x1, y1, h), (x0, y0, h))]
    return tris


def orca_project(path: Path, tris, *, offset=(100.0, 100.0, 0.0), extra=None) -> Path:
    """An Orca-shaped project (the layout the real 2.4.2 --export-3mf writes): the mesh in 3D/Objects, centred on its
    origin, a component moving it back to where the STL had it, and a build item moving it by ``offset``: so a point of
    the STL at p is at p + offset on the plate. ``extra(i)`` -> attributes."""
    verts, index, faces = [], {}, []
    lo = [min(p[k] for t in tris for p in t) for k in range(3)]
    hi = [max(p[k] for t in tris for p in t) for k in range(3)]
    mid = [(lo[k] + hi[k]) / 2 for k in range(3)]
    for t in tris:
        f = []
        for p in t:
            q = tuple(round(p[k] - mid[k], 6) for k in range(3))
            if q not in index:
                index[q] = len(verts)
                verts.append(q)
            f.append(index[q])
        faces.append(f)
    tri_xml = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"{(extra(i) or "") if extra else ""}/>\n'
                      for i, (a, b, c) in enumerate(faces))
    obj = ('<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" '
           'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"><resources><object id="1" type="model"><mesh>'
           '<vertices>' + "".join(f'<vertex x="{x}" y="{y}" z="{z}"/>' for x, y, z in verts) +
           '</vertices><triangles>\n' + tri_xml + '</triangles></mesh></object></resources><build/></model>')
    comp = f"1 0 0 0 1 0 0 0 1 {mid[0]} {mid[1]} {mid[2]}"
    root = ('<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" '
            'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
            'xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06">'
            '<metadata name="Application">BambuStudio-02.06.00.51</metadata><metadata name="OrcaSlicer">2.4.2</metadata>'
            '<resources><object id="2" type="model"><components>'
            f'<component p:path="/3D/Objects/m.model" objectid="1" transform="{comp}"/></components></object></resources>'
            f'<build><item objectid="2" transform="1 0 0 0 1 0 0 0 1 {offset[0]} {offset[1]} {offset[2]}" printable="1"/>'
            '</build></model>')
    settings = ('<?xml version="1.0" encoding="UTF-8"?>\n<config>\n  <object id="2">\n    <metadata key="name" value="m"/>\n'
                '    <part id="1" subtype="normal_part">\n      <metadata key="name" value="m"/>\n    </part>\n  </object>\n'
                '  <plate>\n    <metadata key="plater_id" value="1"/>\n    <model_instance>\n'
                '      <metadata key="object_id" value="2"/>\n    </model_instance>\n  </plate>\n</config>\n')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("_rels/.rels", "<Relationships/>")
        z.writestr("3D/3dmodel.model", root)
        z.writestr("3D/Objects/m.model", obj)
        z.writestr("Metadata/model_settings.config", settings)
    return path


def painted(path: Path, attr="paint_supports") -> list[str | None]:
    xml = zipfile.ZipFile(path).read("3D/Objects/m.model").decode()
    return [(re.search(rf'{attr}="([^"]*)"', t) or [None, None])[1] for t in re.findall(r"<triangle\b[^>]*/>", xml)]


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


TRI = ((0.0, 0.0, 0.0), (20.0, 0.0, 0.0), (0.0, 20.0, 0.0))


def dab(c, r, state=2, kind="supports", order=0):
    return PT.Dab(kind, state, c, r, order, 0)


def leaf_world(code):
    """[(centroid in TRI's frame, state, leaf size mm, area mm2)] for each leaf of ``code`` painted on TRI."""
    out = []
    for (p, q, s), st in model_paint.paint_leaves(code):
        pts = [tuple(sum(w[i] * TRI[i][k] for i in range(3)) / model_paint.SCALE for k in range(3)) for w in (p, q, s)]
        cen = tuple(sum(pt[k] for pt in pts) / 3 for k in range(3))
        size = max(math.dist(pts[0], pts[1]), math.dist(pts[1], pts[2]), math.dist(pts[2], pts[0]))
        u = [pts[1][k] - pts[0][k] for k in range(3)]
        v = [pts[2][k] - pts[0][k] for k in range(3)]
        area = abs(u[0] * v[1] - u[1] * v[0]) / 2                  # TRI lies in z = 0
        out.append((cen, st, size, area))
    return out


# ------------------------------------------------------------------------------------------ the encoding
def test_a_whole_triangle_is_written_as_orca_writes_it():
    # "4" is exactly what the user's own Macaroon_20up.3mf carries on 101 triangles; "8" is a blocker.
    assert PT.paint_triangle(None, TRI, [dab((5, 5, 0), 50, state=1)]) == "4"
    assert PT.paint_triangle(None, TRI, [dab((5, 5, 0), 50, state=2)]) == "8"
    assert PT.paint_triangle(None, TRI, [dab((500, 5, 0), 5)]) is None        # missed: no attribute at all
    assert PT.paint_triangle("4", TRI, [dab((5, 5, 0), 50, state=0)]) is None  # erase takes the painting off


def test_a_brush_over_part_of_a_triangle_splits_it_and_paints_only_the_inside():
    code = PT.paint_triangle(None, TRI, [dab((0, 0, 0), 8)])
    assert code and len(code) > 4
    assert model_import._decode_paint(code)                      # the importer reads it, so the tree parses completely
    leaves = leaf_world(code)
    assert {st for _, st, _, _ in leaves} == {0, 2}
    for cen, st, size, _ in leaves:
        d = math.dist(cen, (0, 0, 0))
        if st == 2:
            assert d <= 8 + size
        else:
            assert d >= 8 - size
    # the painted area is the quarter disc (pi * 64 / 4 = 50.3 mm2) to within the leaves along its edge
    area = sum(a for _, st, _, a in leaves if st == 2)
    assert 46 < area < 55 and sum(a for *_, a in leaves) == pytest.approx(200)
    # and the code round-trips through the same reader Orca's strings are read with
    assert PT.serialise(PT.parse(code)) == code


def test_the_last_stroke_wins_and_existing_painting_is_kept_where_the_brush_did_not_go():
    code = PT.paint_triangle("4", TRI, [dab((0, 0, 0), 8, state=2)])        # a blocker over part of an enforced triangle
    states = {st for _, st, _, _ in leaf_world(code)}
    assert states == {1, 2}
    code = PT.paint_triangle(None, TRI, [dab((0, 0, 0), 8, state=1, order=0), dab((0, 0, 0), 4, state=2, order=1)])
    by = defaultdict(list)
    for cen, st, _size, _a in leaf_world(code):
        by[st].append(math.dist(cen, (0, 0, 0)))
    assert max(by[2]) < 5.5 and min(by[1]) > 3 and max(by[1]) < 9


def test_painting_another_slicer_wrote_is_never_redrawn_wrongly():
    # a 2-way split with an enforced half and a plain half: a shape the hub does not redraw (see model_paint)
    two_way = "".join("%X" % n for n in reversed([1, 4, 0]))
    counts = PT._Counts()
    assert PT.paint_triangle(two_way, TRI, [dab((0, 0, 0), 8)], counts) == two_way and counts.kept_unreadable == 1
    counts = PT._Counts()
    assert PT.paint_triangle("ZZ", TRI, [dab((0, 0, 0), 8)], counts) == "ZZ" and counts.kept_unreadable == 1


# ------------------------------------------------------------------------------------------ checking a request
@pytest.mark.parametrize("raw,words", [
    ("x", "must be a list"),
    ([{"kind": "glitter", "mode": "enforce", "radius_mm": 2, "points": [[0, 0, 0]]}], "not something the hub can paint"),
    ([{"kind": "seam", "mode": "paint", "radius_mm": 2, "points": [[0, 0, 0]]}], "mode"),
    ([{"kind": "seam", "mode": "block", "radius_mm": 0, "points": [[0, 0, 0]]}], "brush size"),
    ([{"kind": "seam", "mode": "block", "radius_mm": True, "points": [[0, 0, 0]]}], "brush size"),
    ([{"kind": "seam", "mode": "block", "radius_mm": 2, "points": []}], "no points"),
    ([{"kind": "seam", "mode": "block", "radius_mm": 2, "points": [[0, 0]]}], "three numbers"),
    ([{"kind": "seam", "mode": "block", "radius_mm": 2, "points": [[0, 0, float("nan")]]}], "three numbers"),
    ([{"kind": "seam", "mode": "block", "radius_mm": 2, "points": [[0, 0, 0]] * (PT.MAX_STROKE_POINTS + 1)}],
     "more than"),
])
def test_a_bad_stroke_is_refused_in_a_sentence(raw, words):
    with pytest.raises(PT.PaintError) as e:
        PT.check_strokes(raw)
    assert e.value.status == 422 and words in e.value.reason


def test_a_stroke_may_be_one_centre():
    (s,) = PT.check_strokes([{"kind": "supports", "mode": "enforce", "radius_mm": 3, "centre": [1, 2, 3]}])
    assert s.points == [(1.0, 2.0, 3.0)] and s.to_dict() == {"kind": "supports", "mode": "enforce", "radius_mm": 3.0,
                                                             "points": 1}


def strokes(*modes, kind="supports"):
    return PT.check_strokes([{"kind": kind, "mode": m, "radius_mm": 2, "points": [[0, 0, 0]]} for m in modes])


def test_support_here_with_support_off_switches_on_the_manual_form_of_the_chosen_style():
    want, notes = PT.support_plan(strokes("enforce"), {"enable_support": "0", "support_type": "tree(auto)"})
    assert want == {"enable_support": "1", "support_type": "tree(manual)"} and "places you painted green only" in notes[0]
    want, _ = PT.support_plan(strokes("enforce", "block"), {"enable_support": ["0"]})
    assert want == {"enable_support": "1", "support_type": "normal(manual)"}


def test_painting_never_changes_support_that_is_already_on_and_says_what_the_paint_does():
    want, notes = PT.support_plan(strokes("enforce", "block"), {"enable_support": "1", "support_type": "normal(auto)"})
    assert want == {} and "green get support as well" in notes[0] and "red never do" in notes[0]
    want, notes = PT.support_plan(strokes("enforce"), {"enable_support": "1", "support_type": "tree(manual)"})
    assert want == {} and "only the places painted green" in notes[0]


def test_never_support_here_on_its_own_does_not_switch_support_on():
    want, notes = PT.support_plan(strokes("block"), {"enable_support": "0"})
    assert want == {} and "changes nothing" in notes[0]
    assert PT.support_plan(strokes("enforce", kind="seam"), {"enable_support": "0"}) == ({}, [])


def test_a_locked_support_setting_is_not_switched_on_behind_the_customers_back():
    with pytest.raises(PT.PaintError) as e:
        PT.support_plan(strokes("enforce"), {"enable_support": "0"}, locks=["enable_support"])
    assert "locked" in e.value.reason and "Nothing was sliced" in e.value.reason


# ------------------------------------------------------------------------------------------ writing the copy
def test_strokes_are_painted_on_the_triangles_under_them_in_a_copy_and_the_original_is_untouched(tmp_path):
    src = orca_project(tmp_path / "tee.3mf", tee_tris(), offset=(100, 100, 0))
    before = sha(src)
    # The STL is x -20..20, y 0..10; the project moves it by (100, 100): plate x 80..120, y 100..110.
    # The left wing's underside is plate z 20, x 80..95. Block all of it with one big dab.
    got = PT.write_project(src, tmp_path / "out.3mf",
                           PT.check_strokes([{"kind": "supports", "mode": "block", "radius_mm": 12,
                                              "points": [[87.5, 105, 20]]}]))
    assert sha(src) == before
    codes = painted(tmp_path / "out.3mf")
    assert got["triangles_painted"] == {"supports": sum(c is not None for c in codes), "seam": 0, "colour": 0, "fuzzy_skin": 0}
    assert sum(c == "8" for c in codes) >= 2                     # the two triangles of the wing's underside, whole
    assert painted(tmp_path / "out.3mf", "paint_seam") == [None] * len(codes)
    zin, zout = zipfile.ZipFile(src), zipfile.ZipFile(tmp_path / "out.3mf")
    for n in ("_rels/.rels", "3D/3dmodel.model", "Metadata/model_settings.config"):
        assert zin.read(n) == zout.read(n)
    # Painting the RIGHT wing instead paints a different set of triangles.
    PT.write_project(src, tmp_path / "right.3mf", PT.check_strokes(
        [{"kind": "supports", "mode": "block", "radius_mm": 12, "points": [[112.5, 105, 20]]}]))
    right = painted(tmp_path / "right.3mf")
    assert {i for i, c in enumerate(right) if c} != {i for i, c in enumerate(codes) if c}


def test_a_stroke_off_the_model_or_on_another_object_is_reported_not_painted(tmp_path):
    src = orca_project(tmp_path / "tee.3mf", tee_tris())
    got = PT.write_project(src, tmp_path / "out.3mf", PT.check_strokes([
        {"kind": "seam", "mode": "enforce", "radius_mm": 2, "points": [[0, 0, 0]]},
        {"kind": "seam", "mode": "enforce", "radius_mm": 2, "points": [[107.5, 100, 22]], "object": 99},
        {"kind": "seam", "mode": "enforce", "radius_mm": 2, "points": [[107.5, 100, 22]], "object": 2}]))
    assert got["strokes_missed"] == [1, 2] and "2 of your 3 painted strokes did not touch" in got["notes"][0]
    assert got["triangles_painted"]["seam"] > 0


def test_an_stl_saved_by_orca_is_painted_where_the_customer_saw_it(tmp_path):
    """The phone paints in the STL's own frame; Orca's project moved the mesh. The strokes follow the move."""
    tris = tee_tris()
    stl = write_stl(tmp_path / "tee.stl", tris)
    proj = orca_project(tmp_path / "tee.3mf", tris, offset=(135.5, 131, 0))
    moves = PT.frame_moves(stl, proj)
    assert list(moves) == ["2"] and moves["2"]((0, 0, 0)) == pytest.approx((135.5, 131.0, 0.0), abs=1e-4)
    assert moves["2"].turned_deg == 0 and moves["2"].scale == pytest.approx(1)
    via_stl = PT.write_project(proj, tmp_path / "a.3mf", PT.check_strokes(
        [{"kind": "supports", "mode": "block", "radius_mm": 12, "points": [[-12.5, 5, 20]]}]), moves=moves)
    direct = PT.write_project(proj, tmp_path / "b.3mf", PT.check_strokes(
        [{"kind": "supports", "mode": "block", "radius_mm": 12, "points": [[123, 136, 20]]}]))
    assert painted(tmp_path / "a.3mf") == painted(tmp_path / "b.3mf") and via_stl["triangles_painted"]["supports"] > 0
    assert direct["triangles_painted"] == via_stl["triangles_painted"]


def test_an_object_orca_turned_is_painted_where_the_customer_saw_it_and_a_reshaped_one_is_refused(tmp_path):
    # Orca's arrange TURNS models (measured: a cylinder by 14 degrees). A round object turned on the spot keeps its
    # bounding box, so the turn has to be read off the triangles.
    cyl = cylinder_tris()
    c, s_ = math.cos(math.radians(30)), math.sin(math.radians(30))
    turn = lambda p: (p[0] * c - p[1] * s_ + 50, p[0] * s_ + p[1] * c + 60, p[2])     # noqa: E731
    stl = write_stl(tmp_path / "cyl.stl", cyl)
    spun = orca_project(tmp_path / "spun.3mf", [tuple(turn(p) for p in t) for t in cyl], offset=(0, 0, 0))
    mv = PT.frame_moves(stl, spun)["2"]
    assert mv.turned_deg == pytest.approx(30, abs=0.01)
    assert mv((0, 10, 5)) == pytest.approx(turn((0, 10, 5)), abs=1e-3)
    # The stroke painted at the STL's +Y side lands on the triangles at the turned +Y side, and only there.
    stroke = PT.check_strokes([{"kind": "seam", "mode": "enforce", "radius_mm": 1.5, "points": [[0, 10, 5]]}])
    PT.write_project(spun, tmp_path / "a.3mf", stroke, moves={"2": mv})
    hit = [i for i, code in enumerate(painted(tmp_path / "a.3mf", "paint_seam")) if code]
    assert hit
    xml = zipfile.ZipFile(tmp_path / "a.3mf").read("3D/Objects/m.model").decode()
    verts = [tuple(map(float, v)) for v in re.findall(r'<vertex x="([^"]+)" y="([^"]+)" z="([^"]+)"', xml)]
    tris = [tuple(map(int, t)) for t in re.findall(r'<triangle v1="(\d+)" v2="(\d+)" v3="(\d+)"', xml)]
    lo = [min(v[k] for v in verts) for k in range(3)]
    hi = [max(v[k] for v in verts) for k in range(3)]
    mid = [(lo[k] + hi[k]) / 2 for k in range(3)]
    for i in hit:                                # every painted triangle faces the turned +Y side: 90 + 30 degrees
        cx = sum(verts[j][0] for j in tris[i]) / 3 - mid[0]
        cy = sum(verts[j][1] for j in tris[i]) / 3 - mid[1]
        assert abs(math.degrees(math.atan2(cy, cx)) - 120) < 12
    # Moved, not turned:
    assert PT.frame_moves(stl, orca_project(tmp_path / "moved.3mf", cyl, offset=(5, 6, 0)))["2"]((0, 0, 0)) == \
        pytest.approx((5, 6, 0), abs=1e-4)
    # Stretched one way only: no brush shape would match, so it is refused.
    squashed = orca_project(tmp_path / "sq.3mf", [tuple((p[0] * 1.5, p[1], p[2]) for p in t) for t in cyl])
    with pytest.raises(PT.PaintError) as e:
        PT.frame_moves(stl, squashed)
    assert "reshaped" in e.value.reason


# ------------------------------------------------------------------------------------------ the routes (fake Orca)
async def test_objects_route_says_what_can_be_painted(hub):
    r = await hub.post("/v1/slicer/objects", headers=hub.h, json={"model_path": str(hub.model)})
    j = await r.json()
    assert r.status == 200 and j["paint"]["kinds"] == ["supports", "seam", "colour", "fuzzy_skin"]
    assert j["paint"]["modes"] == ["enforce", "block", "erase"] and j["paint"]["frame"] == "plate_mm"


async def test_a_bad_stroke_starts_no_slice(hub):
    r = await hub.post("/v1/slicer/slice", headers=hub.h,
                       json=body(hub, paint=[{"kind": "supports", "mode": "enforce", "radius_mm": 500, "points": [[0, 0, 0]]}]))
    j = await r.json()
    assert r.status == 422 and "brush size" in j["reason"] and not hub.svc.jobs


async def test_painted_support_is_sliced_from_a_painted_copy_with_support_switched_on(hub, monkeypatch):
    import json
    rec = hub.tmp / "argv.jsonl"
    monkeypatch.setenv("FAKE_ORCA_RECORD", str(rec))
    model = orca_project(hub.tmp / "tee.3mf", tee_tris(), offset=(100, 100, 0))
    before = sha(model)
    r = await hub.post("/v1/slicer/slice", headers=hub.h, json={**BODY, "model_path": str(model), "paint": [
        {"kind": "supports", "mode": "enforce", "radius_mm": 12, "points": [[87.5, 105, 20]]}]})
    assert r.status == 202, await r.text()
    j = await wait_job(hub, (await r.json())["job_id"])
    assert j["state"] == "done", j
    sliced = [json.loads(x)[-1] for x in rec.read_text().splitlines() if "--export-settings" in x]
    assert sliced[0] == str(model)                                   # the baseline is the customer's own file
    copy = Path(sliced[-1])
    assert copy.name == "tee-painted.3mf" and sum(c == "4" for c in painted(copy)) >= 2
    assert sha(model) == before
    assert j["paint"]["settings"] == {"enable_support": "1", "support_type": "normal(manual)"}
    assert j["request"]["overrides"]["support_type"] == "normal(manual)"
    assert j["request"]["paint"] == [{"kind": "supports", "mode": "enforce", "radius_mm": 12.0, "points": 1}]
    assert "places you painted green only" in j["paint"]["notes"][0]


async def test_a_slice_with_no_paint_is_unchanged(hub, monkeypatch):
    import json
    rec = hub.tmp / "argv.jsonl"
    monkeypatch.setenv("FAKE_ORCA_RECORD", str(rec))
    r = await hub.post("/v1/slicer/slice", headers=hub.h, json=body(hub, paint=[]))
    j = await wait_job(hub, (await r.json())["job_id"])
    assert j["state"] == "done" and "paint" not in j and "paint" not in j["request"]
    calls = [json.loads(x) for x in rec.read_text().splitlines()]
    assert len(calls) == 1 and calls[0][-1] == str(hub.model) and not any("--export-3mf" in c for c in calls)


async def test_painting_that_touches_nothing_fails_in_a_sentence(hub):
    model = orca_project(hub.tmp / "tee.3mf", tee_tris())
    r = await hub.post("/v1/slicer/slice", headers=hub.h, json={**BODY, "model_path": str(model), "paint": [
        {"kind": "seam", "mode": "enforce", "radius_mm": 2, "points": [[-500, 0, 0]]}]})
    j = await wait_job(hub, (await r.json())["job_id"])
    assert j["state"] == "failed" and "None of your painting touched the model" in j["progress"]["message"]


# ------------------------------------------------------------------------------------------ the REAL Orca
ORCA = runner.orca_binary()
REAL = os.path.isfile(ORCA) and os.access(ORCA, os.X_OK) and has_vendor(default_root(), "Snapmaker")
U1 = {"vendor": "Snapmaker", "machine": "Snapmaker U1 (0.4 nozzle)",
      "process": "0.20 Standard @Snapmaker U1 (0.4 nozzle)", "filament": "Snapmaker PLA @U1"}


def _moves(gcode):
    typ = x = y = None
    z = 0.0
    for ln in Path(gcode).read_text(errors="replace").splitlines():
        if ln.startswith(";TYPE:"):
            typ = ln[6:].strip()
        elif ln.startswith(";Z:"):
            z = float(ln[3:])
        elif ln.startswith(("G1 ", "G0 ")):
            mx, my = re.search(r"\bX(-?\d*\.?\d+)", ln), re.search(r"\bY(-?\d*\.?\d+)", ln)
            nx, ny = (float(mx.group(1)) if mx else x), (float(my.group(1)) if my else y)
            e = re.search(r"\bE(\d*\.?\d+)", ln)
            yield typ, z, x, y, nx, ny, bool(e)
            x, y = nx, ny


def to_stl_frame(job, stl):
    """Plate (x, y) of the finished file -> the customer's STL frame. Orca's export may have moved AND TURNED the model
    (it turned the cylinder 14 degrees), and the painting turned with it, so everything is measured in the model's own
    frame: the move is the one the hub found, read back from the painted copy it sliced."""
    painted_copy = next((p for w in job.workdirs for p in Path(w).glob("*-painted.3mf")), None)
    if painted_copy is None:
        return lambda x, y: (x, y)                   # an STL sliced in place, unmoved
    (mv,) = PT.frame_moves(stl, painted_copy).values()
    m, t = mv.m, mv.t
    return lambda x, y: (m[0] * (x - t[0]) + m[3] * (y - t[1]), m[1] * (x - t[0]) + m[4] * (y - t[1]))  # transpose


def support_by_x(job, stl, zmax=19.0):
    """mm of support path per 1 mm column of the STL's own X, below ``zmax``, each segment spread along its length."""
    out = defaultdict(float)
    f = to_stl_frame(job, stl)
    for typ, z, x, y, nx, ny, e in _moves(job.result.gcode_path):
        if e and typ and "upport" in typ and x is not None and y is not None and z < zmax:
            L = math.hypot(nx - x, ny - y)
            n = max(1, int(L / 0.2))
            for i in range(n):
                px, _py = f(x + (nx - x) * (i + 0.5) / n, y + (ny - y) * (i + 0.5) / n)
                out[math.floor(px - BED_MIDDLE[0])] += L / n
    return out


def seam_angles(job, stl):
    """Where each layer's outer wall starts, in degrees round the cylinder's axis, in the STL's own frame."""
    out, started, last = [], False, None
    f = to_stl_frame(job, stl)
    for typ, z, x, y, nx, ny, e in _moves(job.result.gcode_path):
        if typ != last:
            started, last = False, typ
        if e and typ == "Outer wall" and not started and x is not None:
            px, py = f(x, y)
            out.append(round(math.degrees(math.atan2(py - BED_MIDDLE[1], px - BED_MIDDLE[0]))) % 360)
            started = True
    return out


BED_MIDDLE = (135.0, 135.0)                    # the U1's 270 x 270 mm bed


def bed(x, y, z):
    return [x + BED_MIDDLE[0], y + BED_MIDDLE[1], z]


def on_bed(tris):
    return [tuple(tuple(bed(*p)) for p in t) for t in tris]


@pytest.fixture
async def real_svc(isolated_dirs):
    svc = SlicerService(profiles=ProfileStore())
    yield svc
    await svc.close()


async def _slice(svc, model, **kw):
    # In place: Orca's arrange may TURN a model (it turned the cylinder 37 degrees), which moves the painting with the
    # mesh, as it should, but would move the angles this test measures. The STLs are drawn on the U1's bed.
    job = await svc.submit({**U1, "model_path": str(model), "plate": {"arrange": False}, **kw})
    while job.state in ("queued", "running"):
        await asyncio.sleep(0.2)
    assert job.state == "done", (job.message, job.result and job.result.error)
    return job


@pytest.mark.skipif(not REAL, reason="needs the real OrcaSlicer app and its bundled profiles (measured on 2.4.2, re-run on 2.5.1)")
async def test_real_orca_a_blocker_removes_the_support_under_it_and_support_here_supports_only_there(real_svc, tmp_path):
    """The customer's file is an STL (the hub has Orca save it as a project first, then follows the move): a T with two
    15 mm overhangs, painted in the STL's own frame. MEASURED on 2.4.2: see the commit message."""
    stl = write_stl(tmp_path / "tee.stl", on_bed(tee_tris()))
    before = sha(stl)
    # NORMAL supports, named: OrcaSlicer 2.5.1's U1 preset defaults to tree(auto) (2.4.2's was normal(auto)); trees share
    # branches between the wings, so this test of the PAINTING pins the support kind it was measured on.
    normal = {"enable_support": 1, "support_type": "normal(auto)"}
    plain = await _slice(real_svc, stl, overrides=normal)

    def wings(job):
        """(support path under STL x < -18, under STL x 6..20). The blocker below ends at x = -12.5; Orca keeps support
        up to ~2.5 mm inside a blocker's edge (it grows support round the overhang that is left, measured: support at
        -15, a fringe to -17, none from -18), so "under the blocker" is measured from 5.5 mm inside it."""
        d = support_by_x(job, stl)
        return (sum(v for k, v in d.items() if k < -18), sum(v for k, v in d.items() if k >= 6))
    outer, right = wings(plain)
    assert outer > 1000 and right > 1000

    # Never support the outer half of the left wing (STL x < -12.5): a big brush, so its edge is nearly straight.
    blocked = await _slice(real_svc, stl, overrides=normal, paint=[
        {"kind": "supports", "mode": "block", "radius_mm": 100, "points": [bed(-112.5, 5, 20)]}])
    b_outer, b_right = wings(blocked)
    assert b_outer == 0
    assert b_right == pytest.approx(right, rel=0.05)                     # the other wing keeps its support
    assert blocked.paint["triangles_split"] > 0                          # the brush cut the wing's triangles
    assert blocked.paint["settings"] == {}

    # Support here, on the left wing only, with support switched OFF: the hub switches on the manual form.
    here = await _slice(real_svc, stl, paint=[
        {"kind": "supports", "mode": "enforce", "radius_mm": 9, "points": [bed(-12.5, 5, 20)]}])
    h_outer, h_right = wings(here)
    # The manual form of the PRESET's own kind: normal on 2.4.2's U1 preset, tree on 2.5.1's (measured).
    kind = "tree" if orca_choice.active().version.startswith("2.5") else "normal"
    assert here.paint["settings"] == {"enable_support": "1", "support_type": f"{kind}(manual)"}
    assert h_outer > 500 and h_right == 0
    assert sha(stl) == before


@pytest.mark.skipif(not REAL, reason="needs the real OrcaSlicer app and its bundled profiles (measured on 2.4.2, re-run on 2.5.1)")
async def test_real_orca_a_seam_enforcer_pulls_the_seam_onto_it_and_a_blocker_keeps_it_off(real_svc, tmp_path):
    stl = write_stl(tmp_path / "cyl.stl", on_bed(cylinder_tris()))
    strip = [bed(0, 10, z / 2) for z in range(0, 21)]              # up the cylinder's +Y side (90 degrees)
    plain = await _slice(real_svc, stl, overrides={"seam_position": "aligned"})

    def angles(job):
        return seam_angles(job, stl)
    a = Counter(angles(plain))
    assert a.most_common(1)[0][0] not in range(70, 111)              # Orca's own choice is elsewhere
    enf = await _slice(real_svc, stl, overrides={"seam_position": "aligned"},
                       paint=[{"kind": "seam", "mode": "enforce", "radius_mm": 2, "points": strip}])
    b = angles(enf)
    assert sum(80 <= x <= 100 for x in b) >= 0.9 * len(b)
    # "back" puts it at 90 degrees by itself; a blocker there pushes it out of the painted strip.
    back = angles(await _slice(real_svc, stl, overrides={"seam_position": "back"}))
    assert sum(80 <= x <= 100 for x in back) >= 0.9 * len(back)
    blk = await _slice(real_svc, stl, overrides={"seam_position": "back"},
                       paint=[{"kind": "seam", "mode": "block", "radius_mm": 4, "points": strip}])
    c = angles(blk)
    assert c and all(min(abs(x - 90), 360 - abs(x - 90)) > 15 for x in c)


def test_a_model_too_big_to_paint_is_refused_in_words(tmp_path, monkeypatch):
    """Painting holds every vertex in memory; past the cap the hub says so instead of risking its own memory line (the
    Mac mini's watcher stops any Python process over 2,000 MB). REVERT: drop the check in _meshes and this paints."""
    assert PT.MAX_PAINT_TRIANGLES <= 1_500_000
    proj = orca_project(tmp_path / "t.3mf", tee_tris())
    PT._meshes(proj)                                              # under the cap: fine
    monkeypatch.setattr(PT, "MAX_PAINT_TRIANGLES", 3)
    with pytest.raises(PT.PaintError) as e:
        PT._meshes(proj)
    assert e.value.status == 422 and "triangles" in e.value.reason


# ------------------------------------------------------------------------------------------ colour and fuzzy skin
# Orca's colour painting is ``paint_color`` (state n = filament n, n >= 3 written as nibble C then n - 3) and fuzzy-skin painting is
# ``paint_fuzzy_skin`` (both names in the 2.4.2 binary). The encodings below are the ones the user's own files carry: "4", "8", "0C",
# "1C" and "2C" are the five commonest paint_color values on Macaroon_20up.3mf (5 filaments) and PocketCat-U1.3mf.
@pytest.mark.parametrize("filament,code", [(1, "4"), (2, "8"), (3, "0C"), (4, "1C"), (5, "2C"), (16, "DC")])
def test_a_whole_triangle_painted_with_a_filament_is_written_as_orca_writes_it(filament, code):
    assert PT.paint_triangle(None, TRI, [dab((5, 5, 0), 50, state=filament, kind="colour")]) == code
    assert model_import._decode_paint(code) == (filament,)


def test_colour_painting_over_part_of_a_triangle_keeps_the_rest_its_own_colour():
    code = PT.paint_triangle("8", TRI, [dab((0, 0, 0), 8, state=4, kind="colour")])   # filament 2, then 4 in a corner
    assert {st for _, st, _, _ in leaf_world(code)} == {2, 4}
    assert PT.serialise(PT.parse(code)) == code
    assert PT.paint_triangle(code, TRI, [dab((5, 5, 0), 50, state=0, kind="colour")]) is None    # erase: no paint at all


REAL_PAINTED = [Path.home() / "Documents" / "PrinterPilot" / n for n in ("Macaroon_20up.3mf", "Owl_Beacon.3mf")]


@pytest.mark.skipif(not all(p.is_file() for p in REAL_PAINTED), reason="needs the user's own painted 3MFs")
def test_every_colour_string_in_owners_real_files_is_read_and_written_back_identically():
    """REVERT: a wrong state nibble for filament 3+ (or a wrong order) makes the writer disagree with what Orca wrote."""
    seen = Counter()
    for p in REAL_PAINTED:
        with zipfile.ZipFile(p) as z:
            for n in z.namelist():
                if n.endswith(".model"):
                    for code in re.findall(rb'paint_color="([^"]*)"', z.read(n)):
                        c = code.decode()
                        assert PT.serialise(PT.parse(c)) == c
                        seen[c if len(c) <= 2 else "split"] += 1
    assert seen["2C"] > 1000 and seen["0C"] > 100 and seen["split"] > 100


@pytest.mark.parametrize("raw,words", [
    ([{"kind": "colour", "mode": "enforce", "radius_mm": 2, "points": [[0, 0, 0]]}], "which filament"),
    ([{"kind": "colour", "mode": "enforce", "filament": 0, "radius_mm": 2, "points": [[0, 0, 0]]}], "which filament"),
    ([{"kind": "colour", "mode": "enforce", "filament": 17, "radius_mm": 2, "points": [[0, 0, 0]]}], "which filament"),
    ([{"kind": "colour", "mode": "enforce", "filament": True, "radius_mm": 2, "points": [[0, 0, 0]]}], "which filament"),
    ([{"kind": "colour", "mode": "block", "filament": 2, "radius_mm": 2, "points": [[0, 0, 0]]}], "does not have"),
    ([{"kind": "fuzzy_skin", "mode": "block", "radius_mm": 2, "points": [[0, 0, 0]]}], "does not have"),
])
def test_a_bad_colour_or_fuzzy_stroke_is_refused_in_a_sentence(raw, words):
    with pytest.raises(PT.PaintError) as e:
        PT.check_strokes(raw)
    assert e.value.status == 422 and words in e.value.reason


def test_a_colour_stroke_paints_its_filament_and_erase_takes_colour_off():
    a, b, c = PT.check_strokes([
        {"kind": "colour", "mode": "enforce", "filament": 3, "radius_mm": 2, "points": [[0, 0, 0]]},
        {"kind": "colour", "mode": "erase", "filament": 3, "radius_mm": 2, "points": [[0, 0, 0]]},
        {"kind": "fuzzy_skin", "mode": "enforce", "radius_mm": 2, "points": [[0, 0, 0]]}])
    assert (a.state, b.state, c.state) == (3, 0, 1)
    assert a.to_dict()["filament"] == 3 and "filament" not in b.to_dict()


U1_MACHINE = {"nozzle_diameter": ["0.4"] * 4, "single_extruder_multi_material": "0"}


def test_how_many_filaments_a_printer_can_print_with():
    assert PT.filament_limit(U1_MACHINE) == 4                                          # four heads
    assert PT.filament_limit({"nozzle_diameter": ["0.4"]}) == 1                        # one head, no changer (SV08)
    assert PT.filament_limit({"nozzle_diameter": ["0.4"], "single_extruder_multi_material": "1"}) == PT.MAX_FILAMENT


def test_painting_with_filament_3_loads_three_filaments_and_says_so():
    strokes = PT.check_strokes([{"kind": "colour", "mode": "enforce", "filament": 3, "radius_mm": 2, "points": [[0, 0, 0]]}])
    names, notes = PT.colour_plan(strokes, ["PLA A"], 4)
    assert names == ["PLA A", "PLA A", "PLA A"] and "filaments 2 and 3 are PLA A, the same as filament 1" in notes[0]
    assert PT.colour_plan(strokes, ["A", "B", "C", "D"], 4) == (["A", "B", "C", "D"], [])
    with pytest.raises(PT.PaintError) as e:
        PT.colour_plan(strokes, ["A"], 1)
    assert "one filament at a time" in e.value.reason
    big = PT.check_strokes([{"kind": "colour", "mode": "enforce", "filament": 5, "radius_mm": 2, "points": [[0, 0, 0]]}])
    with pytest.raises(PT.PaintError) as e:
        PT.colour_plan(big, ["A"], 4)
    assert "prints with 4 at most" in e.value.reason
    assert PT.colour_plan(strokes[:0], ["A"], 1) == (["A"], [])                        # no colour painted: unchanged


def test_each_filament_takes_the_files_colour_then_the_loaded_head_then_the_preset_in_words():
    got = PT.slice_colours(4, ["#FF0000"], ["#000000", "#FFFFFF"], [None, None, "#0000FF", None], ["#FF0000"])
    assert got == ["#FF0000", "#FFFFFF", "#0000FF", "#FF0000"]
    assert [f["name"] for f in PT.describe_filaments(got, ["P"] * 4)] == ["red", "white", "bright blue", "red"]
    assert PT.slice_colours(2, [], [], [], []) == [PT.ORCA_DEFAULT_COLOUR] * 2


@pytest.mark.parametrize("current,want,words", [
    ("none", {}, "Only the places you painted get fuzzy skin"),
    ("disabled_fuzzy", {"fuzzy_skin": "none"}, "set to painted places only"),
    (None, {"fuzzy_skin": "none"}, "set to painted places only"),          # Orca's own default (the U1's presets)
    ("external", {}, "already on for the outside of the model"),
])
def test_painted_fuzzy_skin_needs_fuzzy_skin_not_switched_off_completely(current, want, words):
    s = PT.check_strokes([{"kind": "fuzzy_skin", "mode": "enforce", "radius_mm": 2, "points": [[0, 0, 0]]}])
    got, notes = PT.fuzzy_plan(s, {"fuzzy_skin": current} if current else {})
    assert got == want and words in notes[0]
    with pytest.raises(PT.PaintError) as e:
        PT.fuzzy_plan(s, {"fuzzy_skin": "disabled_fuzzy"}, locks=["fuzzy_skin"])
    assert "locked" in e.value.reason
    assert PT.fuzzy_plan(PT.check_strokes([{"kind": "fuzzy_skin", "mode": "erase", "radius_mm": 2, "points": [[0, 0, 0]]}]),
                         {"fuzzy_skin": "disabled_fuzzy"}) == ({}, [])


def test_colour_and_fuzzy_skin_are_written_on_a_copy_with_one_colour_per_filament(tmp_path):
    src = orca_project(tmp_path / "tee.3mf", tee_tris(), offset=(100, 100, 0))
    with zipfile.ZipFile(src, "a") as z:
        z.writestr(PT.PROJECT_SETTINGS, '{"filament_colour": ["#F2754E"], "layer_height": "0.2"}')
    before = sha(src)
    got = PT.write_project(src, tmp_path / "out.3mf", PT.check_strokes([
        {"kind": "colour", "mode": "enforce", "filament": 3, "radius_mm": 12, "points": [[87.5, 105, 20]]},
        {"kind": "fuzzy_skin", "mode": "enforce", "radius_mm": 12, "points": [[112.5, 105, 20]]}]),
        filament_colours=["#000000", "#FFFFFF", "#FF0000"])
    assert sha(src) == before
    colour, fuzzy = painted(tmp_path / "out.3mf", "paint_color"), painted(tmp_path / "out.3mf", "paint_fuzzy_skin")
    assert sum(c == "0C" for c in colour) >= 2 and sum(c == "4" for c in fuzzy) >= 2
    assert not {i for i, c in enumerate(colour) if c} & {i for i, c in enumerate(fuzzy) if c == "4" and colour[i] == "0C"}
    assert got["triangles_painted"]["colour"] > 0 and got["triangles_painted"]["fuzzy_skin"] > 0
    assert PT.project_colours(tmp_path / "out.3mf") == ["#000000", "#FFFFFF", "#FF0000"]
    import json
    assert json.loads(zipfile.ZipFile(tmp_path / "out.3mf").read(PT.PROJECT_SETTINGS))["layer_height"] == "0.2"


async def test_objects_route_offers_the_slices_filaments_in_words_when_it_names_the_presets(hub, monkeypatch):
    import printerpilot_hub.server as server
    monkeypatch.setattr(PT, "filament_limit", lambda m: 3)

    async def heads(ctx, pid):
        return ["#000000", "#FFFFFF"]
    monkeypatch.setattr(server, "_loaded_colours", heads)
    r = await hub.post("/v1/slicer/objects", headers=hub.h, json=body(hub))
    p = (await r.json())["paint"]
    assert r.status == 200 and p["kind_modes"]["colour"] == ["enforce", "erase"]
    assert p["filament_limit"] == 3 and [f["number"] for f in p["filaments"]] == [1, 2, 3]
    assert [f["name"] for f in p["filaments"]][:2] == ["black", "white"] and p["filaments"][2]["colour"] == PT.ORCA_DEFAULT_COLOUR
    r = await hub.post("/v1/slicer/objects", headers=hub.h, json={"model_path": str(hub.model)})
    assert "filaments" not in (await r.json())["paint"]                  # only the model: the kinds, as before


async def test_loaded_colours_are_read_head_by_head_from_the_printer():
    import printerpilot_hub.server as server

    class Mgr:
        async def live_raw(self, pid):
            return {"materials": [{"slot": 1, "tool": 1, "colour_hex": "#FFFFFF"}, {"slot": 0, "tool": 0, "colour_hex": "#000000"},
                                  {"slot": 2, "tool": 2}]}

    class Away:
        async def live_raw(self, pid):
            raise ConnectionError("away")

    class Ctx:
        manager = Mgr()
    assert await server._loaded_colours(Ctx(), "u1") == ["#000000", "#FFFFFF", None]
    Ctx.manager = Away()
    assert await server._loaded_colours(Ctx(), "u1") == []


async def test_a_colour_painted_slice_loads_the_filaments_it_paints_with(hub, monkeypatch):
    import json
    import printerpilot_hub.server as server
    rec = hub.tmp / "argv.jsonl"
    monkeypatch.setenv("FAKE_ORCA_RECORD", str(rec))
    monkeypatch.setattr(PT, "filament_limit", lambda m: 4)

    async def heads(ctx, pid):
        return ["#000000", "#FFFFFF"]
    monkeypatch.setattr(server, "_loaded_colours", heads)
    model = orca_project(hub.tmp / "tee.3mf", tee_tris(), offset=(100, 100, 0))
    with zipfile.ZipFile(model, "a") as z:                       # as Orca writes it: one colour, Orca's own default
        z.writestr(PT.PROJECT_SETTINGS, '{"filament_colour": ["#F2754E"]}')
    r = await hub.post("/v1/slicer/slice", headers=hub.h, json={**BODY, "model_path": str(model), "paint": [
        {"kind": "colour", "mode": "enforce", "filament": 2, "radius_mm": 12, "points": [[87.5, 105, 20]]}]})
    assert r.status == 202, await r.text()
    j = await wait_job(hub, (await r.json())["job_id"])
    assert j["state"] == "done", j
    assert j["request"]["filament"] == ["Sov PLA", "Sov PLA"]
    # filament 1 keeps the file's own colour; filament 2 is the colour loaded in head 2
    assert [f["name"] for f in j["paint"]["filaments"]] == ["coral", "white"]
    assert "filament 2 is Sov PLA, the same as filament 1" in " ".join(j["paint"]["notes"])
    copy = Path([json.loads(x)[-1] for x in rec.read_text().splitlines() if "--export-settings" in x][-1])
    assert sum(c == "8" for c in painted(copy, "paint_color")) >= 2
    assert PT.project_colours(copy) == ["#F2754E", "#FFFFFF"]
    # A printer with one head and no filament changer cannot print a painted colour: refused before anything runs.
    monkeypatch.setattr(PT, "filament_limit", lambda m: 1)
    n = len(hub.svc.jobs)
    r = await hub.post("/v1/slicer/slice", headers=hub.h, json={**BODY, "model_path": str(model), "paint": [
        {"kind": "colour", "mode": "enforce", "filament": 2, "radius_mm": 12, "points": [[87.5, 105, 20]]}]})
    assert r.status == 422 and "one filament at a time" in (await r.json())["reason"] and len(hub.svc.jobs) == n


async def test_painted_fuzzy_skin_with_fuzzy_skin_switched_off_completely_is_switched_to_painted_only(hub):
    model = orca_project(hub.tmp / "tee.3mf", tee_tris(), offset=(100, 100, 0))
    r = await hub.post("/v1/slicer/slice", headers=hub.h, json={**BODY, "model_path": str(model),
                       "overrides": {"fuzzy_skin": "disabled_fuzzy"}, "paint": [
        {"kind": "fuzzy_skin", "mode": "enforce", "radius_mm": 12, "points": [[87.5, 105, 20]]}]})
    assert r.status == 202, await r.text()
    j = await wait_job(hub, (await r.json())["job_id"])
    assert j["state"] == "done", j
    assert j["paint"]["settings"] == {"fuzzy_skin": "none"} and j["request"]["overrides"]["fuzzy_skin"] == "none"
    assert "set to painted places only" in " ".join(j["paint"]["notes"])


# ------------------------------------------------------------------------------------------ colour + fuzzy, REAL Orca
def cube_tris(s=20.0):
    h = s / 2
    quads = [((-h, -h, 0), (-h, h, 0), (h, h, 0), (h, -h, 0)), ((-h, -h, s), (h, -h, s), (h, h, s), (-h, h, s)),
             ((-h, -h, 0), (h, -h, 0), (h, -h, s), (-h, -h, s)), ((h, -h, 0), (h, h, 0), (h, h, s), (h, -h, s)),
             ((h, h, 0), (-h, h, 0), (-h, h, s), (h, h, s)), ((-h, h, 0), (-h, -h, 0), (-h, -h, s), (-h, h, s))]
    return [t for a, b, c, d in quads for t in ((a, b, c), (a, c, d))]


def extrusion_by_tool(job, stl):
    """{tool: [(z, x, y, mm)]} for every extruding move of the MODEL, its midpoint in the STL's own frame (bed middle at
    0, 0). The prime tower beside it is every head's own plastic, so it is left out."""
    f = to_stl_frame(job, stl)
    t, z, x, y, tower = None, 0.0, None, None, False
    out = defaultdict(list)
    for ln in Path(job.result.gcode_path).read_text(errors="replace").splitlines():
        if ln.startswith(";Z:"):
            z = float(ln[3:])
            continue
        if ln.startswith(";TYPE:"):
            tower = ln.strip().lower() in (";type:prime tower", ";type:wipe tower")
            continue
        m = re.match(r"^T(\d+)\b", ln)
        if m:
            t = int(m.group(1))
            continue
        if ln.startswith(("G1 ", "G0 ")):
            mx, my = re.search(r"\bX(-?[\d.]+)", ln), re.search(r"\bY(-?[\d.]+)", ln)
            nx, ny = (float(mx.group(1)) if mx else x), (float(my.group(1)) if my else y)
            if not tower and re.search(r"\bE\d*\.?\d+", ln) and nx is not None and x is not None:
                px, py = f((x + nx) / 2, (y + ny) / 2)
                out[t].append((z, px - BED_MIDDLE[0], py - BED_MIDDLE[1], math.hypot(nx - x, ny - y)))
            x, y = nx, ny
    return out


@pytest.mark.skipif(not REAL, reason="needs the real OrcaSlicer app and its bundled profiles (measured on 2.4.2, re-run on 2.5.1)")
async def test_real_orca_a_colour_painted_area_prints_with_the_chosen_head(real_svc, tmp_path):
    """A 20 mm cube on the U1 (4 heads), one filament chosen. Its top painted with filament 2 (a ball reaching 14.5 mm down
    the sides) and a 12 mm patch of the +X side, 2 to 14 mm up, with filament 3. MEASURED on 2.4.2: see the commit
    message. REVERT: write state 1 for every colour (or drop the colour list) and T1/T2 never appear."""
    stl = write_stl(tmp_path / "cube.stl", on_bed(cube_tris()))
    plain = await _slice(real_svc, stl)
    assert set(extrusion_by_tool(plain, stl)) <= {None, 0}
    job = await _slice(real_svc, stl, paint=[
        {"kind": "colour", "mode": "enforce", "filament": 2, "radius_mm": 14.5, "points": [bed(0, 0, 25)]},
        {"kind": "colour", "mode": "enforce", "filament": 3, "radius_mm": 6, "points": [bed(10, 0, 8)]}])
    assert job.summary["filament"] == ["Snapmaker PLA @U1"] * 3
    assert ";TYPE:Prime tower" in Path(job.result.gcode_path).read_text(errors="replace")     # three colours: a tower
    by = extrusion_by_tool(job, stl)
    t1 = [m for m in by[1] if m[0] > 0.3]
    t2 = [m for m in by[2] if m[0] > 0.3]
    # filament 2 (head 2, T1): only from where the ball meets the sides (25 - sqrt(14.5^2 - 10^2) = 14.5 mm) up
    assert t1 and min(m[0] for m in t1) >= 14.4 and max(m[0] for m in t1) > 19.9
    # filament 3 (head 3, T2): only on the +X half, inside the 2..14 mm band and the patch's 6 mm half-width
    assert t2 and min(m[0] for m in t2) >= 1.9 and max(m[0] for m in t2) <= 14.3
    assert min(m[1] for m in t2) > 0 and max(abs(m[2]) for m in t2) <= 6.2
    # every layer still prints its unpainted part with filament 1 (T0), and head 1 never prints the top skin
    assert all(any(m[0] == pytest.approx(z) for m in by[0]) for z in {round(m[0], 2) for m in t2})
    used = re.search(r"^; filament used \[mm\] = (.+)$", Path(job.result.gcode_path).read_text(errors="replace"), re.M)
    lengths = [float(v) for v in used.group(1).split(",")]
    assert len(lengths) == 3 and all(v > 100 for v in lengths)


def outer_wall_sides(job, stl, z_lo=1.0, z_hi=9.5):
    """The outer wall of the 10 mm cylinder on its +Y side (45..135 deg) and -Y side (225..315 deg): (straight-move
    vertices per mm of wall, spread of their distance from the axis in mm). A smooth wall is a few long moves (or arcs) at
    one radius; fuzzy skin is ~3 points per mm scattered about 0.13 mm."""
    import statistics
    f = to_stl_frame(job, stl)
    typ, z, x, y = None, 0.0, None, None
    r, length = defaultdict(list), Counter()
    for ln in Path(job.result.gcode_path).read_text(errors="replace").splitlines():
        if ln.startswith(";TYPE:"):
            typ = ln[6:].strip()
            continue
        if ln.startswith(";Z:"):
            z = float(ln[3:])
            continue
        if not ln.startswith(("G0 ", "G1 ", "G2 ", "G3 ")):
            continue
        mx, my = re.search(r"\bX(-?[\d.]+)", ln), re.search(r"\bY(-?[\d.]+)", ln)
        nx, ny = (float(mx.group(1)) if mx else x), (float(my.group(1)) if my else y)
        if typ == "Outer wall" and " E" in ln and nx is not None and z_lo < z < z_hi:
            px, py = f(nx, ny)
            px, py = px - BED_MIDDLE[0], py - BED_MIDDLE[1]
            a = math.degrees(math.atan2(py, px)) % 360
            side = "+Y" if 45 <= a <= 135 else "-Y" if 225 <= a <= 315 else None
            if side and ln.startswith("G1"):
                r[side].append(math.hypot(px, py))
                if x is not None:
                    length[side] += math.hypot(nx - x, ny - y)
        x, y = nx, ny
    return {s: ((len(r[s]) / length[s]) if length[s] else 0.0, statistics.pstdev(r[s]) if len(r[s]) > 1 else 0.0)
            for s in ("+Y", "-Y")}


@pytest.mark.skipif(not REAL, reason="needs the real OrcaSlicer app and its bundled profiles (measured on 2.4.2, re-run on 2.5.1)")
async def test_real_orca_painted_fuzzy_skin_roughens_only_the_painted_side(real_svc, tmp_path):
    """MEASURED on 2.4.2 (128-sided 10 mm cylinder, U1): with fuzzy skin "Painted only" (none, the default) the painted +Y side has ~2.9 wall points per mm spread 0.13
    mm about the axis, the -Y side ~1.1 per mm spread 0.02; unpainted, neither side is fuzzy. With fuzzy skin switched off completely (Orca's own default, which the
    U1's presets keep) the painting does nothing, so the hub sets painted-only. REVERT: drop paint_fuzzy_skin from KINDS (or the fuzzy_plan setting) and the +Y side
    stays smooth."""
    stl = write_stl(tmp_path / "cyl.stl", on_bed(cylinder_tris(r=10, h=10, n=128)))
    strip = [{"kind": "fuzzy_skin", "mode": "enforce", "radius_mm": 8, "points": [bed(0, 10, z / 2) for z in range(0, 21)]}]
    plain = outer_wall_sides(await _slice(real_svc, stl), stl)
    # 2.5.1's U1 preset switches arc fitting off, so the plain wall is written as many short lines and their spread about
    # the axis shows the 128-sided facets (measured: +Y 0.069 mm, -Y 0.029 mm; 2.4.2 wrote arcs, under 0.03). Unpainted
    # is still well under the painted side's 0.12 mm or more.
    assert plain["+Y"][1] < 0.08 and plain["-Y"][1] < 0.08
    # The U1's presets leave fuzzy skin at Orca's default (switched off completely), so the hub sets painted-only
    # either way; already painted-only, it changes nothing.
    for overrides, setting in (({}, {"fuzzy_skin": "none"}), ({"fuzzy_skin": "disabled_fuzzy"}, {"fuzzy_skin": "none"}),
                               ({"fuzzy_skin": "none"}, {})):
        job = await _slice(real_svc, stl, overrides=overrides, paint=strip)
        assert job.paint["settings"] == setting
        got = outer_wall_sides(job, stl)
        (dens_p, sd_p), (dens_u, sd_u) = got["+Y"], got["-Y"]
        assert dens_p > 2.0 and sd_p > 0.09, got
        assert dens_u < 1.5 and sd_u < 0.05, got
