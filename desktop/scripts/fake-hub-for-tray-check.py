#!/usr/bin/env python3
"""A FAKE hub for proving the desktop app's closed-window behaviour (review gap 11), never for testing it.

Run (recipe; nothing touches the live hub, its token store, or the installed app):
  hub/.venv/bin/python -I desktop/scripts/fake-hub-for-tray-check.py 18797 hub & mkdir -p
  /tmp/pp-fakehub/config /tmp/pp-fakehub/app && echo '{"tokens": []}' > /tmp/pp-fakehub/config/tokens.json npx tauri build
  --debug --bundles app --config '{"identifier":"com.owlkaltd.printerpilot.gapstest",
      "productName":"PP Gaps Test","plugins":{"deep-link":{"desktop":{"schemes":["printerpilot-gapstest"]}}}}'
  (own identifier: the installed PrinterPilot's single-instance lock and printerpilot:// scheme are left alone)
  open -n --env PRINTERPILOT_HUB_URL=http://127.0.0.1:18797 --env PRINTERPILOT_CONFIG_DIR=/tmp/pp-fakehub/config \
       --env PRINTERPILOT_DESKTOP_STATE_DIR=/tmp/pp-fakehub/app "<the built .app>"
  curl -X POST -H 'Content-Type: application/json' http://127.0.0.1:18797/__inject -d '{"text": "..."}'
 Reads only on /v1 (any non-GET is refused); a new
alert is put on a printer by POST /__inject on this fake (the app never calls it). Uses the real hub's overview builder so
the cards are the hub's own. NOTHING here talks to a real hub or printer."""
import asyncio, base64, sys, time
from aiohttp import web
sys.path.insert(0, sys.argv[2])
from printerpilot_hub import overview as ov

def iso(t): return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))
START = time.time()
ALERTS = []
JPEG = base64.b64decode("/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0aHBwgJC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/wAALCAABAAEBAREA/8QAFAABAAAAAAAAAAAAAAAAAAAACf/EABQQAQAAAAAAAAAAAAAAAAAAAAD/2gAIAQEAAD8AKp//2Q==")

def printers():
    now = time.time()
    return [
        {"id": "sv08", "name": "SV08 Max (fake)", "brand": "Sovol", "model": "SV08 Max", "online": True, "state": "printing",
         "capabilities": [], "tier": "control", "heard_at": iso(now - 2), "cameras": [{"id": "sv08-cam", "name": "Camera"}],
         "job": {"file": "Corkscrew_tree_x6.gcode", "started_at": iso(START - 3600), "progress": 0.62, "layer": 187, "total_layers": 302,
                 "eta_at": iso(now + 6480)},
         "temps": {"nozzles": [{"id": 0, "current": 219, "target": 220}], "bed": {"current": 60, "target": 60}},
         "alerts": list(ALERTS)},
        {"id": "u1", "name": "Snapmaker U1 (fake)", "brand": "Snapmaker", "online": True, "state": "idle", "capabilities": [],
         "tier": "control", "heard_at": iso(now - 2), "cameras": [], "alerts": []},
    ]

@web.middleware
async def reads_only(request, handler):
    if request.path.startswith("/v1/") and request.method != "GET":
        print("REFUSED", request.method, request.path, flush=True)
        return web.json_response({"reason": "This fake hub only answers reads.", "fix": ""}, status=405)
    print(request.method, request.path_qs, flush=True)
    return await handler(request)

async def get_printers(_): return web.json_response(printers())
async def get_printer(r):
    p = next((p for p in printers() if p["id"] == r.match_info["id"]), None)
    return web.json_response(p) if p else web.json_response({"reason": "No such printer."}, status=404)
async def get_overview(_): return web.json_response(ov.build(printers(), now=time.time()))
async def snapshot(_): return web.Response(body=JPEG, content_type="image/jpeg")
async def inject(r):
    body = await r.json()
    ALERTS.append({"id": body.get("id", f"fake-{int(time.time())}"), "at": iso(time.time()), "level": body.get("level", "error"),
                   "text": body.get("text", "The camera thinks this print may be failing."), "kind": body.get("kind"), "live": True})
    return web.json_response({"ok": True, "alerts": len(ALERTS)})
async def notfound(r): return web.json_response({"reason": "Not on this fake hub."}, status=404)

app = web.Application(middlewares=[reads_only])
app.router.add_get("/v1/printers", get_printers)
app.router.add_get("/v1/printers/{id}", get_printer)
app.router.add_get("/v1/overview", get_overview)
app.router.add_get("/v1/cameras/{c}/snapshot", snapshot)
app.router.add_post("/__inject", inject)
app.router.add_route("*", "/{tail:.*}", notfound)
web.run_app(app, host="127.0.0.1", port=int(sys.argv[1]), print=None)
