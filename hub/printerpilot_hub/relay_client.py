"""The hub's client of the Owlka relay: GET /challenge -> sign -> GET /ws (upgrade) -> hello -> hello-ack,
then sealed envelopes in both directions (docs/SPEC-TRANSPORT.md section 5).

The relay is a new client's problem only: nothing here needs a change on the relay. It is unattended
background code, so the rules are: every failure is logged with its reason, a dead relay costs nothing
but retries (the hub's HTTP server never depends on this task), and a frame the hub cannot act on is
logged and dropped rather than guessed at. Payloads and keys are never logged."""
from __future__ import annotations

import asyncio
import base64
import binascii
import json
from dataclasses import replace
import logging
import random
import secrets
import time
from typing import Any, Awaitable, Callable

import aiohttp

from .relay_crypto import CryptoError, open_sealed, seal
from .ownership import OWNER_DAMAGED
from .relay_identity import HubIdentity, b64
from .relay_peers import PairingStore, Peer, PeerStore, PeerStoreError
from .tunnel import Tunnel

log = logging.getLogger("printerpilot.relay")

BACKOFF_MIN_S = 1.0
BACKOFF_MAX_S = 60.0

# The relay's own limit, read from its source rather than remembered: `WS_MAX_MESSAGE_BYTES` in
# the relay's ws/conn.rs, applied to the socket as both `max_message_size` and `max_frame_size`.
# A larger frame does not come back as an error -- the relay CLOSES THE SOCKET. Verified; a review had
# quoted 1 MiB and this is the check of that claim, not a copy of it.
RELAY_MAX_FRAME_BYTES = 1024 * 1024
# Our own ceiling sits under theirs. The margin is for the relay's framing of what we hand it and for
# any header it adds: being a few bytes under a hard disconnect is not a margin worth having, and the
# cost of being conservative is one 413 on an answer that was nearly too big anyway.
MAX_FRAME_BYTES = RELAY_MAX_FRAME_BYTES - 8 * 1024
STABLE_AFTER_S = 30.0            # a session shorter than this does not reset the backoff
HELLO_TIMEOUT_S = 15.0
EV_POLL_S = 1.0                  # same cadence as the SSE stream: at most one update per second
TOPICS = {"printers"}

# ---- camera frames over the relay ---------------------------------------------------------------
# `GET /v1/cameras/<id>/live` is `@not_tunnelled` and stays that way: an MJPEG response never ends, so it
# cannot be one sealed request/response pair. It answers 501 through the relay, correctly. This topic is the
# other shape of the same thing -- discrete frames PUSHED as `ev`, each one its own sealed envelope, which the
# transport already does for the printer list.
#
# THE CAP IS THE DESIGN, NOT A LIMITATION TO BE RAISED LATER. Measured on this hub:
#
#   camera            p50 frame   sealed (x1.78)   native rate at source
#   SV08 Max            68 KB        122 KB        6.1 fps (measured, mjpg-streamer)
#   Snapmaker U1        94 KB        168 KB        ~1 frame / 3 s (FIRMWARE CEILING, not ours)
#   Bambu A1           124 KB        221 KB        discrete JPEGs on TLS port 6000
#
#   rate          relay egress/watcher   the HUB'S OWN UPLOAD per watcher
#   1 per 5 s          123 MB/h                 0.27 Mbit/s
#   2 fps  (this)      1.2 GB/h                 2.66 Mbit/s
#   6.1 fps native     3.7 GB/h                 8.10 Mbit/s  <- ~81% of a typical UK FTTC uplink
#
# The binding constraint is NOT the relay's bandwidth bill (even 1,000 customers watching an hour a day at
# full rate is ~EUR 100/month of overage). It is the CUSTOMER'S OWN UPLOAD, which this hub shares with
# everything else in their house -- including the owner's live sessions over this same relay. At the native
# rate one watcher would take four fifths of an ordinary uplink, so "carry it all" breaks the transport it
# rides on. Downstream agrees: an ordinary 4G connection sustains ~1.5 fps and a congested cell ~0.4 fps.
#
# A print camera also watches a scene that changes at the pace of a print. Two frames a second is most of the
# value; the U1 physically cannot beat one every three seconds whatever we build. That is why this is a capped
# frame channel and not WebRTC: WebRTC would add a transcoder on the customer's Mac, a second crypto path to
# review and TURN relaying for the NATs that refuse peer-to-peer, to deliver smoothness on one of three cameras.
CAMERA_TOPIC_PREFIX = "camera:"
CAMERA_INTERVAL_FAST_S = 0.5     # the cap: "a new picture about twice a second"
CAMERA_INTERVAL_SLOW_S = 5.0     # the step-down floor, reached on a congested link
CAMERA_SEND_SLOW_S = 0.4         # a seal-and-send slower than this says the link cannot keep up
CAMERA_STEP_UP_AFTER = 6         # consecutive quick sends before easing the rate back up
# The sealed envelope caps out at a 571 KB raw JPEG (1,040,384 / 1.78, measured). Nothing on this hub comes
# close -- the largest frame ever recorded here is 197 KB -- but a 4K camera could, and an oversized `ev`
# frame is dropped with a log rather than answered with a 413, so it would fail silently. Checked here instead.
CAMERA_MAX_RAW_BYTES = 500 * 1024
# How many sends in a row may fail to reach any phone before the camera is let go. NARROW, AND NOT THE
# BACKSTOP IT LOOKS LIKE: `_send` reports whether the frame was written to the RELAY's socket, and a frame
# addressed to a vanished phone is written perfectly well -- the relay accepts it and then drops it. So this
# only ever fires when the hub's own socket write fails, which is already a reconnect. Kept because it is
# cheap and correct for that case; the real backstop is CAMERA_SUB_STALE_S below.
#
# 30 AT THE CAP IS ABOUT 15 SECONDS, AND IT WAS 5 (~2.5 s) UNTIL THAT WAS READ AS A PRODUCT DECISION RATHER
# THAN A NUMBER. Letting the camera go after two and a half seconds of non-delivery means an ordinary
# lock-screen glance, or carrying the phone through the house, costs a reopen -- which reads as "the camera
# keeps dropping", the exact complaint this channel exists to end. Holding a camera for fifteen seconds after
# a disappearance that produced no `peer-offline` is cheap; a camera that visibly drops whenever he looks
# away is not. `peer-offline` remains the fast path and fires immediately for a phone that has really gone.
CAMERA_GIVE_UP_AFTER = 30
# THE GUARANTEED BACKSTOP. The phone re-sends `sub on` for every topic it is watching every 60 s
# (`resubscribeEvery` in `RelayTransport.swift`), which makes a live subscription a heartbeat. Three missed
# beats and the watcher is gone, whatever the relay did or did not tell us.
#
# This exists because `peer-offline` CANNOT be relied on alone, by the relay's own description of it: it is
# sent with `try_send` and a discarded result ("a dropped cosmetic hint is harmless") and is throttled to one
# per 500 ms per sender/peer pair. It is the fast path, not a guarantee. A held-open camera is a cost the
# customer pays in bandwidth and, on the U1, in a monitor kept awake, so it needs a net that cannot be
# dropped.
CAMERA_SUB_STALE_S = 185.0


class RelayRefused(Exception):
    """The relay answered the handshake with an error, or with something that is not a hello-ack."""


#: A printers snapshot is pushed at least this often even when only `heard_at` moved, so the apps' own age clock is re-based.
HEARTBEAT_S = 5.0


def _without_heard_at(body: Any) -> Any:
    """The snapshot with every printer's ``heard_at`` removed (compared for change; never sent that way)."""
    if isinstance(body, dict):
        return {k: _without_heard_at(v) for k, v in body.items() if k != "heard_at"}
    if isinstance(body, list):
        return [_without_heard_at(v) for v in body]
    return body


def camera_topic_id(topic: Any) -> str | None:
    """`camera:<id>` -> `<id>`, or None for anything else. Topics are not a fixed set once a camera id is in
    one, so `TOPICS` cannot hold them; the id is still checked rather than trusted, because it is chosen by
    the phone and reaches a dict key and a log line."""
    if not isinstance(topic, str) or not topic.startswith(CAMERA_TOPIC_PREFIX):
        return None
    cid = topic[len(CAMERA_TOPIC_PREFIX):]
    if not cid or len(cid) > 128 or not all(c.isalnum() or c in "-_." for c in cid):
        return None
    return cid


def ws_url(base: str) -> str:
    base = base.rstrip("/")
    if base.startswith("https://"):
        return "wss://" + base[len("https://"):] + "/ws"
    if base.startswith("http://"):
        return "ws://" + base[len("http://"):] + "/ws"
    raise ValueError(f"relay url must start with http:// or https://, got {base.split('://')[0]!r}")


class RelayClient:
    def __init__(self, base_url: str, identity: HubIdentity, peers: PeerStore, pairing: PairingStore,
                 tunnel: Tunnel, snapshot: Callable[[], Awaitable[Any]], sleep=asyncio.sleep,
                 on_delivered: Callable[[Any], None] | None = None, cameras: Any = None,
                 verifier: Any = None, owner: Any = None, pair_limiter: Any = None,
                 tokens: Any = None):
        ws_url(base_url)                                   # fail at construction, not on the first connect
        self.base_url = base_url.rstrip("/")
        self._id, self._peers, self._pairing, self._tunnel = identity, peers, pairing, tunnel
        self._snapshot, self._sleep = snapshot, sleep
        # THIS IS A SECOND DELIVERY CHANNEL AND IT IS EASY TO MISS. A subscribed phone is sent the whole
        # printer list over this WebSocket, never asking `GET /v1/printers` at all -- so without this
        # callback an alert could be put in front of a remote phone with nothing recording that it was, and
        # auto-retiring (`alert_state`) would never happen for anyone using the hub from outside the house.
        # That fails SAFE (the alert is kept, not lost) but it is the midnight bug surviving on the one route
        # the user actually uses from his phone.
        #
        # Called only after a frame has actually been sealed and sent to at least one paired peer --
        # not for the snapshot `_ev_loop` takes to diff against the last one, which goes nowhere.
        self._on_delivered = on_delivered
        # Pairing BY ACCOUNT (account_directory.py). All three or none: without a verifier and an owner record this
        # hub simply answers an account pairing with a refusal, which is the safe state.
        self._verifier, self._owner = verifier, owner
        self._tokens = tokens        # TokenStore: lets a re-pairing retire the old install's lan token too
        if pair_limiter is None:
            from .pair_limit import FailureLimiter
            pair_limiter = FailureLimiter()
        self._pair_limiter = pair_limiter
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._send_lock = asyncio.Lock()
        self._subs: dict[str, set[str]] = {}               # topic -> phones' routing keys
        # The CameraHub (duck-typed: acquire / release / snapshot). None disables camera topics entirely, which
        # is what every existing test and any hub built without cameras gets: a sub for one is then refused like
        # any other unknown topic rather than crashing.
        self._cameras = cameras
        self._cam_pumps: dict[str, asyncio.Task] = {}       # camera topic -> its pump
        self._cam_sub_at: dict[str, float] = {}             # camera topic -> when its `sub on` was last seen
        self.cam_interval_s: dict[str, float] = {}          # camera topic -> current interval (observable in tests)
        self._tasks: set[asyncio.Task] = set()
        self._last_ev: str | None = None
        self._last_steady: str | None = None
        self._last_push = 0.0
        self.ev_poll_s = EV_POLL_S
        self.connected = False
        self.last_error: str | None = None
        # `nudge()`: "the network may have changed under you, reconnect now" (the computer woke from sleep). Inert unless called.
        self._wake = asyncio.Event()
        self._session_task: asyncio.Task | None = None
        self._nudged = False

    def in_use(self) -> bool:
        """The relay is doing something a sleeping PC would break: it is connected AND a phone is paired to reach this hub through
        it. A hub with no paired phone has no one to answer, so it does not keep the PC awake."""
        try:
            return bool(self.connected and self._peers.all())
        except Exception:                                  # noqa: BLE001 -- unreadable pairing list: say "not in use", never raise
            return False

    def nudge(self) -> None:
        """Reconnect NOW, without waiting out a back-off and without waiting for a dead connection to time out. Called when the
        computer has just woken from sleep: the socket the relay once held is gone but the OS may not know yet, so the
        heartbeat would take up to a minute to notice, and a hub that was backing off at 60 s would wait out the rest of it.
        Safe to call at any time, from the event loop's thread."""
        self._wake.set()
        t = self._session_task
        if t is not None and not t.done():
            self._nudged = True
            t.cancel()

    async def _run_session(self) -> None:
        self._session_task = asyncio.ensure_future(self._session())
        try:
            await self._session_task
        finally:
            self._session_task = None

    async def _pause_before_retry(self, seconds: float) -> bool:
        """Wait out the back-off, or less if nudged. True when a nudge cut it short."""
        if self._wake.is_set():
            self._wake.clear()
            return True
        sleeper = asyncio.ensure_future(self._sleep(seconds))
        waker = asyncio.ensure_future(self._wake.wait())
        try:
            await asyncio.wait({sleeper, waker}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in (sleeper, waker):
                if not t.done():
                    t.cancel()
            await asyncio.gather(sleeper, waker, return_exceptions=True)
        woken = self._wake.is_set()
        self._wake.clear()
        return woken

    # ---- supervision -------------------------------------------------------------------------
    async def run(self) -> None:
        """Connect, serve, and reconnect with backoff until cancelled."""
        delay = BACKOFF_MIN_S
        while True:
            started = time.monotonic()
            woken = False
            try:
                await self._run_session()
                self.last_error = "the relay closed the connection"
                log.warning("relay connection closed; reconnecting")
            except asyncio.CancelledError:
                me = asyncio.current_task()
                if not self._nudged or (me is not None and getattr(me, "cancelling", lambda: 0)()):
                    raise                                  # our caller cancelled us (even if a nudge came too): end, as always
                self._nudged = woken = True
                self.last_error = "reconnecting after the computer woke up"
                log.info("relay: reconnecting now (nudged)")
            except (aiohttp.ClientError, asyncio.TimeoutError, OSError, RelayRefused) as e:
                self.last_error = f"{type(e).__name__}: {e}"
                log.warning("relay unavailable (%s); retrying in %.0fs", self.last_error, delay)
            except Exception as e:    # a bug here must not end the supervisor: log it loudly and keep going
                self.last_error = f"{type(e).__name__}: {e}"
                log.exception("relay client failed unexpectedly; retrying in %.0fs", delay)
            finally:
                self.connected = False
                self._ws = None
            self._nudged = False
            if woken:
                delay = BACKOFF_MIN_S
                self._wake.clear()
                continue
            if time.monotonic() - started >= STABLE_AFTER_S:
                delay = BACKOFF_MIN_S
            if await self._pause_before_retry(delay * random.uniform(0.8, 1.2)):
                delay = BACKOFF_MIN_S                      # nudged during the back-off: start again from the shortest wait
                continue
            delay = min(delay * 2, BACKOFF_MAX_S)

    async def _session(self) -> None:
        timeout = aiohttp.ClientTimeout(total=None, connect=10, sock_connect=10)
        async with aiohttp.ClientSession(timeout=timeout) as http:
            async with http.get(self.base_url + "/challenge", timeout=aiohttp.ClientTimeout(total=15)) as r:
                if r.status != 200:
                    raise RelayRefused(f"GET /challenge answered HTTP {r.status}")
                challenge = (await r.json())["challenge"]
            async with http.ws_connect(ws_url(self.base_url), heartbeat=25) as ws:
                await ws.send_str(json.dumps({
                    "type": "hello", "pubkey_b64": self._id.routing_pubkey_b64,
                    "signed_challenge_b64": self._id.sign_challenge(challenge), "challenge": challenge}))
                ack = await self._read_ack(ws)
                if ack.get("pubkey_b64") != self._id.routing_pubkey_b64:
                    raise RelayRefused("hello-ack names a different key than ours")
                self._ws, self.connected, self.last_error = ws, True, None
                log.info("connected to the relay as %s...", self._id.routing_pubkey_b64[:8])
                self._last_ev = None                       # every subscriber gets a fresh snapshot
                self._last_steady = None
                ev = asyncio.create_task(self._ev_loop(), name="relay-ev")
                try:
                    await self._read_loop(ws)
                finally:
                    ev.cancel()
                    # The subscriptions died with the socket, so every camera upstream being held open for a
                    # subscriber is now being held for nobody. Released before the reconnect, not after it.
                    pumps = self._stop_all_camera_pumps()
                    await asyncio.gather(ev, *pumps, return_exceptions=True)
                    self.connected = False

    async def _read_ack(self, ws: aiohttp.ClientWebSocketResponse) -> dict:
        msg = await asyncio.wait_for(ws.receive(), HELLO_TIMEOUT_S)
        if msg.type != aiohttp.WSMsgType.TEXT:
            raise RelayRefused(f"relay closed the handshake ({msg.type.name})")
        try:
            frame = json.loads(msg.data)
        except ValueError:
            raise RelayRefused("relay sent a handshake reply that is not JSON") from None
        if frame.get("type") == "error":
            raise RelayRefused(f"relay refused the hello: {frame.get('reason')} (code={frame.get('code')})")
        if frame.get("type") != "hello-ack" or frame.get("ok") is not True:
            raise RelayRefused(f"unexpected handshake reply type {frame.get('type')!r}")
        return frame

    async def _read_loop(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        async for msg in ws:
            if msg.type != aiohttp.WSMsgType.TEXT:
                log.warning("ignoring a %s frame from the relay", msg.type.name)
                continue
            try:
                frame = json.loads(msg.data)
                kind = frame["type"]
            except (ValueError, KeyError, TypeError):
                log.warning("ignoring a relay frame that is not a typed JSON object")
                continue
            if kind == "envelope":
                self._spawn(self._on_envelope(frame))
            elif kind == "error":
                log.warning("relay error: %s (code=%s)", frame.get("reason"), frame.get("code"))
            elif kind == "peer-offline":
                # A PHONE THAT VANISHES NEVER SENDS `sub off`. The app being backgrounded, killed or losing
                # signal is the ordinary case, not the rare one, and before this the camera pump kept the
                # printer's camera held open and kept uploading ~2 fps of the customer's own bandwidth to
                # nobody until the relay socket happened to drop.
                #
                # THE FIELD IS `to`, AND IT CARRIES THE PEER THAT IS GONE. Read from the relay's own source
                # rather than guessed: the relay's ws/routing.rs builds this frame in two places, once
                # in reply to a frame we sent to an absent peer and once when a peer's socket drops, and both
                # spell it `{"type": "peer-offline", "to": <pubkey of the absent peer>}`. There is no `peer`
                # and no `from`. A first cut read those, so against the real relay it always got None and the
                # fast path never fired -- and the test passed because the test invented the frame.
                self._drop_camera_subs(frame.get("to"))
                log.debug("relay control frame %s", kind)
            elif kind == "relay-ack":
                log.debug("relay control frame %s", kind)
            else:
                log.info("ignoring unknown relay frame type %r", kind)
        if ws.exception():
            raise ws.exception()

    def _spawn(self, coro) -> None:
        t = asyncio.create_task(coro)
        self._tasks.add(t)
        t.add_done_callback(self._task_done)

    def _task_done(self, t: asyncio.Task) -> None:
        self._tasks.discard(t)
        if not t.cancelled() and t.exception() is not None:
            log.error("relay frame handler crashed", exc_info=t.exception())

    # ---- sending -----------------------------------------------------------------------------
    async def _send(self, obj: dict) -> bool:
        ws = self._ws
        if ws is None or ws.closed:
            return False
        async with self._send_lock:
            try:
                await ws.send_str(json.dumps(obj, separators=(",", ":")))
            except (aiohttp.ClientError, ConnectionResetError) as e:
                log.warning("send to the relay failed (%s: %s)", type(e).__name__, e)
                return False
        return True

    def _sealed_envelope(self, peer: Peer, frame: dict, mid: str | None) -> dict:
        nonce, ct = seal(json.dumps(frame, separators=(",", ":")).encode(), self._id.box, peer.box)
        env: dict[str, Any] = {"type": "envelope", "to": peer.routing, "nonce_b64": nonce, "ciphertext_b64": ct}
        if mid:
            env["mid"] = mid[:64]
        return env

    async def _send_sealed(self, peer: Peer, frame: dict, mid: str | None) -> bool:
        """Seal a frame and send it, REFUSING TO SEND ONE THE RELAY WOULD REJECT.

        The relay caps a frame at `RELAY_MAX_FRAME_BYTES` and closes the socket on anything larger -- we
        check against `MAX_FRAME_BYTES`, which is that minus our margin. This side
        had no limit and does not chunk, so a big answer -- a base64 camera snapshot, a long list -- got the
        relay closing the hub's socket, and the hub then reconnected and the phone asked again, into the
        same wall. The
        phone cannot recover from that and no wording helps: the request neither succeeds nor fails, it just
        kills the connection, repeatedly.

        So an oversized answer becomes a 413 the phone can read and show. That is a real answer to a real
        question ("this is too big to send this way") instead of a dropped connection. A frame with no `id`
        to answer under -- an event, a pairing reply -- is dropped with a log, because there is nothing to
        substitute and sending it would take the socket down with it.

        Measured on the ENVELOPE, not the frame: sealing is what the relay sees, and base64 of a nonce plus
        ciphertext is about a third larger than the plaintext, so checking the frame would pass things the
        relay still refuses.
        """
        env = self._sealed_envelope(peer, frame, mid)
        size = len(json.dumps(env, separators=(",", ":")).encode())
        if size <= MAX_FRAME_BYTES:
            return await self._send(env)

        rid = frame.get("id")
        if frame.get("k") != "res" or not isinstance(rid, str) or not rid:
            log.error("dropping a %s frame of %d bytes: over the relay's %d-byte limit and nothing to answer "
                      "under, so sending it would close the socket", frame.get("k"), size, MAX_FRAME_BYTES)
            return False
        log.warning("answer to %s is %d bytes sealed, over the relay's %d-byte limit; sending 413 instead",
                    rid, size, MAX_FRAME_BYTES)
        too_big = {"k": "res", "id": rid, "status": 413,
                   "body": {"reason": "That answer is too large to send to your phone from outside your "
                                      "home network.",
                            "fix": "Open PrinterPilot on the same Wi-Fi as your Mac to see it."}}
        return await self._send(self._sealed_envelope(peer, too_big, mid))

    # ---- receiving ---------------------------------------------------------------------------
    async def _on_envelope(self, env: dict) -> None:
        sender = env.get("from")
        if not isinstance(sender, str) or env.get("unsealed"):
            log.warning("dropping an envelope with no sender or marked unsealed")
            return
        try:
            peer = self._peers.get(sender)
        except PeerStoreError as e:
            log.error("cannot check pairing for %s...: %s", sender[:8], e)
            return
        if peer is None:
            await self._on_pair_attempt(sender, env)
            return
        try:
            plain = open_sealed(env.get("nonce_b64", ""), env.get("ciphertext_b64", ""), self._id.box, peer.box)
            frame = json.loads(plain)
        except (CryptoError, ValueError) as e:
            # Might be a phone retrying its pairing because our pair-ok never reached it.
            log.info("a frame from paired phone %s... did not open as a message (%s); trying it as a re-pair",
                     sender[:8], type(e).__name__)
            await self._on_pair_attempt(sender, env, known=peer)
            return
        self._note_seen(sender)
        mid = env.get("mid")
        if isinstance(mid, str) and mid:                    # the peer hop of the relay's two-hop ack
            await self._send({"type": "relay-ack", "to": sender, "mid": mid, "hop": "peer"})
        kind = frame.get("k") if isinstance(frame, dict) else None
        if kind == "req":
            res = await self._tunnel.handle(sender, frame)
            if res is not None:
                if not await self._send_sealed(peer, res, f"{res['id']}.{secrets.token_hex(4)}"):
                    log.warning("could not deliver the response to request %s; the phone will retry it", res["id"])
        elif kind == "sub":
            await self._on_sub(peer, frame)
        else:
            log.warning("ignoring a frame of unknown kind %r from %s...", kind, sender[:8])

    async def _on_pair_attempt(self, sender: str, env: dict, known: Peer | None = None) -> None:
        """A frame from a key we do not know. The only thing it can legitimately be is a pairing request:
        its ciphertext is `phone_box_pubkey(32) || sealed body`, sealed to OUR box key, carrying the one-time
        secret from `pair-relay`. The relay sees the phone's public box key and nothing else."""
        try:
            blob = base64.b64decode(env.get("ciphertext_b64", ""), validate=True)
            if len(blob) < 32:
                raise CryptoError("too short to carry a key")
            phone_box = b64(blob[:32])
            body = json.loads(open_sealed(env.get("nonce_b64", ""), b64(blob[32:]), self._id.box, phone_box))
            claimed = body["routing"]
            secret = body.get("secret")
            account_token = body.get("identity_token")
        except (CryptoError, ValueError, KeyError, TypeError, binascii.Error):
            log.warning("dropping a frame from %s..., which is neither a valid message nor a valid pairing", sender[:8])
            return
        install_id = body.get("install_id")
        candidate = Peer(routing=sender, box=phone_box, label=str(body.get("label") or "phone"),
                         device_id=install_id[:128] if isinstance(install_id, str) else "")
        if claimed != sender or body.get("k") != "pair":
            log.warning("refusing a pairing from %s...: its sealed key claim does not match the relay's", sender[:8])
            return
        if known is not None and known.box == phone_box:
            # Sealed by the very box key already on file, so the sender IS that phone: say pair-ok again.
            log.info("phone %s... is already paired; repeating pair-ok", sender[:8])
            await self._send_sealed(known, {"k": "pair-ok"}, None)
            return
        if account_token is not None:
            await self._pair_by_account(candidate, body.get("provider", "apple"), account_token)
            return
        if not isinstance(secret, str):
            log.warning("dropping a pairing from %s... that carries neither a code nor a sign-in", sender[:8])
            return
        try:
            ok = self._pairing.consume(secret)
            if ok:
                self._peers.add(candidate)
                self._retire_superseded(candidate)
        except PeerStoreError as e:
            log.error("pairing from %s... failed: %s", sender[:8], e)
            return
        if ok:
            log.info("paired a new phone %s...", sender[:8])
            await self._send_sealed(candidate, {"k": "pair-ok"}, None)
        else:
            log.warning("pairing from %s... refused: the code is wrong, used or expired", sender[:8])
            await self._send_sealed(candidate, {"k": "pair-refused",
                                                "reason": "That pairing code is wrong or has expired."}, None)

    def _note_seen(self, routing: str) -> None:
        """Bookkeeping for the 30-day rule. It must never get in the way of the frame being served."""
        try:
            self._peers.touch(routing)
        except (PeerStoreError, OSError):
            log.warning("could not record that %s... was seen", routing[:8])

    def _retire_superseded(self, new: Peer) -> None:
        """A phone has just paired: drop its older pairings (and their lan tokens), so a reinstall does not leave
        every earlier install able to reach the hub. Only ever removes OTHER entries, never the one just added, and
        any failure here is logged and ignored: the pairing itself has already succeeded."""
        try:
            gone = self._peers.retire_superseded(new)
            if gone:
                n = self._tokens.retire_relay_phones([p.routing for p in gone]) if self._tokens is not None else 0
                log.info("retired %d older pairing(s) and %d token(s) of the phone that just paired (%s...)",
                         len(gone), n, new.routing[:8])
        except Exception:      # noqa: BLE001 -- housekeeping, after a pairing that has already succeeded
            log.exception("could not retire the older pairings of %s...", new.routing[:8])

    async def _pair_by_account(self, candidate: Peer, provider: Any, token: Any) -> None:
        """A phone proves it is the OWNER'S, instead of presenting a one-time secret. Four things must all hold, and the
        order matters:

          1. the hub already has an owner. THIS PATH CAN NEVER CREATE ONE: it calls `owns`, which only reads. An
             unclaimed hub is claimed on the home Wi-Fi (`POST /v1/pair`) and nowhere else.
          2. the Apple/Google token is genuine, for this app, unexpired (`IdentityVerifier`), AND carries the nonce
             that binds it to (this phone's routing key, this phone's box key, THIS hub's routing key). The phone's
             keys come from the sealed envelope itself: the box key is the one the AEAD authenticated, the routing
             key is the one the relay stamped and the sealed body repeats.
          3. the account in the token is the recorded owner.
          4. the phone has not failed here too often (`pair_limiter`, keyed by the phone's routing key).
        """
        from .account_directory import BindError, bind_nonce
        from .identity import IdentityError

        async def refuse(reason: str, fix: str = "") -> None:
            log.warning("account pairing from %s... refused: %s", candidate.routing[:8], reason)
            await self._send_sealed(candidate, {"k": "pair-refused", "reason": reason, **({"fix": fix} if fix else {})}, None)

        if self._verifier is None or self._owner is None or not isinstance(provider, str) or not isinstance(token, str):
            await refuse("This Mac can't pair by account from outside the house.", "Pair on the same Wi-Fi as the Mac.")
            return
        if self._pair_limiter.blocked(candidate.routing):
            await refuse("Too many sign-in attempts in a row.", "Wait five minutes, then try again.")
            return
        try:
            if not self._owner.is_claimed():
                await refuse("This Mac has not been set up yet.",
                             "Set it up once, on the same Wi-Fi as the Mac. After that it can be found from anywhere.")
                return
            if self._owner.is_damaged():
                await refuse(*OWNER_DAMAGED)
                return
            nonce = bind_nonce(candidate.routing, candidate.box, self._id.routing_pubkey_b64)
            who = await self._verifier.verify(provider, token, expected_nonce=nonce)
            if not self._owner.owns(who):
                self._pair_limiter.record_failure(candidate.routing)
                await refuse("This PrinterPilot belongs to a different account.",
                             "Sign in with the account you set it up with, or reset it from the Mac.")
                return
            candidate = replace(candidate, account=who.account if isinstance(getattr(who, "account", None), str) else "")
            self._peers.add(candidate)
            self._retire_superseded(candidate)
        except BindError:
            await refuse("That phone's keys were not usable.")
            return
        except IdentityError as e:
            if e.status != 503:
                self._pair_limiter.record_failure(candidate.routing)
            await refuse(e.reason, e.fix)
            return
        except PeerStoreError as e:
            log.error("account pairing from %s... failed: %s", candidate.routing[:8], e)
            return
        log.info("paired a new phone %s... by account", candidate.routing[:8])
        await self._send_sealed(candidate, {"k": "pair-ok"}, None)

    # ---- sub / ev ----------------------------------------------------------------------------
    async def _on_sub(self, peer: Peer, frame: dict) -> None:
        topic, on = frame.get("topic"), frame.get("on")
        cid = camera_topic_id(topic) if self._cameras is not None else None
        if (topic not in TOPICS and cid is None) or not isinstance(on, bool):
            log.warning("ignoring a bad sub frame from %s... (topic=%r)", peer.routing[:8], topic)
            return
        subs = self._subs.setdefault(topic, set())
        if on:
            subs.add(peer.routing)
            if cid is not None:
                # Every `sub on` is a heartbeat, not just the first: the phone repeats it every 60 s, which is
                # what lets a pump notice its watcher is gone even if no `peer-offline` ever arrives.
                self._cam_sub_at[str(topic)] = time.monotonic()
                # No immediate push here: the pump sends the first frame, so a new subscriber never gets a
                # picture older than the one the next tick would carry.
                self._ensure_camera_pump(str(topic), cid)
            else:
                await self._push(topic, only=peer)         # a new subscriber starts from the current state
        else:
            subs.discard(peer.routing)
            if cid is not None and not subs:
                self._stop_camera_pump(str(topic))

    # ---- camera frame pump -------------------------------------------------------------------
    def _ensure_camera_pump(self, topic: str, cid: str) -> None:
        t = self._cam_pumps.get(topic)
        if t is None or t.done():
            self._cam_pumps[topic] = asyncio.create_task(self._camera_pump(topic, cid), name=f"relay-{topic}")

    def _stop_camera_pump(self, topic: str) -> None:
        t = self._cam_pumps.pop(topic, None)
        self.cam_interval_s.pop(topic, None)
        self._cam_sub_at.pop(topic, None)
        if t is not None and not t.done():
            t.cancel()

    def _drop_camera_subs(self, routing: Any) -> None:
        """Forget one phone's camera subscriptions, and stop any pump that is now watching for nobody."""
        if not isinstance(routing, str) or not routing:
            return
        for topic in [t for t in self._subs if camera_topic_id(t) is not None]:
            subs = self._subs.get(topic) or set()
            subs.discard(routing)
            if not subs:
                self._stop_camera_pump(topic)

    def _stop_all_camera_pumps(self) -> list[asyncio.Task]:
        """A dropped WebSocket means nobody is watching through it. Holding the camera upstream open past that
        would keep the printer's camera service busy, and (on the U1) keep waking its monitor, for nobody.

        Returns the cancelled tasks so the caller can await them: `release()` runs in each pump's `finally`, so
        the upstream is only actually let go once the task has finished unwinding."""
        stopped = []
        for topic in list(self._cam_pumps):
            t = self._cam_pumps.get(topic)
            if t is not None:
                stopped.append(t)
            self._stop_camera_pump(topic)
        for topic in [t for t in self._subs if camera_topic_id(t) is not None]:
            self._subs.pop(topic, None)
        return stopped

    async def _camera_pump(self, topic: str, cid: str) -> None:
        """Push the camera's NEWEST picture to every subscriber, at most twice a second, slowing down when the
        link cannot keep up.

        It reads `CameraHub.snapshot`, which returns the latest cached frame while a holder keeps the upstream
        open, rather than draining a per-subscriber queue. That is deliberate: a queue can hand back a frame
        that was fresh when it was queued, so on a slow link the customer would watch the past in order. Asking
        for "the newest there is" each tick makes staleness structurally impossible instead of a function of
        the queue's size.
        """
        interval = CAMERA_INTERVAL_FAST_S
        self.cam_interval_s[topic] = interval
        quick_run = 0
        undelivered = 0
        held = False
        try:
            self._cameras.acquire(cid)                     # hold the upstream open: one connection, many viewers
            held = True
            while True:
                try:
                    frame = await self._cameras.snapshot(cid)
                except asyncio.CancelledError:
                    raise
                except Exception as e:                     # noqa: BLE001 -- any driver failure is a message, not a crash
                    # SAYS SO IN PLAIN ENGLISH, WITH SOMETHING TO DO. Silence and a bare status code are what
                    # made four screens useless; the driver already writes these for a person, so they are
                    # passed through verbatim rather than re-worded here.
                    await self._push(topic, body={"problem": {
                        "reason": getattr(e, "reason", None) or "The camera is not sending pictures.",
                        "fix": getattr(e, "fix", None) or "The printer's camera service may be switched off."}})
                    await asyncio.sleep(CAMERA_INTERVAL_SLOW_S)
                    continue
                if len(frame) > CAMERA_MAX_RAW_BYTES:
                    log.warning("camera %s sent a %d-byte picture, over the %d-byte ceiling for one envelope; "
                                "skipping it", cid, len(frame), CAMERA_MAX_RAW_BYTES)
                    await self._push(topic, body={"problem": {
                        "reason": "This camera's pictures are too large to send from outside your home network.",
                        "fix": "Lower the camera's resolution, or view it on the same Wi-Fi as your Mac."}})
                    await asyncio.sleep(CAMERA_INTERVAL_SLOW_S)
                    continue
                began = time.monotonic()
                went = await self._push(topic, body={"jpeg_b64": base64.b64encode(frame).decode("ascii"),
                                                     "at": time.time()})
                took = time.monotonic() - began
                # NOBODY IS WATCHING ANY MORE. Two ways that happens without a `sub off`: the phone was
                # unpaired (`_push` drops it from the topic), or it is simply gone and every send fails. Either
                # way, keeping the printer's camera held open and uploading at 2 fps is spending the customer's
                # bandwidth on an audience of none.
                if not self._subs.get(topic):
                    log.info("no one is watching %s any more; letting the camera go", topic)
                    return
                stale_for = time.monotonic() - self._cam_sub_at.get(topic, 0.0)
                if stale_for > CAMERA_SUB_STALE_S:
                    log.info("%s has not been re-subscribed for %.0fs (three missed heartbeats); letting the "
                             "camera go", topic, stale_for)
                    self._subs.pop(topic, None)
                    return
                undelivered = 0 if went else undelivered + 1
                if undelivered >= CAMERA_GIVE_UP_AFTER:
                    log.info("%s has not reached a phone in %d tries; letting the camera go",
                             topic, undelivered)
                    return
                # ADAPTIVE STEP-DOWN. The clock is the send itself: sealing and writing to the socket blocks
                # until the link takes the bytes, so a slow send IS the congestion signal. No probing needed.
                if took >= CAMERA_SEND_SLOW_S:
                    quick_run = 0
                    interval = min(interval * 2, CAMERA_INTERVAL_SLOW_S)
                else:
                    quick_run += 1
                    if quick_run >= CAMERA_STEP_UP_AFTER:
                        quick_run = 0
                        interval = max(interval / 2, CAMERA_INTERVAL_FAST_S)
                self.cam_interval_s[topic] = interval
                await asyncio.sleep(interval)
        except asyncio.CancelledError:
            raise
        except Exception:
            # A CRASH MUST NOT LOOK LIKE A WORKING CAMERA. Nothing restarts this pump until a fresh `sub`, so
            # without this the last picture sent would sit on the phone looking live for as long as the screen
            # stayed open. Saying so costs one frame and is the difference between "stale" and "lying".
            log.exception("the camera frame pump for %s stopped", topic)
            try:
                await self._push(topic, body={"problem": {
                    "reason": "PrinterPilot stopped receiving pictures from this camera.",
                    "fix": "Close this camera and open it again."}})
            except Exception:       # noqa: BLE001 -- the socket may be the thing that just broke
                log.debug("could not tell %s's watchers that the pump stopped", topic)
        finally:
            if held:
                self._cameras.release(cid)

    async def _push(self, topic: str, only: Peer | None = None, body: Any = None) -> bool:
        """-> whether the frame reached at least one paired phone. The camera pump needs that answer: a phone
        that is simply gone never sends `sub off`, so delivery is the only signal that anyone is still there."""
        if body is None:
            body = await self._snapshot()
        targets = [only] if only else []
        if not only:
            for routing in list(self._subs.get(topic, ())):
                try:
                    p = self._peers.get(routing)
                except PeerStoreError as e:
                    log.error("cannot check pairing for %s...: %s", routing[:8], e)
                    continue
                if p is None:                              # unpaired since: revoked, stop sending
                    self._subs[topic].discard(routing)
                else:
                    targets.append(p)
        went = False
        for p in targets:
            went = await self._send_sealed(p, {"k": "ev", "topic": topic, "body": body}, None) or went
        if went and topic == "printers" and self._on_delivered is not None:
            try:
                self._on_delivered(body)
            except Exception:       # noqa: BLE001 -- bookkeeping must never break the subscription
                log.exception("could not record that a printer snapshot was delivered")
        return went

    async def _ev_loop(self) -> None:
        while True:
            try:
                body = await self._snapshot()
                encoded = json.dumps(body, sort_keys=True)
                # `heard_at` is a wall-clock time that moves every second for a live printer; the apps count its age
                # themselves, so it alone is not a change worth a push (it used to push every second, and made the
                # "nothing changing" test fail whenever a poll window crossed a second). A heartbeat still refreshes it.
                steady = json.dumps(_without_heard_at(body), sort_keys=True)
                now = time.monotonic()
                if steady != self._last_steady or now - self._last_push >= HEARTBEAT_S:
                    self._last_steady, self._last_push = steady, now
                    self._last_ev = encoded
                    if self._subs.get("printers"):
                        await self._push("printers", body=body)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("could not build a status update for subscribers")
            await asyncio.sleep(self.ev_poll_s)
