"""A camera whose live stream will not open, but whose snapshot works, still gives a live view.

Seen on an SV08 Max: its mjpg-streamer answered nothing on `?action=stream` for over six seconds while
`?action=snapshot` answered at once, and the hub logged "camera stream unavailable" and sent no pictures. The driver now
sends stills from the snapshot instead. Nothing here talks to a printer: the "camera" is a local aiohttp server.
"""
import asyncio

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from printerpilot_hub.drivers import moonraker
from printerpilot_hub.drivers.base import DriverError
from printerpilot_hub.drivers.moonraker import MoonrakerDriver


class Cam:
    def __init__(self):
        self.n = 0
        self.snapshot_ok = True

    async def stream(self, r):           # never answers: the stream that would not open
        await asyncio.sleep(30)
        return web.Response(status=200)

    async def snapshot(self, r):
        if not self.snapshot_ok:
            return web.Response(status=503)
        self.n += 1
        return web.Response(body=b"\xff\xd8frame" + str(self.n).encode() + b"\xff\xd9", content_type="image/jpeg")


async def make(monkeypatch):
    monkeypatch.setattr(moonraker, "STREAM_READ_S", 0.5)
    monkeypatch.setattr(moonraker, "STILLS_EVERY_S", 0.05)
    cam = Cam()
    app = web.Application()
    app.router.add_get("/webcam/", lambda r: cam.stream(r) if r.query.get("action") == "stream" else cam.snapshot(r))
    srv = TestServer(app)
    await srv.start_server()
    d = MoonrakerDriver({"id": "sv", "family": "moonraker"}, f"127.0.0.1:{srv.port}")
    import aiohttp
    d._session = aiohttp.ClientSession()
    base = f"http://127.0.0.1:{srv.port}/webcam/"
    d._cam_urls = {"sv-cam": {"name": "Camera", "snapshot": [base + "?action=snapshot"], "stream": [base + "?action=stream"]}}
    return cam, d, srv


async def test_a_stream_that_will_not_open_sends_stills_instead(monkeypatch):
    """MUTATION: restore the old `raise DriverError("camera stream unavailable")` after the stream loop -- red."""
    cam, d, srv = await make(monkeypatch)
    try:
        gen = d.camera_stream("sv-cam")
        a = await asyncio.wait_for(gen.__anext__(), 5)
        b = await asyncio.wait_for(gen.__anext__(), 5)
        assert a.startswith(b"\xff\xd8") and a != b, "each still is a new picture"
        await gen.aclose()
    finally:
        await d._session.close()
        await srv.close()


async def test_when_the_stills_fail_too_it_says_so_in_words(monkeypatch):
    cam, d, srv = await make(monkeypatch)
    cam.snapshot_ok = False
    try:
        gen = d.camera_stream("sv-cam")
        with pytest.raises(DriverError) as e:
            await asyncio.wait_for(gen.__anext__(), 5)
        assert e.value.reason and "HTTP" not in e.value.reason
    finally:
        await d._session.close()
        await srv.close()


async def _stalling(cam, r):
    """Opens, sends two pictures, then goes silent without closing."""
    cam.opened = getattr(cam, "opened", 0) + 1
    resp = web.StreamResponse(headers={"Content-Type": "multipart/x-mixed-replace;boundary=b"})
    await resp.prepare(r)
    for i in range(2):
        body = b"\xff\xd8live" + str(i).encode() + b"\xff\xd9"
        await resp.write(b"--b\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(body) + body + b"\r\n")
    await asyncio.sleep(30)
    return resp


async def test_a_stream_that_goes_silent_carries_on_with_stills_then_ends_so_it_is_tried_again(monkeypatch):
    """MUTATION: raise "camera stream dropped" on a silent stream again -- red."""
    cam, d, srv = await make(monkeypatch)
    cam.stream = lambda r: _stalling(cam, r)
    monkeypatch.setattr(moonraker, "STILLS_AFTER_STALL_S", 0.5)
    try:
        async def drain():
            return [f async for f in d.camera_stream("sv-cam")]
        got = await asyncio.wait_for(drain(), 10)
        assert any(b"live" in f for f in got), "the stream's own pictures come first"
        assert sum(b"frame" in f for f in got) >= 2, "stills carry on after the stream goes silent"
        assert cam.opened == 1, "one connection, not a reconnect for every stall"
    finally:
        await d._session.close()
        await srv.close()


async def test_a_silent_stream_whose_snapshot_also_fails_says_so(monkeypatch):
    cam, d, srv = await make(monkeypatch)
    cam.stream = lambda r: _stalling(cam, r)
    cam.snapshot_ok = False
    try:
        async def drain():
            return [f async for f in d.camera_stream("sv-cam")]
        with pytest.raises(DriverError):
            await asyncio.wait_for(drain(), 10)
    finally:
        await d._session.close()
        await srv.close()
