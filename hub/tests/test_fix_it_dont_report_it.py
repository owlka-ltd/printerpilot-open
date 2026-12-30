"""PART 1: the U1 camera. The live hub had NO pictures of a whole print because `monitor.jpg` does not exist on the
printer until a monitor has been opened (it answers 404), and the driver raised on that 404 BEFORE it ever sent the
wake. It asked every 5 s, was told "camera picture unavailable" every 5 s, and the one call that fixes it was never sent.
PART 2: a pause. The ledger only knew the printer's words from `print_stats.message`, which a Klipper pause almost never
fills. The driver now reads the printer's console log and filament sensor on the tick the pause is first noticed.
"""
from __future__ import annotations

import asyncio
import time

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
import aiohttp

from printerpilot_hub import recorder as rmod
from printerpilot_hub.drivers import moonraker
from printerpilot_hub.drivers.moonraker import MoonrakerDriver, explain_pause
from printerpilot_hub.recorder import Recorder

import test_u1_camera as cam
from test_u1_camera import FakePrinter, JPEG, make, done
from test_recording_never_goes_silent import World, Told, jpeg
from test_recording_never_goes_silent import make as rec_make


# ======================= PART 1: the camera heals itself =======================
async def test_a_missing_picture_file_is_answered_by_waking_the_camera(monkeypatch):
    """MUTATION: make `_monitor_fetch` raise on a non-200 again and this goes red (no wake is ever sent)."""
    async def monitor(self, r):                      # the real U1: no file at all until a monitor is open
        if not self.monitor_on:
            return web.Response(status=404, text="Not Found")
        self.serial += 1
        return web.Response(body=JPEG + str(self.serial).encode(), content_type="image/jpeg",
                            headers={"Last-Modified": cam.formatdate(time.time(), usegmt=True)})
    monkeypatch.setattr(FakePrinter, "monitor", monitor)
    fp, d, srv = await make("u1", monkeypatch)
    try:
        frame = await d.camera_snapshot(d.cameras()[0]["id"])
        assert frame.startswith(JPEG) and fp.rpc == ["camera.start_monitor"]
        assert d.camera_recovery(d.cameras()[0]["id"])["attempts"] == 0     # a live picture ends the episode
    finally:
        await done(d, srv)


async def test_a_start_that_changes_nothing_is_followed_by_closing_and_reopening(monkeypatch):
    """The firmware says success and the picture stays frozen. MUTATION: pass restart=False always and this goes
    red (the third rpc is a second plain start and the picture never moves)."""
    monkeypatch.setattr(FakePrinter, "mtime",
                        lambda self: time.time() if self.monitor_on and "camera.stop_monitor" in self.rpc
                        else self.frozen_at)
    fp, d, srv = await make("u1", monkeypatch)
    monkeypatch.setattr(moonraker, "MONITOR_IDLE_RELEASE_S", 100.0)
    try:
        cid = d.cameras()[0]["id"]
        with pytest.raises(Exception):
            await d.camera_snapshot(cid)              # start said success, nothing moved
        assert fp.rpc == ["camera.start_monitor"]
        rec = d.camera_recovery(cid)
        assert rec["attempts"] == 1 and "no new picture" in rec["tried"][-1]["outcome"]
        await asyncio.sleep(0.6)                       # past the cooldown: the next ask escalates
        assert (await d.camera_snapshot(cid)).startswith(JPEG)
        assert fp.rpc == ["camera.start_monitor", "camera.stop_monitor", "camera.start_monitor"]
        assert d.camera_recovery(cid)["attempts"] == 0
    finally:
        await done(d, srv)


async def test_a_refused_wake_is_counted_and_described_not_forgotten(monkeypatch):
    """MUTATION: drop `_mon_streak += 1` and the recorder is never told the hub has been trying."""
    fp, d, srv = await make("u1", monkeypatch)
    try:
        cid = d.cameras()[0]["id"]
        fp.wake_works = False
        for _ in range(3):
            with pytest.raises(Exception):
                await d.camera_snapshot(cid)
            await asyncio.sleep(0.6)
        rec = d.camera_recovery(cid)
        assert rec["attempts"] == 3 and "did not" in rec["last_problem"]
        assert len(rec["tried"]) == 3
        fp.wake_works = True
        assert (await d.camera_snapshot(cid)).startswith(JPEG)
        assert d.camera_recovery(cid)["attempts"] == 0
    finally:
        await done(d, srv)


async def test_the_picture_says_what_it_does_not_show(monkeypatch):
    fp, d, srv = await make("u1", monkeypatch)
    try:
        assert "build plate" in d.cameras()[0]["note"] and "toolheads" in d.cameras()[0]["note"]
    finally:
        await done(d, srv)


# ---- the recorder: the card is the LAST resort and says what was tried ----
class Silent:
    """A camera that never gives a picture, and a driver that reports what it tried."""
    def __init__(self, attempts):
        self.attempts = attempts

    async def snap(self, cid):
        raise OSError("no picture")

    def recovery(self, cid):
        return {"attempts": self.attempts, "last_problem": "the printer did not accept the camera start",
                "tried": [{"action": "asked the camera to start", "outcome": "the printer did not answer"}]}


async def _silent_for(isolated_dirs, attempts, extra=0.0):
    w, told, s = World(), Told(), Silent(attempts)
    rec, store = rec_make(isolated_dirs, w, s.snap, on_recording_stopped=told, camera_recovery=s.recovery)
    await rec.startup()
    rec._last_tick_done = w.t
    await rec.tick()
    w.t += rmod.FRAME_SILENCE_S + 2 + extra
    rec._last_tick_done = w.t
    await rec.watch_once()
    return rec


async def test_no_card_while_the_hub_is_still_mending_the_camera(isolated_dirs):
    """MUTATION: delete the `attempts < RECOVERY_ATTEMPTS_BEFORE_ASKING` early return and this goes red."""
    rec = await _silent_for(isolated_dirs, attempts=1)
    assert rec.alerts_for("a1") == []


async def test_the_card_appears_after_real_attempts_failed_and_names_them(isolated_dirs):
    """MUTATION: report straight away regardless of attempts and the previous test goes red; drop the `tried`
    text and this goes red."""
    rec = await _silent_for(isolated_dirs, attempts=rmod.RECOVERY_ATTEMPTS_BEFORE_ASKING)
    [a] = rec.alerts_for("a1")
    assert "tried to restart the camera 3 times" in a["text"]
    assert "asked the camera to start: the printer did not answer" in a["text"]
    assert "keep trying on its own" in a["text"]


async def test_attempts_that_never_happen_cannot_keep_it_quiet_for_ever(isolated_dirs):
    rec = await _silent_for(isolated_dirs, attempts=0, extra=rmod.FRAME_SILENCE_S * rmod.RECOVERY_GIVE_UP_FACTOR)
    assert rec.alerts_for("a1"), "'it is fixing itself' became the reason nothing was ever said"


async def test_a_driver_that_cannot_heal_is_reported_as_before(isolated_dirs):
    w, told = World(), Told()

    async def snap(cid):
        raise OSError("no")
    rec, store = rec_make(isolated_dirs, w, snap, on_recording_stopped=told, camera_recovery=lambda cid: None)
    await rec.startup()
    rec._last_tick_done = w.t
    await rec.tick()
    w.t += rmod.FRAME_SILENCE_S + 2
    rec._last_tick_done = w.t
    await rec.watch_once()
    assert "camera is not sending" in rec.alerts_for("a1")[0]["text"]


async def test_the_recorder_recovers_on_its_own_end_to_end(isolated_dirs, monkeypatch):
    """The real driver against a fake printer whose monitor file is missing, driven by the real Recorder: pictures
    land with nobody doing anything and no card is raised. MUTATION: revert the 404 handling and frames stay 0."""
    async def monitor(self, r):
        if not self.monitor_on:
            return web.Response(status=404)
        self.serial += 1
        return web.Response(body=JPEG + str(self.serial).encode(), content_type="image/jpeg",
                            headers={"Last-Modified": cam.formatdate(time.time(), usegmt=True)})
    monkeypatch.setattr(FakePrinter, "monitor", monitor)
    fp, d, srv = await make("u1", monkeypatch)
    monkeypatch.setattr(moonraker, "MONITOR_IDLE_RELEASE_S", 100.0)
    try:
        cid = d.cameras()[0]["id"]
        w, told = World(("a1",)), Told()
        for _ in range(1):
            pass
        from PIL import Image
        import io
        out = io.BytesIO(); Image.new("RGB", (8, 8)).save(out, "JPEG")
        good = out.getvalue()

        async def snap(c):
            await d.camera_snapshot(cid)                # the real wake path
            return good
        rec, store = rec_make(isolated_dirs, w, snap, on_recording_stopped=told, camera_recovery=lambda c: d.camera_recovery(cid))
        await rec.startup()
        for _ in range(3):
            w.t += 5
            rec._last_tick_done = w.t
            await rec.tick()
        assert (store.list_recordings("a1") or [{"frames": 0}])[0]["frames"] >= 2
        assert fp.rpc.count("camera.start_monitor") == 1 and rec.alerts_for("a1") == []
    finally:
        await done(d, srv)


# ======================= PART 2: a pause says why =======================
T = 1_000_000.0
def line(kind, msg, at):
    return {"type": kind, "message": msg, "time": T + at}
TEMP = lambda at: line("response", "B:65.0 /65.0 C:29.3 /0.0 T0:130.6 /250.0", at)
SENSOR_OK = {"filament_switch_sensor filament_sensor": {"enabled": True, "filament_detected": True}}
SENSOR_EMPTY = {"filament_switch_sensor filament_sensor": {"enabled": True, "filament_detected": False}}


def test_a_runout_notice_in_the_log_is_the_reason_in_the_printers_own_words():
    """MUTATION: drop the 'runout' branch of explain_pause and this goes red."""
    e = [TEMP(1), line("response", "// Filament Sensor filament_sensor: runout detected", 5), TEMP(6)]
    c = explain_pause(e, T + 6, SENSOR_OK)
    assert c["source"] == "printer_log" and c["text"] == "Filament Sensor filament_sensor: runout detected"


def test_a_pause_command_is_reported_as_a_command_not_as_the_printer_speaking():
    """MUTATION: drop PAUSE from PAUSE_COMMANDS and this goes red."""
    c = explain_pause([TEMP(1), line("command", "PAUSE", 5)], T + 6, SENSOR_OK)
    assert c["source"] == "printer_command" and "“PAUSE”" in c["text"] and "does not record" in c["text"]


def test_an_empty_sensor_is_reported_as_a_reading_when_nothing_else_is_known():
    """MUTATION: ignore `filament_detected is False` and this goes red."""
    c = explain_pause([TEMP(1)], T + 6, SENSOR_EMPTY)
    assert c["source"] == "sensor" and "reads no filament" in c["text"] and "filament_sensor" in c["text"]


def test_an_unknowable_cause_is_unknown_and_says_what_was_checked():
    """MUTATION: make explain_pause fall back to a default reason and this goes red."""
    c = explain_pause([TEMP(1), line("response", "ok", 2)], T + 6, SENSOR_OK)
    assert c["source"] is None and c["text"] is None
    joined = " ".join(c["checked"])
    assert "console log" in joined and "filament present" in joined


def test_a_line_from_long_before_the_pause_is_not_blamed():
    """MUTATION: widen PAUSE_LOOKBACK_S to infinity and this goes red."""
    c = explain_pause([line("command", "PAUSE", -3600)], T + 6, SENSOR_OK)
    assert c["source"] is None


def test_temperature_chatter_is_never_a_reason():
    c = explain_pause([line("response", "B:65.0 /65.0 !!runout", 5)], T + 6, SENSOR_OK)
    assert c["source"] is None


# ---- the driver reads it at the moment of the pause, from a fake Klipper ----
class FakeKlipper:
    def __init__(self):
        self.state = "printing"
        self.store = []
        self.sensor = {"enabled": True, "filament_detected": True}
        self.store_gets = 0

    async def info(self, r): return web.json_response({"result": {"state": "ready"}})
    async def objs(self, r):
        return web.json_response({"result": {"objects": ["print_stats", "filament_switch_sensor filament_sensor"]}})
    async def query(self, r):
        if "filament_switch_sensor filament_sensor" in r.query:
            return web.json_response({"result": {"status": {"filament_switch_sensor filament_sensor": self.sensor}}})
        return web.json_response({"result": {"status": {"print_stats": {"state": self.state, "filename": "x.gcode"}}}})
    async def gstore(self, r):
        self.store_gets += 1
        return web.json_response({"result": {"gcode_store": self.store}})
    async def webcams(self, r): return web.json_response({"result": {"webcams": []}})


async def klipper(monkeypatch):
    fk = FakeKlipper()
    app = web.Application()
    app.router.add_get("/printer/info", fk.info)
    app.router.add_get("/printer/objects/list", fk.objs)
    app.router.add_get("/printer/objects/query", fk.query)
    app.router.add_get("/server/gcode_store", fk.gstore)
    app.router.add_get("/server/webcams/list", fk.webcams)
    srv = TestServer(app)
    await srv.start_server()
    d = MoonrakerDriver({"id": "sv08-max", "family": "moonraker"}, f"127.0.0.1:{srv.port}", {})
    d._session = aiohttp.ClientSession()
    d._objects_list = {"print_stats", "filament_switch_sensor filament_sensor"}
    return fk, d, srv


async def _poll(d):
    d._state_at = 0
    return await d.status()


async def test_the_driver_captures_the_cause_on_the_tick_that_sees_the_pause(monkeypatch):
    """MUTATION: remove the `await self._note_pause(p)` call and `pause_cause` never appears."""
    fk, d, srv = await klipper(monkeypatch)
    try:
        p = await _poll(d)
        assert "pause_cause" not in p                       # printing: nothing to explain
        fk.state = "paused"
        fk.store = [line("response", "// Filament Sensor filament_sensor: runout detected", 0)]
        fk.store[0]["time"] = time.time() - 2
        p = await _poll(d)
        assert p["state"] == "paused"
        assert p["pause_cause"]["source"] == "printer_log" and "runout detected" in p["pause_cause"]["text"]
    finally:
        await d.close() if d._session else None
        await srv.close()


async def test_a_pause_the_hub_did_not_watch_begin_is_not_given_a_cause(monkeypatch):
    """The hub restarted mid-pause: the log window would be the restart, not the pause. MUTATION: set
    witnessed=True always and this goes red."""
    fk, d, srv = await klipper(monkeypatch)
    try:
        fk.state = "paused"
        e = line("command", "PAUSE", 0); e["time"] = time.time() - 2
        fk.store = [e]
        p = await _poll(d)                                   # the very first look is already a pause
        assert p["pause_cause"]["source"] is None
        assert "not watching" in p["pause_cause"]["checked"][0]
    finally:
        await d.close() if d._session else None
        await srv.close()


async def test_unknown_is_settled_after_a_while_and_not_re_read_for_ever(monkeypatch):
    fk, d, srv = await klipper(monkeypatch)
    monkeypatch.setattr(moonraker, "PAUSE_SETTLE_S", 0.0)
    try:
        await _poll(d)
        fk.state = "paused"
        p = await _poll(d)
        assert p["pause_cause"]["source"] is None and p["pause_cause"]["checked"]
        n = fk.store_gets
        await _poll(d); await _poll(d)
        assert fk.store_gets == n, "a settled pause kept hitting the printer"
    finally:
        await d.close() if d._session else None
        await srv.close()


# ---- the ledger keeps it, and the app's payload carries it ----
async def _recorded(sim_rec, lg, cause):
    sim, rec = sim_rec
    sim.p.update(state="printing", job={"file": "a.gcode", "layer": 5}, alerts=[])
    await rec.tick(); sim.t += 10; await rec.tick(); sim.t += 10
    sim.p.update(state="paused", pause_cause=cause)
    await rec.tick(); sim.t += 30
    sim.p.update(state="printing", pause_cause=None)
    await rec.tick()
    [a] = lg.attempts()
    return a["pause_log"][0]


from test_pause_truth import sim_rec, lg  # noqa: E402,F401


async def test_end_to_end_a_runout_pause_is_recorded_with_its_cause(sim_rec, lg):
    """MUTATION: drop `observed=` at the recorder's sync_pause call and this goes red."""
    p = await _recorded(sim_rec, lg, {"source": "printer_log", "text": "Filament Sensor filament_sensor: runout detected"})
    assert (p["why"], p["said"]) == ("printer", "Filament Sensor filament_sensor: runout detected")


async def test_end_to_end_a_sensor_reading_keeps_its_own_name(sim_rec, lg):
    p = await _recorded(sim_rec, lg, {"source": "sensor", "text": "The filament sensor (filament_sensor) reads no filament."})
    assert p["why"] == "sensor" and "reads no filament" in p["said"]


async def test_end_to_end_unknown_stays_unknown_and_records_what_was_checked(sim_rec, lg):
    """MUTATION: drop `checked=` and `checked` disappears; invent a reason and `why` stops being None."""
    p = await _recorded(sim_rec, lg, {"source": None, "text": None, "checked": ["the printer's console log (3 lines): nothing"]})
    assert p["why"] is None and p["said"] is None
    assert p["checked"] == ["the printer's console log (3 lines): nothing"]
