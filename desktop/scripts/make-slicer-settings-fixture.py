#!/usr/bin/env python3
"""Generate desktop/src-tauri/tests/fixtures/slicer_settings_wire.json from the hub's REAL code.

Same discipline as make-queue-fixture.py and the two before it: the Rust tests must not check a decoder
against the author's picture of the wire. So nothing the hub SAYS is typed here:

  * every answer is read off the hub's own `/v1/slicer/*` routes, served by `server.build_app` on a test
    client, over the hub's own `SlicerService`, `ProfileStore` and `runner.slice`;
  * the profile tree is the hub's own test tree (`tests/slicer_helpers.make_profiles` + `add_sovol` from
    `tests/test_slicer_server.py`), widened by one 0.6 mm nozzle for the Acme printer so the screen's
    "made for a different nozzle" and "machine change moves the profile" paths have something to act on.
    Those extra profile FILES are typed here (they are inputs); what the hub makes of them is not;
  * OrcaSlicer is the hub's own FAKE (`slicer_helpers.make_fake_orca`), which writes real G-code through
    the hub's own `Gcode` writer, so `predicted_time_s`, `filament_g`, `layer_count` and `object_height_mm`
    are measured off a file by `runner`, not typed. The failures are the fake's modes (`invalid_setting`,
    `silent_fail`, `noisy_fail`, `two_plates`), each producing the runner's own typed `SliceError`;
  * the queue refusal is the hub's own `POST /v1/queue` answer.

What is typed here, and is therefore a choice and not a measurement: printer names and ids, the model's
file name, the profile names in the 0.6 mm widening, and the free-text of nothing.

Not reproducible byte for byte: job ids are uuids and `elapsed_s` is a clock. Neither is read by a test.

Nothing under ~/.local/share/printerpilot is touched: every directory the hub uses is a throwaway one,
set BEFORE the hub is imported. No printer is contacted (the hub's printers are the hub's own test fakes).
Run with the hub's interpreter (it has aiohttp and pytest; Homebrew python3.11 does not):

  /Users/alex/code/PrinterPilot/hub/.venv/bin/python desktop/scripts/make-slicing-fixture.py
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

    # ---- the presets and what they hold
    q = "machine=Acme%20A1%20(0.4%20nozzle)&process=0.20mm%20Standard%20%40Acme%20A1%20(0.4%20nozzle)&filament=Acme%20PLA&printer=acme-a1&vendor=Acme"
    out["presets"] = (await get("/v1/slicer/presets?printer=acme-a1"))["body"]
    preset = (await get(f"/v1/slicer/preset?{q}"))
    assert preset["status"] == 200, preset
    out["preset"] = preset["body"]
    assert "defaults" in out["preset"], out["preset"].get("defaults_error")
    out["preset_unavailable"] = await get("/v1/slicer/preset?machine=Nope&process=Nope&filament=Nope&printer=acme-a1")

    # ---- the schema, as served (labels, units, choice names, pages, groups); trimmed to the keys the fixture uses
    schema = (await get("/v1/slicer/schema"))
    assert schema["status"] == 200
    full = schema["body"]["keys"]
    held = set(out["preset"]["values"]) | set(out["preset"]["defaults"])
    want = set(KEYS) | held
    out["schema"] = {k: v for k, v in schema["body"].items() if k != "keys"}
    out["schema"]["keys"] = {k: full[k] for k in sorted(want) if k in full}
    # the full schema's size and page list, so a test can say the trim did not hide a page
    out["schema_full_count"] = len(full)
    missing = sorted(k for k in KEYS if k not in full)
    assert not missing, f"keys the fixture wants are not in the hub's schema: {missing}"

    # ---- slices with changes
    base = {"model_path": str(model), "printer": "acme-a1", "vendor": "Acme", "machine": "Acme A1 (0.4 nozzle)",
            "process": "0.20mm Standard @Acme A1 (0.4 nozzle)", "filament": "Acme PLA"}
    out["slice_body"] = {**base, "overrides": {"wall_loops": "4", "brim_type": "outer_only", "enable_support": "1"}}
    acc = await call("POST", "/v1/slicer/slice", out["slice_body"])
    assert acc["status"] == 202, acc
    out["slice_accepted"] = acc["body"]
    out["slice_job"] = await wait(acc["body"]["job_id"])
    assert out["slice_job"]["request"]["overrides"], out["slice_job"]["request"]
    out["slice_refused_unknown_key"] = await call("POST", "/v1/slicer/slice", {**base, "overrides": {"no_such_setting": "1"}})

    # ---- saved presets, through the hub's own routes
    mp = "/v1/slicer/my-presets"
    out["my_empty"] = await get(f"{mp}?printer=acme-a1")
    mine = {"name": "Strong walls", "printer": "acme-a1", "vendor": "Acme", "machine": base["machine"],
            "process": base["process"], "filament": "Acme PLA", "overrides": {"wall_loops": "5", "sparse_infill_density": "40%"}}
    out["my_create_body"] = mine
    out["my_created"] = await call("POST", mp, mine)
    assert out["my_created"]["status"] == 201, out["my_created"]
    out["my_duplicate"] = await call("POST", mp, {**mine, "name": "strong WALLS"})
    assert out["my_duplicate"]["status"] == 409
    out["my_bad_key"] = await call("POST", mp, {**mine, "name": "Typo", "overrides": {"wal_loops": "5"}})
    assert out["my_bad_key"]["status"] == 422
    pid = out["my_created"]["body"]["id"]
    out["my_updated"] = await call("PUT", f"{mp}/{pid}", {"overrides": {"wall_loops": "6"}})
    assert out["my_updated"]["status"] == 200
    other = await call("POST", mp, {**mine, "name": "Spare", "printer": "elsewhere", "overrides": {}})
    out["my_list"] = await get(f"{mp}?printer=acme-a1")
    assert [p["name"] for p in out["my_list"]["body"]["presets"]] == ["Strong walls"], out["my_list"]
    out["my_list_all"] = await get(mp)

    out["driver_sent"] = {pid: list(getattr(mgr.drivers[pid], "sent", [])) for pid in printers}
    assert all(not v for v in out["driver_sent"].values()), out["driver_sent"]
    await svc.close()
    await ctx.cameras.close()
    await client.close()
    return out


# The settings the fixture keeps from the schema, beyond whatever the presets hold: one of every control the editor draws
# (switch, choice, whole number, decimal, percent, per-extruder list, text, a point, a setting that is not a slice
# setting, a credential), spread over several pages and groups.
KEYS = ["layer_height", "wall_loops", "sparse_infill_density", "sparse_infill_pattern", "seam_position", "enable_support",
        "support_type", "brim_type", "skirt_loops", "ironing_type", "wall_generator", "outer_wall_speed",
        "retraction_length", "filament_flow_ratio", "nozzle_diameter", "printable_area", "machine_start_gcode",
        "print_time", "printhost_apikey", "top_surface_pattern", "enable_prime_tower"]

out = asyncio.run(main())
dest = ROOT / "desktop" / "src-tauri" / "tests" / "fixtures" / "slicer_settings_wire.json"
dest.write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")
print("wrote", dest, "| schema keys:", len(out["schema"]["keys"]), "of", out["schema_full_count"],
      "| preset values:", len(out["preset"]["values"]), "defaults:", len(out["preset"]["defaults"]))
