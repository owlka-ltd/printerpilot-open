"""IS THIS ALERT TRUE **NOW**? The pure half of the answer.

WHY THIS FILE EXISTS, from the night it cost the user his sleep (00:20). The hub used to ACCUMULATE alerts: a
driver reported a fault, `HubState.merge_alerts` wrote it down, and it stayed written down until a human
pressed Clear. So an alert was a permanent record of something that was once true, displayed as the printer's
PRESENT condition — and a printer that had recovered looked identical to one that was still broken.

It produced two false stories in one evening, and one of them woke him:

1. Six Bambu codes stood on his alert screen, decoded correctly into "a jammed filament in AMS lite
   slot 3". They were ONE and THREE HOURS old and merely uncleared. He got out of bed at midnight.
   The A1 had been printing fine the whole time.
2. HMS `0300400C` ("The task was canceled") from a print that ENDED at 19:13:58 was still being
   shown beside a different, healthy job that STARTED at 19:32:34 — so he could not tell whether his
   A1 was printing.

THE RULE. An alert is live only while the printer is still reporting it, in the job it belongs to.
Bambu sends `hms` as a list and `print_error` as a field in every status payload; Moonraker sends
`print_stats.state` and `print_stats.message`. A code absent from the CURRENT payload is a fault
that has cleared, and it retires with no human action.

THE COUNTER-RULE, WHICH OUTRANKS IT. The user's hardest standing rule is that a real message must never be
lost, and auto-retiring is exactly how you lose one: a fault that appears and clears between two polls, or
while his phone is off, would vanish having never been seen. So **nothing retires until we have positive
evidence it was served to a client**, and then not for `RESOLVED_NOTE_KEEP_S` after that. A resolved fault
shown once is a far better failure than a resolved fault never shown.

WHERE A RESOLVED ALERT LIVES (changed, after the A1 jam screen). It used to stay on the MAIN SCREEN for a
ten-minute dwell, as a live-looking "Needs you" card that said the fault had "fixed itself". He had cleared
that jam by hand Two corrections, both made here:

* **The hub cannot tell a printer recovering from a person fixing it.** All it observes is that the
  printer stopped reporting the fault. So it says exactly that and no more, and the wire word is
  `no_longer_reported`, not `recovered`.
* **A resolved alert is a NOTIFICATION, never a "Needs you" item.** `served()` sends it at level
  `info`, which the app's Needs-you strip already excludes (`PrintersLogic.needsYou` only considers
  `level != .info`), while the bell lists every alert in `Printer.alerts`. So it leaves the main
  screen the instant it resolves and is in the bell, with its past-tense text, until it is cleared
  or `RESOLVED_NOTE_KEEP_S` after he was first served it. The old dwell's job (a glance within ten
  minutes) is done far better by a record that does not depend on the glance. The record never
  falls on the floor: the row stays in `alerts` (the only list the current app draws) until it is
  cleared or evicted, and both of those move it to `alert_history`.

EVERY DECISION HERE FAILS TOWARDS SHOWING HIM SOMETHING. Each one says so at the point it is made.

NOTHING HERE READS A FILE, A PRINTER OR A CLOCK IT WAS NOT HANDED. `state.HubState.merge_alerts` is
the only caller; it owns the disk and the lock, and this owns the lifecycle. Split out deliberately
so the rules can be exercised without a state file, a printer or a hub.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

#: What a v1 app is promised (`docs/HUB-API-CONTRACT.md`, "alerts"). A persisted row also carries bookkeeping — `job`,
#: `live`, `delivered_at`, `resolution`, `last_state` — and `served()` projects it away rather than relying on the client
#: to ignore it. Before this module the stored dict WAS the served dict, so any field added here would have gone on the
#: wire by accident. `body` is a plain-English second sentence an alert may carry for its card: only the hub's own
#: "restarted for you" notice sets it. Not `detail`, which on Klipper alerts is the printer's raw words. `pill` is the
#: few words the apps show in the printer's status pill for that alert's card ("Restarted for you · bed held at 65°C");
#: again only the "restarted for you" notice sets it.
WIRE_KEYS = ("id", "at", "level", "text", "kind", "body", "pill")

#: The words a Bambu print error starts with when the print never ran (`drivers.bambu.NOT_STARTED_LEAD`, kept equal by
#: `test_failed_start_alert.py`; not imported, so this module stays free of the drivers).
NOT_STARTED_LEAD = "Didn't start: the printer rejected the file."

#: What the hub actually OBSERVED when a fault stops: the printer's status no longer contains it. NOT
#: "the printer recovered": a person walking over and clearing a jam looks identical from here.
#: Replaces `recovered`, which was both the stored and the wire word. Rows already on disk carry the
#: old word; `served()` maps it.
NO_LONGER_REPORTED = "no_longer_reported"
_LEGACY_RESOLUTIONS = {"recovered": NO_LONGER_REPORTED}

#: HOW LONG A RESOLVED ALERT STAYS IN THE NOTIFICATIONS LIST AFTER WE FIRST MANAGED TO SERVE IT.
#:
#: This was `RESOLVED_DWELL_S = 600`, ten minutes on the LIVE list. It is now a week, because a
#: resolved alert no longer sits on the main screen at all (see the module header): the bell is its
#: home, and the only way the bell is a record rather than a ten-minute window is if the row stays.
#: Retiring still requires evidence the RESOLVED form was served, so a fault that cleared while his
#: phone was off is held for as long as it takes. At retirement the row moves to `alert_history`,
#: which the CURRENT app does not draw, so this is long on purpose.
#:
#: **MEASURED FROM THE FIRST DELIVERY OF THE RESOLVED FORM, not of the live alert.** `advance` clears
#: `delivered_at` the moment an alert resolves, and that is the review correction: the first cut
#: measured from the live delivery, so a fault delivered at 03:00 that cleared at 05:00 was already
#: two hours past its window and retired on the read that resolved it. He would have opened the app at
#: 07:00 and been told nothing at all.
#:
#: Throughout, the row carries `resolved_at` and `served()` rewrites its text into the past tense
#: with its age, so it cannot be read as "now".
RESOLVED_NOTE_KEEP_S = 7 * 86_400.0

#: How much retired history is kept per printer. Enough to explain an evening; `at`, `resolved_at`
#: and the job are kept with each, because "what happened and when" is the whole point of history.
MAX_ALERT_HISTORY = 30

#: THE PRINTER'S OWN WORD FOR "THIS PRINT DIED", and the only one.
#:
#: A print that failed is NOT resolved by the job ending — he still needs to know his print is dead,
#: so an alert stamped `print_failed` outlives the disappearance of the code that caused it.
#:
#: **`cancelled` IS DELIBERATELY NOT IN THIS LIST, and putting it in would recreate the `0300400C` bug
#: exactly.** That code IS "The task was canceled"; treating a cancel as a fault would pin it to his screen for
#: ever, which is the second of the two failures above. A cancel caused by a FAULT is still caught, because the
#: drivers do not report it as a cancel: Bambu's `parse_status` turns `gcode_state == "FAILED"` WITH a
#: `print_error` into state `error` (and without one into `cancelled`), and Moonraker reports
#: `print_stats.state == "error"` in its own words. So the printer, not this file, decides whether a stopped
#: print was a fault — which is the whole of the user's instruction.
FAULT_STATES = ("error",)

#: THE ALERT THAT SAYS "THE PLATE LOOKS EMPTY" (see `plate_watch`; `state.PLATE_CONDITION_PREFIX` is the same string).
#: It is raised only while a print is live, so the moment it is absent the generic reading -- "the printer recovered,
#: fixed itself, nothing to do" -- is WRONG for it twice over: a print that ended or was cancelled after the plate
#: emptied did not fix itself, and a plate that looks occupied again is a claim about the plate, not about the printer
#: being fine.
PLATE_ALERT_PREFIX = "plate-empty"

#: THE ALERT THAT SAYS "THE HUB HAS STOPPED RECORDING THIS PRINT" (see `recorder.Recorder.watch_once`). It is a claim about
#: the hub, not about the printer, so it must never resolve as "print failed" or "no longer reported by the printer".
RECORDING_ALERT_PREFIX = "recording-stopped"

#: THE ALERT THAT SAYS WHY A PRINT IS PAUSED (`pause_reason`; `manager._explain_pause` and the Klipper driver raise it, id
#: `pause-reason` or `pause-reason-<epoch of the pause>`). It is a claim about one PAUSE, so when it stops being reported
#: the honest reading is "the pause ended", never "no longer reported" (which sounds like the nozzle unclogged itself) and
#: never "this stopped your print" (a print that errored afterwards did not die of the pause).
PAUSE_REASON_ALERT_PREFIX = "pause-reason"

#: Resolutions that make a claim only a RUNNING print can make ("recording is working again", "the camera sees
#: the plate again"). Once the print they belong to is over they are restated as `print_ended` (see `advance`).
#: Needed because (a Snapmaker U1) the job-start wobble resolved the standing recording alert as `recording_back`
#: seventeen times mid-print; those rows were still in his list after the print finished, saying recording was
#: working again about a recorder that had simply stopped with the print.
MID_PRINT_ENDINGS = ("recording_back", "plate_back")
_RUNNING = ("printing", "paused")

_SEP = "\x1f"   # not legal in a Bambu HMS id, a Moonraker alert id or a filename


def job_fingerprint(job: Any) -> str | None:
    """Which print is this alert OF? `None` when the printer is not printing.

    `file` plus the hub's own `started_at` for that job, which is what `/v1/printers` already
    carries, so this needs no extra read and no extra call to a printer. It is not the printer's own
    print id (`print_identity.py` has that, behind an await the merge path does not have) and does
    not pretend to be: a reprint of the SAME file can reuse one `started_at` on the Bambu driver,
    so two runs of one file can share a fingerprint.

    THAT WEAKNESS FAILS TOWARDS SHOWING HIM TOO MUCH, which is the safe direction: the worst case is
    an alert from run 1 of a file counted as live during run 2 of the same file — and it is still
    subject to the condition actually being reported, or to having never been delivered. The failure
    this exists to stop is the opposite one, an alert from job A shown against a DIFFERENT job B,
    and two different files can never share a fingerprint.
    """
    if not isinstance(job, dict):
        return None
    f = str(job.get("file") or "")
    if not f:
        return None
    return f + "@" + str(job.get("started_at") or "")


#: HOW FAR A JOB'S `started_at` MAY WANDER AND STILL BE THE SAME PRINT.
#:
#: **MEASURED on a Snapmaker U1, in `hub_state.json`.** Moonraker has no start time of its own, so the driver computes
#: `started_at = now - print_stats.total_duration`, which moves by a second or so on every read. One print of
#: `Macaroon_fidget-U1.gcode` produced fingerprints `@18:00:53Z`, `:54`, `:55`, `:56`, `:57`, `:58`, `:59`, then `:53`
#: again. Because the fingerprint is part of every alert's identity (`row_key`), each wobble made the standing "no
#: pictures saved" alert look like a DIFFERENT alert in a different print: the old row "stopped being reported" and
#: resolved (a recovery notice), a new row opened beside it (the same words, twice), and a Clear -- whose suppression
#: is scoped to the fingerprint -- no longer matched on the next read, so the alert came straight back. Three of the
#: user's complaints, one cause.
#:
#: Two minutes is far more than the wobble and far less than any real print, so a genuinely new print of
#: the same file (whose start is the moment he pressed Print) never lands inside it.
JOB_DRIFT_S = 120.0


def _split_job(fp: str | None) -> tuple[str, float] | None:
    if not fp or "@" not in fp:
        return None
    name, _, stamp = fp.rpartition("@")
    ts = epoch_of(stamp)
    return None if ts is None else (name, ts)


def canonical_job(current: str | None, known: "set[str] | list[str]") -> str | None:
    """The fingerprint to use for this read: a STORED one if it is the same print, else `current`.

    Same file and a start within `JOB_DRIFT_S` of one already on record is the same print, so the record's
    spelling wins and every row, suppression and clear sees one stable identity for the life of the print.
    An exact match is taken first; otherwise the nearest. Anything unparseable keeps its own spelling,
    which is the old exact-match behaviour (fails towards showing, never towards hiding).
    """
    if current is None or current in known:
        return current
    cur = _split_job(current)
    if cur is None:
        return current
    best: tuple[float, str] | None = None
    for k in known:
        other = _split_job(k)
        if other is None or other[0] != cur[0]:
            continue
        gap = abs(other[1] - cur[1])
        if gap <= JOB_DRIFT_S and (best is None or gap < best[0]):
            best = (gap, k)
    return best[1] if best else current


def known_jobs(al: dict[str, Any]) -> set[str]:
    """Every job fingerprint a printer's stored alerts and suppressions already carry."""
    out = {str(r["job"]) for r in al.get("items") or [] if r.get("job")}
    for e in al.get("suppressed") or []:
        if _SEP in e:
            j = e.partition(_SEP)[2]
            if j:
                out.add(j)
    return out


def one_row_per_alert(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Never show the same alert id twice. A STILL-STANDING row beats a resolved one; among resolved rows
    the most recently resolved wins. Order of the survivors is preserved.

    Defence in depth behind `canonical_job`: the same fault in two DIFFERENT prints legitimately has two
    stored rows (the second is a new event), but the list he reads is about now, and the app keys each row
    by printer and alert id, so two rows with one id were also two rows SwiftUI could not tell apart.
    """
    best: dict[str, int] = {}
    for i, r in enumerate(rows):
        k = str(r.get("id"))
        if k not in best:
            best[k] = i
            continue
        cur = rows[best[k]]
        def rank(x: dict[str, Any]) -> tuple[int, str]:
            return (0 if not x.get("resolved_at") else 1, "" if not x.get("resolved_at") else _neg(str(x["resolved_at"])))
        if rank(r) < rank(cur):
            best[k] = i
    keep = set(best.values())
    return [r for i, r in enumerate(rows) if i in keep]


def _neg(s: str) -> str:
    """Sort key that reverses an ISO string (later first) without parsing it."""
    return "".join(chr(0x10FFFF - ord(c)) for c in s)


def row_key(alert_id: str, job: str | None) -> str:
    """The identity of a persisted alert: the code AND the print it occurred in.

    THIS IS THE `0300400C` FIX, AND IT IS STRUCTURAL RATHER THAN A CHECK. Because the job is part of
    the key, a row belonging to job A can never match the live set of job B — so it cannot be
    refreshed by it, cannot be counted live during it, and retires on its own merits. There is no
    rule to forget to apply.
    """
    return f"{alert_id}{_SEP}{job or ''}"


def is_suppressed(suppressed: set[str], alert_id: str, job: str | None) -> bool:
    """Did he clear this one on the phone? Scoped to the job, so clearing a fault in job A does not
    silence the same fault in job B.

    A BARE ID IS A SUPPRESSION WRITTEN BY AN OLDER HUB and still matches any job. It hides something
    he explicitly dismissed, so honouring it is right; it is the only entry here that is not
    job-scoped, and no new one is ever written.
    """
    return row_key(alert_id, job) in suppressed or alert_id in suppressed


def suppression_still_true(entry: str, live_ids: set[str], current_job: str | None) -> bool:
    """Keep a suppression only while the printer is STILL reporting the thing he cleared.

    Unchanged in intent from before this module: a standing condition he dismissed does not come
    straight back, and if it later recurs it shows again. Now job-scoped for the same reason
    `row_key` is.
    """
    if _SEP not in entry:
        return entry in live_ids           # legacy bare id
    aid, _, job = entry.partition(_SEP)
    return aid in live_ids and job == (current_job or "")


def iso_at(now: float) -> str:
    return datetime.fromtimestamp(now, timezone.utc).isoformat().replace("+00:00", "Z")


def epoch_of(value: Any) -> float | None:
    """An ISO instant as epoch seconds, or None if it cannot be read.

    FAILS TOWARDS SHOWING: every caller treats None as "I cannot date this", and an undatable alert
    is never retired for being old.
    """
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def lifecycle_fields(row: dict[str, Any]) -> tuple[Any, ...]:
    """Everything `advance` may change, so the caller knows whether the file needs writing.

    `delivered_at` is deliberately NOT in here, even though `advance` clears it when an alert
    resolves. It was added for one revert-check round and taken out again because the check proved it
    DEAD: the clear can only ever happen on the same read that stamps `resolution` and `resolved_at`,
    both of which are in here, so the save always happens anyway and carries the cleared field with
    it. A field listed here that cannot change the outcome is a line nothing can pin, and a docstring
    calling it load-bearing would have been a false claim.

    **`last_state` IS IN HERE AND LEAVING IT OUT COST A WHOLE RULE.** It is the only record of
    whether a print DIED while an alert was true, and the status read that observes `printing ->
    error` is very often one in which nothing else about the alert changed at all. Omitting it meant
    that read set `last_state` on a dict loaded from disk, saved nothing and threw it away, so
    `print_failed` was never reached and a fault that killed a print retired like any other -- the
    one case in this file that must never retire quietly. Caught by
    `test_a_fault_that_killed_the_print_survives_the_print_ending`.
    """
    return (row.get("live"), row.get("resolution"), row.get("resolved_at"), row.get("last_state"))


def advance(row: dict[str, Any], *, present: bool, current_job: str | None,
            printer_state: str | None, now: float,
            keep_s: float = RESOLVED_NOTE_KEEP_S) -> str:
    """Move one stored alert's lifecycle on by one status read. Mutates `row`; returns `live` or `retire`.

    `present` is "the driver is reporting this code, in this job, right now" — the caller establishes
    it with `row_key`, so a code reported under a different job is NOT present for this row.

    THE FOUR ANSWERS, in the order they are tested, and which way each fails:

    1. **Still reported → live.** The condition is the printer's present state; nothing else matters.
       Any earlier resolution is withdrawn, because a fault that came back is not a fault that went.
    2. **Not reported, and THE RESOLVED FORM has never been served → live.** The hard constraint. Nothing has told him
       the fault cleared, so that news is not his to have missed; the alert becomes "this happened and has now
       cleared", not nothing. **"Served" means the resolved row, not the live one it used to be** — the stamp from the
       live form is cleared below, which is the review correction and the reason this answer is reachable at all for an
       alert that stood for hours. FAILS TOWARDS SHOWING, and will hold an alert for as long as nothing fetches it
       (phone off, app closed, hub unreachable from outside) — deliberately, because that is precisely the window in
       which a fault would otherwise vanish unseen.
    3. **The resolved form was served, but less than `keep_s` ago → live.** See
       `RESOLVED_NOTE_KEEP_S`: without this, "served" means two seconds on screen. FAILS TOWARDS
       SHOWING. "Live" here means "still in `alerts`", NOT "still a problem": the row is sent at level
       `info` with `live: false` (see `served`).
    4. **Resolved form served, keep period elapsed → retire**, unless it is a `print_failed` whose own job is still the
       printer's current one. A print dying is news the job ending does not resolve, so that one stays until he moves
       on to another print (or clears it). FAILS TOWARDS SHOWING: the cost is a dead print's alert standing too long;
       the alternative is him not learning his print died. (Since that row is served at level `info` and so no longer
       claims a Needs-you card; the printer's own `error` state still does, and the row stays in the bell.)

    `resolution` and `resolved_at` are stamped ONCE, on the first read in which the code is absent,
    because that is the moment it actually cleared and the moment `last_state` is freshest. They are
    not re-derived later from a printer that has since moved on.
    """
    # "IS THIS ROW STILL ABOUT WHAT THE PRINTER IS DOING?" Three ways yes: the row is bound to no
    # job at all (it was raised while idle, so it belongs to the printer); it is bound to the job
    # running now; or THE PRINTER HAS NO JOB AT ALL -- nothing has superseded it yet.
    #
    # THAT THIRD CLAUSE IS LOAD-BEARING AND WAS WRONG IN THE FIRST CUT. A fault kills the print, the
    # printer drops to idle, and `current_job` becomes None. Without it, the row's job "stopped being
    # current" the moment the print it killed ended -- so the `print_failed` protection expired at
    # exactly the instant it was needed, and he would not have been told his print died. He has moved
    # on only when a DIFFERENT job is actually running.
    job_still_current = current_job is None or row.get("job") in (None, current_job)
    # **`live` IS ASSERTED HERE, NOT ONLY IN THE `present` BRANCH, AND THAT IS NOT TIDINESS.** A row written by
    # the hub before this change has no `live` key at all, and `HubState.mark_alerts_surfaced` will only stamp
    # a delivery on a row that IS live -- so without this, every alert already sitting in the user's
    # `hub_state.json` could never be recorded as served, could therefore never retire, and would stand on his
    # screen for ever. That is the midnight bug made PERMANENT, for the exact six alerts that caused it. Found
    # while reviewing the migration path. Only the retire path below sets it False.
    row["live"] = True
    if present:
        row.pop("resolved_at", None)
        row.pop("resolution", None)
        if printer_state:
            row["last_state"] = str(printer_state)
        return "live"

    # ---- A RESOLVED ROW WHOSE PRINT HAS NOW ENDED -------------------------------------------------
    # Idempotent: `print_ended` is not in MID_PRINT_ENDINGS. It is a RELABEL, never a removal: the row
    # stays where it is, and `resolved_at` becomes the moment the hub observed the print was over, so the
    # lead line's age ("The print has ended 3 min ago") is about the ending and not about a mid-print blip.
    # Needs a known printer state: with none, nothing is claimed (fails towards leaving the row alone).
    if (row.get("resolution") in MID_PRINT_ENDINGS and row.get("job") and printer_state
            and print_is_over(row.get("job"), current_job, printer_state)):
        row["resolution"] = "print_ended"
        row["resolved_at"] = iso_at(now)

    # ---- the code is no longer being reported for this job -------------------------------------
    if "resolution" not in row:
        # WHAT STOPPED IT being reported, the print dying or merely the report ending? The printer's own word for the
        # state it was in while this alert was last true is the evidence; see `FAULT_STATES`. The
        # live state is consulted too, because a fault can be reported in the same read that ends
        # the print, leaving `last_state` one read behind.
        was = str(row.get("last_state") or "")
        nowst = str(printer_state or "")
        if str(row.get("id") or "").startswith(PAUSE_REASON_ALERT_PREFIX):
            row["resolution"] = "pause_over" if nowst in ("printing", "paused") else "print_ended"
        elif str(row.get("id") or "").startswith(RECORDING_ALERT_PREFIX):
            # Checked BEFORE the fault test: a print that errored while the recorder was down did not fail BECAUSE of it.
            row["resolution"] = "recording_back" if nowst in ("printing", "paused") else "print_ended"
        elif was in FAULT_STATES or (nowst in FAULT_STATES and job_still_current):
            row["resolution"] = "print_failed"
        elif str(row.get("id") or "").startswith(PLATE_ALERT_PREFIX):
            # NEVER "recovered": see PLATE_ALERT_PREFIX. Still printing and no longer reported means the camera
            # sees an object again; otherwise the print is over and the plate is whatever he left it.
            row["resolution"] = "plate_back" if nowst in ("printing", "paused") else "print_ended"
        elif row.get("job") and current_job is None and printer_state and print_is_over(row.get("job"), current_job, printer_state):
            # A job-bound alert whose print has ended: say THAT, which is the reason, rather than the
            # bare "no longer reported". A printer-level alert (`job` None) never reaches here and a
            # fault that killed the print was taken above, so neither is relabelled.
            row["resolution"] = "print_ended"
        elif job_still_current:
            # WHAT WAS OBSERVED, not what we guess happened. See `NO_LONGER_REPORTED`.
            row["resolution"] = NO_LONGER_REPORTED
        else:
            # The print it belonged to is over and it was not a fault that killed it. This is the
            # `0300400C` shape: a cancel notice from a finished job, beside a healthy new one.
            row["resolution"] = "job_ended"
        row["resolved_at"] = iso_at(now)
        # **THE RESOLVED FORM IS A DIFFERENT MESSAGE AND NEEDS ITS OWN DELIVERY. FORGETTING THIS LOST A REAL
        # ALERT, found by the independent reviewer.** The first cut kept the delivery stamped while the alert
        # was LIVE, so the clock was measured from then: a fault delivered at 03:00 that cleared at 05:00 was
        # already two hours past its ten minutes and retired on the very read that resolved it. The user
        # opens the app at 07:00 and sees nothing, having never been told the fault happened at all -- the
        # exact loss this file exists to prevent, dressed up as the fix for it.
        #
        # "It is broken" and "it broke and has now cleared" are two different things to be told. So
        # the clock is reset here and the keep period runs from the first time the RESOLVED row is served.
        row.pop("delivered_at", None)

    delivered_at = row.get("delivered_at")
    if not isinstance(delivered_at, (int, float)):
        return "live"                                   # (2) the resolved form was never served
    if now - float(delivered_at) < keep_s:
        return "live"                                   # (3) served a moment ago: give him a window
    if row.get("resolution") == "print_failed" and job_still_current:
        return "live"                                   # (4) his print is dead and he is still on it
    row["live"] = False
    return "retire"


def print_is_over(row_job: Any, current_job: str | None, printer_state: str | None) -> bool:
    """Has the print this row belongs to ended? Yes when the printer is not running anything, or is
    running a DIFFERENT print (`current_job` is already drift-canonicalised, so a different one is real).
    """
    if not row_job:
        return False
    if current_job is None:
        return str(printer_state or "") not in _RUNNING
    return row_job != current_job


def _past_tense(alert_id: str, text: str, at: Any = None) -> str:
    """The recording alert's words are present tense ("while it is printing"). On a resolved row that is a
    claim the print is live. Rewritten at SERVE time only; the stored text is untouched.

    A PAUSE NOTICE is the same: "Check the camera before resuming" is an instruction about a pause that is over. It becomes
    "It paused at 00:33 for a colour change." (`pause_reason.past_tense`), with nothing left to do in it."""
    if alert_id.startswith(PAUSE_REASON_ALERT_PREFIX):
        from . import pause_reason
        return pause_reason.past_tense(text, epoch_of(at))
    if alert_id.startswith(RECORDING_ALERT_PREFIX):
        text = text.replace("while it is printing", "while it was printing")
        text = text.replace("The recorder is running, but its camera is not sending anything usable.",
                            "The recorder was running, but its camera was not sending anything usable.")
    return text


def age_words(seconds: float | None) -> str:
    """"just now", "4 min ago", "1 hr ago", "2 days ago". A whole phrase, so it drops into a sentence.

    None (an alert we cannot date) gives "earlier", never "0 min ago": inventing a precise age for
    an undatable alert is the kind of confident wrong number that caused this file. A negative age
    (a clock that went backwards, or a hand-edited file) gives the same, for the same reason.
    """
    if seconds is None or seconds < 0:
        return "earlier"
    if seconds < 90:
        return "just now"
    if seconds < 3600:
        return f"{int(round(seconds / 60))} min ago"
    if seconds < 36 * 3600:
        return f"{int(round(seconds / 3600))} hr ago"
    return f"{int(round(seconds / 86400))} days ago"


def served(row: dict[str, Any], *, now: float, relative: bool = True) -> dict[str, Any]:
    """The dict that goes on the wire, built from a stored row. Never the stored row itself.

    `relative=False` LEAVES THE AGE OUT OF THE SENTENCE, and `alert_history` uses it. Raised by the
    independent reviewer: a recomputed "4 min ago" changes every minute, and both the
    SSE route (`server.stream_printer`) and the relay's `_ev_loop` push on any change to the printer
    dict — so thirty ageing history rows would have re-pushed the whole snapshot to his phone once a
    minute, for ever, over a sentence that was only ever decoration. A history row keeps `at` and
    `resolved_at`, which is what the brief asks of history ("its timestamp and its job") and what the
    app should render in his own timezone, which the hub does not know. The LIVE list still carries
    the age in words: that is where he misread it, the set is small, and its age text moves once a minute for
    the first hour, then hourly, then daily.

    **THE AGE IS PUT INTO THE SENTENCE, and that is the half of this fix that reaches his CURRENT
    phone build.** The alert screen already prints a relative time, and he misread "1 hr ago"
    because it was small print beside an urgent-looking red icon. A resolved alert therefore says in
    words, first, that it is over and how long ago — so something that is not live does not read as
    live even if the layout never changes.

    The reason is said too, because it is the difference between "ignore this" and "your print is
    dead", and he should not have to work that out from a code.

    `level` IS `info` ON A RESOLVED ROW, and only on a resolved row: see the comment where it is set.
    Live rows are untouched. A dead print still reads as one in the words ("This stopped your
    print"); what changes is that it no longer claims a place under "Needs you" once the fault
    has stopped being reported. A printer that is itself in the `error` state still gets its own
    Needs-you card from its state.

    The text is composed at SERVE time, never persisted: the age changes every minute, and writing
    it down would mean a disk write per printer per status read for ever.
    """
    out = {k: row[k] for k in WIRE_KEYS if k in row}
    job = row.get("job")
    if job:
        out["job"] = job
    resolved_at = row.get("resolved_at")
    if not resolved_at:
        return out
    out["resolved_at"] = resolved_at
    resolution = _LEGACY_RESOLUTIONS.get(str(row.get("resolution") or ""), row.get("resolution"))
    out["resolution"] = resolution
    # **A RESOLVED ALERT IS A NOTIFICATION, NOT A PROBLEM: `level` IS `info` AND `live` IS FALSE.**:
    # resolved alerts must not sit under "Needs you". The app's strip already ignores `info`
    # (`PrintersLogic.needsYou`), and the bell lists every alert whatever its level, so this moves the
    # row to notifications with no app change. It used to say `live: True` while the row was merely still
    # in the list, which a client reading the flag would take as "still a problem"; `live` now means the
    # CONDITION. The stored row keeps its real level, so a fault that comes back is an error again.
    # (Earlier versions of this docstring argued for leaving `level` alone so the app's category would
    # not shift; the category comes from the text, not the level.)
    out["level"] = "info"
    out["live"] = False
    at = epoch_of(resolved_at)
    # ", 4 min ago" / " just now" / "" — a clause, so the sentence reads either way.
    when = f" {age_words(None if at is None else now - at)}" if relative else ""
    base = _past_tense(str(row.get("id") or ""), str(row.get("text") or "").strip(), row.get("at"))
    lead = {
        "print_failed": f"This stopped your print{when}.",
        "job_ended": f"From an earlier print{when}. Not the one running now.",
        # He pressed Clear. Saying "fixed itself" would be a claim about the printer we have not
        # made -- the condition may well still be true; he simply dismissed it. See
        # `HubState.clear_alerts`.
        "cleared_by_hand": f"You cleared this{when}.",
        # The plate alert: the print is over, which says nothing about the plate being fine.
        "print_ended": f"The print has ended{when}. While it was running:",
        "pause_over": f"The pause ended{when}. While it was paused:",
        "recording_back": f"Recording is working again{when}. Earlier:",
        "plate_back": f"The camera sees something on the plate again{when}. Earlier:",
        # The list filled up and this was pushed off it. Saying "fixed itself" would be a claim
        # about the printer nobody made. See the cap in `HubState.merge_alerts`.
        "evicted": f"Pushed off the list{when} to make room for newer alerts.",
        # THE DEFAULT, and the only thing it asserts is what the hub saw: the printer's status stopped
        # containing this. It does NOT say the printer fixed itself (a person clearing a jam looks
        # identical), and it does NOT say there is nothing to do.
    }.get(str(resolution or ""), f"No longer reported{', ' + when.strip() if when else ''}.")
    if resolution == "print_failed" and base.startswith(NOT_STARTED_LEAD):
        # A print the printer refused at the start did not "stop": nothing printed. Its own words lead, with the age.
        out["text"] = f"{base} ({when.strip()})" if when.strip() else base
        return out
    out["text"] = f"{lead} {base}".strip()
    return out
