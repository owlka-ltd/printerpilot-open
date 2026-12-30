"""A print the printer REFUSED at the start reads as a failure, never as "Print finished" (H3C, 00:32).

What happened: the H3C turned a file down at the start with print error 0502-4014, "The slice file is incomplete ...
please re-slice". The hub's alert carried no `kind`, so the app filed it by its words, and "inCOMPLETE" matched
"complete": the phone said "Print finished" with a tick, "Take the plate off when you are ready. The bed is still hot."
And the shutdown push said "stopped mid-print ... at layer 102", the PREVIOUS print's layer. Nothing had printed.

Each test names the MUTATION that turns it red."""
import json
import time

from printerpilot_hub import alert_state, shutdown_incident
from printerpilot_hub.drivers import bambu as B

REFUSED = 0x05024014
MEANING = ("The slice file is incomplete. To prevent collisions or abnormal heating during device operation, please "
           "re-slice the model and start the job.")


def alerts(state, **kw):
    out = B.parse_status(state, printer_id="h3c", describe_error=lambda code: MEANING, **kw)
    return [a for a in out["alerts"] if a["id"].startswith("print-error-")]


def test_an_error_that_ended_the_print_says_so_by_kind():
    """MUTANT: drop the `kind` stamp in `parse_status`."""
    (a,) = alerts({"gcode_state": "FAILED", "print_error": REFUSED})
    assert a["kind"] == "print_failed"


def test_a_refused_start_says_it_did_not_start_with_the_printers_reason():
    """MUTANT: drop the `never_ran` branch -- the text is the bare "reported a problem"."""
    (a,) = alerts({"gcode_state": "FAILED", "print_error": REFUSED}, never_ran=True)
    assert a["text"].startswith("Didn't start: the printer rejected the file.")
    assert "re-slice" in a["text"] and a["kind"] == "print_failed"


def test_a_pause_with_an_error_code_is_not_called_a_failure():
    """A runout pauses with a print_error: it is not over, so no `print_failed`. MUTANT: stamp the kind always."""
    (a,) = alerts({"gcode_state": "PAUSE", "print_error": 0x07FF8011})
    assert "kind" not in a and not a["text"].startswith("Didn't start")


def _feed(d, print_part):
    class M:
        payload = json.dumps({"print": print_part}).encode()
    d._on_message(None, None, M)


def _driver():
    d = B.BambuDriver({"id": "bambu-h3c", "model": "H3C", "brand": "Bambu Lab", "family": "bambu", "name": "Bambu H3C"},
                      "192.0.2.1", {"serial": "TESTSERIAL"})
    d._connected, d._last_msg = True, time.monotonic()
    d._state = {"gcode_state": "FINISH", "subtask_name": "Old", "layer_num": 102, "total_layer_num": 120}
    return d


async def test_the_driver_knows_a_print_it_saw_begin_never_ran(monkeypatch):
    """IDLE -> PREPARE -> FAILED with no RUNNING between: "Didn't start". MUTANT: never set `_ran = False`."""
    monkeypatch.setattr(B.HMS, "needs_refresh", lambda prefix: False)
    monkeypatch.setattr(B.HMS, "describe_error", lambda prefix, code: MEANING)
    d = _driver()
    _feed(d, {"gcode_state": "PREPARE", "subtask_name": "Twisty"})
    _feed(d, {"gcode_state": "FAILED", "print_error": REFUSED})
    (a,) = [x for x in (await d.status())["alerts"] if x["id"].startswith("print-error-")]
    assert a["text"].startswith("Didn't start") and a["kind"] == "print_failed"


async def test_a_print_that_ran_and_then_failed_is_not_called_unstarted(monkeypatch):
    """MUTANT: never set `_ran = True` on RUNNING."""
    monkeypatch.setattr(B.HMS, "needs_refresh", lambda prefix: False)
    monkeypatch.setattr(B.HMS, "describe_error", lambda prefix, code: "Something jammed.")
    d = _driver()
    _feed(d, {"gcode_state": "PREPARE", "subtask_name": "Twisty"})
    _feed(d, {"gcode_state": "RUNNING", "layer_num": 5})
    _feed(d, {"gcode_state": "FAILED", "print_error": 0x03008001})
    (a,) = [x for x in (await d.status())["alerts"] if x["id"].startswith("print-error-")]
    assert not a["text"].startswith("Didn't start") and a["kind"] == "print_failed"


async def test_a_hub_that_joined_mid_print_never_calls_it_unstarted(monkeypatch):
    """The hub did not see the print begin (`_ran` is None): never "Didn't start"."""
    monkeypatch.setattr(B.HMS, "needs_refresh", lambda prefix: False)
    monkeypatch.setattr(B.HMS, "describe_error", lambda prefix, code: MEANING)
    d = _driver()
    _feed(d, {"gcode_state": "FAILED", "print_error": REFUSED})
    (a,) = [x for x in (await d.status())["alerts"] if x["id"].startswith("print-error-")]
    assert not a["text"].startswith("Didn't start")


def test_the_resolved_row_does_not_say_it_stopped_a_print_that_never_ran():
    """The stored row as it was that night, resolved `print_failed`. MUTANT: drop the NOT_STARTED branch in `served`
    -- it reads "This stopped your print 10 min ago." again."""
    now = time.time()
    row = {"id": "print-error-05024014", "at": "2025-01-12T00:32:43Z", "level": "error", "kind": "print_failed",
           "text": f"{B.NOT_STARTED_LEAD} The printer reported a problem: {MEANING}",
           "resolution": "print_failed", "resolved_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 600))}
    out = alert_state.served(row, now=now)
    assert out["text"].startswith("Didn't start: the printer rejected the file.")
    assert "stopped your print" not in out["text"] and "10 min ago" in out["text"]
    assert out["kind"] == "print_failed"


def test_the_two_copies_of_the_lead_agree():
    assert alert_state.NOT_STARTED_LEAD == B.NOT_STARTED_LEAD


def test_the_shutdown_push_for_a_refused_start_names_no_layer_and_no_mid_print():
    """MUTANT: drop the NOT_STARTED branch in `compose` -- "stopped mid-print ... at layer 102" again."""
    p = {"name": "Bambu H3C", "family": "bambu",
         "alerts": [{"level": "error", "text": f"{B.NOT_STARTED_LEAD} The printer reported a problem: {MEANING}"}]}
    title, body = shutdown_incident.compose(p, bed=None, layer=102)
    assert title == "Bambu H3C did not start the print"
    assert "layer" not in body and "mid-print" not in body and "re-slice" in body
    assert "plate" not in body.lower()


def test_a_real_mid_print_fault_still_reads_as_one():
    p = {"name": "Bambu H3C", "family": "bambu", "alerts": [{"level": "error", "text": "The nozzle clogged."}]}
    title, body = shutdown_incident.compose(p, bed=None, layer=40)
    assert "mid-print" in title and "layer 40" in body


def test_a_stored_error_gains_its_kind_when_the_printer_says_failed(tmp_path):
    """First seen while PREPARING (no kind), then FAILED a second later (kind): the stored row must carry the kind, or
    the app files it by its words again. MUTANT: drop the `kind` refresh in `HubState.merge_alerts`."""
    from printerpilot_hub.state import HubState
    s = HubState(tmp_path / "hub_state.json")
    a = {"id": "print-error-05024014", "at": "2025-01-12T00:32:43Z", "level": "error", "text": "x"}
    s.merge_alerts("h3c", [a], printer_state="printing", job=None, now=1000.0)
    shown = s.merge_alerts("h3c", [dict(a, kind="print_failed")], printer_state="error", job=None, now=1001.0)
    assert [r.get("kind") for r in shown if r["id"] == a["id"]] == ["print_failed"]
