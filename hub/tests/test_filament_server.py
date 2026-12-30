"""The filament routes (docs/HUB-API-CONTRACT.md, "Filament"), through the real app with a fake printer."""
import asyncio
import time

import pytest
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.executor import Executor
from printerpilot_hub.filament import FilamentService, FilamentStore
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app

from filament_helpers import T0, USED_MM, HistDriver, iso_at, job


@pytest.fixture
async def hub(isolated_dirs):
    store = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=store)
    drv = HistDriver("u1")
    drv.live_materials = [{"slot": 0, "tool": 0, "type": "PETG", "colour_hex": "#FCEF01", "name": "PETG",
                           "brand": "Generic", "spool_id": None, "remaining_pct": None, "active": False}]
    mgr.entries["u1"] = {"id": "u1", "name": "U1", "colour": "#fff", "family": "moonraker", "host": "fake.local",
                         "brand": "Snapmaker", "model": "U1", "shape": "corexy_enclosed"}
    mgr.drivers["u1"] = drv
    mgr.connected.add("u1")
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=store, tokens=TokenStore(), started=time.time())
    ctx.filament = FilamentService(FilamentStore(), mgr.get_driver, mgr.printer, clock=lambda: iso_at(T0 - 86400))
    token = ctx.tokens.create("test")
    c = TestClient(TestServer(build_app(ctx)))
    await c.start_server()
    c.h, c.ctx, c.drv = {"Authorization": f"Bearer {token}"}, ctx, drv
    yield c
    await ctx.cameras.close()
    await c.close()
    store.close()


async def test_create_a_fresh_reel_in_one_step_and_see_it_everywhere(hub):
    r = await hub.post("/v1/filament/reels", json={"material": "PETG", "colour": "Yellow", "printer_id": "u1",
                                                   "slot": 0}, headers=hub.h)
    assert r.status == 201
    v = await r.json()
    assert v["remaining"]["grams"] == 1000.0 and v["remaining"]["metres"] == pytest.approx(327.4, abs=0.1)
    assert v["confidence"] == "label" and v["assigned"]["printer_id"] == "u1" and v["assigned"]["slot"] == 0
    o = await (await hub.get("/v1/filament", headers=hub.h)).json()
    assert [x["id"] for x in o["reels"]] == [v["id"]] and o["questions"] == []
    assert o["densities"]["values_g_cm3"]["PETG"] == 1.27 and "Assumed margins" in o["margin_basis"]
    pv = await (await hub.get("/v1/printers/u1/filament", headers=hub.h)).json()
    assert pv["slots"][0]["reel"]["id"] == v["id"] and pv["slots"][0]["loaded"]["type"] == "PETG"
    assert pv["spoolman"]["available"] is False


async def test_reading_the_reel_draws_down_a_print_that_finished_since_the_last_look(hub):
    """The phone never calls a settle route: opening the screen is enough."""
    v = await (await hub.post("/v1/filament/reels", json={"material": "PETG", "printer_id": "u1", "slot": 0},
                              headers=hub.h)).json()
    svc = hub.ctx.filament
    # the hub watched the print (so it knows the slot) and saw it end; the printer's record shows up a moment later
    await svc.observe({"id": "u1", "state": "printing", "online": True, "alerts": [], "materials": hub.drv.live_materials,
                       "job": {"file": "owl.gcode", "started_at": iso_at(T0), "tools_used": [0]}})
    await svc.observe({"id": "u1", "state": "complete", "online": True, "alerts": [], "materials": [], "job": None})
    await asyncio.gather(*list(svc._tasks))
    assert svc.reel_view(v["id"])["prints_counted"] == 0, "the printer had not written the job yet"
    hub.drv.jobs.append(job("F8", T0, USED_MM[0]))
    got = await (await hub.get(f"/v1/filament/reels/{v['id']}", headers=hub.h)).json()
    assert got["prints_counted"] == 1 and got["remaining"]["grams"] == pytest.approx(1000 - 238.9, abs=0.2)


async def test_validation_and_unknown_things_are_plain_refusals(hub):
    for body, status in (({}, 422), ({"material": "Wood"}, 422), ({"material": "PLA", "start_weight_g": "x"}, 422),
                         ({"material": "PLA", "printer_id": "u1"}, 422)):
        r = await hub.post("/v1/filament/reels", json=body, headers=hub.h)
        j = await r.json()
        assert r.status == status and j["reason"], body
    assert (await hub.post("/v1/filament/reels", json=[1], headers=hub.h)).status == 400
    assert (await hub.get("/v1/filament/reels/nope", headers=hub.h)).status == 404
    assert (await hub.get("/v1/printers/nope/filament", headers=hub.h)).status == 404
    assert (await hub.post("/v1/filament/reels", json={"material": "PLA", "printer_id": "ghost", "slot": 0},
                           headers=hub.h)).status == 404


async def test_nothing_here_works_without_signing_in(hub):
    for method, path in (("get", "/v1/filament"), ("post", "/v1/filament/reels"), ("get", "/v1/printers/u1/filament"),
                         ("get", "/v1/printers/u1/filament/fit")):
        assert (await getattr(hub, method)(path)).status == 401, path


async def test_weigh_assign_unassign_adopt_and_retire(hub):
    a = await (await hub.post("/v1/filament/reels", json={"material": "PLA"}, headers=hub.h)).json()
    assert a["assigned"] is None
    put = await hub.put("/v1/printers/u1/filament/0", json={"reel_id": a["id"]}, headers=hub.h)
    assert put.status == 200 and (await put.json())["assigned"]["slot"] == 0
    w = await (await hub.post(f"/v1/filament/reels/{a['id']}/weigh", json={"remaining_g": 640}, headers=hub.h)).json()
    assert w["remaining"]["grams"] == 640 and w["confidence"] == "weighed"
    assert (await hub.delete("/v1/printers/u1/filament/0", headers=hub.h)).status == 204
    assert (await hub.delete("/v1/printers/u1/filament/0", headers=hub.h)).status == 404
    ad = await hub.post("/v1/printers/u1/filament/0/adopt", json={}, headers=hub.h)
    assert ad.status == 201 and (await ad.json())["material"] == "PETG", "the printer said PETG; nothing retyped"
    assert (await hub.post("/v1/printers/u1/filament/3/adopt", json={}, headers=hub.h)).status == 409
    gone = await (await hub.delete(f"/v1/filament/reels/{a['id']}", headers=hub.h)).json()
    assert gone["state"] == "retired"
    assert a["id"] not in [x["id"] for x in (await (await hub.get("/v1/filament", headers=hub.h)).json())["reels"]]


async def test_fit_route_answers_in_plain_english_and_never_blocks(hub):
    await hub.post("/v1/filament/reels", json={"material": "PLA", "printer_id": "u1", "slot": 0, "remaining_g": 100},
                   headers=hub.h)
    hub.drv.estimates["owl.gcode"] = {"total_mm": 78109.38, "weight_g": 236.72, "per_filament_mm": None}
    j = await (await hub.get("/v1/printers/u1/filament/fit?path=owl.gcode", headers=hub.h)).json()
    assert j["verdict"] == "wont_fit" and j["headline"].startswith("Not enough on")
    assert j["needed"]["metres"] == pytest.approx(78.11, abs=0.01) and "never stops a print" in j["never_blocks"]
    j2 = await (await hub.get("/v1/printers/u1/filament/fit?need_mm=1000&tools=0", headers=hub.h)).json()
    assert j2["verdict"] == "fits"
    for bad in ("?need_mm=lots", "?need_mm=1&tools=a,b", ""):
        assert (await hub.get(f"/v1/printers/u1/filament/fit{bad}", headers=hub.h)).status == 422, bad


async def test_questions_come_back_on_the_overview_and_can_be_answered(hub):
    hub.drv.live_materials[0]["type"] = "PLA"
    a = await (await hub.post("/v1/filament/reels", json={"material": "PLA", "printer_id": "u1", "slot": 0},
                              headers=hub.h)).json()
    hub.drv.live_materials[0]["type"] = "PETG"          # someone put a different filament in the slot
    await hub.ctx.filament.observe({"id": "u1", "state": "idle", "online": True, "alerts": [],
                                    "materials": hub.drv.live_materials, "job": None})
    o = await (await hub.get("/v1/filament", headers=hub.h)).json()
    assert [q["kind"] for q in o["questions"]] == ["reel_changed"] and o["reels"][0]["remaining"] is None
    assert (await hub.post(f"/v1/filament/reels/{a['id']}/answer", json={"answer": "maybe"}, headers=hub.h)).status == 422
    r = await hub.post(f"/v1/filament/reels/{a['id']}/answer", json={"answer": "same_reel"}, headers=hub.h)
    assert (await r.json())["question"] is None
    assert (await (await hub.get("/v1/filament", headers=hub.h)).json())["questions"] == []


async def test_a_reel_that_disagrees_with_the_printers_own_setting_says_so_and_uses_its_own_density(hub):
    """The customer said PLA, the printer's slot says PETG. Neither is silently trusted: grams use the REEL's density
    and the reel carries a plain warning. MUTATION: drop `warnings` from `reel_view`."""
    r = await hub.post("/v1/filament/reels", json={"material": "PLA", "printer_id": "u1", "slot": 0}, headers=hub.h)
    v = await r.json()
    assert v["density_g_cm3"] == 1.24 and v["question"] is None
    assert len(v["warnings"]) == 1 and "PETG" in v["warnings"][0] and "1.24 g/cm3" in v["warnings"][0]
