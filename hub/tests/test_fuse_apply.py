"""Fusing the loose pieces and writing the new 3MF: `fuse/apply.py`, `fuse/bridge.py`, `fuse/kernel.py`.

THE RULES THESE TESTS PIN (each names the MUTATION that must turn it red):
  * THE UNION IS WITHIN A COLOUR AND NEVER ACROSS ONE: two colours in, two fused pieces out, each carrying its own
    extruder, and the third colour's piece untouched (mutation: key every body "all" so colours pool);
  * a negative part (the keyring hole) is carried over untouched (mutation: drop non-fused components);
  * every component has a part and every part a component, in the same order (mutation: skip the settings edit);
  * a fuse that fails falls back to compensation, and the contour figure and the hole figure are written TOGETHER
    (mutation: drop the hole line);
  * a union that joins nothing is a failure, not a success (mutation: drop the solids_out < solids_in test);
  * a painted piece is left alone (mutation: ignore .painted);
  * the original file is never written (mutation: write to src);
  * a model that needs nothing gets no file;
  * identical objects share ONE fused mesh;
  * (real kernel) six boxes a hair apart come out as ONE solid whose volume is at least the boxes', and the result no
    longer reads as at risk.
"""
import hashlib
import json
import re
import subprocess
import sys
import zipfile

import pytest

if sys.platform == "win32":
    pytest.skip("The design tools are only built for Apple-silicon Macs (Windows: slice W7)", allow_module_level=True)

from fuse_helpers import box, diamond, row_of_boxes, write_bambu_3mf, write_plain_3mf
from printerpilot_hub.fuse import apply, bridge, detect, pieces


def fake_kernel(record=None, join=True):
    """A stand-in for the CAD kernel: returns each body's bounding box as its 'fused' mesh."""
    def run(request):
        out = []
        for b in request["bodies"]:
            if record is not None:
                record.append(b)
            vs = [v for m in b["meshes"] for v in m["v"]]
            lo = [min(v[i] for v in vs) for i in range(3)]
            hi = [max(v[i] for v in vs) for i in range(3)]
            v, t = box(*lo, *hi)
            n = len(b["meshes"])
            out.append({"id": b["id"], "ok": True, "solids_in": n, "solids_out": 1 if join else n, "volume_in": 1.0,
                        "volume_out": 1.0, "v": [list(x) for x in v], "f": [list(x) for x in t]})
        return {"ok": True, "bodies": out}
    return run


def failing_kernel(request):
    return {"ok": True, "bodies": [{"id": b["id"], "ok": False, "error": "ValueError: piece 0 would not close"} for b in request["bodies"]]}


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def three_colour(tmp_path, **kw):
    parts = ([{"mesh": m, "extruder": 9, "name": f"px{i}"} for i, m in enumerate(row_of_boxes(6, gap=0.3))]
             + [{"mesh": m, "extruder": 5, "name": f"hl{i}"} for i, m in enumerate(row_of_boxes(6, gap=0.3, y0=30))]
             + [{"mesh": box(0, 60, -3, 40, 70, 0), "extruder": 2, "name": "slab"},
                {"mesh": box(1, 61, -4, 3, 63, 1), "extruder": 2, "subtype": "negative_part", "name": "hole"}])
    return write_bambu_3mf(tmp_path / "m.3mf", [{"id": "10", "name": "toy", "parts": parts}], **kw)


def read(p):
    return pieces.read_layout(p)


@pytest.fixture(scope="module")
def tc(tmp_path_factory):
    """The three-colour model, read and measured ONCE: measuring is the slow part and no test below changes the file."""
    d = tmp_path_factory.mktemp("tc")
    src = three_colour(d)
    lay = read(src)
    return src, lay, detect.inspect(lay)


def run(tc, dst, kernel):
    src, lay, rep = tc
    return apply.fuse_file(src, dst, layout=lay, report=rep, kernel=kernel)


def test_the_union_is_within_each_colour_and_never_across(tmp_path, tc):
    src, dst = tc[0], tmp_path / "out.3mf"
    rec = []
    out = run(tc, dst, fake_kernel(rec))
    assert out.changed and out.objects[0].method == "fused"
    assert len(rec) == 2                                    # one request body per colour
    ys = sorted({round(min(v[1] for m in b["meshes"] for v in m["v"])) for b in rec})   # bridges reach a hair past
    assert ys == [0, 30]                                # each body holds only its own colour's pieces
    assert all(len(b["meshes"]) >= 6 for b in rec)
    o = read(dst).objects[0]
    printable = [p for p in o.pieces if p.printable]
    assert sorted(p.body for p in printable) == ["extruder 2", "extruder 5", "extruder 9"]     # three colours in, three out


def test_a_negative_part_is_carried_over_untouched(tmp_path, tc):
    src, dst = tc[0], tmp_path / "out.3mf"
    run(tc, dst, fake_kernel())
    ps = read(dst).objects[0].pieces
    hole = [p for p in ps if not p.printable]
    assert len(hole) == 1 and hole[0].bbox == ((1, 61, -4), (3, 63, 1))


def test_every_component_has_a_part_and_every_part_a_component(tmp_path, tc):
    src, dst = tc[0], tmp_path / "out.3mf"
    run(tc, dst, fake_kernel())
    with zipfile.ZipFile(dst) as z:
        model = z.read("3D/3dmodel.model").decode()
        cfg = z.read("Metadata/model_settings.config").decode()
    block = re.search(r'<object id="10".*?</object>', model, re.S).group(0)
    comp_ids = re.findall(r'<component[^>]*objectid="(\d+)"', block)
    part_ids = re.findall(r'<part id="(\d+)"', cfg)
    assert comp_ids == part_ids and len(comp_ids) == 4          # slab, hole and the two fused colours
    assert 'key="extruder" value="9"' in cfg and 'key="extruder" value="5"' in cfg


def test_a_new_mesh_is_defined_before_the_object_that_uses_it(tmp_path, tc):
    src, dst = tc[0], tmp_path / "out.3mf"
    run(tc, dst, fake_kernel())
    with zipfile.ZipFile(dst) as z:
        model = z.read("3D/3dmodel.model").decode()
    first_use = model.index('<object id="10"')
    new_ids = [m for m in re.findall(r'<object id="(\d+)"[^>]*>\s*<mesh>', model)]
    assert new_ids and all(model.index(f'<object id="{i}"') < first_use for i in new_ids)


def test_a_failed_fuse_falls_back_and_writes_both_compensation_figures_together(tmp_path, tc):
    src, dst = tc[0], tmp_path / "out.3mf"
    out = run(tc, dst, failing_kernel)
    o = out.objects[0]
    assert o.method == "compensation" and "would not close" in o.reason
    with zipfile.ZipFile(dst) as z:
        cfg = z.read("Metadata/model_settings.config").decode()
        z_model = z.read("3D/3dmodel.model").decode()
    blk = re.search(r'<object id="10">.*?</object>', cfg, re.S).group(0)
    assert 'key="xy_contour_compensation" value="0.2"' in blk and 'key="xy_hole_compensation" value="0"' in blk
    assert z_model.count("<component ") == 14                   # no geometry was changed


def test_a_union_that_joins_nothing_is_a_failure(tmp_path, tc):
    src, dst = tc[0], tmp_path / "out.3mf"
    out = run(tc, dst, fake_kernel(join=False))
    assert out.objects[0].method == "compensation" and "did not join" in out.objects[0].reason


def test_no_kernel_installed_is_said_not_swallowed(tmp_path, tc):
    def gone(request):
        raise apply.FuseError("the design engine is not installed on this hub")
    out = run(tc, tmp_path / "o.3mf", gone)
    assert out.objects[0].method == "compensation" and "not installed" in out.objects[0].reason


def test_a_painted_piece_is_left_alone(tmp_path):
    src = three_colour(tmp_path)
    with zipfile.ZipFile(src) as z:
        files = {n: z.read(n) for n in z.namelist()}
    m = files["3D/Objects/object_1.model"].decode()
    m = m.replace('<triangle v1="0" v2="2" v3="1"/>', '<triangle v1="0" v2="2" v3="1" paint_color="4"/>', 1)
    files["3D/Objects/object_1.model"] = m.encode()
    with zipfile.ZipFile(src, "w") as z:
        for n, d in files.items():
            z.writestr(n, d)
    rec = []
    out = apply.fuse_file(src, tmp_path / "o.3mf", kernel=fake_kernel(rec))
    assert out.objects[0].skipped_painted >= 1
    nine = [b for b in rec if round(min(v[1] for m_ in b["meshes"] for v in m_["v"])) == 0][0]
    assert len(nine["meshes"]) < 6 + 5                         # 5 unpainted pieces, 4 or 5 bridges: the painted piece is not in


def test_the_original_is_never_written(tmp_path, tc):
    src = tc[0]
    before = sha(src)
    run(tc, tmp_path / "o.3mf", fake_kernel())
    run(tc, tmp_path / "o2.3mf", failing_kernel)
    assert sha(src) == before


def test_a_model_that_needs_nothing_gets_no_file(tmp_path):
    src = write_bambu_3mf(tmp_path / "m.3mf", [{"id": "10", "parts": [{"mesh": m, "extruder": 9} for m in row_of_boxes(3, gap=0.3)]}])
    out = apply.fuse_file(src, tmp_path / "o.3mf", kernel=fake_kernel())
    assert not out.changed and out.dst is None and not (tmp_path / "o.3mf").exists()


def test_identical_objects_share_one_fused_mesh(tmp_path):
    parts = [{"mesh": m, "extruder": 9} for m in row_of_boxes(6, gap=0.3)]
    src = write_bambu_3mf(tmp_path / "m.3mf", [{"id": "10", "name": "a", "parts": parts}, {"id": "11", "name": "a", "parts": parts}])
    rec = []
    apply.fuse_file(src, tmp_path / "o.3mf", kernel=fake_kernel(rec))
    assert len(rec) == 1
    with zipfile.ZipFile(tmp_path / "o.3mf") as z:
        model = z.read("3D/3dmodel.model").decode()
    fused = re.findall(r'<object id="(\d+)"[^>]*>\s*<mesh>', model)
    assert len(fused) == 1
    assert model.count(f'objectid="{fused[0]}"') == 2          # both objects point at it


def test_every_copy_has_its_own_settings_cleaned_up(tmp_path):
    """Copies are separate objects with their OWN part ids. The second copy's settings must list exactly its components,
    in order, with no duplicate id, the old fused parts gone and the new one present (the reviewer's BLOCK)."""
    def parts():
        return ([{"mesh": m, "extruder": 9} for m in row_of_boxes(6, gap=0.3)]
                + [{"mesh": box(0, 20, -3, 30, 30, 0), "extruder": 2}])
    src = write_bambu_3mf(tmp_path / "m.3mf", [{"id": "10", "name": "a", "parts": parts()}, {"id": "11", "name": "a", "parts": parts()}])
    apply.fuse_file(src, tmp_path / "o.3mf", kernel=fake_kernel())
    with zipfile.ZipFile(tmp_path / "o.3mf") as z:
        model = z.read("3D/3dmodel.model").decode()
        cfg = z.read("Metadata/model_settings.config").decode()
    for oid in ("10", "11"):
        comp_ids = re.findall(r'<component[^>]*objectid="(\d+)"', re.search(rf'<object id="{oid}".*?</object>', model, re.S).group(0))
        blk = re.search(rf'<object id="{oid}">.*?</object>', cfg, re.S).group(0)
        part_ids = re.findall(r'<part id="(\d+)"', blk)
        assert part_ids == comp_ids and len(set(part_ids)) == len(part_ids) == 2, (oid, comp_ids, part_ids)
        assert 'key="extruder" value="9"' in blk and 'key="extruder" value="2"' in blk


def test_a_one_mesh_object_keeps_the_shells_that_stay(tmp_path):
    shells = row_of_boxes(7, gap=0.3) + [box(100, 0, 0, 104, 4, 1)]       # seven touching, one far away
    src = write_plain_3mf(tmp_path / "p.3mf", [shells])
    out = apply.fuse_file(src, tmp_path / "o.3mf", kernel=fake_kernel())
    assert out.objects[0].method == "fused"
    lay = read(tmp_path / "o.3mf")
    assert sorted(len(p.tris) for p in lay.objects[0].pieces if p.printable) == [12, 12]    # the far box + the fused mesh (a fake box)


def test_a_non_3mf_is_refused_in_words(tmp_path):
    p = tmp_path / "x.stl"
    p.write_bytes(b"x")
    with pytest.raises(apply.FuseError) as e:
        apply.fuse_file(p, tmp_path / "o.3mf", kernel=fake_kernel())
    assert "3MF" in e.value.reason


# ------------------------------------------------------------------------------------------------ the bridge
def _pc(v, t):
    p = pieces.Piece(0, "", v, t, None, "all", True, False)
    p.bbox = (tuple(min(x[i] for x in v) for i in range(3)), tuple(max(x[i] for x in v) for i in range(3)))
    return p


def test_a_corner_meeting_gets_a_full_neck_and_an_edge_meeting_only_a_hair():
    from printerpilot_hub.fuse import contact
    d1, d2 = _pc(*diamond(0, 0, 3, 0, 1)), _pc(*diamond(0, 6.4, 3, 0, 1))              # tip to tip, 0.4 apart
    zone = contact.near_zone(d1, d2, 0.5, 0.1, 0.1)
    poly, width = bridge.outline(zone, 1.0)
    xs = [p[0] for p in poly]
    assert width <= bridge.POINT_MM and max(xs) - min(xs) >= bridge.NECK_MM * 0.95       # at least a line of plastic across
    a, b = _pc(*box(0, 0, 0, 4, 4, 1)), _pc(*box(4.3, 0, 0, 8.3, 4, 1))
    poly2, width2 = bridge.outline(contact.near_zone(a, b, 0.5, 0.1, 0.1), 1.0)
    assert width2 > bridge.POINT_MM
    assert max(p[0] for p in poly2) - min(p[0] for p in poly2) < bridge.NECK_MM * 0.8      # the gap and a hair, not a full neck


def test_a_bridge_stops_short_of_the_pieces_top_and_bottom():
    v, t = bridge.between([(0, 0, 0.5), (1, 0, 0.5), (0, 1, 0.5)], 0.0, 1.0, 1.0)
    zs = sorted({p[2] for p in v})
    assert 0.0 < zs[0] < 0.1 and 0.9 < zs[-1] < 1.0               # strictly inside: no face coincides with a piece's


# ------------------------------------------------------------------------------------------------ the real kernel
def _installed_kernel() -> str | None:
    """This machine's kernel interpreter, looked up now, BEFORE a test's own empty data folder hides an installed pack."""
    try:
        py = apply.kernel_python()
        r = subprocess.run([py, "-c", "import OCP"], capture_output=True, timeout=60)
    except (apply.FuseError, OSError, subprocess.TimeoutExpired):
        return None
    return py if r.returncode == 0 else None


KERNEL_PY = _installed_kernel()


@pytest.fixture
def the_installed_kernel(monkeypatch):
    monkeypatch.setattr(apply, "kernel_python", lambda: KERNEL_PY)


def needs_kernel(test):
    skip = pytest.mark.skipif(KERNEL_PY is None, reason="the CAD kernel (OCP) is not installed here")
    return skip(pytest.mark.usefixtures("the_installed_kernel")(test))


@needs_kernel
def test_real_kernel_six_boxes_a_hair_apart_become_one_solid(tmp_path):
    parts = [{"mesh": m, "extruder": 9} for m in row_of_boxes(6, gap=0.3)] + [{"mesh": box(0, 20, -3, 30, 30, 0), "extruder": 2}]
    src = write_bambu_3mf(tmp_path / "m.3mf", [{"id": "10", "name": "toy", "parts": parts}])
    out = apply.fuse_file(src, tmp_path / "o.3mf")
    assert out.objects[0].method == "fused", out.objects[0].reason
    b = out.objects[0].bodies[0]
    assert b.solids_after == 1 and b.bridges == 5
    lay = read(tmp_path / "o.3mf")
    assert not detect.inspect(lay).at_risk                                 # the fused piece is one piece
    fused = [p for p in lay.objects[0].pieces if p.body == "extruder 9"]
    assert len(fused) == 1
    from printerpilot_hub.fuse import contact
    vol = abs(contact._signed_volume(fused[0]))
    assert vol >= 6 * 4 * 4 * 1.0 * 0.98                                   # at least the six boxes' plastic
    assert vol <= 6 * 4 * 4 * 1.0 + 5 * 0.6 * 4 * 1.0 + 1                 # and not much more than boxes + the bridges
    assert any(p.body == "extruder 2" for p in lay.objects[0].pieces)      # the other colour is still there


@needs_kernel
def test_real_kernel_refuses_an_open_mesh_in_words(tmp_path):
    v, t = box(0, 0, 0, 4, 4, 1)
    r = apply.run_kernel({"bodies": [{"id": "x", "meshes": [{"v": [list(p) for p in v], "f": [list(x) for x in t[:-2]]}]}]})
    assert r["bodies"][0]["ok"] is False and "closed" in r["bodies"][0]["error"] or "solid" in r["bodies"][0]["error"]
