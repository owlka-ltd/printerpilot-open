"""THE HUB TELLS THE APPS THE TRUTH ABOUT STATE (workstream B).

Each test names the MUTATION that must turn it red. The bugs are the real ones snapshots: the H3C's camera warning
replacing its 97%-done print, "about 820 min", a pause the log could label but did not, the A1 shown Ready with twelve
slippers still on the plate, a one-hour test cut carrying a 23-hour header, pause notices still giving orders three
days after the print ended, and 59,000 camera 503s a day.
"""
from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace

import pytest

from printerpilot_hub import alert_state, camera_backoff, overview as O, pause_reason, plate, print_queue, truth
from printerpilot_hub.manager import Manager


def P(pid="h3c", name="Bambu H3C", state="printing", online=True, alerts=None, **kw):
    p = {"id": pid, "name": name, "state": state, "online": online, "alerts": alerts or [], "cameras": [{"id": "c"}],
         "capabilities": ["gcode_console", "resume", "start", "pause", "stop"], "temps": {"bed": {"target": 60}},
         "job": {"elapsed_s": 3600}, "heard_at": O._iso(time.time())}
    p.update(kw)
    return p


REC = {"id": "recording-stopped", "level": "error", "at": "2025-11-15T10:55:35Z",
       "text": "No pictures have been saved from Bambu H3C for about 820 min while it is printing."}


# ------------------------------------------------------------------------------------------- placement and severity
def test_a_card_sits_beside_a_live_print_and_replaces_an_idle_printer():
    """MUTATION: make `placement_of` always return "replace". The H3C's warning then takes the printing card's place again."""
    printing = O.cards_for(P(state="printing", alerts=[REC]))
    assert printing and all(c["placement"] == "beside" for c in printing)
    paused = O.cards_for(P(state="paused", pause_reason={"kind": "app", "text": "x"}))
    assert paused and all(c["placement"] == "beside" for c in paused)
    idle = O.cards_for(P(state="idle", alerts=[{"id": "hms-1", "level": "warn", "text": "A jam", "at": "2025-11-16T00:00:00Z"}]))
    assert idle and all(c["placement"] == "replace" for c in idle)


def test_a_recording_fault_is_information_and_never_makes_a_printer_need_you():
    """MUTATION: give the recording card severity "check". The headline then says "1 needs you: Bambu H3C check needed"
    over a print that is at 97% and fine, exactly as."""
    rows = O.build([P(alerts=[REC])], now=time.time())
    card = rows["cards"][0]
    assert card["kind"] == "recording_fault" and card["severity"] == "info" and card["placement"] == "beside"
    assert rows["printers"][0]["group"] == "on_track"
    assert rows["verdict"]["tone"] == "fine", rows["verdict"]


def test_a_card_age_is_counted_from_when_it_began_and_said_in_hours_and_days():
    """MUTATION: drop `_age_text` from the card. "about 820 min" is back, for a fault that is a day and a half old."""
    now = O._parse("2025-11-16T21:55:35Z")
    c = O.cards_for(P(alerts=[REC]), now=now)[0]
    assert "820 min" not in c["body"] and "about 35 hours" in c["body"], c["body"]
    # three days
    old = {**REC, "at": "2025-11-13T21:55:35Z"}
    assert "about 3 days" in O.cards_for(P(alerts=[old]), now=now)[0]["body"]
    # the span words themselves
    assert O.span_words(90) == "1 min" and O.span_words(5 * 3600) == "5 hours" and O.span_words(3600) == "1 hour"
    assert O.age_words(60 * 3600) == "2 days"


def test_the_recorder_says_its_own_minutes_in_hours():
    """MUTATION: put the raw minute count back in the recorder's sentence."""
    from printerpilot_hub.recorder import Recorder
    r = Recorder.__new__(Recorder)
    r._camera_recovery = None
    tr = SimpleNamespace(camera_id="")
    text = r._silent_camera_text(tr, "Bambu H3C", 820, 820 * 60)
    assert "about 13 hours" in text and "820" not in text


# --------------------------------------------------------------------------------------- done, plate and the verdict
def test_a_finished_print_with_the_part_still_on_the_plate_is_done_and_counts_in_the_headline():
    """MUTATION: drop the plate test in `group_of`. The A1 reads Ready (group "ready") with twelve slippers on it."""
    a1 = P(pid="a1", name="Bambu A1", state="complete", plate={"state": "occupied", "since": "2025-11-16T10:10:58Z", "file": "x"})
    out = O.build([a1, P(pid="sv", name="SV08 Max", state="idle")], now=time.time())
    row = out["printers"][0]
    assert row["group"] == "done" and row["short"] == "is done, take the part off" and row["plate"]["state"] == "occupied"
    assert out["verdict"]["headline"] == "1 needs you: Bambu A1 is done, take the part off"
    assert out["cards"] == []                       # not an alarm: no card
    cleared = O.build([{**a1, "plate": {"state": "clear"}}], now=time.time())
    assert cleared["printers"][0]["group"] == "ready"


# --------------------------------------------------------------------------- buttons the printer cannot carry out
def test_an_h3c_runout_offers_no_dead_buttons_and_says_the_real_way_out():
    """MUTATION: delete `_filter_buttons`. The H3C card offers Load filament / Resume / Stop, and every one of them fails."""
    h3c = P(state="paused", family="bambu", capabilities=["status", "camera", "files"],
            pause_reason={"kind": "runout", "text": "The filament in slot 2 ran out."})
    c = O.cards_for(h3c)[0]
    assert {b["action"] for b in c["buttons"]} <= {"open_camera"}
    assert "On the printer or in Bambu Handy: use filament from another slot, then tap Resume." in c["body"]
    assert c["printer_only"] is True
    # a printer that CAN act keeps every button and the plain body
    sv = O.cards_for(P(state="paused", pause_reason={"kind": "runout", "text": "Tray 2 ran out."}))[0]
    assert [b["action"] for b in sv["buttons"]] == ["load_filament", "resume", "stop"] and not sv["printer_only"]


# ------------------------------------------------------------------------------------------------- pause is known
class FakeForecast:
    def __init__(self, hit):
        self.hit = hit

    def expected_pause(self, pid, position=None, now=None):
        return self.hit


def manager_with(forecast=None, plates=None):
    m = object.__new__(Manager)
    m.pause_forecast, m.plates, m.job_started, m._pause_first = forecast, plates, None, {}
    return m


def paused_sv08(**kw):
    p = {"id": "sv08-max", "state": "paused", "online": True, "file_position": 9_000_000,
         "pause_reason": {"kind": "macro_pause", "text": pause_reason._plain("macro_pause"), "at": 1_797_121_983},
         "alerts": [{"id": "pause-reason-1763253183", "level": "warn", "text": pause_reason._plain("macro_pause")}],
         "job": {"file": "x.gcode", "started_at": "2025-11-13T12:27:06Z"},
         "temps": {"nozzles": [{"id": "extruder", "current": 27.0, "target": 0.0}], "bed": {"current": 24.4, "target": 0.0}}}
    p.update(kw)
    return p


def test_a_pause_that_lands_on_a_planned_pause_is_a_colour_change_not_a_mystery():
    """MUTATION: drop the forecast override in `_truth_of_state`. The Max's 00:33 colour change reads "Paused by a macro on
    the printer, which didn't say why", as it did."""
    p = paused_sv08()
    manager_with(FakeForecast({"kind": "colour_change", "label": "x", "command": "M600", "offset": 1})) \
        ._truth_of_state("sv08-max", p)
    assert p["pause_reason"]["kind"] == "colour_change" and "colour change" in p["pause_reason"]["text"]
    assert "didn't say why" not in p["alerts"][0]["text"] and "colour change" in p["alerts"][0]["text"]
    block = p["job"]["paused"]
    assert block["kind"] == "colour_change" and block["nozzle_hot"] is False and block["bed_hot"] is False
    assert block["since"] == truth._iso(1_797_121_983)                           # the log's own pause time
    assert O.cards_for({**p, "capabilities": ["resume", "stop"], "cameras": []})[0]["kind"] == "paused_colour"


def test_a_pause_the_printer_gave_a_cause_for_is_never_called_a_colour_change():
    """MUTATION: remove the PLANNABLE_KINDS test. A real clog that happens near a planned pause is called a colour change
    and the user swaps filament instead of checking the nozzle."""
    p = paused_sv08(pause_reason={"kind": "clog", "text": "clogged", "at": 1_797_121_983})
    manager_with(FakeForecast({"kind": "colour_change", "label": "x", "command": "M600", "offset": 1}))._truth_of_state("sv08-max", p)
    assert p["pause_reason"]["kind"] == "clog" and p["job"]["paused"]["kind"] == "error"


def test_no_forecast_witness_leaves_the_pause_reason_alone():
    p = paused_sv08()
    manager_with(FakeForecast(None))._truth_of_state("sv08-max", p)
    assert p["pause_reason"]["kind"] == "macro_pause" and p["job"]["paused"]["kind"] == "unknown"


def test_the_forecaster_recognises_a_pause_by_file_position_and_by_time(tmp_path):
    """MUTATION: make `expected_pause` return None. Both witnesses are gone and the override never fires."""
    from printerpilot_hub.pause_forecast import PauseForecaster, PauseScan, PlannedPause, Forecast
    f = PauseForecaster.__new__(PauseForecaster)
    q = PlannedPause(offset=1_000_000, command="M600", kind="colour_change", label="Colour change")
    f._scans = {"p": ("x.gcode", PauseScan(pauses=[q]))}
    f._last = {}
    f._clock = lambda: 5000.0
    assert f.expected_pause("p", 1_000_100)["command"] == "M600"          # at the planned byte
    assert f.expected_pause("p", 1_000_000 + 10_000_000) is None           # far past it: some other pause
    assert f.expected_pause("p", None) is None
    f._scans = {"p": ("x.gcode", None)}
    f._last = {"p": Forecast(pause=q, at=5000.0, earliest=4000.0, latest=6000.0, ratio=None, ratio_low=None, ratio_high=None,
                             whole_print_ratio=None, window_s=0, slicer_ahead_s=0)}
    assert f.expected_pause("p", None)["label"] == "Colour change"         # inside the forecast window, no scan yet
    f._clock = lambda: 9000.0
    assert f.expected_pause("p", None) is None                             # long after it


def test_job_paused_says_whether_the_heaters_are_off():
    """MUTATION: report `nozzle_hot` from the nozzle's target only (or always False). A U1 paused 3 h with its bed still
    holding 60 reads "bed off"."""
    p = paused_sv08(temps={"nozzles": [{"id": "e", "current": 31, "target": 0}, {"id": "e3", "current": 210, "target": 210}],
                           "bed": {"current": 60, "target": 60}})
    blk = truth.paused_block(p, 1_797_000_000, time.time())
    assert blk["nozzle_hot"] is True and blk["bed_hot"] is True
    assert truth.paused_block({**p, "state": "printing"}, None, time.time()) is None


def test_the_stage_the_driver_reports_names_a_door_or_a_runout():
    """Read defensively: before workstream A adds `job.stage` the kind comes from the reason alone."""
    assert pause_reason.paused_kind({"kind": "unknown"}, "Paused: front door open") == "door"
    assert pause_reason.paused_kind({"kind": "unknown"}, "Paused: filament ran out") == "runout"
    assert pause_reason.paused_kind({"kind": "unknown"}, None) == "unknown"
    assert pause_reason.paused_kind({"kind": "app"}, None) == "user"


# ---------------------------------------------------------------------------------------------- finish confidence
def test_a_test_cut_carrying_a_big_files_header_has_no_finish_time_until_pace_is_measured():
    """MUTATION: skip `header_contradicts_file`. The 1 h test cut says it finishes at 19:37 tomorrow (23 h), as."""
    job = {"file": "DOME_TOP_TEST_reprime-off-face_30layers_1h20.gcode", "total_layers": 722, "slicer_estimate_s": 82360.0,
           "eta_at": "2025-11-17T19:37:17Z", "eta_str": "Mon 19:37", "remaining_s": 78946, "eta_method": "slicer",
           "eta_confidence": 0.4}
    out = truth.finish_confidence(job)
    assert out["finish_confidence"] == "unknown" and out["eta_at"] is None and out["remaining_s"] is None and out["eta_str"] is None
    measured = truth.finish_confidence({**job, "eta_method": "pace"})
    assert measured["finish_confidence"] == "measured" and measured["eta_at"] == job["eta_at"]
    honest = truth.finish_confidence({"file": "Dragon_47h.gcode", "total_layers": 900, "slicer_estimate_s": 47 * 3600.0,
                                      "eta_at": "x", "remaining_s": 5, "eta_method": "slicer"})
    assert honest["finish_confidence"] == "header" and honest["eta_at"] == "x"
    assert truth.finish_confidence({"file": "a", "eta_method": None})["finish_confidence"] == "unknown"


def test_elapsed_is_filled_whenever_the_start_is_known_and_the_printer_did_not_say():
    """MUTATION: remove `fill_elapsed`. The H3C's job carries `elapsed_s: null` with a start time beside it."""
    now = O._parse("2025-11-16T12:00:00Z")
    job = {"started_at": "2025-11-16T10:00:00Z", "elapsed_s": None}
    assert truth.fill_elapsed(job, "printing", now)["elapsed_s"] == 7200
    assert truth.fill_elapsed({**job, "elapsed_s": 5}, "printing", now)["elapsed_s"] == 5
    assert truth.fill_elapsed(job, "complete", now)["elapsed_s"] is None          # an ended job is stopped elsewhere
    assert truth.fill_elapsed({"started_at": "2025-11-16T13:00:00Z"}, "printing", now).get("elapsed_s") is None


def test_a_print_with_no_reported_start_gets_the_hubs_own_record_of_it():
    """MUTATION: drop the `job_started` fallback."""
    m = manager_with()
    m.job_started = lambda pid: "2025-11-16T10:00:00Z"
    p = {"id": "k", "state": "printing", "online": True, "job": {"file": "x", "started_at": None}}
    m._truth_of_state("k", p)
    assert p["job"]["started_at"] == "2025-11-16T10:00:00Z" and p["job"]["elapsed_s"] > 0
    assert p["job"]["finish_confidence"] in ("header", "unknown")


# ---------------------------------------------------------------------------------------------------------- plate
def trk(tmp_path, t=[1_000_000.0]):
    return plate.PlateTracker(tmp_path / "plates.json", clock=lambda: t[0])


def pr(state, file="x.gcode", started="2025-11-16T08:00:48Z", **kw):
    return {"id": "a1", "state": state, "online": True, "job": {"file": file, "started_at": started}, **kw}


def test_the_plate_is_occupied_after_a_print_ends_and_clear_when_one_starts(tmp_path):
    """MUTATION: never set occupied on an end. The A1 stays Ready with its slippers on the plate."""
    t = trk(tmp_path)
    assert t.observe("a1", {"id": "a1", "state": "idle", "online": True})["state"] == "unknown"   # never seen: not "done"
    assert t.observe("a1", pr("printing"))["state"] == "clear"
    done = t.observe("a1", pr("complete", last_print={"ended_at": "2025-11-16T10:10:58Z"}))
    assert done["state"] == "occupied" and done["file"] == "x.gcode"
    assert t.observe("a1", pr("complete"))["state"] == "occupied"                    # stays so on every read
    assert t.observe("a1", pr("printing", file="y.gcode", started="2025-11-16T12:00:00Z"))["state"] == "clear"


def test_a_cancelled_or_failed_print_leaves_plastic_on_the_plate_too(tmp_path):
    for end in ("cancelled", "error"):
        t = trk(tmp_path / end)
        t.observe("a1", pr("printing"))
        assert t.observe("a1", pr(end))["state"] == "occupied", end


def test_a_klipper_print_that_ends_as_idle_is_still_seen_to_end(tmp_path):
    """The SV08 reads "idle" after a finished print (its own `complete` is calmed to idle). MUTATION: only look at
    `complete`/`cancelled`/`error`; the Max would never be done."""
    t = trk(tmp_path)
    t.observe("sv", {"id": "sv", "state": "printing", "online": True, "job": {"file": "d.gcode", "started_at": "2025-11-13T12:27:11Z"}})
    out = t.observe("sv", {"id": "sv", "state": "idle", "online": True, "job": None,
                           "last_print": {"file": "d.gcode", "started_at": "2025-11-13T12:27:11Z", "ended_at": "2025-11-16T05:47:07Z"}})
    assert out["state"] == "occupied" and out["since"] == "2025-11-16T05:47:07Z"
    assert t.observe("sv", {"id": "sv", "state": "idle", "online": True})["state"] == "occupied"


def test_plate_cleared_sticks_even_while_the_printer_keeps_saying_complete_and_survives_a_restart(tmp_path):
    """MUTATION: do not remember which print was cleared. The next read puts the part back on the plate."""
    t = trk(tmp_path)
    t.observe("a1", pr("printing"))
    t.observe("a1", pr("complete"))
    assert t.cleared("a1")["state"] == "clear"
    assert t.observe("a1", pr("complete"))["state"] == "clear"
    again = plate.PlateTracker(tmp_path / "plates.json", clock=lambda: 2_000_000.0)       # a hub restart
    assert again.observe("a1", pr("complete"))["state"] == "clear"
    still = plate.PlateTracker(tmp_path / "p2.json")
    still.observe("a1", pr("printing")); still.observe("a1", pr("complete"))
    assert plate.PlateTracker(tmp_path / "p2.json").observe("a1", pr("complete"))["state"] == "occupied"


async def test_the_plate_cleared_route_is_hub_bookkeeping_and_needs_no_printer(tmp_path):
    """MUTATION: have the route call a driver. It must work for a printer the hub cannot reach."""
    from printerpilot_hub import server
    t = trk(tmp_path)
    t.observe("a1", pr("printing")); t.observe("a1", pr("complete"))
    ctx = SimpleNamespace(manager=SimpleNamespace(entries={"a1": {}}, plates=t, get_driver=lambda pid: 1 / 0))
    req = SimpleNamespace(app={server.CTX: ctx}, match_info={"id": "a1"})
    r = await server.plate_cleared(req)
    assert r.status == 200 and json.loads(r.text)["plate"]["state"] == "clear"
    assert (await server.plate_cleared(SimpleNamespace(app={server.CTX: ctx}, match_info={"id": "no"}))).status == 404


# ---------------------------------------------------------------------------------------------------------- queue
def test_a_queued_job_waits_for_the_plate_to_be_cleared():
    """MUTATION: drop `not plate_occupied(printer)` from `free_to_start`. The queue offers the next job onto twelve slippers."""
    entry = {"id": "e1", "name": "Next", "kind": "file", "queue_id": "q", "prepared_for": {"printer_id": "a1"}}
    queues = [{"id": "q", "name": "All printers", "printers": "all"}]
    free = {"id": "a1", "name": "Bambu A1", "online": True, "state": "complete", "capabilities": ["start"], "alerts": [],
            "plate": {"state": "occupied"}}
    assert print_queue.ready_prompts([entry], [free], queues=queues) == []
    why = print_queue.blocked_reasons([entry], [free], [], queues=queues)
    assert why["e1"] == "Waiting: take the last print off Bambu A1, then tap Plate cleared."
    ok = {**free, "plate": {"state": "clear"}}
    assert len(print_queue.ready_prompts([entry], [ok], queues=queues)) == 1


# --------------------------------------------------------------------------------------------- past-tense notices
def test_a_pause_notice_for_a_pause_that_is_over_gives_no_orders():
    """MUTATION: drop the pause-reason branch in `alert_state._past_tense`. "Check the camera before resuming" is still
    on a notice three days after the print ended."""
    for kind, said in (("colour_change", "colour change"), ("clog", "clogged"), ("runout", "ran out"), ("jam", "jammed"),
                       ("sensor", "read no filament"), ("macro_pause", "macro"), ("unknown", "say why")):
        text = pause_reason._plain(kind, extruded=None, name="e1_filament", said="x")
        out = pause_reason.past_tense(text, 1_797_121_983)
        assert out.startswith("It paused at ") and ":" in out[:20], (kind, out)
        low = out.lower()
        assert "before resuming" not in low and "then resume" not in low and "check the" not in low, (kind, out)
    assert pause_reason.past_tense(pause_reason._plain("colour_change"), None) == "It paused for a colour change."
    row = {"id": "pause-reason-1", "at": "2025-11-16T00:33:03Z", "level": "warn", "text": pause_reason._plain("colour_change"),
           "resolved_at": "2025-11-16T00:43:03Z", "resolution": "print_ended"}
    served = alert_state.served(row, now=alert_state.epoch_of("2025-11-16T21:00:00Z"))
    assert served["live"] is False and served["level"] == "info"
    assert "for a colour change" in served["text"] and "Swap the filament" not in served["text"]


# ---------------------------------------------------------------------------------------------------- the camera
def test_a_camera_that_failed_is_remembered_with_a_growing_wait():
    """MUTATION: never remember. The Mac app's retry loop reaches the printer every time (59,000 503s a day)."""
    t = [100.0]
    b = camera_backoff.CameraBackoff(clock=lambda: t[0])
    assert b.retry_in("c") is None
    assert b.failed("c") == 2 and b.retry_in("c") == 2
    assert b.failed("c") == 2                    # a request already in flight does not lengthen it
    t[0] += 2.5
    assert b.retry_in("c") is None
    assert b.failed("c") == 4
    for _ in range(10):
        t[0] += 100
        b.failed("c")
    assert b.retry_in("c") <= 60
    b.worked("c")
    assert b.retry_in("c") is None


async def test_a_camera_that_just_failed_is_answered_503_at_once_with_retry_after():
    """MUTATION: remove the `_camera_waiting` check from `cam_live`. The second ask reaches the printer again and waits."""
    from printerpilot_hub import server
    calls = []

    class Cams:
        async def snapshot(self, cid):
            calls.append(cid)
            raise OSError("camera unreachable")

        async def subscribe(self, cid):
            if False:
                yield b""

    server._CAMERA_BACKOFF = camera_backoff.CameraBackoff()
    ctx = SimpleNamespace(manager=SimpleNamespace(driver_for_camera=lambda cid: object()), cameras=Cams())
    req = SimpleNamespace(app={server.CTX: ctx}, match_info={"camera_id": "bambu-h3c-cam"})
    first = await asyncio.wait_for(server.cam_snapshot(req), 5)
    assert first.status == 503 and first.headers["Retry-After"] == "2" and calls == ["bambu-h3c-cam"]
    started = time.monotonic()
    again = await server.cam_snapshot(req)
    live = await server.cam_live(req)
    assert again.status == live.status == 503 and live.headers["Retry-After"] in ("1", "2")
    assert calls == ["bambu-h3c-cam"], "the printer was not asked again"
    assert time.monotonic() - started < 0.5
    assert json.loads(live.text)["retry_after_s"] >= 1
    server._CAMERA_BACKOFF = camera_backoff.CameraBackoff()


# ---------------------------------------------------------------------------------------------------------- push
async def test_an_activity_token_both_apns_hosts_reject_is_dropped():
    """MUTATION: remove the BadDeviceToken drop in `send_live_activity`. A dead activity token is sent to every ten
    minutes for ever."""
    from test_push import FakeState, FakeTransport, sender

    class St(FakeState):
        def __init__(self):
            super().__init__()
            self.acts = {"DEAD_ACTIVITY_TOKEN_000000000001"}

        def drop_activity(self, token):
            gone = token in self.acts
            self.acts.discard(token)
            return gone

    st = St()
    s, t = sender(st, transport=FakeTransport((400, '{"reason":"BadDeviceToken"}')))
    out = await s.send_live_activity(activity_token="DEAD_ACTIVITY_TOKEN_000000000001", content_state={"p": 1})
    assert out.ok is False and out.dropped is True and st.acts == set()
    assert len(t.calls) == 2, "both hosts were tried first"


async def test_apple_saying_unregistered_or_expired_drops_the_phone_whatever_the_status():
    """MUTATION: key the drop on status 410 only."""
    from test_push import FakeState, FakeTransport, sender
    st = FakeState(tokens=("GONE_TOKEN_000000000000000000002",))
    s, _ = sender(st, transport=FakeTransport((400, '{"reason":"ExpiredToken"}')))
    out = await s.send(event="print_finished", title="Done", body="x")
    assert out[0].dropped is True and st.devices() == []


def test_only_a_pause_with_no_cause_of_its_own_can_be_restated_as_a_colour_change():
    """MUTATION: drop the PLANNABLE_KINDS guard in `pause_reason.as_colour_change`."""
    clog = {"kind": "clog", "text": "clogged", "at": 1}
    assert pause_reason.as_colour_change(clog) == clog
    out = pause_reason.as_colour_change({"kind": "macro_pause", "text": "x", "at": 1})
    assert out["kind"] == "colour_change" and out["at"] == 1


def test_the_drivers_stage_pause_kind_decides_the_pause_kind_unless_the_hub_matched_a_planned_pause():
    """MUTATION: ignore `job.stage_pause_kind`. A Bambu door pause reads "unknown"."""
    p = paused_sv08(pause_reason={"kind": "unknown", "text": "x", "at": None}, job={"file": "x", "stage_pause_kind": "door"})
    assert truth.paused_block(p, 1.0, time.time())["kind"] == "door"
    p["pause_reason"] = {"kind": "colour_change", "text": "x", "at": None}
    assert truth.paused_block(p, 1.0, time.time())["kind"] == "colour_change"


def test_the_same_file_printed_again_leaves_the_plate_occupied_when_it_ends(tmp_path):
    """MUTATION: keep `cleared_key` when a print starts. The second slippers print ends "clear" with the part on the plate."""
    t = trk(tmp_path)
    t.observe("a1", pr("printing"))
    t.observe("a1", pr("complete"))
    t.cleared("a1")
    t.observe("a1", pr("printing", started="2025-11-17T08:00:00Z"))
    assert t.observe("a1", pr("complete", started="2025-11-17T08:00:00Z"))["state"] == "occupied"


def test_a_start_time_that_wobbles_does_not_undo_plate_cleared(tmp_path):
    """MUTATION: put `started_at` back into the plate key. A Moonraker start is computed from the clock and moves every read;
    across a minute boundary the cleared plate read "done" again (the made-up workshop's Voron)."""
    t = trk(tmp_path)
    t.observe("v", pr("complete", started="2025-11-16T20:01:59Z"))
    assert t.cleared("v")["state"] == "clear"
    assert t.observe("v", pr("complete", started="2025-11-16T20:02:31Z"))["state"] == "clear"


# ------------------------------------------------------------------------------------------------ polish round 2
def test_an_idle_printer_that_falls_into_error_does_not_leave_a_part_on_the_plate(tmp_path):
    """MUTATION: drop the `state == "error"` guard in `PlateTracker._observe`. A Klipper that was never printing and goes
    into `error` reads "occupied", and Home says "Done, take the part off" about a plate nothing was printed on."""
    t = trk(tmp_path)
    idle_error = {"id": "a1", "state": "error", "online": True, "job": None}
    assert t.observe("a1", idle_error)["state"] == "unknown"
    # An idle printer that had been left clear stays clear, too.
    t.cleared("a1")
    assert t.observe("a1", idle_error)["state"] == "clear"
    # A print that really was running and then errors DOES leave plastic behind (the existing rule, unchanged).
    t2 = trk(tmp_path / "b")
    t2.observe("a1", pr("printing"))
    assert t2.observe("a1", pr("error"))["state"] == "occupied"
    # And an error that still names the job's file is a print that failed.
    t3 = trk(tmp_path / "c")
    assert t3.observe("a1", pr("error"))["state"] == "occupied"


def test_relabelling_a_pause_as_a_colour_change_keeps_the_rest_of_the_reason():
    """MUTATION: rebuild the dict from ("kind", "text", "at") again. `on_card` (and every other key the driver put on the
    reason) is dropped when the forecast turns the pause into a colour change."""
    p = paused_sv08()
    p["pause_reason"] = {**p["pause_reason"], "on_card": True, "said": "M600"}
    manager_with(FakeForecast({"kind": "colour_change", "label": "x", "command": "M600", "offset": 1}))._truth_of_state("sv08-max", p)
    r = p["pause_reason"]
    assert r["kind"] == "colour_change" and "colour change" in r["text"]
    assert r["on_card"] is True and r["said"] == "M600" and r["at"] == 1_797_121_983


_AGE = __import__("re").compile(r"\b\d+\s*(s|sec|min|minutes?|h|hr|hours?|days?)\b|\bago\b", __import__("re").I)


def test_no_pause_text_carries_an_age_because_the_apps_show_it_from_job_paused_since():
    """MUTATION: put "paused 3 h" (or any age) into a pause sentence. The app's "Paused 3 h" line and the hub's words then
    say the hours twice, and the two drift apart as the clock moves."""
    said = {"said": "Filament runout", "name": "filament_sensor", "extruded": 3}
    for kind in ("clog", "clog_after_skip", "runout", "jam", "error", "printer_message", "filament_change", "sensor",
                 "colour_change", "app", "pause_command", "macro_pause", "unknown"):
        assert not _AGE.search(pause_reason._plain(kind, **said)), kind
    p = paused_sv08(pause_reason={"kind": "colour_change", "text": pause_reason._plain("colour_change"), "at": time.time() - 3 * 3600})
    blk = truth.paused_block(p, None, time.time())
    assert blk["since"] and not _AGE.search(blk["text"]), blk
    for card in O.cards_for({**p, "capabilities": ["resume", "stop"], "cameras": []}):
        assert not _AGE.search(card["title"] + " " + (card["body"] or "")), card


def test_a_camera_fault_says_the_same_age_on_the_card_and_on_the_printers_alert():
    """MUTATION: drop `overview.age_text_of_alerts` from the manager. The Home strip says "about 35 hours" and the printer page's
    alert still says the "about 13 hours" it was written with."""
    now = O._parse("2025-11-16T21:55:35Z")
    alert = {**REC, "text": "No pictures have been saved from Bambu H3C for about 13 hours while it is printing."}
    card = O.cards_for(P(alerts=[alert]), now=now)[0]
    page = O.age_text_of_alerts([alert, {"id": "x", "text": "about 3 min"}], now)
    assert "about 35 hours" in card["body"] and "about 35 hours" in page[0]["text"]
    assert page[1]["text"] == "about 3 min"                            # only the recorder's alert is re-counted


def test_a_recorder_strip_reads_as_information_and_does_not_turn_the_headline_into_an_alarm():
    """MUTATION: drop the reassurance from the card body, or let the info card count as a problem."""
    now = O._parse("2025-11-16T21:55:35Z")
    c = O.cards_for(P(alerts=[REC]), now=now)[0]
    assert c["severity"] == "info" and c["body"].endswith("The print itself is not affected.")
    row = O.build([P(alerts=[REC])], now=time.time())
    assert row["printers"][0]["group"] == "on_track"
    assert "fine" in row["verdict"]["headline"]


def test_the_error_card_dismisses_in_the_same_word_as_every_other_card():
    """MUTATION: call it "Clear" again. Home said Dismiss and the printer page said Clear for the same act."""
    cards = O.cards_for(P(state="error", alerts=[{"id": "print-error-1", "level": "error", "text": "Heater failed"}]))
    labels = {b["action"]: b["label"] for c in cards for b in c["buttons"]}
    assert labels.get("clear") == "Dismiss", labels


def test_a_colour_change_card_does_not_say_its_title_again_in_its_body():
    """MUTATION: pass the pause text through unchanged. "SV08 paused for a colour change" is followed by "Paused for a colour
    change. Swap the filament, then resume." (the render)."""
    p = paused_sv08(pause_reason={"kind": "colour_change", "text": pause_reason._plain("colour_change"), "at": 1_797_121_983})
    c = O.cards_for({**p, "capabilities": ["resume", "stop"], "cameras": []})[0]
    assert c["kind"] == "paused_colour" and c["body"] == "Swap the filament, then resume."


def test_a_header_that_contradicts_the_file_does_not_leave_its_layer_count_on_the_job():
    """MUTATION: drop the total_layers clearing in `truth.finish_confidence`. The apps say "layer 3 of 722" about a 30-layer cut."""
    job = {"file": "DOME_TOP_TEST_30layers_1h20.gcode", "total_layers": 722, "layer": 3, "eta_method": "slicer",
           "eta_at": "2025-11-18T00:00:00Z", "remaining_s": 82000, "slicer_estimate_s": 82360.0}
    out = truth.finish_confidence(job)
    assert out["finish_confidence"] == "unknown" and out["total_layers"] is None and out["layer"] == 3
