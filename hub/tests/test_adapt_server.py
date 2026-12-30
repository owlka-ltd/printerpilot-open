"""The /v1/adapt/* routes and the health block, through the real app against the fake Orca."""
import asyncio
import json
import time

import pytest

from printerpilot_hub.drivers.base import Unsupported
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.executor import Executor
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app

from adapt_helpers import MAX, U1, four_colour_cfg, loaded_u1, make_3mf, make_service
from fakes import FakeDriver, ManagedFake


class MatDriver(FakeDriver):
    """A fake whose status carries loaded spools, as the real drivers' do."""
    def __init__(self, pid, materials, state="idle", nozzles=None):
        super().__init__(pid, state)
        self.materials = materials
        # What the printer says is fitted, per extruder. None = it will not say (the driver raises Unsupported, as a printer
        # that reports no nozzle does). The real U1 reports 0.4 on all four extruders.
        self.fitted = nozzles

    async def nozzles(self):
        if self.fitted is None:
            raise Unsupported("nozzle", "this fake printer does not say")
        return list(self.fitted)

    async def status(self):
        p = await super().status()
        p["materials"] = self.materials
        return p


@pytest.fixture
async def hub(isolated_dirs, monkeypatch):
    tmp = isolated_dirs
    svc, _gc = make_service(tmp, monkeypatch)
    rec = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=rec, driver_factory=lambda fam: ManagedFake)
    one = [{"slot": 0, "tool": 0, "colour_hex": "#FF0000", "type": "PLA", "name": "PLA", "remaining_pct": None,
            "active": False}]
    for entry, mats, state, noz in ((U1, loaded_u1(), "printing", [0.4] * 4), (MAX, one, "printing", [0.4])):   # both mid-print
        mgr.entries[entry["id"]] = {**entry, "colour": "#fff", "host": "fake.local"}
        mgr.drivers[entry["id"]] = MatDriver(entry["id"], mats, state, noz)
        mgr.connected.add(entry["id"])
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=rec, tokens=TokenStore(), started=time.time(), slicer=svc)
    token = ctx.tokens.create("test")
    c = TestClient(TestServer(build_app(ctx)))
    await c.start_server()
    c.h = {"Authorization": f"Bearer {token}"}
    c.ctx, c.tmp, c.drv = ctx, tmp, mgr.drivers
    yield c
    await ctx.adapt.close() if ctx.adapt else None
    await c.close()
    rec.close()


async def post(c, path, body, auth=True):
    return await c.post(path, json=body, headers=c.h if auth else {})


async def settle(c, job_id, tries=300):
    for _ in range(tries):
        j = await (await c.get(f"/v1/adapt/jobs/{job_id}", headers=c.h)).json()
        if j["state"] in ("done", "failed"):
            return j
        await asyncio.sleep(0.02)
    raise AssertionError("adapt job never finished")


# ------------------------------------------------------------------------------------------ auth
@pytest.mark.parametrize("method,path", [("POST", "/v1/adapt/inspect"), ("POST", "/v1/adapt/apply"),
                                         ("GET", "/v1/adapt/jobs/abc")])
async def test_every_adapt_route_needs_the_token(hub, method, path):
    r = await hub.request(method, path, json={"path": "x"})
    assert r.status == 401
    r2 = await hub.request(method, path, json={"path": "x"}, headers={"Authorization": "Bearer wrong"})
    assert r2.status == 401


# ------------------------------------------------------------------------------------------ inspect
async def test_inspect_powers_the_one_sentence(hub):
    f = make_3mf(hub.tmp / "a1.3mf", four_colour_cfg())
    r = await post(hub, "/v1/adapt/inspect", {"path": str(f)})
    assert r.status == 200
    j = await r.json()
    assert j["sentence"] == "This was prepared for a Bambu Lab A1. You have U1 and SV08 Max."
    by = {p["id"]: p for p in j["printers"]}
    assert by["u1"]["status"] == "ready_to_adapt" and by["u1"]["would_change"]["colours"] == 4
    assert by["max"]["status"] == "ready_to_adapt"
    assert j["origin"]["printer_model"] == "Bambu Lab A1" and j["origin_known"]


async def test_inspect_uses_the_loaded_spools_the_driver_reports(hub):
    hub.drv["u1"].materials = loaded_u1()[:2]                   # only two heads loaded now
    f = make_3mf(hub.tmp / "a1.3mf", four_colour_cfg())
    by = {p["id"]: p for p in (await (await post(hub, "/v1/adapt/inspect", {"path": str(f)})).json())["printers"]}
    assert by["u1"]["status"] == "cannot" and "only 2" in by["u1"]["reason"]


async def test_inspect_treats_an_offline_printer_as_unseen_not_as_empty(hub):
    hub.drv["u1"].state = "offline"
    f = make_3mf(hub.tmp / "a1.3mf", four_colour_cfg())
    by = {p["id"]: p for p in (await (await post(hub, "/v1/adapt/inspect", {"path": str(f)})).json())["printers"]}
    assert by["u1"]["status"] == "ready_to_adapt" and "not reachable" in " ".join(by["u1"]["would_change"]["colour_warnings"])


async def test_inspect_reports_a_model_that_does_not_fit_one_printer(hub):
    f = make_3mf(hub.tmp / "tall.3mf", size=(20, 20, 340))
    by = {p["id"]: p for p in (await (await post(hub, "/v1/adapt/inspect", {"path": str(f)})).json())["printers"]}
    assert by["u1"]["status"] == "cannot" and "340 mm tall" in by["u1"]["reason"]
    assert by["max"]["status"] == "ready_to_adapt"


async def test_inspect_says_which_listed_colours_the_model_really_uses(hub):
    """MUTATION: answer with the listed filaments -> [1, 2, 3, 4] -> red. Unknown stays null, never one."""
    from unittest.mock import patch
    f = make_3mf(hub.tmp / "four.3mf", four_colour_cfg())
    from printerpilot_hub.adapt import tower
    for used, said in ((tower.used_filaments(f), None), ({1}, [1]), (None, None)):
        with patch.object(tower, "used_filaments", return_value=used):
            j = await (await post(hub, "/v1/adapt/inspect", {"path": str(f)})).json()
        assert j["colours_used"] == (sorted(used) if used else said)


async def test_inspect_of_an_stl_says_it_carries_no_origin(hub):
    stl = hub.tmp / "c.stl"
    stl.write_text("solid c\nfacet normal 0 0 0\nouter loop\nvertex 0 0 0\nvertex 10 0 0\nvertex 0 20 30\nendloop\nendfacet\nendsolid c\n")
    j = await (await post(hub, "/v1/adapt/inspect", {"path": str(stl)})).json()
    assert j["origin"] is None and j["why_no_origin"] and "no printer settings" in j["sentence"]


async def test_inspect_accepts_sliced_gcode_and_names_where_it_came_from(hub):
    g = hub.tmp / "x.gcode"
    g.write_text("; printer_model = Bambu Lab A1\n; printer_settings_id = Bambu Lab A1 0.4 nozzle\n")
    j = await (await post(hub, "/v1/adapt/inspect", {"path": str(g)})).json()
    assert j["origin"]["kind"] == "gcode" and "already sliced" in j["printers"][0]["reason"]


@pytest.mark.parametrize("body,status", [({}, 422), ({"path": ""}, 422), ({"path": "/nonexistent/x.3mf"}, 422),
                                         ({"path": 7}, 422)])
async def test_inspect_rejects_a_bad_path(hub, body, status):
    assert (await post(hub, "/v1/adapt/inspect", body)).status == status


async def test_inspect_rejects_bad_json_and_non_objects(hub):
    r = await hub.post("/v1/adapt/inspect", data=b"{nope", headers=hub.h)
    assert r.status == 400
    assert (await hub.post("/v1/adapt/inspect", data=b"[1]", headers=hub.h)).status == 400


# ------------------------------------------------------------------------------------------ apply
async def test_apply_returns_a_job_and_the_result_carries_the_diff(hub):
    f = make_3mf(hub.tmp / "a1.3mf", four_colour_cfg())
    r = await post(hub, "/v1/adapt/apply", {"path": str(f), "printer": "u1"})
    assert r.status == 202
    j = await r.json()
    assert r.headers["Location"] == f"/v1/adapt/jobs/{j['job_id']}" and j["printer"] == "u1"
    done = await settle(hub, j["job_id"])
    assert done["state"] == "done"
    res = done["result"]
    assert res["ok"] and res["numbers"]["time_s"] == 3723 and res["headline"].startswith("Ready for your U1")
    assert {"identity_swaps", "gcode_swaps", "keys_dropped", "values_clamped", "rules_matched"} <= set(res["diff"])
    assert [s["step"] for s in done["steps"]][:2] == ["start", "read_origin"]


async def test_apply_for_a_printer_that_cannot_take_it_is_a_finished_failed_job_with_one_sentence(hub):
    hub.drv["u1"].materials = loaded_u1()[:2]                   # four colours, two heads loaded
    f = make_3mf(hub.tmp / "a1.3mf", four_colour_cfg())
    j = await (await post(hub, "/v1/adapt/apply", {"path": str(f), "printer": "u1"})).json()
    done = await settle(hub, j["job_id"])
    assert done["state"] == "failed" and done["result"]["status"] == "cannot"
    assert done["result"]["reason"].startswith("This uses 4 colours and only 2 are loaded")
    assert done["result"]["options"] == ["merge_colours", "one_colour"]


async def test_one_printer_failing_does_not_stop_the_other(hub):
    f = make_3mf(hub.tmp / "tall.3mf", size=(20, 20, 340))
    a = await settle(hub, (await (await post(hub, "/v1/adapt/apply", {"path": str(f), "printer": "u1"})).json())["job_id"])
    b = await settle(hub, (await (await post(hub, "/v1/adapt/apply", {"path": str(f), "printer": "max"})).json())["job_id"])
    assert a["result"]["status"] == "cannot" and b["result"]["status"] == "ready"


async def test_apply_touches_no_printer(hub):
    f = make_3mf(hub.tmp / "a1.3mf")
    await settle(hub, (await (await post(hub, "/v1/adapt/apply", {"path": str(f), "printer": "u1"})).json())["job_id"])
    assert hub.drv["u1"].sent == [] and hub.drv["max"].sent == []             # both were mid-print; nothing was sent


async def test_apply_locks_reach_the_engine(hub):
    f = make_3mf(hub.tmp / "a1.3mf")
    j = await (await post(hub, "/v1/adapt/apply", {"path": str(f), "printer": "u1", "locks": ["wall_loops"]})).json()
    res = (await settle(hub, j["job_id"]))["result"]
    assert res["ok"] and "wall_loops" not in res["diff"]["intent_carried"]
    assert any(x["key"] == "wall_loops" and "locked" in x["reason"] for x in res["diff"]["keys_dropped"])


@pytest.mark.parametrize("body,status", [
    ({"printer": "u1"}, 422), ({"path": "{f}"}, 422), ({"path": "{f}", "printer": "nope"}, 404),
    ({"path": "{f}", "printer": "u1", "locks": "wall_loops"}, 422), ({"path": "{g}", "printer": "u1"}, 422)])
async def test_apply_rejects_bad_requests(hub, body, status):
    f = make_3mf(hub.tmp / "a1.3mf")
    g = hub.tmp / "x.gcode"
    g.write_text("; printer_model = X\n")
    body = {k: (v.replace("{f}", str(f)).replace("{g}", str(g)) if isinstance(v, str) else v) for k, v in body.items()}
    assert (await post(hub, "/v1/adapt/apply", body)).status == status


async def test_unknown_job_is_404(hub):
    assert (await hub.get("/v1/adapt/jobs/nope", headers=hub.h)).status == 404


# ------------------------------------------------------------------------------------------ health
async def test_health_has_the_adapt_block(hub):
    j = await (await hub.get("/v1/health", headers=hub.h)).json()
    assert j["adapt"]["ok"] and j["adapt"]["classes_version"] and j["adapt"]["jobs"] == 0
    f = make_3mf(hub.tmp / "a1.3mf")
    await settle(hub, (await (await post(hub, "/v1/adapt/apply", {"path": str(f), "printer": "u1"})).json())["job_id"])
    j = await (await hub.get("/v1/health", headers=hub.h)).json()
    assert j["adapt"]["jobs"] == 1 and j["adapt"]["running"] == 0


async def test_the_option_a_refusal_offers_is_accepted_by_the_route(hub):
    """MUTATION: drop `option` from the apply route, or widen ADAPT_OPTIONS to anything.

    The refusal tells the customer "I can print it in one colour instead". If the route
    cannot take that answer, the sentence is a promise nothing keeps — which is the
    review-bar class about a message asserting what the code does not do.
    """
    hub.drv["u1"].materials = loaded_u1()[:2]
    f = make_3mf(hub.tmp / "a1-opt.3mf", four_colour_cfg())
    refused = await settle(hub, (await (await post(hub, "/v1/adapt/apply",
                                                   {"path": str(f), "printer": "u1"})).json())["job_id"])
    offered = refused["result"]["options"]
    assert offered, "the refusal must offer something"

    # every option it offers must be one the route accepts
    for opt in offered:
        r = await post(hub, "/v1/adapt/apply", {"path": str(f), "printer": "u1", "option": opt})
        assert r.status in (200, 202), f"the route refused its own offered option {opt!r}"

    # and an option it does not implement is a clear 422, not silently ignored
    bad = await post(hub, "/v1/adapt/apply", {"path": str(f), "printer": "u1", "option": "split_plates"})
    assert bad.status == 422, "an unimplemented option must be refused, not accepted and dropped"


async def test_a_printer_that_will_not_say_its_nozzle_is_a_visible_fallback_in_the_adapt_answer(hub):
    """Through the real route: the fake printer reports no nozzle, so the hub falls back and SAYS so in the answer's warnings.
    MUTATION: make choose_machine's unknown-nozzle branch return an empty note; this fails."""
    hub.drv["u1"].fitted = None
    f = make_3mf(hub.tmp / "a1.3mf", four_colour_cfg())
    r = await post(hub, "/v1/adapt/apply", {"path": str(f), "printer": "u1"})
    assert r.status == 202, await r.text()
    done = await settle(hub, (await r.json())["job_id"])
    assert done["state"] == "done", done
    assert any("could not read which nozzle" in w for w in done["result"]["warnings"]), done["result"]["warnings"]


async def test_the_apply_route_takes_merge_and_a_hand_map_and_refuses_a_malformed_map(hub):
    """MUTATION: drop `merge_colours` from ADAPT_OPTIONS (first 422s); drop the `colour_map` shape check (a string map 202s)."""
    f = make_3mf(hub.tmp / "m.3mf", four_colour_cfg())
    base = {"path": str(f), "printer": "u1", "ai": False}
    for body, status in (({"option": "merge_colours"}, 202), ({"colour_map": {"1": 0, "2": 1}}, 202),
                         ({"colour_map": {"1": "a"}}, 422), ({"colour_map": []}, 422), ({"colour_map": {"x": 1}}, 422),
                         ({"colour_map": {"1": True}}, 422)):
        r = await hub.post("/v1/adapt/apply", json={**base, **body}, headers=hub.h)
        assert r.status == status, (body, await r.text())
