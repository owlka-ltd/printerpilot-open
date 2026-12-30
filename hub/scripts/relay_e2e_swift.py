"""The iPhone's Swift relay client, end to end against the REAL relay and a REAL hub.

    python scripts/relay_e2e_swift.py https://relay.example.com [port]

Runs the hub's own code over fake printers (throwaway state directories: it never touches the installed hub), connects
it to the relay, and serves a small control API on 0.0.0.0:<port> that `PrinterPilotTests/RelayLiveE2ETests.swift`
drives while it runs inside the iOS simulator:

    TEST_RUNNER_PP_RELAY_E2E_CONTROL=http://<this host>:<port> xcodebuild test -only-testing:PrinterPilotTests/RelayLiveE2ETests ...

The Swift side does what a phone does. This side owns the hub, takes it offline and back on request, and reports what the
hub's driver actually received, so "the command ran once" and "the cancelled command never ran" are facts the hub
reports, not claims the phone makes about itself. Prints the whole account when the test finishes."""
import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

HUB = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(HUB), str(HUB / "tests")]

for var, name in (("PRINTERPILOT_DATA_DIR", "data"), ("PRINTERPILOT_CONFIG_DIR", "config"),
                  ("PRINTERPILOT_CLAUDE_DIR", "claude")):
    d = Path(tempfile.mkdtemp(prefix="pp-e2e-swift-")) / name
    d.mkdir()
    os.environ[var] = str(d)

from aiohttp import web                                           # noqa: E402

from printerpilot_hub.relay_client import RelayClient            # noqa: E402
from printerpilot_hub.relay_identity import load_or_create       # noqa: E402
from printerpilot_hub.relay_peers import PairingStore, PeerStore  # noqa: E402
from printerpilot_hub.tunnel import Tunnel                       # noqa: E402
from relay_helpers import close_hub, make_hub                    # noqa: E402


async def main(relay_url: str, port: int) -> int:
    http = await make_hub()
    ident = load_or_create()
    peers, pairing = PeerStore(), PairingStore()
    report: list[str] = []
    done = asyncio.Event()
    state: dict = {}

    def new_client() -> RelayClient:
        c = RelayClient(relay_url, ident, peers, pairing, Tunnel(http.app), http.ctx.manager.printers)
        c.ev_poll_s = 0.2
        return c

    async def start_hub() -> None:
        state["client"] = new_client()
        state["task"] = asyncio.create_task(state["client"].run())
        for _ in range(200):
            if state["client"].connected:
                return
            await asyncio.sleep(0.1)
        raise RuntimeError(f"hub never connected to the relay: {state['client'].last_error}")

    async def stop_hub() -> None:
        state["task"].cancel()
        await asyncio.gather(state["task"], return_exceptions=True)
        await asyncio.sleep(1.0)               # let the relay notice the socket is gone

    async def pairing_h(_):
        secret = pairing.create()
        payload = {"v": 1, "relay": relay_url, "hub": ident.routing_pubkey_b64, "box": ident.box_pubkey_b64, "secret": secret}
        return web.json_response({"payload": "Pairing payload:\n" + json.dumps(payload)})

    async def direct_printers(_):
        r = await http.get("/v1/printers", headers=http.h)
        return web.json_response({"status": r.status, "body": await r.json()})

    async def counts(_):
        return web.json_response({"sent": len(http.drv.sent), "state": http.drv.state, "commands": [list(c[:1]) for c in http.drv.sent]})

    async def reset(_):
        http.drv.sent.clear()
        http.drv.state = "printing"
        return web.json_response({"ok": True})

    async def flip(_):
        http.drv.state = "paused"
        return web.json_response({"ok": True})

    async def offline(_):
        await stop_hub()
        report.append("   [hub] taken offline from the relay")
        return web.json_response({"ok": True})

    async def online(_):
        await start_hub()
        report.append("   [hub] back online")
        return web.json_response({"ok": True})

    async def say(request):
        line = (await request.json())["line"]
        report.append(line)
        print(line, flush=True)
        return web.json_response({"ok": True})

    async def finish(_):
        done.set()
        return web.json_response({"ok": True})

    app = web.Application()
    app.router.add_get("/pairing", pairing_h)
    app.router.add_get("/direct/printers", direct_printers)
    app.router.add_get("/counts", counts)
    for path, h in (("/reset", reset), ("/flip", flip), ("/hub/offline", offline), ("/hub/online", online),
                    ("/report", say), ("/done", finish)):
        app.router.add_post(path, h)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", port).start()
    try:
        await start_hub()
        print(f"hub connected to {relay_url} as {ident.routing_pubkey_b64[:12]}...; control API on :{port}", flush=True)
        try:
            await asyncio.wait_for(done.wait(), 900)
            ok = True
        except asyncio.TimeoutError:
            report.append("TIMED OUT waiting for the phone side")
            ok = False
        print("\n".join(report))
        return 0 if ok else 1
    finally:
        state["task"].cancel()
        await asyncio.gather(state["task"], return_exceptions=True)
        await runner.cleanup()
        await close_hub(http)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 18555)))
