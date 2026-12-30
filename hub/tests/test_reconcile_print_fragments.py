"""Putting back the prints the old hub split. Real Ledger and RecordingStore, the printer's history as a saved reply."""
import importlib.util
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from printerpilot_hub import paths
from printerpilot_hub.ledger import Ledger
from printerpilot_hub.recorder import RecordingStore

SPEC = importlib.util.spec_from_file_location(
    "reconcile_print_fragments", Path(__file__).resolve().parents[1] / "scripts" / "reconcile_print_fragments.py")
rpf = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(rpf)

FILE = "10x_Owl_Beacon_U1_5h48m.gcode"
D = datetime(2025, 8, 10, tzinfo=timezone.utc)


def at(h, m=0, s=0):
    return D + timedelta(hours=h, minutes=m, seconds=s)


def epoch(h, m=0, s=0):
    return at(h, m, s).timestamp()


HISTORY = {"result": {"jobs": [
    {"job_id": "00019B", "status": "in_progress", "filename": FILE, "start_time": epoch(14, 48, 26)},
    {"job_id": "00019A", "status": "completed", "filename": FILE, "start_time": epoch(8, 15, 57), "end_time": epoch(14, 43, 58),
     "print_duration": 23148.0},
    {"job_id": "000199", "status": "completed", "filename": "other.gcode", "start_time": epoch(-9), "end_time": epoch(1, 6, 27)},
]}}


def dump(path):
    c = sqlite3.connect(path)
    try:
        return {t: c.execute(f"SELECT * FROM {t} ORDER BY 1,2").fetchall() for t in
                ("attempts", "attempt_facts", "commands", "eta_predictions", "interventions")} if "attempts" in [
            r[0] for r in c.execute("SELECT name FROM sqlite_master")] else {
            t: c.execute(f"SELECT * FROM {t} ORDER BY 1,2").fetchall() for t in ("frames", "flags")} | {
            "jobs": [r[:7] for r in c.execute("SELECT * FROM jobs ORDER BY 1")]}
    finally:
        c.close()


@pytest.fixture
def world(isolated_dirs, tmp_path):
    """What the OLD hub left behind: two halves of print FA, a decoy, and the start of the running print FB."""
    lg = Ledger()
    st = RecordingStore(paths.recordings_dir(), paths.recorder_db_path(), min_free_bytes=1, free_fn=lambda: 10 ** 12)
    ids = {}
    for name, start, end, outcome, rec_file in (
            ("A", at(8, 15, 58), at(12, 56, 30), "unknown", FILE),                   # 4.68 h, outcome unknown
            ("B", at(12, 57), at(14, 43, 59), "success", FILE),            # 1.78 h, success, layer 172 of 172
            ("decoy", at(10), None, "unknown", None),                      # in the span but NO recording of the file
            ("FB", at(14, 48, 26), None, None, FILE)):                     # the running print: never touched
        aid = lg.start_attempt("snapmaker-u1", started_at=start)
        if outcome:
            lg.finish_attempt(aid, outcome, **({"ended_at": end} if end else {}))
        ids[name] = aid
        if rec_file:
            j = st.start_job("snapmaker-u1", None, rec_file, start)
            if end or outcome:
                st.end_job(j, "complete" if outcome == "success" else "unknown", end or start + timedelta(hours=1))
    hist = tmp_path / "u1.json"
    hist.write_text(json.dumps(HISTORY))
    yield lg, st, ids, hist
    lg.close()
    st.close()


def run(hist, *flags):
    return rpf.main(["--history-json", f"snapmaker-u1={hist}", *flags])


def test_a_dry_run_changes_nothing(world, capsys):
    lg, st, ids, hist = world
    before = (dump(lg.db_path), dump(st.db_path))
    assert run(hist) == 0
    assert (dump(lg.db_path), dump(st.db_path)) == before
    out = capsys.readouterr().out
    assert "DRY RUN" in out and "moonraker:00019A" in out
    assert not list(lg.db_path.parent.glob("*pre-reconcile*"))             # no backup, because nothing was done


def test_apply_joins_exactly_the_provable_pieces_and_leaves_the_rest(world):
    lg, st, ids, hist = world
    assert run(hist, "--apply") == 0
    cur = {a["attempt_id"]: a for a in lg.attempts("snapmaker-u1")}
    assert set(cur) == {ids["B"], ids["decoy"], ids["FB"]}                 # A folded into B; the rest stand alone
    b = cur[ids["B"]]
    assert b["started_at"] == "2025-08-10T08:15:58Z" and b["ended_at"] == "2025-08-10T14:43:59Z"
    assert b["outcome"] == "success" and b["printer_job_id"] == "moonraker:00019A" and b["fragments"] == [ids["A"]]
    assert b["printer_started_at"] == "2025-08-10T08:15:57Z" and b["observed_from"] == "start"
    assert cur[ids["decoy"]]["printer_job_id"] is None                     # its file was unproven: left
    assert cur[ids["FB"]]["printer_job_id"] is None                        # still running: the live hub's
    prints = st.list_prints("snapmaker-u1", at(20))
    assert [(p["printer_job_id"], len(p["segments"])) for p in prints] == [(None, 1), ("moonraker:00019A", 2)]


def test_apply_is_logged_backed_up_and_idempotent(world, capsys):
    lg, st, ids, hist = world
    original = (dump(lg.db_path), dump(st.db_path))
    run(hist, "--apply")
    [log] = list(lg.db_path.parent.glob("reconcile-*.json"))
    doc = json.loads(log.read_text())
    assert doc["applied"][0]["done"]["ledger_folded"] == [ids["A"]]
    assert doc["applied"][0]["done"]["ledger_survivor"] == ids["B"]
    for b in doc["backups"]:
        assert Path(b).exists()
    assert dump(doc["backups"][0]) == original[0] and dump(doc["backups"][1]) == original[1]   # exact pre-state
    after = (dump(lg.db_path), dump(st.db_path))
    capsys.readouterr()
    run(hist, "--apply")
    out = capsys.readouterr().out
    assert "0 printer job(s) to act on" in out                 # nothing left to join...
    assert "0 attempt(s) would get the printer's own verdict" in out   # ...and no outcome left to recover
    assert (dump(lg.db_path), dump(st.db_path)) == after


def test_the_ledger_history_itself_is_never_rewritten(world):
    lg, st, ids, hist = world
    before = dump(lg.db_path)
    run(hist, "--apply")
    after = dump(lg.db_path)
    assert after == before                                                 # attempts, facts, commands: byte for byte


def test_undo_restores_every_piece_as_its_own_record(world):
    lg, st, ids, hist = world
    before = [len(p["segments"]) for p in st.list_prints("snapmaker-u1", at(20))]
    run(hist, "--apply")
    [log] = list(lg.db_path.parent.glob("reconcile-*.json"))
    rpf.main(["--undo", str(log)])
    assert {a["attempt_id"] for a in lg.attempts("snapmaker-u1")} == set(ids.values())
    assert all(a["printer_job_id"] is None and a["observed_from"] == "not_recorded"
               for a in lg.attempts("snapmaker-u1"))
    # back to exactly what the read-time stitching of the old rules showed before the apply
    assert [len(p["segments"]) for p in st.list_prints("snapmaker-u1", at(20))] == before
    assert all(r["printer_job_id"] is None for r in st.list_recordings("snapmaker-u1"))


def test_a_middle_piece_with_a_real_outcome_is_a_conflict_and_nothing_is_joined(isolated_dirs, tmp_path):
    lg = Ledger()
    st = RecordingStore(paths.recordings_dir(), paths.recorder_db_path(), min_free_bytes=1, free_fn=lambda: 10 ** 12)
    for start, outcome in ((at(8, 15, 58), "success"), (at(12, 57), "success")):     # a 'success' BEFORE the last piece
        a = lg.start_attempt("snapmaker-u1", started_at=start)
        lg.finish_attempt(a, outcome, ended_at=start + timedelta(hours=1))
        st.start_job("snapmaker-u1", None, FILE, start)
    hist = tmp_path / "h.json"
    hist.write_text(json.dumps(HISTORY))
    before = dump(lg.db_path)
    rpf.main(["--history-json", f"snapmaker-u1={hist}", "--apply"])
    assert len(lg.attempts("snapmaker-u1")) == 2 and dump(lg.db_path) == before
    lg.close()
    st.close()


def test_a_piece_inside_another_jobs_span_is_never_taken(isolated_dirs, tmp_path):
    lg = Ledger()
    st = RecordingStore(paths.recordings_dir(), paths.recorder_db_path(), min_free_bytes=1, free_fn=lambda: 10 ** 12)
    for start in (at(8, 15, 58), at(9)):
        lg.start_attempt("snapmaker-u1", started_at=start)
        st.start_job("snapmaker-u1", None, FILE, start)
    two_jobs = {"result": {"jobs": [
        {"job_id": "00019A", "status": "completed", "filename": FILE, "start_time": epoch(8, 15, 57), "end_time": epoch(8, 50)},
        {"job_id": "0000FA2", "status": "completed", "filename": FILE, "start_time": epoch(8, 55), "end_time": epoch(11)}]}}
    hist = tmp_path / "h.json"
    hist.write_text(json.dumps(two_jobs))
    rpf.main(["--history-json", f"snapmaker-u1={hist}", "--apply"])
    assert len(lg.attempts("snapmaker-u1")) == 2                           # one piece per printer job: nothing to join
    lg.close()
    st.close()


def test_a_printer_with_no_readable_history_is_left_entirely_alone(isolated_dirs, tmp_path, capsys):
    paths.printers_config_path().write_text(json.dumps({"printers": [{"id": "bambu-a1", "family": "bambu", "host": "x"}]}))
    rpf.main([])
    assert "no job history the hub can read; left alone" in capsys.readouterr().out


def test_a_reconciled_print_shows_the_restart_it_had_and_the_printers_own_printing_time_and_undo_removes_both(world):
    lg, st, ids, hist = world
    run(hist, "--apply")
    b = {a["attempt_id"]: a for a in lg.attempts("snapmaker-u1")}[ids["B"]]
    [r] = [e for e in b["events"] if e["kind"] == "hub_restart"]
    assert (r["at"], r["ended_at"]) == ("2025-08-10T12:56:30Z", "2025-08-10T12:57:00Z")
    assert b["printing_s"] == 23148 and b["printing_s_source"] == "printer"      # the printer's, 6.43 h
    assert b["wall_s"] == round(epoch(14, 43, 59) - epoch(8, 15, 57))            # 6.47 h, not 4.68 + 1.78
    [log] = list(lg.db_path.parent.glob("reconcile-*.json"))
    rpf.main(["--undo", str(log)])
    c = lg._conn()
    assert c.execute("SELECT COUNT(*) FROM attempt_events").fetchone()[0] == 0
    assert c.execute("SELECT COUNT(*) FROM attempt_time").fetchone()[0] == 0


# --------------------------------------------------------------------------------------------------------------
# Recovering HOW IT ENDED, which is a separate question from which pieces are one print.
#
# This script always read the printer's own verdict (`j["status"]`), printed it in the dry-run line, and then threw it
# away: a reconciliation stitched the pieces of a print back together and STILL left it saying "unknown". Measured on the
# user's real ledger, 47 of the 66 prints with no recorded end are answerable from the two Moonraker printers' own
# history, and 21 of those were stranded by the file-proof rule alone.
# --------------------------------------------------------------------------------------------------------------
def test_the_printers_own_verdict_is_recorded_for_a_print_that_had_none(world):
    lg, st, ids, hist = world
    assert lg.attempts("snapmaker-u1") and lg.attempt(ids["A"])["end_state"] is None
    assert run(hist, "--apply") == 0
    a = lg.attempt(ids["A"])
    assert a["end_state"] == "complete", "the printer said `completed` and the ledger still said nothing"
    assert a["outcome_source"] == "reconciled"
    assert a["outcome"] == "unknown", "the append-only record of what the HUB knew may not be rewritten"


def test_an_outcome_is_recovered_even_when_no_camera_proves_the_file(world):
    """The 21 stranded prints. `decoy` began inside the job's span with NO recording of the file, so it is
    rightly never MERGED -- but a Moonraker printer runs one job at a time, so it was watching this job and the
    printer's verdict for the job is its verdict too. Proving the file and proving the outcome are different
    questions, and requiring the harder proof for both is what lost these."""
    lg, st, ids, hist = world
    assert run(hist, "--apply") == 0
    d = lg.attempt(ids["decoy"])
    assert d["printer_job_id"] is None, "an unproven file must still never be merged into another print"
    assert d["end_state"] == "complete", "its outcome was knowable and was left as a shrug"
    assert d["outcome_source"] == "reconciled"


def test_a_running_print_is_never_given_a_verdict(world):
    """FB is `in_progress` in the printer's history: the live hub owns it and it has not ended."""
    lg, st, ids, hist = world
    assert run(hist, "--apply") == 0
    fb = lg.attempt(ids["FB"])
    assert fb["end_state"] is None and fb["outcome_source"] is None
    assert fb["outcome"] is None


def test_a_print_that_already_knows_how_it_ended_is_left_alone(world):
    """B finished `success`, and the hub watched it do so. A reconciliation never overrules that."""
    lg, st, ids, hist = world
    lg.note_end_state(ids["B"], "complete", source="printer")
    assert run(hist, "--apply") == 0
    b = lg.attempt(ids["B"])
    assert b["outcome_source"] == "printer", "a verdict the hub saw for itself was overwritten by a later guess"
    assert b["end_state"] == "complete"


def test_undo_removes_only_the_verdicts_this_script_wrote(world):
    lg, st, ids, hist = world
    lg.note_end_state(ids["B"], "complete", source="printer")
    assert run(hist, "--apply") == 0
    [log] = list(lg.db_path.parent.glob("reconcile-*.json"))
    assert run(hist, "--undo", str(log)) == 0
    assert lg.attempt(ids["A"])["end_state"] is None             # recovered then withdrawn
    assert lg.attempt(ids["A"])["outcome_source"] is None
    assert lg.attempt(ids["decoy"])["end_state"] is None
    assert lg.attempt(ids["B"])["outcome_source"] == "printer"   # never this script's to remove
    assert lg.attempt(ids["B"])["end_state"] == "complete"


def test_outcome_recovery_leaves_alone_what_it_cannot_claim(isolated_dirs):
    """`plan_outcome_recovery` directly: who is in the span, and who is excluded and why. Each exclusion is a
    way a verdict could be attributed to the wrong print, which is worse than leaving it unknown."""
    lg = Ledger()
    try:
        span = (epoch(8), epoch(14))                        # the job we have a verdict for
        # A different job of the same printer whose span sits INSIDE ours. It has to be nested to test
        # anything: an attempt merely earlier than our job is already excluded by `prev_end_epoch`, so a test
        # using a disjoint span passes with the `other_spans` check deleted and pins nothing (caught by the
        # revert-check). Only an attempt inside BOTH spans is ambiguous, and ambiguity is the one thing that
        # must never be given a verdict.
        other = (epoch(10), epoch(11))
        mine = lg.start_attempt("snapmaker-u1", started_at=at(9))
        lg.finish_attempt(mine, "unknown", ended_at=at(9, 30))
        nested = lg.start_attempt("snapmaker-u1", started_at=at(10, 30))
        lg.finish_attempt(nested, "unknown", ended_at=at(10, 45))
        elsewhere = lg.start_attempt("snapmaker-u1", started_at=at(3))
        lg.finish_attempt(elsewhere, "unknown", ended_at=at(3, 30))
        before = lg.start_attempt("snapmaker-u1", started_at=at(1))
        lg.finish_attempt(before, "unknown", ended_at=at(1, 30))
        finished = lg.start_attempt("snapmaker-u1", started_at=at(11))
        lg.finish_attempt(finished, "success", ended_at=at(12))
        told = lg.start_attempt("snapmaker-u1", started_at=at(12, 30))
        lg.finish_attempt(told, "unknown", ended_at=at(13))
        lg.note_end_state(told, "cancelled", source="printer")
        theirs = lg.start_attempt("bambu-a1", started_at=at(9, 30))
        lg.finish_attempt(theirs, "unknown", ended_at=at(10))

        got = lg.plan_outcome_recovery("snapmaker-u1", key="moonraker:00019A", start_epoch=span[0],
                                       end_epoch=span[1], prev_end_epoch=epoch(4), other_spans=(other,))
        assert got == [mine], {"nested": nested, "elsewhere": elsewhere, "before": before,
                               "finished": finished, "told": told, "theirs": theirs, "got": got}
    finally:
        lg.close()


def test_a_recovered_verdict_is_readable_on_the_attempt(isolated_dirs):
    """`_assemble` is the ONLY way anything reaches `attempt()`, and it never carried `end_state`. So the
    printer's own verdict was recorded by `note_end_state` onwards and could not be read back by anything at
    all -- which is why `howwasit.open_ask`'s `attempt.get("end_state")` fallback could never fire, and why a
    print the printer had plainly called `complete` still read as a shrug downstream."""
    lg = Ledger()
    try:
        aid = lg.start_attempt("snapmaker-u1", started_at=at(9))
        lg.finish_attempt(aid, "unknown", ended_at=at(10))
        assert lg.attempt(aid)["end_state"] is None and lg.attempt(aid)["outcome_source"] is None
        assert lg.record_reconciled_outcome([aid], "complete") == 1
        a = lg.attempt(aid)
        assert a["end_state"] == "complete" and a["outcome_source"] == "reconciled"
        assert lg.attempts("snapmaker-u1")[0]["end_state"] == "complete"   # and on the list, not just the one
    finally:
        lg.close()


def test_a_legacy_offline_end_state_is_not_a_verdict_and_never_blocks_recovery(isolated_dirs):
    """`note_end_state` used to be handed the printer's RAW state, so the user's ledger holds 43 rows saying
    `end_state`, 3 "printing" and 1 "idle": the state at the moment the hub gave up looking, filed as though it
    were how the print ended. Those are not verdicts.

    Two things must follow. They must not be READ as a verdict -- "offline" is a claim the printer never made,
    and is worse than no answer. And they must not BLOCK recovery, because they sit on precisely the prints
    that the offline bug lost, which is what this recovery exists for."""
    lg = Ledger()
    try:
        for state in ("offline", "printing", "idle"):
            aid = lg.start_attempt("snapmaker-u1", started_at=at(9))
            lg.finish_attempt(aid, "unknown", ended_at=at(10))
            lg.note_end_state(aid, state)                       # exactly what the old recorder wrote
            assert lg.attempt(aid)["end_state"] is None, f"{state!r} was read back as a verdict"

            got = lg.plan_outcome_recovery("snapmaker-u1", key="moonraker:00019A", start_epoch=epoch(8),
                                           end_epoch=epoch(14), prev_end_epoch=epoch(4))
            assert aid in got, f"a legacy {state!r} blocked the recovery of a print that had no answer"
            assert lg.record_reconciled_outcome([aid], "complete") == 1
            assert lg.attempt(aid)["end_state"] == "complete"
            assert lg.attempt(aid)["outcome_source"] == "reconciled"
    finally:
        lg.close()
