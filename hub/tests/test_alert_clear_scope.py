"""THE TWO CLEAR BUTTONS ARE NOT THE SAME BUTTON.

The app has a Clear on each "Needs you" card and a Clear in the bell. Both sent the identical
DELETE, so dismissing a live problem also swept that printer's RESOLVED notes out of the bell --
notes he had not asked to dismiss and might never have read. `scope` tells the hub which button it
was. Kept in its own file so it does not collide with `test_alert_staleness.py`, which the hub-side
work on resolved notes is also editing.
"""
from __future__ import annotations

import pytest

from printerpilot_hub import alert_state
from printerpilot_hub.state import HubState

JOB_A = {"file": "a.gcode", "started_at": "2025-09-14T18:42:00Z"}
JAM = {"id": "hms-0700_2000_0002_0001", "at": "2025-09-14T20:42:00Z", "level": "error",
       "text": "The filament in AMS lite slot 3 is jammed."}
T = 1_760_000_000.0
#: How long a resolved note stays in `alerts`. Renamed on the resolved-notes branch; either spelling works.
KEEP_S = getattr(alert_state, "RESOLVED_NOTE_KEEP_S", None) or alert_state.RESOLVED_DWELL_S


@pytest.fixture
def s(tmp_path):
    return HubState(path=tmp_path / "hub_state.json")


def ids(rows):
    return [r["id"] for r in rows]


def raise_and_show(s, alert, *, job=JOB_A, printer_state="printing", at=T):
    shown = s.merge_alerts("p", [alert], printer_state=printer_state, job=job, now=at)
    s.mark_alerts_surfaced("p", [alert["id"]], now=at)
    return shown


def clear_and_show(s, alert, *, job=JOB_A, printer_state="printing", at=T):
    """The printer stops reporting it, and the app's next poll is served the RESOLVED row."""
    shown = s.merge_alerts("p", [], printer_state=printer_state, job=job, now=at)
    s.mark_alerts_surfaced("p", [alert["id"]], now=at)
    return shown


# ---------------- the two Clear buttons are not the same button ----------------

FILAMENT = {"id": "hms-0500_0300_0001_0002", "at": "2025-09-14T21:42:00Z", "level": "warn",
            "text": "The filament has run out."}


def _one_resolved_note_and_one_standing_fault(s):
    """JAM has cleared and been shown cleared (a resolved NOTE, still in `alerts`); FILAMENT is
    still being reported (a standing problem)."""
    raise_and_show(s, JAM)
    s.merge_alerts("p", [FILAMENT], printer_state="printing", job=JOB_A, now=T + 1)
    s.mark_alerts_surfaced("p", [FILAMENT["id"], JAM["id"]], now=T + 1)
    s.merge_alerts("p", [FILAMENT], printer_state="printing", job=JOB_A, now=T + 2)   # JAM stops being reported
    s.mark_alerts_surfaced("p", [FILAMENT["id"], JAM["id"]], now=T + 2)               # ...and he is served that
    shown = s.merge_alerts("p", [FILAMENT], printer_state="printing", job=JOB_A, now=T + 3)
    assert sorted(ids(shown)) == sorted([JAM["id"], FILAMENT["id"]]), "setup: both are in the list"
    return shown


def test_clearing_a_live_problem_does_not_sweep_the_resolved_notes_out_of_the_list(s):
    """**THE RECORD-LOSS THIS PINS.** The "Needs you" Clear and the bell's Clear sent the identical
    request, so dismissing a live problem also dismissed every resolved note beside it -- notes he
    had not asked to dismiss and might never have read."""
    _one_resolved_note_and_one_standing_fault(s)
    assert s.clear_alerts("p", [FILAMENT], job=JOB_A, scope="live") == 1
    shown = s.merge_alerts("p", [FILAMENT], printer_state="printing", job=JOB_A, now=T + 4)
    assert ids(shown) == [JAM["id"]], "the resolved note must still be in the list"
    assert shown[0].get("resolved_at")
    assert [h["id"] for h in s.alert_history("p", now=T + 4)] == [FILAMENT["id"]]


def test_clearing_a_live_problem_still_suppresses_it_while_it_is_being_reported(s):
    """The narrower clear must keep the old clear's other half: a standing fault does not bounce back."""
    _one_resolved_note_and_one_standing_fault(s)
    s.clear_alerts("p", [FILAMENT], job=JOB_A, scope="live")
    for t in (4, 5, 6):
        shown = s.merge_alerts("p", [FILAMENT], printer_state="printing", job=JOB_A, now=T + t)
        assert FILAMENT["id"] not in ids(shown)


def test_clearing_resolved_notes_leaves_the_standing_problem_alone_and_they_go_to_history(s):
    _one_resolved_note_and_one_standing_fault(s)
    assert s.clear_alerts("p", [], job=JOB_A, scope="resolved") == 1
    shown = s.merge_alerts("p", [FILAMENT], printer_state="printing", job=JOB_A, now=T + 4)
    assert ids(shown) == [FILAMENT["id"]]
    hist = s.alert_history("p", now=T + 4)
    assert ids(hist) == [JAM["id"]], "dismissed is not destroyed"
    assert hist[0]["resolution"] != "cleared_by_hand", "it had already resolved; keep the real reason"
    assert hist[0]["dismissed"] is True, "a client must be able to tell Clear from ageing out"


def test_a_note_that_ages_out_is_in_history_but_not_marked_dismissed(s):
    """The other half of `dismissed`: without the distinction the bell cannot show "Earlier"."""
    raise_and_show(s, JAM)
    clear_and_show(s, JAM, at=T)
    s.merge_alerts("p", [], printer_state="printing", job=JOB_A, now=T + KEEP_S + 1)
    hist = s.alert_history("p", now=T + KEEP_S + 1)
    assert ids(hist) == [JAM["id"]] and "dismissed" not in hist[0]


def test_clearing_everything_is_still_the_default_so_an_older_app_behaves_as_it_did(s):
    _one_resolved_note_and_one_standing_fault(s)
    assert s.clear_alerts("p", [FILAMENT], job=JOB_A) == 2
    assert s.merge_alerts("p", [FILAMENT], printer_state="printing", job=JOB_A, now=T + 4) == []
    assert sorted(ids(s.alert_history("p", now=T + 4))) == sorted([JAM["id"], FILAMENT["id"]])


def test_an_unknown_clear_scope_is_refused_not_guessed_at(s):
    _one_resolved_note_and_one_standing_fault(s)
    with pytest.raises(ValueError):
        s.clear_alerts("p", [], job=JOB_A, scope="resolvd")
    assert len(s.merge_alerts("p", [FILAMENT], printer_state="printing", job=JOB_A, now=T + 4)) == 2


# ---------------- Clear all never brings back what a Needs-you Clear already cleared ----------------

def test_clear_all_after_a_needs_you_clear_does_not_bring_the_fault_back(s):
    """Found by the Mac sweep: the Ender's shutdown fault, cleared from its Needs-you card, came straight back when the
    bell's Clear all was pressed. The clear route reads the driver RAW, and a Klipper in `error` reports its file with no
    `started_at`, while the merge keys alerts on the job the manager completed from the recording. Clear all used to
    REPLACE the suppressions with keys from that raw read, which never match, so the next read dropped them."""
    merged_job = {"file": "cube.gcode", "started_at": "2025-11-11T10:05:27Z"}   # what `merge_alerts` is handed
    raw_job = {"file": "cube.gcode", "started_at": None}                       # what the clear route reads
    fault = {"id": "klippy-shutdown", "at": "2025-11-17T08:42:00Z", "level": "error", "text": "Klipper shut down."}
    raise_and_show(s, fault, job=merged_job, printer_state="error")
    s.clear_alerts("p", [fault], job=raw_job, scope="live")                   # the Needs-you card's Clear
    assert ids(s.merge_alerts("p", [fault], printer_state="error", job=merged_job, now=T + 1)) == []
    s.clear_alerts("p", [fault], job=raw_job, scope="all")                    # then the bell's Clear all
    for i in range(2, 5):
        assert ids(s.merge_alerts("p", [fault], printer_state="error", job=merged_job, now=T + i)) == [], \
            "Clear all brought back a fault the Needs-you Clear had already cleared"


def test_a_kept_suppression_still_ends_when_the_printer_stops_reporting_it(s):
    """Keeping old suppressions across a Clear must not hide the SAME fault if it later stops and recurs."""
    raise_and_show(s, JAM)
    s.clear_alerts("p", [JAM], job=JOB_A, scope="live")
    s.clear_alerts("p", [JAM], job=JOB_A, scope="all")
    assert ids(s.merge_alerts("p", [JAM], printer_state="printing", job=JOB_A, now=T + 1)) == []
    s.merge_alerts("p", [], printer_state="printing", job=JOB_A, now=T + 2)     # it stops: the suppression goes
    assert ids(s.merge_alerts("p", [JAM], printer_state="printing", job=JOB_A, now=T + 3)) == [JAM["id"]]
