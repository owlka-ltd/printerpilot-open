"""A Klipper `shutdown` / `error` is a FAULT NOW, in plain words, from Klipper's CURRENT message.

The U1 read "Idle, online" while Klipper was shut down on `Sensor 'heater_bed' temperature -45.257 not in range`,
and its alert list led with a ten-day-old MCU message. Shared Klipper path, so the SV08 is covered here too.
"""
from __future__ import annotations

import asyncio

from printerpilot_hub import shutdown_incident as si
from printerpilot_hub.drivers import moonraker
from printerpilot_hub.drivers.moonraker import parse_status

BED = "Sensor 'heater_bed' temperature -45.257 not in range -10.000:110.000"
OLD = '{"coded": "0003-0522-0005-0008", "oneshot": 0, "msg":"Lost communication with MCU \'e3\'"}'


def st(print_state="standby", wh_state="shutdown", msg=OLD):
    return {"print_stats": {"state": print_state, "filename": "x.gcode"},
            "webhooks": {"state": wh_state, "state_message": msg}}


def test_bed_sensor_reading_is_said_in_plain_english():
    """MUTANT: drop the sensor branch from `plain_cause` (falls to the unknown sentence)."""
    t = si.klippy_fault_text(BED)
    assert t.startswith("Shut down: the bed's temperature sensor reads -45 °C")
    assert "loose bed-sensor plug" in t
    assert "nozzle 2" in si.plain_cause("Sensor 'extruder1' temperature 900.0 not in range 0:400")


def test_the_current_message_beats_a_stale_cached_one():
    """MUTANT: ignore `klippy_message` in parse_status."""
    out = parse_status(st(), printer_id="u1", klippy_message=BED)
    assert out["state"] == "error"
    assert "bed's temperature sensor" in out["alerts"][0]["text"] and "toolhead" not in out["alerts"][0]["text"]
    assert out["alerts"][0]["detail"] == BED


def test_shutdown_after_a_finished_print_is_not_idle():
    """MUTANT: restore the `state = "idle"` calm branch."""
    out = parse_status(st("complete"), printer_id="u1", klippy_message=BED)
    assert out["state"] == "error" and out["alerts"][0]["level"] == "error"


def test_standby_and_error_klippy_are_faults_too():
    for ps in ("standby", "complete", "printing"):
        for k in ("shutdown", "error"):
            assert parse_status(st(ps, k, BED), printer_id="sv08-max")["state"] == "error"
    assert parse_status(st("standby", "ready", "Printer is ready"), printer_id="u1")["state"] == "idle"


def test_a_finished_print_still_opens_no_incident():
    async def run():
        inc = si.ShutdownIncidents(root=__import__("pathlib").Path("/nonexistent-incident-root"))
        p = {"id": "u1", "name": "U1", "family": "moonraker", "online": True,
             **parse_status(st("complete"), printer_id="u1", klippy_message=BED)}
        return await inc.observe(p, "complete")
    assert asyncio.run(run()) is None


class FakeDriver(moonraker.MoonrakerDriver):
    def __init__(self, info):
        self._klippy = "ready"
        self._state = {"webhooks": {"state": "ready", "state_message": "Printer is ready"}}
        self._info = info

    async def _get(self, path, **params):
        assert path == "/printer/info"
        return self._info


def test_driver_reads_the_live_message_and_repairs_a_missed_notice():
    """MUTANT: return None unconditionally from `_klippy_now`."""
    d = FakeDriver({"state": "shutdown", "state_message": BED})
    d._state["webhooks"] = {"state": "shutdown", "state_message": OLD}
    assert asyncio.run(d._klippy_now()) == BED and d._klippy == "shutdown"
    ok = FakeDriver({"state": "ready", "state_message": "Printer is ready"})
    assert asyncio.run(ok._klippy_now()) is None          # nothing wrong: no extra request
