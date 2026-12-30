"""A stand-in PrinterPilot relay on loopback, for the made-up workshop.

The workshop hub connects to it as the owner's hub does to the real relay, so the twelve-character pairing code works end
to end with nothing on the internet: Settings "Show a code for another phone" registers a code here, and the Mac app's
pairing screen looks it up here and pairs with the REAL workshop hub through it (the hub's own `relay_client`).

It speaks what the relay speaks and the hub's tests' `FakeRelay` (`hub/tests/relay_helpers.py`) speaks: GET /challenge,
GET /ws with a `hello` whose ed25519 signature over the challenge is really VERIFIED, `hello-ack`, routing by public key, a
`peer-offline` hint for an envelope to a key that is not connected; plus the three pair-code routes
(`relay_pair_code.py`): register (signature verified, `desktop=` must be the signer), lookup (404 unknown, 410 expired),
revoke. The relay never sees a code, only its SHA-256, as the real one.

One thing the real relay does not have, for the sweep (`POST /__relay/mute` on the workshop's control port): MUTE drops
every envelope from any key other than the hub's on its way to the hub. To the app that is exactly what a hub that has
removed this computer looks like: connected, sent, never acknowledged (`RelayFailure::Silent`).

Threat model: accidents (a sweep reaching the real relay). Loopback only.
"""
from __future__ import annotations

import base64
import json
import secrets
import time
from urllib.parse import parse_qs, urlparse

import aiohttp
from aiohttp import web
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode()


def _verify(pub_b64: str, sig_b64: str, data: bytes) -> bool:
    try:
        Ed25519PublicKey.from_public_bytes(base64.b64decode(pub_b64)).verify(base64.b64decode(sig_b64), data)
        return True
    except (InvalidSignature, ValueError, TypeError):
        return False


class FakeRelay:
    def __init__(self) -> None:
        self.reset()
        self.runner: web.AppRunner | None = None

    def reset(self) -> None:
        self.challenges: dict[str, float] = {}
        # Every open socket of each key. The desktop app opens one socket per request, several at once, so a frame for a
        # key goes to all of its sockets and each keeps the answers to its own requests (nothing is closed for a newer one).
        self.online: dict[str, list[web.WebSocketResponse]] = getattr(self, "online", {})
        self.codes: dict[str, dict] = {}          # sha256(code) b64 -> {deeplink, expires, desktop}
        self.hub_keys: set[str] = set()           # keys that registered a code: the hub's
        self.muted = False
        self.dropped = 0

    async def start(self, port: int) -> None:
        app = web.Application()
        app.router.add_get("/challenge", self._challenge)
        app.router.add_get("/ws", self._ws)
        app.router.add_post("/pair-code/register", self._register)
        app.router.add_post("/pair-code/lookup", self._lookup)
        app.router.add_post("/pair-code/revoke", self._revoke)
        self.runner = web.AppRunner(app, access_log=None)
        await self.runner.setup()
        await web.TCPSite(self.runner, "127.0.0.1", port).start()

    async def drop_all(self) -> None:
        for socks in list(self.online.values()):
            for ws in list(socks):
                await ws.close()

    # ------------------------------------------------------------------------------------------- pair codes
    async def _register(self, req: web.Request) -> web.Response:
        from printerpilot_hub import relay_pair_code as rpc
        b = await req.json()
        try:
            data = rpc.register_signing_bytes(b["code_sha256_b64"], b["deeplink"], b["desktop_pubkey_b64"],
                                              int(b["expires_at_unix"]))
        except (KeyError, ValueError, TypeError):
            return web.json_response({"error": "bad_request"}, status=400)
        if not _verify(b["desktop_pubkey_b64"], b.get("sig_b64", ""), data):
            return web.json_response({"error": "bad_signature"}, status=401)
        desk = parse_qs(urlparse(b["deeplink"]).query).get("desktop", [""])[0]
        if desk != b["desktop_pubkey_b64"]:
            return web.json_response({"error": "deeplink_not_yours"}, status=403)
        self.codes[b["code_sha256_b64"]] = {"deeplink": b["deeplink"], "expires": int(b["expires_at_unix"]),
                                            "desktop": desk}
        self.hub_keys.add(desk)
        return web.json_response({"ok": True, "expires_at_unix": int(b["expires_at_unix"])})

    async def _lookup(self, req: web.Request) -> web.Response:
        from printerpilot_hub import relay_pair_code as rpc
        b = await req.json()
        code = rpc.normalize(str(b.get("code", "")))
        if not rpc.is_well_formed(code):
            return web.json_response({"error": "malformed"}, status=400)
        row = self.codes.get(rpc.hash_code(code))
        if row is None:
            return web.json_response({"error": "no_such_code"}, status=404)
        if row["expires"] < time.time():
            return web.json_response({"error": "code_expired"}, status=410)
        return web.json_response({"deeplink": row["deeplink"]})

    async def _revoke(self, req: web.Request) -> web.Response:
        b = await req.json()
        self.codes.pop(b.get("code_sha256_b64", ""), None)
        return web.json_response({"ok": True})

    # ------------------------------------------------------------------------------------------- the socket
    async def _challenge(self, req: web.Request) -> web.Response:
        c = _b64(secrets.token_bytes(32))
        self.challenges[c] = time.time()
        return web.json_response({"challenge": c, "ttl_secs": 300})

    async def _ws(self, req: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse()
        await ws.prepare(req)
        msg = await ws.receive()
        try:
            hello = json.loads(msg.data)
            if hello.get("type") != "hello":
                raise ValueError("not a hello")
            if self.challenges.pop(hello["challenge"], None) is None:
                raise ValueError("challenge missing, expired, or already used")
            if not _verify(hello["pubkey_b64"], hello["signed_challenge_b64"], hello["challenge"].encode()):
                raise ValueError("signature does not verify")
        except (ValueError, KeyError, TypeError) as e:
            await ws.send_str(json.dumps({"type": "error", "reason": f"hello rejected: {e}"}))
            await ws.close()
            return ws
        me = hello["pubkey_b64"]
        self.online.setdefault(me, []).append(ws)
        await ws.send_str(json.dumps({"type": "hello-ack", "ok": True, "pubkey_b64": me}))
        try:
            async for m in ws:
                if m.type != aiohttp.WSMsgType.TEXT:
                    continue
                try:
                    f = json.loads(m.data)
                except ValueError:
                    continue
                kind, to = f.get("type"), f.get("to")
                if kind not in ("envelope", "relay-ack"):
                    continue
                if self.muted and me not in self.hub_keys and to in self.hub_keys:
                    self.dropped += 1
                    continue
                dests = list(self.online.get(to) or [])
                if not dests:
                    if kind == "envelope":
                        await ws.send_str(json.dumps({"type": "peer-offline", "peer": to}))
                    continue
                out = json.dumps({k: v for k, v in f.items() if k != "to"} | {"from": me, "to": to})
                for d in dests:
                    try:
                        await d.send_str(out)
                    except (ConnectionResetError, RuntimeError):
                        pass
        finally:
            socks = self.online.get(me) or []
            if ws in socks:
                socks.remove(ws)
            if not socks:
                self.online.pop(me, None)
        return ws
