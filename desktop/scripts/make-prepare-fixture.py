#!/usr/bin/env python3
"""Generate desktop/src-tauri/tests/fixtures/prepare_wire.json from the hub's REAL code.

Same discipline as make-slicing-fixture.py: the Rust tests for the Make tab's Prepare flow (`make.rs`) must not check a
decoder against the author's picture of the wire. So nothing the hub SAYS is typed here. Every answer is read off the
hub's own `/v1/adapt/*`, `/v1/queue` and `/v1/library/models` routes, served by `server.build_app` on a test client,
over the hub's own `AdaptEngine` and `SlicerService` driven by the hub's own FAKE OrcaSlicer, with the printers the
hub's own adapt tests use (`tests/test_adapt_server.py`: a four-head U1 and a one-extruder SV08 Max).

What is typed here, and is therefore a choice and not a measurement: the model files (built with the hub's own
`adapt_helpers.make_3mf` / `four_colour_cfg`), which spools are loaded, and the copy counts asked for.

Not reproducible byte for byte: job ids, paths under the throwaway folder, `elapsed_s` and timestamps. No test reads
any of those as a value.

Nothing under ~/.local/share/printerpilot is touched: every directory the hub uses is a throwaway one, set BEFORE the
hub is imported. No printer is contacted (the printers are the hub's own test fakes, and this script asserts nothing
was sent to them). The LIVE hub is never contacted: the routes are served in this process. Run with the hub's
interpreter:

  /Users/alex/code/PrinterPilot/hub/.venv/bin/python desktop/scripts/make-prepare-fixture.py
"""
import asyncio
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
tmp = Path(tempfile.mkdtemp(prefix="pp-prepare-fixture-"))
for var, name in (("PRINTERPILOT_DATA_DIR", "data"), ("PRINTERPILOT_CONFIG_DIR", "config"),
                  ("PRINTERPILOT_CLAUDE_DIR", "claude")):
    (tmp / name).mkdir()
    os.environ[var] = str(tmp / name)
os.environ["PRINTERPILOT_FOLDER_DIR"] = str(tmp / "PrinterPilot")
os.environ["PRINTERPILOT_TRASH_DIR"] = str(tmp / "Trash")
os.environ["PRINTERPILOT_NO_AI_AUTOSETUP"] = "1"

sys.path.insert(0, str(ROOT / "hub"))
sys.path.insert(0, str(ROOT / "hub" / "tests"))

from aiohttp import FormData  # noqa: E402
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

from printerpilot_hub.audit import AuditLog  # noqa: E402
from printerpilot_hub.auth import TokenStore  # noqa: E402
from printerpilot_hub.camera import CameraHub  # noqa: E402
from printerpilot_hub.credentials import MemoryStore  # noqa: E402
from printerpilot_hub.executor import Executor  # noqa: E402
from printerpilot_hub.manager import Manager  # noqa: E402
from printerpilot_hub.recorder import RecordingStore  # noqa: E402
from printerpilot_hub.server import Context, build_app  # noqa: E402

from adapt_helpers import MAX, U1, a1_settings, four_colour_cfg, loaded_u1, make_3mf, make_service  # noqa: E402
from fakes import ManagedFake  # noqa: E402
from test_adapt_server import MatDriver  # noqa: E402


class Env:
    """`make_service` wants pytest's monkeypatch; this script only ever sets and clears environment variables."""
    def setenv(self, k, v):
        os.environ[k] = v

    def delenv(self, k, raising=True):
        os.environ.pop(k, None)


async def main() -> dict:
    svc, _gc = make_service(tmp, Env())
    rec = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=rec, driver_factory=lambda fam: ManagedFake)
    one = [{"slot": 0, "tool": 0, "colour_hex": "#FF0000", "type": "PLA", "name": "PLA", "remaining_pct": None,
            "active": False}]
    for entry, mats, noz in ((U1, loaded_u1(), [0.4] * 4), (MAX, one, [0.4])):
        mgr.entries[entry["id"]] = {**entry, "colour": "#fff", "host": "fake.local"}
        mgr.drivers[entry["id"]] = MatDriver(entry["id"], mats, "idle", noz)
        mgr.connected.add(entry["id"])
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=rec, tokens=TokenStore(), started=time.time(), slicer=svc)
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

    async def settle(job_id, secs=30):
        end = time.monotonic() + secs
        while time.monotonic() < end:
            j = (await get(f"/v1/adapt/jobs/{job_id}"))["body"]
            if j["state"] in ("done", "failed"):
                return j
            await asyncio.sleep(0.03)
        raise AssertionError("adapt job never finished")

    four = make_3mf(tmp / "Dragon Egg.3mf", four_colour_cfg())
    out["model_path"] = str(four)

    # ---- inspect: what each printer would do, and where the colour question is
    out["inspect_four"] = await post("/v1/adapt/inspect", {"path": str(four)})
    by = {p["id"]: p for p in out["inspect_four"]["body"]["printers"]}
    assert by["u1"].get("colour_mapping"), "the four-head U1 must carry a colour question"
    assert by["max"]["status"] == "cannot" and "one_colour" in by["max"]["options"], by["max"]

    for m in mgr.drivers["u1"].materials:                     # the printer cannot say what is loaded
        m["colour_hex"], m["spool_id"] = "#FFFFFF", None
    out["inspect_unknown"] = await post("/v1/adapt/inspect", {"path": str(make_3mf(tmp / "unknown.3mf", four_colour_cfg()))})
    cm = {p["id"]: p for p in out["inspect_unknown"]["body"]["printers"]}["u1"]["colour_mapping"]
    assert cm["basis"] == "file_order", cm
    mgr.drivers["u1"].materials = loaded_u1()

    mgr.drivers["u1"].materials = loaded_u1()[:2]             # two heads loaded: a shortfall with merge and sort
    out["inspect_two_loaded"] = await post("/v1/adapt/inspect", {"path": str(make_3mf(tmp / "two.3mf", four_colour_cfg()))})
    u1 = {p["id"]: p for p in out["inspect_two_loaded"]["body"]["printers"]}["u1"]
    assert u1["status"] == "cannot" and "merge_colours" in u1["options"], u1
    mgr.drivers["u1"].materials = loaded_u1()

    single = make_3mf(tmp / "single.3mf", a1_settings(filament_type=["PLA"], filament_colour=["#FF0000"],
                                                       filament_settings_id=["Bambu PLA 0"]))
    out["inspect_one_colour"] = await post("/v1/adapt/inspect", {"path": str(single)})
    stl = tmp / "Benchy.stl"
    stl.write_text("solid c\nfacet normal 0 0 0\nouter loop\nvertex 0 0 0\nvertex 10 0 0\nvertex 0 20 30\nendloop\n"
                   "endfacet\nendsolid c\n")
    out["inspect_stl"] = await post("/v1/adapt/inspect", {"path": str(stl)})
    tall = make_3mf(tmp / "Lighthouse.3mf", size=(20, 20, 340))
    out["inspect_tall"] = await post("/v1/adapt/inspect", {"path": str(tall)})
    out["inspect_bad_path"] = await post("/v1/adapt/inspect", {"path": str(tmp / "nowhere.3mf")})

    # ---- prepare (slice: false), then slice on request
    accepted = await post("/v1/adapt/apply", {"path": str(four), "printer": "u1", "slice": False})
    assert accepted["status"] == 202, accepted
    out["apply_accepted"] = accepted["body"]
    out["job_prepared"] = await settle(accepted["body"]["job_id"])
    assert out["job_prepared"]["result"]["status"] == "prepared", out["job_prepared"]
    assert svc.jobs == {}, "preparing must not slice"
    prepared_id = accepted["body"]["job_id"]

    # copies on the prepared file: two, too many, fill
    out["copies_two"] = await post("/v1/adapt/copies", {"adapt_job": prepared_id, "count": 2})
    out["copies_too_many"] = await post("/v1/adapt/copies", {"adapt_job": prepared_id, "count": 400})
    out["copies_fill"] = await post("/v1/adapt/copies", {"adapt_job": prepared_id, "fill": True})
    out["copies_one"] = await post("/v1/adapt/copies", {"adapt_job": prepared_id, "count": 1})
    out["copies_gone"] = await post("/v1/adapt/copies", {"adapt_job": "nope", "count": 2})
    assert svc.jobs == {}, "copies must not slice"

    # a prepared file is not queueable
    out["queue_add_prepared"] = await post("/v1/queue", {"adapt_job": prepared_id})
    assert out["queue_add_prepared"]["status"] == 404

    sliced = await post(f"/v1/adapt/jobs/{prepared_id}/slice", {})
    assert sliced["status"] == 202, sliced
    out["slice_accepted"] = sliced["body"]
    out["job_sliced"] = await settle(sliced["body"]["job_id"])
    assert out["job_sliced"]["result"]["status"] == "ready", out["job_sliced"]
    out["queue_add_sliced"] = await post("/v1/queue", {"adapt_job": sliced["body"]["job_id"]})
    assert out["queue_add_sliced"]["status"] == 201, out["queue_add_sliced"]
    out["slice_gone"] = await post("/v1/adapt/jobs/nope/slice", {})
    out["job_gone"] = await get("/v1/adapt/jobs/nope")

    # the one-extruder Max, answered "one colour"
    one_c = await post("/v1/adapt/apply", {"path": str(four), "printer": "max", "option": "one_colour", "slice": False})
    out["job_one_colour"] = await settle(one_c["body"]["job_id"])
    # a refusal found by the engine (the tall model on the U1)
    refused = await post("/v1/adapt/apply", {"path": str(tall), "printer": "u1", "slice": False})
    out["job_refused"] = await settle(refused["body"]["job_id"])
    assert out["job_refused"]["result"]["status"] == "cannot", out["job_refused"]
    out["apply_bad_option"] = await post("/v1/adapt/apply", {"path": str(four), "printer": "u1", "option": "nope"})

    # ---- an import: a file from this computer, as the phone's share sheet sends one
    form = FormData()
    form.add_field("metadata", json.dumps({"client_id": "desk-fixture-1", "kind": "file", "filename": "Dragon Egg.3mf"}),
                   content_type="application/json")
    form.add_field("file", four.read_bytes(), filename="Dragon Egg.3mf", content_type="application/octet-stream")
    r = await client.post("/v1/library/models", headers=h, data=form)
    out["library_add"] = {"status": r.status, "body": await r.json()}
    assert r.status in (200, 201), out["library_add"]

    out["driver_sent"] = {pid: list(getattr(mgr.drivers[pid], "sent", [])) for pid in mgr.drivers}
    assert all(not v for v in out["driver_sent"].values()), out["driver_sent"]
    await ctx.adapt.close() if ctx.adapt else None
    await svc.close()
    await ctx.cameras.close()
    await client.close()
    rec.close()
    return out


out = asyncio.run(main())
dest = ROOT / "desktop" / "src-tauri" / "tests" / "fixtures" / "prepare_wire.json"
dest.write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")
print("wrote", dest, "keys:", ", ".join(sorted(out)))
