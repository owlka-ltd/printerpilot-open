"""The hub's relay client against a stand-in relay that really verifies the handshake."""
import asyncio
import json
import logging

import pytest

from printerpilot_hub import hub as hub_mod
from printerpilot_hub import paths
from printerpilot_hub.relay_client import BACKOFF_MAX_S, RelayClient
from printerpilot_hub.relay_identity import load_or_create
from printerpilot_hub.relay_peers import PairingStore, PeerStore
from printerpilot_hub.tunnel import Tunnel

from relay_helpers import FakeRelay, PhoneClient, close_hub, make_hub
from platform_marks import WINDOWS


class Rig:
    pass


@pytest.fixture
async def rig():
    r = Rig()
    r.http = await make_hub()
    r.relay = await FakeRelay().start()
    r.ident = load_or_create()
    r.peers, r.pairing = PeerStore(), PairingStore()
    r.delays: list[float] = []

    async def sleep(d):
        r.delays.append(d)
        await asyncio.sleep(0.02)
    r.delivered: list = []
    r.client = RelayClient(r.relay.url, r.ident, r.peers, r.pairing, Tunnel(r.http.app),
                           r.http.ctx.manager.printers, sleep=sleep,
                           on_delivered=r.delivered.append, tokens=r.http.ctx.tokens)
    r.client.ev_poll_s = 0.02
    r.task = asyncio.create_task(r.client.run())
    r.payload = lambda: {"hub": r.ident.routing_pubkey_b64, "box": r.ident.box_pubkey_b64,
                         "secret": r.pairing.create()}
    r.phones = []

    async def new_phone(paired=True):
        p = PhoneClient(r.relay.url, r.payload())
        await p.connect()
        r.phones.append(p)
        if paired:
            assert (await p.pair()) == {"k": "pair-ok"}
        return p
    r.new_phone = new_phone
    await wait_for(lambda: r.client.connected)
    yield r
    r.task.cancel()
    await asyncio.gather(r.task, return_exceptions=True)
    for p in r.phones:
        await p.close()
    await r.relay.stop()
    await close_hub(r.http)


async def wait_for(cond, timeout=5.0):
    end = asyncio.get_running_loop().time() + timeout
    while not cond():
        assert asyncio.get_running_loop().time() < end, "timed out"
        await asyncio.sleep(0.01)


async def test_handshake_signed_and_acked(rig):
    assert rig.ident.routing_pubkey_b64 in rig.relay.online     # the relay verified our signature


async def test_phone_gets_the_same_json_as_http(rig):
    phone = await rig.new_phone()
    res = await phone.request("GET", "/v1/printers")
    r = await rig.http.get("/v1/printers", headers=rig.http.h)
    assert res["k"] == "res" and res["status"] == r.status == 200 and res["body"] == await r.json()
    assert res["body"][0]["id"] == "sv08-max"


async def test_the_relay_sees_no_payload(rig):
    phone = await rig.new_phone()
    await phone.request("GET", "/v1/printers/sv08-max")
    wire = "".join(rig.relay.seen)
    assert "envelope" in wire
    for marker in ("sv08-max", "/v1/printers", '"k"', "secret"):
        assert marker not in wire


async def test_response_and_acks_carry_mids_for_the_relays_two_hop_contract(rig):
    phone = await rig.new_phone()
    await phone.request("GET", "/v1/printers", rid="REQ1")
    await wait_for(lambda: any(c.get("type") == "relay-ack" for c in phone.controls))
    ack = next(c for c in phone.controls if c["type"] == "relay-ack")
    assert ack["hop"] == "peer" and ack["mid"] == "REQ1"        # we durably took the request: peer ack
    env = next(json.loads(f) for f in rig.relay.seen if json.loads(f).get("to") == phone.routing
               and json.loads(f)["type"] == "envelope" and json.loads(f).get("mid", "").startswith("REQ1."))
    assert len(env["mid"]) <= 64                                # the response is parkable by the relay if the phone is away


async def test_unpaired_phone_gets_nothing_and_cannot_act(rig):
    stranger = await rig.new_phone(paired=False)
    await stranger.send_frame({"k": "req", "id": "S1", "method": "POST",
                               "path": "/v1/printers/sv08-max/commands",
                               "body": {"action": "pause", "args": {}, "expect_state": "printing"}})
    await asyncio.sleep(0.3)
    assert stranger.frames.empty() and rig.http.drv.sent == []


async def test_bad_secret_replayed_secret_and_mismatched_key_do_not_pair(rig, caplog):
    caplog.set_level(logging.WARNING)
    p = PhoneClient(rig.relay.url, {"hub": rig.ident.routing_pubkey_b64, "box": rig.ident.box_pubkey_b64,
                                    "secret": "nope"})
    await p.connect()
    rig.phones.append(p)
    assert (await p.pair())["k"] == "pair-refused"
    good = rig.pairing.create()
    other = PhoneClient(rig.relay.url).routing
    await p.pair(secret=good, routing=other, wait=False)                    # sealed key claim != the relay's `from`
    await asyncio.sleep(0.2)
    assert rig.peers.all() == [] and "does not match" in caplog.text
    assert (await p.pair(secret=good))["k"] == "pair-ok"        # the secret was not burned by the forgery
    assert (await p.pair(secret=good))["k"] == "pair-ok"        # a retry from the same phone: idempotent
    stranger = await rig.new_phone(paired=False)
    assert (await stranger.pair(secret=good))["k"] == "pair-refused"   # the secret itself is single use


async def test_unpair_revokes_immediately(rig):
    phone = await rig.new_phone()
    assert (await phone.request("GET", "/v1/printers"))["status"] == 200
    PeerStore().remove(phone.routing)
    await phone.send_frame({"k": "req", "id": "R9", "method": "GET", "path": "/v1/printers"})
    await asyncio.sleep(0.3)
    assert phone.frames.empty()


async def test_duplicate_request_id_over_the_wire_runs_once(rig):
    phone = await rig.new_phone()
    body = {"action": "pause", "args": {}, "expect_state": "printing"}
    a = await phone.request("POST", "/v1/printers/sv08-max/commands", body=body, rid="DUP1")
    b = await phone.request("POST", "/v1/printers/sv08-max/commands", body=body, rid="DUP1")
    assert a == b and a["status"] == 200 and rig.http.drv.sent == [("pause", {})]


async def test_sub_pushes_current_state_then_changes_then_stops(rig):
    phone = await rig.new_phone()
    await phone.send_frame({"k": "sub", "topic": "printers", "on": True})
    first = await phone.next_frame("ev")
    r = await rig.http.get("/v1/printers", headers=rig.http.h)
    assert first["topic"] == "printers" and first["body"] == await r.json()       # same model as the poll route
    rig.http.drv.state = "paused"
    ev = await phone.next_frame("ev")
    r = await rig.http.get("/v1/printers", headers=rig.http.h)
    assert ev["body"][0]["state"] == "paused" and ev["body"] == await r.json()
    await phone.send_frame({"k": "sub", "topic": "printers", "on": False})
    await asyncio.sleep(0.1)
    while not phone.frames.empty():
        phone.frames.get_nowait()
    rig.http.drv.state = "idle"
    await asyncio.sleep(0.3)
    assert phone.frames.empty()


async def test_a_snapshot_is_reported_delivered_only_when_it_actually_reached_a_phone(rig):
    """THE RELAY IS A SECOND ALERT-DELIVERY CHANNEL, and auto-retiring depends on knowing about it.

    A subscribed phone is pushed the whole printer list here and never calls `GET /v1/printers`, so
    `HubState.mark_snapshot_surfaced` (wired to this callback in `hub._start_relay`) is the only
    evidence an alert was shown to a phone outside the house. Without it, nothing would ever retire for
    a remote user and the stale-alert bug would survive on the route the user actually uses.

    AND IT MUST NOT FIRE FOR A SNAPSHOT THAT WENT NOWHERE. `_ev_loop` takes a snapshot on every poll
    just to diff it against the last one; counting those as delivery would mark every alert as seen
    the moment it was raised, which is exactly the message loss the dwell exists to prevent.
    """
    await asyncio.sleep(0.2)                                    # ~10 ev-loop polls, no subscribers
    assert rig.delivered == [], "a snapshot taken only to diff must not count as delivered"
    phone = await rig.new_phone()
    await phone.send_frame({"k": "sub", "topic": "printers", "on": True})
    await phone.next_frame("ev")
    await wait_for(lambda: len(rig.delivered) == 1)
    assert [p["id"] for p in rig.delivered[0]] == [p["id"] for p in await (
        await rig.http.get("/v1/printers", headers=rig.http.h)).json()]


async def test_unchanged_state_is_not_repushed(rig):
    phone = await rig.new_phone()
    await phone.send_frame({"k": "sub", "topic": "printers", "on": True})
    await phone.next_frame("ev")
    await asyncio.sleep(0.3)                                    # ~15 polls with nothing changing
    assert phone.frames.empty()


async def test_unpaired_subscriber_is_dropped(rig):
    phone = await rig.new_phone()
    await phone.send_frame({"k": "sub", "topic": "printers", "on": True})
    await phone.next_frame("ev")
    PeerStore().remove(phone.routing)
    rig.http.drv.state = "idle"
    await asyncio.sleep(0.3)
    assert phone.frames.empty() and phone.routing not in rig.client._subs["printers"]


async def test_reconnects_after_the_relay_drops_us_and_resubscribes_state(rig):
    phone = await rig.new_phone()
    await phone.send_frame({"k": "sub", "topic": "printers", "on": True})
    await phone.next_frame("ev")
    hellos = rig.relay.hellos
    await rig.relay.online[rig.ident.routing_pubkey_b64].close()
    await wait_for(lambda: rig.relay.hellos > hellos and rig.client.connected)
    await phone.next_frame("ev")                                # fresh snapshot after the reconnect
    assert (await phone.request("GET", "/v1/printers"))["status"] == 200


async def test_phone_and_hub_are_not_confused_by_garbage_frames(rig, caplog):
    caplog.set_level(logging.WARNING)
    phone = await rig.new_phone()
    await phone._ws.send_str(json.dumps({"type": "envelope", "to": rig.ident.routing_pubkey_b64,
                                         "nonce_b64": "AAAA", "ciphertext_b64": "AAAA"}))
    await phone.send_frame({"k": "mystery"})
    await asyncio.sleep(0.2)
    assert "unknown kind" in caplog.text and "neither a valid message nor a valid pairing" in caplog.text
    assert (await phone.request("GET", "/v1/printers"))["status"] == 200   # and it is still serving


# ---- the relay being unavailable ----------------------------------------------------------------
async def test_relay_down_backs_off_and_recovers_without_touching_http(isolated_dirs, caplog):
    caplog.set_level(logging.WARNING)
    http = await make_hub()
    delays = []

    async def sleep(d):
        delays.append(d)
        await asyncio.sleep(0.01)
    relay = FakeRelay()
    await relay.start()
    port = int(relay.url.rsplit(":", 1)[1])
    await relay.stop()                                          # the port now refuses connections
    c = RelayClient(relay.url, load_or_create(), PeerStore(), PairingStore(), Tunnel(http.app),
                    http.ctx.manager.printers, sleep=sleep)
    t = asyncio.create_task(c.run())
    # Windows takes about a second to REFUSE a connection (three SYN tries), so eight attempts need ~9 s there, not 0.1 s.
    await wait_for(lambda: len(delays) >= 8, timeout=60.0 if WINDOWS else 5.0)
    assert (await http.get("/v1/printers", headers=http.h)).status == 200      # HTTP never noticed
    assert not t.done() and not c.connected and "relay unavailable" in caplog.text and c.last_error
    assert delays[0] < 1.3 and max(delays) <= BACKOFF_MAX_S * 1.2 and delays[5] > delays[1] * 4   # grows
    relay2 = await FakeRelay().start(port)
    await wait_for(lambda: c.connected)
    assert c.last_error is None
    t.cancel()
    await asyncio.gather(t, return_exceptions=True)
    await relay2.stop()
    await close_hub(http)


async def test_a_refused_hello_is_logged_with_the_relays_reason_and_retried(isolated_dirs, caplog):
    caplog.set_level(logging.WARNING)
    http = await make_hub()
    relay = await FakeRelay().start()
    relay.reject_hello = "subscription required"
    c = RelayClient(relay.url, load_or_create(), PeerStore(), PairingStore(), Tunnel(http.app),
                    http.ctx.manager.printers, sleep=lambda d: asyncio.sleep(0.01))
    t = asyncio.create_task(c.run())
    await wait_for(lambda: relay.hellos >= 3)
    assert "subscription required" in caplog.text and not c.connected
    t.cancel()
    await asyncio.gather(t, return_exceptions=True)
    await relay.stop()
    await close_hub(http)


# ---- wiring ---------------------------------------------------------------------------------------
async def test_start_relay_is_off_without_a_url_and_never_raises_on_a_bad_config(
        isolated_dirs, monkeypatch, caplog, fake_keychain):
    http = await make_hub()
    monkeypatch.delenv(hub_mod.RELAY_URL_ENV, raising=False)
    assert hub_mod.start_relay(http.ctx, http.app) is None
    monkeypatch.setenv(hub_mod.RELAY_URL_ENV, "ftp://nonsense")
    caplog.set_level(logging.ERROR)
    assert hub_mod.start_relay(http.ctx, http.app) is None and "RELAY DISABLED" in caplog.text
    monkeypatch.setenv(hub_mod.RELAY_URL_ENV, "http://127.0.0.1:1")
    # A damaged identity: loud, relay off, hub up. The identity now lives in the Keychain, and the call
    # above already put one there (`load_or_create()` runs as an argument to RelayClient, before the url is
    # rejected), so the Keychain is emptied first -- a damaged FILE only decides anything on a hub that has
    # not migrated yet. With a good identity in the Keychain a stray broken file is correctly ignored,
    # which `test_relay_identity_keychain.py` pins separately.
    fake_keychain.data.clear()
    paths.relay_identity_path().write_text("{broken")
    caplog.clear()
    assert hub_mod.start_relay(http.ctx, http.app) is None
    assert "RELAY DISABLED" in caplog.text and paths.relay_identity_path().read_text() == "{broken"
    assert (await http.get("/v1/printers", headers=http.h)).status == 200
    await close_hub(http)


async def test_start_relay_connects_when_configured(isolated_dirs, monkeypatch):
    http = await make_hub()
    relay = await FakeRelay().start()
    monkeypatch.setenv(hub_mod.RELAY_URL_ENV, relay.url)
    task = hub_mod.start_relay(http.ctx, http.app)
    await wait_for(lambda: relay.online)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    await relay.stop()
    await close_hub(http)


# ---- the relay's 1 MiB frame limit -----------------------------------------------------------------
#
# The relay applies `WS_MAX_MESSAGE_BYTES` (the relay's ws/conn.rs) as both `max_message_size` and
# `max_frame_size`, and a larger frame does not come back as an error: IT CLOSES THE SOCKET. This side
# had no limit and does not chunk, so a big answer took the connection down, the hub reconnected, the
# phone asked again, and it happened again. The phone cannot get out of that and no wording helps.


def _oversized_body() -> str:
    """Comfortably past the cap once sealed and base64'd, without being so big the test is slow."""
    return "A" * (2 * 1024 * 1024)


async def test_an_answer_too_big_for_the_relay_comes_back_as_413_not_a_dropped_socket(rig):
    """Mutation: remove the size check in `_send_sealed`, or send the original frame anyway."""
    phone = await rig.new_phone()
    peer = rig.peers.get(phone.routing)
    huge = {"k": "res", "id": "BIG1", "status": 200, "body": {"data_b64": _oversized_body()}}

    assert await rig.client._send_sealed(peer, huge, "BIG1.a")

    res = await phone.next_frame("res")
    assert res["id"] == "BIG1", "the 413 must answer the SAME request, or the phone waits for ever"
    assert res["status"] == 413
    assert "too large" in res["body"]["reason"]
    assert res["body"]["fix"]                                   # it says what to do instead
    assert _oversized_body() not in json.dumps(res), "the oversized body must not be sent at all"
    # And the connection is still usable, which is the whole difference from the old behaviour.
    assert (await phone.request("GET", "/v1/printers"))["status"] == 200


async def test_an_oversized_frame_with_nothing_to_answer_under_is_dropped_not_sent(rig, caplog):
    """An event or a pairing reply has no `id`, so there is nothing to substitute a 413 for. Sending it
    would close the socket and take every other request with it, so it is dropped and said loudly.

    Mutation: fall through and send it; or return True, which would report a send that never happened.
    """
    phone = await rig.new_phone()
    peer = rig.peers.get(phone.routing)
    huge_ev = {"k": "ev", "topic": "printers", "body": {"x": _oversized_body()}}

    with caplog.at_level(logging.ERROR, logger="printerpilot.relay"):
        assert await rig.client._send_sealed(peer, huge_ev, None) is False
    assert "nothing to answer" in caplog.text
    assert (await phone.request("GET", "/v1/printers"))["status"] == 200


async def test_an_answer_just_under_the_limit_is_sent_untouched(rig):
    """The cap must not quietly become a smaller cap. A body sized to land just inside goes through as
    itself, not as a 413 -- otherwise the fix would be a regression dressed as a guard.

    Mutation: substitute a 413 unconditionally, or skip `_send` for an in-limit `res`.

    NOT "drop the margin": 0.6 of the cap is far inside it either way, so that mutation survives this
    test. `test_the_limit_is_measured_on_the_SEALED_envelope_not_the_frame` is the one near the edge.
    """
    from printerpilot_hub.relay_client import MAX_FRAME_BYTES
    phone = await rig.new_phone()
    peer = rig.peers.get(phone.routing)
    # Two thirds of the limit of plaintext, which is comfortably inside once base64 inflates it by ~4/3.
    body = "B" * int(MAX_FRAME_BYTES * 0.6)
    assert await rig.client._send_sealed(peer, {"k": "res", "id": "FIT1", "status": 200,
                                                "body": {"data_b64": body}}, "FIT1.a")
    res = await phone.next_frame("res")
    assert res["id"] == "FIT1" and res["status"] == 200
    assert res["body"]["data_b64"] == body, "an answer inside the limit must arrive whole"


async def test_the_limit_is_measured_on_the_SEALED_envelope_not_the_frame(rig):
    """The boundary that matters, and the one a first pass gets wrong.

    Sealing turns the frame into a nonce plus ciphertext and then base64s both, which inflates it by about
    a third. So a frame measured at 850 KiB is UNDER a 1 MiB limit while the envelope carrying it is OVER,
    and a check on the frame would hand the relay something it refuses -- closing the socket, which is the
    exact failure the check exists to prevent.

    This body is sized to land in that gap deliberately. Both earlier tests pass either way (one is far
    over, one far under), so without this one a frame-based check survives, and the comment claiming
    otherwise was a false proof. Found by running the mutation rather than by reasoning about it.

    Mutation: measure `frame` instead of `env` in `_send_sealed`.
    """
    from printerpilot_hub.relay_client import MAX_FRAME_BYTES, RELAY_MAX_FRAME_BYTES
    phone = await rig.new_phone()
    peer = rig.peers.get(phone.routing)
    body = "C" * int(RELAY_MAX_FRAME_BYTES * 0.85)
    frame = {"k": "res", "id": "EDGE1", "status": 200, "body": {"data_b64": body}}

    frame_bytes = len(json.dumps(frame, separators=(",", ":")).encode())
    assert frame_bytes < MAX_FRAME_BYTES, "the setup is wrong: the FRAME must look acceptable"

    assert await rig.client._send_sealed(peer, frame, "EDGE1.a")
    res = await phone.next_frame("res")
    assert res["status"] == 413, (
        f"the frame was {frame_bytes} bytes and looked fine, but sealed it exceeds the relay's "
        f"{RELAY_MAX_FRAME_BYTES}; measuring the frame would have closed the socket")
    assert res["id"] == "EDGE1"


def test_a_moving_heard_at_alone_is_not_a_change():
    """`heard_at` ticks every second for a live printer, so comparing it pushed the printers to every phone every second and
    made `test_unchanged_state_is_not_repushed` fail whenever its window crossed a second (about 1 run in 3, on main too).
    MUTANT: return `body` unchanged from `_without_heard_at`."""
    from printerpilot_hub.relay_client import _without_heard_at
    a = [{"id": "x", "heard_at": "2024-12-16T09:36:00Z", "state": "idle"}]
    b = [{"id": "x", "heard_at": "2024-12-16T09:36:01Z", "state": "idle"}]
    c = [{"id": "x", "heard_at": "2024-12-16T09:36:01Z", "state": "printing"}]
    assert _without_heard_at(a) == _without_heard_at(b) != _without_heard_at(c)


def test_the_heartbeat_is_well_under_the_not_connecting_line():
    """A live printer's age on the phones peaks at its own quiet spell plus the heartbeat; over `stale_s` it is named.
    MUTANT: set HEARTBEAT_S to 15."""
    from printerpilot_hub.overview import THRESHOLDS
    from printerpilot_hub.relay_client import HEARTBEAT_S
    assert 0 < HEARTBEAT_S <= THRESHOLDS["stale_s"] / 4
