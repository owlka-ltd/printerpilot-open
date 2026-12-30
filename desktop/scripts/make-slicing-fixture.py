#!/usr/bin/env python3
"""Generate desktop/src-tauri/tests/fixtures/slicing_wire.json from the hub's REAL code.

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
    app_dir = tmp / "Orca.app"
    (app_dir / "Contents").mkdir(parents=True)
    (app_dir / "Contents" / "Info.plist").write_bytes(plistlib.dumps({"CFBundleShortVersionString": "2.4.2"}))
    mstore = ManifestStore(app=app_dir, profiles=store, manifest_path=tmp / "blessed.json",
                           schema_dir=paths.data_dir() / "slicer")
    gate = asyncio.Event()
    gate.set()

    async def gated_slice(*a, **kw):                       # lets this script hold a slice "running"
        await gate.wait()
        return await runner.slice(*a, **kw)

    svc = SlicerService(profiles=store, manifests=mstore, orca_path=str(fake), timeout_s=30, slice_fn=gated_slice)
    mgr = Manager(MemoryStore(), store=RecordingStore(min_free_bytes=1), driver_factory=lambda fam: ManagedFake)
    printers = {
        "acme-a1": {"id": "acme-a1", "name": "Acme A1", "colour": "#fff", "family": "moonraker", "host": "fake.local",
                    "brand": "Acme", "model": "A1", "shape": "corexy_enclosed"},
        "sv08-max": {"id": "sv08-max", "name": "SV08 Max", "colour": "#fff", "family": "moonraker", "host": "fake2.local",
                     "brand": "Sovol", "model": "SV08 MAX", "shape": "corexy_enclosed"},
        # A printer Orca ships no profile for: the hub answers matched_models: [] and three empty lists.
        "mystery": {"id": "mystery", "name": "Garage Printer", "colour": "#fff", "family": "moonraker", "host": "fake3.local",
                    "brand": "Nobody", "model": "Nothing 9000", "shape": "corexy_enclosed"},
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
    out: dict = {"model_path": str(model), "model_name": model.name}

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

    # ---- what the hub says about printers' presets
    out["presets"] = {pid: (await get(f"/v1/slicer/presets?printer={pid}"))["body"] for pid in printers}
    assert out["presets"]["mystery"]["matched_models"] == []
    assert len(out["presets"]["acme-a1"]["machine"]) == 2, "the 0.6 widening did not reach the hub's answer"
    out["presets_unknown_printer"] = await get("/v1/slicer/presets?printer=nope")

    base = {"model_path": str(model), "printer": "acme-a1", "vendor": "Acme", "machine": "Acme A1 (0.4 nozzle)",
            "process": "0.20mm Standard @Acme A1 (0.4 nozzle)", "filament": "Acme PLA"}
    jobs: dict = {}

    # a slice held part-way, so the hub's own "running" answer is captured
    gate.clear()
    accepted = await post("/v1/slicer/slice", base)
    assert accepted["status"] == 202, accepted
    out["accepted"] = accepted["body"]
    await asyncio.sleep(0.2)
    jobs["running"] = (await get(f"/v1/slicer/jobs/{accepted['body']['job_id']}"))["body"]
    assert jobs["running"]["state"] in ("queued", "running"), jobs["running"]
    gate.set()
    jobs["done"] = await wait(accepted["body"]["job_id"])
    assert jobs["done"]["state"] == "done" and jobs["done"]["result"]["ok"]

    # the same job, asked about after the hub forgot it
    out["job_unknown"] = await get("/v1/slicer/jobs/doesnotexist")

    # failures: each is the runner's own typed SliceError, produced by the fake Orca's mode
    for name, mode in (("failed_invalid_setting", "invalid_setting"), ("failed_silent", "silent_fail"),
                       ("failed_noisy", "noisy_fail")):
        os.environ["FAKE_ORCA_MODE"] = mode
        r = await post("/v1/slicer/slice", base)
        jobs[name] = await wait(r["body"]["job_id"])
        assert jobs[name]["state"] == "failed", (name, jobs[name])
    # a multi-plate file: Orca slices all, the hub reports the first
    os.environ["FAKE_ORCA_MODE"] = "two_plates"
    r = await post("/v1/slicer/slice", base)
    jobs["done_two_plates"] = await wait(r["body"]["job_id"])
    assert jobs["done_two_plates"]["result"]["plate_count"] == 2
    os.environ.pop("FAKE_ORCA_MODE", None)
    # a slice Orca has reported a percentage for (the fake's pipe_progress mode writes 42% then 87% to Orca's pipe)
    os.environ["FAKE_ORCA_MODE"] = "pipe_progress"
    r = await post("/v1/slicer/slice", base)
    end = time.monotonic() + 10
    while time.monotonic() < end:
        j = (await get(f"/v1/slicer/jobs/{r['body']['job_id']}"))["body"]
        if j["progress"]["percent"] is not None and j["state"] == "running":
            jobs["running_with_percent"] = j
            break
        await asyncio.sleep(0.02)
    assert "running_with_percent" in jobs, "never caught the slice mid-way"
    await wait(r["body"]["job_id"])
    os.environ.pop("FAKE_ORCA_MODE", None)
    out["jobs"] = jobs

    # ---- refusals, in the hub's own words
    out["refused_not_a_model"] = await post("/v1/slicer/slice", {**base, "model_path": str(tmp / "nowhere.stl")})
    out["refused_no_printer"] = await post("/v1/slicer/slice", {**base, "printer": "nope"})
    out["refused_bad_preset"] = await post("/v1/slicer/slice", {**base, "process": "No Such Profile"})
    assert out["refused_not_a_model"]["status"] == 422

    # ---- the queue add that follows a good slice
    gc = jobs["done"]["result"]["gcode_path"]
    out["queue_add_refused"] = await post("/v1/queue", {"path": gc})            # no prepared_for: the hub's own 422
    out["queue_add_ok"] = await post("/v1/queue", {"path": gc, "prepared_for": "acme-a1", "name": "Dragon Egg"})
    out["queue_add_ok_status_note"] = "see queue_add_ok.status; a hub whose queue is not wired answers its own error"

    # the hub's own record of what it was asked, to pin that nothing here reached a printer
    out["driver_sent"] = {pid: list(getattr(mgr.drivers[pid], "sent", [])) for pid in printers}
    assert all(not v for v in out["driver_sent"].values()), out["driver_sent"]

    # What `GET /v1/printers` carries for each of these printers, built by the hub's own `models.blank_printer` and
    # checked by its own `validate_printer`, as make-queue-fixture.py does. (The route itself is not used: over the
    # test drivers it reports their placeholder brand and name, not the entries above.)
    out["printers"] = []
    for entry in printers.values():
        pr = models.blank_printer({k: entry[k] for k in ("id", "name", "family", "brand", "model")})
        pr.update(online=True, state="idle", tier="full", capabilities=["status", "start"])
        assert not models.validate_printer(pr), models.validate_printer(pr)
        out["printers"].append(pr)
    await svc.close()
    await ctx.cameras.close()
    await client.close()
    return out


out = asyncio.run(main())
dest = ROOT / "desktop" / "src-tauri" / "tests" / "fixtures" / "slicing_wire.json"
dest.write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")
print("wrote", dest, "jobs:", ", ".join(sorted(out["jobs"])), "| queue add:", out["queue_add_ok"]["status"],
      "| queue refusal:", out["queue_add_refused"]["status"])
