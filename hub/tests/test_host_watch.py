"""The SV08 Max's failed-scan fault, as PrinterPilot sees it (host_watch.py): a start is refused after a
failed bed scan, a print that is heading for a shutdown is warned about once, the logs that explain it are kept, and the
printer's own reason reaches the person. A fake printer on 127.0.0.1; nothing here can reach a real one."""
from __future__ import annotations

import time

import pytest
from aiohttp import web

from printerpilot_hub import host_watch as hw
from printerpilot_hub import overview, shutdown_incident as si
from printerpilot_hub.audit import AuditLog
from printerpilot_hub.executor import Executor
from printerpilot_hub.print_notices import PrintNotices
from printerpilot_hub.shutdown_incident import ShutdownIncidents
from printerpilot_hub.state import STRAIN_CONDITION_PREFIX, HubState
from test_bed_floor_50c import BODY, END, START_65, FakeSV08, driver_for
from test_plate_watch import FakeSender, _manager

SCAN_ERROR = "probe_eddy_current sensor not in valid range"
MAX_DURATION = ("MCU 'mcu' shutdown: Scheduled digital out event will exceed max_duration\n"
                "Once the underlying issue is corrected, use the \"FIRMWARE_RESTART\"\ncommand to reset the firmware, reload the\n"
                "config, and restart the host software.\nPrinter is shutdown")
OFF = {"streaming": False, "clients": 0, "stored_readings": 0, "slow_gc_count": 0, "freeze_count": 0, "full_gc_last": 0.0}


def objs(state="printing", clock=600.0, read=None, guard=None, message="", file="a.gcode"):
    o = {"print_stats": {"state": state, "filename": file, "total_duration": clock, "message": message}}
    if read is not None:
        o[hw.SENSOR_MCU] = {"last_stats": {"bytes_read": read}}
    if guard is not None:
        o[hw.GUARD] = {**OFF, **guard}
    return o


def drive(w, rate, minutes, *, start=0.0, read=0, step=5.0):
    t = start
    for _ in range(int(minutes * 60 / step)):
        t, read = t + step, int(read + rate * step)
        w.observe(objs(clock=600 + t, read=read), t)
    return t, read


def ids(w):
    return [a["id"] for a in w.alerts({}, "now")]


# ------------------------------------------------------------------------------------------------ traffic
def test_a_print_with_the_sensor_left_on_is_warned_about_within_minutes():
    """1,666 B/s is the slowest leaking print measured. MUTATION: raise TRAFFIC_B_S to 2000."""
    w = hw.HostWatch()
    drive(w, 1666, 7)
    assert ids(w) == [hw.STRAIN_PREFIX]


def test_a_healthy_print_and_a_normal_scan_say_nothing():
    """328 B/s is the busiest healthy print measured; a scan reads fast for about 100 s, here twice in a row.
    MUTATION: TRAFFIC_MINUTES = 2."""
    w = hw.HostWatch()
    t, read = drive(w, 1797, 3.4)
    drive(w, 328, 60, start=t, read=read)
    assert ids(w) == []


def test_a_gap_in_what_the_hub_saw_is_not_evidence():
    """MUTATION: drop the GAP_S test: the four busy minutes before the gap then count towards the limit."""
    w = hw.HostWatch()
    t, read = drive(w, 1700, 4.5)
    drive(w, 1700, 3, start=t + 3600, read=read + 1700 * 3600)
    assert ids(w) == []


def test_the_warning_stands_until_the_print_ends():
    w = hw.HostWatch()
    t, read = drive(w, 1700, 7)
    t, read = drive(w, 200, 10, start=t, read=read)
    assert ids(w) == [hw.STRAIN_PREFIX]
    w.observe(objs(state="complete", read=read), t + 5)
    assert ids(w) == []


# ------------------------------------------------------------------------------------------------ freezes
@pytest.mark.parametrize("later,warned", [
    ({"slow_gc_count": 3, "freeze_count": 3, "full_gc_last": 0.6}, True),       # they repeat
    ({"slow_gc_count": 1, "freeze_count": 1, "full_gc_last": 1.1}, True),       # one already near what stops it
    ({"freeze_count": 5}, True),
    ({"slow_gc_count": 1, "freeze_count": 2, "full_gc_last": 0.6}, False),
])
def test_freezes_that_repeat_or_grow_are_warned_about(later, warned):
    w = hw.HostWatch()
    w.observe(objs(guard={}), 0)
    w.observe(objs(clock=700, guard=later), 100)
    assert ids(w) == ([hw.STRAIN_PREFIX] if warned else [])


def test_freezes_from_an_earlier_print_do_not_count_against_this_one():
    """The printer counts since Klipper started. MUTATION: `_base` of zeros."""
    w = hw.HostWatch()
    w.observe(objs(guard={"slow_gc_count": 9, "freeze_count": 9, "full_gc_last": 1.6}), 0)
    w.observe(objs(clock=700, guard={"slow_gc_count": 9, "freeze_count": 9, "full_gc_last": 1.6}), 100)
    assert ids(w) == []


# ------------------------------------------------------------------------------------------------ the failed scan
def test_a_failed_scan_is_remembered_until_a_restart_even_if_the_error_is_cleared():
    w = hw.HostWatch()
    w.observe(objs(state="error", message=SCAN_ERROR, read=900), 0)
    w.observe(objs(state="standby", read=950), 5)
    assert ids(w) == [hw.SCAN_ALERT_ID]
    w.observe(objs(state="standby", read=10), 10)          # the board's counter fell: Klipper restarted, notice missed
    assert ids(w) == []


def test_the_error_still_held_from_before_the_restart_is_not_a_new_failure():
    """MUTATION: drop `_old_state`: the ten seconds of old state after a restart raise it again, for ever."""
    w = hw.HostWatch()
    failed = objs(state="error", message=SCAN_ERROR)
    w.observe(failed, 0)
    w.restarted()
    w.observe(failed, 1)
    assert ids(w) == []
    w.observe(objs(state="standby"), 11)
    w.observe(failed, 300)
    assert ids(w) == [hw.SCAN_ALERT_ID]


def test_the_printers_own_proof_ends_it_and_the_next_scan_does_not_bring_it_back():
    w = hw.HostWatch()
    w.observe(objs(state="error", message=SCAN_ERROR, guard={"streaming": True, "clients": 1}), 0)
    assert ids(w) == [hw.SCAN_ALERT_ID]
    w.observe(objs(state="error", message=SCAN_ERROR, guard={}), 5)
    assert ids(w) == []
    w.observe(objs(guard={"streaming": True, "clients": 1}), 60)      # the next print's own scan
    assert ids(w) == []


def test_a_scan_run_by_hand_reports_only_in_the_console():
    w = hw.HostWatch()
    w.console("// probe_eddy_current: calibrating")
    w.console("!! Move out of range")
    assert not w.scan_failed
    w.console("!! " + SCAN_ERROR)
    assert w.scan_failed


@pytest.mark.parametrize("guard", [None, {}, {"streaming": False}, {"streaming": None, "clients": 0}, {"streaming": True, "clients": 0}])
def test_only_a_clear_answer_is_proof(guard):
    assert not hw.sensor_stopped(guard)


# ------------------------------------------------------------------------------------------------ through the real driver
class Eddy(FakeSV08):
    def __init__(self):
        super().__init__({"warm.gcode": START_65 + BODY + END})
        self.objects["print_stats"] = {"state": "error", "filename": "warm.gcode", "message": SCAN_ERROR, "info": {}}
        self.names = ["print_stats", "virtual_sdcard", "toolhead", "heater_bed", "webhooks", "extruder",
                      "probe_eddy_current eddy", hw.SENSOR_MCU]
        self.logs = {"klippy.log": b"now", "klippy.log.1": b"earlier", "klippy.log.2026-01-01_00-00-00": b"april"}

    def app(self):
        inner = super().app()
        a = web.Application()

        async def listed(_r):
            return web.json_response({"result": {"objects": self.names}})

        async def logs(_r):
            when = {"klippy.log": 30, "klippy.log.1": 20, "klippy.log.2026-01-01_00-00-00": 1, "moonraker.log": 40}
            return web.json_response({"result": [{"path": k, "modified": v, "size": 1} for k, v in when.items()]})

        async def one(r):
            return web.Response(body=self.logs[r.match_info["n"]])
        a.router.add_get("/printer/objects/list", listed)
        a.router.add_get("/server/files/list", logs)
        a.router.add_get("/server/files/logs/{n}", one)
        for r in inner.router.routes():
            if r.method != "HEAD" and r.resource.canonical != "/printer/objects/list":
                a.router.add_route(r.method, r.resource.canonical, r.handler)
        return a


@pytest.fixture
async def eddy(isolated_dirs):
    fp = Eddy()
    drv, srv = await driver_for(fp)
    drv._caps |= {"gcode_console"}
    yield fp, drv, Executor(lambda pid: drv, AuditLog())
    await drv.close()
    await srv.close()


async def ask(ex, drv, action="start", args=None):
    drv._state_at = 0
    body = {"action": action, "args": args or {"file": "warm.gcode"}, "expect_state": await drv.current_state()}
    r = await ex.execute("sv08-max", body)
    if r.status == 428:
        r = await ex.execute("sv08-max", {**body, "confirm_token": r.body["confirm_token"]})
    return r


@pytest.mark.parametrize("action,args", [("start", {"file": "warm.gcode"}),
                                         ("gcode", {"line": "SDCARD_PRINT_FILE FILENAME=warm.gcode"})])
async def test_no_print_starts_after_a_failed_scan_until_the_printer_is_restarted(eddy, action, args):
    """MUTATION: remove the `start_refusal` check from the executor."""
    fp, drv, ex = eddy
    r = await ask(ex, drv, action, args)
    assert r.status == 422 and r.body["error"] == "needs_restart" and "Restart the printer" in r.body["fix"]
    assert fp.started == [] and fp.scripts == []
    fp.objects["print_stats"] = {"state": "standby", "filename": "", "message": "", "info": {}}
    assert (await ask(ex, drv, action, args)).status == 422, "clearing the error is not a restart"
    drv._host.restarted()
    assert (await ask(ex, drv, action, args)).status == 200


async def test_the_printer_itself_saying_the_sensor_stopped_lets_the_print_start(eddy):
    fp, drv, ex = eddy
    fp.objects[hw.GUARD] = {**OFF, "streaming": True, "clients": 1}
    assert (await ask(ex, drv)).status == 422
    fp.objects[hw.GUARD] = OFF
    assert (await ask(ex, drv)).status == 200 and fp.started == ["warm.gcode"]


async def test_a_printer_without_this_sensor_is_not_judged_by_it(eddy):
    fp, drv, ex = eddy
    drv._objects_list.discard("probe_eddy_current eddy")
    assert hw.SENSOR_MCU not in drv._wanted()
    assert (await ask(ex, drv)).status == 200


async def test_the_restart_can_always_be_sent(eddy):
    fp, drv, ex = eddy
    assert (await ask(ex, drv, "gcode", {"line": "FIRMWARE_RESTART"})).status == 200


async def test_the_status_carries_the_alert_and_home_offers_the_restart(eddy):
    fp, drv, _ex = eddy
    drv._state_at = 0
    p = await drv.status()
    a = next(x for x in p["alerts"] if x["id"] == hw.SCAN_ALERT_ID)
    [card] = overview.cards_for({**p, "id": "sv08-max", "name": "SV08 Max", "alerts": [a]})
    assert card["kind"] == "needs_restart" and card["buttons"][0]["action"] == "restart"
    assert "bed scan failed" in card["body"]


# ------------------------------------------------------------------------------------------------ told once
async def test_the_phone_is_told_once_per_print(tmp_path):
    """MUTATION: remove `_host_strain` from `announce_conditions`."""
    state = HubState(path=tmp_path / "hs.json")
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    sender = FakeSender(state)
    notices = PrintNotices(state, sender)
    p = {"id": "sv08-max", "name": "SV08 Max", "state": "printing", "job": {"file": "a.gcode"},
         "alerts": [{"id": hw.STRAIN_PREFIX, "at": "2026-01-02T01:00:00Z", "level": "warn", "text": hw.SENSOR_TEXT}]}
    t = time.time()
    for k in range(20):
        await notices.announce_conditions(p, now=t + k * 5)
    # The hub restarts mid-print: the watch starts afresh, then works the same thing out again.
    await notices.announce_conditions({**p, "alerts": []}, now=t + 200)
    await notices.announce_conditions(p, now=t + 500)
    told = [a for a in sender.alerts if a["event"] == "host_strain"]
    assert len(told) == 1 and "bed sensor is still running" in told[0]["body"]
    # The print ends; the next one with the same trouble is news again.
    await notices.announce_conditions({**p, "state": "complete", "alerts": []}, now=t + 600)
    await notices.announce_conditions(p, now=t + 900)
    assert len([a for a in sender.alerts if a["event"] == "host_strain"]) == 2


def test_the_prefix_is_one_spelling():
    assert STRAIN_CONDITION_PREFIX == hw.STRAIN_PREFIX


# ------------------------------------------------------------------------------------------------ the real reason
def test_a_max_duration_shutdown_is_said_in_plain_words():
    said = si.plain_cause(MAX_DURATION)
    assert "froze for a moment" in said and "without saying why" not in said
    assert si.auto_block_for_reason(MAX_DURATION) is None, "the bed is still reheated by itself after this one"
    assert "bed scan failed" in si.plain_cause(SCAN_ERROR)


async def _served(tmp_path, raw):
    """A printer dict as the recorder gets it: through the manager, whose merge serves alerts without `detail`."""
    mgr = await _manager(tmp_path, None, state_name="error")
    drv = mgr.drivers["sv08-max"]
    plain = drv.status

    async def status():
        return {**await plain(), "alerts": [{"id": "klippy-shutdown", "at": "x", "level": "error",
                                             "text": si.klippy_fault_text(raw), "detail": raw}]}
    drv.status = status
    p = await mgr.printer("sv08-max")
    mgr.store.close()
    return p


async def test_the_incident_is_given_klippers_own_words_through_the_real_manager(tmp_path):
    """THE FAULT ITSELF: the merge used to drop them. MUTATION: remove `klipper_message` from the manager."""
    p = await _served(tmp_path, MAX_DURATION)
    assert all("detail" not in a for a in p["alerts"]), "if the merge starts serving detail, this test needs rethinking"
    inc = ShutdownIncidents(root=tmp_path / "i")
    opened = await inc.observe(p, "printing")
    assert opened["klipper_text"] == MAX_DURATION and "froze for a moment" in opened["message"]


async def test_a_heater_fault_is_judged_by_the_printers_words_not_ours(tmp_path):
    """A heater fault with no plain sentence says nothing about a heater in OURS, so it would have been reheated."""
    raw = "Heater bed pid runaway"
    p = await _served(tmp_path, raw)
    assert "heater" not in si.plain_cause(raw) and p["klipper_message"] == raw
    assert "fire risk" in si.auto_block_for_reason(p["klipper_message"])


@pytest.mark.parametrize("raw,why", [
    ("MCU 'mcu' shutdown: Thermocouple reader fault", "fire risk"),
    ("MAX31865 rtd fault", "fire risk"),
    ("Shutdown due to webhooks request", "emergency stop"),         # the stop button on the printer's screen or web page
    ("Shutdown due to M112 command", "emergency stop"),
])
def test_never_restarted_by_itself_after_these(raw, why):
    """MUTATION: take the word out of NO_AUTO_HEATER / NO_AUTO_ESTOP."""
    assert why in si.auto_block_for_reason(raw)


# ------------------------------------------------------------------------------------------------ the logs
async def test_the_log_before_this_one_is_found_and_copied(eddy, tmp_path):
    _fp, drv, _ex = eddy
    got = await drv.save_previous_log(tmp_path / "p.log", 1000)
    assert got["name"] == "klippy.log.1" and (tmp_path / "p.log").read_bytes() == b"earlier"


@pytest.mark.parametrize("name", ["klippy.log.", "klippy.log.1/../../x", "klippy.log.1.gz/..", "printer.cfg"])
async def test_no_other_file_can_be_asked_for(eddy, tmp_path, name):
    from printerpilot_hub.drivers.base import BadArgs
    with pytest.raises(BadArgs):
        await eddy[1].save_log(name, tmp_path / "x", 10)


def _incidents(tmp_path, clock):
    async def log(_pid, dest, _cap):
        dest.write_bytes(b"now")
        return {"bytes": 3, "truncated": False}

    async def previous(_pid, dest, _cap):
        dest.write_bytes(b"earlier")
        return {"name": "klippy.log.1", "bytes": 7, "truncated": False}
    return ShutdownIncidents(root=tmp_path / "i", clock=lambda: clock[0], save_log=log, save_previous=previous)


def failed_print(**kw):
    return {"id": "sv08-max", "name": "SV08 Max", "family": "moonraker", "state": "error", "online": True,
            "alerts": [{"id": "print-error", "level": "error", "text": "x"}], **kw}


async def test_a_failed_start_keeps_both_logs_and_raises_no_emergency(tmp_path):
    """MUTATION: remove the `_keep_failed_print` branch."""
    inc = _incidents(tmp_path, [1_798_000_000.0])
    assert await inc.observe(failed_print(), "printing") is None
    await inc.drain()
    assert await inc.observe(failed_print(), "error") is None, "the same failure is kept once"
    await inc.drain()
    [d] = (tmp_path / "i").iterdir()
    assert d.name.endswith(si.FAILED_SUFFIX)
    assert (d / "klippy.log").read_bytes() == b"now" and (d / "klippy.previous.log").read_bytes() == b"earlier"
    assert inc.alerts_for("sv08-max") == []
    assert _incidents(tmp_path, [1_798_000_100.0]).incident("sv08-max") is None, "a hub restart must not open it"


async def test_a_shutdown_keeps_both_logs(tmp_path):
    inc = _incidents(tmp_path, [1_798_000_000.0])
    p = failed_print(alerts=[{"id": "klippy-shutdown", "level": "error", "text": "x"}], klipper_message=MAX_DURATION)
    assert await inc.observe(p, "printing")
    await inc.drain()
    [d] = [x for x in (tmp_path / "i").iterdir() if x.is_dir()]
    assert (d / "klippy.previous.log").exists() and not d.name.endswith(si.FAILED_SUFFIX)


async def test_only_old_failed_starts_of_this_printer_are_tidied_away(tmp_path):
    """MUTATION: drop the name check and another printer's folder, or a real shutdown's, goes with them."""
    clock = [1_798_000_000.0]
    inc = _incidents(tmp_path, clock)
    keep = [tmp_path / "i" / n for n in ("sv08-max-20260101T000000Z", "sv08-max-2-20260101T000000Z" + si.FAILED_SUFFIX)]
    for k in keep:
        k.mkdir(parents=True)
    for _ in range(si.FAILED_KEEP + 3):
        clock[0] += 60
        await inc.observe(failed_print(), "printing")
        await inc.drain()
    assert all(k.exists() for k in keep)
    assert len(list((tmp_path / "i").iterdir())) == si.FAILED_KEEP + 2
