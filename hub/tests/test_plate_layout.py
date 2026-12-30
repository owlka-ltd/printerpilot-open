"""Where each copy of a multi-object print sits (plate_layout.py, `GET /v1/print-files/plate`). The user, build 38: sixteen
wyverns on the plate and the app showed one.

Each test names the MUTATION that must turn it red. The header lines are the real shape (a long POLYGON with a CENTER)
measured on the SV08 job `16x_Wyverns_60pct_SV08Max.gcode`; the models are small boxes so the answer is known exactly."""
import struct
import zipfile
from pathlib import Path

import pytest

from printerpilot_hub import plate_layout as pl
from printerpilot_hub.tunnel import call_route

from test_print_files import Moon, a_print, attach, hub, settle  # noqa: F401

REAL_LINES = (
    b"EXCLUDE_OBJECT_DEFINE NAME=d60_01.stl_id_0_copy_0 CENTER=74.8952,82.4115 POLYGON=[[21.5269,77.4499],[22.1338,68.9623],"
    b"[24.2526,60.608],[27.3056,53.2455],[31.5819,46.4332],[37.5803,40.6472],[111.842,49.3465],[111.986,49.4586],[128.2,82.4],"
    b"[100.1,120.9],[60.2,131.7],[21.5269,77.4499]]\n"
    b"EXCLUDE_OBJECT_DEFINE NAME=d60_02.stl_id_1_copy_0 CENTER=74.8952,194.137 POLYGON=[[21.5269,189.176],[22.1338,180.688],"
    b"[111.842,161.072],[128.2,194.1],[100.1,232.6],[60.2,243.4]]\n")


def box_stl(path: Path, x=20.0, y=10.0, z=5.0) -> Path:
    """A closed box, 12 triangles, corner at the origin."""
    v = [(0, 0, 0), (x, 0, 0), (x, y, 0), (0, y, 0), (0, 0, z), (x, 0, z), (x, y, z), (0, y, z)]
    f = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6),
         (3, 0, 4), (3, 4, 7)]
    b = bytearray(b"x" * 80 + struct.pack("<I", len(f)))
    for t in f:
        b += struct.pack("<12fH", 0, 0, 0, *[c for i in t for c in v[i]], 0)
    path.write_bytes(bytes(b))
    return path


def box_3mf(path: Path, names=("Owl",), x=20.0, y=10.0, z=5.0, build_scale=1.0) -> Path:
    """A 3MF holding one box mesh per name (side by side), placed with a build transform of `build_scale`."""
    verts, tris, objs = [], [], []
    for n, name in enumerate(names):
        o = n * (x + 5)
        base = len(verts)
        verts += [(o, 0, 0), (o + x, 0, 0), (o + x, y, 0), (o, y, 0), (o, 0, z), (o + x, 0, z), (o + x, y, z), (o, y, z)]
        tris += [tuple(base + i for i in t) for t in
                 [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6),
                  (3, 0, 4), (3, 4, 7)]]
    vx = "".join(f'<vertex x="{a}" y="{b}" z="{c}"/>' for a, b, c in verts)
    tx = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in tris)
    model = ('<?xml version="1.0"?><model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
             f'<resources><object id="1" type="model"><mesh><vertices>{vx}</vertices><triangles>{tx}</triangles></mesh></object>'
             f'</resources><build><item objectid="1" transform="{build_scale} 0 0 0 {build_scale} 0 0 0 {build_scale} 0 0 0"/>'
             '</build></model>')
    settings = "".join(f'<object id="{i}"><metadata key="name" value="{n}"/></object>' for i, n in enumerate(names))
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("3D/3dmodel.model", model)
        z.writestr("Metadata/model_settings.config", f"<config>{settings}</config>")
    return path


def rect(cx, cy, w, h):
    return [[cx - w / 2, cy - h / 2], [cx + w / 2, cy - h / 2], [cx + w / 2, cy + h / 2], [cx - w / 2, cy + h / 2]]


def gcode_with(path: Path, copies, height=2.5, name="d60_%02d.stl") -> Path:
    """copies: [(cx, cy, w, h)]. A header like the slicer's, then some moves."""
    lines = [f"; max_z_height: {height}\n"]
    for i, (cx, cy, w, h) in enumerate(copies):
        poly = ",".join(f"[{x},{y}]" for x, y in rect(cx, cy, w, h))
        lines.append(f"EXCLUDE_OBJECT_DEFINE NAME={name % (i + 1)}_id_{i}_copy_0 CENTER={cx},{cy} POLYGON=[{poly}]\n")
    path.write_text("".join(lines) + "G1 X1 Y1 E1\n" * 10)
    return path


@pytest.fixture(autouse=True)
def _fresh_cache():
    pl._CACHE.clear()
    yield
    pl._CACHE.clear()


# ------------------------------------------------------------------------------------------------ the header
def test_the_real_header_shape_is_read_one_instance_per_define_line(tmp_path):
    """MUTANT: make `_DEFINE_LINE` match only the first line (drop `re.M` / use `.search`)."""
    g = tmp_path / "x.gcode"
    g.write_bytes(b"; max_z_height: 21.86\n" + REAL_LINES + b"G1 X1 Y1 E1\n")
    found, z = pl.parse_header(g)
    assert z == 21.86 and [f["name"] for f in found] == ["d60_01.stl_id_0_copy_0", "d60_02.stl_id_1_copy_0"]
    assert found[0]["center"] == (74.8952, 82.4115) and len(found[0]["polygon"]) == 12 and found[1]["polygon"][0] == (21.5269, 189.176)


def test_only_the_first_megabytes_of_a_gcode_are_ever_read(tmp_path):
    """MUTANT: read the whole file (`f.read()`)."""
    g = tmp_path / "big.gcode"
    g.write_bytes(b"; max_z_height: 3\n" + REAL_LINES + b"G1 X1 Y1 E1\n" * 10 + b"\0" * (pl.HEAD_BYTES + 10)
                  + b"\nEXCLUDE_OBJECT_DEFINE NAME=late CENTER=1,1 POLYGON=[[0,0],[1,0],[1,1]]\n")
    found, _ = pl.parse_header(g)
    assert len(found) == 2


# ------------------------------------------------------------------------------------------------ the layout
def test_copies_are_placed_at_their_footprint_centres_scaled_to_the_model(tmp_path):
    """Model 20x10x5; copies are 10x5x2.5: scale 0.5 on all three. MUTANT: use the CENTER token's value instead of the
    polygon's bounding-box centre (the third copy is deliberately lopsided), or drop the scale cross-check."""
    src = box_stl(tmp_path / "Owl.stl")
    g = gcode_with(tmp_path / "Owl.gcode", [(50, 40, 10, 5), (80, 40, 10, 5), (110.5, 70, 10, 5)])
    r = pl.layout(g, src)
    assert r["available"] and r["scale"] == pytest.approx(0.5, abs=0.01) and r["height"] == 2.5
    assert [(i["x"], i["y"], i["rotation_deg"]) for i in r["instances"]] == [(50, 40, 0), (80, 40, 0), (110.5, 70, 0)]
    assert all(i["scale"] == pytest.approx(0.5, abs=0.01) and i["skipped"] is False and len(i["polygon"]) == 4
               for i in r["instances"])


def test_a_polygon_off_centre_from_its_center_token_is_placed_by_its_polygon(tmp_path):
    """The footprint's bounding-box centre is the contract, whatever CENTER says. MUTANT: place by CENTER."""
    src = box_stl(tmp_path / "Owl.stl")
    g = tmp_path / "Owl.gcode"
    g.write_text("; max_z_height: 2.5\n"
                 "EXCLUDE_OBJECT_DEFINE NAME=a_id_0_copy_0 CENTER=1,1 POLYGON=[[45,37.5],[55,37.5],[55,42.5],[45,42.5]]\n"
                 "EXCLUDE_OBJECT_DEFINE NAME=a_id_1_copy_0 CENTER=1,1 POLYGON=[[75,37.5],[85,37.5],[85,42.5],[75,42.5]]\n")
    r = pl.layout(g, src)
    assert [(i["x"], i["y"]) for i in r["instances"]] == [(50, 40), (80, 40)]


def test_a_copy_turned_a_quarter_is_given_the_quarter_turn(tmp_path):
    """The model is longer in x; one copy is longer in y. MUTANT: return 0 for every copy."""
    src = box_stl(tmp_path / "Owl.stl")
    g = gcode_with(tmp_path / "Owl.gcode", [(50, 40, 5, 10), (80, 40, 5, 10)])
    r = pl.layout(g, src)
    assert r["available"] and {i["rotation_deg"] for i in r["instances"]} <= {90, 270} and r["instances"][0]["rotation_deg"] != 0


def test_the_rotation_follows_the_outline_not_just_the_box(tmp_path):
    """An L-shaped model: the box alone cannot tell 0 from 180, the outline can. MUTANT: choose by `rotation_by_bbox` only."""
    # an L (hull of an L is a right triangle-ish pentagon): vertices of a tall slab plus a foot
    pts = [(0, 0), (20, 0), (20, 4), (6, 4), (6, 20), (0, 20)]
    v = [(x, y, 0) for x, y in pts] + [(x, y, 5) for x, y in pts]
    n = len(pts)
    tris = []
    for i in range(1, n - 1):
        tris += [(0, i + 1, i), (n, n + i, n + i + 1)]
    for i in range(n):
        j = (i + 1) % n
        tris += [(i, j, n + j), (i, n + j, n + i)]
    b = bytearray(b"x" * 80 + struct.pack("<I", len(tris)))
    for t in tris:
        b += struct.pack("<12fH", 0, 0, 0, *[c for k in t for c in v[k]], 0)
    src = tmp_path / "L.stl"
    src.write_bytes(bytes(b))
    # the copy is the L turned 180 degrees, at scale 1 (hull of the turned L, around its own centre)
    turned = [(20 - x, 20 - y) for x, y in pts]
    g = tmp_path / "L.gcode"
    g.write_text("; max_z_height: 5\n" + "".join(
        f"EXCLUDE_OBJECT_DEFINE NAME=l_id_{k}_copy_0 CENTER=0,0 POLYGON=[{','.join(f'[{x + ox},{y}]' for x, y in turned)}]\n"
        for k, ox in enumerate((100, 140))))
    r = pl.layout(g, src)
    assert r["available"] and {i["rotation_deg"] for i in r["instances"]} == {180}


def test_the_links_confirmed_scale_wins_when_it_agrees_with_the_measurement(tmp_path):
    """A 3MF placed at 0.9 by its build transform: the viewer's mesh is 0.9 of the raw one. The link says 0.6 of the RAW
    model, so the viewer's mesh must be drawn at 0.6/0.9. MUTANT: return `link_scale` itself."""
    src = box_3mf(tmp_path / "Owl.3mf", build_scale=0.9)        # viewer's mesh: 18 x 9 x 4.5
    g = gcode_with(tmp_path / "Owl.gcode", [(50, 40, 12, 6), (80, 40, 12, 6)], height=3.0)    # raw 20x10x5 at 0.6
    r = pl.layout(g, src, 0.6, 5.0)
    assert r["available"] and r["scale"] == pytest.approx(0.6 / 0.9, abs=1e-4)
    # no link at all: the measurement alone finds the same number
    pl._CACHE.clear()
    assert pl.layout(g, src)["scale"] == pytest.approx(0.6 / 0.9, abs=0.01)
    # copies a little wider than 60% (the polygon is an outline with a margin): the link's own scale is the answer, exactly
    g2 = gcode_with(tmp_path / "Owl2.gcode", [(50, 40, 12.2, 6.1), (80, 40, 12.2, 6.1)], height=3.0)
    exact = pl.layout(g2, src, 0.6, 5.0)["scale"]
    assert exact == pytest.approx(0.6 / 0.9, abs=1e-4)
    assert pl.layout(g2, src)["scale"] != pytest.approx(0.6 / 0.9, abs=1e-4)


def test_a_scale_the_footprint_and_height_disagree_about_is_refused_not_guessed(tmp_path):
    """MUTANT: delete the height check in `_fit` (the footprint alone would pass)."""
    src = box_stl(tmp_path / "Owl.stl")                           # 20x10x5
    g = gcode_with(tmp_path / "Owl.gcode", [(50, 40, 10, 5), (80, 40, 10, 5)], height=4.0)    # footprint 0.5, height 0.8
    r = pl.layout(g, src)
    assert r["available"] is False and "height" in r["why"]


def test_a_different_shaped_model_is_refused_in_words(tmp_path):
    """MUTANT: delete the footprint-proportion check (`agree` over the two ratios)."""
    src = box_stl(tmp_path / "Owl.stl", 20, 10, 5)
    g = gcode_with(tmp_path / "Owl.gcode", [(50, 40, 10, 10), (80, 40, 10, 10)], height=2.5)   # square copies of a 2:1 model
    r = pl.layout(g, src)
    assert r["available"] is False and r["why"].endswith(".") and "guess" in r["why"]


def test_one_object_is_not_a_plate(tmp_path):
    """MUTANT: lower PLATE_MIN to 1."""
    r = pl.layout(gcode_with(tmp_path / "a.gcode", [(50, 40, 10, 5)]), box_stl(tmp_path / "a.stl"))
    assert r == {"available": False, "why": pl.NO_COPIES}


def test_a_model_that_already_holds_every_copy_is_left_alone(tmp_path):
    """The viewer then draws the 3MF as it is. MUTANT: delete the `source_object_count` branch in `layout`."""
    src = box_3mf(tmp_path / "Plate.3mf", names=("Owl", "Owl2", "Owl3"))
    g = gcode_with(tmp_path / "Plate.gcode", [(50, 40, 10, 5), (80, 40, 10, 5), (110, 40, 10, 5)])
    assert pl.layout(g, src) == {"available": False, "why": "The model already holds every copy in place."}


def test_an_unreadable_gcode_or_missing_model_says_so(tmp_path):
    """MUTANT: let `_ident` raise instead of returning None."""
    g = gcode_with(tmp_path / "a.gcode", [(50, 40, 10, 5), (80, 40, 10, 5)])
    assert pl.layout(tmp_path / "gone.gcode", box_stl(tmp_path / "a.stl"))["why"] == pl.NOT_KEPT
    assert pl.layout(g, tmp_path / "gone.stl")["why"] == pl.NO_MODEL
    (tmp_path / "bad.3mf").write_bytes(b"not a zip")
    bad = pl.layout(g, tmp_path / "bad.3mf")
    assert bad["available"] is False and bad["why"]


def test_the_layout_is_cached_by_file_identity(tmp_path, monkeypatch):
    """A repeat ask re-reads nothing; an edited G-code is read again. MUTANT: drop the `_CACHE` lookup, or leave mtime out
    of `_ident`."""
    src = box_stl(tmp_path / "Owl.stl")
    g = gcode_with(tmp_path / "Owl.gcode", [(50, 40, 10, 5), (80, 40, 10, 5)])
    calls = []
    real = pl.parse_header
    monkeypatch.setattr(pl, "parse_header", lambda p: (calls.append(p), real(p))[1])
    first = pl.layout(g, src)
    n = len(calls)
    assert pl.layout(g, src) is first and len(calls) == n
    gcode_with(g, [(50, 40, 10, 5), (80, 40, 10, 5), (110, 40, 10, 5)])
    import os
    os.utime(g, ns=(1, 1_000_000_000_000))
    assert len(pl.layout(g, src)["instances"]) == 3


# ------------------------------------------------------------------------------------------------ skipped
def _res(names):
    return {"available": True, "scale": 1.0, "height": 1.0, "instances": [
        {"name": n, "x": 0, "y": 0, "rotation_deg": 0, "scale": 1.0, "skipped": False, "polygon": []} for n in names]}


def test_a_skipped_name_marks_that_copy_and_only_that_copy():
    """Klipper upper-cases the names it reports. MUTANT: compare case-sensitively, or mark by `object_key` alone (the two
    copies below would both go)."""
    r = _res(["d60_09.stl_id_8_copy_0", "d60_10.stl_id_9_copy_0", "bun_id_0_copy_0", "bun_id_0_copy_1"])
    out = pl.mark_skipped(r, ["D60_09.STL_ID_8_COPY_0", "BUN_ID_0_COPY_1"])
    assert [i["skipped"] for i in out["instances"]] == [True, False, False, True]
    assert all(i["skipped"] is False for i in r["instances"])         # the cached answer is never changed


def test_a_name_shared_by_several_copies_is_not_guessed():
    """MUTANT: drop the uniqueness test in `mark_skipped`."""
    out = pl.mark_skipped(_res(["bun_id_0_copy_0", "bun_id_0_copy_1"]), ["BUN"])
    assert [i["skipped"] for i in out["instances"]] == [False, False]


# ------------------------------------------------------------------------------------------------ the route
def gcode_bytes(copies, height=2.5) -> bytes:
    p = Path("/tmp") / "never"
    lines = [f"; max_z_height: {height}\n"]
    for i, (cx, cy, w, h) in enumerate(copies):
        poly = ",".join(f"[{x},{y}]" for x, y in rect(cx, cy, w, h))
        lines.append(f"EXCLUDE_OBJECT_DEFINE NAME=Owl_id_{i}_copy_0 CENTER={cx},{cy} POLYGON=[{poly}]\n")
    return "".join(lines).encode() + b"G1 X1 Y1 E1\n" * 20 + b"; CONFIG_BLOCK_START\n; layer_height = 0.2\n; CONFIG_BLOCK_END\n"


async def kept_print(hub, name="Owl.gcode", copies=((50, 40, 10, 5), (80, 40, 10, 5)), model=True):
    if model:
        box_3mf(hub.folder / "Owl.3mf")
    drv = Moon("u1", {name: gcode_bytes(list(copies))}, job=name)
    attach(hub, "u1", drv)
    a_print(hub, "u1", name)
    hub.pf.want("u1", name)
    await settle(hub.pf)
    return drv


async def test_the_route_returns_every_copy_with_the_contract_shape(hub):
    """MUTANT: delete the `add_get("/v1/print-files/plate", ...)` line."""
    drv = await kept_print(hub)
    r = await hub.get("/v1/print-files/plate?printer=u1&file=Owl.gcode", headers=hub.h)
    body = await r.json()
    assert r.status == 200 and body["available"] is True
    assert set(body) == {"available", "scale", "height", "source", "instances"}
    assert body["source"]["name"] and body["source"]["path"].endswith("Owl.3mf")
    assert set(body["instances"][0]) == {"name", "x", "y", "rotation_deg", "scale", "skipped", "polygon"}
    assert [(i["x"], i["y"]) for i in body["instances"]] == [(50, 40), (80, 40)]
    assert not [c for c in drv.calls if c not in ("list_files", "fetch_file")]       # nothing but reads reached the printer


async def test_the_route_marks_what_the_printer_has_skipped_in_this_print(hub, monkeypatch):
    """Only the printer's CURRENT job counts. MUTANT: drop the `job.get("file") == file` test."""
    await kept_print(hub)
    state = {"state": "printing", "job": {"file": "Owl.gcode", "objects": {"skipped_names": ["OWL_ID_1_COPY_0"]}}}

    async def printer(pid, **kw):
        return state
    monkeypatch.setattr(hub.mgr, "printer", printer)
    body = await (await hub.get("/v1/print-files/plate?printer=u1&file=Owl.gcode", headers=hub.h)).json()
    assert [i["skipped"] for i in body["instances"]] == [False, True]
    state["job"]["file"] = "Other.gcode"                          # a different file is printing: no marks on this one
    body = await (await hub.get("/v1/print-files/plate?printer=u1&file=Owl.gcode", headers=hub.h)).json()
    assert [i["skipped"] for i in body["instances"]] == [False, False]


async def test_a_print_with_no_linked_model_is_available_false_with_a_sentence(hub):
    """MUTANT: return 404 for it."""
    await kept_print(hub, model=False)
    r = await hub.get("/v1/print-files/plate?printer=u1&file=Owl.gcode", headers=hub.h)
    body = await r.json()
    assert r.status == 200 and body["available"] is False and "model" in body["why"]


async def test_an_unknown_printer_or_print_is_404_and_a_missing_one_needs_auth(hub):
    """MUTANT: answer 200 available:false for an unknown printer."""
    assert (await hub.get("/v1/print-files/plate?printer=nope&file=a.gcode", headers=hub.h)).status == 404
    assert (await hub.get("/v1/print-files/plate?printer=u1&file=never-seen.gcode", headers=hub.h)).status == 404
    assert (await hub.get("/v1/print-files/plate?printer=u1&file=Owl.gcode")).status == 401


async def test_the_route_works_through_the_relay_tunnel_like_its_siblings(hub):
    """The relay hands the SAME route table every request. MUTANT: register the route on a second app, not `build_app`'s."""
    await kept_print(hub)
    status, body = await call_route(hub.server.app, "peer", "GET", "/v1/print-files/plate",
                                    {"printer": "u1", "file": "Owl.gcode"}, None)
    assert status == 200 and body["available"] is True and len(body["instances"]) == 2
