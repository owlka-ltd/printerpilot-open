"""Additional per-printer cameras over RTSP (a second camera on the SV08 Max).

Nothing here touches a real camera, printer, Keychain or the real hub config. The "camera" is a small RTSP server on
127.0.0.1 that does the real Digest challenge and sends real RTP (RTCP first, then SPS/PPS, an IDR in two FU-A pieces, and
slices), so the hub's own RTSP client is what is under test. The decoder is a fake that turns each picture NAL into a
JPEG; the ffmpeg decoder is tested for the argv it would spawn and nothing else.

Each test names the mutation that must turn it red.
"""
import asyncio
import base64
import hashlib
import logging
import subprocess
import time
from unittest import mock

import pytest
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub import extra_cameras as xc
from printerpilot_hub import rtsp
from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.credentials import KeychainStore, MemoryStore, StoreUnavailable
from printerpilot_hub.drivers.base import DriverError
from printerpilot_hub.executor import Executor
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app

from fakes import FakeDriver, ManagedFake

PASSWORD = "hunter2-SECRET-xyz"
OTHER, CHANGED = "other-one-abc", "changed-on-camera"      # what a camera might accept instead
# A made-up, locally administered MAC. NEVER the real camera's: a test must not be able to find it in the real ARP table.
MAC = "02:00:5e:10:00:77"
CRED = {"keychain": {"service": "printer-credentials", "account": "side-camera-password"}}


@pytest.fixture(autouse=True)
def quick_connects(monkeypatch):
    """127.0.0.9 is not configured on a Mac's loopback, so a connect to it waits out the whole timeout."""
    monkeypatch.setattr(rtsp, "CONNECT_TIMEOUT_S", 0.3)


def cam_cfg(**over):
    c = {"name": "Front", "kind": "rtsp", "host": "127.0.0.1", "mac": MAC, "port": 554,
         "path": "/h264Preview_01_sub", "user": "admin", "credential": dict(CRED)}
    c.update(over)
    return c


# ------------------------------------------------------------------------------------------------ a fake RTSP camera
def rtp(seq, payload, marker=0):
    return bytes([0x80, 96 | (marker << 7)]) + seq.to_bytes(2, "big") + b"\x00" * 8 + payload


def interleaved(ch, data):
    return b"$" + bytes([ch]) + len(data).to_bytes(2, "big") + data


SPS = b"\x67\x64\x00\x33\xac"
PPS = b"\x68\xee\x3c\xb0"


class FakeCamera:
    def __init__(self, accepts=PASSWORD, scheme="digest", slices=True):
        self.accepts, self.scheme, self.slices = accepts, scheme, slices
        self.received = b""            # every byte the hub sent, to prove what did and did not travel
        self.connections = 0
        self.server = None
        self.writers = []

    async def start(self):
        self.server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def close(self):
        self.slices = False
        for w in self.writers:
            w.close()
        self.server.close()
        await asyncio.sleep(0.05)                       # let the per-connection tasks see their sockets close

    def _authorised(self, method, uri, header):
        if self.scheme == "basic":
            return header == "Basic " + base64.b64encode(f"admin:{self.accepts}".encode()).decode()
        import re
        p = dict((k, a) for k, a, _ in re.findall(r'(\w+)=(?:"([^"]*)"|([^\s,]+))', header))
        ha1 = hashlib.md5(f"admin:BC Streaming Media:{self.accepts}".encode()).hexdigest()
        ha2 = hashlib.md5(f"{method}:{p.get('uri')}".encode()).hexdigest()
        want = hashlib.md5(f"{ha1}:{p.get('nonce')}:{ha2}".encode()).hexdigest()
        return p.get("response") == want and p.get("uri") == uri

    async def _serve(self, r, w):
        self.connections += 1
        self.writers.append(w)
        try:
            while True:
                head = await r.readuntil(b"\r\n\r\n")
                self.received += head
                lines = head.decode().split("\r\n")
                method, uri, _ = lines[0].split(" ")
                h = {k.lower(): v for k, _, v in (l.partition(": ") for l in lines[1:] if l)}
                cseq = h["cseq"]
                if method == "OPTIONS":
                    w.write(f"RTSP/1.0 200 OK\r\nCSeq: {cseq}\r\nPublic: DESCRIBE, SETUP, PLAY\r\n\r\n".encode())
                    continue
                if method == "TEARDOWN":
                    w.write(f"RTSP/1.0 200 OK\r\nCSeq: {cseq}\r\n\r\n".encode())
                    return
                if not self._authorised(method, uri, h.get("authorization", "")):
                    chal = ('Digest realm="BC Streaming Media", nonce="8268eb5df323f1aa49c65606442bebed"'
                            if self.scheme == "digest" else 'Basic realm="cam"')
                    w.write(f"RTSP/1.0 401 Unauthorized\r\nCSeq: {cseq}\r\nWWW-Authenticate: {chal}\r\n\r\n".encode())
                    continue
                if method == "DESCRIBE":
                    sdp = ("v=0\r\nm=video 0 RTP/AVP 96\r\na=rtpmap:96 H264/90000\r\n"
                           f"a=fmtp:96 packetization-mode=1;sprop-parameter-sets={base64.b64encode(SPS).decode()},"
                           f"{base64.b64encode(PPS).decode()}\r\na=control:track1\r\n"
                           "m=audio 0 RTP/AVP 97\r\na=control:track2\r\n").encode()
                    w.write(f"RTSP/1.0 200 OK\r\nCSeq: {cseq}\r\nContent-Base: rtsp://127.0.0.1/Preview_01_sub/\r\n"
                            f"Content-Type: application/sdp\r\nContent-Length: {len(sdp)}\r\n\r\n".encode() + sdp)
                elif method == "SETUP":
                    w.write(f"RTSP/1.0 200 OK\r\nCSeq: {cseq}\r\nSession: ABCD1234;timeout=65\r\n"
                            "Transport: RTP/AVP/TCP;unicast;interleaved=0-1\r\n\r\n".encode())
                elif method == "PLAY":
                    # Like the real camera: stream bytes BEFORE the reply to PLAY.
                    w.write(interleaved(1, b"\x80\xc8\x00\x06" + b"\x00" * 24))
                    w.write(interleaved(0, rtp(900, b"\x65EARLY-IDR", 1)))
                    w.write(f"RTSP/1.0 200 OK\r\nCSeq: {cseq}\r\nSession: ABCD1234\r\n\r\n".encode())
                    asyncio.create_task(self._stream(w))
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            w.close()

    async def _stream(self, w):
        seq = 0
        try:
            # IDR split as two FU-A fragments, behind a STAP-A with SPS+PPS
            stap = bytes([0x78]) + len(SPS).to_bytes(2, "big") + SPS + len(PPS).to_bytes(2, "big") + PPS
            w.write(interleaved(0, rtp(seq := seq + 1, stap)))
            idr = b"\x65" + b"IDR-PAYLOAD"
            w.write(interleaved(0, rtp(seq := seq + 1, bytes([0x7C, 0x85]) + idr[1:6])))
            w.write(interleaved(0, rtp(seq := seq + 1, bytes([0x7C, 0x45]) + idr[6:], 1)))
            n = 0
            while self.slices:
                n += 1
                w.write(interleaved(0, rtp(seq := seq + 1, b"\x41" + f"slice{n}".encode(), 1)))
                await w.drain()
                await asyncio.sleep(0.02)
        except (ConnectionError, RuntimeError):
            pass


class FakeDecoder:
    """One 'JPEG' per picture NAL (types 1 and 5); remembers what it was fed."""

    def __init__(self):
        self.nal_types = []

    async def decode(self, nals):
        n = 0
        try:
            async for nal in nals:
                t = nal[4] & 0x1F
                self.nal_types.append(t)
                if t in (1, 5):
                    n += 1
                    yield b"\xff\xd8" + f"x{n}".encode() + b"\xff\xd9"
        finally:
            await nals.aclose()


def secrets(raw=None, **kw):
    s = MemoryStore(**kw)
    s.raw = {"side-camera-password": PASSWORD} if raw is None else raw
    return lambda service: s


def make_cam(cam_server, *, host="127.0.0.1", mac=MAC, store=None, **over):
    cfg = xc.parse_extra_cameras([cam_cfg(host=host, mac=mac, port=cam_server.port, **over)])[0]
    return xc.ExtraCamera("sv08-max", cfg, secret_store=store or secrets(), decoder=FakeDecoder(),
                          arp_table=lambda: "", warm=lambda host: asyncio.sleep(0))


# ------------------------------------------------------------------------------------------------ 1. config
def test_a_valid_reference_only_config_parses():
    """MUTATION: make parse_extra_cameras return [] -- red."""
    [c] = xc.parse_extra_cameras([cam_cfg(mac="02-00-5E-10-00-77")])
    assert (c.name, c.kind, c.host, c.port, c.path, c.user) == ("Front", "rtsp", "127.0.0.1", 554, "/h264Preview_01_sub", "admin")
    assert c.mac == MAC and (c.keychain_service, c.keychain_account) == ("printer-credentials", "side-camera-password")
    assert xc.parse_extra_cameras(None) == [] and xc.parse_extra_cameras([]) == []


@pytest.mark.parametrize("field", ["password", "Passwd", "token", "secret", "url", "rtsp_url", "key"])
def test_an_inline_secret_field_is_refused_and_the_value_is_never_echoed(field):
    """MUTATION: empty SECRETY_KEYS and ALLOWED_KEYS check -- red (the field would be accepted)."""
    with pytest.raises(xc.ExtraCameraConfigError) as e:
        xc.parse_extra_cameras([cam_cfg(**{field: PASSWORD})])
    assert PASSWORD not in str(e.value) and PASSWORD not in e.value.fix
    assert "Keychain" in e.value.fix


@pytest.mark.parametrize("cred", [PASSWORD, {"password": PASSWORD}, {"keychain": {"service": "s", "account": "a", "password": PASSWORD}},
                                  {"keychain": {"service": "s"}}, {"keychain": CRED["keychain"], "value": PASSWORD}, {"keychain": "x"}])
def test_a_credential_that_is_not_a_keychain_reference_is_refused(cred):
    """MUTATION: accept any truthy `credential` -- red."""
    with pytest.raises(xc.ExtraCameraConfigError) as e:
        xc.parse_extra_cameras([cam_cfg(credential=cred)])
    assert PASSWORD not in str(e.value)


@pytest.mark.parametrize("over", [{"host": f"admin:{PASSWORD}@10.0.0.5"}, {"path": f"/live?pw={PASSWORD}@x"},
                                  {"path": f"rtsp://admin:{PASSWORD}@h/x"}, {"user": f"admin:{PASSWORD}"},
                                  {"kind": "http"}, {"mac": "nope"}, {"port": 0}, {"port": True}, {"name": ""}, {"path": "no-slash"},
                                  {"extra_thing": 1}])
def test_other_bad_settings_are_refused_in_words(over):
    with pytest.raises(xc.ExtraCameraConfigError) as e:
        xc.parse_extra_cameras([cam_cfg(**over)])
    assert PASSWORD not in str(e.value) and e.value.reason


def test_user_and_credential_go_together_and_names_are_unique():
    with pytest.raises(xc.ExtraCameraConfigError):
        xc.parse_extra_cameras([cam_cfg(credential=None)])
    with pytest.raises(xc.ExtraCameraConfigError):
        xc.parse_extra_cameras([cam_cfg(), cam_cfg(name="front")])
    with pytest.raises(xc.ExtraCameraConfigError):
        xc.parse_extra_cameras("not a list")


# ------------------------------------------------------------------------------------------------ 2. the RTSP client
def test_depacketizer_handles_single_stap_and_fu_a():
    d = rtsp.H264Depacketizer()
    assert d.feed(rtp(1, b"\x41abc")) == [b"\x00\x00\x00\x01\x41abc"]
    stap = bytes([0x78]) + (2).to_bytes(2, "big") + b"\x67A" + (2).to_bytes(2, "big") + b"\x68B"
    assert d.feed(rtp(2, stap)) == [b"\x00\x00\x00\x01\x67A", b"\x00\x00\x00\x01\x68B"]
    assert d.feed(rtp(3, bytes([0x7C, 0x85]) + b"ab")) == []
    assert d.feed(rtp(4, bytes([0x7C, 0x05]) + b"cd")) == []
    assert d.feed(rtp(5, bytes([0x7C, 0x45]) + b"ef")) == [b"\x00\x00\x00\x01\x65abcdef"]


async def test_the_client_logs_in_with_digest_and_never_sends_the_password():
    """MUTATION: in _Auth.header, send the Basic form for Digest challenges -- red (camera refuses). The password
    must not appear in a single byte the hub sent."""
    cam = await FakeCamera().start()
    try:
        s = rtsp.RtspSession("127.0.0.1", cam.port, "/h264Preview_01_sub", "admin", PASSWORD)
        announced = await s.open()
        assert announced == [b"\x00\x00\x00\x01" + SPS, b"\x00\x00\x00\x01" + PPS]
        types = []
        async for nal in s.nal_units(announced):
            types.append(nal[4] & 0x1F)
            if types.count(1) >= 2:
                break
        await s.close()
        assert 5 in types and 7 in types and 8 in types      # the FU-A pieces were joined into one IDR
        assert PASSWORD.encode() not in cam.received
        assert b"rtsp://admin" not in cam.received          # and no URL with a login either
    finally:
        await cam.close()


async def test_video_that_arrives_before_the_play_reply_is_not_lost():
    """MUTATION: in _read_response, do not keep the `$` frames that come ahead of a reply -- red. The real camera does
    this: its first picture can be on the wire before it answers PLAY."""
    cam = await FakeCamera(slices=False).start()
    try:
        s = rtsp.RtspSession("127.0.0.1", cam.port, "/p", "admin", PASSWORD)
        announced = await s.open()
        first = None
        async for nal in s.nal_units(announced):
            if nal[4] & 0x1F == 5:
                first = nal
                break
        await s.close()
        assert first is not None and first.endswith(b"EARLY-IDR")
    finally:
        await cam.close()


async def test_a_wrong_password_is_a_plain_refusal():
    cam = await FakeCamera(accepts=OTHER).start()
    try:
        s = rtsp.RtspSession("127.0.0.1", cam.port, "/p", "admin", PASSWORD)
        with pytest.raises(rtsp.RtspError) as e:
            await s.open()
        assert "refused the user name or password" in e.value.reason and PASSWORD not in e.value.reason + e.value.fix
        assert not e.value.unreachable
    finally:
        await cam.close()


# ------------------------------------------------------------------------------------------------ 3. the camera object
async def test_frames_arrive_from_the_camera(caplog):
    cam = await FakeCamera().start()
    try:
        x = make_cam(cam)
        jpeg = await x.camera_snapshot(x.id)
        assert jpeg.startswith(b"\xff\xd8")
        gen = x.camera_stream(x.id)
        a = await asyncio.wait_for(gen.__anext__(), 5)
        b = await asyncio.wait_for(gen.__anext__(), 5)
        await gen.aclose()
        assert a != b
    finally:
        await cam.close()


async def test_the_password_never_reaches_a_log_an_error_or_the_wire(caplog):
    """MUTATION: add the password to the 'moved' log line in _open, or to the DriverError reasons -- red."""
    caplog.set_level(logging.DEBUG)
    cam = await FakeCamera(accepts=OTHER).start()
    try:
        x = make_cam(cam, host="127.0.0.9")
        x._arp = lambda: f"? (127.0.0.1) at {MAC} on lo0 ifscope [ethernet]\n"
        with pytest.raises(DriverError) as e:
            await x.camera_snapshot(x.id)                       # wrong password: refused, after finding it by MAC
        assert PASSWORD not in e.value.reason + e.value.fix
    finally:
        await cam.close()
    cam = await FakeCamera().start()
    try:
        x = make_cam(cam, host="127.0.0.9")
        x._arp = lambda: f"? (127.0.0.1) at {MAC} on lo0 ifscope [ethernet]\n"
        await x.camera_snapshot(x.id)
        assert PASSWORD.encode() not in cam.received
    finally:
        await cam.close()
    text = "\n".join(f"{r.getMessage()} {r.exc_text or ''}" for r in caplog.records)
    assert PASSWORD not in text and OTHER not in text
    assert "moved from 127.0.0.9 to 127.0.0.1" in text         # the change IS logged


async def test_an_unreadable_keychain_is_a_plain_refusal_and_the_camera_is_never_called():
    """MUTATION: in _password, treat StoreUnavailable as 'no password' and carry on -- red (it connects and fails 401)."""
    cam = await FakeCamera().start()
    try:
        x = make_cam(cam, store=secrets(fail_get=True))
        with pytest.raises(DriverError) as e:
            await x.camera_snapshot(x.id)
        assert "could not read this camera's password from the Keychain" in e.value.reason
        assert cam.connections == 0
        x = make_cam(cam, store=secrets(raw={}))                # readable, but nothing saved
        with pytest.raises(DriverError) as e:
            await x.camera_snapshot(x.id)
        assert "no password saved" in e.value.reason and cam.connections == 0
    finally:
        await cam.close()


def test_the_real_keychain_reader_says_absent_unreadable_and_never_echoes(monkeypatch):
    ks = KeychainStore("printer-credentials")

    def fake(rc, out="", err="the query printer-credentials secret"):
        return lambda *a, **k: subprocess.CompletedProcess(a[0], rc, out, err)

    monkeypatch.setattr(subprocess, "run", fake(0, f"{PASSWORD}\n"))
    assert ks.get_secret_strict("a") == PASSWORD                # raw text, not JSON
    monkeypatch.setattr(subprocess, "run", fake(44))
    assert ks.get_secret_strict("a") is None
    monkeypatch.setattr(subprocess, "run", fake(36))
    with pytest.raises(StoreUnavailable) as e:
        ks.get_secret_strict("a")
    assert "36" in str(e.value) and "secret" not in str(e.value)
    monkeypatch.setattr(subprocess, "run", fake(0, "  \n"))
    with pytest.raises(StoreUnavailable):
        ks.get_secret_strict("a")


async def test_ffmpeg_is_started_with_no_address_and_no_password_in_its_argv():
    """MUTATION: put an rtsp:// URL (with the login) into FfmpegDecoder.argv -- red."""
    cam = await FakeCamera().start()
    seen = {}

    class Stdin:
        def __init__(self, out):
            self.out, self.sent = out, b""

        def write(self, b):
            self.sent += b
            self.out.feed_data(b"\xff\xd8pic" + str(len(self.sent)).encode() + b"\xff\xd9")

        async def drain(self):
            return None

        def close(self):
            pass

    class Proc:
        def __init__(self):
            self.stdout = asyncio.StreamReader()
            self.stdin = Stdin(self.stdout)
            self.pid = 1

        async def wait(self):
            return 0

        def kill(self):
            seen["killed"] = True

    async def spawn(*argv, **kw):
        seen["argv"], seen["kw"] = list(argv), kw
        return Proc()

    try:
        cfg = xc.parse_extra_cameras([cam_cfg(port=cam.port)])[0]
        x = xc.ExtraCamera("sv08-max", cfg, secret_store=secrets(),
                           decoder=xc.FfmpegDecoder(spawn=spawn, binary=lambda: "/opt/homebrew/bin/ffmpeg"))
        assert (await x.camera_snapshot(x.id)).startswith(b"\xff\xd8")
    finally:
        await cam.close()
    joined = " ".join(seen["argv"])
    assert seen["argv"][0].endswith("ffmpeg")
    for bad in (PASSWORD, "127.0.0.1", str(cam.port), "rtsp", "admin", "@", "printer-credentials"):
        assert bad not in joined, bad
    assert seen["kw"]["stdout"] == subprocess.PIPE and seen["kw"]["stdin"] == subprocess.PIPE
    assert seen["killed"]                                       # the decoder is ended when the picture is taken


async def test_no_ffmpeg_is_a_plain_refusal_not_a_crash():
    cam = await FakeCamera().start()
    try:
        cfg = xc.parse_extra_cameras([cam_cfg(port=cam.port)])[0]
        x = xc.ExtraCamera("sv08-max", cfg, secret_store=secrets(), decoder=xc.FfmpegDecoder(binary=lambda: None))
        with pytest.raises(DriverError) as e:
            await x.camera_snapshot(x.id)
        assert "ffmpeg" in e.value.fix
    finally:
        await cam.close()


# ------------------------------------------------------------------------------------------------ 4. rediscovery
def test_arp_parsing_matches_macs_whatever_the_zero_padding():
    table = ("? (192.168.50.1) at 0:11:22:33:44:55 on en0 ifscope [ethernet]\n"
             "? (192.168.50.22) at 02:00:5e:10:00:01 on en0 ifscope [ethernet]\n"
             "? (192.168.50.77) at 02:00:5e:0:0:1 on en0 ifscope [ethernet]\n"
             "? (192.168.50.9) at (incomplete) on en0 ifscope [ethernet]\n")
    assert xc.parse_arp(table, "02:00:5E:10:00:01") == "192.168.50.22"       # a format sample: parsing only, nothing connects
    assert xc.parse_arp(table, "02:00:5e:00:00:01") == "192.168.50.77"
    assert xc.parse_arp(table, "00:11:22:33:44:55") == "192.168.50.1"
    assert xc.parse_arp(table, "aa:bb:cc:dd:ee:ff") is None


async def test_a_moved_camera_is_found_by_its_mac_and_remembered():
    """MUTATION: make _open stop after the first attempt (`range(1)`) -- red."""
    cam = await FakeCamera().start()
    swept = []
    try:
        x = make_cam(cam, host="127.0.0.9")
        tables = iter(["", f"? (127.0.0.1) at {MAC} on lo0 ifscope [ethernet]\n"])
        x._arp = lambda: next(tables)                            # first read has nothing: it sweeps, then finds it
        x._warm = lambda host: swept.append(host) or asyncio.sleep(0)
        assert (await x.camera_snapshot(x.id)).startswith(b"\xff\xd8")
        assert x.host == "127.0.0.1" and swept == ["127.0.0.9"]
        assert x.cfg.host == "127.0.0.9"                         # the config is not rewritten, only the working address
    finally:
        await cam.close()


async def test_without_a_mac_there_is_no_rediscovery_and_no_arp_read():
    cam = await FakeCamera().start()
    try:
        x = make_cam(cam, host="127.0.0.9", mac=None)
        x._arp = lambda: pytest.fail("the ARP table must not be read without a MAC")
        with pytest.raises(DriverError) as e:
            await x.camera_snapshot(x.id)
        assert "could not be reached" in e.value.reason
    finally:
        await cam.close()


async def test_a_mac_that_is_nowhere_on_the_network_is_a_plain_refusal():
    cam = await FakeCamera().start()
    try:
        x = make_cam(cam, host="127.0.0.9")
        with pytest.raises(DriverError) as e:
            await x.camera_snapshot(x.id)
        assert "could not be reached" in e.value.reason
    finally:
        await cam.close()


# ------------------------------------------------------------------------------------------------ 5. the hub's routes
@pytest.fixture
async def hub(isolated_dirs):
    cam = await FakeCamera().start()
    store = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=store, driver_factory=lambda fam: ManagedFake,
                  extra_camera_kwargs=dict(secret_store=secrets(), decoder=FakeDecoder()))
    entry = {"id": "sv08-max", "name": "SV08", "colour": "#fff", "family": "moonraker", "host": "fake.local",
             "brand": "", "model": "", "shape": "corexy_enclosed",
             "extra_cameras": [cam_cfg(port=cam.port)]}
    plain = {"id": "u1", "name": "U1", "colour": "#fff", "family": "moonraker", "host": "fake2.local",
             "brand": "", "model": "", "shape": "corexy_enclosed"}
    for e in (entry, plain):
        mgr.entries[e["id"]] = e
        mgr.drivers[e["id"]] = FakeDriver(e["id"], "printing")
        mgr.connected.add(e["id"])
        mgr._load_extra_cameras(e)
    for cams in mgr.extra_cameras.values():            # nothing in this fixture may read the real ARP table or sweep a network
        for c in cams:
            c._arp, c._warm = (lambda: ""), (lambda host: asyncio.sleep(0))
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=store, tokens=TokenStore(), started=time.time())
    token = ctx.tokens.create("test")
    client = TestClient(TestServer(build_app(ctx)))
    await client.start_server()
    client.h = {"Authorization": f"Bearer {token}"}
    client.cam, client.mgr = cam, mgr
    yield client
    await ctx.cameras.close()
    await client.close()
    store.close()
    await cam.close()


async def test_the_status_lists_the_extra_camera_after_the_printers_own(hub):
    """MUTATION: delete the `p["cameras"] = [...]` append in Manager.printer -- red.
    MUTATION: put the extras BEFORE the printer's own cameras -- red (an old client reads cameras[0])."""
    p = await (await hub.get("/v1/printers/sv08-max", headers=hub.h)).json()
    assert [c["id"] for c in p["cameras"]] == ["sv08-max-cam", "sv08-max-xcam-front"]
    own, extra = p["cameras"]
    assert "extra" not in own and extra["extra"] is True and extra["kind"] == "rtsp" and extra["name"] == "Front"
    assert extra["live_url"] == "/v1/cameras/sv08-max-xcam-front/live"
    assert extra["snapshot_url"] == "/v1/cameras/sv08-max-xcam-front/snapshot"
    assert {"id", "name", "live_url", "snapshot_url"} <= set(extra)       # the shape an old client already parses
    assert "mac" not in extra and "host" not in extra and "credential" not in str(p)


async def test_camera_zero_and_camera_one_both_give_frames(hub):
    """MUTATION: remove the extra-camera fallback in Manager.driver_for_camera -- red (404)."""
    r = await hub.get("/v1/cameras/sv08-max-cam/snapshot", headers=hub.h)
    assert r.status == 200 and r.content_type == "image/jpeg" and (await r.read()).startswith(b"\xff\xd8frame0")
    r = await hub.get("/v1/cameras/sv08-max-xcam-front/snapshot", headers=hub.h)
    assert r.status == 200 and r.content_type == "image/jpeg" and (await r.read()).startswith(b"\xff\xd8x")
    r = await hub.get("/v1/cameras/sv08-max-xcam-front/live", headers=hub.h)
    assert r.status == 200 and "multipart/x-mixed-replace" in r.headers["Content-Type"]
    chunk = await r.content.read(300)
    assert b"--ppframe" in chunk and b"image/jpeg" in chunk
    r.close()
    assert (await hub.get("/v1/cameras/sv08-max-xcam-nope/snapshot", headers=hub.h)).status == 404
    assert (await hub.get("/v1/cameras/sv08-max-xcam-front/snapshot")).status == 401   # same auth as every camera


async def test_old_clients_and_printers_without_extras_are_unchanged(hub):
    """A printer with no `extra_cameras` serves exactly what its driver reports; the extras fields exist only on extras."""
    p = await (await hub.get("/v1/printers/u1", headers=hub.h)).json()
    assert p["cameras"] == hub.mgr.drivers["u1"].cameras()
    assert all("extra" not in c for c in p["cameras"])
    allp = await (await hub.get("/v1/printers", headers=hub.h)).json()
    assert [c["id"] for c in next(x for x in allp if x["id"] == "u1")["cameras"]] == ["u1-cam"]
    r = await hub.get("/v1/cameras/u1-cam/snapshot", headers=hub.h)
    assert r.status == 200


async def test_a_refusal_reaches_the_app_in_plain_words_without_the_password(hub):
    hub.cam.accepts = CHANGED
    r = await hub.get("/v1/cameras/sv08-max-xcam-front/snapshot", headers=hub.h)
    body = await r.json()
    assert r.status == 503 and "refused the user name or password" in body["reason"]
    assert PASSWORD not in str(body) and CHANGED not in str(body)


async def test_an_unreadable_keychain_gives_the_app_a_503_in_plain_words(hub):
    hub.mgr.extra_cameras["sv08-max"][0]._secret_store = secrets(fail_get=True)
    r = await hub.get("/v1/cameras/sv08-max-xcam-front/snapshot", headers=hub.h)
    body = await r.json()
    assert r.status == 503 and "Keychain" in body["reason"] and hub.cam.connections == 0


async def test_a_bad_config_costs_only_the_extra_cameras(isolated_dirs, caplog):
    caplog.set_level(logging.DEBUG)
    mgr = Manager(MemoryStore(), driver_factory=lambda fam: ManagedFake)
    e = {"id": "sv08-max", "name": "SV08", "colour": "#fff", "family": "moonraker", "host": "h", "brand": "", "model": "",
         "shape": "corexy_enclosed", "extra_cameras": [cam_cfg(password=PASSWORD)]}
    mgr.entries["sv08-max"] = e
    mgr.drivers["sv08-max"] = FakeDriver("sv08-max", "idle")
    mgr.connected.add("sv08-max")
    mgr._load_extra_cameras(e)
    p = await mgr.printer("sv08-max")
    assert [c["id"] for c in p["cameras"]] == ["sv08-max-cam"]
    assert "password" in mgr.extra_camera_problems["sv08-max"] and PASSWORD not in mgr.extra_camera_problems["sv08-max"]
    assert PASSWORD not in caplog.text


async def test_the_recorder_never_picks_an_extra_camera(isolated_dirs):
    """MUTATION: remove the `not c.get("extra")` filter in Recorder._tick_printer -- red (it would hold the extra)."""
    from test_recorder import make_recorder
    rec, store, w = make_recorder(isolated_dirs)
    own = w.cam.cameras
    extra = {"id": "a1-xcam-front", "name": "Front", "live_url": "x", "snapshot_url": "y", "extra": True}
    w.cam.cameras = lambda: [extra, *own()]
    await rec.tick()
    for _ in range(10):
        w.t += 1
        await rec.tick()
    assert w.acquired == ["a1-cam"]
    assert store.list_recordings("a1")[0]["frames"] >= 1
