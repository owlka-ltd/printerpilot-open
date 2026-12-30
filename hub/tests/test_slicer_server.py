"""The /v1/slicer/* routes, end to end through the real app against a FAKE Orca binary."""
import asyncio
import os
import json
import plistlib
import time

import pytest
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub import paths
from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.executor import Executor
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app
from printerpilot_hub.slicer import intent as intent_mod
from printerpilot_hub.slicer import orca_choice, runner
from printerpilot_hub.slicer import schema as S
from printerpilot_hub.slicer.manifest import ManifestStore
from printerpilot_hub.slicer.profiles import ProfileStore
from printerpilot_hub.slicer.service import SlicerService

from fakes import FakeDriver, ManagedFake
from slicer_helpers import make_cube, make_fake_orca, make_profiles, pillar_gcode, write_json
from test_slicer_schema import MINI


def add_sovol(root):
    write_json(root / "Sovol.json", {
        "name": "Sovol", "version": "02.04.00.12",
        "machine_model_list": [{"name": "Sovol SV08 MAX", "sub_path": "machine/m.json"}],
        "machine_list": [{"name": "Sovol SV08 MAX 0.4 nozzle", "sub_path": "machine/Sovol SV08 MAX 0.4 nozzle.json"}],
        "process_list": [{"name": "0.20 Std @SV08", "sub_path": "process/0.20 Std @SV08.json"}],
        "filament_list": [{"name": "Sov PLA", "sub_path": "filament/Sov PLA.json"}]})
    write_json(root / "Sovol" / "machine" / "Sovol SV08 MAX 0.4 nozzle.json", {
        "type": "machine", "name": "Sovol SV08 MAX 0.4 nozzle", "from": "system", "instantiation": "true",
        "printer_model": "Sovol SV08 MAX", "printer_variant": "0.4", "gcode_flavor": "klipper"})
    write_json(root / "Sovol" / "process" / "0.20 Std @SV08.json", {
        "type": "process", "name": "0.20 Std @SV08", "from": "system", "instantiation": "true",
        "layer_height": "0.2", "wall_loops": "2", "sparse_infill_density": "15%", "outer_wall_speed": "60",
        "compatible_printers": ["Sovol SV08 MAX 0.4 nozzle"]})
    write_json(root / "Sovol" / "filament" / "Sov PLA.json", {
        "type": "filament", "name": "Sov PLA", "from": "system", "instantiation": "true", "inherits": "Generic PLA",
        "compatible_printers": ["Sovol SV08 MAX 0.4 nozzle"]})


BODY = {"printer": "sv08-max", "machine": "Sovol SV08 MAX 0.4 nozzle", "process": "0.20 Std @SV08", "filament": "Sov PLA"}


@pytest.fixture
async def hub(isolated_dirs, monkeypatch):
    tmp = isolated_dirs
    root = make_profiles(tmp / "profiles")
    add_sovol(root)
    store = ProfileStore(root, rename_map={"enable_wipe_tower": "enable_prime_tower"})
    fake = make_fake_orca(tmp / "fake-orca")
    gc = pillar_gcode(tmp / "plate.gcode", wide=True)
    monkeypatch.setenv("FAKE_ORCA_GCODE", str(gc))
    monkeypatch.delenv("FAKE_ORCA_MODE", raising=False)
    app = tmp / "Orca.app"
    (app / "Contents").mkdir(parents=True)
    (app / "Contents" / "Info.plist").write_bytes(plistlib.dumps({"CFBundleShortVersionString": "2.4.2"}))
    mstore = ManifestStore(app=app, profiles=store, manifest_path=tmp / "blessed.json",
                           schema_dir=paths.data_dir() / "slicer")
    gate = asyncio.Event()
    gate.set()

    async def gated_slice(*a, **kw):                       # lets a test hold a slice "running"
        await gate.wait()
        return await runner.slice(*a, **kw)
    svc = SlicerService(profiles=store, manifests=mstore, orca_path=str(fake), timeout_s=30, slice_fn=gated_slice)

    creds = MemoryStore()
    rec = RecordingStore(min_free_bytes=1)
    mgr = Manager(creds, store=rec, driver_factory=lambda fam: ManagedFake)
    drv = FakeDriver("sv08-max", "printing")
    mgr.entries["sv08-max"] = {"id": "sv08-max", "name": "SV08", "colour": "#fff", "family": "moonraker",
                               "host": "fake.local", "brand": "", "model": "", "shape": "corexy_enclosed"}
    mgr.drivers["sv08-max"] = drv
    mgr.connected.add("sv08-max")
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=rec, tokens=TokenStore(), started=time.time(), slicer=svc)
    token = ctx.tokens.create("test")
    client = TestClient(TestServer(build_app(ctx)))
    await client.start_server()
    client.h = {"Authorization": f"Bearer {token}"}
    client.svc, client.drv, client.gate, client.tmp, client.mstore = svc, drv, gate, tmp, mstore
    client.model = make_cube(tmp / "cube.stl")
    yield client
    await svc.close()
    await ctx.cameras.close()
    await client.close()
    rec.close()


async def wait_job(hub, job_id, want=("done", "failed"), secs=15):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        r = await hub.get(f"/v1/slicer/jobs/{job_id}", headers=hub.h)
        j = await r.json()
        if j["state"] in want:
            return j
        await asyncio.sleep(0.05)
    raise AssertionError(f"job stuck: {j}")


def body(hub, **kw):
    return {**BODY, "model_path": str(hub.model), **kw}


# ----------------------------------------------------------------------------- auth
ROUTES = [("GET", "/v1/slicer/schema"), ("GET", "/v1/slicer/presets?printer=sv08-max"),
          ("POST", "/v1/slicer/slice"), ("GET", "/v1/slicer/jobs/abc"), ("GET", "/v1/slicer/jobs/abc/plan"),
          ("GET", "/v1/slicer/version")]


async def test_every_slicer_route_requires_the_bearer_token(hub):
    for method, path in ROUTES:
        r = await hub.request(method, path)
        assert r.status == 401, path
        r = await hub.request(method, path, headers={"Authorization": "Bearer wrong"})
        assert r.status == 401, path
    r = await hub.request("POST", "/v1/slicer/slice", headers=hub.h, data="not json")
    assert r.status == 400                                           # and with the token it is reached


# ----------------------------------------------------------------------------- schema and presets
async def test_schema_route_serves_the_bundled_file_then_a_generated_one_when_there_is_one(hub):
    r = await hub.get("/v1/slicer/schema", headers=hub.h)          # the data dir is empty: the hub's own file answers
    j = await r.json()
    assert r.status == 200 and j["orca_tag"] == "v2.5.1" and j["facts_only"] is True
    S.write_schema(S.build_schema(MINI, "v2.5.1"), paths.data_dir() / "slicer")   # a generated list is served only if it carries the active tag
    r = await hub.get("/v1/slicer/schema", headers=hub.h)
    j = await r.json()
    assert r.status == 200 and j["orca_tag"] == "v2.5.1" and j["best_effort"] is True
    # `mystery` is a point, which IS editable; `graph_thing` is the type with no control.
    assert j["keys"]["layer_height"]["confidence"] == "high" and j["keys"]["graph_thing"]["editable"] is False
    assert j["coverage"]["keys"] == len(j["keys"]) and j["rename_map"]["enable_wipe_tower"] == "enable_prime_tower"


async def test_presets_route(hub):
    r = await hub.get("/v1/slicer/presets", headers=hub.h)
    assert r.status == 422
    r = await hub.get("/v1/slicer/presets?printer=nope", headers=hub.h)
    assert r.status == 404
    r = await hub.get("/v1/slicer/presets?printer=sv08-max", headers=hub.h)
    j = await r.json()
    assert r.status == 200 and j["matched_models"] == [{"vendor": "Sovol", "model": "Sovol SV08 MAX"}]
    assert [m["name"] for m in j["machine"]] == ["Sovol SV08 MAX 0.4 nozzle"]
    assert [p["name"] for p in j["process"]] == ["0.20 Std @SV08"]
    assert "Sov PLA" in [f["name"] for f in j["filament"]]


# ----------------------------------------------------------------------------- slicing
async def test_slice_returns_a_job_id_immediately_and_reports_progress(hub):
    hub.gate.clear()                                                  # hold the slice "running"
    t0 = time.monotonic()
    r = await hub.post("/v1/slicer/slice", headers=hub.h, json=body(hub))
    j = await r.json()
    assert r.status == 202 and time.monotonic() - t0 < 2
    assert r.headers["Location"] == f"/v1/slicer/jobs/{j['job_id']}" and j["state"] in ("queued", "running")
    mid = await (await hub.get(f"/v1/slicer/jobs/{j['job_id']}", headers=hub.h)).json()
    assert mid["state"] in ("queued", "running") and "progress" in mid and "result" not in mid
    hub.gate.set()
    done = await wait_job(hub, j["job_id"])
    assert done["state"] == "done" and done["progress"]["stage"] == "done" and done["progress"]["percent"] == 100.0
    assert done["result"]["ok"] is True and done["result"]["layer_count"] == 130
    assert done["request"]["machine"] == "Sovol SV08 MAX 0.4 nozzle" and done["has_plan"] is False
    assert hub.drv.sent == []                                         # nothing was sent to the printer


async def test_changes_produce_a_baseline_a_candidate_and_a_plan_card(hub):
    hub.gate.clear()
    r = await hub.post("/v1/slicer/slice", headers=hub.h, json=body(
        hub, proposals=[{"key": "wall_loops", "value": 4, "why": "the arms are 26 mm tall and only 8 mm thick"}]))
    j = await r.json()
    assert r.status == 202
    pr = await hub.get(f"/v1/slicer/jobs/{j['job_id']}/plan", headers=hub.h)
    assert pr.status == 409                                           # still running: not ready, not missing
    hub.gate.set()
    done = await wait_job(hub, j["job_id"])
    assert done["state"] == "done" and done["has_plan"] and done["baseline"]["ok"] and done["result"]["ok"]
    pr = await hub.get(f"/v1/slicer/jobs/{j['job_id']}/plan", headers=hub.h)
    card = (await pr.json())["plan"]
    assert pr.status == 200 and card["ok"] is True
    (ch,) = [c for c in card["changes"] if c["key"] == "wall_loops"]
    assert (ch["old"], ch["new"]) == ("2", "4") and ch["why"].startswith("the arms are 26 mm")
    assert set(card["deltas"]) == {"time_s", "grams", "cost", "layers"} and "risks" in card
    assert done["result"]["override_effects"]["wall_loops"]["applied"] is True


async def test_a_slice_checks_its_finished_file_once_and_never_inside_the_hub(hub, monkeypatch):
    """MUTATION: check the baseline too, or call analyze_gcode from the hub, and this fails."""
    from printerpilot_hub.slicer import plan, plan_check
    monkeypatch.setattr(plan, "analyze_gcode", lambda *a, **k: pytest.fail("the check ran inside the hub"))
    j = await (await hub.post("/v1/slicer/slice", headers=hub.h, json=body(hub, overrides={"wall_loops": 4}))).json()
    done = await wait_job(hub, j["job_id"])
    card = (await (await hub.get(f"/v1/slicer/jobs/{j['job_id']}/plan", headers=hub.h)).json())["plan"]
    assert done["state"] == "done" and plan_check.shared().ran == 1
    assert "error" not in card["risks"]["candidate"] and card["risks"]["candidate"]["flag_count"] is not None


async def test_a_check_that_cannot_run_is_on_the_card_and_the_slice_is_still_good(hub, monkeypatch):
    from printerpilot_hub.slicer import plan_check
    monkeypatch.setattr(plan_check, "_child_cmd", lambda: ["/nowhere/python"])
    j = await (await hub.post("/v1/slicer/slice", headers=hub.h, json=body(hub, overrides={"wall_loops": 4}))).json()
    done = await wait_job(hub, j["job_id"])
    card = (await (await hub.get(f"/v1/slicer/jobs/{j['job_id']}/plan", headers=hub.h)).json())["plan"]
    assert done["state"] == "done" and done["result"]["ok"]
    assert [f["message"] for f in card["risks"]["candidate"]["flags"]] == [plan_check.COULD_NOT_RUN]
    assert "could not run" in card["summary"] and "risk flag" not in card["summary"]


async def test_plan_is_404_when_nothing_was_changed_and_for_unknown_jobs(hub):
    j = await (await hub.post("/v1/slicer/slice", headers=hub.h, json=body(hub))).json()
    await wait_job(hub, j["job_id"])
    r = await hub.get(f"/v1/slicer/jobs/{j['job_id']}/plan", headers=hub.h)
    assert r.status == 404 and "nothing to compare" in (await r.json())["reason"]
    assert (await hub.get("/v1/slicer/jobs/nope", headers=hub.h)).status == 404
    assert (await hub.get("/v1/slicer/jobs/nope/plan", headers=hub.h)).status == 404


async def test_locked_setting_rejects_the_request_with_a_reason_and_creates_no_job(hub):
    r = await hub.post("/v1/slicer/slice", headers=hub.h, json=body(
        hub, locks=["wall_loops"], proposals=[{"key": "wall_loops", "value": 4, "why": "stronger"},
                                              {"key": "brim_width", "value": 5, "why": "stick"}]))
    j = await r.json()
    assert r.status == 422 and j["reason"] == "Some requested changes were refused."
    assert [x["kind"] for x in j["rejected"]] == ["locked"] and "wall_loops" in j["rejected"][0]["key"]
    assert "locked" in j["rejected"][0]["reason"]
    assert hub.svc.jobs == {}
    r = await hub.post("/v1/slicer/slice", headers=hub.h, json=body(hub, locks=["wall_loops"], overrides={"wall_loops": 4}))
    assert r.status == 422 and (await r.json())["rejected"][0]["kind"] == "locked"      # a direct edit hits the lock too


async def test_proposals_outside_the_schema_or_its_range_or_with_no_reason_are_refused(hub):
    """the intent map is no longer the whitelist; the schema is. machine_start_gcode and a 400 C nozzle are now
    reachable and need a confirmation instead (tests/test_ask_reach.py)."""
    r = await hub.post("/v1/slicer/slice", headers=hub.h, json=body(hub, proposals=[
        {"key": "not_a_real_setting", "value": "1", "why": "hotter"},
        {"key": "sparse_infill_density", "value": 400, "why": "melt"}, {"key": "wall_loops", "value": 3}]))
    j = await r.json()
    assert r.status == 422
    assert {x["key"]: x["kind"] for x in j["rejected"]} == {"not_a_real_setting": "not_allowed",
                                                            "sparse_infill_density": "out_of_range", "wall_loops": "no_reason"}
    assert hub.svc.jobs == {}


async def test_a_failing_slicer_marks_the_job_failed_with_raw_output_never_done(hub, monkeypatch):
    monkeypatch.setenv("FAKE_ORCA_MODE", "silent_fail")
    j = await (await hub.post("/v1/slicer/slice", headers=hub.h, json=body(hub))).json()
    done = await wait_job(hub, j["job_id"])
    assert done["state"] == "failed" and done["result"]["ok"] is False
    err = done["result"]["error"]
    assert err["kind"] == "nonzero_exit" and err["exit_code"] == 232 and "fake orca log" in err["log"]
    monkeypatch.setenv("FAKE_ORCA_MODE", "conflict")
    j = await (await hub.post("/v1/slicer/slice", headers=hub.h, json=body(hub, overrides={"wall_loops": 3}))).json()
    done = await wait_job(hub, j["job_id"])
    assert done["state"] == "failed" and done["baseline"]["error"]["kind"] == "conflict"
    r = await hub.get(f"/v1/slicer/jobs/{j['job_id']}/plan", headers=hub.h)
    assert r.status == 409


async def test_request_validation(hub):
    post = lambda **kw: hub.post("/v1/slicer/slice", headers=hub.h, **kw)
    assert (await post(json=[1])).status == 400
    assert (await post(json={**BODY})).status == 422                                    # no model_path
    assert (await post(json={**BODY, "model_path": "/nope/missing.stl"})).status == 422
    assert (await post(json={**body(hub), "printer": "ghost"})).status == 404
    assert (await post(json={**body(hub), "process": "No Such Process"})).status == 422
    assert (await post(json={**body(hub), "filament": None})).status == 422
    assert (await post(json={**body(hub), "overrides": [1]})).status == 422
    assert (await post(json={**body(hub), "proposals": [{"key": "wall_loops"}]})).status == 422
    bare = {k: v for k, v in body(hub).items() if k != "printer"}
    r = await post(json=bare)
    assert r.status == 422 and "vendor" in (await r.json())["reason"]
    assert (await post(json={**bare, "vendor": "Sovol"})).status == 202                 # explicit vendor works
    assert hub.drv.sent == []


async def test_a_successful_slice_records_the_tuple_as_last_good(hub):
    assert (await (await hub.get("/v1/slicer/version", headers=hub.h)).json())["last_good"] is None
    j = await (await hub.post("/v1/slicer/slice", headers=hub.h, json=body(hub))).json()
    await wait_job(hub, j["job_id"])
    v = await (await hub.get("/v1/slicer/version", headers=hub.h)).json()
    assert v["last_good"]["orca_version"] == "2.4.2"


# ----------------------------------------------------------------------------- version
async def test_version_reports_current_and_whether_it_matches_the_manifest(hub):
    r = await hub.get("/v1/slicer/version", headers=hub.h)
    v = await r.json()
    assert r.status == 200 and v["current"]["orca_version"] == "2.4.2"
    assert v["current"]["profiles_version"] == "02.04.00.16" and v["manifest"] is None and v["matches_manifest"] is None
    assert v["current"]["intent_map_version"] == intent_mod.load().version and v["auto_upgrade"] is False
    cur = v["current"]
    hub.mstore.manifest_path.write_text(json.dumps({"blessed": {**cur, "orca_sha256_per_platform": {"macos": "c" * 64}}}))
    v = await (await hub.get("/v1/slicer/version", headers=hub.h)).json()
    assert v["matches_manifest"] is True and v["manifest"]["verified"] is False
    hub.mstore.manifest_path.write_text(json.dumps({"blessed": {**cur, "orca_version": "2.9.9",
                                                                "orca_sha256_per_platform": {"macos": "c" * 64}}}))
    v = await (await hub.get("/v1/slicer/version", headers=hub.h)).json()
    assert v["matches_manifest"] is False and v["differences"] == ["orca_version"]
    hub.mstore.manifest_path.write_text("garbage")
    v = await (await hub.get("/v1/slicer/version", headers=hub.h)).json()
    assert v["manifest_error"] and v["matches_manifest"] is None


# ----------------------------------------------------------------------------- preset values (the app's settings screen)
PRESET = ("/v1/slicer/preset?printer=sv08-max&machine=Sovol%20SV08%20MAX%200.4%20nozzle"
          "&process=0.20%20Std%20%40SV08&filament=Sov%20PLA")


async def test_preset_route_needs_the_token_and_names_what_is_missing(hub):
    assert (await hub.get(PRESET)).status == 401
    r = await hub.get("/v1/slicer/preset?printer=sv08-max", headers=hub.h)
    assert r.status == 422 and "Missing preset name" in (await r.json())["reason"]
    assert (await hub.get("/v1/slicer/preset?printer=nope", headers=hub.h)).status == 404
    r = await hub.get("/v1/slicer/preset?printer=sv08-max&machine=x&process=y&filament=z", headers=hub.h)
    assert r.status == 422 and (await r.json())["reason"]            # the hub's words, not a bare status


async def test_preset_route_serves_values_and_where_each_one_lives(hub):
    r = await hub.get(PRESET, headers=hub.h)
    j = await r.json()
    assert r.status == 200
    assert j["values"]["layer_height"] == "0.2" and j["source"]["layer_height"] == "process"
    assert j["values"]["sparse_infill_density"] == "15%"
    assert j["source"]["gcode_flavor"] == "machine" and j["values"]["gcode_flavor"] == "klipper"
    assert not {"from", "type", "name", "inherits", "instantiation"} & set(j["values"])
    assert j["machine"]["name"] == "Sovol SV08 MAX 0.4 nozzle" and j["filament"][0]["name"] == "Sov PLA"


def generated_tag(newer=False):
    """The tag of a settings list GENERATED for the OrcaSlicer this hub slices with. Since the move to 2.5.1 a generated
    list for any other version (and a made-up tag such as the old ``v-scope`` is one) is passed over for the bundled one
    (service.schema_choice, re-measured), so a test's generated list must name the active version. ``newer`` is a later
    file for the SAME version ("v2.5.1.0" sorts after "v2.5.1" and is still 2.5.1)."""
    return "v" + orca_choice.active().version + (".0" if newer else "")


def write_scoped_schema():
    """A schema that says which preset file holds each setting, as generator 3 writes it."""
    keys = {k: S.SettingDef(key=k, type=t, label=k, scope=sc, confidence="high")
            for k, t, sc in (("layer_height", "coFloat", "process"), ("wall_loops", "coInt", "process"),
                             ("enable_support", "coBool", "process"), ("filament_flow_ratio", "coFloats", "filament"),
                             ("retraction_length", "coFloats", "machine"), ("arrange", "coBool", None))}
    S.write_schema(S.Schema(tag=generated_tag(), source_sha256="", keys=keys, rename_map={}, conditional_rules=[],
                            obsolete_keys=[], coverage={}), paths.data_dir() / "slicer")


DEFAULTS = {"enable_support": "0", "filament_flow_ratio": ["0.98"], "retraction_length": ["0.8"], "arrange": "1",
            "some_unscoped_thing": "x"}


async def test_the_preset_route_reports_orcas_own_value_for_settings_the_presets_never_mention(hub, monkeypatch):
    write_scoped_schema()
    monkeypatch.setenv("FAKE_ORCA_DEFAULTS", json.dumps(DEFAULTS))
    j = await (await hub.get(PRESET, headers=hub.h)).json()
    assert j["defaults"] == {"enable_support": "0", "filament_flow_ratio": ["0.98"], "retraction_length": ["0.8"]}, \
        "only settings a slice can change: not `arrange` (a command-line option) and not an unknown key"
    assert j["source"]["enable_support"] == "process" and j["source"]["filament_flow_ratio"] == "filament"
    assert j["source"]["retraction_length"] == "machine"
    assert not set(j["defaults"]) & set(j["values"]), "a setting is either held by the preset or defaulted, never both"
    assert "defaults_error" not in j


async def test_a_default_the_route_offers_really_changes_when_the_slice_is_asked_to(hub, monkeypatch):
    write_scoped_schema()
    monkeypatch.setenv("FAKE_ORCA_DEFAULTS", json.dumps(DEFAULTS))
    j = await (await hub.get(PRESET, headers=hub.h)).json()
    r = await hub.post("/v1/slicer/slice", headers=hub.h, json=body(
        hub, overrides={"enable_support": "1", "filament_flow_ratio": ["0.9"]}))
    done = await wait_job(hub, (await r.json())["job_id"])
    assert done["state"] == "done"
    eff = done["result"]["override_effects"]
    assert eff["enable_support"]["applied"] is True and eff["enable_support"]["preset"] == "process"
    assert eff["filament_flow_ratio"]["applied"] is True and eff["filament_flow_ratio"]["preset"] == "filament"
    assert "enable_support" in j["defaults"] and "filament_flow_ratio" in j["defaults"]


async def test_without_scope_information_the_route_says_so_and_offers_no_defaults(hub):
    S.write_schema(S.build_schema(MINI, generated_tag()), paths.data_dir() / "slicer")
    j = await (await hub.get(PRESET, headers=hub.h)).json()
    assert "defaults" not in j and "Reinstall" in j["defaults_error"]
    assert "python" not in j["defaults_error"].lower() and "Preset.cpp" not in j["defaults_error"]   # a customer is never told to run a generator
    assert j["values"]["layer_height"] == "0.2", "what the preset holds is still served"


async def test_when_orca_cannot_be_asked_the_route_says_why_and_never_guesses(hub, monkeypatch):
    write_scoped_schema()
    monkeypatch.setenv("FAKE_ORCA_MODE", "silent_fail")
    j = await (await hub.get(PRESET, headers=hub.h)).json()
    assert "defaults" not in j and "unrecognised" not in j
    assert "OrcaSlicer failed" in j["defaults_error"]


async def test_orcas_answer_is_asked_for_once_per_combination(hub, monkeypatch, tmp_path):
    write_scoped_schema()
    rec = tmp_path / "argv.jsonl"
    monkeypatch.setenv("FAKE_ORCA_RECORD", str(rec))
    monkeypatch.setenv("FAKE_ORCA_DEFAULTS", json.dumps(DEFAULTS))
    await hub.get(PRESET, headers=hub.h)
    await hub.get(PRESET, headers=hub.h)
    assert len(rec.read_text().splitlines()) == 1, "the second look is free"
    assert not list((paths.data_dir() / "slicer" / "jobs").glob("defaults-*")), "the check run's files are cleaned up"


async def test_two_simultaneous_first_looks_share_one_orca_run(hub, monkeypatch, tmp_path):
    write_scoped_schema()
    rec = tmp_path / "argv.jsonl"
    monkeypatch.setenv("FAKE_ORCA_RECORD", str(rec))
    monkeypatch.setenv("FAKE_ORCA_DEFAULTS", json.dumps(DEFAULTS))
    a, b = await asyncio.gather(hub.get(PRESET, headers=hub.h), hub.get(PRESET, headers=hub.h))
    assert a.status == b.status == 200 and "defaults" in await a.json() and "defaults" in await b.json()
    assert len(rec.read_text().splitlines()) == 1, "nothing guarded the cache before: both looks ran Orca"


async def test_a_run_cancelled_mid_slice_still_removes_its_directory(hub, monkeypatch):
    write_scoped_schema()
    started = asyncio.Event()

    async def hung_slice(model, machine, process, fils, ov, plate, **kw):
        kw["workdir"].mkdir(parents=True, exist_ok=True)
        (kw["workdir"] / "partial").write_text("x")
        started.set()
        await asyncio.sleep(60)
    monkeypatch.setattr(hub.svc, "_slice", hung_slice)
    t = asyncio.ensure_future(hub.get(PRESET, headers=hub.h))
    await asyncio.wait_for(started.wait(), 10)
    await hub.svc.close()                          # the hub stops (or the customer leaves) mid-run
    t.cancel()
    assert not list((paths.data_dir() / "slicer" / "jobs").glob("defaults-*")), "the check run's directory leaked"


async def test_the_defaults_cache_is_keyed_on_the_schema_so_an_orca_upgrade_is_not_answered_from_the_old_one(hub, monkeypatch, tmp_path):
    write_scoped_schema()
    rec = tmp_path / "argv.jsonl"
    monkeypatch.setenv("FAKE_ORCA_RECORD", str(rec))
    await hub.get(PRESET, headers=hub.h)
    keys = {"layer_height": S.SettingDef(key="layer_height", type="coFloat", label="l", scope="process", confidence="high")}
    S.write_schema(S.Schema(tag=generated_tag(newer=True), source_sha256="", keys=keys, rename_map={}, conditional_rules=[],
                            obsolete_keys=[], coverage={}), paths.data_dir() / "slicer")
    await hub.get(PRESET, headers=hub.h)
    assert len(rec.read_text().splitlines()) == 2


async def test_settings_a_preset_holds_that_orca_does_not_define_are_reported_as_unrecognised(hub, monkeypatch):
    write_scoped_schema()

    async def fake_defaults(machine, process, fils):
        return {"layer_height": "0.2", "enable_support": "0"}, None          # Orca resolves no `wall_loops`
    monkeypatch.setattr(hub.svc, "defaults_for", fake_defaults)
    j = await (await hub.get(PRESET, headers=hub.h)).json()
    assert "wall_loops" in j["unrecognised"] and "layer_height" not in j["unrecognised"]


async def test_a_key_the_preset_route_offers_is_one_the_slice_accepts(hub):
    """The point of the route: a key in `values` can be overridden, and one not in it would be refused."""
    j = await (await hub.get(PRESET, headers=hub.h)).json()
    assert "wall_loops" in j["values"] and "no_such_setting_xyz" not in j["values"]
    r = await hub.post("/v1/slicer/slice", headers=hub.h, json=body(hub, overrides={"wall_loops": "4"}))
    done = await wait_job(hub, (await r.json())["job_id"])
    assert done["state"] == "done" and done["result"]["override_effects"]["wall_loops"]["applied"] is True


# ----------------------------------------------------------------------------- cancel (redesign)
async def test_cancel_really_stops_the_running_slicer_and_keeps_no_result(hub, monkeypatch, tmp_path):
    """The model page's "Cancel slicing": `POST /v1/slicer/jobs/{id}/cancel` kills the running OrcaSlicer (its whole process
    group: the child it started dies too) and the job says `cancelled` with no result, so nothing from it can be queued.
    MUTATION: make `SlicerService.cancel` only relabel the job (no `t.cancel()`) -> the fake Orca's child is still alive and
    the job still running -> red; drop `job.result = None` -> a result could appear -> red."""
    child_pid = tmp_path / "child.pid"
    monkeypatch.setenv("FAKE_ORCA_MODE", "hang")
    monkeypatch.setenv("FAKE_ORCA_CHILD_PID", str(child_pid))
    r = await hub.post("/v1/slicer/slice", json=body(hub), headers=hub.h)
    assert r.status in (200, 202), await r.text()
    job = (await r.json())["job_id"]
    for _ in range(200):                                       # the fake Orca is running and has started its child
        if child_pid.exists() and child_pid.read_text().strip():
            break
        await asyncio.sleep(0.05)
    pid = int(child_pid.read_text())
    r = await hub.post(f"/v1/slicer/jobs/{job}/cancel", headers=hub.h)
    assert r.status == 200, await r.text()
    j = await r.json()
    assert j["state"] == "cancelled" and "result" not in j, j
    gone = False
    for _ in range(100):
        try:
            os.kill(pid, 0)
            # a zombie still answers kill(0): treat "not running" by asking ps
            st = os.popen(f"ps -o stat= -p {pid}").read().strip()
            if not st or st.startswith("Z"):
                gone = True
                break
        except ProcessLookupError:
            gone = True
            break
        await asyncio.sleep(0.05)
    assert gone, "the slicer's own child process is still running"
    j = await (await hub.get(f"/v1/slicer/jobs/{job}", headers=hub.h)).json()
    assert j["state"] == "cancelled" and "result" not in j
    # Cancelling again, or a finished job, says so in words; an unknown job is 404.
    again = await hub.post(f"/v1/slicer/jobs/{job}/cancel", headers=hub.h)
    assert again.status == 409 and "already finished" in (await again.json())["reason"]
    assert (await hub.post("/v1/slicer/jobs/nope/cancel", headers=hub.h)).status == 404
    assert (await hub.post(f"/v1/slicer/jobs/{job}/cancel")).status == 401, "the bearer token is required"
