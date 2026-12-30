#!/usr/bin/env python3
"""Put back together the prints the hub split when it restarted mid-print. DRY RUN unless you say --apply.

Before the hub learned to read the printer's own job id (print_identity.py), every restart mid-print opened a
second record. This finds the pieces that are PROVABLY one print and joins them, using the printer's own
history as the witness. It is conservative on purpose: a leftover fragment is better than a wrong merge in
someone's real history.

A set of pieces is joined only when ALL of this holds:
  * the printer's history lists ONE job (Moonraker `/server/history/list`: the Snapmaker U1 and Sovol SV08 Max),
    and that job has ENDED (a print still running belongs to the live hub, which now continues it itself);
  * every piece began inside that job's span: after the printer started it, after the previous job ended, and
    not inside any other job's span;
  * for each piece, a camera recording of the SAME FILE began at the same instant (the file is not stored on a
    ledger attempt, so the recording is the proof of it);
  * no piece before the last one claims a real outcome (success / failed / cancelled): the printer says one job
    and the ledger says otherwise, so the job is reported and left alone.
A Bambu has no history the hub can read, so nothing of its is touched (its pieces keep the read-time stitching
that already existed).

It ALSO recovers how each print ENDED, which is a separate job with a weaker test, and most of what was lost.
The printer's history says `completed` / `cancelled` / `klippy_shutdown` for every job it ran; the hub wrote
`outcome` "unknown" for any print it did not personally witness the end of. Proving the FILE needs a camera
recording and is required before two records are MERGED -- a wrong merge is worse than a leftover fragment --
but the OUTCOME needs no such proof: a Moonraker printer runs one job at a time, so an attempt that began
inside this job's span and inside no other job's span was watching this job, and the printer's verdict for the
job is its verdict too. That is why a print with no camera running can still be given a real answer.

What it does, and why every part is reversible. NOTHING append-only is rewritten or deleted:
  ledger    the LAST piece (the one that carries the real outcome) gets the printer's job id; every earlier piece is
            recorded as folded into it (`attempt_folds`). `attempts()` then shows one record, starting where the
            first piece did. `--undo` deletes those fold rows and every piece is its own record again.
  outcome   each attempt that was running inside the job and has no end recorded gets `attempt_print.end_state`
            (the printer's own word) and `outcome_source` "reconciled". The append-only `outcome` fact is left
            exactly as written -- "unknown" is the true record of what the hub knew at the time -- so this adds
            the printer's answer beside it rather than rewriting history. An attempt that already carries an
            `end_state`, or a real outcome, is never touched. `--undo` clears only rows marked "reconciled",
            setting `end_state` back to NULL (so a LEGACY non-verdict value there -- "offline", "printing",
            "idle" -- is not restored by an undo; it was never a verdict and now reads as no end either way).
  recorder  every recording of that file in the span gets the printer's job id (`jobs.printer_job_id`), which makes
            `list_prints` read them as one print. No frame moves. `--undo` clears the id again.

Before it changes anything it copies both databases beside themselves and writes a log of exactly what it did,
printed and saved: that log is what `--undo` reads.

  reconcile_print_fragments.py                         # dry run, prints the plan, changes nothing
  reconcile_print_fragments.py --apply                 # does it (backs up first)
  reconcile_print_fragments.py --undo <log.json>       # reverses a previous --apply
  reconcile_print_fragments.py --history-json snapmaker-u1=u1.json   # read history from a saved reply, no network

Run it while the hub is STOPPED if you can. If the hub is running it is still safe (SQLite locks, every write is
one short transaction, and a print still in progress is never touched) but the hub holds its own live attempt in
memory and will not see a fold made under it for an attempt that is still open: which is why those are skipped.
READ-ONLY with respect to every printer: one GET of its job history, nothing else, never a command.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from printerpilot_hub import paths  # noqa: E402
from printerpilot_hub.ledger import Ledger  # noqa: E402
from printerpilot_hub.print_identity import START_SKEW_S  # noqa: E402
from printerpilot_hub.recorder import RecordingStore, _parse_iso  # noqa: E402

HISTORY_LIMIT = 500
# Moonraker's own words for how a job ended -> the hub's (`print_identity.REPORTED_ENDS`). Everything else that
# ENDED is an error, which is the same rule `drivers.moonraker.map_history` applies to the same field: a
# `klippy_shutdown` or `klippy_disconnect` is a print that stopped without finishing, and saying so is a real
# answer where "unknown" was not. Jobs still running never reach here (`j["end"] is None` is skipped).
HISTORY_END = {"completed": "complete", "cancelled": "cancelled"}


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def fetch_history(host: str, limit: int = HISTORY_LIMIT, port: int = 7125) -> list[dict[str, Any]]:
    """ONE read-only GET. Anything else is a bug."""
    url = f"http://{host}:{port}/server/history/list?limit={int(limit)}&order=desc"
    with urllib.request.urlopen(urllib.request.Request(url, method="GET"), timeout=15) as r:
        return (json.load(r).get("result") or {}).get("jobs") or []


def spans(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for j in rows:
        try:
            start = float(j["start_time"])
        except (KeyError, TypeError, ValueError):
            continue
        end = j.get("end_time")
        out.append({"id": str(j.get("job_id")), "file": j.get("filename") or "", "status": j.get("status"),
                    "start": start, "end": float(end) if end else None,
                    "print_s": float(j["print_duration"]) if j.get("print_duration") else None})
    return sorted(out, key=lambda x: x["start"])


def plan_printer(printer_id: str, rows: list[dict[str, Any]], ledger: Ledger, store: RecordingStore) -> list[dict[str, Any]]:
    """The plan for one printer: one entry per printer job that has fragments to join, plus the jobs left alone
    and why. Reads only."""
    jobs = spans(rows)
    plans = []
    for j in jobs:
        if j["end"] is None:
            continue                                   # still running: the live hub continues it itself
        key = f"moonraker:{j['id']}"
        prev_end = max((o["end"] for o in jobs if o is not j and o["end"] is not None
                        and o["end"] <= j["start"] + START_SKEW_S), default=None)
        others = tuple((o["start"], o["end"] if o["end"] is not None else float("inf"))
                       for o in jobs if o is not j)
        rec = store.legacy_jobs_in_span(printer_id, j["file"], max(j["start"] - START_SKEW_S, prev_end or float("-inf")),
                                        j["end"])
        rec = [r for r in rec if not any(a <= _parse_iso(r["started_at"]).timestamp() <= b for a, b in others)]
        starts = tuple(_parse_iso(r["started_at"]).timestamp() for r in rec)
        lp = ledger.plan_job_span(printer_id, key=key, file=j["file"], start_epoch=j["start"], end_epoch=j["end"],
                                  prev_end_epoch=prev_end, other_spans=others, legacy_starts=starts)
        pieces = lp["pieces"]
        # WHAT THE PRINTER SAYS HAPPENED, which this script has always read and always thrown away. `j["status"]`
        # was printed in the dry-run line and never recorded, so a reconciliation stitched the pieces of a print
        # back together and STILL left it saying "unknown" -- the printer's answer was on screen and went nowhere.
        end_state = HISTORY_END.get(j["status"], "error")
        recover = ledger.plan_outcome_recovery(printer_id, key=key, start_epoch=j["start"], end_epoch=j["end"],
                                               prev_end_epoch=prev_end, other_spans=others)
        if len(pieces) < 2 and len(rec) < 2 and not recover:
            continue                                   # nothing was split and nothing is missing an outcome
        already = len(pieces) == 1 and (ledger.print_info(pieces[0]) or {}).get("printer_job_id") == key
        plans.append({"printer": printer_id, "printer_job_id": key, "file": j["file"], "status": j["status"],
                      "job_start": _iso(j["start"]), "job_end": _iso(j["end"]),
                      "ledger": {"pieces": pieces, "survivor": lp["survivor"], "left": lp["left"],
                                 "conflict": lp["conflict"], "already_done": already,
                                 "first_started_epoch": lp["first_started_epoch"]},
                      "outcome": {"attempts": recover, "end_state": end_state},
                      "recorder": {"jobs": [r["job_id"] for r in rec]},
                      "_start_epoch": j["start"], "_prev_end": prev_end, "_print_s": j["print_s"]})
    return plans


def apply_plan(plan: dict[str, Any], ledger: Ledger, store: RecordingStore) -> dict[str, Any]:
    """Carry out one plan and say exactly what was done."""
    done: dict[str, Any] = {"ledger_folded": [], "ledger_survivor": None, "recorder_stamped": [],
                            "outcomes_recovered": []}
    lg = plan["ledger"]
    if len(lg["pieces"]) >= 2 and not lg["conflict"] and not lg["already_done"]:
        if ledger.apply_job_span(plan["printer"], {"pieces": lg["pieces"], "survivor": lg["survivor"],
                                                   "first_started_epoch": lg["first_started_epoch"],
                                                   "conflict": None},
                                 key=plan["printer_job_id"], file=plan["file"], start_epoch=plan["_start_epoch"],
                                 why="reconciled from the printer's own job history", print_s=plan.get("_print_s")):
            done["ledger_folded"] = lg["pieces"][:-1]
            done["ledger_survivor"] = lg["survivor"]
            done["time_set"] = plan.get("_print_s") is not None
    oc = plan.get("outcome") or {}
    if oc.get("attempts") and oc.get("end_state"):
        if ledger.record_reconciled_outcome(oc["attempts"], oc["end_state"]):
            done["outcomes_recovered"] = oc["attempts"]
    ids = plan["recorder"]["jobs"]
    if len(ids) >= 2:
        first = store._db.execute("SELECT started_at FROM jobs WHERE job_id=?", (ids[0],)).fetchone()[0]
        obs = "start" if 0 <= _parse_iso(first).timestamp() - plan["_start_epoch"] <= 90 else "mid_print"
        store.stamp_jobs(ids, plan["printer_job_id"], obs)
        done["recorder_stamped"] = ids
    return done


def undo(log: dict[str, Any], ledger: Ledger, store: RecordingStore) -> dict[str, int]:
    folded = [f for e in log["applied"] for f in e["done"]["ledger_folded"]]
    survivors = [e["done"]["ledger_survivor"] for e in log["applied"] if e["done"]["ledger_survivor"]]
    stamped = [j for e in log["applied"] for j in e["done"]["recorder_stamped"]]
    recovered = [a for e in log["applied"] for a in e["done"].get("outcomes_recovered", [])]
    n_f = ledger.unfold(folded)
    # Only rows this script wrote (`outcome_source` == "reconciled") are cleared, so an undo can never remove a
    # verdict the live hub saw for itself.
    n_o = ledger.clear_reconciled_outcome(recovered)
    with ledger._lock:
        db = ledger._conn()
        with db:
            for e in log["applied"]:   # the restart events and printing time the apply wrote, and only those
                s = e["done"]["ledger_survivor"]
                if s:
                    db.execute("DELETE FROM attempt_events WHERE attempt_id=? AND kind='hub_restart' "
                               "AND detail LIKE '%\"reconciled\": true%'", (s,))
                    if e["done"].get("time_set"):
                        db.execute("DELETE FROM attempt_time WHERE attempt_id=?", (s,))
            for s in survivors:    # the survivor keeps nothing the apply put there
                db.execute("DELETE FROM attempt_print WHERE attempt_id=? AND last_seen_epoch IS NULL AND end_state IS NULL",
                           (s,))
                db.execute("UPDATE attempt_print SET printer_job_id=NULL, observed_from=NULL, printer_start_epoch=NULL "
                           "WHERE attempt_id=?", (s,))
            for f in folded:
                db.execute("DELETE FROM attempt_print WHERE attempt_id=? AND last_seen_epoch IS NULL AND end_state IS NULL",
                           (f,))
    n_s = 0
    with store._lock:
        for j in stamped:
            n_s += store._db.execute("UPDATE jobs SET printer_job_id=NULL, observed_from=NULL WHERE job_id=?", (j,)).rowcount
        store._db.commit()
    return {"unfolded": n_f, "recordings_cleared": n_s, "outcomes_cleared": n_o}


def backup(db_path: Path, tag: str) -> Path:
    dest = db_path.with_name(f"{db_path.name}.pre-reconcile-{tag}")
    src = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    dst = sqlite3.connect(dest)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return dest


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--apply", action="store_true", help="make the changes (default: print the plan only)")
    ap.add_argument("--undo", metavar="LOG", help="reverse a previous --apply from its log")
    ap.add_argument("--printer", action="append", help="only this printer id (repeatable)")
    ap.add_argument("--history-json", action="append", default=[], metavar="ID=FILE",
                    help="read this printer's history from a saved /server/history/list reply instead of the network")
    ap.add_argument("--log", help="where to write the log of what was done")
    a = ap.parse_args(argv)

    ledger, store = Ledger(), RecordingStore()
    try:
        if a.undo:
            res = undo(json.loads(Path(a.undo).read_text()), ledger, store)
            print(f"undone: {res}")
            return 0
        saved = dict(x.split("=", 1) for x in a.history_json)
        cfg = json.loads(paths.printers_config_path().read_text()) if paths.printers_config_path().exists() else {}
        printers = {p["id"]: p for p in cfg.get("printers", [])}
        targets = a.printer or sorted(set(printers) | set(saved))
        all_plans: list[dict[str, Any]] = []
        for pid in targets:
            if pid in saved:
                rows = (json.loads(Path(saved[pid]).read_text()).get("result") or {}).get("jobs") or []
            elif printers.get(pid, {}).get("family") == "moonraker":
                try:
                    rows = fetch_history(printers[pid]["host"])
                except Exception as e:   # noqa: BLE001
                    print(f"{pid}: cannot read the printer's history ({type(e).__name__}); left alone")
                    continue
            else:
                print(f"{pid}: no job history the hub can read; left alone")
                continue
            all_plans += plan_printer(pid, rows, ledger, store)
        todo = [p for p in all_plans if (len(p["ledger"]["pieces"]) >= 2 and not p["ledger"]["conflict"]
                                         and not p["ledger"]["already_done"]) or len(p["recorder"]["jobs"]) >= 2
                or p["outcome"]["attempts"]]
        for p in all_plans:
            lg = p["ledger"]
            note = ("CONFLICT: " + lg["conflict"]) if lg["conflict"] else ("already reconciled" if lg["already_done"] else "")
            print(f"{p['printer']:14} {p['printer_job_id']:20} {p['job_start']} -> {p['job_end']} {p['status']:10} "
                  f"ledger pieces {len(lg['pieces'])}, recordings {len(p['recorder']['jobs'])}, "
                  f"outcome -> {p['outcome']['end_state']} for {len(p['outcome']['attempts'])} {note}")
            for left in lg["left"]:
                print(f"{'':14} not merged: {left['id']}: {left['why']}")
        n_oc = sum(len(p["outcome"]["attempts"]) for p in todo)
        print(f"\n{len(todo)} printer job(s) to act on; {len(all_plans) - len(todo)} left as they are.")
        print(f"{n_oc} attempt(s) would get the printer's own verdict for how they ended.")
        if not a.apply:
            print("DRY RUN: nothing was changed. Re-run with --apply to join them.")
            return 0
        if not todo:
            return 0
        tag = time.strftime("%Y%m%dT%H%M%S")
        backups = [str(backup(ledger.db_path, tag)), str(backup(store.db_path, tag))]
        applied = [{"plan": {k: v for k, v in p.items() if not k.startswith("_")}, "done": apply_plan(p, ledger, store)}
                   for p in todo]
        log_path = Path(a.log) if a.log else paths.data_dir() / f"reconcile-{tag}.json"
        log_path.write_text(json.dumps({"at": tag, "backups": backups, "applied": applied}, indent=1))
        print(f"done. backups: {backups}\nlog (for --undo): {log_path}")
        return 0
    finally:
        ledger.close()
        store.close()


if __name__ == "__main__":
    raise SystemExit(main())
