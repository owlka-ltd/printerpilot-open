"""The OrcaSlicer PREVIEW (slicer/orca_preview.py): a newer Orca beside the normal one, behind a flag, for comparing.

Load OrcaSlicer 2.5's settings "into the app behind a flag, and compare slices ... DON'T switch the hub to 2.5 until 2.5.0 is
released stable". So: off by default and byte-for-byte today's behaviour; on, a request may opt in. Every Orca here is a FAKE
inside a fake app bundle whose Info.plist says its version (test_orca_version_guard.py).
"""
import json
from pathlib import Path

import pytest

from printerpilot_hub import paths
from printerpilot_hub.slicer import compare as compare_mod
from printerpilot_hub.slicer import orca_preview, runner
from printerpilot_hub.slicer import service as service_mod
from printerpilot_hub.slicer.service import bundled_schema_path, schema_choice

from test_orca_version_guard import bundle
from test_slicer_server import BODY, hub, wait_job  # noqa: F401  (hub is the fixture these tests reuse)

PREVIEW_VERSION = "2.6.0-beta"                      # a made-up next release: the real preview list was retired
PREVIEW_TAG = "v" + PREVIEW_VERSION
NO_PREVIEW_DIR = Path(service_mod.__file__).with_name("data") / "preview"


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    monkeypatch.delenv("PRINTERPILOT_ORCA_SCHEMA", raising=False)


def body(hub, **kw):
    return {**BODY, "model_path": str(hub.model), **kw}


def write_flag(hub, version="2.5.1"):
    """Create the flag file pointing at a fake Orca app that reports ``version``. -> the preview binary."""
    binary = bundle(hub.tmp, version, "OrcaPreview.app")
    (paths.config_dir() / orca_preview.FLAG_FILE).write_text(str(hub.tmp / "OrcaPreview.app") + "\n")
    return str(binary)


@pytest.fixture
def preview_list(tmp_path, monkeypatch):
    """A temporary preview settings list for the next release (the machinery stays covered while none ships): the active
    list re-tagged as 2.6.0-beta, with one setting added and one dropped. -> its path."""
    d = json.loads(bundled_schema_path().read_text())
    d["orca_tag"] = PREVIEW_TAG
    d["keys"]["next_release_setting"] = {**d["keys"]["layer_height"], "key": "next_release_setting"}
    del d["keys"]["absolute_correction"]
    folder = tmp_path / "preview-lists"
    folder.mkdir()
    f = folder / f"orca-schema-{PREVIEW_TAG}.facts.json"
    f.write_text(json.dumps(d))
    monkeypatch.setattr(orca_preview, "PREVIEW_SCHEMA_DIR", folder)
    return f


def flag_on(hub, version=PREVIEW_VERSION):
    return write_flag(hub, version)


# ------------------------------------------------------------------------------------------------ retired (nothing ships)
def test_no_preview_list_ships_and_the_default_served_schema_is_the_active_one(isolated_dirs):
    assert not list(NO_PREVIEW_DIR.glob("orca-schema-*.facts.json"))
    assert orca_preview.preview_schema_path() is None
    assert bundled_schema_path().name == "orca-schema-v2.5.1.facts.json"
    assert schema_choice()[0] == bundled_schema_path()
    assert json.loads(bundled_schema_path().read_text())["orca_tag"] == "v2.5.1"


async def test_the_flag_file_makes_no_difference_while_no_preview_list_ships(hub):
    for flag in (False, True):
        if flag:
            write_flag(hub)
        pv = orca_preview.read()
        assert pv.on is False and pv.to_dict()["available"] is False
        j = await (await hub.get("/v1/slicer/version", headers=hub.h)).json()
        assert j["orca_preview"]["on"] is False and j["orca_preview"]["available"] is False
        assert j["orca_preview"]["used_for_normal_slicing"] is False


async def test_a_preview_request_is_refused_with_the_no_preview_sentence(hub):
    for flag in (False, True):
        if flag:
            write_flag(hub)
        for path in ("/v1/slicer/slice", "/v1/slicer/compare"):
            r = await hub.post(path, json=body(hub, orca="preview"), headers=hub.h)
            assert r.status == 409, (flag, path)
            j = await r.json()
            assert j["reason"] == orca_preview.NO_PREVIEW and "OrcaSlicer 2.5.1" in j["reason"]
        r = await hub.get("/v1/slicer/schema?orca=preview", headers=hub.h)
        assert r.status == 409 and (await r.json())["reason"] == orca_preview.NO_PREVIEW
    assert hub.svc.jobs == {}


async def test_normal_slicing_is_untouched_by_a_stray_flag_file(hub):
    write_flag(hub)
    r = await hub.post("/v1/slicer/slice", json=body(hub), headers=hub.h)
    assert r.status == 202, await r.text()
    j = await wait_job(hub, (await r.json())["job_id"])
    assert j["state"] == "done" and "orca" not in j["request"]


# ------------------------------------------------------------------------------------------------ flag off, a list ships
async def test_flag_off_by_default_and_reported_on_version(hub, preview_list):
    r = await hub.get("/v1/slicer/version", headers=hub.h)
    j = await r.json()
    assert j["orca_preview"]["on"] is False and j["orca_preview"]["available"] is True
    assert j["orca_preview"]["used_for_normal_slicing"] is False


async def test_flag_off_refuses_preview_in_plain_english(hub, preview_list):
    for path, call in (("/v1/slicer/slice", "post"), ("/v1/slicer/compare", "post")):
        r = await getattr(hub, call)(path, json=body(hub, orca="preview"), headers=hub.h)
        assert r.status == 409, path
        j = await r.json()
        assert j["reason"].startswith("The OrcaSlicer preview is switched off on this hub")
        assert orca_preview.FLAG_FILE in j["fix"]
    r = await hub.get("/v1/slicer/schema?orca=preview", headers=hub.h)
    assert r.status == 409
    assert hub.svc.jobs == {}


async def test_a_wrong_orca_value_is_refused(hub):
    r = await hub.post("/v1/slicer/slice", json=body(hub, orca="2.5"), headers=hub.h)
    assert r.status == 422


# ------------------------------------------------------------------------------------------------------ flag on
async def test_flag_on_serves_the_preview_list_labelled_as_preview(hub, preview_list):
    flag_on(hub)
    r = await hub.get("/v1/slicer/schema?orca=preview", headers=hub.h)
    assert r.status == 200
    j = await r.json()
    assert j["orca_tag"] == PREVIEW_TAG and "next_release_setting" in j["keys"]
    assert j["preview"]["used_for_normal_slicing"] is False and "does not use it for normal slicing" in j["preview"]["message"]
    assert j["preview"]["differences"]["new"] == ["next_release_setting"]
    assert j["preview"]["differences"]["removed"] == ["absolute_correction"]
    assert j["keys"]["next_release_setting"]["label"]                  # a new key gets a derived name
    assert j["orca_version_check"]["matches"] is True
    # ...and the ordinary list is still the ordinary list
    r = await hub.get("/v1/slicer/schema", headers=hub.h)
    assert (await r.json())["orca_tag"] == "v2.5.1"
    v = await (await hub.get("/v1/slicer/version", headers=hub.h)).json()
    assert v["orca_preview"]["on"] is True and v["orca_preview"]["settings_for"] == PREVIEW_VERSION


async def test_preview_slice_uses_the_preview_binary_and_normal_does_not(hub, preview_list, monkeypatch, tmp_path):
    record = tmp_path / "argv.jsonl"
    monkeypatch.setenv("FAKE_ORCA_RECORD", str(record))
    preview_bin = flag_on(hub)
    normal_bin = hub.svc.orca_path
    r = await hub.post("/v1/slicer/slice", json=body(hub, orca="preview"), headers=hub.h)
    assert r.status == 202, await r.text()
    j = await wait_job(hub, (await r.json())["job_id"])
    assert j["state"] == "done", j
    assert j["request"]["orca"] == "preview" and orca_preview.NOT_FOR_PRINTING in j["warnings"]
    job = hub.svc.jobs[j["job_id"]]
    assert job.result.command[0] == preview_bin
    ddir = job.result.command[job.result.command.index("--datadir") + 1]
    assert Path(ddir) == orca_preview.datadir() and Path(ddir) != runner.orca_datadir()
    # an ordinary slice with the flag ON still uses the normal Orca and the normal store
    r = await hub.post("/v1/slicer/slice", json=body(hub), headers=hub.h)
    j2 = await wait_job(hub, (await r.json())["job_id"])
    job2 = hub.svc.jobs[j2["job_id"]]
    assert job2.result.command[0] == normal_bin and "orca" not in j2["request"]
    assert Path(job2.result.command[job2.result.command.index("--datadir") + 1]) == runner.orca_datadir()
    assert job.engine.store is not hub.svc.profiles() and job2.engine is None
    assert hub.svc.profiles().scopes_from != PREVIEW_TAG


async def test_the_guard_still_refuses_a_preview_app_of_another_version(hub, preview_list):
    flag_on(hub, version="2.5.1")                      # the preview list is 2.6.0-beta; this app is not
    r = await hub.post("/v1/slicer/slice", json=body(hub, orca="preview"), headers=hub.h)
    assert r.status == 409
    assert "OrcaSlicer 2.5.1 installed" in (await r.json())["reason"]


async def test_runner_refuses_the_preview_binary_against_the_normal_list(hub, preview_list, tmp_path):
    """A normal slice (no settings_for) handed the 2.5 binary is refused: the preview never leaks into normal slicing."""
    preview_bin = flag_on(hub)
    st = hub.svc.profiles()
    m = st.resolve("Sovol", "machine", BODY["machine"])
    p = st.resolve("Sovol", "process", BODY["process"])
    f = st.resolve("Sovol", "filament", BODY["filament"])
    res = await runner.slice(hub.model, m, p, f, store=st, orca_path=preview_bin, workdir=tmp_path / "w")
    assert not res.ok and res.error.kind == "orca_version_mismatch"
    res = await runner.slice(hub.model, m, p, f, store=st, orca_path=preview_bin, workdir=tmp_path / "w2",
                             settings_for=PREVIEW_TAG)
    assert res.error is None or res.error.kind != "orca_version_mismatch"


# ------------------------------------------------------------------------------------------------------ compare
async def test_compare_returns_the_difference_summary(hub, preview_list):
    """Compare with the PREVIEW, when one ships and the request asks for it. (Without "orca": "preview" a comparison is
    against the other installed OrcaSlicer: test_compare_settings.py.)"""
    flag_on(hub)
    r = await hub.post("/v1/slicer/compare", json=body(hub, orca="preview"), headers=hub.h)
    assert r.status == 202, await r.text()
    cid = (await r.json())["compare_id"]
    for _ in range(300):
        j = await (await hub.get(f"/v1/slicer/compare/{cid}", headers=hub.h)).json()
        if j["state"] != "running":
            break
        import asyncio
        await asyncio.sleep(0.05)
    assert j["state"] == "done", j
    s = j["summary"]
    assert s["normal_orca"] == "2.5.1" and s["preview_orca"] == PREVIEW_VERSION
    for k in ("print_time_s", "filament_g", "tool_changes", "layers", "bed_first_layer_c", "bed_other_layers_c",
              "nozzle_first_c"):
        assert set(s[k]) >= {"normal", "preview", "same"}, k
    assert isinstance(s["grams_per_filament"], list)
    assert set(s["settings"]) == {"changed", "same_value_new_form", "only_in_preview", "only_in_normal", "counts"}
    assert s["sentences"] and all(isinstance(x, str) for x in s["sentences"])
    assert hub.svc.jobs[j["normal_job"]].engine is None and hub.svc.jobs[j["preview_job"]].engine is not None


def test_summarise_says_what_changed():
    a = {"time_s": 2511, "filament_g": 22.83, "grams_per_filament": [21.63, 1.2], "layers": 140, "tool_changes": 5,
         "tools_used": [0, 1], "bed_first_layer_c": 55.0, "bed_other_layers_c": 55.0, "nozzle_first_c": 220.0,
         "config": {"retraction_distances_when_ec": "10,0,0,0", "silent_mode": "0", "layer_height": "0.2",
                    "travel_speed": "500", "enable_arc_fitting": "1"}}
    b = {**a, "time_s": 2465, "grams_per_filament": [21.67, 1.2], "filament_g": 22.87,
         "config": {"retraction_distances_when_ec": "10,10,10,10", "layer_height": "0.2", "filament_is_mixed": "0",
                    "travel_speed": "500,500,500,500", "enable_arc_fitting": "enabled"}}
    s = compare_mod.summarise(a, b, normal_version="2.4.2", preview_version="2.5.0-beta",
                              labels={"retraction_distances_when_ec": "Retraction on extruder change"})
    assert s["print_time_s"]["change"] == -46 and s["print_time_s"]["change_pct"] == -1.8
    assert s["grams_per_filament"][0]["change"] == 0.04 and s["grams_per_filament"][1]["same"]
    assert s["settings"]["changed"] == [{"key": "retraction_distances_when_ec", "label": "Retraction on extruder change",
                                         "normal": "10,0,0,0", "preview": "10,10,10,10"}]
    assert s["settings"]["only_in_preview"] == ["filament_is_mixed"] and s["settings"]["only_in_normal"] == ["silent_mode"]
    assert [x["key"] for x in s["settings"]["same_value_new_form"]] == ["enable_arc_fitting", "travel_speed"]
    text = " ".join(s["sentences"])
    assert "Print time: 41m 51s on OrcaSlicer 2.4.2, 41m 5s on 2.5.0-beta (1.8% shorter)." in text
    assert "Tool changes: 5 on both." in text and "Bed, first layer: 55°C on both." in text


def test_measure_reads_a_real_shaped_file(tmp_path):
    g = tmp_path / "p.gcode"
    g.write_text("; HEADER_BLOCK_START\n; total layer number: 2\n; HEADER_BLOCK_END\n; EXECUTABLE_BLOCK_START\n"
                 "M140 S60\nM190 S60\nM104 S140\nM104 S215\nT0\nG1 X1\n;LAYER_CHANGE\nT1\nG1 X2\nT1\nT0\nM140 S0\n"
                 "; EXECUTABLE_BLOCK_END\n; filament used [g] = 3.10, 0.50\n; total filament used [g] = 3.60\n"
                 "; estimated printing time (normal mode) = 1m 5s\n"
                 "; CONFIG_BLOCK_START\n; layer_height = 0.2\n; nozzle_temperature_initial_layer = 215,220\n"
                 "; CONFIG_BLOCK_END\n")
    m = compare_mod.measure(g)
    assert m["grams_per_filament"] == [3.1, 0.5] and m["tool_changes"] == 2 and m["tools_used"] == [0, 1]
    assert m["bed_first_layer_c"] == 60 and m["bed_other_layers_c"] == 60 and m["nozzle_first_c"] == 215
    assert m["time_s"] == 65 and m["config"]["layer_height"] == "0.2"


async def test_compare_routes_require_the_bearer_token(hub):
    for method, path in (("POST", "/v1/slicer/compare"), ("GET", "/v1/slicer/compare/abc")):
        assert (await hub.request(method, path)).status == 401, path
