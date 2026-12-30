#!/usr/bin/env python3
"""Generate desktop/src-tauri/tests/fixtures/slice_ask_wire.json from the hub's REAL code (slice 12c/12e).

Same discipline as make-slicer-settings-fixture.py, whose world this reuses (the hub's own routes, profile store and
fake Orca, throwaway directories, no printer contacted). On top of it this records:

  * `POST /v1/slicer/slice` carrying a `plate` object (what the Plate section sends), accepted by the hub;
  * `POST /v1/ask/slice` with a SCRIPTED model (the hub's own `SeqProvider`, no network, no Claude): one answer that
    applies two settings and holds a start-G-code change for the customer's yes, one that switches the filament, and one
    where every edit is refused;
  * `POST /v1/slicer/slice` with `proposals` + `confirmed` (the one tap that applies a held change);
  * `GET /v1/slicer/jobs/{id}/plan` for a job that changed settings (the plan card), and for one that changed none
    (the hub's own 404 sentence).

What is typed here is the scripted model's words and the model file name: inputs, not measurements.
Run with the hub's interpreter:

  /Users/alex/code/PrinterPilot/hub/.venv/bin/python desktop/scripts/make-slice-ask-fixture.py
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
tmp = Path(tempfile.mkdtemp(prefix="pp-slicing-fixture-"))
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
from printerpilot_hub.slicer import runner  # noqa: E402
from printerpilot_hub.slicer.manifest import ManifestStore  # noqa: E402
from printerpilot_hub.slicer.profiles import ProfileStore  # noqa: E402
from printerpilot_hub.slicer.service import SlicerService  # noqa: E402

from fakes import FakeDriver, ManagedFake  # noqa: E402
from ask_helpers import SeqProvider, edits, install  # noqa: E402
from slicer_helpers import make_cube, make_fake_orca, make_profiles, pillar_gcode, write_json  # noqa: E402
from test_slicer_server import add_sovol  # noqa: E402


def widen_acme(root: Path) -> None:
    """A 0.6 mm nozzle for the Acme A1, and a 0.6 mm process for it. Inputs only."""
    index = json.loads((root / "Acme.json").read_text())
    index["machine_list"].append({"name": "Acme A1 (0.6 nozzle)", "sub_path": "machine/Acme A1 (0.6 nozzle).json"})
    write_json(root / "Acme" / "machine" / "Acme A1 (0.6 nozzle).json", {
        "type": "machine", "name": "Acme A1 (0.6 nozzle)", "from": "system", "instantiation": "true",
        "inherits": "fdm_acme", "printer_model": "Acme A1", "printer_variant": "0.6", "nozzle_diameter": ["0.6"]})
    # Orca names a print profile for the machine it was made for, "... @Acme A1 (0.4 nozzle)": the app reads that
    # tag, and the hub's test tree does not name its profiles that way, so one per nozzle is added in Orca's style.
    for nozzle, layer in (("0.4", "0.20"), ("0.6", "0.30")):
        name = f"{layer}mm Standard @Acme A1 ({nozzle} nozzle)"
        index["process_list"].append({"name": name, "sub_path": f"process/{name}.json"})
        write_json(root / "Acme" / "process" / f"{name}.json", {
            "type": "process", "name": name, "from": "system", "instantiation": "true", "inherits": "fdm_process",
            "layer_height": layer, "compatible_printers": [f"Acme A1 ({nozzle} nozzle)"]})
    write_json(root / "Acme.json", index)
    # The 0.6 machine also takes the Acme filament.
    f = json.loads((root / "Acme" / "filament" / "Acme PLA.json").read_text())
    f["compatible_printers"] = ["Acme A1 (0.4 nozzle)", "Acme A1 (0.6 nozzle)"]
    write_json(root / "Acme" / "filament" / "Acme PLA.json", f)


async def main() -> dict:
    root = make_profiles(tmp / "profiles")
    add_sovol(root)
    widen_acme(root)
    store = ProfileStore(root, rename_map={"enable_wipe_tower": "enable_prime_tower"})
    fake = make_fake_orca(tmp / "fake-orca")
    gcode = pillar_gcode(tmp / "plate.gcode", wide=True, time="2h 14m 5s", grams=36.4)
    os.environ["FAKE_ORCA_GCODE"] = str(gcode)
    os.environ.pop("FAKE_ORCA_MODE", None)
    # What Orca itself would use for settings no preset mentions: INPUT to the fake, like the profile files. Which of
    # these the hub then offers, and where it says each lives, is the hub's own work (`defaults`, `source`).
    os.environ["FAKE_ORCA_DEFAULTS"] = json.dumps({
        "brim_type": "auto_brim", "seam_position": "aligned", "enable_support": "0", "support_type": "tree(auto)",
        "sparse_infill_pattern": "gyroid", "top_surface_pattern": "monotonic", "skirt_loops": "1",
        "retraction_length": ["0.8"], "filament_flow_ratio": ["0.98"], "ironing_type": "no ironing",
        "wall_generator": "arachne", "enable_prime_tower": "0"})
    app_dir = tmp / "Orca.app"
    (app_dir / "Contents").mkdir(parents=True)
    (app_dir / "Contents" / "Info.plist").write_bytes(plistlib.dumps({"CFBundleShortVersionString": "2.4.2"}))
    mstore = ManifestStore(app=app_dir, profiles=store, manifest_path=tmp / "blessed.json",
                           schema_dir=paths.data_dir() / "slicer")
    svc = SlicerService(profiles=store, manifests=mstore, orca_path=str(fake), timeout_s=30)
    mgr = Manager(MemoryStore(), store=RecordingStore(min_free_bytes=1), driver_factory=lambda fam: ManagedFake)
    printers = {
        "acme-a1": {"id": "acme-a1", "name": "Acme A1", "colour": "#fff", "family": "moonraker", "host": "fake.local",
                    "brand": "Acme", "model": "A1", "shape": "corexy_enclosed"},
    }
    for pid, entry in printers.items():
        mgr.entries[pid] = entry
        mgr.drivers[pid] = FakeDriver(pid, "idle")
        mgr.connected.add(pid)
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=mgr.store if hasattr(mgr, "store") else RecordingStore(min_free_bytes=1), tokens=TokenStore(),
                  started=time.time(), slicer=svc)
    token = ctx.tokens.create("fixture")
    client = TestClient(TestServer(build_app(ctx)))
    await client.start_server()
    h = {"Authorization": f"Bearer {token}"}
    model = make_cube(tmp / "Dragon Egg.stl")
    out: dict = {"model_path": str(model)}

    async def get(path):
        r = await client.get(path, headers=h)
        return {"status": r.status, "body": await r.json()}

    async def call(method, path, body=None):
        r = await client.request(method, path, headers=h, json=body)
        return {"status": r.status, "body": await r.json()}

    async def wait(job_id, secs=20):
        end = time.monotonic() + secs
        while time.monotonic() < end:
            j = (await get(f"/v1/slicer/jobs/{job_id}"))["body"]
            if j["state"] not in ("queued", "running"):
                return j
            await asyncio.sleep(0.05)
        raise AssertionError("slice stuck")

    async def wait(job_id, secs=20):
        end = time.monotonic() + secs
        while time.monotonic() < end:
            j = (await get(f"/v1/slicer/jobs/{job_id}"))["body"]
            if j["state"] not in ("queued", "running"):
                return j
            await asyncio.sleep(0.05)
        raise AssertionError("slice stuck")

    out["presets"] = (await get("/v1/slicer/presets?printer=acme-a1"))["body"]
    base = {"model_path": str(model), "printer": "acme-a1", "vendor": "Acme", "machine": "Acme A1 (0.4 nozzle)",
            "process": "0.20mm Standard @Acme A1 (0.4 nozzle)", "filament": "Acme PLA"}
    out["base_body"] = base

    # ---- the Plate section: only what the customer changed is sent, as a `plate` object
    plate = {"arrange": False, "orient": True, "rotate": 90, "rotate_x": 15, "rotate_y": -30, "scale": 1.5, "clone_objects": "3"}
    out["plate_body"] = {**base, "plate": plate}
    acc = await call("POST", "/v1/slicer/slice", out["plate_body"])
    assert acc["status"] == 202, acc
    out["plate_accepted"] = acc["body"]
    out["plate_job"] = await wait(acc["body"]["job_id"])
    assert out["plate_job"]["state"] == "done", out["plate_job"]

    # ---- a slice with nothing changed: no plan, and the hub's own 404 sentence
    plain = await call("POST", "/v1/slicer/slice", base)
    plain_job = await wait(plain["body"]["job_id"])
    assert plain_job["has_plan"] is False
    out["plain_job"] = plain_job
    out["plan_none"] = await get(f"/v1/slicer/jobs/{plain_job['job_id']}/plan")
    assert out["plan_none"]["status"] == 404, out["plan_none"]
    out["plan_unknown_job"] = await get("/v1/slicer/jobs/nosuchjob/plan")

    # ---- ask for a change
    ai = install(ctx, SeqProvider(
        edits(("wall_loops", 4, "thin arms need more outlines"), ("sparse_infill_density", 40, "a denser inside makes it stronger"),
              ("machine_start_gcode", "G28\nM300 S440 P200\n", "beep once when the print begins")),
        edits(("preset:filament", "Generic PLA", "this is the plain PLA your printer is tuned for")),
        edits(("sparse_infill_density", 900, "way denser"),("not_a_setting", 1, "an invented one")),
        edits(("wall_loops", 3, "a little stronger")),
    ))
    ask_body = {**base, "request": "make this stronger", "plate": {"orient": True}}
    out["ask_body"] = ask_body
    asked = await call("POST", "/v1/ask/slice", ask_body)
    assert asked["status"] == 202 and asked["body"]["started"] is True, asked
    assert asked["body"]["ai"]["needs_confirmation"], asked
    out["ask_answer"] = asked
    out["ask_job"] = await wait(asked["body"]["job"]["job_id"])
    assert out["ask_job"]["has_plan"], out["ask_job"]
    out["ask_plan"] = await get(f"/v1/slicer/jobs/{out['ask_job']['job_id']}/plan")
    assert out["ask_plan"]["status"] == 200, out["ask_plan"]

    held = asked["body"]["ai"]["needs_confirmation"][0]
    apply_body = {**base, "overrides": {"wall_loops": "4", "sparse_infill_density": "40%"},
                  "proposals": [held["edit"]], "confirmed": [held["confirm"]]}
    out["apply_held_body"] = apply_body
    applied = await call("POST", "/v1/slicer/slice", apply_body)
    assert applied["status"] == 202, applied
    out["apply_held_accepted"] = applied["body"]
    out["apply_held_job"] = await wait(applied["body"]["job_id"])
    unconfirmed = await call("POST", "/v1/slicer/slice", {**apply_body, "confirmed": []})
    assert unconfirmed["status"] == 422, unconfirmed
    out["apply_held_unconfirmed"] = unconfirmed

    out["ask_preset_switch"] = await call("POST", "/v1/ask/slice", {**base, "request": "use plain PLA"})
    assert out["ask_preset_switch"]["body"]["ai"]["presets"], out["ask_preset_switch"]
    await wait(out["ask_preset_switch"]["body"]["job"]["job_id"])
    out["ask_all_refused"] = await call("POST", "/v1/ask/slice", {**base, "request": "much faster"})
    assert out["ask_all_refused"]["body"]["started"] is False, out["ask_all_refused"]
    out["ask_sent_to_model"] = len(ai.calls)
    out["ask_empty"] = await call("POST", "/v1/ask/slice", {**base, "request": "   "})

    out["driver_sent"] = {pid: list(getattr(mgr.drivers[pid], "sent", [])) for pid in printers}
    assert all(not v for v in out["driver_sent"].values()), out["driver_sent"]
    await svc.close()
    await ctx.cameras.close()
    await client.close()
    return out


async def guarded():
    # A failed assertion inside main() would otherwise be reported only after asyncio's cleanup, which can wait on the
    # hub's own background tasks: say what failed first.
    try:
        return await main()
    except BaseException:
        import traceback
        traceback.print_exc()
        sys.stderr.flush()
        os._exit(1)


out = asyncio.run(guarded())
dest = ROOT / "desktop" / "src-tauri" / "tests" / "fixtures" / "slice_ask_wire.json"
dest.write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")
print("wrote", dest)
