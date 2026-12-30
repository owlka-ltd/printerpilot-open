"""Carried nits on the camera work (#334 review, #328 review). Fakes only: no real camera, printer or Keychain.

Each test names the mutation that must turn it red.
"""
import asyncio
import logging
import re
from pathlib import Path

import pytest

from printerpilot_hub import extra_cameras as xc
from printerpilot_hub import rtsp
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.drivers.base import DriverError
from printerpilot_hub.manager import Manager

from fakes import FakeDriver, ManagedFake
from test_extra_cameras import cam_cfg, secrets, FakeDecoder, rtp

HUB = Path(__file__).resolve().parent.parent


def entry(extra=True):
    e = {"id": "sv08-max", "name": "SV08", "colour": "#fff", "family": "moonraker", "host": "fake.local",
         "brand": "", "model": "", "shape": "corexy_enclosed"}
    if extra:
        e["extra_cameras"] = [cam_cfg()]
    return e


def new_manager(e, connected: bool, cams=True):
    mgr = Manager(MemoryStore(), driver_factory=lambda fam: ManagedFake,
                  extra_camera_kwargs=dict(secret_store=secrets(), decoder=FakeDecoder()))
    mgr.entries[e["id"]] = e
    drv = FakeDriver(e["id"], "idle")
    if not cams:
        drv.cameras = lambda: []
    mgr.drivers[e["id"]] = drv
    if connected:
        mgr.connected.add(e["id"])
    mgr._load_extra_cameras(e)
    return mgr


# ------------------------------------------------------------------------------------------------ 1. cameras[0]
async def test_a_disconnected_printer_still_lists_its_own_camera_first(isolated_dirs):
    """The restart window. MUTATION: build `cameras` from `p.get("cameras")` only (as before) -- red (the extra is first).
    MUTATION: stop writing the cache in _remember_own_cameras -- red (a new Manager knows nothing of the camera)."""
    e = entry()
    first = new_manager(e, connected=True)
    p = await first.printer("sv08-max")
    assert [c["id"] for c in p["cameras"]] == ["sv08-max-cam", "sv08-max-xcam-front"]

    # A hub restart: a new Manager, the printer not connected yet.
    second = new_manager(e, connected=False)
    p = await second.printer("sv08-max")
    assert [c["id"] for c in p["cameras"]] == ["sv08-max-cam", "sv08-max-xcam-front"]
    own, extra = p["cameras"]
    assert own["offline"] is True and own["note"] and "extra" not in own
    assert extra["extra"] is True and "offline" not in extra

    # Its listed urls answer in plain words (503 material), not as an unknown camera.
    drv = second.driver_for_camera("sv08-max-cam")
    assert drv is not None
    with pytest.raises(DriverError) as ei:
        await drv.camera_snapshot("sv08-max-cam")
    assert ei.value.reason and ei.value.fix

    # Once connected, its own report wins and nothing is marked offline.
    second.connected.add("sv08-max")
    p = await second.printer("sv08-max")
    assert "offline" not in p["cameras"][0]


async def test_a_printer_never_seen_with_a_camera_may_list_extras_first(isolated_dirs):
    """MUTATION: invent an own-camera entry when none is known -- red."""
    mgr = new_manager(entry(), connected=False)
    p = await mgr.printer("sv08-max")
    assert [c["id"] for c in p["cameras"]] == ["sv08-max-xcam-front"]


async def test_a_connected_printer_with_no_camera_forgets_the_old_one(isolated_dirs):
    """MUTATION: never clear the cache when the connected printer reports none -- red (a ghost camera is listed)."""
    e = entry(extra=False)
    await new_manager(e, connected=True).printer("sv08-max")
    await new_manager(e, connected=True, cams=False).printer("sv08-max")
    p = await new_manager(e, connected=False).printer("sv08-max")
    assert p["cameras"] == []


async def test_an_extra_camera_never_takes_the_place_of_a_silent_own_camera(isolated_dirs):
    """A connected printer whose own camera was not found, with no clear "there is none" from the printer: an extra camera
    must not be shown as the printer's own. MUTATION: drop the `_own_camera_silent` branch in _remember_own_cameras -- red
    (the extra is first, and the remembered camera is wiped)."""
    e = entry()
    await new_manager(e, connected=True).printer("sv08-max")
    mgr = new_manager(e, connected=True, cams=False)          # the hub restarted and the camera missed its answer
    mgr.drivers["sv08-max"].cameras_settled = False
    p = await mgr.printer("sv08-max")
    assert [c["id"] for c in p["cameras"]] == ["sv08-max-cam", "sv08-max-xcam-front"]
    own = p["cameras"][0]
    assert own["offline"] is True and "not answering" in own["note"] and "extra" not in own
    assert mgr.first_own_camera("sv08-max") == "sv08-max-cam"     # the recorder keeps its camera
    drv = mgr.driver_for_camera("sv08-max-cam")
    with pytest.raises(DriverError) as ei:
        await drv.camera_snapshot("sv08-max-cam")
    assert "not answering" in ei.value.reason

    # Found again: the printer's own report wins, and nothing is marked offline.
    mgr.drivers["sv08-max"] = FakeDriver("sv08-max", "idle")
    p = await mgr.printer("sv08-max")
    assert [c["id"] for c in p["cameras"]] == ["sv08-max-cam", "sv08-max-xcam-front"]
    assert "offline" not in p["cameras"][0]


# ------------------------------------------------------------------------------------------------ 2a. ValueError
class _Reader:
    """A reader whose first byte is not `$` and whose header line never ends, as a hostile or broken camera sends."""

    def __init__(self):
        self.first = True

    async def readexactly(self, n):
        return b"X"

    async def readline(self):
        raise ValueError("Separator is not found, and chunk exceed the limit")


async def test_an_overlong_reply_line_ends_the_stream_in_plain_words_not_a_valueerror():
    """MUTATION: remove ValueError from the except in RtspSession.nal_units -- red (ValueError escapes)."""
    s = rtsp.RtspSession("127.0.0.1", 554, "/x")
    s._r, s._w = _Reader(), type("W", (), {"write": lambda *a: None, "drain": lambda *a: asyncio.sleep(0)})()
    with pytest.raises(rtsp.RtspError):
        async for _ in s.nal_units():
            pass


# ------------------------------------------------------------------------------------------------ 2b. decoder stall
class _StuckProc:
    def __init__(self):
        self.stdout = asyncio.StreamReader()            # nothing is ever fed: ffmpeg is stuck
        self.pid = 1

        class In:
            def write(self, b): pass
            async def drain(self): pass
            def close(self): pass
        self.stdin = In()

    async def wait(self):
        return 0


async def test_a_stuck_decoder_cannot_hold_a_reader_forever(monkeypatch):
    """MUTATION: remove the wait_for around proc.stdout.read in FfmpegDecoder.decode -- red (the test times out)."""
    monkeypatch.setattr(xc, "DECODER_STALL_S", 0.2)
    monkeypatch.setattr(xc.hostos, "kill_child", lambda p: None)

    async def spawn(*a, **k):
        return _StuckProc()

    async def nals():
        yield b"\x00\x00\x00\x01\x67A"
        await asyncio.sleep(30)

    dec = xc.FfmpegDecoder(spawn=spawn, binary=lambda: "/x/ffmpeg")
    with pytest.raises(DriverError):
        await asyncio.wait_for(dec.decode(nals()).__anext__(), 5)


# ------------------------------------------------------------------------------------------------ 2c. _fu cap
def test_a_fragment_that_never_ends_is_dropped_and_logged_once(monkeypatch, caplog):
    """MUTATION: remove the size check in H264Depacketizer.feed -- red (buffer grows past the cap, no log)."""
    caplog.set_level(logging.WARNING, logger="printerpilot.rtsp")
    monkeypatch.setattr(rtsp, "MAX_FU_BYTES", 100)
    d = rtsp.H264Depacketizer()
    assert d.feed(rtp(1, bytes([0x7C, 0x85]) + b"a" * 60)) == []
    assert d.feed(rtp(2, bytes([0x7C, 0x05]) + b"b" * 60)) == []
    assert d._fu is None                                              # dropped
    d.feed(rtp(3, bytes([0x7C, 0x85]) + b"a" * 60))
    d.feed(rtp(4, bytes([0x7C, 0x05]) + b"b" * 60))                   # over the cap again
    assert len([r for r in caplog.records if "fragmented NAL" in r.getMessage()]) == 1
    # A normal fragmented NAL still works afterwards.
    d.feed(rtp(5, bytes([0x7C, 0x85]) + b"ab"))
    assert d.feed(rtp(6, bytes([0x7C, 0x45]) + b"cd")) == [b"\x00\x00\x00\x01\x65abcd"]


# ------------------------------------------------------------------------------------------------ 2d / 3. text
def test_the_basic_auth_risk_is_written_down_where_the_code_is():
    """MUTATION: delete the AUTH, HONESTLY paragraph from rtsp.py -- red."""
    doc = rtsp.__doc__
    assert "AUTH, HONESTLY" in doc and "reassigned" in doc and "Basic" in doc and "MAC rediscovery" in doc and "Digest is always preferred" in doc


def test_the_readme_says_the_chat_runs_using_the_local_claude_cli():
    """MUTATION: remove the sentence from hub/README.md -- red."""
    assert "using the local Claude CLI" in (HUB / "README.md").read_text()


def test_the_contract_allows_the_offline_flag_on_a_camera_entry():
    """MUTATION: remove `offline?` from the Printer.cameras line in docs/HUB-API-CONTRACT.md -- red."""
    text = (HUB.parent / "docs" / "HUB-API-CONTRACT.md").read_text()
    assert re.search(r"cameras: \[ \{[^\n]*offline\?: true", text)


# ------------------------------------------------------------------------------------------------ review fixes
async def test_a_holder_opened_while_offline_gets_real_frames_after_the_printer_reconnects(isolated_dirs):
    """MUTATION: hoist `drv = self._resolve(cid)` back out of the loop in CameraHub._pump -- red (stays on the offline stand-in)."""
    from printerpilot_hub.camera import CameraHub
    e = entry(extra=False)
    await new_manager(e, connected=True).printer("sv08-max")            # remembers the own camera
    mgr = new_manager(e, connected=False)
    await mgr.printer("sv08-max")
    hub = CameraHub(mgr.driver_for_camera)
    hub.acquire("sv08-max-cam")                                          # like the relay client: a holder, no viewers
    try:
        await asyncio.sleep(0.1)
        assert hub._up("sv08-max-cam").latest is None
        mgr.connected.add("sv08-max")                                    # the printer comes back
        for _ in range(60):
            if hub._up("sv08-max-cam").latest is not None:
                break
            await asyncio.sleep(0.1)
        assert hub._up("sv08-max-cam").latest is not None
    finally:
        hub.release("sv08-max-cam")
        await hub.close()


async def test_forgetting_a_printer_rewrites_the_camera_cache_atomically(isolated_dirs, monkeypatch):
    """MUTATION: write the cache with a bare write_text in Manager.remove -- red (os.replace is not used)."""
    import json, os
    e = entry(extra=False)
    mgr = new_manager(e, connected=True)
    await mgr.printer("sv08-max")
    calls = []
    real = os.replace
    monkeypatch.setattr(os, "replace", lambda a, b: (calls.append((str(a), str(b))), real(a, b))[1])
    await mgr.remove("sv08-max")
    mine = [c for c in calls if c[1].endswith("own_cameras.json")]
    assert mine
    assert json.loads(Path(mine[-1][1]).read_text()) == {}
