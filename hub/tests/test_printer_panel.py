"""The printer page's extra panels and the delete-a-file action.

THE INPUTS ARE THE PRINTERS' OWN REPLIES. `fixtures/moonraker_panel.json` is what an SV08 Max and Snapmaker U1 answered to
read-only GETs (gcode/help, proc_stats, system_info, printer/info, history/totals, temperature_store, objects/list, the mcu objects,
bed_mesh profiles, input_shaper settings, gcode_store), trimmed for size, serial numbers blanked. NOTHING HERE TALKS TO A PRINTER:
the route tests run a real hub and a real MoonrakerDriver against `PanelKlipper`, a local fake that serves those recorded replies and
records anything sent to it.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub import printer_panel as P
from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.drivers import bambu
from printerpilot_hub.drivers.base import BadArgs, DriverError
from printerpilot_hub.drivers.moonraker import MoonrakerDriver
from printerpilot_hub.executor import Executor
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app

from fakes import FakeDriver

FX = json.loads((Path(__file__).parent / "fixtures" / "moonraker_panel.json").read_text())
SV08, U1 = FX["sv08"], FX["u1"]


# ======================================================================= pure mappers, on the printers' real replies
def test_console_drops_the_temperature_chatter_and_keeps_what_a_person_reads():
    rows = P.console_entries(U1["gcode_store"], 200)
    assert rows, "the U1's store had real lines"
    assert not any(r["message"].startswith("B:") for r in rows), "temperature reports must be gone"
    assert any("extruder3" in r["message"] for r in rows), "the tool-change lines are what a person reads"
    assert all(r["type"] in ("command", "response") for r in rows)
    assert [r["time"] for r in rows] == sorted(r["time"] for r in rows)
    sv = P.console_entries(SV08["gcode_store"], 3)
    assert len(sv) == 3 and sv[-1]["message"] == SV08["gcode_store"][-1]["message"]


def test_catalog_lists_every_macro_hides_helpers_and_asks_first_for_the_unread_ones():
    names = [o.split(" ", 1)[1] for o in SV08["objects_list"] if o.startswith("gcode_macro ")]
    cat = {c["name"]: c for c in P.command_catalog(SV08["help"], names, {"PAUSE", "RESUME", "MAINLED_ON"})}
    assert cat["LOAD_FILAMENT"]["macro"] and cat["LOAD_FILAMENT"]["kind"] == "filament"
    assert cat["LOAD_FILAMENT"]["asks_first"], "a macro nobody here has read asks before it runs"
    assert cat["QUAD_GANTRY_LEVEL"]["kind"] == "calibration"
    assert not cat["PAUSE"]["asks_first"] and not cat["MAINLED_ON"]["asks_first"]
    assert not cat["STATUS"]["asks_first"], "a read-only command never asks"
    helpers = [c for c in cat.values() if c["name"].startswith("_")]
    assert helpers and all(c["hidden"] for c in helpers)
    assert not cat["LOAD_FILAMENT"]["hidden"]
    builtin = cat["SET_HEATER_TEMPERATURE"]
    assert not builtin["macro"] and builtin["kind"] == "builtin" and builtin["help"]


def test_z_offset_save_command_follows_the_printers_probe():
    sv_names = {str(k).upper() for k in SV08["help"]}
    assert P.z_offset_save_command(sv_names, SV08["objects_list"]) == "Z_OFFSET_APPLY_PROBE"
    assert P.z_offset_save_command({"Z_OFFSET_APPLY_ENDSTOP", "Z_OFFSET_APPLY_PROBE"}, ["extruder"]) == "Z_OFFSET_APPLY_ENDSTOP"
    assert P.z_offset_save_command(set(), ["probe"]) is None


def test_temperature_history_keeps_heaters_and_chamber_and_drops_board_sensors():
    h = P.temperature_history(U1["temperature_store"], seconds=600, points=30)
    labels = [s["label"] for s in h["sensors"]]
    assert labels[:4] == ["Head 1", "Head 2", "Head 3", "Head 4"]
    assert "Bed" in labels and any(s["kind"] == "chamber" for s in h["sensors"])
    assert all(len(s["temps"]) <= 30 for s in h["sensors"])
    sv = P.temperature_history(SV08["temperature_store"], seconds=60, points=500)
    assert [s["kind"] for s in sv["sensors"]] == ["nozzle", "bed", "chamber"], "mcu and host sensors are not the print"
    assert sv["sensors"][0]["label"] == "Nozzle" and len(sv["sensors"][0]["temps"]) == 60
    assert sv["seconds"] == 60


def test_system_parts_from_real_replies():
    host = P.host_part(SV08["proc_stats"], SV08["system_info"]["system_info"])
    assert host["cpu_temp_c"] == pytest.approx(SV08["proc_stats"]["cpu_temp"])
    assert 0 < host["memory_used_pct"] < 100 and host["cpus"] == 4 and host["uptime_s"] > 0
    k = P.klipper_part(U1["info"])
    assert k["state"] == "ready" and k["version"]
    mcus = P.mcus_part(U1["mcus"])
    assert [m["name"] for m in mcus] == ["Main board", "e0", "e1", "e2", "e3"] and mcus[0]["version"]
    t = P.totals_part(SV08["totals"])
    assert t["jobs"] == int(SV08["totals"]["job_totals"]["total_jobs"]) and t["filament_m"] > 0
    sh = P.shaper_part({"input_shaper": U1["settings_input_shaper"]})
    assert sh["x"]["type"] == "mzv" and sh["y"]["freq_hz"] == pytest.approx(47.5)
    assert P.updates_part(None) is None and P.power_part(None) is None      # neither printer has these components
    assert P.updates_part({"version_info": {"klipper": {"version": "v1", "remote_version": "v2"}}})[0]["update_available"]
    assert P.power_part({"devices": [{"device": "psu", "status": "on"}]})[0]["device"] == "psu"


def test_mesh_profiles_report_each_saved_mesh_and_the_loaded_one():
    m = P.mesh_profiles(SV08["bed_mesh"])
    assert m["active"] == SV08["bed_mesh"]["profile_name"]
    d = next(p for p in m["profiles"] if p["name"] == "default")
    assert (d["rows"], d["cols"]) == (60, 60) and d["range_mm"] > 0
    u = P.mesh_profiles(U1["bed_mesh"])
    assert u["profiles"][0]["rows"] == 6


# ======================================================================= delete_file through the executor
@pytest.fixture
def ex_env():
    drivers = {"sv08-max": FakeDriver("sv08-max", "idle")}
    ex = Executor(lambda pid: drivers.get(pid), AuditLog())
    return ex, drivers


@pytest.mark.parametrize("state", ["idle", "printing", "paused", "complete"])
async def test_deleting_a_file_always_asks_first_then_sends_once(ex_env, state):
    ex, drivers = ex_env
    drv = drivers["sv08-max"]
    drv.state = state
    body = {"action": "delete_file", "args": {"path": "old/benchy.gcode"}, "expect_state": state}
    r = await ex.execute("sv08-max", body)
    assert r.status == 428 and drv.sent == []
    assert "benchy.gcode" in r.body["card"]["what_happens"]
    assert "cannot be brought back" in r.body["card"]["why_risky"]
    r2 = await ex.execute("sv08-max", {**body, "confirm_token": r.body["confirm_token"]})
    assert r2.status == 200 and drv.sent == [("delete_file", {"path": "old/benchy.gcode"})]
    r3 = await ex.execute("sv08-max", {**body, "confirm_token": r.body["confirm_token"]})
    assert r3.status == 428 and len(drv.sent) == 1, "the token is single-use"


@pytest.mark.parametrize("path", ["", "../etc/passwd", "/abs.gcode", "a/../../b.gcode"])
async def test_a_bad_path_is_refused_and_nothing_is_sent(ex_env, path):
    ex, drivers = ex_env
    r = await ex.execute("sv08-max", {"action": "delete_file", "args": {"path": path}, "expect_state": "idle"})
    assert r.status == 422 and drivers["sv08-max"].sent == []


def test_bambu_delete_forms_and_paths():
    assert bambu.ftp_job_path("/cache/Dragon.gcode.3mf") == "/cache/Dragon.gcode.3mf"
    assert bambu.ftp_job_path("/plate.gcode") == "/plate.gcode"
    for bad in ["/etc/passwd", "/cache/../x.3mf", "cache/x.3mf", "/cache/x.txt", "/model/x.3mf", ""]:
        with pytest.raises(BadArgs):
            bambu.ftp_job_path(bad)
    d = bambu.BambuDriver({"id": "a1", "family": "bambu", "brand": "Bambu Lab", "model": "A1"}, "127.0.0.1",
                          {"serial": "X", "access_code": "00000000"})
    assert "delete_files" in d.capabilities
    assert d.commands_for("delete_file", {"path": "/cache/x.3mf"}) == ["DELETE_FILE /cache/x.3mf"]


async def test_bambu_refuses_to_delete_the_running_job_without_touching_storage(monkeypatch):
    d = bambu.BambuDriver({"id": "a1", "family": "bambu", "brand": "Bambu Lab", "model": "A1"}, "127.0.0.1",
                          {"serial": "X", "access_code": "00000000"})
    calls = []
    monkeypatch.setattr(d, "_delete_sync", lambda p: calls.append(p))
    monkeypatch.setattr(d, "snapshot_state", lambda: {"subtask_name": "drago.3mf", "gcode_state": "RUNNING"})
    with pytest.raises(DriverError, match="printing right now"):
        await d.send("delete_file", {"path": "/cache/drago.3mf"})
    assert calls == []
    await d.send("delete_file", {"path": "/cache/other.3mf"})
    assert calls == ["/cache/other.3mf"]


# ======================================================================= routes: real hub, real driver, fake Klipper
class PanelKlipper:
    """Serves the recorded U1 (or SV08) replies. Records every write; there should be exactly the ones a test makes."""

    def __init__(self, fx: dict, state: str = "printing", printing_file: str = "job.gcode"):
        self.fx = fx
        self.state = state
        self.printing_file = printing_file
        self.deleted: list[str] = []
        self.scripts: list[str] = []
        self.endstop_queries = 0
        self.save_pending = True
        self.files = ["job.gcode", "old/benchy.gcode"]

    def app(self) -> web.Application:
        a = web.Application()
        r = a.router
        def ok(v):
            async def h(req):
                return web.json_response({"result": v() if callable(v) else v})
            return h

        async def missing(req):
            return web.json_response({"error": {"code": 404, "message": "Not Found"}}, status=404)
        r.add_get("/printer/info", ok(lambda: self.fx["info"]))
        r.add_get("/printer/objects/list", ok(lambda: {"objects": self.fx["objects_list"]}))
        r.add_get("/printer/objects/query", self.query)
        r.add_get("/printer/gcode/help", ok(lambda: self.fx["help"]))
        r.add_get("/server/webcams/list", ok(lambda: {"webcams": []}))
        r.add_get("/server/gcode_store", ok(lambda: {"gcode_store": self.fx["gcode_store"]}))
        r.add_get("/server/temperature_store", ok(lambda: self.fx["temperature_store"]))
        r.add_get("/machine/proc_stats", ok(lambda: self.fx["proc_stats"]))
        r.add_get("/machine/system_info", ok(lambda: self.fx["system_info"]))
        r.add_get("/server/history/totals", ok(lambda: self.fx["totals"]))
        r.add_get("/machine/update/status", missing)
        r.add_get("/machine/device_power/devices", missing)
        r.add_get("/printer/query_endstops/status", self.endstops)
        r.add_get("/server/files/list", ok(lambda: [{"path": f, "size": 10, "modified": 1.0} for f in self.files]))
        r.add_delete("/server/files/gcodes/{path:.*}", self.delete)
        r.add_post("/printer/gcode/script", self.script)
        return a

    async def query(self, req):
        status: dict = {"print_stats": {"state": self.state, "filename": self.printing_file},
                        "toolhead": {}, "webhooks": {"state": "ready"}}
        for k in req.query:
            if k.startswith("mcu"):
                status[k] = self.fx["mcus"].get(k, {})
            elif k == "bed_mesh":
                status["bed_mesh"] = self.fx["bed_mesh"]
            elif k == "configfile":
                status["configfile"] = {"settings": {"input_shaper": self.fx["settings_input_shaper"]},
                                        "save_config_pending": self.save_pending}
        return web.json_response({"result": {"status": status}})

    async def endstops(self, req):
        self.endstop_queries += 1
        return web.json_response({"result": {"x": "open", "y": "open", "z": "TRIGGERED"}})

    async def delete(self, req):
        path = req.match_info["path"]
        self.deleted.append(path)
        self.files = [f for f in self.files if f != path]
        return web.json_response({"result": {"item": {"path": path}, "action": "delete_file"}})

    async def script(self, req):
        self.scripts.append((await req.json())["script"])
        return web.json_response({"result": "ok"})


async def _rig(fx, state="printing", model=("Snapmaker", "U1")):
    fk = PanelKlipper(fx, state)
    ksrv = TestServer(fk.app())
    await ksrv.start_server()
    drv = MoonrakerDriver({"id": "p", "family": "moonraker", "brand": model[0], "model": model[1]},
                          f"127.0.0.1:{ksrv.port}")
    await drv.connect(None)
    drv._objects_list = list(fx["objects_list"])
    drv._caps = drv._compute_caps()
    drv._state = {"print_stats": {"state": state, "filename": fk.printing_file}}
    drv.current_state = lambda: _const(fk.state)            # type: ignore[method-assign]
    store = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=store)
    mgr.entries["p"] = {"id": "p", "name": "P", "colour": "#fff", "family": "moonraker", "host": "127.0.0.1",
                        "brand": model[0], "model": model[1], "shape": "corexy_enclosed"}
    mgr.drivers["p"] = drv
    mgr.connected.add("p")
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=store, tokens=TokenStore(), started=time.time())
    hub = TestClient(TestServer(build_app(ctx)))
    await hub.start_server()
    hub.h = {"Authorization": f"Bearer {ctx.tokens.create('t')}"}

    async def close():
        await ctx.cameras.close()
        await hub.close()
        await drv.close()
        await ksrv.close()
        store.close()
    return hub, fk, drv, close


async def _const(v):
    return v


@pytest.fixture
async def u1(isolated_dirs):
    hub, fk, drv, close = await _rig(U1, "printing")
    yield hub, fk, drv
    await close()


@pytest.fixture
async def sv08(isolated_dirs):
    hub, fk, drv, close = await _rig(SV08, "idle", ("Sovol", "SV08 Max"))
    yield hub, fk, drv
    await close()


PANEL_ROUTES = ["console", "commands/catalog", "temps/history", "system", "bed-mesh/profiles", "endstops"]


@pytest.mark.parametrize("route", PANEL_ROUTES)
async def test_every_panel_route_needs_the_token_and_reads_without_sending(u1, route):
    hub, fk, _ = u1
    assert (await hub.get(f"/v1/printers/p/{route}")).status == 401
    await hub.get(f"/v1/printers/p/{route}", headers=hub.h)
    assert fk.scripts == [] and fk.deleted == [], "a read route sent something to the printer"


async def test_console_route(u1):
    hub, *_ = u1
    j = await (await hub.get("/v1/printers/p/console?count=5", headers=hub.h)).json()
    assert j["count"] == len(j["entries"]) <= 5 and all("message" in e for e in j["entries"])


async def test_catalog_route_marks_profile_verified_commands_quiet(u1):
    hub, *_ = u1
    j = await (await hub.get("/v1/printers/p/commands/catalog", headers=hub.h)).json()
    cat = {c["name"]: c for c in j["commands"]}
    assert cat["SET_LED"]["asks_first"] is False, "SET_LED is a verified profile form on the U1, so its button runs on one tap"
    assert cat["AUTO_FEEDING"]["asks_first"] and cat["AUTO_FEEDING"]["kind"] == "filament"
    assert j["z_offset_save"] == "Z_OFFSET_APPLY_PROBE"


async def test_temps_history_route(u1):
    hub, *_ = u1
    j = await (await hub.get("/v1/printers/p/temps/history?seconds=30", headers=hub.h)).json()
    assert j["seconds"] == 30 and len(j["sensors"]) == 6


async def test_system_route_has_every_part_the_printer_has_and_null_for_the_rest(u1):
    hub, *_ = u1
    j = await (await hub.get("/v1/printers/p/system", headers=hub.h)).json()
    assert j["klipper"]["state"] == "ready" and j["host"]["cpu_temp_c"] > 0
    assert [m["name"] for m in j["mcus"]][0] == "Main board" and len(j["mcus"]) == 5
    assert j["totals"]["jobs"] > 0 and j["input_shaper"]["x"]["freq_hz"] == pytest.approx(54.0)
    assert j["updates"] is None and j["power_devices"] is None
    assert j["save_config_pending"] is True


async def test_mesh_profiles_route(sv08):
    hub, *_ = sv08
    j = await (await hub.get("/v1/printers/p/bed-mesh/profiles", headers=hub.h)).json()
    assert j["active"].startswith("adaptive") and j["profiles"][0]["name"] == "default"


async def test_endstops_are_read_when_idle_and_refused_in_words_mid_print(sv08, u1):
    hub, fk, _ = sv08
    r = await hub.get("/v1/printers/p/endstops", headers=hub.h)
    assert r.status == 200 and (await r.json())["endstops"]["z"] == "TRIGGERED" and fk.endstop_queries == 1
    hub2, fk2, _ = u1
    r2 = await hub2.get("/v1/printers/p/endstops", headers=hub2.h)
    assert r2.status == 409 and "printing" in (await r2.json())["reason"] and fk2.endstop_queries == 0


async def test_delete_end_to_end_card_then_the_printer_loses_exactly_that_file(sv08):
    hub, fk, _ = sv08
    body = {"action": "delete_file", "args": {"path": "old/benchy.gcode"}, "expect_state": "idle"}
    r = await hub.post("/v1/printers/p/commands", headers=hub.h, json=body)
    assert r.status == 428 and fk.deleted == []
    tok = (await r.json())["confirm_token"]
    r2 = await hub.post("/v1/printers/p/commands", headers=hub.h, json={**body, "confirm_token": tok})
    assert r2.status == 200, await r2.text()
    assert fk.deleted == ["old/benchy.gcode"] and fk.files == ["job.gcode"]


async def test_the_file_being_printed_is_refused_in_words_and_never_deleted(u1):
    hub, fk, _ = u1
    body = {"action": "delete_file", "args": {"path": "job.gcode"}, "expect_state": "printing"}
    tok = (await (await hub.post("/v1/printers/p/commands", headers=hub.h, json=body)).json())["confirm_token"]
    r = await hub.post("/v1/printers/p/commands", headers=hub.h, json={**body, "confirm_token": tok})
    assert r.status == 502 and "printing right now" in (await r.json())["reason"]
    assert fk.deleted == []
