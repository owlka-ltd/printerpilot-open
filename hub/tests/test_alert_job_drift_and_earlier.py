"""Three faults, found in his real `hub_state.json`:

* Moonraker's `job.started_at` is `now - total_duration`, so it wobbles by a second between reads. The
  fingerprint is part of an alert's identity, so one standing alert became many: the same words twice, a
  "recovered" twin beside the live one, and a Clear that did not stick.
* Clear only touched the live list, so the "EARLIER" rows (the hub's `history`) could never be dismissed.
"""
from __future__ import annotations

import pytest

from printerpilot_hub import alert_state
from printerpilot_hub.state import HubState

T = 1_760_800_000.0
REC = {"id": "recording-stopped", "at": "2025-08-03T19:09:08Z", "level": "error",
       "text": "No pictures have been saved from Snapmaker U1 for about 41 min while it is printing."}


def job(sec: int, file="Macaroon_fidget-U1.gcode"):
    return {"file": file, "started_at": f"2025-08-03T17:09:{sec:02d}Z"}


@pytest.fixture
def s(tmp_path):
    return HubState(path=tmp_path / "hub_state.json")


def ids(rows):
    return [r["id"] for r in rows]


def read(s, sec, *, alerts=(REC,), t=0, file="Macaroon_fidget-U1.gcode"):
    return s.merge_alerts("u1", list(alerts), printer_state="printing", job=job(sec, file), now=T + t)


# ---------------- duplicates and phantom recoveries ----------------

def test_a_wobbling_job_start_time_does_not_raise_the_same_alert_twice(s):
    for t, sec in enumerate([53, 54, 55, 56, 57, 58, 59, 53, 54]):
        shown = read(s, sec, t=t)
    assert ids(shown) == ["recording-stopped"], "one standing alert is one row"
    stored = s._load()["alerts"]["u1"]["items"]
    assert len(stored) == 1, "and one row on disk, not a row per wobble"


def test_a_wobbling_job_start_time_does_not_manufacture_a_recovery(s):
    for t, sec in enumerate([53, 54, 55, 56, 53]):
        shown = read(s, sec, t=t)
    assert [r for r in shown if r.get("resolved_at")] == [], "the fault never stopped, so nothing recovered"
    stored = s._load()["alerts"]["u1"]
    assert [r for r in stored["items"] if r.get("resolved_at")] == [], "not even on disk, where the twin used to hide"
    assert stored.get("history", []) == []


def test_a_clear_sticks_while_the_start_time_wobbles(s):
    read(s, 53)
    assert s.clear_alerts("u1", [REC], job=job(55)) == 1          # the clear's own read saw a different second
    for t, sec in enumerate([54, 56, 57, 53, 58], start=1):
        assert ids(read(s, sec, t=t)) == [], "he cleared it; the printer is still reporting it; it stays gone"


def test_a_genuinely_new_print_of_the_same_file_is_a_new_alert(s):
    """The fix must not swallow a real event: ten minutes later is another print."""
    read(s, 53)
    s.clear_alerts("u1", [REC], job=job(53))
    shown = s.merge_alerts("u1", [REC], printer_state="printing",
                           job={"file": "Macaroon_fidget-U1.gcode", "started_at": "2025-08-03T17:19:53Z"}, now=T + 600)
    assert ids(shown) == ["recording-stopped"], "a fault in the next print still reaches him"


def test_a_different_file_never_borrows_the_identity(s):
    read(s, 53)
    shown = read(s, 53, file="Other.gcode", t=5)
    rows = s._load()["alerts"]["u1"]["items"]
    assert {r["job"].split("@")[0] for r in rows} == {"Macaroon_fidget-U1.gcode", "Other.gcode"}


def test_the_list_never_serves_one_id_twice():
    live = {"id": "x", "level": "error", "text": "t", "at": "a"}
    old = {"id": "x", "level": "info", "text": "t", "at": "a", "resolved_at": "2025-08-03T09:09:00Z"}
    older = {"id": "x", "level": "info", "text": "t", "at": "a", "resolved_at": "2025-08-02T09:09:00Z"}
    assert alert_state.one_row_per_alert([old, live]) == [live]
    assert alert_state.one_row_per_alert([older, old]) == [old]


def test_rows_already_split_by_the_old_bug_are_served_once(s):
    """The real file: two stored rows for one alert, differing only in the job's seconds."""
    doc = s._load()
    base = {"id": "recording-stopped", "at": REC["at"], "level": "error", "text": REC["text"], "live": True}
    doc["alerts"] = {"u1": {"suppressed": [], "history": [], "items": [
        {**base, "job": "Macaroon_fidget-U1.gcode@2025-08-03T17:09:53Z",
         "resolution": "recording_back", "resolved_at": "2025-08-03T19:50:32Z"},
        {**base, "job": "Macaroon_fidget-U1.gcode@2025-08-03T17:09:54Z"}]}}
    s._save(doc)
    shown = read(s, 55)
    assert ids(shown) == ["recording-stopped"] and not shown[0].get("resolved_at")


# ---------------- Clear reaches EARLIER ----------------

def _aged_note(s):
    """A note five days old: raised, resolved, served, and past the week it is kept in the live list."""
    note = {"id": "hms-1200_8200_0002_0001", "at": "2025-07-28T18:20:55Z", "level": "error", "text": "tangled"}
    s.merge_alerts("a1", [note], printer_state="printing", job=job(1, "a.3mf"), now=T)
    s.merge_alerts("a1", [], printer_state="printing", job=job(1, "a.3mf"), now=T + 1)
    s.mark_alerts_surfaced("a1", [note["id"]], now=T + 1)
    s.merge_alerts("a1", [], printer_state="printing", job=job(1, "a.3mf"), now=T + 1 + alert_state.RESOLVED_NOTE_KEEP_S + 5)
    assert [h["id"] for h in s.alert_history("a1", now=T + 9)] == [note["id"]]
    assert s.merge_alerts("a1", [], printer_state="idle", job=None, now=T + 9) == []


def test_clear_removes_the_earlier_rows_too(s):
    _aged_note(s)
    assert s.clear_alerts("a1", [], job=None, scope="all") == 1
    hist = s.alert_history("a1", now=T + 10)
    assert hist and all(h["dismissed"] is True for h in hist), "dismissed, not destroyed, and the app hides dismissed"


def test_a_needs_you_clear_leaves_the_earlier_rows_alone(s):
    _aged_note(s)
    s.clear_alerts("a1", [], job=None, scope="live")
    assert not any(h.get("dismissed") for h in s.alert_history("a1", now=T + 10))


def test_clearing_twice_reports_nothing_left_to_clear(s):
    _aged_note(s)
    s.clear_alerts("a1", [], job=None, scope="all")
    assert s.clear_alerts("a1", [], job=None, scope="all") == 0
