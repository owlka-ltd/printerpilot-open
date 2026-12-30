#!/usr/bin/env python3
"""Generate desktop/src-tauri/tests/fixtures/calibration_wire.json from the hub's REAL code (slice 15a).

Same discipline as make-slicing-fixture.py, whose setup this copies: nothing the hub SAYS is typed here.

  * the list, the start replies, the refusals and every job are read off the hub's own `/v1/slicer/calibrations*` and
    `/v1/slicer/jobs/{id}` routes, served by `server.build_app` on a test client over the hub's own `SlicerService`,
    `calibration.py` and `ProfileStore`;
  * the calibration MODELS are stand-in files (the hub's own tests do the same, `fake_calib`): `describe()` only needs them
    to EXIST for a test to be offered. OrcaSlicer is the hub's own FAKE (`make_fake_orca`).

WHAT IS PATCHED, said plainly, because it is the one place a fixture value is not the hub's own:
  * the fake Orca saves no mesh, so the hub's real job FAILS at "making the calibration model" ("Nothing was sliced"). That
    real failed job is captured as `jobs.failed_no_model`.
  * for the `done` jobs only, `SlicerService._calibration_project` is replaced by a function that returns a stand-in project
    (and, for the flow test, fills `plan.per_object` through the hub's own `calibration.flow_ratio_for` for tile names in
    Orca's own `flowrate_m5` spelling), and `calibration.verify` is replaced by one returning the SAME sentence the hub's
    `verify` returns on success ("All N steps are in the finished file."), because the fake's G-code has no steps. The bands,
    `how_to_read`, `params`, notes, `height_mm` and every key of `request.calibration` are the hub's own `Plan.summary()`.
    The real-Orca path is covered by the hub's own `test_real_orca_*` tests, which need the real app.

Not reproducible byte for byte: job ids are uuids and `elapsed_s` is a clock. Neither is read by a test.
Nothing under ~/.local/share/printerpilot is touched; no printer is contacted. Run with the hub's interpreter:

  /Users/alex/code/PrinterPilot/hub/.venv/bin/python desktop/scripts/make-calibration-fixture.py
"""
import asyncio
import json
import os
import plistlib
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
tmp = Path(tempfile.mkdtemp(prefix="pp-calibration-fixture-"))
for var, name in (("PRINTERPILOT_DATA_DIR", "data"), ("PRINTERPILOT_CONFIG_DIR", "config"),
                  ("PRINTERPILOT_CLAUDE_DIR", "claude")):
    (tmp / name).mkdir()
    os.environ[var] = str(tmp / name)
os.environ["PRINTERPILOT_FOLDER_DIR"] = str(tmp / "PrinterPilot")
os.environ["PRINTERPILOT_TRASH_DIR"] = str(tmp / "Trash")
os.environ["PRINTERPILOT_NO_AI_AUTOSETUP"] = "1"

sys.path.insert(0, str(ROOT / "hub"))
sys.path.insert(0, str(ROOT / "hub" / "tests"))

from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

from printerpilot_hub import models, paths  # noqa: E402
from printerpilot_hub.audit import AuditLog  # noqa: E402
from printerpilot_hub.auth import TokenStore  # noqa: E402
from printerpilot_hub.camera import CameraHub  # noqa: E402
from printerpilot_hub.credentials import MemoryStore  # noqa: E402
from printerpilot_hub.executor import Executor  # noqa: E402
from printerpilot_hub.manager import Manager  # noqa: E402
from printerpilot_hub.recorder import RecordingStore  # noqa: E402
from printerpilot_hub.server import Context, build_app  # noqa: E402
from printerpilot_hub.slicer import calibration as calib  # noqa: E402
from printerpilot_hub.slicer import runner  # noqa: E402
from printerpilot_hub.slicer.manifest import ManifestStore  # noqa: E402
from printerpilot_hub.slicer.profiles import ProfileStore  # noqa: E402
from printerpilot_hub.slicer.service import SlicerService  # noqa: E402

from fakes import FakeDriver, ManagedFake  # noqa: E402
from slicer_helpers import make_cube, make_fake_orca, make_profiles, pillar_gcode  # noqa: E402
from test_slicer_server import add_sovol  # noqa: E402
from test_slicer_calibration import fake_calib  # noqa: E402


async def main() -> dict:
    root = make_profiles(tmp / "profiles")
    add_sovol(root)
    store = ProfileStore(root, rename_map={"enable_wipe_tower": "enable_prime_tower"})
    fake = make_fake_orca(tmp / "fake-orca")
    gcode = pillar_gcode(tmp / "plate.gcode", wide=True, time="1h 2m 3s", grams=36.4)
    os.environ["FAKE_ORCA_GCODE"] = str(gcode)
    os.environ.pop("FAKE_ORCA_MODE", None)
    os.environ["PRINTERPILOT_ORCA_CALIB"] = str(fake_calib(tmp / "calib"))
    app_dir = tmp / "Orca.app"
    (app_dir / "Contents").mkdir(parents=True)
    (app_dir / "Contents" / "Info.plist").write_bytes(plistlib.dumps({"CFBundleShortVersionString": "2.4.2"}))
    mstore = ManifestStore(app=app_dir, profiles=store, manifest_path=tmp / "blessed.json",
                           schema_dir=paths.data_dir() / "slicer")
    gate = asyncio.Event()
    gate.set()

    async def gated_slice(*a, **kw):
        await gate.wait()
        return await runner.slice(*a, **kw)

    svc = SlicerService(profiles=store, manifests=mstore, orca_path=str(fake), timeout_s=30, slice_fn=gated_slice)
    mgr = Manager(MemoryStore(), store=RecordingStore(min_free_bytes=1), driver_factory=lambda fam: ManagedFake)
    printers = {
        "acme-a1": {"id": "acme-a1", "name": "Acme A1", "colour": "#fff", "family": "moonraker", "host": "fake.local",
                    "brand": "Acme", "model": "A1", "shape": "corexy_enclosed"},
        "mystery": {"id": "mystery", "name": "Garage Printer", "colour": "#fff", "family": "moonraker", "host": "fake3.local",
                    "brand": "Nobody", "model": "Nothing 9000", "shape": "corexy_enclosed"},
    }
    for pid, entry in printers.items():
        mgr.entries[pid] = entry
        mgr.drivers[pid] = FakeDriver(pid, "idle")
        mgr.connected.add(pid)
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=RecordingStore(min_free_bytes=1), tokens=TokenStore(), started=time.time(), slicer=svc)
    token = ctx.tokens.create("fixture")
    client = TestClient(TestServer(build_app(ctx)))
    await client.start_server()
    h = {"Authorization": f"Bearer {token}"}
    out: dict = {}

    async def get(path):
        r = await client.get(path, headers=h)
        return {"status": r.status, "body": await r.json()}

    async def post(path, body):
        r = await client.post(path, headers=h, json=body)
        return {"status": r.status, "body": await r.json()}

    async def wait(job_id, secs=20):
        end = time.monotonic() + secs
        while time.monotonic() < end:
            j = (await get(f"/v1/slicer/jobs/{job_id}"))["body"]
            if j["state"] not in ("queued", "running"):
                return j
            await asyncio.sleep(0.05)
        raise AssertionError("slice stuck")

    # ---- the list, as the hub makes it
    out["presets"] = (await get("/v1/slicer/presets?printer=acme-a1"))["body"]
    out["list_with_filament"] = await get("/v1/slicer/calibrations?printer=acme-a1&filament=Acme%20PLA")
    out["list_no_filament"] = await get("/v1/slicer/calibrations?printer=acme-a1")
    out["list_unprofiled_printer"] = await get("/v1/slicer/calibrations?printer=mystery")
    out["list_no_printer"] = await get("/v1/slicer/calibrations")
    out["list_unknown_printer"] = await get("/v1/slicer/calibrations?printer=nope")
    assert out["list_with_filament"]["status"] == 200, out["list_with_filament"]
    tests = {t["id"]: t for t in out["list_with_filament"]["body"]["tests"]}
    assert tests["temperature_tower"]["available"], tests["temperature_tower"]

    base = {"printer": "acme-a1", "filament": "Acme PLA"}
    # ---- refusals, in the hub's own words
    out["refused_bad_step"] = await post("/v1/slicer/calibrations/temperature_tower", {**base, "params": {"start": 191}})
    out["refused_unknown_test"] = await post("/v1/slicer/calibrations/nope", {**base, "params": {}})
    out["refused_not_offered"] = await post("/v1/slicer/calibrations/retraction_tower", {**base, "params": {}})
    out["refused_no_printer"] = await post("/v1/slicer/calibrations/temperature_tower", {"filament": "Acme PLA", "params": {}})
    assert not svc.jobs, "a refusal must start nothing"

    jobs: dict = {}
    # ---- the real job, held mid-way, then failing at "making the calibration model" (the fake Orca saves no mesh)
    gate.clear()
    started = await post("/v1/slicer/calibrations/temperature_tower", {**base, "params": {"end": 200}})
    assert started["status"] == 202, started
    out["started"] = started["body"]
    jobs["failed_no_model"] = await wait(started["body"]["job_id"])
    assert jobs["failed_no_model"]["state"] == "failed", jobs["failed_no_model"]
    gate.set()

    # ---- done jobs (see the docstring: the model step and the final check are patched; everything else is the hub's)
    real_verify = calib.verify

    async def stand_in_project(self, job, plan, model, machine, process, fils, target):
        if plan.flow is not None:
            for name in ("flowrate_m5", "flowrate_0", "flowrate_5"):
                plan.per_object[name] = {"print_flow_ratio": f"{calib.flow_ratio_for(name, *plan.flow):.6g}"}
        return make_cube(tmp / "stand-in.stl")

    def stand_in_verify(plan, gcode_path):
        n = len([b for b in plan.bands if b.gcode]) or len(plan.per_object) or len(plan.bands)
        return True, f"All {n} steps are in the finished file.", {}

    SlicerService._calibration_project, original = stand_in_project, SlicerService._calibration_project
    calib.verify = stand_in_verify
    try:
        for name, test, params in (("done_temperature", "temperature_tower", {"end": 200}),
                                   ("done_flow", "flow_pass1", {}),
                                   ("done_speed", "max_volumetric_speed", {})):
            r = await post(f"/v1/slicer/calibrations/{test}", {**base, "params": params})
            assert r["status"] == 202, (test, r)
            jobs[name] = await wait(r["body"]["job_id"])
            assert jobs[name]["state"] == "done", (name, jobs[name])
        # a done job held "running" with a percentage, for the poll
        gate.clear()
        r = await post("/v1/slicer/calibrations/temperature_tower", {**base, "params": {"end": 200}})
        await asyncio.sleep(0.2)
        jobs["running"] = (await get(f"/v1/slicer/jobs/{r['body']['job_id']}"))["body"]
        assert jobs["running"]["state"] in ("queued", "running"), jobs["running"]
        gate.set()
        await wait(r["body"]["job_id"])
    finally:
        SlicerService._calibration_project = original
        calib.verify = real_verify
    out["jobs"] = jobs

    # the queue add that follows a good test
    gc = jobs["done_temperature"]["result"]["gcode_path"]
    out["queue_add_ok"] = await post("/v1/queue", {"path": gc, "prepared_for": "acme-a1", "name": "Temperature tower"})

    out["driver_sent"] = {pid: list(getattr(mgr.drivers[pid], "sent", [])) for pid in printers}
    assert all(not v for v in out["driver_sent"].values()), out["driver_sent"]
    out["printers"] = []
    for entry in printers.values():
        pr = models.blank_printer({k: entry[k] for k in ("id", "name", "family", "brand", "model")})
        pr.update(online=True, state="idle", tier="full", capabilities=["status", "start"])
        out["printers"].append(pr)
    await svc.close()
    await ctx.cameras.close()
    await client.close()
    return out


out = asyncio.run(main())
dest = ROOT / "desktop" / "src-tauri" / "tests" / "fixtures" / "calibration_wire.json"
dest.write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")
print("wrote", dest, "jobs:", ", ".join(sorted(out["jobs"])), "| queue add:", out["queue_add_ok"]["status"])
