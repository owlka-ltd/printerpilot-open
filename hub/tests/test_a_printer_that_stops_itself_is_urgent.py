"""A printer that stops ITSELF mid-print is an emergency with a clock on it, not a "print failed" (RCA).

At 21:27 the SV08 Max's controller shut Klipper down at layer 43. Klipper switched the heaters off, the bed started cooling, and
the parts let go about fifteen minutes later. The hub pushed an ordinary passive "stopped this print / the printer reported it
as failed" and the user did not realise the print was still saveable. These tests drive a FAKE printer that really goes to
`webhooks.state = shutdown` and then really comes back after a FIRMWARE_RESTART. Nothing here can reach a real printer, a phone
or a mailbox: a fake Moonraker, a fake sender, an injected mail runner.

Every test names the MUTATION that must turn it red.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from printerpilot_hub import paths
from printerpilot_hub import shutdown_incident as si
from printerpilot_hub.audit import AuditLog
from printerpilot_hub.drivers.moonraker import MoonrakerDriver
from printerpilot_hub.executor import Executor
from printerpilot_hub.shutdown_incident import ShutdownIncidents

MCU_TEXT = ("MCU 'mcu' shutdown: Move queue overflow\nThis is generally indicative of an incorrect setting.\n"
            "Once the underlying issue is corrected, use the \"FIRMWARE_RESTART\"\ncommand to reset the firmware.\n"
            "Printer is shutdown")


# ------------------------------------------------------------------------------------------------ pure wording
def test_the_klipper_reason_is_taken_out_of_the_multi_line_message():
    """MUTATION: return the whole `state_message` and the push becomes a wall of Klipper prose."""
    assert si.klipper_reason(MCU_TEXT) == "Move queue overflow"
    assert si.klipper_reason("Printer is shutdown") == "Printer is shutdown"
    assert si.klipper_reason(None) == "" and si.klipper_reason("  ") == ""


@pytest.mark.parametrize("text,words", [
    (MCU_TEXT, "its controller ran out of room for queued moves"),
    ("MCU 'mcu' shutdown: Timer too close", "its controller could not keep up"),
    ("Lost communication with MCU 'mcu'", "it lost contact with its controller board"),
    ("Heater extruder not heating at expected rate", "a heater was not warming up the way it should"),
    ("ADC out of range", "a temperature sensor gave a reading it could not trust"),
])
def test_known_causes_are_said_in_plain_english(text, words):
    assert words in si.plain_cause(text)


def test_an_unknown_cause_is_said_plainly_and_the_raw_words_stay_out_of_the_sentence():
    """The raw reason now lives only under the email's technical-detail label (test_shutdown_email_plain_english.py)."""
    assert si.plain_cause("MCU 'mcu' shutdown: Something new") == si.UNTRANSLATED_CAUSE     # it DID say why
    assert "Something new" not in si.UNTRANSLATED_CAUSE
    assert si.plain_cause("MCU 'mcu' shutdown: ?60") == "it stopped itself without saying why"
    assert si.plain_cause("") == "it hit a fault and stopped itself"


def test_the_klipper_message_says_everything_the_person_needs():
    """The title and body the user asked for. MUTATION: drop any one clause and the matching assertion goes red."""
    p = {"name": "SV08 Max", "family": "moonraker"}
    title, body = si.compose(p, bed=65.0, layer=43, klipper_text=MCU_TEXT)
    assert title == "SV08 Max shut down mid-print, the bed is cooling"
    assert "The printer stopped itself" in body
    assert "its controller ran out of room for queued moves" in body
    assert "Its heaters are off" in body
    assert "may come loose in about 15 minutes" in body
    assert "Open PrinterPilot to restart it and reheat the bed." in body
    assert "layer 43" in body and "65 C" in body


def test_a_bambu_fault_is_urgent_but_makes_no_claim_about_a_heater_it_did_not_switch_off():
    p = {"name": "A1", "family": "bambu", "alerts": [{"id": "hms-1", "level": "error", "text": "The nozzle is clogged."}]}
    title, body = si.compose(p, bed=None, layer=12)
    assert title == "A1 stopped mid-print with a fault"
    assert "The nozzle is clogged" in body and "layer 12" in body
    assert "heaters" not in body and "bed" not in body and "restart" not in body


def test_only_a_bed_target_the_hub_may_set_unasked_is_remembered_for_the_reheat():
    """40 to 110 is the band the safety profile passes on an idle printer. MUTATION: widen it and a 0 reading reheats to 0."""
    assert si.bed_target_ok(65) == 65.0 and si.bed_target_ok("110") == 110.0
    for bad in (0, 39.9, 111, None, "hot"):
        assert si.bed_target_ok(bad) is None


# ------------------------------------------------------------------------------------------------ a fake Klipper
class Shutdownable:
    """A fake Moonraker whose Klipper can shut down mid-print and come back after FIRMWARE_RESTART."""

    def __init__(self):
        self.wh, self.state, self.bed_target, self.bed_temp = "ready", "printing", 65.0, 65.0
        self.scripts: list[str] = []
        self.refuse_gcode = 0             # how many gcode POSTs to refuse with a 400 before accepting
        self.log_status = 200

    def finish_restart(self):
        self.wh, self.state = "ready", "standby"

    def shutdown(self):
        self.wh, self.state, self.bed_target = "shutdown", "error", 0.0

    async def query(self, r):
        wh = {"state": self.wh}
        if self.wh == "shutdown":
            wh["state_message"] = MCU_TEXT
        return web.json_response({"result": {"status": {
            "print_stats": {"state": self.state, "filename": "16x_Wyverns.gcode", "message": "",
                            "print_duration": 3600.0, "total_duration": 3700.0, "info": {"current_layer": 43, "total_layer": 109}},
            "webhooks": wh,
            "heater_bed": {"temperature": self.bed_temp, "target": self.bed_target},
            "virtual_sdcard": {"file_position": 328926676, "file_size": 436798947, "progress": 0.75},
        }}})

    async def objs(self, r):
        return web.json_response({"result": {"objects": ["print_stats", "webhooks", "heater_bed", "virtual_sdcard"]}})

    async def script(self, r):
        script = (await r.json())["script"]
        if self.refuse_gcode > 0:
            self.refuse_gcode -= 1
            return web.Response(status=400, text="Klipper state: Shutdown")
        self.scripts.append(script)
        if script.strip() == "FIRMWARE_RESTART":
            self.wh = "restarting"           # Klipper is coming back; `finish_restart` says when it is ready
        return web.json_response({"result": "ok"})

    async def gstore(self, r):
        return web.json_response({"result": {"gcode_store": [{"message": "!! MCU shutdown", "type": "response"}]}})

    async def klippy_log(self, r):
        if self.log_status != 200:
            return web.Response(status=self.log_status)
        return web.Response(body=b"Stats 985293.0: gcodein=0\nMCU 'mcu' shutdown: Move queue overflow\n" * 50)

    async def info(self, r):
        return web.json_response({"result": {"klippy_state": self.wh}})

    async def webcams(self, r):
        return web.json_response({"result": {"webcams": []}})


async def make_printer():
    fk = Shutdownable()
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
    d._require_capability = lambda a: None             # the fake does not walk the capability list
    return fk, d, srv


async def close(d, srv):
    await d._session.close()
    await srv.close()


class Harness:
    """The recorder-less path: what the recorder does each tick, driven by hand against the real driver and executor."""

    def __init__(self, fk, d, tmp_path, *, clock):
        self.fk, self.d, self.t = fk, d, clock
        self.announced: list[tuple[dict, dict]] = []
        self.followups: list[tuple[str, str]] = []
        self.prev = None
        self.ex = Executor(lambda pid: d if pid == "sv08-max" else None, AuditLog(), clock=lambda: self.t[0])
        self.inc = ShutdownIncidents(
            execute=self.ex.execute, announce=self._announce, followup=self._followup,
            save_log=lambda pid, dest, cap: d.save_log("klippy.log", dest, cap),
            snapshot=lambda pid: d.incident_snapshot(), held=lambda pid: d.held(),
            clock=lambda: self.t[0], root=tmp_path / "incidents")
        self.ex.on_sent = self.inc.note_command

    async def _announce(self, p, inc):
        self.announced.append((p, inc))
        return {"push": True}

    async def _followup(self, p, inc, title, body):
        self.followups.append((title, body))

    async def tick(self, advance=1.0):
        self.t[0] += advance
        self.d._state_at = 0
        p = await self.d.status()
        opened = await self.inc.observe(p, self.prev)
        self.prev = p["state"]
        await self.inc.drain()
        return p, opened


@pytest.fixture
async def rig(tmp_path):
    fk, d, srv = await make_printer()
    h = Harness(fk, d, tmp_path, clock=[1_792_000_000.0])
    yield h
    await close(d, srv)


def only_incident_dir(tmp_path) -> Path:
    (d,) = list((tmp_path / "incidents").iterdir())
    return d


# ------------------------------------------------------------------------------------------------ detection
async def test_a_klipper_shutdown_mid_print_opens_one_urgent_incident(rig):
    """MUTATION: drop the `prev_state in ACTIVE` test and an idle printer's boot-time shutdown opens one; drop the klippy-alert test
    and every ordinary failed print is an emergency; open one per tick and the person is buzzed every second."""
    h = rig
    for _ in range(3):
        await h.tick()
    assert h.announced == [], "a healthy print says nothing"
    h.fk.shutdown()
    p, opened = await h.tick()
    assert p["state"] == "error" and opened is not None
    for _ in range(4):
        await h.tick()
    assert len(h.announced) == 1, "ONE incident for one shutdown, however long the printer stays down"
    (_, inc) = h.announced[0]
    assert inc["title"] == "SV08 Max shut down mid-print, the bed is cooling"
    assert "ran out of room for queued moves" in inc["body"]
    assert inc["bed_target"] == 65.0, "the bed temperature from BEFORE the shutdown, not the 0 it reads afterwards"
    assert inc["layer"] is None or isinstance(inc["layer"], int)


async def test_the_needs_you_card_carries_the_same_words_and_the_kind_the_button_hangs_on(rig):
    """MUTATION: change `kind` or the text and the app shows a different message from the push, or no Restart button."""
    h = rig
    await h.tick(); h.fk.shutdown(); await h.tick()
    [a] = h.inc.alerts_for("sv08-max")
    assert a["kind"] == "printer_shutdown" and a["level"] == "error" and a["id"] == "printer-shutdown"
    assert a["text"].startswith("SV08 Max shut down mid-print, the bed is cooling. ")
    assert "restart it and reheat the bed" in a["text"]
    assert h.inc.alerts_for("some-other-printer") == []


async def test_an_ordinary_failed_print_on_a_healthy_klipper_is_not_an_incident(rig):
    """print_stats says error but Klipper is READY: a plain failed print. MUTATION: treat any `error` state as a shutdown."""
    h = rig
    await h.tick()
    h.fk.state = "error"
    p, opened = await h.tick()
    assert p["state"] == "error" and opened is None and h.announced == []


async def test_a_printer_that_shuts_down_while_idle_is_not_a_mid_print_emergency(rig):
    h = rig
    h.fk.state = "standby"
    await h.tick(); await h.tick()
    h.fk.shutdown()
    _, opened = await h.tick()
    assert opened is None and h.announced == []


async def test_the_incident_closes_when_the_printer_is_back(rig):
    h = rig
    await h.tick(); h.fk.shutdown(); await h.tick()
    assert h.inc.is_open("sv08-max")
    h.fk.wh, h.fk.state = "ready", "standby"
    await h.tick()
    assert not h.inc.is_open("sv08-max") and h.inc.alerts_for("sv08-max") == []


# ------------------------------------------------------------------------------------------------ evidence
async def test_klippy_log_and_the_print_state_are_saved_automatically(rig, tmp_path):
    """MUTATION: remove the `_keep_evidence` spawn and the folder has no log, which is the situation again."""
    h = rig
    await h.tick(); h.fk.shutdown(); await h.tick()
    d = only_incident_dir(tmp_path)
    assert d.name.startswith("sv08-max-")
    assert "Move queue overflow" in (d / "klippy.log").read_text()
    snap = json.loads((d / "printer_state.json").read_text())
    assert snap["klippy"] is None or isinstance(snap["klippy"], (str, type(None)))
    assert snap["gcode_store"]["gcode_store"][0]["message"] == "!! MCU shutdown"
    rec = json.loads((d / "incident.json").read_text())
    assert rec["evidence"]["klippy_log"]["saved"] is True and rec["evidence"]["printer_state"] == "saved"
    assert rec["print_state"]["state"] == "error" and rec["bed_target"] == 65.0
    assert not list(d.glob("*.part")), "no half-copied log is left behind"


async def test_a_printer_that_refuses_the_log_still_gets_its_state_saved_and_says_so(rig, tmp_path):
    """The printer REFUSES. MUTATION: let the log failure escape and the print state is lost with it, and the alert never goes."""
    h = rig
    h.fk.log_status = 404
    await h.tick(); h.fk.shutdown(); await h.tick()
    d = only_incident_dir(tmp_path)
    rec = json.loads((d / "incident.json").read_text())
    assert rec["evidence"]["klippy_log"].startswith("failed:")
    assert (d / "printer_state.json").exists() and not (d / "klippy.log").exists()
    assert len(h.announced) == 1, "the alert does not wait for, or depend on, the evidence"


async def test_a_printer_on_hold_is_still_read_for_evidence_because_hold_forbids_sending_only(rig, tmp_path):
    h = rig
    hold = paths.config_dir() / "printer_hold"
    hold.mkdir(parents=True)
    (hold / "sv08-max").write_text("")
    await h.tick(); h.fk.shutdown(); await h.tick()
    assert (only_incident_dir(tmp_path) / "klippy.log").exists()


async def test_the_log_copy_is_capped(rig, tmp_path):
    """MUTATION: ignore `cap` and a runaway log fills the disk."""
    h = rig
    out = await h.d.save_log("klippy.log", tmp_path / "x.log", 100)
    assert out == {"bytes": 100, "truncated": True} and (tmp_path / "x.log").stat().st_size == 100


async def test_only_the_two_known_logs_can_be_copied(rig, tmp_path):
    from printerpilot_hub.drivers.base import BadArgs
    with pytest.raises(BadArgs):
        await rig.d.save_log("../../etc/passwd", tmp_path / "x", 10)


async def test_an_announcer_that_fails_is_written_down_and_never_breaks_the_tick(rig, tmp_path):
    h = rig

    async def boom(p, inc):
        raise RuntimeError("no network")
    h.inc._announce = boom
    await h.tick(); h.fk.shutdown()
    p, opened = await h.tick()
    assert opened is not None
    rec = json.loads((only_incident_dir(tmp_path) / "incident.json").read_text())
    assert rec["announced"] == "failed: RuntimeError: no network"


# ------------------------------------------------------------------------------------------------ restart, then reheat
async def restart_through_the_card(h):
    """The app's path: the first request is a 428 card (FIRMWARE_RESTART always needs one), the second carries the token."""
    body = {"action": "gcode", "args": {"line": "FIRMWARE_RESTART"}, "expect_state": "error"}
    r1 = await h.ex.execute("sv08-max", body)
    assert r1.status == 428, "FIRMWARE_RESTART is never sent without the person's approval"
    assert h.fk.scripts == [], "nothing reached the printer before approval"
    r2 = await h.ex.execute("sv08-max", {**body, "confirm_token": r1.body["confirm_token"]})
    assert r2.status == 200
    return r2


async def test_nothing_restarts_and_nothing_is_heated_unless_the_person_approves(rig):
    """MUTATION: arm the reheat (or send a restart) on detection alone and these scripts are not empty."""
    h = rig
    await h.tick(); h.fk.shutdown()
    for _ in range(6):
        await h.tick(advance=30)
    assert h.fk.scripts == [], "the hub never restarts a printer by itself"
    h.fk.wh, h.fk.state = "ready", "standby"        # a restart from the touchscreen, not from the app
    for _ in range(3):
        await h.tick()
    assert h.fk.scripts == [], "and a restart it did not send does not make it start heating either"


async def test_the_approved_restart_is_followed_by_the_bed_reheat_once_klipper_is_ready_and_nothing_else(rig):
    """MUTATION: send the temperature before ready (the first tick below), send a second time, or send anything that moves."""
    h = rig
    await h.tick(); h.fk.shutdown(); await h.tick()
    await restart_through_the_card(h)
    assert h.fk.scripts == ["FIRMWARE_RESTART"]
    p, _ = await h.tick()
    assert p["state"] == "error", "Klipper is still restarting on this tick"
    assert h.fk.scripts == ["FIRMWARE_RESTART"], "no temperature is sent into a Klipper that is not ready"
    h.fk.finish_restart()
    p, _ = await h.tick()
    assert p["state"] == "idle"
    assert h.fk.scripts == ["FIRMWARE_RESTART", "SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=65"]
    for _ in range(4):
        await h.tick()
    assert len(h.fk.scripts) == 2, "set once"
    assert h.inc.incident("sv08-max")["reheat"]["state"] == "done"
    assert not any(w in s for s in h.fk.scripts for w in ("G28", "G1 ", "G0 ", "SET_KINEMATIC", "QUAD_GANTRY", "M104", "TARGET=2"))


async def test_a_refused_restart_arms_nothing(rig):
    """The printer REFUSES the restart. MUTATION: arm on the approval instead of on the send and a refused restart still reheats."""
    h = rig
    await h.tick(); h.fk.shutdown(); await h.tick()
    h.fk.refuse_gcode = 5
    body = {"action": "gcode", "args": {"line": "FIRMWARE_RESTART"}, "expect_state": "error"}
    r1 = await h.ex.execute("sv08-max", body)
    r2 = await h.ex.execute("sv08-max", {**body, "confirm_token": r1.body["confirm_token"]})
    assert r2.status == 502
    assert h.inc.incident("sv08-max")["reheat"] is None
    h.fk.wh, h.fk.state = "ready", "standby"
    await h.tick(); await h.tick()
    assert h.fk.scripts == []


async def test_a_printer_that_refuses_the_reheat_is_tried_three_times_then_given_up_on_and_he_is_told(rig):
    """MUTATION: remove the `REHEAT_TRIES` limit and the hub hammers a refusing printer for ever, which is the 267-sends bug."""
    h = rig
    await h.tick(); h.fk.shutdown(); await h.tick()
    await restart_through_the_card(h)
    h.fk.finish_restart()
    h.fk.refuse_gcode = 99                           # from now on every command is refused
    h.fk.scripts.clear()
    for _ in range(12):
        await h.tick(advance=si.REHEAT_RETRY_S + 1)
    rh = h.inc.incident("sv08-max")["reheat"]
    assert rh["state"] == "gave_up" and rh["tries"] == si.REHEAT_TRIES
    assert h.fk.scripts == [], "every attempt was refused by the printer"
    [(title, body)] = h.followups
    assert title == "SV08 Max restarted, but the bed was not reheated"
    assert "Set the bed to 65 C yourself" in body


async def test_an_unreachable_printer_is_also_bounded(rig):
    """The printer drops off the network between the restart and the reheat. MUTATION: swallow the exception without counting it."""
    h = rig
    await h.tick(); h.fk.shutdown(); await h.tick()
    await restart_through_the_card(h)
    h.fk.wh, h.fk.state = "ready", "standby"
    calls = []

    async def gone(pid, body):
        calls.append(body)
        raise ConnectionError("no route to host")
    h.inc._execute = gone
    for _ in range(10):
        await h.tick(advance=si.REHEAT_RETRY_S + 1)
    assert len(calls) == si.REHEAT_TRIES
    assert h.inc.incident("sv08-max")["reheat"]["state"] == "gave_up"
    assert len(h.followups) == 1


async def test_a_printer_that_never_comes_back_is_given_up_on_after_the_wait(rig):
    h = rig
    await h.tick(); h.fk.shutdown(); await h.tick()
    await restart_through_the_card(h)
                                                    # the restart never finishes: `finish_restart` is never called
    for _ in range(4):
        await h.tick(advance=si.REHEAT_WAIT_S / 3)
    assert h.inc.incident("sv08-max")["reheat"]["state"] == "gave_up"
    assert h.fk.scripts == ["FIRMWARE_RESTART"] and len(h.followups) == 1


async def test_the_hold_file_is_respected_nothing_is_sent_to_a_held_printer(rig):
    """#173's per-printer hold. MUTATION: skip the `held` check in `_advance` and a held printer is sent a bed temperature."""
    h = rig
    await h.tick(); h.fk.shutdown(); await h.tick()
    await restart_through_the_card(h)
    h.fk.finish_restart()
    hold = paths.config_dir() / "printer_hold"
    hold.mkdir(parents=True)
    (hold / "sv08-max").write_text("")
    h.fk.scripts.clear()
    for _ in range(3):
        await h.tick()
    assert h.fk.scripts == [], "a held printer is sent NOTHING, not even the reheat"
    assert h.inc.incident("sv08-max")["reheat"]["state"] == "waiting"
    (hold / "sv08-max").unlink()
    await h.tick(advance=1)
    assert h.fk.scripts == ["SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=65"], "released: it goes ahead"


async def test_if_something_else_started_the_bed_is_left_alone(rig):
    """MUTATION: drop the `st != "idle"` cancel and a reheat is forced onto a printer that is now doing something else."""
    h = rig
    await h.tick(); h.fk.shutdown(); await h.tick()
    await restart_through_the_card(h)
    h.fk.finish_restart()
    h.fk.state = "printing"
    await h.tick()
    assert h.fk.scripts == ["FIRMWARE_RESTART"]
    assert h.inc.incident("sv08-max")["reheat"]["state"] == "cancelled"


async def test_no_known_bed_temperature_means_no_reheat_and_it_says_why(rig):
    h = rig
    h.fk.bed_target = 0.0                            # never had a target while printing
    await h.tick(); h.fk.shutdown(); await h.tick()
    await restart_through_the_card(h)
    for _ in range(3):
        await h.tick()
    assert h.fk.scripts == ["FIRMWARE_RESTART"]
    assert h.inc.incident("sv08-max")["reheat"]["state"] == "skipped"


async def test_only_a_restart_arms_it_not_other_commands_and_not_other_printers(rig):
    h = rig
    await h.tick(); h.fk.shutdown(); await h.tick()
    h.inc.note_command("sv08-max", "gcode", {"line": "M117 hello"}, ["M117 hello"])
    h.inc.note_command("sv08-max", "pause", {}, ["PAUSE"])
    h.inc.note_command("other-printer", "gcode", {"line": "FIRMWARE_RESTART"}, ["FIRMWARE_RESTART"])
    assert h.inc.incident("sv08-max")["reheat"] is None
    h.inc.note_command("sv08-max", "gcode", {"line": "restart"}, ["restart"])
    assert h.inc.incident("sv08-max")["reheat"]["state"] == "waiting"


async def test_a_restart_approved_long_after_the_incident_ended_reheats_nothing(rig):
    """Found by the independent review of #174. MUTATION: drop the `state != "open"` test in `note_command` and a FIRMWARE_RESTART
    approved days later (after Klipper was restarted from Mainsail) arms a reheat from a print that ended days ago."""
    h = rig
    await h.tick(); h.fk.shutdown(); await h.tick()
    h.fk.finish_restart()                           # restarted elsewhere (Mainsail): the incident closes
    await h.tick()
    assert not h.inc.is_open("sv08-max")
    h.t[0] += 3 * 86400
    h.inc.note_command("sv08-max", "gcode", {"line": "FIRMWARE_RESTART"}, ["FIRMWARE_RESTART"])
    assert h.inc.incident("sv08-max")["reheat"] is None
    for _ in range(3):
        await h.tick()
    assert h.fk.scripts == []


async def test_a_restart_that_closes_the_incident_before_it_is_reported_still_reheats_the_bed(rig):
    """A Klipper that is back at once: the recorder's tick sees it ready, and closes the incident, BEFORE the executor
    reports the approved restart. The bed must still come back. MUTATION: require `state == "open"` only in `note_command`."""
    h = rig
    await h.tick(); h.fk.shutdown(); await h.tick()
    h.fk.finish_restart()
    await h.tick()                                  # the incident closes on this tick...
    assert not h.inc.is_open("sv08-max")
    h.t[0] += 2
    h.inc.note_command("sv08-max", "gcode", {"line": "FIRMWARE_RESTART"}, ["FIRMWARE_RESTART"])   # ...then the send is reported
    assert h.inc.incident("sv08-max")["reheat"]["state"] == "waiting"
    for _ in range(3):
        await h.tick()
    assert h.fk.scripts == ["SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=65"]


async def test_an_incident_left_open_for_hours_is_not_reheated_by_a_late_restart(rig):
    """MUTATION: drop REHEAT_MAX_AGE_S. The printer sat in shutdown overnight; the bed went cold hours ago."""
    h = rig
    await h.tick(); h.fk.shutdown(); await h.tick()
    h.t[0] += 3 * 3600                              # three hours: a literal, so changing the constant cannot move the goalposts
    await h.tick(advance=0)
    await restart_through_the_card(h)
    assert h.inc.incident("sv08-max")["reheat"]["state"] == "skipped"
    h.fk.finish_restart()
    for _ in range(3):
        await h.tick()
    assert h.fk.scripts == ["FIRMWARE_RESTART"]


async def test_an_open_incident_survives_a_hub_restart(rig, tmp_path):
    """MUTATION: drop `_load` and a hub restart mid-incident forgets the card and the pending reheat."""
    h = rig
    await h.tick(); h.fk.shutdown(); await h.tick()
    await restart_through_the_card(h)
    again = ShutdownIncidents(clock=lambda: h.t[0], root=tmp_path / "incidents")
    assert again.incident("sv08-max")["reheat"]["state"] == "waiting"
    assert again.is_open("sv08-max") and again.alerts_for("sv08-max")[0]["kind"] == "printer_shutdown"


# ------------------------------------------------------------------------------------------------ the recorder
from test_ledger import Sim, lg, T0  # noqa: E402,F401  (fixtures)
from test_howwasit_on_print_end import FakePush  # noqa: E402


@pytest.fixture
def stopped_rig(isolated_dirs, lg, tmp_path):
    from printerpilot_hub.howwasit import AskStore
    from printerpilot_hub.recorder import Recorder
    from test_recorder import make_store
    store, _ = make_store(isolated_dirs, 1, 10 ** 12)
    asks = AskStore(tmp_path / "howwasit.sqlite")
    sim = Sim()
    inc = ShutdownIncidents(clock=lambda: sim.t, root=tmp_path / "incidents")

    async def snap(cid):
        return b""
    rec = Recorder(store, sim.sources, snap, clock=lambda: sim.t, ledger=lg, asks=asks, push=FakePush(), incidents=inc)
    yield sim, rec, inc
    asks.close()
    store.close()


async def _print_then_stop(sim, rec, *, klippy_alert: bool):
    sim.p.update(state="printing", job={"file": "a.gcode", "layer": 43},
                 temps={"nozzles": [], "bed": {"current": 65, "target": 65}, "chamber": None})
    await rec.tick()
    sim.t += 60
    sim.p.update(state="error", temps={"nozzles": [], "bed": {"current": 64, "target": 0}, "chamber": None},
                 alerts=[{"id": "klippy-shutdown", "level": "error", "text": MCU_TEXT, "at": "x"}] if klippy_alert else [])
    await rec.tick()
    await rec._send_ask_pushes()


async def test_the_ordinary_failed_print_push_is_held_back_for_a_printer_that_stopped_itself(stopped_rig):
    """One loud message, not a loud one and a routine one. MUTATION: delete the `is_open` check in `_ask_how_it_went` and the
    passive 'stopped this print' goes out beside the urgent alert."""
    sim, rec, inc = stopped_rig
    await _print_then_stop(sim, rec, klippy_alert=True)
    assert rec._push.sent == [], "the routine 'print failed' is not sent beside the urgent alert"
    assert inc.incident("sv08-max")["bed_target"] == 65.0, "the recorder fed the incident the bed temperature from before"


async def test_a_plain_failure_on_a_ready_klipper_still_sends_the_ordinary_push(stopped_rig):
    """The control for the test above. MUTATION: hold the push back for every error and an ordinary failure goes unannounced."""
    sim, rec, inc = stopped_rig
    await _print_then_stop(sim, rec, klippy_alert=False)
    assert len(rec._push.sent) == 1 and rec._push.sent[0]["event"] == "print_error"
    assert inc.incident("sv08-max") is None


# ------------------------------------------------------------------------------------------------ the sender and the mail
def _sender():
    from test_push import sender, FakeTransport
    return sender(transport=FakeTransport())


async def test_the_urgent_push_is_time_sensitive_and_the_ordinary_one_is_not():
    """MUTATION: drop `interruption-level` and it arrives as an ordinary banner that a Focus mode silences."""
    from printerpilot_hub.print_notices import PrintNotices
    s, t = _sender()

    # the bookkeeping `PrintNotices._account` does against HubState; not what is tested here
    s.state.record_push_sent = lambda *a, **k: None
    s.state.record_push_failure = lambda *a, **k: None
    s.state.record_push_outcome = lambda *a, **k: None
    notices = PrintNotices(s.state, s)
    inc = {"printer": "sv08-max", "title": "SV08 Max shut down mid-print, the bed is cooling", "body": "Open PrinterPilot to restart it and reheat the bed."}
    assert await notices.announce_shutdown({"id": "sv08-max", "name": "SV08 Max"}, inc) is True
    aps = t.calls[0]["payload"]["aps"]
    assert aps["interruption-level"] == "time-sensitive"
    assert aps["alert"]["title"].startswith("SV08 Max shut down mid-print")
    assert t.calls[0]["headers"]["apns-priority"] == "10"
    await s.send(event="print_error", title="x", body="y")
    assert "interruption-level" not in t.calls[1]["payload"]["aps"]


async def test_an_unknown_interruption_level_is_refused_not_sent():
    from printerpilot_hub.push import PushError
    s, t = _sender()
    with pytest.raises(PushError):
        await s.send(event="print_error", title="x", body="y", interruption_level="urgent!!")
    assert t.calls == []


def test_the_email_is_tagged_incident_priority_five_and_goes_through_the_notify_path(tmp_path, monkeypatch):
    """MUTATION: drop the [INCIDENT] tag or the priority and `critical_alerts.is_critical` no longer exempts it from
    duplicate suppression, and the quiet-hours rule's tag test is not met."""
    script = tmp_path / "notify.py"
    script.write_text("")
    monkeypatch.setenv("PRINTERPILOT_OWNER_NOTIFY", str(script))
    argv = si.owner_email_command("SV08 Max shut down mid-print, the bed is cooling", "body")
    assert argv[1] == str(script)
    assert argv[2] == "[INCIDENT] SV08 Max shut down mid-print, the bed is cooling"
    assert argv[3] == "body" and argv[4] == "5"
    assert si.owner_email_command("[INCIDENT] already", "b")[2] == "[INCIDENT] already"
    monkeypatch.setenv("PRINTERPILOT_OWNER_NOTIFY", str(tmp_path / "nope.py"))
    assert si.owner_email_command("t", "b") is None, "a customer's Mac has no such path: no email, no error"


async def test_the_email_runs_with_the_source_the_critical_list_knows_and_never_raises(tmp_path, monkeypatch):
    script = tmp_path / "notify.py"
    script.write_text("")
    monkeypatch.setenv("PRINTERPILOT_OWNER_NOTIFY", str(script))
    seen = {}

    async def run(argv, env):
        seen.update(argv=argv, source=env["NOTIFY_SOURCE"])
        return "sent"
    assert await si.send_owner_email("t", "b", run=run) == "sent"
    assert seen["source"] == "printerpilot_hub_shutdown"

    async def boom(argv, env):
        raise OSError("no python")
    assert (await si.send_owner_email("t", "b", run=boom)).startswith("failed")
    monkeypatch.setenv("PRINTERPILOT_OWNER_NOTIFY", str(tmp_path / "gone.py"))
    assert await si.send_owner_email("t", "b", run=run) == "no owner email path on this machine"


# ------------------------------------------------------------------------------------------------ what the app is served
def test_the_alert_reaches_the_app_with_its_kind_through_the_real_alert_lifecycle(tmp_path):
    """The app keys the Restart button on `kind == printer_shutdown`. MUTATION: drop `kind` from `alert_state.WIRE_KEYS`
    and the card still shows words but no button."""
    from printerpilot_hub.state import HubState
    st = HubState()
    inc = ShutdownIncidents(clock=lambda: 1_792_000_000.0, root=tmp_path / "i")
    inc._open["sv08-max"] = {"printer": "sv08-max", "state": "open", "detected_iso": "2025-04-09T20:27:06Z",
                             "message": "SV08 Max shut down mid-print, the bed is cooling. Open PrinterPilot."}
    served = st.merge_alerts("sv08-max", inc.alerts_for("sv08-max"), printer_state="error", job=None)
    [a] = [x for x in served if x["id"] == "printer-shutdown"]
    assert a["kind"] == "printer_shutdown" and a["level"] == "error" and "bed is cooling" in a["text"]
