"""End to end over a REAL the relay: hub client <-> relay <-> phone-side test client.

    PORT=18471 OWLKA_ADMIN_BIND=127.0.0.1:18472 OWLKA_PARKING_DB=/tmp/x/parking.db ./the relay &
    python scripts/relay_e2e.py http://127.0.0.1:18471

The hub is the real app (same routes, same executor) over fake printers, with throwaway state dirs.
Prints what each door returned, and exits non-zero if they differ."""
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
    d = Path(tempfile.mkdtemp(prefix="pp-e2e-")) / name
    d.mkdir()
    os.environ[var] = str(d)

from printerpilot_hub.relay_client import RelayClient            # noqa: E402
from printerpilot_hub.relay_identity import load_or_create       # noqa: E402
from printerpilot_hub.relay_peers import PairingStore, PeerStore  # noqa: E402
from printerpilot_hub.tunnel import Tunnel                       # noqa: E402
from relay_helpers import PhoneClient, close_hub, make_hub       # noqa: E402


async def main(relay_url: str) -> int:
    http = await make_hub()
    ident = load_or_create()
    client = RelayClient(relay_url, ident, PeerStore(), PairingStore(), Tunnel(http.app), http.ctx.manager.printers)
    client.ev_poll_s = 0.2
    task = asyncio.create_task(client.run())
    phone = None
    try:
        for _ in range(100):
            if client.connected:
                break
            await asyncio.sleep(0.1)
        else:
            print("hub never connected to the relay:", client.last_error)
            return 1
        print(f"hub connected to {relay_url} as {ident.routing_pubkey_b64[:12]}...")
        phone = PhoneClient(relay_url, {"hub": ident.routing_pubkey_b64, "box": ident.box_pubkey_b64,
                                        "secret": PairingStore().create()})
        await phone.connect()
        print("pairing:", await phone.pair())
        res = await phone.request("GET", "/v1/printers")
        r = await http.get("/v1/printers", headers=http.h)
        direct = await r.json()
        print("via relay  :", res["status"], json.dumps(res["body"], sort_keys=True)[:160], "...")
        print("via HTTP   :", r.status, json.dumps(direct, sort_keys=True)[:160], "...")
        same = res["status"] == r.status and res["body"] == direct
        print("IDENTICAL  :", same)
        body = {"action": "pause", "args": {}, "expect_state": "printing"}
        a = await phone.request("POST", "/v1/printers/sv08-max/commands", body=body, rid="E2E-DUP")
        b = await phone.request("POST", "/v1/printers/sv08-max/commands", body=body, rid="E2E-DUP")
        print("command sent twice with one id -> driver saw", http.drv.sent, "| responses equal:", a == b)
        await phone.send_frame({"k": "sub", "topic": "printers", "on": True})
        ev1 = await phone.next_frame("ev")
        http.drv.state = "paused"
        ev2 = await phone.next_frame("ev")
        while ev2["body"][0]["state"] != "paused":
            ev2 = await phone.next_frame("ev")
        print("ev frames: first state =", ev1["body"][0]["state"], "-> after change =", ev2["body"][0]["state"])
        return 0 if same and len(http.drv.sent) == 1 and a == b else 1
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        if phone:
            await phone.close()
        await close_hub(http)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(sys.argv[1])))
