"""Every slice labels its objects, every object has a readable name, and the A1 can at least SHOW its plate.

See ``slicer/object_labels.py``, ``object_names.py`` and the A1 half in ``drivers/bambu_3mf.py`` / ``drivers/bambu.py``.

The fixture ``orca_a1_three_cubes_labelled.gcode`` is a REAL OrcaSlicer 2.4.2 slice for the Bambu Lab A1 (three 20 mm
cubes, labels forced on by this branch), cut to its header and first two layers: it carries Orca's own
``; model label id: 14,25,36`` and ``; start printing object, unique label id: N`` markers.
"""
import asyncio
import json
import os
import re
import struct
import zipfile
from pathlib import Path

import pytest

from printerpilot_hub import object_names
from printerpilot_hub.drivers import bambu, bambu_3mf
from printerpilot_hub.drivers.base import BadArgs, Unsupported
from printerpilot_hub.drivers.moonraker import map_objects
from printerpilot_hub.slicer import object_labels, runner
from printerpilot_hub.slicer.profiles import ProfileStore, default_root, has_vendor

from slicer_helpers import make_cube, make_fake_orca, make_profiles, pillar_gcode

FIXTURES = Path(__file__).parent / "fixtures"
A1_GCODE = FIXTURES / "orca_a1_three_cubes_labelled.gcode"

REAL = {
    "sv08": ("Sovol", "Sovol SV08 MAX 0.4 nozzle", "0.20mm Standard @Sovol SV08 MAX 0.4 nozzle",
             "Generic PLA @Sovol SV08 MAX"),
    "u1": ("Snapmaker", "Snapmaker U1 (0.4 nozzle)", "0.20 Standard @Snapmaker U1 (0.4 nozzle)", "Snapmaker PLA @U1"),
    "a1": ("BBL", "Bambu Lab A1 0.4 nozzle", "0.20mm Standard @BBL A1", "Bambu PLA Basic @BBL A1"),
}
needs_profiles = pytest.mark.skipif(not has_vendor(default_root(), "Snapmaker"),
                                    reason="needs OrcaSlicer's bundled profiles (measured on 2.4.2)")
ORCA = runner.orca_binary()
needs_orca = pytest.mark.skipif(
    not (os.path.isfile(ORCA) and os.access(ORCA, os.X_OK) and has_vendor(default_root(), "Sovol")),
    reason="needs the real OrcaSlicer app and its bundled profiles (measured on 2.4.2, re-run on 2.5.1)")


# ------------------------------------------------------------------------------------------ 1. forced on
def _presets(key):
    store = ProfileStore()
    v, m, p, f = REAL[key]
    return store, store.resolve(v, "machine", m), store.resolve(v, "process", p), store.resolve(v, "filament", f)


@needs_profiles
@pytest.mark.parametrize("key,exclude", [("sv08", True), ("u1", True), ("a1", False)])
def test_every_printers_slice_has_labels_forced_on(tmp_path, key, exclude):
    store, m, p, f = _presets(key)
    _files, proc, _fil, routes = runner.build_preset_files(m, p, [f], {}, store, tmp_path)
    written = json.loads(proc.read_text())
    assert written["gcode_label_objects"] == "1"
    if exclude:
        assert written["exclude_object"] == "1"      # Klipper needs the DEFINE header, and the U1 preset alone had it
    else:
        assert "exclude_object" not in written       # a Bambu is not Klipper; Orca ignores the key there anyway
    assert routes == {}, "a forced key is not one of the customer's overrides"


@needs_profiles
def test_the_u1_and_a1_presets_do_not_carry_the_label_key(tmp_path):
    """So a 3MF project's embedded value would decide it (runner.py: a key the preset files do not carry keeps the
    3MF's value). Orca's own default is on; the forcing is what stops a project turning it off."""
    for key in ("u1", "a1"):
        _s, _m, p, _f = _presets(key)
        assert p.settings.get("gcode_label_objects") in (None, "0"), key


@needs_profiles
def test_an_explicit_off_is_overruled_and_said_so(tmp_path):
    store, m, p, f = _presets("u1")
    notes: list[str] = []
    _files, proc, _fil, routes = runner.build_preset_files(
        m, p, [f], {"gcode_label_objects": "0", "exclude_object": "0"}, store, tmp_path, notes=notes)
    written = json.loads(proc.read_text())
    assert written["gcode_label_objects"] == "1" and written["exclude_object"] == "1"
    assert routes == {}
    assert any("object labels on" in n for n in notes)


def test_a_slice_with_labels_reports_them_and_no_override(tmp_path, monkeypatch):
    """Fake Orca (which writes labels the way the real 2.4.2 does when asked). The customer's override list and the
    override effects never mention the forced keys, even when he asked for them off."""
    root = make_profiles(tmp_path / "profiles")
    store = ProfileStore(root)
    fake = make_fake_orca(tmp_path / "fake-orca")
    monkeypatch.setenv("FAKE_ORCA_GCODE", str(pillar_gcode(tmp_path / "plate.gcode", wide=True)))
    monkeypatch.delenv("FAKE_ORCA_MODE", raising=False)
    m = store.resolve("Acme", "machine", "Acme A1 (0.4 nozzle)")
    p = store.resolve("Acme", "process", "0.20 Standard @A1")
    f = store.resolve("Acme", "filament", "Acme PLA")
    r = asyncio.run(runner.slice(make_cube(tmp_path / "cube.stl"), m, p, f, {"gcode_label_objects": "0"}, {},
                                 store=store, orca_path=str(fake), timeout_s=20))
    assert r.ok
    assert r.resolved_settings["gcode_label_objects"] == "1"
    assert "gcode_label_objects" not in r.override_effects
    assert r.object_labels["kind"] == "klipper" and r.object_labels["count"] == 1 and r.object_labels["expected"] == 1
    assert not any("did not take effect" in w for w in r.warnings)
    assert any("object labels on" in w for w in r.warnings)


def test_a_slice_without_labels_warns_and_still_succeeds(tmp_path, monkeypatch):
    root = make_profiles(tmp_path / "profiles")
    store = ProfileStore(root)
    fake = make_fake_orca(tmp_path / "fake-orca")
    monkeypatch.setenv("FAKE_ORCA_GCODE", str(pillar_gcode(tmp_path / "plate.gcode", wide=True)))
    monkeypatch.setenv("FAKE_ORCA_MODE", "no_labels")
    m = store.resolve("Acme", "machine", "Acme A1 (0.4 nozzle)")
    p = store.resolve("Acme", "process", "0.20 Standard @A1")
    f = store.resolve("Acme", "filament", "Acme PLA")
    r = asyncio.run(runner.slice(make_cube(tmp_path / "cube.stl"), m, p, f, {}, {}, store=store,
                                 orca_path=str(fake), timeout_s=20))
    assert r.ok, "a file without labels prints as well as ever: never a failed slice"
    assert r.object_labels["count"] == 0
    assert any("no object list" in w for w in r.warnings)


# ------------------------------------------------------------------------------------------ 4. the post-slice check
KLIPPER = {"gcode_flavor": "klipper"}
BAMBU = {"gcode_flavor": "marlin", "printer_model": "Bambu Lab A1"}


def _define(name, x, y, points=4):
    poly = ",".join(f"[{x + i * 0.001:.3f},{y:.3f}]" for i in range(points))
    return f"EXCLUDE_OBJECT_DEFINE NAME={name} CENTER={x},{y} POLYGON=[{poly}]\n"


def test_a_shortfall_of_labels_is_a_warning(tmp_path):
    g = tmp_path / "p.gcode"
    g.write_text(_define("a_id_0_copy_0", 10, 10) + _define("a_id_0_copy_1", 40, 10)
                 + "EXCLUDE_OBJECT_START NAME=a_id_0_copy_0\nEXCLUDE_OBJECT_START NAME=a_id_0_copy_1\n")
    c, w = object_labels.check_gcode(g, KLIPPER, expected=2)
    assert c.count == 2 and w == []
    c, w = object_labels.check_gcode(g, KLIPPER, expected=3)
    assert any("Only 2 of the 3" in s for s in w)


def test_a_defined_object_that_never_starts_is_called_out(tmp_path):
    g = tmp_path / "p.gcode"
    g.write_text(_define("a", 10, 10) + _define("b", 40, 10) + "EXCLUDE_OBJECT_START NAME=a\n")
    _c, w = object_labels.check_gcode(g, KLIPPER, expected=2)
    assert any("no start marker" in s for s in w)


def test_100_objects_with_8_kb_defines_are_all_counted(tmp_path):
    """Lots of objects. The longest DEFINE in a real file is 8,757 bytes (V8 macaroon); 100 of those is 870 KB of
    header, and Klipper/Moonraker have no line or count limit (object_labels docstring), so nothing may be lost."""
    g = tmp_path / "p.gcode"
    lines = [_define(f"Dragon.stl_id_{i}_copy_0", 15 + 45 * (i % 10), 15 + 45 * (i // 10), points=480)
             for i in range(100)]
    assert max(len(s) for s in lines) > 8000
    g.write_text("".join(lines) + "".join(f"EXCLUDE_OBJECT_START NAME=Dragon.stl_id_{i}_copy_0\n" for i in range(100)))
    c, w = object_labels.check_gcode(g, KLIPPER, expected=100)
    assert c.count == 100 and len(c.started) == 100 and w == []
    assert c.longest_define > 8000
    # and the names come out readable and numbered by plate position, front row first
    objs = [{"name": n.upper(), "center": [15 + 45 * (i % 10), 15 + 45 * (i // 10)]} for i, n in enumerate(c.defined)]
    out = object_names.annotate(objs)
    assert [o["label"] for o in out[:3]] == ["Dragon 1", "Dragon 2", "Dragon 3"]
    assert out[99]["number"] == 100 and len({o["number"] for o in out}) == 100


def test_a_huge_object_list_is_said_out_loud(tmp_path, monkeypatch):
    monkeypatch.setattr(object_labels, "HEADER_WARN_BYTES", 1000)
    g = tmp_path / "p.gcode"
    g.write_text("".join(_define(f"o{i}", 10 * i, 10, points=40) for i in range(5)))
    _c, w = object_labels.check_gcode(g, KLIPPER, expected=5)
    assert any("may not read every object" in s for s in w)


def test_bambu_labels_are_counted_and_more_than_64_cannot_be_skipped(tmp_path):
    c, w = object_labels.check_gcode(A1_GCODE, BAMBU, expected=3)
    assert c.kind == "bambu" and c.label_ids == [25, 14, 36] and c.header_ids == [14, 25, 36] and w == []
    big = tmp_path / "big.gcode"
    big.write_text("".join(f"; start printing object, unique label id: {i}\n" for i in range(70)))
    _c, w = object_labels.check_gcode(big, BAMBU, expected=70)
    assert any("up to 64" in s for s in w)


def test_expected_instances_reads_the_model(tmp_path):
    stl = make_cube(tmp_path / "c.stl")
    assert object_labels.expected_instances(stl, {}) == 1
    assert object_labels.expected_instances(stl, {"clone_objects": "3,2"}) == 5
    assert object_labels.expected_instances(stl, {"skip_objects": "1"}) is None
    p = tmp_path / "m.3mf"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("3D/3dmodel.model", '<model><build><item objectid="1"/><item objectid="2"/></build></model>')
    assert object_labels.expected_instances(p, {}) == 2
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("3D/3dmodel.model", "<model><build/></model>")
        z.writestr("Metadata/model_settings.config", "<config><plate><model_instance></model_instance>"
                   "<model_instance></model_instance></plate><plate><model_instance></model_instance></plate></config>")
    assert object_labels.expected_instances(p, {"plate": 1}) == 2
    assert object_labels.expected_instances(p, {"plate": 2}) == 1
    assert object_labels.expected_instances(p, {}) is None, "every plate of a multi-plate project: not said"


# ------------------------------------------------------------------------------------------ 2. label and number
@pytest.mark.parametrize("name,base", [
    ("Dragon.stl_id_2_copy_0", "Dragon"), ("Dragon_id_0_copy_3", "Dragon"), ("DRAGON.STL_ID_2_COPY_0", "Dragon"),
    ("BUN_ID_0_COPY_7", "Bun"), ("ID_3", "Object"), ("cube20.stl_2_id_1_copy_0", "cube20"),
    ("D60_01.STL_ID_0_COPY_0", "D60 01"), ("Pocket_Cat.3mf_id_0_copy_0", "Pocket Cat"),
    ("Borealis id:0 copy 2", "Borealis"), ("cube16.stl_1", "cube16"),
])
def test_base_names(name, base):
    assert object_names.base_name(name) == base


def test_copies_are_numbered_front_row_first_left_to_right():
    objs = [{"name": f"BUN_ID_0_COPY_{k}", "center": c} for k, c in enumerate(
        [[221.65, 229.6], [55.6498, 63.5998], [138.65, 63.6], [55.6, 146.6]])]
    out = object_names.annotate(objs)
    assert [(o["name"], o["label"], o["number"]) for o in out] == [
        ("BUN_ID_0_COPY_0", "Bun 4", 4), ("BUN_ID_0_COPY_1", "Bun 1", 1), ("BUN_ID_0_COPY_2", "Bun 2", 2),
        ("BUN_ID_0_COPY_3", "Bun 3", 3)]


def test_a_single_object_has_no_number_and_mixed_plates_number_per_name():
    out = object_names.annotate([
        {"name": "Dragon.stl_id_0_copy_0", "center": [10, 10]}, {"name": "Egg.stl_id_1_copy_0", "center": [50, 10]},
        {"name": "Dragon.stl_id_0_copy_1", "center": [90, 10]}, {"name": "ID_7", "center": [130, 10]}])
    assert [(o["label"], o["number"]) for o in out] == [("Dragon 1", 1), ("Egg", None), ("Dragon 2", 2),
                                                        ("Object", None)]
    assert [o["name"] for o in out][0] == "Dragon.stl_id_0_copy_0", "name is never changed"


def test_the_moonraker_objects_route_carries_label_and_number():
    st = json.loads((FIXTURES / "moonraker_sv08.json").read_text())
    status = st.get("result", {}).get("status", st) if isinstance(st, dict) else {}
    status = {"toolhead": {"axis_minimum": [0, 0], "axis_maximum": [500, 500]},
              "exclude_object": {"objects": [{"name": "D60_01.STL_ID_0_COPY_0", "center": [74.9, 82.4], "polygon": []},
                                             {"name": "BUN_ID_0_COPY_0", "center": [10, 10], "polygon": []},
                                             {"name": "BUN_ID_0_COPY_1", "center": [40, 10], "polygon": []}],
                                 "excluded_objects": [], "current_object": None}}
    objs = map_objects(status)["objects"]
    assert [(o["name"], o["label"], o["number"]) for o in objs] == [
        ("D60_01.STL_ID_0_COPY_0", "D60 01", None), ("BUN_ID_0_COPY_0", "Bun 1", 1), ("BUN_ID_0_COPY_1", "Bun 2", 2)]


# ------------------------------------------------------------------------------------------ 5. the A1
def test_a1_gcode_objects_are_read_with_their_label_ids_and_footprints():
    objs = bambu_3mf.read_objects(A1_GCODE)
    assert [(o.id, o.name) for o in objs] == [(14, "cube20.stl_1"), (25, "cube20.stl_2"), (36, "cube20.stl_3")]
    for o in objs:
        w, h = o.bbox[2] - o.bbox[0], o.bbox[3] - o.bbox[1]
        assert 19 < w < 21 and 19 < h < 21, (o.id, o.bbox)    # three 20 mm cubes


def test_the_a1_wrapper_writes_the_object_list_matching_the_gcode_ids(tmp_path):
    dest = tmp_path / "out.gcode.3mf"
    facts = bambu_3mf.wrap(A1_GCODE, dest)
    ids = object_labels.scan(A1_GCODE).header_ids
    with zipfile.ZipFile(dest) as z:
        info = z.read("Metadata/slice_info.config").decode()
        pj = json.loads(z.read("Metadata/plate_1.json"))
    written = [int(i) for i in re.findall(r'<object identify_id="(\d+)" name="[^"]+" skipped="false" />', info)]
    assert sorted(written) == ids == [14, 25, 36]
    assert '<metadata key="label_object_enabled" value="true"/>' in info
    assert sorted(o["id"] for o in pj["bbox_objects"]) == ids
    for o in pj["bbox_objects"]:                      # Bambu Studio's shape: id, name, bbox, area, layer_height
        assert set(o) == {"id", "name", "bbox", "area", "layer_height"} and len(o["bbox"]) == 4
    assert facts.layer_height == 0.2 and len(pj["bbox_all"]) == 4


def test_a_one_object_or_unlabelled_plate_is_not_marked_skippable(tmp_path):
    g = tmp_path / "one.gcode"
    g.write_text("; printing object solo.stl id:0 copy 0\n; start printing object, unique label id: 7\n"
                 "G1 X1 Y1\nG1 X5 Y5 E1\n; stop printing object, unique label id: 7\n")
    facts = bambu_3mf.wrap(g, tmp_path / "one.gcode.3mf")
    with zipfile.ZipFile(tmp_path / "one.gcode.3mf") as z:
        assert '"label_object_enabled" value="false"' in z.read("Metadata/slice_info.config").decode()
    assert not facts.skippable
    plain = tmp_path / "plain.gcode"
    plain.write_text("G1 X1 Y1 E1\n")
    bambu_3mf.wrap(plain, tmp_path / "plain.gcode.3mf")
    with zipfile.ZipFile(tmp_path / "plain.gcode.3mf") as z:
        assert "label_object_enabled" not in z.read("Metadata/slice_info.config").decode()
        assert "bbox_objects" not in json.loads(z.read("Metadata/plate_1.json"))


def test_a1_objects_parse_from_a_wrapped_project_and_a_bambu_studio_shaped_one(tmp_path):
    wrapped = tmp_path / "w.gcode.3mf"
    bambu_3mf.wrap(A1_GCODE, wrapped)
    objs = bambu_3mf.objects_from_project(wrapped)
    assert [o.id for o in objs] == [14, 25, 36] and all(o.bbox for o in objs)
    # Bambu Studio's own shape: slice_info objects + plate json boxes, and a plate G-code with NO labels at all.
    bs = tmp_path / "bs.gcode.3mf"
    with zipfile.ZipFile(bs, "w") as z:
        z.writestr("Metadata/slice_info.config",
                   '<config><plate><metadata key="index" value="1"/>'
                   '<object identify_id="206" name="Dragon.stl" skipped="false" />'
                   '<object identify_id="207" name="Dragon.stl" skipped="false" /></plate></config>')
        z.writestr("Metadata/plate_1.json", json.dumps({"bbox_objects": [
            {"id": 206, "name": "Dragon.stl", "bbox": [10, 10, 30, 30]},
            {"id": 207, "name": "Dragon.stl", "bbox": [50, 10, 70, 30]}]}))
        z.writestr("Metadata/plate_1.gcode", "G1 X1 Y1 E1\n")
    objs = bambu_3mf.objects_from_project(bs)
    assert [(o.id, o.name, o.bbox) for o in objs] == [(206, "Dragon.stl", [10.0, 10.0, 30.0, 30.0]),
                                                      (207, "Dragon.stl", [50.0, 10.0, 70.0, 30.0])]
    # and the plain G-code the hub keeps for its own prints
    assert [o.id for o in bambu_3mf.objects_from_project(A1_GCODE)] == [14, 25, 36]


def test_the_a1_objects_map_has_the_moonraker_shape_and_reads_s_obj(tmp_path):
    objs = bambu_3mf.read_objects(A1_GCODE)
    out = bambu.objects_map(objs, {"s_obj": [25, 999]}, "A1")
    assert out["bed"] == {"width": 256.0, "height": 256.0} and out["current_object"] is None
    assert out["excluded"] == ["25"], "a stale id the plate does not have is not a skip"
    assert [o["name"] for o in out["objects"]] == ["14", "25", "36"]
    assert sorted(o["label"] for o in out["objects"]) == ["cube20", "cube20", "cube20"] or \
        all(o["label"].startswith("cube20") for o in out["objects"])
    assert all(len(o["polygon"]) == 5 and len(o["center"]) == 2 for o in out["objects"])
    assert out["skippable"] is True      # switched (bambu.SKIP_ENABLED); the 64 cap is tested in test_bambu_skip


def test_the_driver_serves_the_map_read_only_from_the_kept_file(tmp_path):
    d = bambu.BambuDriver({"id": "a1", "model": "A1"}, "127.0.0.1", {"serial": "X", "access_code": "Y"})
    d._state.update({"subtask_name": "cubes", "gcode_file": "/data/Metadata/plate_1.gcode", "s_obj": []})
    wrapped = tmp_path / "cubes.gcode.3mf"
    bambu_3mf.wrap(A1_GCODE, wrapped)
    out = asyncio.run(d.print_objects(job_file=wrapped))
    assert len(out["objects"]) == 3
    with pytest.raises(Unsupported):
        asyncio.run(d.print_objects(job_file=None))
    plain = tmp_path / "plain.gcode"
    plain.write_text("G1 X1 Y1 E1\n")
    with pytest.raises(Unsupported) as e:
        asyncio.run(d.print_objects(job_file=plain))
    assert "no object labels" in e.value.fix


def test_the_skip_command_is_bambu_studios_shape():
    assert bambu.skip_objects_payload(["206", "207", "206"]) == {
        "print": {"sequence_id": "0", "command": "skip_objects", "obj_list": [206, 207]}}
    for bad in ([], ["abc"], "206", [True], [str(i) for i in range(65)]):
        with pytest.raises(BadArgs):
            bambu.skip_objects_payload(bad)


def test_the_skip_request_builds_and_is_declared_since_the_owner_switched_it_on():
    assert bambu.SKIP_ENABLED is True
    d = bambu.BambuDriver({"id": "a1", "model": "A1"}, "127.0.0.1", {"serial": "X", "access_code": "Y"})
    assert "skip_objects" in d.capabilities
    kind, payload = d.build_message("exclude_object", {"names": ["25"]})
    assert kind == "print" and payload["print"]["command"] == "skip_objects"
    assert bambu.BambuDriver.form_of(payload) == "BAMBU_SKIP_OBJECTS IDS=25"
    assert d.commands_for("exclude_object", {"names": ["25"]}) == ["BAMBU_SKIP_OBJECTS IDS=25"]


# ------------------------------------------------------------------------------------------ 7. the real Orca
def _cube(path: Path, side=20.0) -> Path:
    v = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)]
    tris = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7),
            (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    with path.open("wb") as f:
        f.write(b"\0" * 80 + struct.pack("<I", len(tris)))
        for t in tris:
            f.write(struct.pack("<3f", 0, 0, 0))
            for i in t:
                f.write(struct.pack("<3f", *[c * side for c in v[i]]))
            f.write(b"\0\0")
    return path


@needs_orca
@pytest.mark.parametrize("key,copies", [("u1", 9), ("sv08", 100), ("a1", 3)])
async def test_real_orca_labels_every_copy(tmp_path, key, copies):
    store, m, p, f = _presets(key)
    r = await runner.slice(_cube(tmp_path / "cube.stl"), m, p, [f], {}, {"clone_objects": str(copies)}, store=store,
                           workdir=tmp_path / "job", datadir=tmp_path / "orca-data", timeout_s=600)
    assert r.ok, r.error and r.error.message
    assert r.object_labels["count"] == copies and r.object_labels["expected"] == copies
    assert not any("skipped" in w for w in r.warnings), r.warnings
    if key != "a1":
        assert r.object_labels["started"] == copies


def test_a_hash_named_mesh_reads_as_the_prints_own_name():
    """A MakerWorld mesh is named by a hash (a real 21-copy PocketCat-U1 slice: 65e15562...stl_id_0_copy_k). The
    label falls back to the print's file name, numbered by plate position as ever."""
    objs = [{"name": f"65E15562DD19F3FAC738056505C62C7C.STL_ID_0_COPY_{k}", "center": [10 + 40 * (2 - k), 10]}
            for k in range(3)]
    out = object_names.annotate(objs, fallback="PocketCat-U1-21up.gcode")
    assert [o["label"] for o in out] == ["Pocket Cat 3", "Pocket Cat 2", "Pocket Cat 1"]
    assert object_names.annotate(objs)[0]["label"].startswith("Object"), "no fallback: never the hash"
    assert object_names.readable_stem("16x_Wyverns_60pct_SV08Max.gcode") == "Wyverns"
    assert object_names.readable_stem("100x Sovol SV08 MAX_Thimblet_1x_PLA_0.2_9h52m.gcode") == "Thimblet"
    status = {"toolhead": {"axis_minimum": [0, 0], "axis_maximum": [270, 270]},
              "print_stats": {"filename": "PocketCat-U1-21up.gcode"},
              "exclude_object": {"objects": [{"name": o["name"], "center": o["center"]} for o in objs]}}
    assert {o["label"] for o in map_objects(status)["objects"]} == {"Pocket Cat 1", "Pocket Cat 2", "Pocket Cat 3"}


def test_bambu_objects_sharing_a_label_id_are_called_out(tmp_path):
    """Measured on a real 84-object A1 plate: Orca 2.4.2 wrote 84 ids in `; model label id:` with two pairs equal."""
    g = tmp_path / "dup.gcode"
    g.write_text("; model label id: 14,25,25\n" + "".join(
        f"; start printing object, unique label id: {i}\n" for i in (14, 25)))
    _c, w = object_labels.check_gcode(g, BAMBU, expected=3)
    assert any("share a label" in s for s in w)


@needs_orca
async def test_real_orca_a_project_that_turns_labels_off_is_still_labelled_and_named(tmp_path):
    """The case the forcing exists for, on the real binary: a 3MF embedding gcode_label_objects=0 and exclude_object=0.
    Measured without the forcing: resolved 0, and the A1's objects carried no names."""
    from printerpilot_hub.adapt import copies
    store, m, p, f = _presets("a1")
    base = tmp_path / "base.3mf"
    copies.make_copies(_cube(tmp_path / "cube.stl"), base, copies.bed_from_settings(m.settings), 3)
    src = tmp_path / "off.3mf"
    with zipfile.ZipFile(base) as zi, zipfile.ZipFile(src, "w") as zo:
        for it in zi.infolist():
            zo.writestr(it, zi.read(it.filename))
        zo.writestr("Metadata/project_settings.config", json.dumps({"gcode_label_objects": "0", "exclude_object": "0"}))
    r = await runner.slice(src, m, p, [f], {}, {"arrange": False}, store=store, workdir=tmp_path / "job",
                           datadir=tmp_path / "orca-data", timeout_s=600)
    assert r.ok, r.error and r.error.message
    assert r.resolved_settings["gcode_label_objects"] == "1"
    assert len(object_labels.scan(r.gcode_path).bbl_names) == 3


def test_a_designer_numbered_set_is_numbered_by_the_plate_and_named_by_the_print():
    """The live SV08 list (read-only GET; polygons dropped): sixteen separate objects D60_01..D60_16. They are one
    set, numbered by plate position so the number is the badge the app draws, and "D60" is no word, so the
    print's file name supplies it."""
    st = json.loads((FIXTURES / "moonraker_sv08_wyverns_objects.json").read_text())
    objs = map_objects(st)["objects"]
    by_num = sorted(objs, key=lambda o: o["number"])
    assert [o["number"] for o in by_num] == list(range(1, 17))
    assert [o["label"] for o in by_num[:2]] == ["Wyverns 1", "Wyverns 2"]
    assert by_num[1]["name"] == "D60_05.STL_ID_4_COPY_0", "number 2 is the next one along the front row"
    centres = [o["center"] for o in by_num]
    assert centres == sorted(centres, key=lambda c: (round(c[1]), c[0]))
    # without a file name, a set still merges and keeps its own stem
    st["print_stats"] = {}
    assert sorted(o["label"] for o in map_objects(st)["objects"])[:2] == ["D60 1", "D60 10"]
    assert object_names.annotate([{"name": "Part 1", "center": [0, 0]}, {"name": "Part 2", "center": [9, 0]}])[1][
        "label"] == "Part 2"
