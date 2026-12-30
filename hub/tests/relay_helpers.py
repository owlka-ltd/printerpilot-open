"""A phone-side client and a stand-in relay, for the transport tests and scripts/relay_e2e.py.

FakeRelay speaks the same handshake as the relay (src/auth.rs, src/ws): GET /challenge, GET /ws upgrade,
a `hello` whose signature is verified with ed25519 over the challenge string, `hello-ack`, then routing by
public key. It really verifies the signature, so a hub that signs the wrong bytes fails here as it would
there. PhoneClient is the other end of docs/SPEC-TRANSPORT.md section 5."""
from __future__ import annotations

import asyncio
import base64
import json
import secrets
import time

import aiohttp
from aiohttp import web
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from printerpilot_hub.relay_crypto import open_sealed, seal


def b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode()


def pub(k) -> str:
    return b64(k.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw))


class FakeRelay:
    def __init__(self):
        self.challenges: dict[str, float] = {}
        self.online: dict[str, web.WebSocketResponse] = {}
        self.seen: list[str] = []            # every raw text frame that crossed, for "the relay can't read it"
        self.reject_hello: str | None = None
        self.hellos = 0
        self.runner: web.AppRunner | None = None
        self.url = ""

    async def start(self, port: int = 0) -> "FakeRelay":
        app = web.Application()
        app.router.add_get("/challenge", self._challenge)
        app.router.add_get("/ws", self._ws)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", port)
        await site.start()
        self.url = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"
        return self

    async def stop(self) -> None:
        for ws in list(self.online.values()):
            await ws.close()
        if self.runner:
            await self.runner.cleanup()

    async def drop_all(self) -> None:
        for ws in list(self.online.values()):
            await ws.close()

    async def _challenge(self, request):
        c = b64(secrets.token_bytes(32))
        self.challenges[c] = time.time()
        return web.json_response({"challenge": c, "ttl_secs": 300})

    async def _ws(self, request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        msg = await ws.receive()
        self.hellos += 1
        try:
            hello = json.loads(msg.data)
            assert hello["type"] == "hello"
            if self.reject_hello:
                raise ValueError(self.reject_hello)
            if self.challenges.pop(hello["challenge"], None) is None:
                raise ValueError("challenge missing, expired, or already used")
            Ed25519PublicKey.from_public_bytes(base64.b64decode(hello["pubkey_b64"])).verify(
                base64.b64decode(hello["signed_challenge_b64"]), hello["challenge"].encode())
        except (ValueError, KeyError, AssertionError, InvalidSignature) as e:
            await ws.send_str(json.dumps({"type": "error", "reason": f"hello rejected: {e!r}"}))
            await ws.close()
            return ws
        me = hello["pubkey_b64"]
        self.online[me] = ws
        await ws.send_str(json.dumps({"type": "hello-ack", "ok": True, "pubkey_b64": me}))
        try:
            async for m in ws:
                if m.type != aiohttp.WSMsgType.TEXT:
                    continue
                self.seen.append(m.data)
                try:
                    f = json.loads(m.data)
                except ValueError:
                    continue
                dest = self.online.get(f.get("to"))
                if dest is None or f.get("type") not in ("envelope", "relay-ack"):
                    continue
                fwd = {k: v for k, v in f.items() if k != "to"} | {"from": me, "to": f["to"]}
                await dest.send_str(json.dumps(fwd))
        finally:
            if self.online.get(me) is ws:
                del self.online[me]
        return ws


class PhoneClient:
    """The phone's half. Frames it receives are decoded into `.frames`; relay controls into `.controls`."""

    def __init__(self, relay_url: str, hub_payload: dict | None = None):
        self.url = relay_url
        self.ed, self.box = Ed25519PrivateKey.generate(), X25519PrivateKey.generate()
        self.routing, self.box_pub = pub(self.ed), pub(self.box)
        self.payload = hub_payload
        self.frames: asyncio.Queue = asyncio.Queue()
        self.controls: list[dict] = []
        self._http = self._ws = self._reader = None

    async def connect(self) -> None:
        self._http = aiohttp.ClientSession()
        async with self._http.get(self.url + "/challenge") as r:
            ch = (await r.json())["challenge"]
        self._ws = await self._http.ws_connect(self.url.replace("http", "ws", 1) + "/ws")
        await self._ws.send_str(json.dumps({"type": "hello", "pubkey_b64": self.routing,
                                            "signed_challenge_b64": b64(self.ed.sign(ch.encode())), "challenge": ch}))
        ack = json.loads((await self._ws.receive()).data)
        assert ack["type"] == "hello-ack", ack
        self._reader = asyncio.create_task(self._read())

    async def close(self) -> None:
        if self._reader:
            self._reader.cancel()
        if self._ws:
            await self._ws.close()
        if self._http:
            await self._http.close()

    async def _read(self) -> None:
        async for m in self._ws:
            f = json.loads(m.data)
            if f["type"] != "envelope":
                self.controls.append(f)
                continue
            await self.frames.put((f, json.loads(open_sealed(f["nonce_b64"], f["ciphertext_b64"], self.box,
                                                             self.payload["box"]))))

    async def _send(self, env: dict) -> None:
        await self._ws.send_str(json.dumps({"type": "envelope", "to": self.payload["hub"], **env}))

    async def send_frame(self, frame: dict, mid: str | None = None) -> None:
        nonce, ct = seal(json.dumps(frame).encode(), self.box, self.payload["box"])
        await self._send({"nonce_b64": nonce, "ciphertext_b64": ct, **({"mid": mid} if mid else {})})

    async def pair(self, secret: str | None = None, routing: str | None = None, wait: bool = True,
                   extra: dict | None = None):
        body = {"k": "pair", "secret": secret or self.payload["secret"], "routing": routing or self.routing,
                **(extra or {})}
        nonce, ct = seal(json.dumps(body).encode(), self.box, self.payload["box"])
        blob = base64.b64decode(pub(self.box).encode()) + base64.b64decode(ct)
        await self._send({"nonce_b64": nonce, "ciphertext_b64": b64(blob)})
        if wait:
            return (await asyncio.wait_for(self.frames.get(), 5))[1]

    async def request(self, method: str, path: str, *, query=None, body=None, rid: str | None = None,
                      timeout: float = 5) -> dict:
        rid = rid or "01" + secrets.token_hex(12).upper()
        await self.send_frame({"k": "req", "id": rid, "method": method, "path": path, "query": query, "body": body},
                              mid=rid)
        return await self.next_frame("res", timeout)

    async def next_frame(self, kind: str, timeout: float = 5) -> dict:
        end = time.monotonic() + timeout
        while True:
            _, f = await asyncio.wait_for(self.frames.get(), max(0.01, end - time.monotonic()))
            if f.get("k") == kind:
                return f


async def make_hub():
    """A hub app over fake drivers (same wiring as test_server.py) plus an HTTP client for comparing doors."""
    from aiohttp.test_utils import TestClient, TestServer
    from printerpilot_hub.audit import AuditLog
    from printerpilot_hub.auth import TokenStore
    from printerpilot_hub.camera import CameraHub
    from printerpilot_hub.credentials import MemoryStore
    from printerpilot_hub.executor import Executor
    from printerpilot_hub.manager import Manager
    from printerpilot_hub.recorder import RecordingStore
    from printerpilot_hub.server import Context, build_app
    from fakes import FakeDriver, ManagedFake

    store = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=store, driver_factory=lambda fam: ManagedFake)
    drv = FakeDriver("sv08-max", "printing")
    mgr.entries["sv08-max"] = {"id": "sv08-max", "name": "SV08", "colour": "#fff", "family": "moonraker",
                               "host": "fake.local", "brand": "", "model": "", "shape": "corexy_enclosed"}
    mgr.drivers["sv08-max"] = drv
    mgr.connected.add("sv08-max")
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=store, tokens=TokenStore(), started=time.time())
    app = build_app(ctx)
    http = TestClient(TestServer(app))
    await http.start_server()
    http.h = {"Authorization": f"Bearer {ctx.tokens.create('test')}"}
    http.ctx, http.drv = ctx, drv
    return http


async def close_hub(http) -> None:
    await http.ctx.cameras.close()
    await http.close()
    http.ctx.store.close()
