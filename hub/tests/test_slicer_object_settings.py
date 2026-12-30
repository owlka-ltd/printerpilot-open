"""Per-object settings and height-range modifiers (slicer/object_settings.py, POST /v1/slicer/objects, and `objects`
on POST /v1/slicer/slice).

The format pinned here is the one the REAL OrcaSlicer 2.4.2 writes and reads back unchanged (measured, see the module
docstring). The last test drives the real binary and skips where there is none."""
import asyncio
import hashlib
import json
import os
import re
import subprocess
import zipfile
from collections import defaultdict
from pathlib import Path

import pytest

from printerpilot_hub.ask.reach import Reach
from printerpilot_hub.slicer import object_settings as O
from printerpilot_hub.slicer import runner
from printerpilot_hub.slicer.profiles import ProfileStore, default_root, has_vendor
from printerpilot_hub.slicer.schema import load_schema
from printerpilot_hub.slicer.service import SlicerService, bundled_schema_path

from test_slicer_server import BODY, body, hub, wait_job  # noqa: F401  (hub is a fixture)

# Two objects, ids 2 and 4, exactly as Orca 2.4.2's own --export-3mf wrote them for two STLs (trimmed of geometry). The
# second part carries its own infill, as parts in the user's MakerWorld files do.
SETTINGS = """<?xml version="1.0" encoding="UTF-8"?>
<config>
  <object id="2">
    <metadata key="name" value="a.stl"/>
    <metadata key="extruder" value="1"/>
    <part id="1" subtype="normal_part">
      <metadata key="name" value="a.stl"/>
      <metadata key="matrix" value="1 0 0 10 0 1 0 10 0 0 1 10 0 0 0 1"/>
    </part>
  </object>
  <object id="4">
    <metadata key="name" value="b.stl"/>
    <metadata key="extruder" value="1"/>
    <metadata key="wall_loops" value="3"/>
    <part id="3" subtype="normal_part">
      <metadata key="name" value="b.stl"/>
      <metadata key="sparse_infill_density" value="0%"/>
    </part>
  </object>
  <plate>
    <metadata key="plater_id" value="1"/>
    <model_instance>
      <metadata key="object_id" value="2"/>
      <metadata key="instance_id" value="0"/>
    </model_instance>
    <model_instance>
      <metadata key="object_id" value="4"/>
      <metadata key="instance_id" value="0"/>
    </model_instance>
  </plate>
</config>
"""


def orca_project(path: Path, ranges: str | None = None) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("_rels/.rels", "<Relationships/>")
        z.writestr("3D/3dmodel.model", '<model><metadata name="Application">BambuStudio-02.06.00.51</metadata>'
                   '<metadata name="OrcaSlicer">2.4.2</metadata><resources/><build>'
                   '<item objectid="2"/><item objectid="4"/></build></model>')
        z.writestr("Metadata/model_settings.config", SETTINGS)
        if ranges:
            z.writestr("Metadata/layer_config_ranges.xml", ranges)
    return path


def plain_3mf(path: Path) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("_rels/.rels", "<Relationships/>")
        z.writestr("3D/3dmodel.model", '<model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
                   '<resources><object id="7" name="Bracket" type="model"/><object id="9" name="Lid" type="model"/>'
                   '</resources><build><item objectid="7"/><item objectid="9"/><item objectid="9"/></build></model>')
    return path


@pytest.fixture(scope="module")
def reach():
    return Reach(load_schema(bundled_schema_path()))


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


# ------------------------------------------------------------------------------------------ reading
def test_an_orca_project_lists_its_objects_with_their_own_settings_and_ranges(tmp_path):
    # The ranges file names an object by its 1-BASED POSITION (2 = the second object, id 4), as Orca writes it.
    p = orca_project(tmp_path / "two.3mf", ranges='<objects><object id="2"><range min_z="5" max_z="9">'
                     '<option opt_key="layer_height">0.1</option></range></object></objects>')
    got = O.list_objects(p)
    assert got["project"] is True
    a, b = got["objects"]
    assert (a["id"], a["index"], a["name"], b["id"], b["index"]) == (2, 1, "a.stl", 4, 2)
    assert b["overrides"] == {"extruder": "1", "wall_loops": "3"}           # the object's own, never its part's
    assert b["parts"][0]["overrides"] == {"sparse_infill_density": "0%"}
    assert a["ranges"] == [] and b["ranges"] == [{"from_mm": 5.0, "to_mm": 9.0, "overrides": {"layer_height": "0.1"}}]
    assert a["plates"] == [1] and a["instances"] == 1


def test_an_stl_is_one_object_and_a_plain_3mf_lists_what_its_build_places(tmp_path):
    from slicer_helpers import make_cube
    got = O.list_objects(make_cube(tmp_path / "cube.stl"))
    assert [(o["id"], o["index"]) for o in got["objects"]] == [(1, 1)] and got["objects"][0]["size_mm"] == [10, 20, 30]
    got = O.list_objects(plain_3mf(tmp_path / "plain.3mf"))
    assert got["project"] is False and [(o["id"], o["name"]) for o in got["objects"]] == [(7, "Bracket"), (9, "Lid")]


# ------------------------------------------------------------------------------------------ writing
def test_written_settings_and_ranges_read_back_in_orcas_own_form_and_the_original_is_untouched(tmp_path, reach):
    src = orca_project(tmp_path / "two.3mf")
    before = sha(src)
    reqs = O.check_request([{"id": 4, "overrides": {"sparse_infill_density": 100, "wall_loops": 6}},
                            {"id": 2, "ranges": [{"from_mm": 8, "to_mm": 14,
                                                  "overrides": {"sparse_infill_density": "100%"}}]}],
                           O.list_objects(src), reach)
    out = O.write_project(src, tmp_path / "out.3mf", reqs, layer_height="0.2")
    assert sha(src) == before
    a, b = O.list_objects(tmp_path / "out.3mf")["objects"]
    assert b["overrides"] == {"extruder": "1", "wall_loops": "6", "sparse_infill_density": "100%"}
    assert b["parts"][0]["overrides"] == {"sparse_infill_density": "0%"}     # the part keeps its own value
    # EVERY range carries layer_height: without one the real 2.4.2 crashes (exit 139). Position 1, not id 2.
    assert a["ranges"] == [{"from_mm": 8.0, "to_mm": 14.0,
                            "overrides": {"layer_height": "0.2", "sparse_infill_density": "100%"}}]
    xml = zipfile.ZipFile(tmp_path / "out.3mf").read(O.RANGES).decode()
    assert '<object id="1">' in xml and '<range min_z="8" max_z="14">' in xml
    assert out["ranges_written"] == 1
    # every other member is copied byte for byte
    zin, zout = zipfile.ZipFile(src), zipfile.ZipFile(tmp_path / "out.3mf")
    for n in ("_rels/.rels", "3D/3dmodel.model"):
        assert zin.read(n) == zout.read(n)


def test_a_null_value_removes_the_objects_own_setting_and_ranges_replace_the_old_ones(tmp_path, reach):
    src = orca_project(tmp_path / "two.3mf", ranges='<objects><object id="1"><range min_z="1" max_z="2">'
                       '<option opt_key="layer_height">0.1</option></range></object></objects>')
    reqs = O.check_request([{"id": 4, "overrides": {"wall_loops": None}}, {"id": 2, "ranges": []}],
                           O.list_objects(src), reach)
    O.write_project(src, tmp_path / "out.3mf", reqs, layer_height="0.2")
    a, b = O.list_objects(tmp_path / "out.3mf")["objects"]
    assert "wall_loops" not in b["overrides"] and a["ranges"] == []
    assert O.RANGES not in zipfile.ZipFile(tmp_path / "out.3mf").namelist()


def test_a_range_uses_the_objects_own_layer_height_before_the_presets(tmp_path, reach):
    src = orca_project(tmp_path / "two.3mf")
    reqs = O.check_request([{"id": 4, "overrides": {"layer_height": 0.12},
                             "ranges": [{"from_mm": 0, "to_mm": 3, "overrides": {"wall_loops": 5}}]}],
                           O.list_objects(src), reach)
    O.write_project(src, tmp_path / "out.3mf", reqs, layer_height="0.2")
    assert O.list_objects(tmp_path / "out.3mf")["objects"][1]["ranges"][0]["overrides"]["layer_height"] == "0.12"


# ------------------------------------------------------------------------------------------ validation
@pytest.mark.parametrize("entry,key,words", [
    ({"id": 4, "overrides": {"skirt_loops": 2}}, "skirt_loops", "whole plate"),
    ({"id": 4, "overrides": {"nozzle_temperature": 230}}, "nozzle_temperature", "not a print setting"),
    ({"id": 4, "overrides": {"sparse_infill_density": 150}}, "sparse_infill_density", "outside"),
    ({"id": 4, "overrides": {"not_a_setting": 1}}, "not_a_setting", "not a setting"),
    ({"id": 4, "ranges": [{"from_mm": 1, "to_mm": 2, "overrides": {"brim_width": 3}}]}, "brim_width", "part-way up"),
])
def test_a_setting_one_object_cannot_carry_is_refused_by_name(tmp_path, reach, entry, key, words):
    with pytest.raises(O.ObjectSettingsError) as e:
        O.check_request([entry], O.list_objects(orca_project(tmp_path / "t.3mf")), reach)
    assert e.value.status == 422 and key in e.value.reason
    assert any(r["key"] == key and words in r["reason"] for r in e.value.extra["refused"]), e.value.extra


def test_brim_width_is_allowed_on_a_whole_object(tmp_path, reach):
    got = O.check_request([{"id": 4, "overrides": {"brim_width": 3}}], O.list_objects(orca_project(tmp_path / "t.3mf")), reach)
    assert got[0].overrides == {"brim_width": "3"}


@pytest.mark.parametrize("entry,words", [
    ({"id": 99, "overrides": {"wall_loops": 2}}, "no object with id 99"),
    ({"id": 4, "ranges": [{"from_mm": 5, "to_mm": 3, "overrides": {"wall_loops": 2}}]}, "to_mm above from_mm"),
    ({"id": 4, "ranges": [{"from_mm": 1, "to_mm": 5, "overrides": {"wall_loops": 2}},
                          {"from_mm": 4, "to_mm": 8, "overrides": {"wall_loops": 3}}]}, "overlap"),
    ({"id": 4, "ranges": [{"from_mm": 1, "to_mm": 5, "overrides": {}}]}, "changes nothing"),
])
def test_bad_ids_and_ranges_are_refused_in_a_sentence(tmp_path, reach, entry, words):
    with pytest.raises(O.ObjectSettingsError) as e:
        O.check_request([entry], O.list_objects(orca_project(tmp_path / "t.3mf")), reach)
    assert words in e.value.reason


def test_a_locked_setting_cannot_be_set_on_one_object_either(tmp_path, reach):
    with pytest.raises(O.ObjectSettingsError) as e:
        O.check_request([{"id": 4, "overrides": {"wall_loops": 5}}], O.list_objects(orca_project(tmp_path / "t.3mf")),
                        reach, locks=["wall_loops"])
    assert "locked" in e.value.extra["refused"][0]["reason"]


def test_the_object_key_list_is_orcas_split_not_a_guess():
    obj, rng = O.object_and_region_keys()
    assert {"sparse_infill_density", "wall_loops", "brim_width", "layer_height", "enable_support"} <= obj
    assert {"sparse_infill_density", "wall_loops", "layer_height"} <= rng and "brim_width" not in rng
    assert not {"skirt_loops", "print_sequence", "enable_prime_tower", "travel_speed"} & obj


# ------------------------------------------------------------------------------------------ the routes (fake Orca)
async def test_objects_route_lists_a_model_and_refuses_a_missing_one(hub):
    r = await hub.post("/v1/slicer/objects", headers=hub.h, json={"model_path": str(hub.model)})
    j = await r.json()
    assert r.status == 200 and [(o["id"], o["name"]) for o in j["objects"]] == [(1, "cube")]
    r = await hub.post("/v1/slicer/objects", headers=hub.h, json={"model_path": str(hub.tmp / "nope.stl")})
    assert r.status == 422
    r = await hub.post("/v1/slicer/objects", json={"model_path": str(hub.model)})
    assert r.status == 401


async def test_a_refused_object_setting_starts_no_slice(hub):
    r = await hub.post("/v1/slicer/slice", headers=hub.h,
                       json=body(hub, objects=[{"id": 1, "overrides": {"skirt_loops": 3}}]))
    j = await r.json()
    assert r.status == 422 and "skirt_loops" in j["reason"] and not hub.svc.jobs


async def test_an_stl_with_object_settings_is_saved_by_orca_then_sliced_from_our_copy(hub, monkeypatch):
    rec = hub.tmp / "argv.jsonl"
    monkeypatch.setenv("FAKE_ORCA_RECORD", str(rec))
    before = sha(hub.model)
    r = await hub.post("/v1/slicer/slice", headers=hub.h, json=body(hub, objects=[
        {"id": 1, "overrides": {"wall_loops": 6},
         "ranges": [{"from_mm": 2, "to_mm": 4, "overrides": {"sparse_infill_density": "100%"}}]}]))
    assert r.status == 202, await r.text()
    j = await wait_job(hub, (await r.json())["job_id"])
    assert j["state"] == "done", j
    calls = [json.loads(x) for x in rec.read_text().splitlines()]
    export = [c for c in calls if "--export-3mf" in c]
    assert len(export) == 1 and "--load-settings" in export[0]       # the same presets as the slice (a bare export crashes)
    sliced = [c[-1] for c in calls if "--export-settings" in c]
    assert sliced[0] == str(hub.model)                                # the baseline is the customer's own file
    project = Path(sliced[-1])
    assert project.suffix == ".3mf" and project.parent.name.endswith("-project")
    obj = O.list_objects(project)["objects"][0]
    assert obj["id"] == 2 and obj["overrides"]["wall_loops"] == "6"   # mapped onto the id Orca gave the object
    assert obj["ranges"] == [{"from_mm": 2.0, "to_mm": 4.0,
                              "overrides": {"layer_height": "0.2", "sparse_infill_density": "100%"}}]
    assert j["object_settings"]["ranges_written"] == 1 and j["request"]["objects"][0]["id"] == 1
    assert sha(hub.model) == before


# ------------------------------------------------------------------------------------------ the REAL Orca
ORCA = runner.orca_binary()
REAL = os.path.isfile(ORCA) and os.access(ORCA, os.X_OK) and has_vendor(default_root(), "Snapmaker")
U1 = {"vendor": "Snapmaker", "machine": "Snapmaker U1 (0.4 nozzle)",
      "process": "0.20 Standard @Snapmaker U1 (0.4 nozzle)", "filament": "Snapmaker PLA @U1"}


def extrusion(gcode: str) -> tuple[dict, dict]:
    """-> ({(object, ;TYPE): mm of filament}, {(object, z, ;TYPE): mm}), from the labels Orca writes round each object."""
    per, layer = defaultdict(float), defaultdict(float)
    obj = typ = None
    z = 0.0
    for ln in Path(gcode).read_text(errors="replace").splitlines():
        if ln.startswith("EXCLUDE_OBJECT_START"):
            obj = re.search(r"NAME=(\S+)", ln).group(1)
        elif ln.startswith("EXCLUDE_OBJECT_END"):
            obj = None
        elif ln.startswith(";TYPE:"):
            typ = ln[6:].strip()
        elif ln.startswith(";Z:"):
            z = float(ln[3:])
        elif obj and ln.startswith(("G1", "G2", "G3")):
            m = re.search(r"\bE(\d*\.?\d+)", ln)          # Orca writes E.0312 as well as E1.2
            if m:
                per[(obj, typ)] += float(m.group(1))
                layer[(obj, round(z, 2), typ)] += float(m.group(1))
    return per, layer


@pytest.mark.skipif(not REAL, reason="needs the real OrcaSlicer app and its bundled profiles (measured on 2.4.2, re-run on 2.5.1)")
async def test_real_orca_applies_one_objects_settings_to_that_object_and_a_range_only_inside_it(isolated_dirs, tmp_path):
    from test_orca_real import cube_stl
    import time
    started = time.time()
    svc = SlicerService(profiles=ProfileStore())
    try:
        # A real two-object Orca project, written by Orca itself.
        st = svc.profiles()
        m, p, f = (st.resolve("Snapmaker", k, U1[k]) for k in ("machine", "process", "filament"))
        sf, _pf, ff, _ = runner.build_preset_files(m, p, [f], {}, st, tmp_path / "presets")
        runner.orca_datadir().mkdir(parents=True, exist_ok=True)
        a, b = cube_stl(tmp_path / "a.stl"), cube_stl(tmp_path / "b.stl")
        two = tmp_path / "two.3mf"
        subprocess.run([ORCA, "--datadir", str(runner.orca_datadir()), "--load-settings", ";".join(map(str, sf)),
                        "--load-filaments", ";".join(map(str, ff)), "--arrange", "1", "--export-3mf", str(two),
                        str(a), str(b)], check=True, capture_output=True, timeout=120, cwd=tmp_path)
        ids = [o["id"] for o in O.list_objects(two)["objects"]]
        assert len(ids) == 2

        async def run(**kw):
            job = await svc.submit({**U1, "model_path": str(kw.pop("model", two)),
                                    "plate": kw.pop("plate", {"arrange": False}), **kw})
            while job.state in ("queued", "running"):
                await asyncio.sleep(0.2)
            assert job.state == "done", (job.message, job.result and job.result.error)
            return extrusion(job.result.gcode_path)

        plain, _ = await run()
        objs, _ = await run(objects=[{"id": ids[1], "overrides": {"sparse_infill_density": 100, "wall_loops": 6}}])
        names = sorted({o for o, _t in plain})
        first, second = names
        # The second object got 6 walls and solid infill; the first kept its walls (Orca re-labels a little of its
        # infill as solid when the plate has two configs, but its total infill stays the same).
        assert objs[(second, "Inner wall")] > 3 * plain[(second, "Inner wall")]
        assert objs[(second, "Sparse infill")] < 0.3 * plain[(second, "Sparse infill")]
        assert objs[(first, "Inner wall")] == pytest.approx(plain[(first, "Inner wall")], rel=0.01)
        infill = lambda d, o: d[(o, "Sparse infill")] + d[(o, "Internal solid infill")]  # noqa: E731
        assert infill(objs, first) == pytest.approx(infill(plain, first), rel=0.02)

        # A height range on an STL: solid infill from 8 to 14 mm and the usual sparse infill everywhere else.
        _, layers = await run(model=a, plate={}, objects=[{"id": 1, "ranges": [
            {"from_mm": 8, "to_mm": 14, "overrides": {"sparse_infill_density": "100%"}}]}])
        rows: dict[float, dict[str, float]] = defaultdict(dict)
        for (_o, z, t), e in layers.items():
            rows[z][t] = e
        inside = [z for z in rows if 8.5 < z < 14.0]
        outside = [z for z in rows if 2.0 < z < 7.6 or 14.5 < z < 18.0]
        assert inside and outside
        assert all(rows[z].get("Sparse infill", 0) == 0 and rows[z].get("Internal solid infill", 0) > 20 for z in inside)
        assert all(rows[z].get("Sparse infill", 0) > 4 and rows[z].get("Internal solid infill", 0) < 2 for z in outside)
        assert not (Path.cwd() / "00000.log").exists() or (Path.cwd() / "00000.log").stat().st_mtime < started
    finally:
        await svc.close()


async def test_objects_route_says_which_settings_an_object_and_a_range_may_carry(hub):
    """The phone offers exactly these (it used to keep its own copy of the list)."""
    from printerpilot_hub.slicer import object_settings as OS
    r = await hub.post("/v1/slicer/objects", headers=hub.h, json={"model_path": str(hub.model)})
    j = await r.json()
    obj, rng = OS.object_and_region_keys()
    assert r.status == 200 and j["object_keys"] == sorted(obj) and j["range_keys"] == sorted(rng)
    assert "sparse_infill_density" in j["object_keys"] and "layer_height" in j["range_keys"]
