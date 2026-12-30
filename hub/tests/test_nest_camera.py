"""Google Nest cameras as extra printer cameras (nest_camera.py). Nothing here calls Google, a Keychain or a real camera.

* Google is `httpx.MockTransport` (OAuth + executeCommand). Its secret is a made-up value that must never surface.
* The camera end of WebRTC is, in the loopback test, a REAL aiortc peer in this process answering Google's role, so the hub's own
  offer, the SDP sanitising, ICE, DTLS, the H.264/VP8 decode and the JPEG encode are what is under test. Everything else uses a
  fake peer so timing (extend, stop, back-off) is exact.

Each test names the mutation that must turn it red."""
import asyncio
import base64
import json
import logging
import time

import httpx
import pytest

from printerpilot_hub import extra_cameras as xc
from printerpilot_hub import nest_camera as nc
from printerpilot_hub.credentials import MemoryStore, StoreUnavailable
from printerpilot_hub.drivers.base import DriverError

SECRET = "refresh-SECRET-7fa91"
CSECRET = "client-SECRET-33c"
CRED = {"keychain": {"service": "printer-credentials", "account": "NEST_CAMERA_TOKEN_B64"}}
DEV = "EXAMPLE-NEST-DEVICE-1-0-xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"
PROJECT = "11111111-2222-3333-4444-555555555555"
JPEG = b"\xff\xd8fake\xff\xd9"


def nest_cfg(**over):
    c = {"name": "Nest (top)", "kind": "nest", "device": DEV, "credential": dict(CRED)}
    c.update(over)
    return c


def secrets(raw=None):
    s = MemoryStore()
    s.raw = {"NEST_CAMERA_TOKEN_B64": raw if raw is not None else base64.b64encode(json.dumps(
        {"refresh_token": SECRET, "client_id": "cid", "client_secret": CSECRET, "project_id": PROJECT}).encode()).decode()}
    return lambda service: s


# ------------------------------------------------------------------------------------------------ 1. config
def test_a_nest_config_parses_with_the_bare_id_or_the_full_name():
    """MUTATION: make parse_extra_cameras refuse kind nest -- red."""
    [c] = xc.parse_extra_cameras([nest_cfg()])
    assert c.kind == "nest" and c.device == DEV and c.keychain_account == "NEST_CAMERA_TOKEN_B64" and c.rotate == 0
    [c2] = xc.parse_extra_cameras([nest_cfg(device=f"enterprises/{PROJECT}/devices/{DEV}", rotate=90)])
    assert c2.device == DEV and c2.rotate == 90


@pytest.mark.parametrize("over,word", [
    ({"device": "short"}, "needs a \"device\""), ({"device": 5}, "needs a \"device\""), ({"device": "a b c d e f g h i"}, "needs a \"device\""),
    ({"credential": {"keychain": {"service": "s"}}}, "Keychain reference"), ({"credential": "tok"}, "Keychain reference"),
    ({"rotate": 45}, "rotate"), ({"rotate": True}, "rotate"),
    ({"host": "10.0.0.1"}, "do not apply"), ({"path": "/x"}, "do not apply"),
])
def test_bad_nest_configs_are_refused_in_words(over, word):
    with pytest.raises(xc.ExtraCameraConfigError) as e:
        xc.parse_extra_cameras([nest_cfg(**over)])
    assert word in e.value.reason


@pytest.mark.parametrize("field", ["token", "refresh_token_b64", "password", "secret", "url"])
def test_a_token_in_the_file_is_refused_and_never_echoed(field):
    """The existing secret-field refusal covers nest too. MUTATION: dispatch to _parse_nest before the secret check -- red."""
    with pytest.raises(xc.ExtraCameraConfigError) as e:
        xc.parse_extra_cameras([nest_cfg(**{field: SECRET})])
    assert SECRET not in e.value.reason + e.value.fix


def test_rtsp_cameras_cannot_carry_nest_settings():
    with pytest.raises(xc.ExtraCameraConfigError):
        xc.parse_extra_cameras([{"name": "F", "kind": "rtsp", "host": "h", "path": "/p", "rotate": 90}])


def test_the_factory_builds_each_kind():
    from printerpilot_hub.extra_cameras import ExtraCamera
    n = xc.make_extra_camera("u1", xc.parse_extra_cameras([nest_cfg()])[0], secret_store=secrets(), decoder=object())
    assert isinstance(n, nc.NestCamera) and n.id == "u1-xcam-nest-top"
    r = xc.make_extra_camera("u1", xc.parse_extra_cameras(
        [{"name": "F", "kind": "rtsp", "host": "h", "path": "/p"}])[0], decoder=object())
    assert isinstance(r, ExtraCamera)


# ------------------------------------------------------------------------------------------------ 2. Google's API
class FakeGoogle:
    """OAuth + executeCommand over httpx.MockTransport. `script[command]` is a list of (status, json) replies, the last repeats."""

    def __init__(self, token_status=200):
        self.token_status, self.token_calls, self.commands, self.script = token_status, 0, [], {}
        self.seen_forms, self.seen_auth = [], []

    def handler(self, req: httpx.Request) -> httpx.Response:
        if req.url.host == "oauth2.googleapis.com":
            self.token_calls += 1
            self.seen_forms.append(req.content.decode())
            if self.token_status != 200:
                return httpx.Response(self.token_status, json={"error": "invalid_grant"})
            return httpx.Response(200, json={"access_token": f"at-{self.token_calls}", "expires_in": 3600})
        assert req.url.path.startswith(f"/v1/enterprises/{PROJECT}/devices/{DEV}:executeCommand"), req.url.path
        body = json.loads(req.content)
        cmd = body["command"].rsplit(".", 1)[-1]
        self.commands.append((cmd, body["params"]))
        self.seen_auth.append(req.headers["authorization"])
        replies = self.script.get(cmd) or [(200, {"results": {}})]
        st, js = replies.pop(0) if len(replies) > 1 else replies[0]
        return httpx.Response(st, json=js)

    def transport(self):
        return httpx.MockTransport(self.handler)

    def names(self):
        return [c for c, _ in self.commands]


def sdm_with(g, raw=None, clock=time.monotonic):
    store = secrets(raw)("printer-credentials")

    async def read():
        return await asyncio.to_thread(store.get_secret_strict, "NEST_CAMERA_TOKEN_B64")
    return nc.SdmClient(read, transport=g.transport(), clock=clock)


async def test_the_access_token_is_fetched_once_and_cached():
    """MUTATION: drop the cache check in SdmClient.token -- red (a token fetch per command)."""
    g = FakeGoogle()
    s = sdm_with(g)
    for _ in range(3):
        await s.command(DEV, "GenerateWebRtcStream", {"offerSdp": "x"})
    assert g.token_calls == 1 and set(g.seen_auth) == {"Bearer at-1"}
    assert "grant_type=refresh_token" in g.seen_forms[0]


async def test_an_expired_cached_token_is_refreshed():
    t = [0.0]
    g = FakeGoogle()
    s = sdm_with(g, clock=lambda: t[0])
    await s.command(DEV, "X", {})
    t[0] = 3600
    await s.command(DEV, "X", {})
    assert g.token_calls == 2


async def test_a_stale_cached_token_is_retried_once_after_a_401():
    g = FakeGoogle()
    g.script["GenerateWebRtcStream"] = [(401, {"error": {"status": "UNAUTHENTICATED"}}), (200, {"results": {"answerSdp": "a"}})]
    s = sdm_with(g)
    res = await s.command(DEV, "GenerateWebRtcStream", {})
    assert res == {"answerSdp": "a"} and g.token_calls == 2


@pytest.mark.parametrize("token_status", [400, 401])
async def test_a_revoked_sign_in_says_reconnect_in_plain_words(token_status):
    """MUTATION: map invalid_grant to the generic "would not sign in" message -- red."""
    s = sdm_with(FakeGoogle(token_status))
    with pytest.raises(nc.NestError) as e:
        await s.command(DEV, "X", {})
    assert e.value.reason == "Google needs you to reconnect the Nest cameras." and e.value.hard
    assert SECRET not in e.value.reason + e.value.fix and CSECRET not in e.value.reason + e.value.fix


@pytest.mark.parametrize("status,body,reason_has,hard", [
    (429, {"error": {"status": "RESOURCE_EXHAUSTED"}}, "limit on Nest camera streams", True),
    (400, {"error": {"status": "FAILED_PRECONDITION", "message": "Device is offline"}}, "camera is offline", False),
    (404, {"error": {"status": "NOT_FOUND"}}, "cannot find this Nest camera", True),
    (403, {"error": {"status": "PERMISSION_DENIED"}}, "reconnect the Nest cameras", True),
    (500, {}, "would not open the Nest camera", False),
])
async def test_google_errors_become_plain_sentences(status, body, reason_has, hard):
    g = FakeGoogle()
    g.script["GenerateWebRtcStream"] = [(status, body)]
    with pytest.raises(nc.NestError) as e:
        await sdm_with(g).command(DEV, "GenerateWebRtcStream", {})
    assert reason_has in e.value.reason and e.value.hard is hard


async def test_a_broken_or_missing_keychain_item_is_a_plain_refusal_and_google_is_never_called():
    g = FakeGoogle()
    for raw, word in (("", "reconnect"), ("not-base64-json!!", "not in the form")):
        with pytest.raises(nc.NestError) as e:
            await sdm_with(g, raw=raw).command(DEV, "X", {})
        assert word in e.value.reason
    assert g.token_calls == 0

    def locked(service):
        class S:
            def get_secret_strict(self, a):
                raise StoreUnavailable("locked")
        return S()
    cam = nc.NestCamera("u1", xc.parse_extra_cameras([nest_cfg()])[0], secret_store=locked, transport=g.transport(),
                        peer_factory=lambda: FakePeer())
    with pytest.raises(DriverError) as e:
        await cam.camera_snapshot(cam.id)
    assert "could not read the Nest sign-in from the Keychain" in e.value.reason and g.token_calls == 0


async def test_the_secret_never_reaches_a_log_an_error_or_the_wire(caplog):
    caplog.set_level(logging.DEBUG)
    g = FakeGoogle()
    s = sdm_with(g)
    await s.command(DEV, "X", {})
    assert SECRET in g.seen_forms[0]                          # it does go to Google's token endpoint, over TLS, as OAuth requires
    assert not any(SECRET in r.getMessage() or CSECRET in r.getMessage() for r in caplog.records)
    assert not any(SECRET in a for a in g.seen_auth)          # ...and never in the Authorization of a command
    g.script["X"] = [(500, {"error": {"message": SECRET}})]
    with pytest.raises(nc.NestError) as e:
        await s.command(DEV, "X", {})
    assert SECRET not in e.value.reason + e.value.fix


# ------------------------------------------------------------------------------------------------ 3. Google's SDP quirks
GOOGLE_ANSWER = "\r\n".join([
    "v=0", "o=- 1 2 IN IP4 127.0.0.1", "s=-", "t=0 0",
    "m=audio 9 UDP/TLS/RTP/SAVPF 111",
    "a=candidate: 1 udp 2113939711 192.0.2.1 19305 typ host generation 0",
    "a=candidate: 1 tcp 2113932030 192.0.2.1 19305 typ host tcptype passive generation 0",
    "a=candidate: 1 ssltcp 2113932029 192.0.2.1 443 typ host generation 0",
    "a=candidate:1234 1 udp 2113939711 2001:db8::1d 19305 typ host generation 0",
    "m=video 9 UDP/TLS/RTP/SAVPF 99 100 99 100", "m=application 9 DTLS/SCTP 5000", ""])


def test_googles_answer_is_made_parseable():
    """MUTATION: return the answer unchanged -- red (aiortc raises `Invalid candidate attribute: udp`, measured on real cameras)."""
    pytest.importorskip("aiortc")                             # needs requirements-nest.txt (optional; the default hub venv lacks it)
    out = nc.sanitise_answer(GOOGLE_ANSWER)
    cands = [l for l in out.split("\r\n") if l.startswith("a=candidate:")]
    assert len(cands) == 2 and all(" udp " in c for c in cands) and not any(" tcp " in c or "ssltcp" in c for c in cands)
    assert cands[0].startswith("a=candidate:1 1 udp") and cands[1].startswith("a=candidate:1234 1 udp")
    assert "m=video 9 UDP/TLS/RTP/SAVPF 99 100\r\n" in out and out.endswith("\r\n")
    from aiortc import sdp
    sdp.SessionDescription.parse(out)                         # aiortc itself accepts it
    with pytest.raises(ValueError):
        sdp.SessionDescription.parse(GOOGLE_ANSWER)           # ...and rejected the original


# ------------------------------------------------------------------------------------------------ 4. the shared stream
class FakePeer:
    def __init__(self, die_after=None):
        self.seq, self.dead, self.closed, self.offers, self.answers = 0, None, False, 0, []
        self.die_after = die_after

    async def create_offer(self):
        self.offers += 1
        return "OFFER"

    async def accept_answer(self, sdp):
        self.answers.append(sdp)

    async def next_jpeg(self, after, timeout):
        while self.seq <= after:
            if self.dead:
                raise nc.NestError(self.dead, "reconnects")
            await asyncio.sleep(0.005)
            self.seq += 1
            if self.die_after and self.seq > self.die_after:
                self.dead = "The Nest camera stopped sending video."
        return self.seq, JPEG

    async def close(self):
        self.closed = True
        self.dead = self.dead or "closed"


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def expires_in(s):
    from datetime import datetime, timedelta, timezone
    return (datetime.now(timezone.utc) + timedelta(seconds=s)).isoformat().replace("+00:00", "Z")


def answer(ms="ms-1", exp=300):
    return (200, {"results": {"answerSdp": "ANSWER", "mediaSessionId": ms, "expiresAt": expires_in(exp)}})


def streamer(g, peers, clock=None, **kw):
    clock = clock or Clock()
    it = iter(peers)
    s = nc.NestStreamer("Nest", DEV, sdm_with(g), peer_factory=lambda: next(it), clock=clock, tick_s=0.005, **kw)
    return s, clock


async def settle(n=6):
    for _ in range(n):
        await asyncio.sleep(0.01)


async def test_many_viewers_share_one_google_stream():
    """MUTATION: start a stream per acquire() -- red (GenerateWebRtcStream is rate-limited)."""
    g = FakeGoogle()
    g.script["GenerateWebRtcStream"] = [answer()]
    p = FakePeer()
    s, _ = streamer(g, [p])
    lives = await asyncio.gather(*(s.acquire() for _ in range(4)))
    assert g.names().count("GenerateWebRtcStream") == 1 and s.viewers == 4 and len({id(x) for x in lives}) == 1
    assert p.answers == ["ANSWER\r\n"] and g.commands[0][1] == {"offerSdp": "OFFER"}
    for _ in range(4):
        s.release()
    await s.shutdown()


async def test_the_stream_is_extended_before_it_expires_while_watched_and_stopped_when_left():
    """MUTATION: never extend -- red; never send Stop -- red."""
    g = FakeGoogle()
    g.script["GenerateWebRtcStream"] = [answer("ms-1", exp=300)]
    g.script["ExtendWebRtcStream"] = [(200, {"results": {"mediaSessionId": "ms-2", "expiresAt": expires_in(300)}})]
    p = FakePeer()
    s, clock = streamer(g, [p], idle_stop_s=60)
    await s.acquire()
    await settle()
    assert "ExtendWebRtcStream" not in g.names()                     # 300 s left: nothing to do
    clock.t += 245                                                   # inside the 60 s margin of the 300 s expiry
    await settle()
    assert g.commands[-1] == ("ExtendWebRtcStream", {"mediaSessionId": "ms-1"})
    assert s._live.media_session == "ms-2"                           # Google may hand back a new id
    s.release()
    clock.t += 30
    await settle()
    assert "StopWebRtcStream" not in g.names() and not p.closed      # 30 s with nobody: still warm for a quick return
    clock.t += 40
    await settle()
    assert g.commands[-1] == ("StopWebRtcStream", {"mediaSessionId": "ms-2"}) and p.closed and s._live is None


async def test_a_returning_viewer_inside_the_grace_keeps_the_same_stream():
    g = FakeGoogle()
    g.script["GenerateWebRtcStream"] = [answer()]
    s, clock = streamer(g, [FakePeer()], idle_stop_s=60)
    await s.acquire()
    s.release()
    clock.t += 50
    await settle()
    await s.acquire()
    clock.t += 50                                                    # 100 s since the first leave, but a viewer is back
    await settle()
    assert g.names() == ["GenerateWebRtcStream"]
    s.release()
    await s.shutdown()


async def test_a_failed_start_is_never_retried_in_a_loop_and_says_why():
    """MUTATION: remove the _blocked_until check -- red (Google asked on every viewer)."""
    g = FakeGoogle()
    g.script["GenerateWebRtcStream"] = [(429, {"error": {"status": "RESOURCE_EXHAUSTED"}})]
    s, clock = streamer(g, [FakePeer(), FakePeer(), FakePeer()])
    for _ in range(5):
        with pytest.raises(DriverError) as e:
            await s.acquire()
        assert "limit on Nest camera streams" in e.value.reason and "will not ask Google again" in e.value.fix
        assert s.viewers == 0                                        # a refused acquire is not a viewer
    assert g.names().count("GenerateWebRtcStream") == 1
    clock.t += 120                                                   # 429 is a hard error: five minutes minimum
    with pytest.raises(DriverError):
        await s.acquire()
    assert g.names().count("GenerateWebRtcStream") == 1
    clock.t += 200
    with pytest.raises(DriverError):
        await s.acquire()
    assert g.names().count("GenerateWebRtcStream") == 2


async def test_back_off_doubles_up_to_ten_minutes():
    g = FakeGoogle()
    g.script["GenerateWebRtcStream"] = [(500, {})]
    s, clock = streamer(g, [FakePeer() for _ in range(10)])
    waits = []
    for _ in range(7):
        with pytest.raises(DriverError):
            await s.acquire()
        waits.append(round(s._blocked_until - clock.t))
        clock.t = s._blocked_until + 1
    assert waits == [30, 60, 120, 240, 480, 600, 600]


async def test_a_dead_stream_restarts_for_the_next_viewer_and_tells_google_goodbye():
    g = FakeGoogle()
    g.script["GenerateWebRtcStream"] = [answer("ms-1"), answer("ms-2")]
    a, b = FakePeer(), FakePeer()
    s, clock = streamer(g, [a, b])
    await s.acquire()
    s.release()
    a.dead = "The Nest camera's video connection dropped."
    await settle()
    assert ("StopWebRtcStream", {"mediaSessionId": "ms-1"}) in g.commands
    clock.t += 10
    live = await s.acquire()
    assert live.peer is b and g.names().count("GenerateWebRtcStream") == 2
    s.release()
    await s.shutdown()


async def test_no_first_picture_stops_the_google_stream_it_started():
    g = FakeGoogle()
    g.script["GenerateWebRtcStream"] = [answer("ms-9")]

    class Mute(FakePeer):
        async def next_jpeg(self, after, timeout):
            raise nc.NestError("The Nest camera did not send a picture in time.", "Check it has power and Wi-Fi.")
    s, _ = streamer(g, [Mute()])
    with pytest.raises(DriverError) as e:
        await s.acquire()
    assert "did not send a picture" in e.value.reason
    assert ("StopWebRtcStream", {"mediaSessionId": "ms-9"}) in g.commands


async def test_a_failed_extend_closes_the_stream_and_the_next_viewer_restarts_it():
    g = FakeGoogle()
    g.script["GenerateWebRtcStream"] = [answer("ms-1", exp=70), answer("ms-2")]
    g.script["ExtendWebRtcStream"] = [(500, {})]
    a, b = FakePeer(), FakePeer()
    s, clock = streamer(g, [a, b], extend_before_s=60)
    await s.acquire()
    clock.t += 15
    await settle()
    assert a.closed and s._live is None
    clock.t += 40                                                    # past the 30 s back-off a failed extend now earns
    live = await s.acquire()
    assert live.peer is b
    s.release()
    await s.shutdown()


# ------------------------------------------------------------------------------------------------ 5. the camera object
def make_cam(g, peers=None, rotate=0, **kw):
    cfg = xc.parse_extra_cameras([nest_cfg(rotate=rotate)])[0]
    it = iter(peers or [FakePeer() for _ in range(5)])
    return nc.NestCamera("u1", cfg, secret_store=secrets(), transport=g.transport(), peer_factory=lambda: next(it), tick_s=0.005, **kw)


async def test_snapshot_and_live_share_one_stream_and_release_their_viewer():
    """MUTATION: forget release() in camera_snapshot -- red (viewers never reach 0, the stream never stops)."""
    g = FakeGoogle()
    g.script["GenerateWebRtcStream"] = [answer()]
    cam = make_cam(g)
    assert await cam.camera_snapshot(cam.id) == JPEG
    got = []
    gen = cam.camera_stream(cam.id)
    async for j in gen:
        got.append(j)
        if len(got) == 2:
            break
    await gen.aclose()
    assert got == [JPEG, JPEG] and g.names().count("GenerateWebRtcStream") == 1 and cam.streamer.viewers == 0
    await cam.close()
    assert g.names()[-1] == "StopWebRtcStream"


async def test_the_entry_is_an_extra_camera_the_apps_already_understand():
    cam = make_cam(FakeGoogle())
    e = cam.entry()
    assert e["id"] == "u1-xcam-nest-top" and e["extra"] is True and e["kind"] == "nest" and e["name"] == "Nest (top)"
    assert e["live_url"] == "/v1/cameras/u1-xcam-nest-top/live" and e["snapshot_url"].endswith("/snapshot")
    assert {"id", "name", "live_url", "snapshot_url"} <= set(e) and DEV not in json.dumps(e) and "keychain" not in json.dumps(e)


async def test_a_dying_stream_reaches_the_viewer_as_a_plain_driver_error():
    g = FakeGoogle()
    g.script["GenerateWebRtcStream"] = [answer()]
    cam = make_cam(g, peers=[FakePeer(die_after=2)])
    with pytest.raises(DriverError) as e:
        async for _ in cam.camera_stream(cam.id):
            pass
    assert "stopped sending video" in e.value.reason and cam.last_problem == e.value.reason
    assert cam.streamer.viewers == 0


async def test_an_unknown_camera_id_is_refused():
    cam = make_cam(FakeGoogle())
    from printerpilot_hub.drivers.base import Unsupported
    with pytest.raises(Unsupported):
        await cam.camera_snapshot("u1-xcam-other")


def test_without_aiortc_installed_the_hub_still_starts_and_says_so(monkeypatch):
    """MUTATION: import aiortc at the top of nest_camera.py -- red (the whole hub would fail to start)."""
    import builtins
    real = builtins.__import__

    def no_aiortc(name, *a, **k):
        if name.startswith("aiortc"):
            raise ImportError(name)
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", no_aiortc)
    with pytest.raises(nc.NestError) as e:
        nc.AiortcPeer()
    assert "pip install aiortc" in e.value.fix


# ------------------------------------------------------------------------------------------------ 6. REAL aiortc, in process
async def _camera_answer(offer_sdp, colour):
    from aiortc import RTCPeerConnection, RTCSessionDescription, VideoStreamTrack
    from av import VideoFrame
    import numpy as np

    class Colour(VideoStreamTrack):
        async def recv(self):
            pts, tb = await self.next_timestamp()
            f = VideoFrame.from_ndarray(np.full((240, 320, 3), colour, dtype=np.uint8), format="rgb24")
            f.pts, f.time_base = pts, tb
            return f
    pc = RTCPeerConnection()
    pc.addTrack(Colour())
    await pc.setRemoteDescription(RTCSessionDescription(offer_sdp, "offer"))
    await pc.setLocalDescription(await pc.createAnswer())
    return pc


async def test_a_real_webrtc_round_trip_gives_real_jpegs_with_the_right_colour_and_orientation():
    """The hub's real AiortcPeer against a real aiortc "camera": offer, answer, ICE, DTLS, decode, JPEG, rotate.
    MUTATION: drop the data channel or either recvonly transceiver from create_offer -- the answerer refuses or sends no video -- red.
    MUTATION: ignore `rotate` in _encode -- the 320x240 picture stays 320x240 -- red."""
    pytest.importorskip("aiortc")                             # needs requirements-nest.txt (optional; the default hub venv lacks it)
    from PIL import Image
    import io
    peer = nc.AiortcPeer(rotate=90)
    offer = await peer.create_offer()
    assert "m=audio" in offer and "m=video" in offer and "m=application" in offer and "recvonly" in offer
    pc = await _camera_answer(offer, (200, 30, 30))
    try:
        await peer.accept_answer(nc.sanitise_answer(pc.localDescription.sdp))
        seq, jpeg = await peer.next_jpeg(0, 20)
        img = Image.open(io.BytesIO(jpeg))
        assert img.format == "JPEG" and img.size == (240, 320)                       # 320x240 turned 90 degrees
        r, gr, b = img.convert("RGB").resize((1, 1)).getpixel((0, 0))
        assert r > 150 and gr < 90 and b < 90                                        # the camera's red came through
        seq2, _ = await peer.next_jpeg(seq, 20)
        assert seq2 > seq                                                            # and it keeps flowing
    finally:
        await peer.close()
        await pc.close()
    assert peer.dead


# ------------------------------------------------------------------------------------------------ 7. in the hub, to the app
@pytest.fixture
async def hub(isolated_dirs):
    from aiohttp.test_utils import TestClient, TestServer
    from printerpilot_hub.audit import AuditLog
    from printerpilot_hub.auth import TokenStore
    from printerpilot_hub.camera import CameraHub
    from printerpilot_hub.executor import Executor
    from printerpilot_hub.manager import Manager
    from printerpilot_hub.recorder import RecordingStore
    from printerpilot_hub.server import Context, build_app
    from fakes import FakeDriver, ManagedFake
    g = FakeGoogle()
    g.script["GenerateWebRtcStream"] = [answer()]
    store = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=store, driver_factory=lambda fam: ManagedFake,
                  extra_camera_kwargs=dict(secret_store=secrets(), transport=g.transport(), peer_factory=lambda: FakePeer(),
                                           tick_s=0.005))
    entry = {"id": "u1", "name": "U1", "colour": "#fff", "family": "moonraker", "host": "fake.local", "brand": "", "model": "",
             "shape": "corexy_enclosed", "extra_cameras": [nest_cfg()]}
    mgr.entries["u1"] = entry
    mgr.drivers["u1"] = FakeDriver("u1", "printing")
    mgr.connected.add("u1")
    mgr._load_extra_cameras(entry)
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=store, tokens=TokenStore(), started=time.time())
    client = TestClient(TestServer(build_app(ctx)))
    await client.start_server()
    client.h = {"Authorization": f"Bearer {ctx.tokens.create('test')}"}
    client.g, client.mgr = g, mgr
    yield client
    await ctx.cameras.close()
    await mgr.stop()
    await client.close()
    store.close()


async def test_the_nest_camera_is_listed_after_the_printers_own_and_serves_pictures_and_video(hub):
    """MUTATION: have Manager._load_extra_cameras build ExtraCamera for every kind -- red."""
    p = await (await hub.get("/v1/printers/u1", headers=hub.h)).json()
    assert [c["id"] for c in p["cameras"]] == ["u1-cam", "u1-xcam-nest-top"]
    assert p["cameras"][1]["kind"] == "nest" and p["cameras"][1]["extra"] is True
    assert DEV not in json.dumps(p) and "NEST_SDM" not in json.dumps(p)
    r = await hub.get("/v1/cameras/u1-xcam-nest-top/snapshot", headers=hub.h)
    assert r.status == 200 and r.content_type == "image/jpeg" and await r.read() == JPEG
    r = await hub.get("/v1/cameras/u1-xcam-nest-top/live", headers=hub.h)
    assert r.status == 200 and "multipart/x-mixed-replace" in r.headers["Content-Type"]
    assert b"image/jpeg" in await r.content.read(300)
    r.close()
    assert hub.g.names().count("GenerateWebRtcStream") == 1
    assert (await hub.get("/v1/cameras/u1-xcam-nest-top/snapshot")).status == 401


async def test_a_revoked_google_sign_in_reaches_the_app_in_plain_words(hub):
    hub.g.token_status = 400
    r = await hub.get("/v1/cameras/u1-xcam-nest-top/snapshot", headers=hub.h)
    body = await r.json()
    assert r.status == 503 and body["reason"] == "Google needs you to reconnect the Nest cameras."
    assert SECRET not in json.dumps(body) and "will not ask Google again" in body["fix"]


async def test_stopping_the_hub_tells_google_the_stream_is_done(hub):
    await hub.get("/v1/cameras/u1-xcam-nest-top/snapshot", headers=hub.h)
    await hub.mgr.stop()
    assert hub.g.names()[-1] == "StopWebRtcStream"


async def test_the_answer_is_sanitised_on_its_way_to_the_peer():
    """MUTATION: pass `answer` unsanitised to peer.accept_answer in NestStreamer._start -- red."""
    g = FakeGoogle()
    g.script["GenerateWebRtcStream"] = [(200, {"results": {"answerSdp": GOOGLE_ANSWER, "mediaSessionId": "m", "expiresAt": expires_in(300)}})]
    p = FakePeer()
    s, _ = streamer(g, [p])
    await s.acquire()
    assert p.answers == [nc.sanitise_answer(GOOGLE_ANSWER)] and "ssltcp" not in p.answers[0]
    s.release()
    await s.shutdown()


def test_the_documented_printers_json_entries_parse():
    """tests/fixtures/printers.nest.example.json is what gets merged into the live config at release: it must be accepted."""
    from pathlib import Path
    d = json.loads((Path(__file__).parent / "fixtures" / "printers.nest.example.json").read_text())
    for p in d["printers"]:
        nests = [c for c in p["extra_cameras"] if c["kind"] == "nest"]
        [cfg] = xc.parse_extra_cameras(nests)
        assert cfg.device and cfg.keychain_account == "NEST_CAMERA_TOKEN_B64"
        assert "token" not in json.dumps(nests).lower().replace("nest_camera_token_b64", "")


async def test_a_failed_extend_backs_off_like_a_failed_start():
    """MUTATION: replace self._back_off(e) in _keep with only recording the error -- red (the next viewer would hit Google at once)."""
    g = FakeGoogle()
    g.script["GenerateWebRtcStream"] = [answer("ms-1", exp=70)]
    g.script["ExtendWebRtcStream"] = [(429, {"error": {"status": "RESOURCE_EXHAUSTED"}})]
    s, clock = streamer(g, [FakePeer(), FakePeer()], extend_before_s=60)
    await s.acquire()
    clock.t += 15
    await settle()
    assert s._live is None and s._fails == 1 and s._blocked_until >= clock.t + nc.BACKOFF_HARD_MIN_S
    clock.t += 30
    starts = g.names().count("GenerateWebRtcStream")
    with pytest.raises(DriverError) as e:
        await s.acquire()
    assert "limit on Nest camera streams" in e.value.reason and g.names().count("GenerateWebRtcStream") == starts


async def test_an_unexpected_peer_error_becomes_plain_words_and_never_logs_the_sdp(caplog):
    """MUTATION: let the generic except in _start re-raise -- red (the SDP text, with ICE credentials, reaches camera.py's log)."""
    caplog.set_level(logging.DEBUG)
    g = FakeGoogle()
    g.script["GenerateWebRtcStream"] = [answer("ms-5")]

    class Boom(FakePeer):
        async def accept_answer(self, sdp):
            raise ValueError("bad sdp a=ice-pwd:SUPERSECRETICEPWD")
    p = Boom()
    s, _ = streamer(g, [p])
    with pytest.raises(DriverError) as e:
        await s.acquire()
    assert "could not be set up" in e.value.reason and "SUPERSECRETICEPWD" not in e.value.reason + e.value.fix
    assert not any("SUPERSECRETICEPWD" in r.getMessage() for r in caplog.records)
    assert p.closed and ("StopWebRtcStream", {"mediaSessionId": "ms-5"}) in g.commands
