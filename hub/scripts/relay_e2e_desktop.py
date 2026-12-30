"""The DESKTOP app's Rust relay client, end to end against the hub's REAL code.

    python scripts/relay_e2e_desktop.py <path to the built relay_probe example> [real-relay-url]

Runs the hub's own `RelayClient` + `Tunnel` over fake printers (throwaway state directories: it never touches
the installed hub), behind a relay that really verifies ed25519 signatures and the pair-code registration
signature. It registers a real twelve-character code the way `relay_pair_code.register` does, then runs the
Rust `relay_probe` as a computer with NO hub on it: it is told a relay and a code and nothing else.

What this settles that the Rust unit tests cannot: they stand up their own hub, written by the same hand as the
client, so they can agree with it for the wrong reason. Here the other end is `relay_client.py`, `tunnel.py`,
`relay_crypto.py` and `relay_pair_code.py` themselves.

It checks, from the HUB's side, that:
  * the hub paired exactly one new peer (the probe), consuming the one-time secret;
  * the hub's route table served the probe's `GET /v1/printers` (counted in the tunnel, not claimed by the probe);
  * the relay never carried the secret, the path or a printer name in the clear.

Set PP_E2E_REMOTE=user@host and PP_E2E_RELAY_HOST=<this computer's address as the other one sees it> to run the
probe on ANOTHER COMPUTER across a real network, against the hub's code here.

With a relay URL as the second argument the relay is not faked: the probe's pairing and requests go through that
relay (the code is registered on it, signed with a throwaway hub key). Used once, with the user's go, against
relay.example.com; the default is the local stand-in."""
import asyncio
import base64
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HUB = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(HUB), str(HUB / "tests")]

for var, name in (("PRINTERPILOT_DATA_DIR", "data"), ("PRINTERPILOT_CONFIG_DIR", "config"),
                  ("PRINTERPILOT_CLAUDE_DIR", "claude")):
    d = Path(tempfile.mkdtemp(prefix="pp-e2e-desktop-")) / name
    d.mkdir()
    os.environ[var] = str(d)

from aiohttp import web                                                    # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey  # noqa: E402

from printerpilot_hub import relay_pair_code                              # noqa: E402
from printerpilot_hub.relay_client import RelayClient                     # noqa: E402
from printerpilot_hub.relay_identity import load_or_create                # noqa: E402
from printerpilot_hub.relay_pairing import build_payload                  # noqa: E402
from printerpilot_hub.relay_peers import PairingStore, PeerStore          # noqa: E402
from printerpilot_hub.tunnel import Tunnel                                # noqa: E402
from relay_helpers import FakeRelay, close_hub, make_hub                  # noqa: E402


class RelayWithCodes(FakeRelay):
    """FakeRelay plus the relay's three pair-code routes, with the real registration signature check."""

    def __init__(self):
        super().__init__()
        self.entries: dict[str, str] = {}

    async def start(self, port: int = 0, bind: str = "127.0.0.1", public_host: str = "127.0.0.1"):
        app = web.Application()
        app.router.add_get("/challenge", self._challenge)
        app.router.add_get("/ws", self._ws)
        app.router.add_post("/pair-code/register", self._register)
        app.router.add_post("/pair-code/lookup", self._lookup)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, bind, port)
        await site.start()
        self.url = f"http://{public_host}:{site._server.sockets[0].getsockname()[1]}"
        return self

    async def _register(self, request):
        b = await request.json()
        Ed25519PublicKey.from_public_bytes(base64.b64decode(b["desktop_pubkey_b64"])).verify(
            base64.b64decode(b["sig_b64"]),
            relay_pair_code.register_signing_bytes(b["code_sha256_b64"], b["deeplink"], b["desktop_pubkey_b64"],
                                                   b["expires_at_unix"]))
        assert relay_pair_code.deeplink_desktop(b["deeplink"]) == b["desktop_pubkey_b64"]
        self.entries[b["code_sha256_b64"]] = b["deeplink"]
        return web.json_response({"ok": True, "expires_at_unix": b["expires_at_unix"]})

    async def _lookup(self, request):
        code = (await request.json())["code"]
        link = self.entries.get(relay_pair_code.hash_code(code))
        if link is None:
            return web.json_response({"error": "no_such_code"}, status=404)
        return web.json_response({"deeplink": link})


async def main(probe: str, real_relay: str | None) -> int:
    relay = None
    if real_relay:
        relay_url = real_relay.rstrip("/")
    else:
        # PP_E2E_RELAY_HOST: an address another computer can reach this one on. Given on the command line
        # by whoever runs this, never recorded here. Unset = loopback only.
        host = os.environ.get("PP_E2E_RELAY_HOST")
        relay = await RelayWithCodes().start(bind="0.0.0.0" if host else "127.0.0.1", public_host=host or "127.0.0.1")
        relay_url = relay.url

    http = await make_hub()
    ident = load_or_create()
    peers, pairing = PeerStore(), PairingStore()
    client = RelayClient(relay_url, ident, peers, pairing, Tunnel(http.app), http.ctx.manager.printers)
    task = asyncio.create_task(client.run())
    for _ in range(200):
        if client.connected:
            break
        await asyncio.sleep(0.1)
    else:
        print(f"FAIL: the hub never connected to the relay: {client.last_error}")
        return 1

    # Count what the hub's route table actually served, from inside the hub.
    served: list[tuple[str, str]] = []
    real_handle = http.app._handle

    async def counting(request):
        served.append((request.method, request.path))
        return await real_handle(request)
    http.app._handle = counting

    code = relay_pair_code.new_code()
    payload = build_payload(relay_url)
    await relay_pair_code.register(relay_url, ident, code, payload, ttl_s=900)
    print(f"hub up; relay {relay_url}; code {relay_pair_code.display(code)} registered; "
          f"peers before: {len(peers.all())}")

    scratch = tempfile.mkdtemp(prefix="pp-e2e-desktop-probe-")
    # The probe is a computer WITHOUT a hub: nothing of this hub's environment reaches it.
    env = {k: v for k, v in os.environ.items() if not k.startswith("PRINTERPILOT_")}
    remote = os.environ.get("PP_E2E_REMOTE")        # e.g. user@other-mac.local: run the probe THERE
    if remote:
        # A genuinely different computer: copy the probe over, run it with a scratch directory of its own.
        subprocess.run(["scp", "-q", probe, f"{remote}:/tmp/relay-probe"], check=True)
        cmd = ["ssh", "-o", "BatchMode=yes", remote, f"echo ran-on:$(hostname); /tmp/relay-probe {relay_url} {code} /tmp/pp-probe-scratch-$$; "
               "rc=$?; rm -rf /tmp/pp-probe-scratch-* /tmp/relay-probe; exit $rc"]
    else:
        cmd = [probe, relay_url, code, scratch]
    out = await asyncio.get_running_loop().run_in_executor(
        None, lambda: subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=120))
    print(out.stdout)
    if out.stderr.strip():
        print("probe stderr:", out.stderr.strip())

    failures = []
    if out.returncode != 0 or "OK" not in out.stdout:
        failures.append(f"the probe did not finish OK (exit {out.returncode})")
    printed = [m for m in served if m == ("GET", "/v1/printers")]
    if len(printed) < 2:
        failures.append(f"the hub served GET /v1/printers {len(printed)} time(s); the probe read printers twice")
    if len(peers.all()) != 1:
        failures.append(f"the hub has {len(peers.all())} paired peers; expected exactly the probe")
    if pairing.consume(payload["secret"]):
        failures.append("the one-time secret was still spendable after the probe paired")
    if relay is not None:
        wire = "".join(relay.seen)
        for needle in (payload["secret"], "/v1/printers", "SV08", '"pair"'):
            if needle in wire:
                failures.append(f"the relay carried {needle!r} in the clear")
    # LEG 2, the dead end: the hub REMOVES this computer. The real hub drops its frames without a word.
    if not remote and out.returncode == 0:
        removed = peers.all()[0].routing
        peers.remove(removed)
        code2 = relay_pair_code.new_code()
        await relay_pair_code.register(relay_url, ident, code2, build_payload(relay_url), ttl_s=900)
        out2 = await asyncio.get_running_loop().run_in_executor(
            None, lambda: subprocess.run([probe, relay_url, code2, scratch, "--removed", "x"], capture_output=True,
                                         text=True, env=env, timeout=180))
        print(out2.stdout)
        if out2.stderr.strip():
            print("probe (removed) stderr:", out2.stderr.strip())
        if out2.returncode != 0 or "OK-REMOVED" not in out2.stdout:
            failures.append("a removed computer was not offered the code screen and re-paired")
        if len(peers.all()) != 1:
            failures.append(f"after re-pairing the hub has {len(peers.all())} peers; expected 1")
    print("hub served:", served)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    await close_hub(http)
    if relay is not None:
        await relay.stop()
    if failures:
        print("FAIL:\n  " + "\n  ".join(failures))
        return 1
    print("PASS: a computer with no hub on it paired with a code and read the printers through the relay,"
          " against the hub's own code")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)))
