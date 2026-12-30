"""One print is one row: recording segments are folded into prints at READ time, and nothing is rewritten."""
from datetime import datetime, timedelta, timezone

from printerpilot_hub import paths
from printerpilot_hub.recorder import PRINT_GAP_S, RecordingStore, group_prints

from test_recorder import jpeg

T0 = datetime(2026, 10, 2, 3, 14, 1, tzinfo=timezone.utc)
FILE = "75x_Owl_Nightlight_fast_SV08Max.gcode"


def store_for(isolated_dirs):
    return RecordingStore(paths.recordings_dir(), paths.recorder_db_path(), min_free_bytes=1, free_fn=lambda: 10 ** 12)


def seg(store, printer, file, start, end, outcome, frames=1):
    j = store.start_job(printer, None, file, start)
    for i in range(frames):
        store.write_frame(j, printer, start + timedelta(seconds=5 * i), 1, "printing", jpeg())
    if end is not None:
        store.end_job(j, outcome, end)
    return j


def test_the_roll_boundary_merges_and_a_running_print_is_one_row_including_the_open_segment(isolated_dirs):
    s = store_for(isolated_dirs)
    a = seg(s, "sv08", FILE, T0, T0 + timedelta(hours=3), "unknown", 3)
    b = seg(s, "sv08", FILE, T0 + timedelta(hours=3, seconds=14), T0 + timedelta(hours=9), "unknown", 2)
    c = seg(s, "sv08", FILE, T0 + timedelta(hours=9, seconds=28), None, None, 4)
    now = T0 + timedelta(hours=15)
    rows = s.list_prints("sv08", now)
    assert len(rows) == 1
    r = rows[0]
    assert [x["job_id"] for x in r["segments"]] == [a, b, c]            # in time order
    assert r["print_id"] == a and r["frames"] == 9
    assert r["state"] == "in_progress" and r["ended_at"] is None
    assert r["duration_s"] == 15 * 3600                                  # first start to NOW, not one fragment


def test_a_genuine_reprint_hours_later_is_its_own_print(isolated_dirs):
    s = store_for(isolated_dirs)
    seg(s, "sv08", FILE, T0, T0 + timedelta(hours=1), "unknown")
    seg(s, "sv08", FILE, T0 + timedelta(hours=1, seconds=PRINT_GAP_S + 60), T0 + timedelta(hours=5), "complete")
    rows = s.list_prints("sv08", T0 + timedelta(hours=6))
    assert len(rows) == 2 and [r["state"] for r in rows] == ["complete", "not_recorded"]   # newest first


def test_a_printer_reported_end_is_a_real_end_even_if_the_next_run_starts_at_once(isolated_dirs):
    s = store_for(isolated_dirs)
    seg(s, "sv08", FILE, T0, T0 + timedelta(hours=1), "cancelled")
    seg(s, "sv08", FILE, T0 + timedelta(hours=1, seconds=20), T0 + timedelta(hours=2), "complete")
    assert [r["state"] for r in s.list_prints("sv08", T0 + timedelta(hours=3))] == ["complete", "cancelled"]


def test_the_same_file_on_two_printers_never_merges(isolated_dirs):
    s = store_for(isolated_dirs)
    seg(s, "sv08", FILE, T0, T0 + timedelta(hours=3), "unknown")
    seg(s, "u1", FILE, T0 + timedelta(hours=3, seconds=5), None, None)
    assert len(s.list_prints("sv08", T0 + timedelta(hours=4))) == 1
    assert len(s.list_prints("u1", T0 + timedelta(hours=4))) == 1


def test_a_different_file_does_not_merge(isolated_dirs):
    s = store_for(isolated_dirs)
    seg(s, "sv08", FILE, T0, T0 + timedelta(hours=3), "unknown")
    seg(s, "sv08", "other.gcode", T0 + timedelta(hours=3, seconds=5), None, None)
    assert len(s.list_prints("sv08", T0 + timedelta(hours=4))) == 2


def test_the_state_is_what_was_observed_never_a_guess(isolated_dirs):
    s = store_for(isolated_dirs)
    seg(s, "sv08", FILE, T0, T0 + timedelta(hours=3), "unknown")
    seg(s, "sv08", FILE, T0 + timedelta(hours=3, seconds=14), T0 + timedelta(hours=6), "complete")   # reported
    seg(s, "u1", "x.gcode", T0, T0 + timedelta(hours=1), "unknown")                                  # end never seen
    assert s.list_prints("sv08", T0 + timedelta(hours=7))[0]["state"] == "complete"
    assert s.list_prints("u1", T0 + timedelta(hours=7))[0]["state"] == "not_recorded"


def test_flags_are_merged_in_time_order_and_no_recording_is_changed(isolated_dirs):
    s = store_for(isolated_dirs)
    a = seg(s, "sv08", FILE, T0, T0 + timedelta(hours=1), "unknown")
    b = seg(s, "sv08", FILE, T0 + timedelta(hours=1, seconds=9), None, None)
    s.add_flag(b, T0 + timedelta(hours=2), 5, "pause", "later")
    s.add_flag(a, T0 + timedelta(minutes=5), 2, "error", "earlier")
    before = s.list_recordings("sv08")
    r = s.list_prints("sv08", T0 + timedelta(hours=3))[0]
    assert [f["text"] for f in r["flags"]] == ["earlier", "later"]
    assert s.list_recordings("sv08") == before and len(before) == 2    # still two stored segments


def test_group_prints_handles_no_segments():
    assert group_prints([], T0) == []
