"""A stale alert must not outlive the print it was about.

Real shape: the U1 finished Macaroon_fidget-U1.gcode; the stored `recording-stopped` rows (17 of them
`recording_back` from the job-start wobble, one `print_ended`) still read "while it is printing".
"""
from __future__ import annotations

import pytest

from printerpilot_hub import alert_state
from printerpilot_hub.state import HubState

T = 1_760_800_000.0
FILE = "Macaroon_fidget-U1.gcode"
REC = {"id": "recording-stopped", "at": "2025-08-03T19:09:08Z", "level": "error",
       "text": "No pictures have been saved from Snapmaker U1 for about 140 min while it is printing. "
               "The recorder is running, but its camera is not sending anything usable."}
MSG = {"id": "print-message", "at": "2025-08-03T19:10:00Z", "level": "warning", "text": "Check the nozzle."}
HW = {"id": "hw-fault", "at": "2025-08-03T18:09:00Z", "level": "error", "text": "Heater sensor fault."}


def job(sec=53):
    return {"file": FILE, "started_at": f"2025-08-03T17:09:{sec:02d}Z"}


@pytest.fixture
def s(tmp_path):
    return HubState(path=tmp_path / "hub_state.json")


def end(s, alerts=(), t=100, state="complete"):
    return s.merge_alerts("u1", list(alerts), printer_state=state, job=None, now=T + t)


def stored(s):
    return s._load()["alerts"]["u1"]


def test_a_print_ending_resolves_its_own_live_alerts(s):
    s.merge_alerts("u1", [MSG], printer_state="printing", job=job(), now=T)
    shown = end(s)
    row = next(r for r in shown if r["id"] == "print-message")
    assert row["resolution"] == "print_ended" and row["live"] is False and row["level"] == "info"
    assert row["text"].startswith("The print has ended")


def test_a_printer_level_alert_is_not_relabelled_as_belonging_to_a_print(s):
    s.merge_alerts("u1", [HW], printer_state="idle", job=None, now=T)
    shown = end(s, [])        # cleared while idle
    row = next(r for r in shown if r["id"] == "hw-fault")
    assert row["resolution"] == "no_longer_reported"
    assert not row["text"].startswith("The print has ended")


def test_the_resolved_row_does_not_claim_the_print_is_live(s):
    s.merge_alerts("u1", [REC], printer_state="printing", job=job(), now=T)
    row = next(r for r in end(s) if r["id"] == "recording-stopped")
    assert "while it is printing" not in row["text"]
    assert "recorder is running" not in row["text"]
    assert "while it was printing" in row["text"]
    assert "while it is printing" in stored(s)["items"][0]["text"], "stored words untouched; rewrite is serve-time"


def _drifted_u1_state(s):
    """17 wobble 'recording_back' rows + 1 print_ended, as found in the user's hub_state.json."""
    items = []
    for i in range(17):
        items.append({"id": "recording-stopped", "at": "2025-08-03T19:09:08Z", "level": "error", "text": REC["text"],
                      "job": f"{FILE}@2025-08-03T17:09:{53 + i % 7:02d}Z", "live": True, "last_state": "printing",
                      "resolution": "recording_back", "resolved_at": f"2025-08-03T22:{i:02d}:00Z", "delivered_at": T})
    items.append(dict(items[0], resolution="print_ended", resolved_at="2025-08-03T20:09:00Z"))
    doc = s._load()
    doc.setdefault("alerts", {})["u1"] = {"items": items, "suppressed": [], "history": []}
    s._save(doc)


def test_standing_recording_back_rows_of_a_finished_print_are_retired_in_place(s):
    _drifted_u1_state(s)
    shown = end(s)
    assert [r["id"] for r in shown] == ["recording-stopped"], "he sees one row"
    assert shown[0]["resolution"] == "print_ended"
    assert shown[0]["text"].startswith("The print has ended")
    assert "Recording is working again" not in shown[0]["text"]
    st = stored(s)
    assert len(st["items"]) == 18 and st["history"] == [], "relabelled, nothing moved or deleted"
    assert {r["resolution"] for r in st["items"]} == {"print_ended"}


def test_the_one_time_relabel_is_idempotent(s):
    _drifted_u1_state(s)
    end(s, t=100)
    first = s._load()
    end(s, t=500)
    end(s, t=900)
    assert s._load() == first, "later reads change nothing at all, resolved_at included"


def test_a_mid_print_recovery_is_left_alone_while_the_print_runs(s):
    s.merge_alerts("u1", [REC], printer_state="printing", job=job(), now=T)
    s.merge_alerts("u1", [], printer_state="printing", job=job(), now=T + 10)
    row = stored(s)["items"][0]
    assert row["resolution"] == "recording_back"
    s.merge_alerts("u1", [], printer_state="printing", job=job(), now=T + 20)
    assert stored(s)["items"][0]["resolution"] == "recording_back"
