"""A fake Moonraker that serves a printer's config and macros, records every request, and a hub wired to the REAL
MoonrakerDriver pointed at it. So the secret filter is exercised where it is applied, inside the driver."""
from __future__ import annotations

import json
from typing import Any

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer

from printerpilot_hub.drivers.moonraker import MoonrakerDriver

PW = "hunter2-wifi-pass"
API = "Zq81xkd9Aa77Pq02Lm55Rt"
SECRET_VALUES = [PW, API, "s3cretSpoolman99"]

FILES = {
    "printer.cfg": f"[mcu]\nserial: /dev/x\n\n[spoolman]\napi_key: s3cretSpoolman99\n\n[gcode_macro hi]\ngcode:\n  M117 hi\n",
    "moonraker.conf": "[authorization]\ntrusted_clients:\n    10.0.0.0/8\n\n[server]\nport: 7125\n",
    "moonraker.conf.bkp": f"[wifi_helper]\npassword: {PW}\n",
    "Macro.cfg.bak-2026-04-07": "[gcode_macro old]\ngcode:\n  M117 old\n",
    "gcode_profile.json": '{"a": 1}',
    "blob.cfg": "\x00\x01binary",
}

SETTINGS: dict[str, Any] = {
    "extruder": {"nozzle_diameter": 0.4},
    "gcode_macro resume": {
        "description": "Resume the print", "rename_existing": "RESUME_BASE", "variable_state": "idle",
        "gcode": "  {% set e = 1 %}\n  _TOOLHEAD_PARK_PAUSE_CANCEL\n  G28 Z\n  RESUME_BASE\n"},
    "gcode_macro pause": {"gcode": "  PAUSE_BASE\n  _TOOLHEAD_PARK_PAUSE_CANCEL\n", "rename_existing": "PAUSE_BASE"},
    "gcode_macro cancel_print": {"gcode": "  _TOOLHEAD_PARK_PAUSE_CANCEL\n  CANCEL_PRINT_BASE\n"},
    "gcode_macro _toolhead_park_pause_cancel": {"gcode": "  G91\n  G1 Z10\n  G90\n  G28 X Y\n"},
    "gcode_macro mainled_on": {"gcode": "  SET_PIN PIN=main_led VALUE=1\n"},
    "gcode_macro notify": {"gcode": f"  RUN_SHELL_COMMAND CMD=curl PARAMS=\"-H 'X-Api-Key: {API}' http://localhost/x\"\n",
                           "variable_api_key": "s3cretSpoolman99"},
}


class FakeMoonraker:
    def __init__(self, files=None, settings=None):
        self.files = FILES if files is None else files
        self.settings = SETTINGS if settings is None else settings
        self.requests: list[tuple[str, str]] = []
        self.server: TestServer | None = None

    async def _log(self, request: web.Request, handler):
        self.requests.append((request.method, request.path_qs))
        return await handler(request)

    async def start(self) -> None:
        @web.middleware
        async def log(request, handler):
            return await self._log(request, handler)
        app = web.Application(middlewares=[log])

        async def listing(request):
            return web.json_response({"result": [{"path": p, "size": len(v), "modified": 1.0} for p, v in self.files.items()]})

        async def get_file(request):
            name = request.match_info["name"]
            if name not in self.files:
                return web.Response(status=404)
            return web.Response(body=self.files[name].encode("latin-1") if "\x00" in self.files[name] else self.files[name].encode())

        async def query(request):
            return web.json_response({"result": {"status": {"configfile": {"settings": self.settings}}}})
        app.router.add_get("/server/files/list", listing)
        app.router.add_get("/server/files/config/{name:.+}", get_file)
        app.router.add_get("/printer/objects/query", query)
        self.server = TestServer(app)
        await self.server.start_server()

    async def stop(self) -> None:
        await self.server.close()

    def driver(self, ident="sv08-max") -> MoonrakerDriver:
        d = MoonrakerDriver({"id": ident, "family": "moonraker"}, f"127.0.0.1:{self.server.port}")
        d._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5))
        return d
