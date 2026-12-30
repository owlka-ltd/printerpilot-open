"""The Sovol clog check miscounts skipped objects, and `UPDATE_DELAYED_GCODE ... DURATION=0` does NOT hold on the SV08: Sovol's own code re-arms it
every few seconds. What holds: `SET_GCODE_VARIABLE MACRO=variables VARIABLE=is_manual_feeding VALUE=True`, which every tick of the check refuses to
run under. So the hub keeps that flag True while a print has skipped objects, however it was resumed, and puts it back to False when the print is
over. Only on a printer whose OWN config has the check AND the variable. Nothing is ever sent to a real printer here: a fake Moonraker.
"""
from __future__ import annotations

import pytest

from printerpilot_hub.drivers import moonraker
from test_a_pause_says_why_in_plain_english import FakeKlipper, klipper, poll, close

ON = "SET_GCODE_VARIABLE MACRO=variables VARIABLE=is_manual_feeding VALUE=True"
OFF = "SET_GCODE_VARIABLE MACRO=variables VARIABLE=is_manual_feeding VALUE=False"


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(moonraker, "CLOG_FLAG_READ_EVERY_S", 0.0)
    monkeypatch.setattr(moonraker, "CLOG_REAPPLY_GRACE_S", 0.0)
    monkeypatch.setattr(moonraker, "CLOG_ALLOW_RETRY_S", 0.0)


async def test_skipping_an_object_stops_the_clog_check_in_the_same_request(monkeypatch):
    """MUTATION: return `lines` unchanged for exclude_object in `_with_clog_check_off` and the second line is missing."""
    fk, d, srv = await klipper([], clog_check=True)
    monkeypatch.setattr(d, "_require_capability", lambda a: None)
    try:
        await d.send("exclude_object", {"names": ["D1", "D2"]})
        assert fk.scripts == ["EXCLUDE_OBJECT NAME=D1\nEXCLUDE_OBJECT NAME=D2\n" + ON]
    finally:
        await close(d, srv)


async def test_the_delayed_gcode_cancel_that_does_not_hold_is_never_sent(monkeypatch):
    fk, d, srv = await klipper([], skipped=["D1"], clog_check=True)
    monkeypatch.setattr(d, "_require_capability", lambda a: None)
    try:
        await d.send("exclude_object", {"names": ["D2"]})
        await d.send("resume", {})
        await poll(d)
        assert not any("UPDATE_DELAYED_GCODE" in s for s in fk.scripts)
    finally:
        await close(d, srv)


async def test_a_printer_without_the_check_or_without_the_variable_gets_nothing_extra(monkeypatch):
    """MUTATION: make `has_clog_check` ignore the variable (or the section) and these go red."""
    fk, d, srv = await klipper([], skipped=["D1"], clog_check=False)
    monkeypatch.setattr(d, "_require_capability", lambda a: None)
    try:
        await d.send("exclude_object", {"names": ["D1"]})
        await d.send("resume", {})
        fk.state = "paused"; await poll(d); fk.state = "printing"; await poll(d); fk.state = "complete"; await poll(d)
        assert fk.scripts == ["EXCLUDE_OBJECT NAME=D1", "RESUME"]
    finally:
        await close(d, srv)
    fk, d, srv = await klipper([], skipped=["D1"], clog_check=True)
    monkeypatch.setattr(d, "_require_capability", lambda a: None)
    try:
        d._config_cache = (__import__("time").monotonic(), {"delayed_gcode check_nozzle_clog": {}, "gcode_macro variables": {}})
        await d.send("resume", {})
        await poll(d)
        assert fk.scripts == ["RESUME"]
    finally:
        await close(d, srv)


async def test_a_resume_of_a_print_with_skipped_objects_stops_the_check_straight_after(monkeypatch):
    """MUTATION: drop the `resume` branch in `_with_clog_check_off` and the script is a bare RESUME."""
    fk, d, srv = await klipper([], skipped=["D1", "D2"], clog_check=True)
    monkeypatch.setattr(d, "_require_capability", lambda a: None)
    try:
        await d.send("resume", {})
        assert fk.scripts == ["RESUME\n" + ON]
    finally:
        await close(d, srv)


async def test_a_resume_of_a_print_with_nothing_skipped_is_left_alone(monkeypatch):
    """MUTATION: drop the `skipped` test and every ordinary resume loses its clog check."""
    fk, d, srv = await klipper([], skipped=[], clog_check=True)
    monkeypatch.setattr(d, "_require_capability", lambda a: None)
    try:
        await d.send("resume", {})
        assert fk.scripts == ["RESUME"]
    finally:
        await close(d, srv)


async def test_a_flag_that_reads_false_during_a_print_with_skipped_objects_is_set_again_and_noted():
    """Any resume (screen, Mainsail) or anything else that clears it. MUTATION: remove `_guard_clog_check` from status and nothing is sent."""
    fk, d, srv = await klipper([], skipped=["D1"], clog_check=True)
    try:
        fk.flag = False
        p = await poll(d)
        assert fk.scripts == [ON]
        (note,) = [a for a in p["alerts"] if a["id"].startswith("clog-check-off-")]
        assert note["level"] == "info" and "stopped it again" in note["text"]
        p = await poll(d)
        assert fk.scripts == [ON] and any(a["id"] == note["id"] for a in p["alerts"])     # flag reads True now: nothing more, note stands
        fk.flag = False                                                                  # something cleared it again
        await poll(d)
        assert fk.scripts == [ON, ON]
    finally:
        await close(d, srv)


async def test_a_flag_that_is_already_true_is_not_touched():
    """MUTATION: drop the `is False` test (treat None/True as unset) and a set flag is re-sent every read."""
    fk, d, srv = await klipper([], skipped=["D1"], clog_check=True)
    try:
        fk.flag = True
        await poll(d); await poll(d)
        assert fk.scripts == []
    finally:
        await close(d, srv)


async def test_the_stop_is_not_resent_more_often_than_the_grace(monkeypatch):
    """MUTATION: drop the grace test and a flag that keeps reading False is hammered every read."""
    monkeypatch.setattr(moonraker, "CLOG_REAPPLY_GRACE_S", 3600.0)
    fk, d, srv = await klipper([], skipped=["D1"], clog_check=True)
    try:
        fk.flag = False
        await poll(d)
        fk.flag = False
        await poll(d)
        assert fk.scripts == [ON]
    finally:
        await close(d, srv)


async def test_an_unreadable_flag_sends_nothing(monkeypatch):
    fk, d, srv = await klipper([], skipped=["D1"], clog_check=True)
    try:
        async def none(): return None
        monkeypatch.setattr(d, "_clog_flag", none)
        await poll(d)
        assert fk.scripts == []
    finally:
        await close(d, srv)


async def test_the_flag_is_put_back_when_the_print_ends_and_only_once():
    """The next print must have its clog check. MUTATION: remove the `elif self._clog_touched` branch and the flag stays True for ever."""
    fk, d, srv = await klipper([], skipped=["D1"], clog_check=True)
    try:
        fk.flag = True
        await poll(d)                       # relied on
        fk.state = "complete"
        await poll(d)
        assert fk.scripts == [OFF] and fk.flag is False
        await poll(d)
        assert fk.scripts == [OFF]          # once
    finally:
        await close(d, srv)


async def test_a_new_print_with_nothing_skipped_gets_its_check_back_too(monkeypatch):
    monkeypatch.setattr(moonraker, "EXCLUSION_TTL_S", 0.0)
    """A cancel followed at once by a new print, with no idle read between. MUTATION: drop the `skipped > 0` split and the new print runs unchecked."""
    fk, d, srv = await klipper([], skipped=["D1"], clog_check=True)
    try:
        fk.flag = True
        await poll(d)
        fk.skipped = []
        await poll(d)
        assert fk.scripts == []                 # still "printing": the put-back waits for a real end
        fk.state = "complete"
        await poll(d)
        assert fk.scripts == [OFF]
    finally:
        await close(d, srv)


async def test_a_print_that_never_had_a_skip_is_never_touched():
    fk, d, srv = await klipper([], skipped=[], clog_check=True)
    try:
        await poll(d); fk.state = "complete"; await poll(d)
        assert fk.scripts == []
    finally:
        await close(d, srv)


async def test_a_failed_put_back_is_retried_next_read(monkeypatch):
    fk, d, srv = await klipper([], skipped=["D1"], clog_check=True)
    try:
        fk.flag = True
        await poll(d)
        fk.state = "complete"
        real = d._send_flag
        async def fail(script): return False
        monkeypatch.setattr(d, "_send_flag", fail)
        await poll(d)
        assert d._clog_touched is True
        monkeypatch.setattr(d, "_send_flag", real)
        await poll(d)
        assert fk.scripts == [OFF]
    finally:
        await close(d, srv)


async def test_a_flag_the_printer_does_not_report_is_not_guessed_at():
    """MUTATION: coerce the reading with `bool(v)` in `_clog_flag` and a missing value is read as False and the stop is sent."""
    fk, d, srv = await klipper([], skipped=["D1"], clog_check=True)
    try:
        fk.flag = None
        await poll(d)
        assert fk.scripts == []
    finally:
        await close(d, srv)


async def test_the_stopped_again_note_does_not_outlive_the_print(monkeypatch):
    """MUTATION: remove the `if not active: self._clog_note = None` line and the note rides on a finished print."""
    fk, d, srv = await klipper([], skipped=["D1"], clog_check=True)
    try:
        fk.flag = False
        p = await poll(d)
        assert any(a["id"].startswith("clog-check-off-") for a in p["alerts"])
        async def fail(script): return False
        monkeypatch.setattr(d, "_send_flag", fail)         # so the put-back branch cannot clear it for us
        fk.state = "complete"
        p = await poll(d)
        assert not any(a["id"].startswith("clog-check-off-") for a in p["alerts"])
    finally:
        await close(d, srv)


# ---- the REAL rate limits (the autouse fixture above zeroes them for the behaviour tests; these put the real values back) ----
import time as _real_time


class Clock:
    """The driver's `time` module with a clock the test moves. Everything else is the real thing."""
    def __init__(self): self.now = 1000.0
    def monotonic(self): return self.now
    def __getattr__(self, n): return getattr(_real_time, n)


async def test_the_real_limits_one_read_and_one_resend_per_window(monkeypatch):
    """MUTATION: remove the `CLOG_FLAG_READ_EVERY_S` test (the flag is read on every status call) or the `CLOG_REAPPLY_GRACE_S` test
    (a flag that keeps reading False is re-sent on every read) and this goes red."""
    monkeypatch.setattr(moonraker, "CLOG_FLAG_READ_EVERY_S", 5.0)
    monkeypatch.setattr(moonraker, "CLOG_REAPPLY_GRACE_S", 20.0)
    clock = Clock()
    monkeypatch.setattr(moonraker, "time", clock)
    fk, d, srv = await klipper([], skipped=["D1"], clog_check=True)
    reads = []
    real = d._clog_flag
    async def counting():
        reads.append(clock.now)
        return await real()
    monkeypatch.setattr(d, "_clog_flag", counting)
    try:
        fk.flag = False
        for _ in range(10):                       # ten status calls inside one second
            fk.flag = False
            await poll(d)
        assert len(reads) == 1 and fk.scripts == [ON]
        clock.now += 6                            # past the read window, inside the re-send grace
        fk.flag = False
        await poll(d)
        assert len(reads) == 2 and fk.scripts == [ON]
        clock.now += 20                           # past both
        fk.flag = False
        await poll(d)
        assert len(reads) == 3 and fk.scripts == [ON, ON]
    finally:
        await close(d, srv)


async def test_a_put_back_that_keeps_failing_is_tried_once_per_window_not_every_read(monkeypatch):
    """A printer in an error state refuses the POST. MUTATION: remove the `_clog_allow_at` test and it is retried on every status read."""
    monkeypatch.setattr(moonraker, "CLOG_FLAG_READ_EVERY_S", 5.0)
    monkeypatch.setattr(moonraker, "CLOG_ALLOW_RETRY_S", 5.0)
    clock = Clock()
    monkeypatch.setattr(moonraker, "time", clock)
    fk, d, srv = await klipper([], skipped=["D1"], clog_check=True)
    try:
        fk.flag = True
        await poll(d)
        fk.state = "complete"
        tries = []
        async def fail(script):
            tries.append(script)
            return False
        monkeypatch.setattr(d, "_send_flag", fail)
        for _ in range(10):
            await poll(d)
        assert tries == [OFF]
        clock.now += 6
        await poll(d)
        assert tries == [OFF, OFF]
    finally:
        await close(d, srv)


# ----: Klipper shutdown made the put-back fire every 5 s (250+ refused sends). ----
def _clog_ready(d):
    d._config_cache = (__import__("time").monotonic(), {"delayed_gcode check_nozzle_clog": {}, "gcode_macro variables": {"variable_is_manual_feeding": "False"}})


async def test_nothing_is_sent_while_klipper_is_not_ready(monkeypatch):
    """MUTATION: drop the `klippy_ready()` line in `_guard_clog_check` and the OFF is sent into a shutdown."""
    fk, d, srv = await klipper([], skipped=["D1"], clog_check=True)
    try:
        await poll(d)
        for st in ("shutdown", "error", "startup"):
            fk.wh, fk.state = st, "complete"
            for _ in range(4):
                await poll(d)
        fk.state = "paused"
        for _ in range(4):
            await poll(d)
        assert OFF not in fk.scripts
    finally:
        await close(d, srv)


async def test_paused_never_puts_the_flag_back(monkeypatch):
    """MUTATION: widen the print_stats check to include "paused" and OFF goes out mid-pause."""
    monkeypatch.setattr(moonraker, "EXCLUSION_TTL_S", 0.0)
    fk, d, srv = await klipper([], skipped=["D1"], clog_check=True)
    try:
        await poll(d)
        fk.skipped = []
        fk.state = "paused"
        for _ in range(3):
            await poll(d)
        assert OFF not in fk.scripts
    finally:
        await close(d, srv)


async def test_a_failing_put_back_backs_off_and_gives_up_after_three(monkeypatch):
    """MUTATION: remove the CLOG_ALLOW_RETRY_S / MAX_TRIES logic and it fires on every poll."""
    monkeypatch.setattr(moonraker, "CLOG_ALLOW_RETRY_S", 0.0)
    fk, d, srv = await klipper([], skipped=["D1"], clog_check=True)
    try:
        await poll(d)
        async def refuse(script): fk.scripts.append(script); return False
        monkeypatch.setattr(d, "_send_flag", refuse)
        fk.skipped, fk.state = [], "complete"
        for _ in range(8):
            await poll(d)
        assert fk.scripts.count(OFF) == 3
    finally:
        await close(d, srv)


async def test_backoff_waits_ten_minutes_between_tries(monkeypatch):
    monkeypatch.setattr(moonraker, "CLOG_ALLOW_RETRY_S", 600.0)
    fk, d, srv = await klipper([], skipped=["D1"], clog_check=True)
    try:
        await poll(d)
        async def refuse(script): fk.scripts.append(script); return False
        monkeypatch.setattr(d, "_send_flag", refuse)
        fk.skipped, fk.state = [], "complete"
        for _ in range(8):
            await poll(d)
        assert fk.scripts.count(OFF) == 1
    finally:
        await close(d, srv)


async def test_a_hold_file_stops_every_post(monkeypatch, tmp_path):
    """MUTATION: delete the held() check in `_post` / the guard and sends go through."""
    monkeypatch.setenv("PRINTERPILOT_CONFIG_DIR", str(tmp_path))
    (tmp_path / "printer_hold").mkdir()
    (tmp_path / "printer_hold" / "sv08-max").write_text("recovery")
    fk, d, srv = await klipper([], skipped=["D1"], clog_check=True)
    try:
        await poll(d)
        fk.skipped, fk.state = [], "complete"
        await poll(d); await poll(d)
        with pytest.raises(moonraker.DriverError):
            await d._post("/printer/gcode/script", {"script": "M117 x"})
        assert fk.scripts == []
    finally:
        await close(d, srv)
