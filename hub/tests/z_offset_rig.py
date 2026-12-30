"""A real hub in front of a real MoonrakerDriver in front of a fake Klipper that actually applies SET_GCODE_OFFSET.

Shared by `test_z_offset_route.py` (in-process) and `scripts/z_offset_rig_server.py` (a standalone local hub the iPhone
app's tests can talk to over HTTP). Nothing here touches a printer: the "printer" is `FakeKlipper`, which serves the recorded
U1 objects and keeps its own Z offset.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.drivers.moonraker import MoonrakerDriver
from printerpilot_hub.executor import Executor
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app

FIXTURES = Path(__file__).parent / "fixtures"
START_Z = -0.0416     # the real U1's homing_origin[2], read from fixtures/moonraker_u1.json


def load(name: str):
    return json.loads((FIXTURES / name).read_text())


class FakeKlipper:
    """Serves the U1's recorded objects, with a live Z offset that SET_GCODE_OFFSET really changes."""

    def __init__(self, state="printing"):
        self.u1 = load("moonraker_u1.json")
        self.ex = load("moonraker_u1_extras.json")
        self.state = state
        self.z = START_Z
        self.posted: list[str] = []

    def app(self):
        a = web.Application()
        r = a.router
        r.add_get("/printer/info", self.info)
        r.add_get("/printer/objects/list", self.objlist)
        r.add_get("/printer/objects/query", self.query)
        r.add_get("/server/webcams/list", self.webcams)
        r.add_get("/server/gcode_store", self.store)
        r.add_post("/printer/gcode/script", self.script)
        r.add_get("/_posted", self.posted_list)          # rig-only: what Klipper was actually sent
        return a

    async def info(self, req):
        return web.json_response({"result": {"state": "ready"}})

    async def webcams(self, req):
        return web.json_response({"result": {"webcams": []}})

    async def store(self, req):
        return web.json_response({"result": {"gcode_store": []}})

    async def posted_list(self, req):
        return web.json_response({"posted": self.posted, "z": self.z})

    async def objlist(self, req):
        return web.json_response({"result": {"objects": self.ex["objects_list"]}})

    async def query(self, req):
        status = json.loads(json.dumps({**self.u1["status"], **self.ex["exclude_query"]}))
        status["print_stats"]["state"] = self.state
        status["gcode_move"]["homing_origin"][2] = self.z
        return web.json_response({"result": {"status": status}})

    async def script(self, req):
        script = (await req.json())["script"]
        self.posted.append(script)
        m = re.fullmatch(r"SET_GCODE_OFFSET Z_ADJUST=(-?[0-9.]+) MOVE=1", script)
        if m:
            self.z += float(m.group(1))
        return web.json_response({"result": "ok"})


class Rig:
    def __init__(self, fk, klipper_srv, drv, store, ctx, token):
        self.fk, self.klipper_srv, self.drv, self.store, self.ctx, self.token = fk, klipper_srv, drv, store, ctx, token

    @property
    def klipper_url(self) -> str:
        return f"http://127.0.0.1:{self.klipper_srv.port}"

    async def close(self):
        await self.ctx.cameras.close()
        await self.drv.close()
        await self.klipper_srv.close()
        self.store.close()


async def build_rig(state="printing") -> Rig:
    fk = FakeKlipper(state)
    srv = TestServer(fk.app())
    await srv.start_server()
    drv = MoonrakerDriver({"id": "u1", "family": "moonraker", "brand": "Snapmaker", "model": "U1"},
                          f"127.0.0.1:{srv.port}")
    await drv.connect(None)
    store = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=store)
    mgr.entries["u1"] = {"id": "u1", "name": "U1", "colour": "#fff", "family": "moonraker", "host": "127.0.0.1",
                         "brand": "Snapmaker", "model": "U1", "shape": "corexy_enclosed"}
    mgr.drivers["u1"] = drv
    mgr.connected.add("u1")
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=store, tokens=TokenStore(), started=time.time())
    return Rig(fk, srv, drv, store, ctx, ctx.tokens.create("rig"))


def hub_client(rig: Rig) -> TestClient:
    return TestClient(TestServer(build_app(rig.ctx)))
