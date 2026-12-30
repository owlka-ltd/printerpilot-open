"""AN ALERT IS THE PRINTER'S PRESENT CONDITION, NOT A HISTORY OF EVERYTHING THAT WAS EVER TRUE.

The two failures these pin, both:

1. Six Bambu codes on the user's alert screen, correctly decoded into "a jammed filament in AMS lite slot 3".
   They were ONE and THREE HOURS old and merely uncleared. He got out of bed at midnight; the A1 had been
   printing fine the whole time.
2. HMS `0300400C` ("The task was canceled") from a print that ENDED at 19:13:58, still shown beside a
   different, healthy job that STARTED at 19:32:34.

EVERY TEST HERE HAS A TWIN IN THE OTHER DIRECTION, because the fix is dangerous in a way the bug was
not: auto-retiring is how a real message gets lost. So for each "it retires" there is an "it does
NOT retire when he cannot have seen it", and those twins are the more important half.

Pure `HubState` + `alert_state`, no HTTP and no printer: the clock is injected, so the week-long
keep period is exercised without waiting a week. The HTTP wiring -- which reads count as having shown
him something -- is pinned in `test_parity_server.py`.
"""
from __future__ import annotations

import pytest

from printerpilot_hub import alert_state
from printerpilot_hub.alert_state import RESOLVED_NOTE_KEEP_S
from printerpilot_hub.state import HubState

JOB_A = {"file": "a.gcode", "started_at": "2025-07-06T19:07:00Z"}
JOB_B = {"file": "b.gcode", "started_at": "2025-07-06T19:39:34Z"}
FP_A = "a.gcode@2025-07-06T19:07:00Z"

#: The real shape of the alert that woke him: a Bambu HMS id, an hours-old `at`, level error.
JAM = {"id": "hms-0700_2000_0002_0001", "at": "2025-07-06T21:07:00Z", "level": "error",
       "text": "The filament in AMS lite slot 3 is jammed."}
#: The real `0300400C`, which is a CANCEL and must never be read as a fault that killed a print.
CANCELLED = {"id": "hms-0300_4000_0003_000C", "at": "2025-07-06T19:20:58Z", "level": "error",
             "text": "The task was canceled."}

T = 1_760_000_000.0


@pytest.fixture
def s(tmp_path):
    return HubState(path=tmp_path / "hub_state.json")


def ids(rows):
    return [r["id"] for r in rows]


def raise_and_show(s, alert, *, job=JOB_A, printer_state="printing", at=T):
    """Raise an alert and record that a client was served it, while it is still LIVE."""
    shown = s.merge_alerts("p", [alert], printer_state=printer_state, job=job, now=at)
    s.mark_alerts_surfaced("p", [alert["id"]], now=at)
    return shown


def clear_and_show(s, alert, *, job=JOB_A, printer_state="printing", at=T):
    """The printer stops reporting it, and the app's next poll is served the RESOLVED row.

    IT TAKES BOTH TO START THE RETIREMENT CLOCK, and that is the review correction. "It is broken" and
    "it broke and has now cleared" are two different things to be told, so being shown the live alert
    does not count as being shown that it cleared -- `alert_state.advance` clears `delivered_at` the
    moment an alert resolves. Every retirement test therefore goes through here, which is also the real
    sequence: the printer stops reporting, the phone polls, the dwell begins.
    """
    shown = s.merge_alerts("p", [], printer_state=printer_state, job=job, now=at)
    s.mark_alerts_surfaced("p", [alert["id"]], now=at)
    return shown


# ---------------- direction 1: it retires when the printer has recovered ----------------

def test_a_condition_the_printer_stops_reporting_retires_without_anyone_clearing_it(s):
    """THE MIDNIGHT BUG. The jam alert must not still be a PROBLEM an hour after the jam cleared.

    "Not a problem" means a notification (level info, live false), not absence: it stays in `alerts` for
    the bell, and retires to history only after the keep period."""
    assert ids(raise_and_show(s, JAM)) == [JAM["id"]]
    shown = clear_and_show(s, JAM, at=T + 5)
    assert ids(shown) == [JAM["id"]] and shown[0]["level"] == "info" and shown[0]["live"] is False
    # An hour later -- the age that actually got him out of bed -- it is still a notification and
    # still not a problem.
    hour = s.merge_alerts("p", [], printer_state="printing", job=JOB_A, now=T + 3600)
    assert ids(hour) == [JAM["id"]] and hour[0]["level"] == "info" and hour[0]["live"] is False
    assert s.alert_history("p") == []
    later = T + 5 + RESOLVED_NOTE_KEEP_S + 1
    assert s.merge_alerts("p", [], printer_state="printing", job=JOB_A, now=later) == []
    hist = s.alert_history("p", now=later)
    assert ids(hist) == [JAM["id"]] and hist[0]["resolution"] == "no_longer_reported"


def test_retiring_survives_a_hub_restart(s, tmp_path):
    """A brand new HubState reads the same file and reaches the same verdict."""
    raise_and_show(s, JAM)
    clear_and_show(s, JAM, at=T + 5)
    assert HubState(path=tmp_path / "hub_state.json").merge_alerts(
        "p", [], printer_state="printing", job=JOB_A, now=T + 5 + RESOLVED_NOTE_KEEP_S + 1) == []


def test_a_fault_still_being_reported_is_never_retired_however_old_it_is(s):
    """The other way this could break: retiring something that is STILL TRUE. Age is not the test."""
    raise_and_show(s, JAM)
    shown = s.merge_alerts("p", [JAM], printer_state="printing", job=JOB_A, now=T + 86_400)
    assert ids(shown) == [JAM["id"]]
    assert "resolved_at" not in shown[0] and s.alert_history("p") == []


# ---------------- direction 2: it does NOT retire when he cannot have seen it ----------------

def test_an_alert_that_was_never_served_to_anyone_is_never_retired(s):
    """THE HARD CONSTRAINT. A fault that appeared and cleared while his phone was off must not vanish
    having never been seen. No `mark_alerts_surfaced` here -- nothing ever fetched it."""
    s.merge_alerts("p", [JAM], printer_state="printing", job=JOB_A, now=T)
    shown = s.merge_alerts("p", [], printer_state="printing", job=JOB_A, now=T + 30 * 86_400)
    assert ids(shown) == [JAM["id"]]
    assert s.alert_history("p") == []
    # And it says, in words, that it is over -- "this happened and has now cleared", not nothing.
    assert shown[0]["resolved_at"] and shown[0]["text"].startswith("No longer reported")


def test_a_resolved_alert_stays_for_the_dwell_so_being_served_once_is_not_two_seconds(s):
    """Delivery is recorded in the very response that carries the alert. Without the dwell, "served"
    would mean one poll -- about two seconds on his screen -- which is losing the message."""
    raise_and_show(s, JAM)
    clear_and_show(s, JAM, at=T)
    assert ids(s.merge_alerts("p", [], printer_state="printing", job=JOB_A,
                              now=T + RESOLVED_NOTE_KEEP_S - 1)) == [JAM["id"]]
    assert s.merge_alerts("p", [], printer_state="printing", job=JOB_A,
                          now=T + RESOLVED_NOTE_KEEP_S + 1) == []


def test_being_shown_the_live_alert_is_not_being_shown_that_it_cleared(s):
    """**THE REVIEW CATCH, AND THE WORST BUG IN THIS CHANGE.** The first cut measured the dwell from the
    delivery made while the alert was still LIVE, so:

    a fault is pushed to his phone at 03:00 — he is asleep — it clears at 05:00, by which time it is
    already one hundred and ten minutes past its window, and it retires on the very read
    that resolved it. He opens the app at 07:00 and is told NOTHING. The current app build does not
    render `alert_history`, so the fault he was never awake for is simply gone.

    "It is broken" and "it broke and has now cleared" are two different messages. Being shown the
    first is not being shown the second.
    """
    raise_and_show(s, JAM)                                            # delivered at 03:00, asleep
    two_hours_later = T + 2 * 3600
    shown = s.merge_alerts("p", [], printer_state="printing", job=JOB_A, now=two_hours_later)
    assert ids(shown) == [JAM["id"]], "it retired on the read that resolved it; he was never told"
    # Still live however long he stays away, because nothing has shown him the resolved form.
    assert ids(s.merge_alerts("p", [], printer_state="printing", job=JOB_A,
                              now=two_hours_later + 30 * 86_400)) == [JAM["id"]]
    # It retires only once the resolved row has itself been served, and then after the dwell.
    s.mark_alerts_surfaced("p", [JAM["id"]], now=two_hours_later + 30 * 86_400)
    assert s.merge_alerts("p", [], printer_state="printing", job=JOB_A,
                          now=two_hours_later + 30 * 86_400 + RESOLVED_NOTE_KEEP_S + 1) == []


def test_a_fault_that_killed_the_print_survives_the_print_ending(s):
    """THE JOB ENDING DOES NOT RESOLVE IT. He still needs to know his print died, so this one is not
    retired by the code disappearing when the printer drops to idle.

    THE RESOLVED ROW IS SERVED AND THE DWELL IS PASSED HERE DELIBERATELY. Without that, answer (2)
    of `alert_state.advance` ("never served, never retired") keeps the alert alive on its own and
    this test passes with the whole `print_failed` rule deleted -- which is exactly what the
    revert-check reported the first time it was written. Only with the resolved form delivered and
    the dwell elapsed is answer (4) the one doing the work.
    """
    s.merge_alerts("p", [JAM], printer_state="printing", job=JOB_A, now=T)
    s.merge_alerts("p", [JAM], printer_state="error", job=JOB_A, now=T + 1)      # the print dies
    # The printer goes idle and stops reporting the code; the phone is served that, and waits.
    s.merge_alerts("p", [], printer_state="idle", job=None, now=T + 2)
    s.mark_alerts_surfaced("p", [JAM["id"]], now=T + 2)
    shown = s.merge_alerts("p", [], printer_state="idle", job=None, now=T + 10 * 3600)
    assert ids(shown) == [JAM["id"]]
    assert shown[0]["resolution"] == "print_failed" and "stopped your print" in shown[0]["text"]


def test_a_dead_prints_alert_retires_once_he_has_moved_on_to_another_print(s):
    """The twin of the test above: it is not immortal. A different job actually running is the
    evidence that he has moved on, and only then does it become history."""
    s.merge_alerts("p", [JAM], printer_state="error", job=JOB_A, now=T)
    s.merge_alerts("p", [], printer_state="printing", job=JOB_B, now=T + 1)   # resolves, job B starts
    s.mark_alerts_surfaced("p", [JAM["id"]], now=T + 1)                       # and he is shown that
    shown = s.merge_alerts("p", [], printer_state="printing", job=JOB_B, now=T + RESOLVED_NOTE_KEEP_S + 2)
    assert shown == []
    assert s.alert_history("p")[0]["resolution"] == "print_failed"


# ---------------- the job binding: the 0300400C failure ----------------

def test_an_alert_from_one_print_never_shows_against_the_next(s):
    """`0300400C` EXACTLY: a cancel notice from a print that ended at 19:13:58, beside a healthy job
    that started at 19:32:34."""
    s.merge_alerts("p", [CANCELLED], printer_state="cancelled", job=JOB_A, now=T)
    s.merge_alerts("p", [], printer_state="printing", job=JOB_B, now=T + 1)
    s.mark_alerts_surfaced("p", [CANCELLED["id"]], now=T + 1)
    shown = s.merge_alerts("p", [], printer_state="printing", job=JOB_B, now=T + RESOLVED_NOTE_KEEP_S + 2)
    assert shown == []
    hist = s.alert_history("p")
    assert hist[0]["resolution"] == "job_ended" and hist[0]["job"] == FP_A


def test_a_cancel_is_not_a_fault_that_killed_a_print(s):
    """If `cancelled` were in `FAULT_STATES`, `0300400C` would be stamped `print_failed` and pinned to
    his screen for ever -- the bug above, rebuilt by the fix for it."""
    assert "cancelled" not in alert_state.FAULT_STATES
    s.merge_alerts("p", [CANCELLED], printer_state="cancelled", job=JOB_A, now=T)
    s.merge_alerts("p", [], printer_state="idle", job=None, now=T + 1)
    s.mark_alerts_surfaced("p", [CANCELLED["id"]], now=T + 1)
    s.merge_alerts("p", [], printer_state="idle", job=None, now=T + RESOLVED_NOTE_KEEP_S + 2)
    assert s.alert_history("p")[0]["resolution"] != "print_failed"


def test_an_undelivered_alert_from_an_earlier_print_is_shown_and_says_which_print(s):
    """Both rules at once, and the never-lose one wins. He was never shown it, so it is still live --
    but it says in words that it is not about the print running now."""
    s.merge_alerts("p", [CANCELLED], printer_state="cancelled", job=JOB_A, now=T)
    shown = s.merge_alerts("p", [], printer_state="printing", job=JOB_B, now=T + 7200)
    assert ids(shown) == [CANCELLED["id"]]
    assert shown[0]["resolution"] == "job_ended" and shown[0]["job"] == FP_A
    assert shown[0]["text"].startswith("From an earlier print just now. Not the one running now.")
    assert shown[0]["at"] == CANCELLED["at"]            # when it STARTED is still on the row


def test_the_same_code_in_a_new_print_is_a_new_alert_bound_to_the_new_print(s):
    """A code genuinely reported again during job B is job B's problem, with job B's clock -- not
    job A's row quietly adopting a second meaning."""
    raise_and_show(s, JAM)
    clear_and_show(s, JAM, at=T)
    later = dict(JAM, at="2025-07-06T19:47:00Z")
    shown = s.merge_alerts("p", [later], printer_state="printing", job=JOB_B, now=T + RESOLVED_NOTE_KEEP_S + 1)
    assert ids(shown) == [JAM["id"]] and shown[0]["job"] == "b.gcode@2025-07-06T19:39:34Z"
    assert shown[0]["at"] == "2025-07-06T19:47:00Z" and "resolved_at" not in shown[0]
    assert s.alert_history("p")[0]["job"] == FP_A       # job A's row went to history, it was not reused


def test_an_alert_raised_while_idle_adopts_the_print_it_turns_out_to_be_about(s):
    """One fault must not become two lines on his phone. A row bound to no job at all absorbs the job
    once a print starts reporting the same code, rather than being left behind beside a duplicate."""
    s.merge_alerts("p", [JAM], printer_state="idle", job=None, now=T)
    shown = s.merge_alerts("p", [JAM], printer_state="printing", job=JOB_A, now=T + 60)
    assert ids(shown) == [JAM["id"]] and shown[0]["job"] == FP_A


# ---------------- what the app is handed ----------------

def test_the_age_is_in_the_sentence_so_something_that_is_not_live_does_not_read_as_live(s):
    """Point 4 of the brief, and the half that reaches his CURRENT build. He misread "1 hr ago"
    because it was small print beside an urgent red icon; now the words say it.

    THE AGE QUOTED IS HOW LONG AGO IT STOPPED, NOT HOW LONG AGO IT STARTED, because the question he
    could not answer at midnight was "is this happening now?". When it started is still on the row
    as `at`, which is what the app's own relative time renders.
    """
    # Never served, so still live an hour later -- which is exactly the shape he will meet: a fault
    # that came and went while the phone was in his pocket, read the next time he opens the app.
    s.merge_alerts("p", [JAM], printer_state="printing", job=JOB_A, now=T)
    s.merge_alerts("p", [], printer_state="printing", job=JOB_A, now=T + 60)       # it clears here
    shown = s.merge_alerts("p", [], printer_state="printing", job=JOB_A, now=T + 60 + 3600)
    assert shown[0]["text"].startswith("No longer reported, 1 hr ago.")
    assert JAM["text"] in shown[0]["text"]                  # the printer's own words are still there
    assert shown[0]["at"] == JAM["at"]


def test_a_live_alert_is_not_relabelled_and_keeps_the_drivers_own_words(s):
    raise_and_show(s, JAM)
    shown = s.merge_alerts("p", [JAM], printer_state="printing", job=JOB_A, now=T + 60)
    assert shown[0]["text"] == JAM["text"] and "resolution" not in shown[0]


def test_bookkeeping_never_goes_on_the_wire(s):
    """`served()` projects the stored row. Before this module the stored dict WAS the served dict, so
    `delivered_at`, `live` and `last_state` would have leaked into the contract by accident."""
    raise_and_show(s, JAM)
    shown = s.merge_alerts("p", [JAM], printer_state="printing", job=JOB_A, now=T + 1)
    assert set(shown[0]) == {"id", "at", "level", "text", "job"}
    assert "delivered_at" not in shown[0] and "last_state" not in shown[0]


def test_a_known_alerts_text_is_still_refreshed_while_its_at_stays_first_seen(s):
    """PRESERVED FROM THE FIX, which is what makes the decoded Bambu wording reach the phone at all. The
    job key must not have broken the match that does it."""
    s.merge_alerts("p", [dict(JAM, text="The printer reported error code 07002001.")],
                   printer_state="printing", job=JOB_A, now=T)
    shown = s.merge_alerts("p", [dict(JAM, at="2025-07-06T23:07:00Z")],
                           printer_state="printing", job=JOB_A, now=T + 60)
    assert shown[0]["text"] == JAM["text"] and shown[0]["at"] == JAM["at"]


# ---------------- history, clearing and suppression ----------------

def test_clearing_by_hand_moves_an_alert_to_history_rather_than_destroying_it(s):
    s.merge_alerts("p", [JAM], printer_state="printing", job=JOB_A, now=T)
    assert s.clear_alerts("p", [], job=JOB_A) == 1
    assert s.merge_alerts("p", [], printer_state="printing", job=JOB_A, now=T + 1) == []
    hist = s.alert_history("p", now=T + 1)
    assert ids(hist) == [JAM["id"]] and hist[0]["resolution"] == "cleared_by_hand"
    assert "You cleared this" in hist[0]["text"]


def test_a_cleared_alert_that_is_still_true_does_not_bounce_back_but_recurs_in_the_next_print(s):
    """Suppression is job-scoped. Dismissing a standing condition keeps it dismissed; the same fault
    in the NEXT print is news again, because it is a different print."""
    s.merge_alerts("p", [JAM], printer_state="printing", job=JOB_A, now=T)
    s.clear_alerts("p", [JAM], job=JOB_A)
    assert s.merge_alerts("p", [JAM], printer_state="printing", job=JOB_A, now=T + 1) == []
    assert ids(s.merge_alerts("p", [JAM], printer_state="printing", job=JOB_B, now=T + 2)) == [JAM["id"]]


def test_history_text_does_not_change_as_it_ages(s):
    """**REVIEW NOTE, acted on.** `alert_history` goes in the printer dict, and both the
    SSE route and the relay's event loop push on any change to that dict. A recomputed "4 min ago"
    on thirty history rows would therefore have re-pushed the whole snapshot to his phone once a
    minute, for ever, over a sentence that was only ever decoration. The row keeps `at` and
    `resolved_at` for the app to render in his own timezone, which the hub does not know."""
    raise_and_show(s, JAM)
    clear_and_show(s, JAM, at=T)
    s.merge_alerts("p", [], printer_state="printing", job=JOB_A, now=T + RESOLVED_NOTE_KEEP_S + 1)
    first = s.alert_history("p", now=T + RESOLVED_NOTE_KEEP_S + 1)
    assert first and first == s.alert_history("p", now=T + 9 * 86_400)
    # The live list is the opposite case and DOES carry the age: that is where he misread it.
    s.merge_alerts("p", [CANCELLED], printer_state="printing", job=JOB_A, now=T)
    s.merge_alerts("p", [], printer_state="printing", job=JOB_A, now=T + 1)        # it clears here
    live_now = s.merge_alerts("p", [], printer_state="printing", job=JOB_A, now=T + 1 + 7200)
    assert "2 hr ago" in [a for a in live_now if a["id"] == CANCELLED["id"]][0]["text"]


def test_history_is_capped_and_newest_first(s):
    for i in range(alert_state.MAX_ALERT_HISTORY + 12):
        a = {"id": f"hms-{i:04d}", "at": f"2025-07-06T19:07:{i % 60:02d}Z", "level": "warn", "text": "t"}
        step = T + i * (RESOLVED_NOTE_KEEP_S + 10)
        raise_and_show(s, a, at=step)
        clear_and_show(s, a, at=step + 1)
        s.merge_alerts("p", [], printer_state="printing", job=JOB_A, now=step + RESOLVED_NOTE_KEEP_S + 2)
    hist = s.alert_history("p")
    assert len(hist) == alert_state.MAX_ALERT_HISTORY
    assert hist[0]["resolved_at"] > hist[-1]["resolved_at"]


# ---------------- rows written before this rule ----------------

def test_a_row_written_by_the_old_hub_is_shown_not_silently_retired(s, tmp_path):
    """MIGRATION FAILS TOWARDS SHOWING. An existing `hub_state.json` has rows with no `job`, no
    `live` and no `delivered_at`. Nothing may conclude from that absence that he has seen them."""
    import json
    (tmp_path / "hub_state.json").write_text(json.dumps(
        {"alerts": {"p": {"items": [dict(JAM)], "suppressed": []}}}), encoding="utf-8")
    shown = s.merge_alerts("p", [], printer_state="printing", job=JOB_A, now=T + 30 * 86_400)
    assert ids(shown) == [JAM["id"]] and s.alert_history("p") == []


def test_a_row_written_by_the_old_hub_can_still_eventually_retire(s, tmp_path):
    """THE TWIN, AND IT NEARLY DID NOT HOLD. A legacy row has no `live` key, and `mark_alerts_surfaced` only
    stamps a delivery on a row that IS live -- so a legacy alert could never be recorded as served, never
    retire, and would stand on the user's screen FOR EVER. That is the midnight bug made permanent, for the
    exact alerts that caused it. `alert_state.advance` asserts `live` on every row it keeps, which is the only
    reason this passes."""
    import json
    (tmp_path / "hub_state.json").write_text(json.dumps(
        {"alerts": {"p": {"items": [dict(JAM)], "suppressed": []}}}), encoding="utf-8")
    s.merge_alerts("p", [], printer_state="printing", job=JOB_A, now=T)      # resolves it
    s.mark_alerts_surfaced("p", [JAM["id"]], now=T)                          # and he is shown that
    assert s.merge_alerts("p", [], printer_state="printing", job=JOB_A,
                          now=T + RESOLVED_NOTE_KEEP_S + 1) == []
    assert ids(s.alert_history("p")) == [JAM["id"]]


def test_a_suppression_written_by_the_old_hub_as_a_bare_id_is_still_honoured(s, tmp_path):
    import json
    (tmp_path / "hub_state.json").write_text(json.dumps(
        {"alerts": {"p": {"items": [], "suppressed": [JAM["id"]]}}}), encoding="utf-8")
    assert s.merge_alerts("p", [JAM], printer_state="printing", job=JOB_A, now=T) == []


# ---------------- the condition alerts this must not disturb ----------------

def test_offline_and_driver_error_are_still_never_persisted_and_show_only_while_true(s):
    off = {"id": "offline", "at": "2025-07-06T19:07:00Z", "level": "warn", "text": "cannot reach"}
    assert ids(s.merge_alerts("p", [off], printer_state="offline", job=None, now=T)) == ["offline"]
    assert s.merge_alerts("p", [], printer_state="idle", job=None, now=T + 1) == []
    assert s.alert_history("p") == []


def test_a_hub_that_cannot_see_the_printer_resolves_nothing(s):
    """**REVIEW CATCH.** When a driver is not connected the hub serves ONLY the transient `offline` alert,
    with state idle and no job -- so every stored row looks absent. Without the guard the hub would
    stamp them all `recovered` and tell him they had "fixed themselves", which is a false claim about a
    printer that said nothing at all. And it would fire on every Wi-Fi stutter and every deploy: three
    hub restarts were logged in one day."""
    raise_and_show(s, JAM)
    off = {"id": "offline", "at": "2025-07-06T21:12:00Z", "level": "warn", "text": "cannot reach"}
    for k in range(1, 40):                                  # a long outage, well past the dwell
        shown = s.merge_alerts("p", [off], printer_state="offline", job=None, now=T + k * 60)
        assert JAM["id"] in ids(shown), "an unreachable printer retired a real alert"
        [row] = [a for a in shown if a["id"] == JAM["id"]]
        assert "resolved_at" not in row, "silence was taken as evidence the fault had cleared"
    assert s.alert_history("p") == []
    # It is still the printer's own report that resolves it, once the printer is answering again.
    assert ids(s.merge_alerts("p", [JAM], printer_state="printing", job=JOB_A, now=T + 2500)) == [JAM["id"]]


def test_an_offline_blip_does_not_put_back_everything_he_cleared(s):
    """The same reasoning, applied to suppression: pruning drops a suppression once the printer stops
    reporting the thing he dismissed, and an unreachable printer reports nothing."""
    s.merge_alerts("p", [JAM], printer_state="printing", job=JOB_A, now=T)
    s.clear_alerts("p", [JAM], job=JOB_A)
    off = {"id": "offline", "at": "2025-07-06T21:12:00Z", "level": "warn", "text": "cannot reach"}
    s.merge_alerts("p", [off], printer_state="offline", job=None, now=T + 60)
    assert s.merge_alerts("p", [JAM], printer_state="printing", job=JOB_A, now=T + 120) == [], \
        "an offline blip resurrected an alert he had dismissed"


def test_the_cap_evicts_what_he_has_already_seen_first_and_destroys_nothing(s):
    """**REVIEW CATCH, and true before this change too.** The cap used to slice the front of the list onto
    the floor -- the OLDEST rows, which are the ones he is least likely to have seen, and which now
    include alerts that stay live precisely because nobody has been shown them."""
    seen = [{"id": f"hms-seen-{i:03d}", "at": f"2025-07-06T19:{i % 60:02d}:00Z",
             "level": "warn", "text": "seen"} for i in range(45)]
    unseen = [{"id": f"hms-unseen-{i:03d}", "at": f"2025-07-06T20:{i % 60:02d}:00Z",
               "level": "error", "text": "never shown to anyone"} for i in range(10)]
    s.merge_alerts("p", seen, printer_state="printing", job=JOB_A, now=T)
    s.mark_alerts_surfaced("p", [a["id"] for a in seen], now=T)
    shown = s.merge_alerts("p", seen + unseen, printer_state="printing", job=JOB_A, now=T + 1)
    assert len(shown) == 50
    kept = set(ids(shown))
    assert all(a["id"] in kept for a in unseen), "an alert nobody had ever seen was thrown away"
    hist = s.alert_history("p", now=T + 1)
    assert len(hist) == 5 and all(h["resolution"] == "evicted" for h in hist)
    assert all(h["id"].startswith("hms-seen-") for h in hist)
    assert "Pushed off the list" in hist[0]["text"]


def test_only_rows_that_are_live_are_ever_marked_as_served(s):
    """`mark_alerts_surfaced` must never be able to resurrect something already retired."""
    raise_and_show(s, JAM)
    clear_and_show(s, JAM, at=T)
    gone = T + RESOLVED_NOTE_KEEP_S + 1
    s.merge_alerts("p", [], printer_state="printing", job=JOB_A, now=gone)       # retires
    s.mark_alerts_surfaced("p", [JAM["id"]], now=gone + 1)
    assert s.merge_alerts("p", [], printer_state="printing", job=JOB_A, now=gone + 2) == []


def test_a_whole_snapshot_pushed_over_the_relay_counts_as_having_shown_him_its_alerts(s):
    """`mark_snapshot_surfaced` is the relay's half. It is handed a decoded wire body, so it must
    survive junk in that body without losing the printers around it."""
    s.merge_alerts("p", [JAM], printer_state="printing", job=JOB_A, now=T)
    s.merge_alerts("p", [], printer_state="printing", job=JOB_A, now=T + 1)        # it clears
    s.mark_snapshot_surfaced([None, {"no": "id"}, {"id": "p", "alerts": [dict(JAM), {"text": "no id"}]}],
                             now=T + 1)
    assert s.merge_alerts("p", [], printer_state="printing", job=JOB_A,
                          now=T + 1 + RESOLVED_NOTE_KEEP_S + 1) == []
    s.mark_snapshot_surfaced("not a list", now=T)   # must not raise
    s.mark_snapshot_surfaced(None, now=T)


def test_the_dwell_measures_from_the_first_time_it_was_served_not_the_last(s):
    """Otherwise a phone that keeps polling would keep pushing the retirement out for ever, and an
    app left open on the alerts screen would never see anything retire at all."""
    raise_and_show(s, JAM)
    clear_and_show(s, JAM, at=T)
    for k in range(1, 12):
        s.mark_alerts_surfaced("p", [JAM["id"]], now=T + k * 60)
    assert s.merge_alerts("p", [], printer_state="printing", job=JOB_A,
                          now=T + RESOLVED_NOTE_KEEP_S + 1) == []


# ----------------: resolved alerts are notifications, and say only what was observed ----------------

BANNED_CLAIMS = ("itself", "nothing to do", "recovered", "fixed", "resolved on its own")


def test_no_resolved_wording_claims_the_printer_fixed_itself(s):
    """The user cleared the A1's jam BY HAND and the screen said "Fixed itself 20 min ago, nothing to do." The
    hub cannot tell a printer recovering from a person fixing it; it sees only that the fault stopped being
    reported. Every resolution's sentence, and the wire word, must claim no more."""
    import json
    for resolution in (None, "no_longer_reported", "recovered", "print_failed", "job_ended",
                       "cleared_by_hand", "evicted", "something_a_future_hub_invents"):
        row = {**JAM, "resolved_at": "2025-07-06T21:37:00Z", "live": False}
        if resolution:
            row["resolution"] = resolution
        for relative in (True, False):
            out = alert_state.served(row, now=T, relative=relative)
            low = (out["text"] + " " + str(out.get("resolution"))).lower()
            assert not any(b in low for b in BANNED_CLAIMS), (resolution, out["text"])
    assert alert_state.served({**JAM, "resolved_at": "2025-07-06T21:37:00Z", "resolution": "recovered"},
                              now=T)["resolution"] == "no_longer_reported"
    assert "Fixed itself" not in json.dumps(
        [alert_state.served({**JAM, "resolved_at": "2025-07-06T21:37:00Z"}, now=T)])


def test_a_resolved_alert_is_a_notification_not_a_problem_but_a_live_one_keeps_its_level(s):
    """THE MAIN SCREEN FIX. The app's Needs-you strip only considers level != info
    (`PrintersLogic.needsYou`), so a resolved row must be info and `live: false` or it sits under
    NEEDS YOU as the A1 jam card did. A live row must be untouched, or real faults go quiet."""
    live = raise_and_show(s, JAM)
    assert live[0]["level"] == "error" and "live" not in live[0] and "resolved_at" not in live[0]
    gone = clear_and_show(s, JAM, at=T + 5)
    assert gone[0]["level"] == "info" and gone[0]["live"] is False and gone[0]["resolved_at"]
    # and a fault that comes back is a problem again, at its real level
    back = s.merge_alerts("p", [JAM], printer_state="printing", job=JOB_A, now=T + 60)
    assert back[0]["level"] == "error" and "resolved_at" not in back[0]


def test_a_resolved_alert_is_never_in_neither_list(s):
    """THE GUARANTEE THE OLD DWELL WAS BUILT FOR, kept without the dwell. Walk the clock from the
    moment it resolves to well past retirement: at EVERY step the alert is in the notifications
    list (`alerts`, which is all the current bell draws) or in `alert_history`. There is no read in
    which it is in neither, so a glance at any time finds it."""
    raise_and_show(s, JAM)
    clear_and_show(s, JAM, at=T + 5)
    moved = False
    for dt in (6, 60, 600, 3600, 86_400, 6 * 86_400, RESOLVED_NOTE_KEEP_S, RESOLVED_NOTE_KEEP_S + 10,
               30 * 86_400):
        now = T + 5 + dt
        in_alerts = JAM["id"] in ids(s.merge_alerts("p", [], printer_state="printing", job=JOB_A, now=now))
        in_history = JAM["id"] in ids(s.alert_history("p", now=now))
        assert in_alerts or in_history, f"lost at +{dt}s"
        assert not (in_alerts and in_history), f"in both at +{dt}s"
        moved = moved or in_history
    assert moved, "it never reached history at all"


def test_a_row_stored_by_the_old_hub_as_recovered_is_served_in_the_new_words(s, tmp_path):
    import json
    row = {**JAM, "job": FP_A, "live": True, "resolution": "recovered",
           "resolved_at": "2025-07-06T21:37:00Z", "delivered_at": T}
    (tmp_path / "hub_state.json").write_text(json.dumps(
        {"alerts": {"p": {"items": [row], "suppressed": []}}}), encoding="utf-8")
    shown = s.merge_alerts("p", [], printer_state="printing", job=JOB_A, now=T + 60)
    assert shown[0]["resolution"] == "no_longer_reported" and shown[0]["text"].startswith("No longer reported")


def test_clear_moves_resolved_notifications_to_history_and_loses_none(s):
    """What Clear means on a resolved note: it leaves the bell and goes to history, with its
    resolution untouched (it was `no_longer_reported`, not `cleared_by_hand`)."""
    raise_and_show(s, JAM)
    clear_and_show(s, JAM, at=T + 5)
    assert s.clear_alerts("p", [], job=JOB_A) == 1
    assert s.merge_alerts("p", [], printer_state="printing", job=JOB_A, now=T + 10) == []
    hist = s.alert_history("p", now=T + 10)
    assert ids(hist) == [JAM["id"]] and hist[0]["resolution"] == "no_longer_reported"


def test_a_full_list_evicts_a_resolved_note_before_a_still_reported_fault(s):
    """Reviewer catch. Resolved notes now live a week, so a full list is mostly notes. The still-reported
    fault is the OLDEST row and already shown, so only the resolved-first rule (not the oldest-first
    tiebreak) can save it."""
    err = {"id": "hms-err-live", "at": "2025-07-06T18:07:00Z", "level": "error", "text": "still true"}
    notes = [{"id": f"hms-note-{i:03d}", "at": f"2025-07-06T19:{i:02d}:00Z", "level": "warn",
              "text": "was true"} for i in range(49)]
    s.merge_alerts("p", [err] + notes, printer_state="printing", job=JOB_A, now=T)
    s.mark_alerts_surfaced("p", [err["id"]] + [n["id"] for n in notes], now=T)
    s.merge_alerts("p", [err], printer_state="printing", job=JOB_A, now=T + 1)     # the notes resolve
    s.mark_alerts_surfaced("p", [n["id"] for n in notes], now=T + 1)               # and are shown so
    newer = {"id": "hms-newer", "at": "2025-07-06T22:07:00Z", "level": "error", "text": "new"}
    shown = s.merge_alerts("p", [err, newer], printer_state="printing", job=JOB_A, now=T + 2)
    assert len(shown) == 50 and err["id"] in ids(shown) and newer["id"] in ids(shown)
    hist = s.alert_history("p", now=T + 2)
    assert len(hist) == 1 and hist[0]["id"].startswith("hms-note-")
