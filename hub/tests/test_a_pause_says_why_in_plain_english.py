"""The SV08 Max paused and the app said only "Paused, waiting for you." The reason was in the printer's console, `//
Nozzle clog detected! Extruded only: 255` then `// Pause Print!`, and nowhere else (`print_stats.message` and
`display_status.message` were both empty).

The fixture is the REAL console, read from the printer (read-only), with its times shifted: the latest clog, the SV08's own earlier clog
pause with the RESUME that ended it (so a stale pause is in the same log), and the macro's `SET_GCODE_VARIABLE` command that
follows.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from printerpilot_hub import alert_state, ledger as ledger_mod, pause_reason as pr
from printerpilot_hub import print_notices as pn
from printerpilot_hub.audit import AuditLog
from printerpilot_hub.drivers.moonraker import MoonrakerDriver
from printerpilot_hub.manager import Manager
from printerpilot_hub.state import HubState

from test_ledger import lg, T0  # noqa: F401  (fixtures)

REAL = json.loads((Path(__file__).parent / "fixtures" / "sv08_clog_pause_console.json").read_text())
PAUSED_AT = 1789008227.0869677          # the last "// Pause Print!" line in the capture
E0 = 1_000_000.0


def L(kind, msg, at):
    return {"type": kind, "message": msg, "time": E0 + at}


# ---------------------------------------------------------------- the pure reader
def test_the_real_sv08_console_gives_the_clog_sentence():
    """MUTATION: delete the clog branch in `klipper_reason` and this goes red (it falls to 'a macro paused it')."""
    r = pr.klipper_reason(REAL)
    assert r["kind"] == "clog" and r["at"] == pytest.approx(PAUSED_AT)
    assert r["text"] == ("Paused by the printer: it thinks the nozzle is clogged (it only pushed through 255 of the "
                         "expected filament). Check the nozzle and the camera before resuming.")


def test_the_older_clog_in_the_same_log_is_not_blamed_for_the_new_pause():
    """The log also holds the clog (60) and its RESUME. The latest pause must say 255, not 60.
    MUTATION: make `find_anchor` return the FIRST marker and this says 60."""
    assert "255" in pr.klipper_reason(REAL)["text"] and "60 of" not in pr.klipper_reason(REAL)["text"]


def test_a_clog_line_from_a_pause_that_was_resumed_is_not_a_reason_for_a_later_pause_that_has_no_words():
    old = [e for e in REAL if e["time"] < 1788845758]       # the older clog, its pause and its RESUME
    later = old + [L("response", "// Pause Print!", 0), ]
    later[-1]["time"] = old[-1]["time"] + 5000
    r = pr.klipper_reason(later)
    assert r["kind"] == "macro_pause" and "clog" not in r["text"]


def test_a_pause_that_was_already_resumed_is_not_explained_by_its_old_marker():
    """No marker after the RESUME: the old one is history. MUTATION: ignore resumes in `find_anchor`."""
    old = [e for e in REAL if e["time"] < 1788845758]
    assert pr.find_anchor(old) is None
    assert pr.klipper_reason(old)["kind"] == "unknown"


def test_a_pause_and_resume_a_minute_earlier_is_not_the_reason_for_a_run_out_now():
    """The app paused and resumed the print 60 s before the filament ran out. The hub watched the run-out pause begin.
    It is a run-out, not "Paused from PrinterPilot". MUTATION: drop the resume check in `find_anchor`'s seen_at branch."""
    log = [L("command", "PAUSE", 0), L("response", "// Print paused", 0.2), L("command", "RESUME", 20),
           L("response", "// Print resumed", 20.2), L("response", "// Filament Runout detected: filament_sensor", 60),
           L("response", "// Print paused: no filament detected. Load more filament, then resume.", 60.1)]
    assert pr.find_anchor(log, seen_at=E0 + 61) is None
    assert pr.klipper_reason(log, seen_at=E0 + 61)["kind"] == "runout"


def test_skipped_objects_turn_a_sovol_clog_into_a_probable_false_alarm():
    """MUTATION: drop the `skipped > 0` branch and the sentence goes back to 'the nozzle is clogged'."""
    r = pr.klipper_reason(REAL, skipped=4)
    assert r["kind"] == "clog_after_skip"
    assert r["text"].startswith("Paused by the printer's clog check. This is probably a false alarm caused by skipping "
                                "objects; the printer counts the skipped parts' filament as extruded.")
    assert pr.klipper_reason(REAL, skipped=0)["kind"] == "clog"


def test_unknown_is_a_sentence_and_never_blank():
    for entries in (None, [], [L("response", "ok", 0)]):
        r = pr.klipper_reason(entries)
        assert r["kind"] == "unknown" and r["text"] == "Paused, the printer didn't say why."


@pytest.mark.parametrize("line,kind", [
    ("// Filament Sensor filament_sensor: runout detected", "runout"),
    ("// Filament motion sensor: filament is jammed", "jam"),
    ("!! Heater extruder not heating at expected rate", "error"),
])
def test_other_printer_words_are_recognised(line, kind):
    r = pr.klipper_reason([L("response", line, 0), L("response", "// Pause Print!", 0.1)], seen_at=E0 + 1)
    assert r["kind"] == kind
    assert "{" not in r["text"] and r["text"].endswith(".") or r["text"].endswith("resume.")


def test_a_filament_change_command_and_a_bare_pause_command():
    assert pr.klipper_reason([L("command", "M600", 0)])["kind"] == "filament_change"
    assert pr.klipper_reason([L("command", "PAUSE", 0)])["kind"] == "pause_command"


def test_the_u1s_park_extruder_chatter_is_not_an_error():
    """The U1 prints 'park extruder1 !!!' on every tool change. Only a line that STARTS with '!!' is an error.
    MUTATION: test `'!!' in msg` instead of startswith and this goes red."""
    e = [L("response", "// park extruder1 !!!", 0), L("response", "// Pause Print!", 0.1)]
    assert pr.klipper_reason(e)["kind"] == "macro_pause"


def test_the_printers_own_message_field_wins():
    r = pr.klipper_reason(REAL, message="Filament tangled on spool 2")
    assert r["kind"] == "printer_message" and "Filament tangled on spool 2" in r["text"]


def test_an_empty_filament_sensor_is_a_reason_when_nothing_else_is():
    s = {"filament_switch_sensor fs": {"enabled": True, "filament_detected": False}}
    assert pr.klipper_reason([], seen_at=E0, sensors=s)["kind"] == "sensor"


def test_a_pause_this_hub_sent_is_credited_to_printerpilot_but_never_over_a_clog():
    bare = pr.klipper_reason([L("command", "PAUSE", 0)])
    assert pr.with_audit(bare, _rows_at(E0 + 3), E0)["kind"] == "app"
    clog = pr.klipper_reason(REAL)
    assert pr.with_audit(clog, _rows_at(PAUSED_AT + 2), PAUSED_AT)["kind"] == "clog"
    assert pr.with_audit(bare, _rows_at(E0 + 9999), E0)["kind"] == "pause_command"       # not near: no credit
    refused = [{**_rows_at(E0)[0], "decision": "confirm_required"}]
    assert pr.with_audit(bare, refused, E0)["kind"] == "pause_command"


def _rows_at(epoch):
    from datetime import datetime, timezone
    return [{"action": "pause", "decision": "sent", "printer": "sv08-max",
             "ts": datetime.fromtimestamp(epoch, timezone.utc).isoformat().replace("+00:00", "Z")}]


def test_bambu_code_alerts_give_the_reason_and_say_whether_they_are_already_on_the_card():
    serious = [{"id": "print-error-05008057", "level": "error", "text": "Filament ran out."}]
    r = pr.from_printer_codes(serious)
    assert r["text"] == "Paused by the printer: Filament ran out." and r["on_card"] is True
    info = [{"id": "hms-0300", "level": "info", "text": "Door open."}]
    assert pr.from_printer_codes(info)["on_card"] is False
    assert pr.from_printer_codes([{"id": "print-message", "level": "warn", "text": "x"}]) is None


# ---------------------------------------------------------------- the Klipper driver, against a fake Moonraker
class FakeKlipper:
    def __init__(self, store, skipped=(), clog_check=False):
        self.state, self.store, self.skipped, self.gets = "printing", store, list(skipped), 0
        self.clog_check, self.scripts = clog_check, []
        self.flag = False                       # gcode_macro variables.is_manual_feeding, as the printer holds it
        self.sensors: dict = {}                 # {"filament_switch_sensor x": {enabled, filament_detected}}

    async def objs(self, r):
        return web.json_response({"result": {"objects": ["print_stats", "exclude_object"]}})

    async def script(self, r):
        script = (await r.json())["script"]
        self.scripts.append(script)
        if "VARIABLE=is_manual_feeding VALUE=True" in script:
            self.flag = True
        if "VARIABLE=is_manual_feeding VALUE=False" in script:
            self.flag = False
        return web.json_response({"result": "ok"})

    async def query(self, r):
        asked = {k: v for k, v in self.sensors.items() if k in r.query}
        if asked:
            return web.json_response({"result": {"status": asked}})
        if "configfile" in r.query:
            return web.json_response({"result": {"status": {"configfile": {"settings": (
                {"delayed_gcode check_nozzle_clog": {"gcode": "x"},
                 "gcode_macro variables": {"variable_is_manual_feeding": "False"}} if self.clog_check else {"extruder": {}})}}}})
        if "gcode_macro variables" in r.query:
            return web.json_response({"result": {"status": {"gcode_macro variables": {"is_manual_feeding": self.flag}}}})
        if "exclude_object" in r.query:
            names = [f"D{i}" for i in range(6)]
            return web.json_response({"result": {"status": {"exclude_object": {
                "objects": [{"name": n} for n in names], "excluded_objects": self.skipped, "current_object": "D5"}}}})
        return web.json_response({"result": {"status": {"print_stats": {"state": self.state, "filename": "x.gcode",
                                                                         "message": ""},
                                                        "webhooks": {"state": getattr(self, "wh", "ready")}}}})

    async def gstore(self, r):
        self.gets += 1
        return web.json_response({"result": {"gcode_store": self.store}})

    async def webcams(self, r): return web.json_response({"result": {"webcams": []}})


async def klipper(store, skipped=(), clog_check=False):
    fk = FakeKlipper(store, skipped, clog_check)
    app = web.Application()
    app.router.add_get("/printer/objects/list", fk.objs)
    app.router.add_get("/printer/objects/query", fk.query)
    app.router.add_get("/server/gcode_store", fk.gstore)
    app.router.add_get("/server/webcams/list", fk.webcams)
    app.router.add_post("/printer/gcode/script", fk.script)
    srv = TestServer(app)
    await srv.start_server()
    d = MoonrakerDriver({"id": "sv08-max", "family": "moonraker"}, f"127.0.0.1:{srv.port}", {})
    d._session = aiohttp.ClientSession()
    d._objects_list = {"print_stats", "exclude_object"}
    return fk, d, srv


async def poll(d):
    d._state_at = 0
    return await d.status()


async def close(d, srv):
    await d._session.close()
    await srv.close()


def reason_alerts(p):
    return [a for a in p["alerts"] if a["id"].startswith("pause-reason")]


async def test_a_hub_that_restarted_mid_pause_still_says_why_from_the_real_console():
    """The deploy case: the first look at the printer is already a pause. MUTATION: remove the
    `_note_pause_reason` call in `status` and there is no alert."""
    fk, d, srv = await klipper(REAL)
    try:
        fk.state = "paused"
        p = await poll(d)
        (a,) = reason_alerts(p)
        assert a["id"] == f"pause-reason-{int(PAUSED_AT)}" and a["level"] == "warn"
        assert "clogged" in a["text"] and "255" in a["text"]
        assert a["at"].startswith("2026-09-10T02:43:47")                      # the pause, not the hub's restart
        assert p["pause_reason"]["kind"] == "clog" and "pause_pending" not in p
        n = fk.gets
        p2 = await poll(d)
        assert fk.gets == n and reason_alerts(p2)[0]["id"] == a["id"]         # settled: not re-read every tick
    finally:
        await close(d, srv)


async def test_the_driver_says_false_alarm_when_objects_were_skipped():
    fk, d, srv = await klipper(REAL, skipped=["D1", "D2", "D3", "D4"])
    try:
        await poll(d)
        fk.state = "paused"
        p = await poll(d)
        assert p["pause_reason"]["kind"] == "clog_after_skip" and "false alarm" in reason_alerts(p)[0]["text"]
        assert "switches that check off" in reason_alerts(p)[0]["text"]
    finally:
        await close(d, srv)


async def test_a_pause_with_no_words_waits_then_says_the_printer_did_not_say_why(monkeypatch):
    """Witnessed pause, empty log: no alert while it may still arrive, then the honest sentence, once.
    MUTATION: drop the pending branch and an 'unknown' row is raised on the first tick."""
    from printerpilot_hub.drivers import moonraker
    fk, d, srv = await klipper([])
    try:
        await poll(d)
        fk.state = "paused"
        p = await poll(d)
        assert p.get("pause_pending") is True and not reason_alerts(p) and "pause_reason" not in p
        monkeypatch.setattr(moonraker, "PAUSE_SETTLE_S", 0.0)
        p = await poll(d)
        assert p["pause_reason"]["text"] == "Paused, the printer didn't say why." and len(reason_alerts(p)) == 1
    finally:
        await close(d, srv)


async def test_resuming_removes_the_reason_and_the_next_pause_gets_its_own():
    fk, d, srv = await klipper(REAL)
    try:
        fk.state = "paused"
        first = reason_alerts(await poll(d))[0]["id"]
        fk.state = "printing"
        assert not reason_alerts(await poll(d))
        assert d._reason_ep is None
        fk.state = "paused"
        fk.store = REAL + [L("response", "// Filament Sensor fs: runout detected", 0)]
        fk.store[-1]["time"] = PAUSED_AT + 5000
        fk.store.append({"type": "response", "message": "// Pause Print!", "time": PAUSED_AT + 5000.1})
        fk.store.insert(-2, {"type": "command", "message": "RESUME", "time": PAUSED_AT + 100})
        p = await poll(d)
        assert p["pause_reason"]["kind"] == "runout" and reason_alerts(p)[0]["id"] != first
    finally:
        await close(d, srv)


# ---------------------------------------------------------------- the hub: audit, Bambu, the alert's life, the push, the timeline
def bare_manager(rows=()):
    m = Manager.__new__(Manager)
    m._pause_first = {}
    m.audit_rows = lambda pid: list(rows)
    return m


def test_a_bambu_pause_with_a_code_reuses_the_code_and_adds_no_second_alert():
    m = bare_manager()
    p = {"state": "paused", "alerts": [{"id": "print-error-05008057", "at": "x", "level": "error", "text": "Filament ran out."}]}
    m._explain_pause("a1", p)
    assert p["pause_reason"]["text"] == "Paused by the printer: Filament ran out." and len(p["alerts"]) == 1


def test_a_bambu_pause_with_no_code_says_it_did_not_say_why():
    """MUTATION: remove the fallback in `_explain_pause` and a code-less pause has no reason at all."""
    m = bare_manager()
    p = {"state": "paused", "alerts": []}
    m._explain_pause("a1", p)
    assert p["pause_reason"]["text"] == "Paused, the printer didn't say why."
    assert [a["id"] for a in p["alerts"]] == ["pause-reason"] and p["alerts"][0]["level"] == "warn"


def test_a_pause_sent_from_the_app_is_credited_to_printerpilot_for_the_klipper_and_bambu_paths():
    import time as _t
    m = bare_manager(_rows_at(_t.time()))
    p = {"state": "paused", "alerts": []}
    m._explain_pause("a1", p)
    assert p["pause_reason"]["text"] == "Paused from PrinterPilot."
    k = {"state": "paused", "alerts": [{"id": "pause-reason-5", "at": "x", "level": "warn", "text": "old"}],
         "pause_reason": {"kind": "macro_pause", "text": "old", "at": _t.time()}}
    m._explain_pause("sv08-max", k)
    assert k["alerts"][0]["text"] == "Paused from PrinterPilot."


def test_a_pending_driver_reason_is_not_papered_over_and_a_running_printer_is_untouched():
    m = bare_manager()
    p = {"state": "paused", "alerts": [], "pause_pending": True}
    m._explain_pause("sv08-max", p)
    assert "pause_reason" not in p and p["alerts"] == []
    r = {"state": "printing", "alerts": []}
    m._explain_pause("sv08-max", r)
    assert "pause_reason" not in r


def test_the_audit_log_is_read_from_the_end_for_one_printer(tmp_path):
    a = AuditLog(tmp_path / "audit.jsonl")
    a.write(printer="sv08-max", action="pause", decision="sent")
    a.write(printer="u1", action="pause", decision="sent")
    assert [r["printer"] for r in a.recent("sv08-max")] == ["sv08-max"]
    assert AuditLog(tmp_path / "none.jsonl").recent("x") == []


def test_the_push_carries_the_reason_not_the_generic_line():
    """MUTATION: put the old 'Resume it once you have dealt with the reason.' back and this goes red."""
    p = {"name": "SV08 Max", "job": {"file": "d.gcode"}, "pause_reason": {"kind": "clog", "text": "Paused by the printer: it thinks the nozzle is clogged."}}
    title, body = pn.words(p, "print_paused")
    assert title == "Print paused" and "nozzle is clogged" in body
    _, body = pn.words({"name": "SV08 Max", "job": {"file": "d.gcode"}}, "print_paused")
    assert "didn't say why" in body


T = 1_760_800_000.0


def test_the_reason_alert_ends_as_the_pause_ended_not_as_no_longer_reported(tmp_path):
    """MUTATION: remove the PAUSE_REASON branch in `alert_state.advance` and it reads 'No longer reported'."""
    s = HubState(path=tmp_path / "hub_state.json")
    job = {"file": "d.gcode", "started_at": "2026-10-21T00:00:00Z"}
    a = {"id": "pause-reason-5", "at": "2026-09-10T02:43:47Z", "level": "warn", "text": "Paused by the printer: x."}
    live = s.merge_alerts("sv", [a], printer_state="paused", job=job, now=T)
    assert live[0]["level"] == "warn"
    after = s.merge_alerts("sv", [], printer_state="printing", job=job, now=T + 60)
    assert after[0]["level"] == "info" and after[0]["text"].startswith("The pause ended")
    ended = s.merge_alerts("sv", [], printer_state="error", job=job, now=T + 120)
    assert "stopped your print" not in ended[0]["text"]


def test_the_timeline_records_the_plain_reason_in_words_build_34_already_shows(lg):
    """The pause log's wire word is `printer_command`, which build 34 renders as 'Paused. <said>'.
    MUTATION: drop 'pause_reason' from OBSERVED_SOURCES (or its mapping in the pause log) and `said` is None."""
    a = lg.start_attempt("sv08-max", started_at=T0)
    text = pr.klipper_reason(REAL)["text"]
    lg.sync_pause(a, True, at_epoch=T0.timestamp() + 10, layer=15, observed={"source": "pause_reason", "text": text})
    [p] = lg.attempt(a)["pause_log"]
    assert (p["why"], p["said"]) == ("printer_command", text)


from test_pause_truth import sim_rec  # noqa: E402,F401
from test_fix_it_dont_report_it import _recorded  # noqa: E402


async def test_end_to_end_the_recorder_files_the_clog_sentence_on_the_timeline(sim_rec, lg):
    """The recorder takes the hub's `pause_reason` off the status and gives it to the ledger.
    MUTATION: delete the `pause_reason` block before `sync_pause` in recorder.py and `said` is None."""
    sim, rec = sim_rec
    text = pr.klipper_reason(REAL)["text"]
    sim.p.update(pause_reason={"kind": "clog", "text": text, "at": PAUSED_AT})
    p = await _recorded((sim, rec), lg, None)
    assert (p["why"], p["said"]) == ("printer_command", text)


async def test_the_status_says_whether_the_printer_has_the_clog_check_so_the_skip_sheet_can_say_so():
    """MUTATION: delete the `p["clog_check"] = True` line and the skip sheet never mentions it."""
    fk, d, srv = await klipper([], clog_check=True)
    try:
        assert (await poll(d)).get("clog_check") is True
    finally:
        await close(d, srv)
    fk, d, srv = await klipper([], clog_check=False)
    try:
        assert "clog_check" not in await poll(d)
    finally:
        await close(d, srv)


async def test_manager_printer_gives_every_paused_printer_a_reason():
    """The whole path a status request takes. MUTATION: delete the `_explain_pause` call in `Manager.printer`."""
    class Fake:
        async def status(self):
            return {"id": "a1", "state": "paused", "alerts": [], "online": True}
    m = Manager(None)
    m.entries, m.drivers, m.connected = {"a1": {"host": "h"}}, {"a1": Fake()}, {"a1"}
    p = await m.printer("a1")
    assert p["pause_reason"]["text"] == "Paused, the printer didn't say why."
    assert [a["id"] for a in p["alerts"]] == ["pause-reason"]


def test_an_empty_sensor_outranks_a_bare_pause_command_and_motion_sensors_count():
    """an empty sensor means the printer needs filament before it can resume, whatever was typed.
    MUTATION: put the sensor check back after the pause-command check in `klipper_reason`."""
    log = [L("command", "PAUSE", 10.0)]
    s = {"filament_switch_sensor fs": {"enabled": True, "filament_detected": False}}
    assert pr.klipper_reason(log, seen_at=E0 + 10, sensors=s)["kind"] == "sensor"
    m = {"filament_motion_sensor encoder": {"enabled": True, "filament_detected": False}}
    r = pr.klipper_reason([], seen_at=None, sensors=m)
    assert r["kind"] == "sensor" and "encoder" in r["text"] and "reads no filament" in r["text"]
    ok = {"filament_switch_sensor fs": {"enabled": True, "filament_detected": True}}
    assert pr.klipper_reason(log, seen_at=E0 + 10, sensors=ok)["kind"] == "pause_command"


@pytest.mark.parametrize("sensor", ["filament_switch_sensor filament_sensor", "filament_motion_sensor encoder"])
async def test_a_hub_that_started_during_a_run_out_pause_says_run_out_from_the_sensor(sensor):
    """the SV08 sat paused with no filament and NO "Pause Print!" line, and the hub had not watched the pause begin, so it
    never read the sensors and both apps said "the printer didn't say why". The sensor's reading NOW is a run-out
    whenever the pause began. MUTATION: drop the sensor read in `_note_pause`'s not-witnessed branch."""
    fk, d, srv = await klipper([])
    fk.sensors = {sensor: {"enabled": True, "filament_detected": False}}
    d._objects_list = {"print_stats", "exclude_object", sensor}
    try:
        fk.state = "paused"
        p = await poll(d)
        assert p["pause_reason"]["kind"] == "sensor", p.get("pause_reason")
        assert "reads no filament" in p["pause_reason"]["text"]
        from printerpilot_hub import overview as O
        card = O.cards_for({**p, "id": "sv08", "name": "SV08 (garage)", "online": True,
                            "temps": {"bed": {"target": 60}}, "capabilities": ["resume"]})[0]
        assert card["kind"] == "paused_runout" and card["title"] == "SV08 (garage) paused: filament ran out"
        assert [b["action"] for b in card["buttons"]][:2] == ["load_filament", "resume"]
    finally:
        await close(d, srv)
