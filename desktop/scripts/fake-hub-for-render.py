#!/usr/bin/env python3
"""A stand-in hub for LOOKING at the desktop app, never for testing it.

Serves the fixture the hub itself produced (tests/fixtures/jobs_wire.json) on a local port, accepts
any bearer token, and refuses every method except GET. Run the app against it with a scratch config
directory so nothing touches the live hub's token store:

  hub/.venv/bin/python desktop/scripts/fake-hub-for-render.py 18095 &
  mkdir -p /tmp/pp-render/config /tmp/pp-render/app
  PRINTERPILOT_HUB_URL=http://127.0.0.1:18095 PRINTERPILOT_CONFIG_DIR=/tmp/pp-render/config \
    PRINTERPILOT_DESKTOP_STATE_DIR=/tmp/pp-render/app  <app binary>
"""
import base64
import json
import sys
from pathlib import Path

from aiohttp import web

WIRE = json.loads((Path(__file__).resolve().parents[1] / "src-tauri/tests/fixtures/jobs_wire.json").read_text())
JPEG = base64.b64decode(WIRE["jpeg_b64"])


def j(data, status=200):
    return web.json_response(data, status=status)


@web.middleware
async def only_reads(request, handler):
    if request.method != "GET":
        return j({"reason": "this stand-in hub only answers reads", "fix": ""}, 405)
    if not request.headers.get("Authorization", "").startswith("Bearer "):
        return j({"reason": "no token", "fix": ""}, 401)
    return await handler(request)


async def printers(_):
    return j([
        {"id": "sv08", "name": "SV08 Max", "brand": "Sovol", "model": "SV08 Max", "online": True, "state": "printing",
         "capabilities": ["start"], "job": {"file": "Boat.gcode", "progress": 0.42, "layer": 120, "total_layers": 300}},
        {"id": "u1", "name": "Snapmaker U1", "online": True, "state": "idle", "capabilities": ["start"]},
    ])


async def folder(_):
    return j({"path": "/fake/PrinterPilot", "name": "PrinterPilot", "folders": 0, "truncated": False, "items": []})


async def prints(request):
    return j(WIRE["prints"] if request.match_info["id"] == "sv08" else [])


async def ledger(_):
    return j(WIRE["attempts"])


async def index(request):
    return j(WIRE["indexes"].get(request.match_info["job"], []))


async def picture(_):
    return web.Response(body=JPEG, content_type="image/jpeg")


async def nothing(_):
    return j({"reason": "no such thing", "fix": ""}, 404)


app = web.Application(middlewares=[only_reads])
app.router.add_get("/v1/printers", printers)
app.router.add_get("/v1/folder/files", folder)
app.router.add_get("/v1/printers/{id}/prints", prints)
app.router.add_get("/v1/ledger/attempts", ledger)
app.router.add_get("/v1/recordings/{job}/index", index)
app.router.add_get("/v1/recordings/{job}/thumb/{at}", picture)
app.router.add_get("/v1/recordings/{job}/frame/{at}", picture)
app.router.add_get("/v1/files/thumbnail", nothing)
web.run_app(app, host="127.0.0.1", port=int(sys.argv[1]) if len(sys.argv) > 1 else 18095)
