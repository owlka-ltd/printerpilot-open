"""Round-trips the routes the phone used to lose over the relay: AI helpers, design engine, Mac file browsing.

    PORT=18471 OWLKA_ADMIN_BIND=127.0.0.1:18472 OWLKA_PARKING_DB=/tmp/x/parking.db the relay &
    python scripts/relay_e2e_routes.py http://127.0.0.1:18471

Same harness as relay_e2e.py: real relay, real hub routes over fake printers, throwaway state. For each route it
prints the status the PHONE got through the relay next to what plain HTTP returns, and exits non-zero on a mismatch.
`/v1/files/content` is expected to be refused (501): file bytes are not tunnelled, and the app says so in words."""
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
    d = Path(tempfile.mkdtemp(prefix="pp-e2e-routes-")) / name
    d.mkdir()
    os.environ[var] = str(d)

from printerpilot_hub.relay_client import RelayClient            # noqa: E402
from printerpilot_hub.relay_identity import load_or_create       # noqa: E402
from printerpilot_hub.relay_peers import PairingStore, PeerStore  # noqa: E402
from printerpilot_hub.tunnel import Tunnel                       # noqa: E402
from relay_helpers import PhoneClient, close_hub, make_hub       # noqa: E402

ROUTES = [("GET", "/v1/llm/providers", None, {}), ("GET", "/v1/cad/vocabulary", None, {}),
          ("GET", "/v1/cad/designs", None, {}), ("GET", "/v1/files/places", None, {}),
          ("GET", "/v1/files/list", None, {"path": "/"})]


async def main(relay_url: str) -> int:
    http = await make_hub()
    ident = load_or_create()
    client = RelayClient(relay_url, ident, PeerStore(), PairingStore(), Tunnel(http.app), http.ctx.manager.printers)
    task = asyncio.create_task(client.run())
    phone, ok = None, True
    try:
        for _ in range(100):
            if client.connected:
                break
            await asyncio.sleep(0.1)
        else:
            print("hub never connected to the relay:", client.last_error)
            return 1
        phone = PhoneClient(relay_url, {"hub": ident.routing_pubkey_b64, "box": ident.box_pubkey_b64,
                                        "secret": PairingStore().create()})
        await phone.connect()
        print("pairing:", await phone.pair())
        for method, path, body, query in ROUTES:
            res = await phone.request(method, path, body=body, query=query or None)
            r = await http.get(path, headers=http.h, params=query)
            direct = await r.json()
            same = res["status"] == r.status and res["body"] == direct
            ok &= same
            print(f"{path:24} relay={res['status']} http={r.status} identical={same} {json.dumps(res['body'])[:90]}")
        res = await phone.request("GET", "/v1/files/content", query={"path": "/etc/hosts"})
        refused = res["status"] == 501 and "reason" in (res["body"] or {})
        ok &= refused
        print(f"{'/v1/files/content':24} relay={res['status']} refused_with_words={refused}")
        return 0 if ok else 1
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        if phone:
            await phone.close()
        await close_hub(http)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(sys.argv[1])))
