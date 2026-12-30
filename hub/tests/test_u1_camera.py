"""Snapmaker U1 camera: the picture is a JPEG file that is only refreshed while we hold a websocket "monitor"
open. A fake Moonraker stands in for the printer. Camera calls only: the fake records every websocket method
and the tests assert nothing but camera.start_monitor / camera.stop_monitor ever arrives."""
import asyncio
import time
from email.utils import formatdate

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from printerpilot_hub.camera import CameraHub
from printerpilot_hub.drivers import moonraker
from printerpilot_hub.drivers.base import DriverError
from printerpilot_hub.drivers.moonraker import MoonrakerDriver

JPEG = b"\xff\xd8\xff\xe0" + b"x" * 64


class FakePrinter:
    def __init__(self, kind="u1"):
        self.kind = kind                 # "u1" | "html" | "sv08"
        self.rpc: list[str] = []
        self.params: list[tuple[str, dict | None]] = []
        self.monitor_on = False
        self.wake_works = True
        self.frozen_at = time.time() - 3600
        self.serial = 0
        self.gcode_posts = 0
        self.same_body = False
        self.stop_delay = 0.0

    def mtime(self):
        return time.time() if self.monitor_on else self.frozen_at

    async def info(self, r):
        return web.json_response({"result": {"state": "ready"}})

    async def objs(self, r):
        names = ["print_stats"] + (["print_task_config"] if self.kind in ("u1", "html") else [])
        return web.json_response({"result": {"objects": names}})

    async def webcams(self, r):
        if self.kind == "sv08":
            return web.json_response({"result": {"webcams": [
                {"name": "Cam", "snapshot_url": "/webcam/?action=snapshot", "stream_url": "/webcam/?action=stream"}]}})
        return web.json_response({"result": {"webcams": [
            {"name": "U1 Camera", "snapshot_url": "/snapshot", "stream_url": "/stream"}]}})

    async def snapshot(self, r):   # the U1's web UI answers this with HTML and status 200
        return web.Response(text="<html>web ui</html>", content_type="text/html")

    async def webcam_default(self, r):
        if self.kind == "sv08":
            return web.Response(body=JPEG, content_type="image/jpeg")
        return web.Response(status=502)

    async def monitor(self, r):
        if self.kind == "html":
            return web.Response(status=404)
        self.serial += 1
        body = JPEG + (b"" if self.same_body else str(self.serial).encode()) if self.monitor_on else JPEG
        return web.Response(body=body, content_type="image/jpeg",
                            headers={"Last-Modified": formatdate(self.mtime(), usegmt=True)})

    async def ws(self, r):
        ws = web.WebSocketResponse()
        await ws.prepare(r)
        async for msg in ws:
            d = msg.json()
            self.rpc.append(d["method"])
            self.params.append((d["method"], d.get("params")))
            if d["method"] == "camera.start_monitor":
                # THE REAL FIRMWARE REFUSES A WAKE WITHOUT BOTH PARAMETERS, and treats interval 0 as a no-op. Measured on
                # a Snapmaker U1 (see MONITOR_START_PARAMS). The fake does the same, so a payload that would be dead on
                # the printer is dead here too.
                pr = d.get("params") or {}
                if "domain" not in pr or "interval" not in pr:
                    await ws.send_json({"jsonrpc": "2.0", "id": d["id"],
                                        "error": {"code": -32602, "message": "Missing required params: domain, interval"}})
                    continue
                if not pr.get("interval"):
                    await ws.send_json({"jsonrpc": "2.0", "id": d["id"], "result": None})
                    continue
                if self.wake_works:
                    self.monitor_on = True
                    await ws.send_json({"jsonrpc": "2.0", "id": d["id"],
                                        "result": {"state": "success", "url": "/files/camera/monitor.jpg"}})
                else:
                    await ws.send_json({"jsonrpc": "2.0", "id": d["id"], "error": {"code": 1, "message": "no"}})
            elif d["method"] == "camera.stop_monitor":
                await asyncio.sleep(self.stop_delay)
                self.monitor_on = False
                self.frozen_at = time.time()
                await ws.send_json({"jsonrpc": "2.0", "id": d["id"], "result": {"state": "success"}})
        return ws

    async def gcode(self, r):
        self.gcode_posts += 1
        return web.json_response({"result": "ok"})


async def make(kind, monkeypatch, u1_hint=True):
    for k, v in (("MONITOR_SETTLE_S", 0.05), ("MONITOR_WAKE_COOLDOWN_S", 0.5), ("MONITOR_IDLE_RELEASE_S", 0.4),
                 ("MONITOR_WAKE_AGE_S", 0.0), ("MONITOR_REAPER_POLL_S", 0.1)):
        monkeypatch.setattr(moonraker, k, v)
    fp = FakePrinter(kind)
    app = web.Application()
    app.router.add_get("/printer/info", fp.info)
    app.router.add_get("/printer/objects/list", fp.objs)
    app.router.add_get("/server/webcams/list", fp.webcams)
    app.router.add_get("/snapshot", fp.snapshot)
    app.router.add_get("/webcam/", fp.webcam_default)
    app.router.add_get("/server/files/camera/monitor.jpg", fp.monitor)
    app.router.add_get("/websocket", fp.ws)
    app.router.add_post("/printer/gcode/script", fp.gcode)
    srv = TestServer(app)
    await srv.start_server()
    host = f"127.0.0.1:{srv.port}"
    d = MoonrakerDriver({"id": "p", "family": "moonraker"}, host, {"camera_port": srv.port})
    d._session = aiohttp.ClientSession()
    d._objects_list = {"print_stats"} | ({"print_task_config"} if u1_hint and kind in ("u1", "html") else set())
    await d._discover_cameras()
    return fp, d, srv


async def done(d, srv):
    await d.close() if d._session else None
    await srv.close()


async def test_html_at_snapshot_is_not_given_a_camera(monkeypatch):
    """The false positive that hid this: HTTP 200 with the web UI's HTML. No monitor file, not a U1 -> no camera."""
    _, d, srv = await make("html", monkeypatch, u1_hint=False)
    try:
        assert d.cameras() == []
    finally:
        await done(d, srv)


async def test_u1_route_is_discovered_with_an_honest_rate_note(monkeypatch):
    fp, d, srv = await make("u1", monkeypatch)
    try:
        cams = d.cameras()
        assert len(cams) == 1 and "not smooth video" in cams[0]["note"]
        assert fp.rpc == []          # discovery never wakes the camera
    finally:
        await done(d, srv)


async def test_sv08_style_discovery_is_unchanged(monkeypatch):
    fp, d, srv = await make("sv08", monkeypatch)
    try:
        cams = d.cameras()
        assert len(cams) == 1 and "note" not in cams[0]
        c = d._cam_urls[cams[0]["id"]]
        assert "monitor" not in c and c["snapshot"][0].endswith("/webcam/?action=snapshot")
        assert (await d.camera_snapshot(cams[0]["id"])) == JPEG
        assert fp.rpc == []
    finally:
        await done(d, srv)


async def test_no_wake_until_someone_watches(monkeypatch):
    fp, d, srv = await make("u1", monkeypatch)
    try:
        await asyncio.sleep(0.2)
        assert fp.rpc == [] and not fp.monitor_on
        cid = d.cameras()[0]["id"]
        frame = await d.camera_snapshot(cid)
        assert fp.rpc == ["camera.start_monitor"] and frame.startswith(JPEG)
    finally:
        await done(d, srv)


async def test_released_when_nobody_is_watching(monkeypatch):
    fp, d, srv = await make("u1", monkeypatch)
    try:
        await d.camera_snapshot(d.cameras()[0]["id"])
        await asyncio.sleep(1.0)     # reaper polls every 0.1 s here; idle limit is 0.4 s
        assert fp.rpc[-1] == "camera.stop_monitor" and not fp.monitor_on
    finally:
        await done(d, srv)


async def test_stale_frame_rewakes_only_after_cooldown(monkeypatch):
    fp, d, srv = await make("u1", monkeypatch)
    monkeypatch.setattr(moonraker, "MONITOR_IDLE_RELEASE_S", 100.0)   # isolate the cooldown from idle release
    try:
        cid = d.cameras()[0]["id"]
        await d.camera_snapshot(cid)
        assert fp.rpc.count("camera.start_monitor") == 1
        # something else (the phone app's session ending) kills our feed
        fp.monitor_on = False
        fp.frozen_at = time.time() - 600
        with pytest.raises(DriverError):          # inside the cooldown: no second wake, honest failure
            await d.camera_snapshot(cid)
        assert fp.rpc.count("camera.start_monitor") == 1
        await asyncio.sleep(0.6)                  # cooldown over
        assert (await d.camera_snapshot(cid)).startswith(JPEG)
        assert fp.rpc.count("camera.start_monitor") == 2
    finally:
        await done(d, srv)


async def test_a_picture_too_old_to_show_is_always_old_enough_to_wake_for(monkeypatch):
    """From 10 s to 30 s old the hub refused the U1's picture and did nothing about it, so the phone lost its
    camera for 16 s that one wake would have ended. MUTATION: put MONITOR_WAKE_AGE_S back to 30 -> red."""
    live_age, wake_age = moonraker.MONITOR_LIVE_AGE_S, moonraker.MONITOR_WAKE_AGE_S
    assert moonraker.MONITOR_WAKE_COOLDOWN_S <= 15
    fp, d, srv = await make("u1", monkeypatch)
    monkeypatch.setattr(moonraker, "MONITOR_WAKE_AGE_S", wake_age)
    monkeypatch.setattr(moonraker, "MONITOR_IDLE_RELEASE_S", 100.0)
    try:
        cid = d.cameras()[0]["id"]
        await d.camera_snapshot(cid)
        await asyncio.sleep(0.6)                          # past the (shortened) cooldown
        fp.monitor_on = False                             # the printer stops refreshing by itself, while we hold it
        fp.frozen_at = time.time() - live_age - 2
        assert (await d.camera_snapshot(cid)).startswith(JPEG), "woken at once, not refused for another 18 s"
    finally:
        await done(d, srv)


async def test_failed_wake_reports_unavailable_not_the_last_frame(monkeypatch):
    fp, d, srv = await make("u1", monkeypatch)
    try:
        fp.wake_works = False
        with pytest.raises(DriverError) as e:
            await d.camera_snapshot(d.cameras()[0]["id"])
        assert "did not start" in e.value.fix
    finally:
        await done(d, srv)


async def test_wake_that_succeeds_but_frame_stays_frozen_is_unavailable(monkeypatch):
    fp, d, srv = await make("u1", monkeypatch)
    try:
        # printer says success but never refreshes the file
        fp.wake_works = True
        monkeypatch.setattr(FakePrinter, "mtime", lambda self: self.frozen_at)
        with pytest.raises(DriverError) as e:
            await d.camera_snapshot(d.cameras()[0]["id"])
        assert "live" in e.value.fix
    finally:
        await done(d, srv)


async def test_only_camera_calls_are_ever_sent(monkeypatch):
    fp, d, srv = await make("u1", monkeypatch)
    try:
        await d.camera_snapshot(d.cameras()[0]["id"])
        await d.close()
        assert set(fp.rpc) <= {"camera.start_monitor", "camera.stop_monitor"}
        assert fp.gcode_posts == 0
    finally:
        await srv.close()


async def test_hub_stream_wakes_for_a_viewer_and_yields_only_new_frames(monkeypatch):
    fp, d, srv = await make("u1", monkeypatch)
    try:
        hub = CameraHub(lambda cid: d)
        cid = d.cameras()[0]["id"]
        assert fp.rpc == []                       # nobody watching
        gen = hub.subscribe(cid)
        a = await asyncio.wait_for(gen.__anext__(), 5)
        b = await asyncio.wait_for(gen.__anext__(), 5)
        assert a != b and fp.rpc[0] == "camera.start_monitor"
        await gen.aclose()
    finally:
        await done(d, srv)


async def test_stream_never_repeats_an_unchanged_picture(monkeypatch):
    fp, d, srv = await make("u1", monkeypatch)
    try:
        fp.same_body = True
        gen = d.camera_stream(d.cameras()[0]["id"])
        await asyncio.wait_for(gen.__anext__(), 5)
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(gen.__anext__(), 2.5)
        await gen.aclose()
    finally:
        await done(d, srv)


async def test_an_active_viewer_is_never_released_as_idle(monkeypatch):
    fp, d, srv = await make("u1", monkeypatch)
    try:
        cid = d.cameras()[0]["id"]
        end = time.monotonic() + 1.3          # well past the 0.4 s idle limit
        while time.monotonic() < end:
            await d.camera_snapshot(cid)
            await asyncio.sleep(0.1)
        assert "camera.stop_monitor" not in fp.rpc and d._mon_held
    finally:
        await done(d, srv)


async def test_a_wake_during_the_release_is_still_handed_back_later(monkeypatch):
    fp, d, srv = await make("u1", monkeypatch)
    try:
        await d.camera_snapshot(d.cameras()[0]["id"])
        fp.stop_delay = 0.8
        while "camera.stop_monitor" not in fp.rpc:   # reaper is now inside its release call
            await asyncio.sleep(0.05)
        assert await d._monitor_wake()               # a wake lands mid-release
        fp.stop_delay = 0.0
        for _ in range(60):                          # the new wake must be released again by a live reaper
            await asyncio.sleep(0.1)
            if fp.rpc.count("camera.stop_monitor") >= 2 and not d._mon_held:
                break
        assert fp.rpc.count("camera.stop_monitor") >= 2 and not d._mon_held
    finally:
        await done(d, srv)


# ---- the payload the printer actually requires -------------------------------------------------------------------

async def test_the_wake_sends_the_payload_the_printer_requires(monkeypatch):
    """MEASURED ON THE REAL PRINTER, and nothing else can see this.

    A Snapmaker U1, firmware as shipped, answered three payloads in one session: {"domain":"lan"} -> error -32602
      "Missing required params: domain, interval" {"domain":"lan","interval":0} -> result null, and the picture
      stayed frozen {"domain":"lan","interval":1} -> {"state":"success", ...}, and the picture moved

    `interval` had been dropped from the call on the reasoning that it was undocumented. It is undocumented AND
    required, so dropping it shipped a camera that never wakes -- and every test stubs the websocket, so no test
    could have caught it. This one can, because the fake now refuses the same payloads the firmware refuses.

    MUTATION: set `MONITOR_START_PARAMS` to {"domain": "lan"} or put `interval` back to 0. Both make this fail.
    """
    assert moonraker.MONITOR_START_PARAMS == {"domain": "lan", "interval": 1}
    fp, d, srv = await make("u1", monkeypatch)
    try:
        cid = d.cameras()[0]["id"]
        frame = await d.camera_snapshot(cid)
        assert frame.startswith(JPEG), "the wake must succeed, which it cannot without a non-zero interval"
        sent = [p for m, p in fp.params if m == "camera.start_monitor"]
        assert sent and sent[0] == {"domain": "lan", "interval": 1}, sent
    finally:
        await done(d, srv)


async def test_a_second_camera_never_falls_back_to_the_first_cameras_picture(monkeypatch):
    """Two webcams (a bed camera and a nozzle camera). The nozzle one is down. Its picture must FAIL, not quietly be the
    bed camera's (the classic /webcam/ path is the first camera). MUTANT: give every listed camera the default path."""
    fp = FakePrinter("sv08")

    async def two(r):
        return web.json_response({"result": {"webcams": [
            {"name": "Bed", "snapshot_url": "/webcam/?action=snapshot", "stream_url": "/webcam/?action=stream"},
            {"name": "Nozzle", "snapshot_url": "/nozzle/snapshot", "stream_url": "/nozzle/stream"}]}})

    async def dead(r):
        return web.Response(status=503)
    fp.webcams = two
    for k, v in (("MONITOR_SETTLE_S", 0.05),):
        monkeypatch.setattr(moonraker, k, v)
    app = web.Application()
    app.router.add_get("/printer/info", fp.info)
    app.router.add_get("/printer/objects/list", fp.objs)
    app.router.add_get("/server/webcams/list", fp.webcams)
    app.router.add_get("/webcam/", fp.webcam_default)
    app.router.add_get("/nozzle/snapshot", dead)
    srv = TestServer(app)
    await srv.start_server()
    d = MoonrakerDriver({"id": "p", "family": "moonraker"}, f"127.0.0.1:{srv.port}", {"camera_port": srv.port})
    d._session = aiohttp.ClientSession()
    d._objects_list = {"print_stats"}
    try:
        await d._discover_cameras()
        cams = d.cameras()
        assert [c["id"] for c in cams] == ["p-cam", "p-cam2"]
        assert (await d.camera_snapshot("p-cam")) == JPEG
        with pytest.raises(DriverError):
            await d.camera_snapshot("p-cam2")
    finally:
        await done(d, srv)


# --------------------------------------------------------------------------- a camera that misses its first answer
class SlowCamera:
    """The SV08 Max: no webcams listed, its camera at the usual address, silent for the first `misses` looks."""

    def __init__(self, misses, status=200):
        self.misses, self.status, self.asked = misses, status, 0

    async def ok(self, r):
        return web.json_response({"result": {"state": "ready", "objects": ["print_stats"], "webcams": [], "status": {}}})

    async def camera(self, r):
        self.asked += 1
        if self.asked <= self.misses:
            return web.Response(status=502)
        if self.status != 200:
            return web.Response(status=self.status)
        return web.Response(body=JPEG_BYTES, content_type="image/jpeg")


JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"0" * 64


async def connect_to(cam, monkeypatch):
    monkeypatch.setattr(moonraker, "CAMERA_LOOK_AGAIN_S", 0.05)
    app = web.Application()
    for path in ("/printer/info", "/printer/objects/list", "/server/webcams/list", "/printer/objects/query"):
        app.router.add_get(path, cam.ok)
    app.router.add_get("/webcam/", cam.camera)
    srv = TestServer(app)
    await srv.start_server()
    d = MoonrakerDriver({"id": "p", "family": "moonraker"}, f"127.0.0.1:{srv.port}", {"camera_port": srv.port})
    await d.connect(None)
    return d, srv


async def test_a_camera_that_missed_its_answer_at_connect_is_found_again(monkeypatch):
    """MUTATION: do not start _look_again_for_cameras in connect -- red (the camera is lost until the next hub restart)."""
    cam = SlowCamera(misses=2)
    d, srv = await connect_to(cam, monkeypatch)
    try:
        assert d.cameras() == [] and d.cameras_settled is False and "camera" not in d._caps
        for _ in range(100):
            if d.cameras():
                break
            await asyncio.sleep(0.02)
        assert [c["id"] for c in d.cameras()] == ["p-cam"] and d.cameras_settled is True
        assert "camera" in d._caps
        assert (await d.camera_snapshot("p-cam")).startswith(b"\xff\xd8")
        await asyncio.wait_for(d._cam_task, 2)         # found: it stops looking
    finally:
        await done(d, srv)


async def test_a_printer_that_clearly_has_no_camera_is_not_asked_again(monkeypatch):
    """MUTATION: treat a 404 as "unknown" -- red (a printer with no camera is asked for ever)."""
    cam = SlowCamera(misses=0, status=404)
    d, srv = await connect_to(cam, monkeypatch)
    try:
        assert d.cameras() == [] and d.cameras_settled is True and d._cam_task is None
        assert cam.asked == 1
    finally:
        await done(d, srv)
