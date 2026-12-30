"""AUTOMATIC RECOVERY after a printer shuts itself down mid-print, or while the hub holds its bed warm (a held bed counts).

*"As soon as a print fails you should restart the printer and heat the bed. if that had happened automatically the bed would
have been sitting at >60C the whole time."* And the rate limit: *"if a failure happened some time ago and it happens again then
restart and reheat the bed. fast regular failures are probably more dangerous than occasional ones."*

Driven through the REAL Moonraker driver and the REAL executor against a fake Klipper (the harness of
`test_a_printer_that_stops_itself_is_urgent`). Nothing here reaches a real printer, phone or mailbox.

Every test names the MUTATION that must turn it red.
"""
from __future__ import annotations

import pytest
from aiohttp import web

from printerpilot_hub import executor as ex_mod
from printerpilot_hub import shutdown_incident as si
from printerpilot_hub.shutdown_incident import ShutdownIncidents

from test_a_printer_that_stops_itself_is_urgent import Harness, Shutdownable, close, make_printer

FAN_TEXT = "MCU 'mcu' shutdown: Exception in Hotend_fan\nOnce the underlying issue is corrected, use FIRMWARE_RESTART"


class Recovering(Harness):
    """The harness, with automatic recovery switched on and the push-only note captured."""

    def __init__(self, fk, d, tmp_path, *, clock, on=True):
        super().__init__(fk, d, tmp_path, clock=clock)
        self.notes: list[tuple[str, str]] = []
        self.switch = [on]
        self.inc = ShutdownIncidents(
            execute=self.ex.execute, announce=self._announce, followup=self._followup,
            save_log=lambda pid, dest, cap: d.save_log("klippy.log", dest, cap),
            snapshot=lambda pid: d.incident_snapshot(), held=lambda pid: d.held(),
            clock=lambda: self.t[0], root=tmp_path / "incidents",
            auto_recover=lambda pid: self.switch[0], note=self._note)
        self.ex.on_sent = self.inc.note_command

    async def _note(self, p, inc, title, body):
        self.notes.append((title, body))


def instrument(fk: Shutdownable, text: str = FAN_TEXT) -> list[str]:
    """Make the fake say `text` when shut down, follow M140/M104 like a real Klipper, and log every request in order."""
    events: list[str] = []
    orig_query, orig_script, orig_log = fk.query, fk.script, fk.klippy_log

    async def query(r):
        resp = await orig_query(r)
        if fk.wh == "shutdown":
            import json
            body = json.loads(resp.body)
            body["result"]["status"]["webhooks"]["state_message"] = text
            return web.json_response(body)
        return resp

    async def script(r):
        line = (await r.json())["script"].strip()
        events.append("send " + line)
        resp = await orig_script(r)
        if line.startswith("SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET="):
            fk.bed_target = float(line.rsplit("=", 1)[1])
        return resp

    async def klippy_log(r):
        events.append("read klippy.log")
        return await orig_log(r)

    fk.query, fk.script, fk.klippy_log = query, script, klippy_log
    return events


async def rigged(tmp_path, text=FAN_TEXT, *, on=True, bed=65.0):
    fk = Shutdownable()
    events = instrument(fk, text)
    fk.bed_target = fk.bed_temp = bed
    # The fake's handlers were bound into its app at make_printer time, so build the app after instrumenting.
    fk2, d, srv = await make_printer_with(fk)
    h = Recovering(fk2, d, tmp_path, clock=[1_792_000_000.0], on=on)
    return h, events, d, srv


async def make_printer_with(fk):
    import aiohttp
    from aiohttp.test_utils import TestServer
    from printerpilot_hub.drivers.moonraker import MoonrakerDriver
    app = web.Application()
    app.router.add_get("/printer/objects/list", fk.objs)
    app.router.add_get("/printer/objects/query", fk.query)
    app.router.add_get("/server/gcode_store", fk.gstore)
    app.router.add_get("/server/webcams/list", fk.webcams)
    app.router.add_get("/server/files/logs/{name}", fk.klippy_log)
    app.router.add_get("/server/info", fk.info)
    app.router.add_get("/printer/info", fk.info)
    app.router.add_post("/printer/gcode/script", fk.script)
    srv = TestServer(app)
    await srv.start_server()
    d = MoonrakerDriver({"id": "sv08-max", "name": "SV08 Max", "family": "moonraker"}, f"127.0.0.1:{srv.port}", {})
    d._session = aiohttp.ClientSession()
    d._objects_list = {"print_stats", "webhooks", "heater_bed", "virtual_sdcard"}
    d._require_capability = lambda a: None
    return fk, d, srv


async def fail_mid_print(h):
    for _ in range(2):
        await h.tick()
    h.fk.shutdown()
    _, opened = await h.tick()
    return opened


BED65 = "send SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=65"
BED50 = "send SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=50"
BED45 = "send SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=45"


def restarts(events):
    return [e for e in events if e == "send FIRMWARE_RESTART"]


# ------------------------------------------------------------------------------------------------ the happy path
async def test_a_fan_shutdown_mid_print_is_restarted_and_the_bed_reheated_with_the_nozzle_cold(tmp_path):
    """MUTATION: skip `_recover` and nothing is sent (the night); send the restart before the evidence and `read
    klippy.log` comes second; reheat the nozzle and an M104 appears."""
    h, events, d, srv = await rigged(tmp_path)
    try:
        inc = await fail_mid_print(h)
        assert inc is not None and inc["auto_recovery"]["state"] in ("starting", "restarted")
        assert restarts(events) == ["send FIRMWARE_RESTART"], events
        assert events.index("read klippy.log") < events.index("send FIRMWARE_RESTART"), "evidence BEFORE the restart"
        assert "PrinterPilot is restarting it and setting the bed back to 65 C" in h.announced[0][1]["body"]
        h.fk.finish_restart()
        for _ in range(3):
            await h.tick()
        assert BED65 in events, events
        assert not any(e.startswith(("send M104", "send M109")) or "HEATER=extruder" in e for e in events), \
            "the nozzle stays cold"
        assert h.fk.bed_target == 65.0
        assert len(h.notes) == 1 and "restarted itself" in h.notes[0][0] and "nozzle is left cold" in h.notes[0][1]
        assert h.followups == [], "a recovery that worked is a push, not an alert"
        assert h.inc.holding("sv08-max")["bed"] == 65.0
        audit_rec = h.inc.incident("sv08-max")
        assert audit_rec["auto_recovery"]["state"] == "done"
    finally:
        await close(d, srv)


async def test_a_bed_under_50_is_raised_to_50(tmp_path):
    """MUTATION: drop the floor in `auto_bed` and the bed is held at 45 C."""
    h, events, d, srv = await rigged(tmp_path, bed=45.0)
    try:
        await fail_mid_print(h)
        h.fk.finish_restart()
        for _ in range(3):
            await h.tick()
        assert BED50 in events and BED45 not in events
    finally:
        await close(d, srv)


# ------------------------------------------------------------------------------------------------ exclusions
@pytest.mark.parametrize("text", [
    "MCU 'mcu' shutdown: Heater heater_bed not heating at expected rate",
    "Heater extruder not heating at expected rate",
    "MCU 'mcu' shutdown: ADC out of range",
    "Thermistor reading out of range on extruder",
    "verify_heater extruder: thermal runaway",
    "MCU 'mcu' shutdown: Emergency stop",
    "M112 issued",
    "",
])
async def test_a_heater_or_sensor_fault_or_an_emergency_stop_is_never_restarted(tmp_path, text):
    """MUTATION: empty NO_AUTO_HEATER / NO_AUTO_ESTOP, or let an unexplained stop through, and a faulty heater is reheated."""
    h, events, d, srv = await rigged(tmp_path, text)
    try:
        inc = await fail_mid_print(h)
        assert inc is not None and inc["auto_recovery"]["state"] == "not_attempted"
        assert restarts(events) == []
        assert "It was not restarted automatically" in h.announced[0][1]["body"]
    finally:
        await close(d, srv)


async def test_an_idle_printer_that_shuts_down_is_not_restarted(tmp_path):
    """MUTATION: open incidents from any state and an idle printer's boot-time shutdown is restarted."""
    h, events, d, srv = await rigged(tmp_path)
    try:
        h.fk.state = "standby"
        await h.tick(); await h.tick()
        h.fk.shutdown()
        _, opened = await h.tick()
        assert opened is None and restarts(events) == []
    finally:
        await close(d, srv)


async def test_switched_off_means_no_restart(tmp_path):
    h, events, d, srv = await rigged(tmp_path, on=False)
    try:
        inc = await fail_mid_print(h)
        assert inc["auto_recovery"]["state"] == "not_attempted" and restarts(events) == []
        assert "restart it and reheat the bed" in h.announced[0][1]["body"]
    finally:
        await close(d, srv)


# ------------------------------------------------------------------------------------------------ the rate limit
async def _recover_fully(h):
    h.fk.finish_restart()
    for _ in range(3):
        await h.tick()


async def test_two_failures_inside_15_minutes_give_up_and_alert(tmp_path):
    """MUTATION: drop the AUTO_RESTART_MIN_GAP_S check (or forget the restart time) and it restarts in a loop."""
    h, events, d, srv = await rigged(tmp_path)
    try:
        await fail_mid_print(h)
        await _recover_fully(h)
        assert len(restarts(events)) == 1
        h.fk.shutdown()                   # holding warm at 65 C, and it shuts down again five minutes later
        _, opened = await h.tick(advance=300)
        assert opened is not None, "a held printer that stops again is an incident, not an idle shutdown"
        assert opened["auto_recovery"]["state"] == "not_attempted"
        assert "already restarted itself" in opened["auto_recovery"]["reason"]
        assert len(restarts(events)) == 1, "never a second restart inside 15 minutes"
        assert "It was not restarted automatically" in h.announced[-1][1]["body"]
    finally:
        await close(d, srv)


async def test_a_failure_long_after_the_last_one_is_recovered_again(tmp_path):
    """An occasional failure is restarted again. MUTATION: make it once-per-print and the second never restarts."""
    h, events, d, srv = await rigged(tmp_path)
    try:
        await fail_mid_print(h)
        await _recover_fully(h)
        h.fk.shutdown()
        _, opened = await h.tick(advance=16 * 60)
        assert opened is not None and opened["auto_recovery"]["state"] in ("starting", "restarted")
        assert len(restarts(events)) == 2
    finally:
        await close(d, srv)


async def test_the_rate_limit_survives_a_hub_restart(tmp_path):
    """MUTATION: keep the last restart only in memory and a hub restart turns two quick failures into two restarts."""
    h, events, d, srv = await rigged(tmp_path)
    try:
        await fail_mid_print(h)
        await _recover_fully(h)
        fresh = ShutdownIncidents(execute=h.ex.execute, clock=lambda: h.t[0], root=tmp_path / "incidents",
                                  auto_recover=lambda pid: True)
        assert "sv08-max" in fresh._last_restart and fresh.holding("sv08-max") is not None
    finally:
        await close(d, srv)


# ------------------------------------------------------------------------------------------------ the hold
async def test_the_bed_is_re_asserted_for_days_and_released_when_a_person_changes_it(tmp_path):
    """MUTATION: never re-send and Klipper's idle_timeout turns the bed off after a day; ignore a changed target and the hub
    fights the person who switched the bed off."""
    h, events, d, srv = await rigged(tmp_path)
    try:
        await fail_mid_print(h)
        await _recover_fully(h)
        sent = events.count(BED65)
        await h.tick(advance=si.HOLD_REASSERT_S + 1)
        assert events.count(BED65) == sent + 1, "re-asserted before idle_timeout can fire"
        h.fk.bed_target = 0.0               # a person turned the bed off
        await h.tick(advance=si.HOLD_SETTLE_S + 1)
        assert h.inc.holding("sv08-max") is None
        await h.tick(advance=si.HOLD_REASSERT_S + 1)
        assert events.count(BED65) == sent + 1, "the hold never fights a person"
    finally:
        await close(d, srv)


# ------------------------------------------------------------------------------------------------ the executor door
def test_the_sanctioned_restart_is_exactly_one_firmware_restart_on_a_stopped_printer():
    """MUTATION: loosen any clause and RESTART, M112, a second line, a working printer or an HTTP caller gets through."""
    ok = ex_mod.auto_recovery_restart
    A = ex_mod.AUTO_RECOVERY
    assert ok(A, "gcode", ["FIRMWARE_RESTART"], "error")
    assert not ok(None, "gcode", ["FIRMWARE_RESTART"], "error")
    assert not ok("anything", "gcode", ["FIRMWARE_RESTART"], "error")
    assert not ok(A, "gcode", ["FIRMWARE_RESTART"], "idle")
    assert not ok(A, "gcode", ["FIRMWARE_RESTART"], "printing")
    assert not ok(A, "gcode", ["RESTART"], "error")
    assert not ok(A, "gcode", ["M112"], "error")
    assert not ok(A, "gcode", ["FIRMWARE_RESTART", "M104 S250"], "error")
    assert not ok(A, "temp", ["FIRMWARE_RESTART"], "error")


async def test_without_the_sanction_the_restart_still_needs_a_card(tmp_path):
    """The HTTP route never passes `sanctioned`. MUTATION: default it on and every app restart skips its card."""
    h, events, d, srv = await rigged(tmp_path, on=False)
    try:
        await fail_mid_print(h)
        res = await h.ex.execute("sv08-max", {"action": "gcode", "args": {"line": "FIRMWARE_RESTART"},
                                              "expect_state": "error"})
        assert res.status == 428 and restarts(events) == []
    finally:
        await close(d, srv)


# ------------------------------------------------------------------------------------------------ opt-in hold of a bed set by hand
async def _idle_rig(tmp_path, *, opted_in, bed):
    h, events, d, srv = await rigged(tmp_path, bed=bed)
    h.fk.state = "standby"          # idle, bed set by hand
    h.inc._bed_hold_opt_in = lambda pid: opted_in
    return h, events, d, srv


async def test_an_opted_in_idle_printer_keeps_a_bed_set_by_hand(tmp_path):
    """the SV08's bed was set to 65 C by hand for a week. MUTATION: drop `_adopt_manual_hold` and nothing ever re-sends
    it, so Klipper's idle_timeout turns it off after a day."""
    h, events, d, srv = await _idle_rig(tmp_path, opted_in=True, bed=65.0)
    try:
        await h.tick(); await h.tick()
        assert h.inc.holding("sv08-max")["bed"] == 65.0
        assert events.count(BED65) == 1, "re-sent at once, restarting Klipper's idle clock"
        await h.tick(advance=si.HOLD_REASSERT_S + 1)
        assert events.count(BED65) == 2
        assert not restarts(events) and not any("HEATER=extruder" in e for e in events)
        h.fk.bed_target = 0.0                       # a person turned it off: released, never re-adopted at 0
        await h.tick(advance=si.HOLD_SETTLE_S + 1)
        await h.tick(advance=si.HOLD_REASSERT_S + 1)
        assert h.inc.holding("sv08-max") is None and events.count(BED65) == 2
    finally:
        await close(d, srv)


@pytest.mark.parametrize("opted_in,bed", [(False, 65.0), (True, 45.0), (True, 0.0)])
async def test_no_hold_unless_opted_in_and_at_least_50(tmp_path, opted_in, bed):
    """MUTATION: drop the opt-in or the 50 C floor and the hub holds beds nobody asked it to, or holds one too cold."""
    h, events, d, srv = await _idle_rig(tmp_path, opted_in=opted_in, bed=bed)
    try:
        await h.tick(); await h.tick(advance=si.HOLD_REASSERT_S + 1)
        assert h.inc.holding("sv08-max") is None
        assert not any(e.startswith("send SET_HEATER_TEMPERATURE") for e in events)
    finally:
        await close(d, srv)


async def test_a_heater_fault_while_holding_ends_the_hold_and_restarts_nothing(tmp_path):
    """MUTATION: keep holding through a shutdown and the hub would reheat a heater that just faulted."""
    h, events, d, srv = await rigged(tmp_path, "MCU 'mcu' shutdown: Heater heater_bed not heating at expected rate", bed=65.0)
    try:
        h.fk.state = "standby"
        h.inc._bed_hold_opt_in = lambda pid: True
        await h.tick(); await h.tick()
        assert h.inc.holding("sv08-max") is not None
        h.fk.shutdown()
        _, opened = await h.tick()
        assert opened is not None and opened["auto_recovery"]["state"] == "not_attempted"
        assert h.inc.holding("sv08-max") is None and restarts(events) == []
        await h.tick(advance=si.HOLD_REASSERT_S + 1)
        assert events.count(BED65) == 1, "nothing re-sent after the fault"
    finally:
        await close(d, srv)


async def _shut_down_while_held(h):
    await h.tick(); await h.tick()
    assert h.inc.holding("sv08-max") is not None
    h.fk.shutdown()
    _, opened = await h.tick()
    return opened


async def test_a_hand_set_hold_that_shuts_down_is_restarted_and_the_bed_reheated(tmp_path):
    """The SV08 shut down at 07:02 ("Exception in Hotend_fan") holding a bed set by hand at 65 C, and the old rule left it cold until
    a person restarted it.
    MUTATION: restore the `manual_hold` block in `_open_incident` and no FIRMWARE_RESTART is sent."""
    h, events, d, srv = await _idle_rig(tmp_path, opted_in=True, bed=65.0)
    try:
        opened = await _shut_down_while_held(h)
        assert opened is not None and opened["auto_recovery"]["state"] in ("starting", "restarted")
        assert restarts(events) == ["send FIRMWARE_RESTART"], events
        assert events.index("read klippy.log") < events.index("send FIRMWARE_RESTART"), "evidence BEFORE the restart"
        assert opened["title"] == "SV08 Max shut down while holding the bed warm"
        assert "mid-print" not in opened["message"]
        assert "PrinterPilot is restarting it and setting the bed back to 65 C" in h.announced[-1][1]["body"]
        await _recover_fully(h)
        assert h.fk.bed_target == 65.0
        assert not any(e.startswith(("send M104", "send M109")) or "HEATER=extruder" in e for e in events), \
            "the nozzle stays cold"
        assert h.inc.holding("sv08-max")["bed"] == 65.0, "it carries on holding"
        assert len(h.notes) == 1 and "restarted itself" in h.notes[0][0]
        assert h.followups == []
    finally:
        await close(d, srv)


async def test_a_held_bed_is_restored_to_the_held_target_not_an_older_prints(tmp_path):
    """MUTATION: let `_last` (a print from days ago, 80 C) win over the hold and the bed is set to 80, not the held 65."""
    h, events, d, srv = await _idle_rig(tmp_path, opted_in=True, bed=65.0)
    try:
        h.inc._last["sv08-max"] = {"bed": 80.0, "layer": 12, "file": "old.gcode"}
        await _shut_down_while_held(h)
        await _recover_fully(h)
        assert BED65 in events and "send SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=80" not in events
    finally:
        await close(d, srv)


async def test_an_idle_printer_with_no_hold_is_not_restarted_even_when_opted_in(tmp_path):
    """Bed off (0 C), so nothing is held. MUTATION: open incidents for any opted-in idle printer and it is restarted."""
    h, events, d, srv = await _idle_rig(tmp_path, opted_in=True, bed=0.0)
    try:
        await h.tick(); await h.tick()
        assert h.inc.holding("sv08-max") is None
        h.fk.shutdown()
        _, opened = await h.tick()
        assert opened is None and restarts(events) == []
    finally:
        await close(d, srv)


async def test_a_hand_set_hold_meets_the_15_minute_rule(tmp_path):
    """MUTATION: drop the AUTO_RESTART_MIN_GAP_S check and a held printer that keeps failing is restarted in a loop."""
    h, events, d, srv = await _idle_rig(tmp_path, opted_in=True, bed=65.0)
    try:
        await _shut_down_while_held(h)
        await _recover_fully(h)
        assert len(restarts(events)) == 1 and h.inc.holding("sv08-max") is not None
        h.fk.shutdown()
        _, opened = await h.tick(advance=300)
        assert opened is not None and opened["auto_recovery"]["state"] == "not_attempted"
        assert "already restarted itself" in opened["auto_recovery"]["reason"]
        assert len(restarts(events)) == 1
        assert "It was not restarted automatically" in h.announced[-1][1]["body"]
    finally:
        await close(d, srv)


async def test_a_hand_set_hold_is_not_restarted_when_recovery_is_switched_off(tmp_path):
    """MUTATION: skip `_auto_block` for a held bed and the off switch is ignored."""
    h, events, d, srv = await _idle_rig(tmp_path, opted_in=True, bed=65.0)
    try:
        h.switch[0] = False
        opened = await _shut_down_while_held(h)
        assert opened["auto_recovery"]["state"] == "not_attempted" and restarts(events) == []
    finally:
        await close(d, srv)


@pytest.mark.parametrize("text", ["MCU 'mcu' shutdown: Exception in Hotend_fan",
                                  "MCU 'mcu' shutdown: Exception in heater_fan hotend_fan"])
def test_a_dead_hotend_fan_is_not_a_heater_fault(text):
    """The nozzle is left cold, so a dead hotend fan is safe to recover from. MUTATION: match the heater words against the
    fan's own name and "heater_fan hotend_fan" is refused as a heater fault."""
    assert si.auto_block_for_reason(text) is None
    assert si.auto_block_for_reason(text + "\nHeater extruder not heating at expected rate") is not None


async def test_a_hand_set_hold_ends_when_a_print_starts_and_follows_a_new_target(tmp_path):
    """MUTATION: drop the ACTIVE release and the hub would re-send a bed target over a running print."""
    h, events, d, srv = await _idle_rig(tmp_path, opted_in=True, bed=65.0)
    try:
        await h.tick(); await h.tick()
        h.fk.state = "printing"
        await h.tick()
        assert h.inc.holding("sv08-max") is None
        sent = sum(e.startswith("send SET_HEATER_TEMPERATURE") for e in events)
        await h.tick(advance=si.HOLD_REASSERT_S + 1)
        assert sum(e.startswith("send SET_HEATER_TEMPERATURE") for e in events) == sent, "nothing sent mid-print"
        h.fk.state, h.fk.bed_target = "standby", 70.0  # finished; a person sets 70: the new target is held
        await h.tick()
        assert h.inc.holding("sv08-max")["bed"] == 70.0
    finally:
        await close(d, srv)


# ------------------------------------------------------------------------------------------------ he is told, and it stays
async def test_the_restarted_for_you_card_stays_until_he_dismisses_it_and_says_the_bed_is_held(tmp_path):
    """the card hung off the OPEN incident, which closes the moment Klipper is ready, so "shut down and was restarted"
    vanished within seconds and the app read "Ready". the printer safety rules says he must be told it happened and that the bed
    is being held. MUTATION: drop the notice in `alerts_for` (no alert once the incident closes); keep it only in memory (a
    hub restart loses it); never drop it (a new print still carries it)."""
    from printerpilot_hub import overview as O
    from printerpilot_hub.state import HubState
    h, events, d, srv = await rigged(tmp_path)
    try:
        await fail_mid_print(h)
        await _recover_fully(h)
        assert h.inc.incident("sv08-max")["state"] == "closed", "the incident itself closes once Klipper is ready"
        (a,) = h.inc.alerts_for("sv08-max")
        assert a["kind"] == "auto_restarted" and a["id"].startswith(si.NOTICE_PREFIX)
        assert a["text"] == "SV08 Max shut down and was restarted for you"
        assert "being held at 65°C" in a["body"] and "nozzle is left cold" in a["body"]
        assert "plan a resume" in a["body"].lower()

        # Days later, and across a hub restart, it is still there.
        await h.tick(advance=si.HOLD_REASSERT_S + 1)
        fresh = ShutdownIncidents(execute=h.ex.execute, clock=lambda: h.t[0], root=tmp_path / "incidents",
                                  auto_recover=lambda pid: True)
        assert [x["id"] for x in fresh.alerts_for("sv08-max")] == [a["id"]]

        # The card both apps draw from it: Plan a resume first, Dismiss with the notice's id.
        card = O.cards_for({"id": "sv08-max", "name": "SV08 Max", "state": "idle", "online": True, "alerts": [a],
                            "cameras": [{"id": "c"}], "capabilities": ["gcode_console"]})[0]
        assert card["kind"] == "auto_restarted" and "held at 65°C" in card["body"]
        assert [b["action"] for b in card["buttons"]] == ["plan_resume", "open_camera", "dismiss"]

        # Dismiss hides it for good while it is still reported; Undo brings it back. And what the alert lifecycle SERVES
        # still carries the sentence, so the card both apps draw from it has its body (the Mac sweep found the
        # lifecycle dropping it: a card that said only "shut down and was restarted for you").
        st = HubState(tmp_path / "s.json")
        live = h.inc.alerts_for("sv08-max")
        served = st.merge_alerts("sv08-max", live, printer_state="idle")
        assert [x["id"] for x in served] == [a["id"]]
        card = O.cards_for({"id": "sv08-max", "name": "SV08 Max", "state": "idle", "online": True, "alerts": served,
                            "cameras": [], "capabilities": []})[0]
        assert "held at 65°C" in (card["body"] or "") and "nozzle is left cold" in card["body"]
        # The status pill both apps show for it (the Mac read "Stopped · needs you" for a printer that was restarted
        # and holding its bed). MUTATION: drop `pill` from `_notice_alert` or from `_card` and this fails.
        assert card["pill"] == "Restarted for you · bed held at 65°C" and card["short"] == "restarted for you"
        st.clear_alerts("sv08-max", live, scope="live", only_id=a["id"])
        assert st.merge_alerts("sv08-max", h.inc.alerts_for("sv08-max"), printer_state="idle") == []
        assert st.restore_alert("sv08-max", a["id"]) is True
        assert [x["id"] for x in st.merge_alerts("sv08-max", h.inc.alerts_for("sv08-max"), printer_state="idle")] == [a["id"]]

        # A person changes the bed: still told, now that it is no longer held.
        h.fk.bed_target = 0.0
        await h.tick(advance=si.HOLD_SETTLE_S + 1)
        (b,) = h.inc.alerts_for("sv08-max")
        assert b["id"] == a["id"] and "no longer being held" in b["body"] and b["pill"] == "Restarted for you"
        (sb,) = st.merge_alerts("sv08-max", h.inc.alerts_for("sv08-max"), printer_state="idle")
        assert "no longer being held" in sb["body"] and sb["pill"] == "Restarted for you", "the served row went stale"

        # Printing again: he has dealt with it, and the notice goes.
        h.fk.state = "printing"
        await h.tick()
        assert h.inc.alerts_for("sv08-max") == []
    finally:
        await close(d, srv)
