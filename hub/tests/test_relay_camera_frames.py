"""Camera frames over the relay: the `camera:<id>` topic.

Two of these exist because reading the code was not accepted as evidence for them (and should not have
been). `test_the_frame_sent_is_always_the_newest...` drives a camera that keeps producing while the link
is slow and asserts what actually crossed the wire, rather than inferring freshness from a queue size.
`test_a_congested_link_steps_the_rate_down` drives a genuinely slow send and asserts the interval MOVES,
rather than that a step-down branch exists.
"""
import asyncio
import base64
import json

import pytest

from printerpilot_hub import relay_client as rc
from printerpilot_hub.drivers.base import DriverError
from printerpilot_hub.relay_client import RelayClient
from printerpilot_hub.relay_identity import load_or_create
from printerpilot_hub.relay_peers import PairingStore, PeerStore
from printerpilot_hub.tunnel import Tunnel

from relay_helpers import FakeRelay, PhoneClient, close_hub, make_hub

CAM = "sv08-max-cam"
TOPIC = f"camera:{CAM}"


class FakeCameras:
    """Stands in for CameraHub. `latest` is what the next `snapshot()` returns, so a test can move the
    camera on between sends exactly as a real one does."""

    def __init__(self):
        self.latest = b"\xff\xd8frame-0"
        self.acquired: list[str] = []
        self.released: list[str] = []
        self.fail: Exception | None = None
        self.reads = 0
        self.on_read = None

    def acquire(self, cid):
        self.acquired.append(cid)

    def release(self, cid):
        self.released.append(cid)

    async def snapshot(self, cid):
        self.reads += 1
        if self.on_read is not None:
            self.on_read(self)
        if self.fail is not None:
            raise self.fail
        return self.latest


@pytest.fixture
async def rig(monkeypatch):
    # Real intervals are 0.5 s to 5 s. Scaled down so the behaviour is driven, not waited for; every
    # constant is read from the module at each tick, so patching them is enough.
    monkeypatch.setattr(rc, "CAMERA_INTERVAL_FAST_S", 0.01)
    monkeypatch.setattr(rc, "CAMERA_INTERVAL_SLOW_S", 0.16)
    monkeypatch.setattr(rc, "CAMERA_SEND_SLOW_S", 0.05)
    monkeypatch.setattr(rc, "CAMERA_STEP_UP_AFTER", 3)

    class R:
        pass
    r = R()
    r.http = await make_hub()
    r.relay = await FakeRelay().start()
    r.ident = load_or_create()
    r.cams = FakeCameras()
    r.client = RelayClient(r.relay.url, r.ident, PeerStore(), PairingStore(), Tunnel(r.http.app),
                           r.http.ctx.manager.printers, cameras=r.cams)
    r.client.ev_poll_s = 0.02
    r.task = asyncio.create_task(r.client.run())
    r.phones = []

    async def new_phone():
        p = PhoneClient(r.relay.url, {"hub": r.ident.routing_pubkey_b64, "box": r.ident.box_pubkey_b64,
                                      "secret": r.client._pairing.create()})
        await p.connect()
        r.phones.append(p)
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


async def subscribe(phone, topic=TOPIC):
    await phone.send_frame({"k": "sub", "topic": topic, "on": True})


def jpeg(ev):
    return base64.b64decode(ev["body"]["jpeg_b64"])


async def test_a_camera_topic_pushes_frames_and_holds_the_upstream(rig):
    phone = await rig.new_phone()
    await subscribe(phone)
    ev = await phone.next_frame("ev")
    assert ev["topic"] == TOPIC and jpeg(ev) == b"\xff\xd8frame-0"
    assert rig.cams.acquired == [CAM], "one holder keeps ONE upstream open for however many watchers"
    # A second frame arrives without the phone asking: this is a push, not polling. Read until the new
    # picture shows up rather than assuming the very next frame carries it -- one already in flight when
    # `latest` moved is not a failure, and asserting on it would be a race.
    rig.cams.latest = b"\xff\xd8frame-1"
    for _ in range(10):
        if jpeg(await phone.next_frame("ev")) == b"\xff\xd8frame-1":
            break
    else:
        raise AssertionError("the camera moved on but the new picture was never pushed")


async def test_unsubscribing_releases_the_camera(rig):
    phone = await rig.new_phone()
    await subscribe(phone)
    await phone.next_frame("ev")
    await phone.send_frame({"k": "sub", "topic": TOPIC, "on": False})
    await wait_for(lambda: rig.cams.released == [CAM])
    # The printer's camera service is not left running for a screen nobody is looking at.
    assert rig.cams.acquired == [CAM] and rig.cams.released == [CAM]


async def test_the_frame_sent_is_always_the_newest_never_a_queued_stale_one(rig):
    """THE ONE THAT MATTERS ON A SLOW LINK. The camera keeps producing while sends are slow. Every frame
    that arrives must be the newest the camera had when that send began -- never an older one working
    through a backlog. Asserted on what crossed the wire, not on a queue's maxsize."""
    phone = await rig.new_phone()
    # The camera runs on ITS OWN clock, as a real one does -- it does not wait to be read. This is the whole
    # point of the test: an earlier version advanced the frame number inside `snapshot()`, so every read
    # returned a fresh number by construction and the test could not have failed.
    produced = {"n": 0}

    async def camera_runs():
        while True:
            produced["n"] += 1
            rig.cams.latest = f"frame-{produced['n']}".encode()
            await asyncio.sleep(0.01)
    producer = asyncio.create_task(camera_runs())

    real_send = rig.client._send_sealed

    async def slow_send(peer, frame, mid):
        if frame.get("k") == "ev":
            await asyncio.sleep(0.06)          # the link takes its time; the camera keeps going meanwhile
        return await real_send(peer, frame, mid)
    rig.client._send_sealed = slow_send

    try:
        await subscribe(phone)
        got = [jpeg(await phone.next_frame("ev")) for _ in range(4)]
    finally:
        producer.cancel()
        await asyncio.gather(producer, return_exceptions=True)

    seen = [int(f.decode().split("-")[1]) for f in got]
    assert seen == sorted(seen), f"frames went backwards: {seen}"
    assert len(set(seen)) == len(seen), f"the same picture was sent twice: {seen}"
    # THE DECISIVE ASSERTION. While one send took 0.06 s the camera produced ~6 more pictures. If those were
    # queued, the next delivery would be the one that was next in line (n+1). Skipping proves each send takes
    # whatever is newest at that moment and abandons what it missed.
    gaps = [b - a for a, b in zip(seen, seen[1:])]
    assert all(g > 1 for g in gaps), (
        f"delivered {seen} (gaps {gaps}): a gap of 1 means the pictures produced during the slow send were "
        "queued and delivered late, which is exactly what this channel must not do")


async def test_a_congested_link_steps_the_rate_down_to_the_floor(rig):
    """The step-down must FIRE, not merely exist. Every send is made slower than CAMERA_SEND_SLOW_S and the
    interval is asserted to climb to the floor and stop there."""
    phone = await rig.new_phone()
    real_send = rig.client._send_sealed

    async def slow_send(peer, frame, mid):
        if frame.get("k") == "ev":
            await asyncio.sleep(0.07)          # reliably over the 0.05 s "link cannot keep up" mark
        return await real_send(peer, frame, mid)
    rig.client._send_sealed = slow_send

    await subscribe(phone)
    await wait_for(lambda: rig.client.cam_interval_s.get(TOPIC) == rc.CAMERA_INTERVAL_SLOW_S, timeout=8.0)
    # And it stops at the floor rather than growing without limit.
    for _ in range(3):
        await phone.next_frame("ev")
    assert rig.client.cam_interval_s[TOPIC] == rc.CAMERA_INTERVAL_SLOW_S


async def test_a_link_that_recovers_eases_back_up_to_the_cap(rig):
    """The step-UP must be pinned by a step-up actually happening. An earlier version of this test started
    from the cap and asserted it was at the cap, which passed with the step-up branch deleted -- it pinned
    nothing. So the link is congested FIRST and the recovery is what is measured."""
    phone = await rig.new_phone()
    slow = {"on": True}
    real_send = rig.client._send_sealed

    async def maybe_slow(peer, frame, mid):
        if slow["on"] and frame.get("k") == "ev":
            await asyncio.sleep(0.07)
        return await real_send(peer, frame, mid)
    rig.client._send_sealed = maybe_slow

    await subscribe(phone)
    await wait_for(lambda: rig.client.cam_interval_s.get(TOPIC) == rc.CAMERA_INTERVAL_SLOW_S, timeout=8.0)
    slow["on"] = False                          # the link recovers
    await wait_for(lambda: rig.client.cam_interval_s.get(TOPIC) == rc.CAMERA_INTERVAL_FAST_S, timeout=8.0)
    # AND NO FURTHER: the cap is the design, so a good link does not buy a faster rate.
    for _ in range(6):
        await phone.next_frame("ev")
    assert rig.client.cam_interval_s[TOPIC] == rc.CAMERA_INTERVAL_FAST_S


async def test_a_camera_that_cannot_send_says_so_in_plain_english(rig):
    phone = await rig.new_phone()
    rig.cams.fail = DriverError("The printer's camera is not responding.",
                                "The camera service may be switched off.")
    await subscribe(phone)
    ev = await phone.next_frame("ev")
    problem = ev["body"]["problem"]
    # Not silence, and not a status code: the driver's own words for a person, with something to do.
    assert problem["reason"] == "The printer's camera is not responding."
    assert problem["fix"] == "The camera service may be switched off."
    assert "jpeg_b64" not in ev["body"]


async def test_an_oversized_picture_is_refused_with_words_not_in_silence(rig):
    """A picture too big for one envelope used to be dropped by the frame-size check with only a log line,
    because that check answers 413 for `res` frames and nothing for `ev`. The customer would see a camera
    that simply never loaded."""
    phone = await rig.new_phone()
    rig.cams.latest = b"\xff\xd8" + b"x" * (rc.CAMERA_MAX_RAW_BYTES + 1)
    await subscribe(phone)
    ev = await phone.next_frame("ev")
    assert "jpeg_b64" not in ev["body"]
    assert "too large" in ev["body"]["problem"]["reason"]
    assert ev["body"]["problem"]["fix"], "a refusal must carry something to do about it"


async def test_a_dropped_socket_releases_every_camera(rig):
    phone = await rig.new_phone()
    await subscribe(phone)
    await phone.next_frame("ev")
    assert rig.cams.released == []
    await rig.relay.drop_all()
    # Nobody is watching through a dead socket, so the printer's camera must not stay held open.
    await wait_for(lambda: rig.cams.released == [CAM], timeout=8.0)


async def test_a_phone_that_vanishes_without_unsubscribing_lets_the_camera_go(rig):
    """THE ORDINARY CASE, and the one this channel got wrong first. The app being backgrounded, killed or
    losing signal never sends `sub off`. The pump used to keep the printer's camera held open and keep
    uploading about two frames a second, out of the customer's own bandwidth, to nobody at all."""
    phone = await rig.new_phone()
    await subscribe(phone)
    await phone.next_frame("ev")
    assert rig.cams.released == []
    # THE RELAY'S REAL FRAME, not one this test finds convenient. the relay's ws/routing.rs builds it
    # as `{"type": "peer-offline", "to": <pubkey of the absent peer>}` in both places it is sent. An earlier
    # version of this test invented `{"peer": ...}`, which the hub also read, so the pair agreed with each
    # other and with nothing else: against the real relay the field was always missing and the camera leaked.
    hub_sock = rig.relay.online[rig.ident.routing_pubkey_b64]
    await hub_sock.send_str(json.dumps({"type": "peer-offline", "to": phone.routing}))
    await wait_for(lambda: rig.cams.released == [CAM], timeout=8.0)
    assert rig.client.cam_interval_s.get(TOPIC) is None, "the pump's bookkeeping must go too"


async def test_the_relays_peer_offline_frame_is_read_as_the_relay_writes_it(rig):
    """Guards the field name on its own, because getting it wrong is invisible: the pump simply never stops
    and nothing reports that it did not. A frame carrying only `peer` or `from` -- the two plausible wrong
    guesses -- must NOT be enough to release the camera."""
    phone = await rig.new_phone()
    await subscribe(phone)
    await phone.next_frame("ev")
    hub_sock = rig.relay.online[rig.ident.routing_pubkey_b64]
    for wrong in ({"type": "peer-offline", "peer": phone.routing},
                  {"type": "peer-offline", "from": phone.routing},
                  {"type": "peer-offline"}):
        await hub_sock.send_str(json.dumps(wrong))
    for _ in range(3):
        await phone.next_frame("ev")           # still watching: none of those named the absent peer
    assert rig.cams.released == [], "a frame that does not say who left must not release a camera"
    await hub_sock.send_str(json.dumps({"type": "peer-offline", "to": phone.routing}))
    await wait_for(lambda: rig.cams.released == [CAM], timeout=8.0)


async def test_peer_offline_for_one_phone_leaves_another_phones_camera_alone(rig):
    """`peer-offline` was logged at debug and otherwise ignored, so nothing pinned that it does anything --
    and now that it ends a subscription, nothing pinned that it ends only the RIGHT one. Widening the handler
    to "a peer went, drop the camera" would pass every other test in this file and take the camera away from
    a second phone that is still watching."""
    a, b = await rig.new_phone(), await rig.new_phone()
    await subscribe(a)
    await subscribe(b)
    await a.next_frame("ev")
    await b.next_frame("ev")
    assert rig.cams.acquired == [CAM], "two watchers, one upstream"

    hub_sock = rig.relay.online[rig.ident.routing_pubkey_b64]
    await hub_sock.send_str(json.dumps({"type": "peer-offline", "to": a.routing}))
    # B is still there, so the camera must stay open and B must keep getting pictures.
    for _ in range(4):
        await b.next_frame("ev")
    assert rig.cams.released == [], "phone A leaving took phone B's camera with it"
    assert rig.client._subs[TOPIC] == {b.routing}, f"A should be gone and only B left: {rig.client._subs[TOPIC]}"
    # And when B goes too, the camera is let go.
    await hub_sock.send_str(json.dumps({"type": "peer-offline", "to": b.routing}))
    await wait_for(lambda: rig.cams.released == [CAM], timeout=8.0)


async def test_a_watcher_that_stops_re_subscribing_loses_the_camera(rig, monkeypatch):
    """THE NET THAT CANNOT BE DROPPED. `peer-offline` is best-effort by the relay's own account -- `try_send`
    with the result discarded, and throttled -- so it is the fast path, not a guarantee. The phone re-sends
    `sub on` every 60 s, so a subscription is a heartbeat; three missed beats and the camera is let go even
    if no `peer-offline` ever arrives."""
    monkeypatch.setattr(rc, "CAMERA_SUB_STALE_S", 0.05)
    phone = await rig.new_phone()
    await subscribe(phone)
    await phone.next_frame("ev")
    # No `sub off`, no `peer-offline`, and crucially every send still succeeds -- the phone is simply silent.
    await wait_for(lambda: rig.cams.released == [CAM], timeout=8.0)


async def test_a_watcher_that_keeps_re_subscribing_keeps_the_camera(rig, monkeypatch):
    """The other half of the heartbeat, which is what stops it being a 3-minute cut-off for everybody: a phone
    that is still there repeats `sub on`, and that must hold the camera open indefinitely."""
    monkeypatch.setattr(rc, "CAMERA_SUB_STALE_S", 0.25)
    phone = await rig.new_phone()
    await subscribe(phone)
    await phone.next_frame("ev")
    for _ in range(6):                         # beats arrive comfortably inside the window
        await asyncio.sleep(0.1)
        await subscribe(phone)
    assert rig.cams.released == [], "a phone that is still subscribing must not lose its camera"
    assert rig.cams.acquired == [CAM], "and a repeated `sub on` must not open a second upstream"


async def test_a_phone_unpaired_mid_watch_lets_the_camera_go(rig, monkeypatch):
    """The other way an audience disappears: the phone is revoked. `_push` drops it from the topic, and the
    pump must notice it is now serving nobody.

    THE GIVE-UP BACKSTOP IS DISABLED HERE ON PURPOSE. There are two independent nets -- "no subscribers left"
    and "nothing has been delivered in N tries" -- and with both armed this test passed even with the first
    one deleted, so it pinned neither. Pushing the backstop out of reach isolates the net being tested."""
    monkeypatch.setattr(rc, "CAMERA_GIVE_UP_AFTER", 10_000)
    phone = await rig.new_phone()
    await subscribe(phone)
    await phone.next_frame("ev")
    rig.client._peers.remove(phone.routing)
    await wait_for(lambda: rig.cams.released == [CAM], timeout=8.0)


async def test_a_phone_that_stops_answering_lets_the_camera_go(rig, monkeypatch):
    """The backstop, on its own. A phone still listed as a subscriber but which no send ever reaches: the
    pump must give up rather than hold the camera and keep uploading forever."""
    monkeypatch.setattr(rc, "CAMERA_GIVE_UP_AFTER", 3)
    phone = await rig.new_phone()
    await subscribe(phone)
    await phone.next_frame("ev")

    real_send = rig.client._send_sealed

    async def never_arrives(peer, frame, mid):
        if frame.get("k") == "ev":
            return False                       # the frame goes nowhere, and the phone never says `sub off`
        return await real_send(peer, frame, mid)
    rig.client._send_sealed = never_arrives
    await wait_for(lambda: rig.cams.released == [CAM], timeout=8.0)


async def test_an_unknown_topic_is_still_refused(rig):
    phone = await rig.new_phone()
    for bad in ("camera:", "camera:../etc/passwd", "camera:" + "x" * 200, "cameras:sv08", "nonsense"):
        await phone.send_frame({"k": "sub", "topic": bad, "on": True})
    await subscribe(phone)                     # a good one behind the bad ones still works
    assert jpeg(await phone.next_frame("ev")) == b"\xff\xd8frame-0"
    assert rig.cams.acquired == [CAM], f"a bad topic opened a camera: {rig.cams.acquired}"


async def test_the_relay_never_sees_a_picture(rig):
    """E2EE is unchanged by this channel: frames ride the same sealed envelope as everything else."""
    phone = await rig.new_phone()
    rig.cams.latest = b"\xff\xd8SECRETPIXELS"
    await subscribe(phone)
    assert jpeg(await phone.next_frame("ev")) == b"\xff\xd8SECRETPIXELS"
    crossed = "".join(rig.relay.seen)
    assert "SECRETPIXELS" not in crossed
    assert base64.b64encode(b"\xff\xd8SECRETPIXELS").decode() not in crossed, \
        "the picture, or its base64, reached the relay in the clear"
