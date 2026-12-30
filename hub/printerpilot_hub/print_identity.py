"""Which print is this? The PRINTER's answer, not ours.

The hub used to open a fresh record whenever it noticed a print, so a hub restart mid-print split one print in two (U1: a
6.47 h print held as 4.68 h + 1.78 h, the second marked `success`). The printer already has a stable identity for the
print that survives any restart of ours:

  Moonraker (Snapmaker U1, Sovol SV08 Max)  `GET /server/history/list`: the one `in_progress` row is the job
                                            running now, `job_id` is its id and `start_time` its real start.
  Bambu (A1, P1, X1, H2)                    MQTT `task_id` / `subtask_id`. Both are the string "0" for a print
                                            started over the LAN (measured on a Bambu A1), so there is usually NO
                                            stable id, and this module says so rather than inventing one.

An identity is a dict, or None when the printer cannot say:

  {"key": "moonraker:00019A", "source": "moonraker", "started_epoch": 1750930561.90, "prev_end_epoch": ...}

`key` is namespaced by source, so a Moonraker id can never collide with a Bambu one. A missing identity is
None and is NEVER replaced by a made-up key: the callers fall back to the honest rule in `fallback_continues`.

Everything here is a pure function. Nothing talks to a printer.
"""
from __future__ import annotations

from typing import Any

# A hub polls the printer; the first time it notices a print is a moment AFTER the printer started it. Measured on the
# user's machine the gap is one second (hub 08:15:58, printer 08:15:57). 30 s allows for clock skew and a slow poll, and no
# more: a fragment that began earlier than this before the printer's start cannot be this print.
START_SKEW_S = 30
# "The hub watched this print begin" when it first saw it no more than this long after the printer started it.
START_SEEN_S = 90
# Two recording segments of one print are never further apart than a restart. A reprint of the same file after a
# real stop is nearly always later than this AND is separated by the state rule. (Same number the recorder uses.)
PRINT_GAP_S = 15 * 60
REPORTED_ENDS = ("complete", "cancelled", "error")
# How long a fragment's start may differ from the recorder job that carries its file, in seconds. Both are
# written in the same tick from the same clock reading, at whole-second resolution.
SAME_TICK_S = 2
# How far the printer's own print clock may fall between two reads and still be noise rather than a new print.
#
# WHY THERE IS A CLOCK TO TRUST. Klipper's `print_stats.print_duration` is `total_duration` minus the time paused, and
# `total_duration` is a reactor-MONOTONIC difference from the print's start, so inside one print it cannot run backwards.
# Loading a file calls `print_stats.reset()`, which clears the start time, so a NEW print begins again at zero. It is the
# PRINTER's counter, not anything the hub remembers, which is why it survives a hub restart. Measured on a Snapmaker U1
# mid-print (46% through `10x_Owl_Beacon_U1_5h48m.gcode`): 45 reads over 99 s, all 44 deltas between +2.04 and +2.28 s,
# NOT ONE negative. The reset was measured too, from the job history: every row carries its own `print_duration`, and two
# separate runs of that same file read 23148.2 and 23148.3, which a cumulative counter could not do. The SV08 Max at
# standby reads exactly 0.0.
#
# A PAUSE DOES NOT LOOK LIKE A BOUNDARY. Klipper grows the paused total at the same rate as the wall clock while
# a print is paused, so `print_duration` holds FLAT and then carries on from where it stopped. Flat is not a fall,
# so no threshold here can turn a resume into a boundary.
#
# WHY 5 s. The driver rounds to one decimal place, so the only noise that really exists is +/-0.05 s; 5 s is a
# hundred times that and still nowhere near a reset. The hub polls every second, so it meets a new print at a
# print clock of a few seconds while the print it replaced had accumulated its whole run. For a reset to hide
# under this threshold BOTH prints would have to have lasted under about five seconds.
PRINT_CLOCK_JITTER_S = 5.0

# A NEW PRINT'S CLOCK STARTS NEAR ZERO, SO IT CANNOT READ HIGHER THAN THE TIME SINCE THE LAST LOOK. Falling is not
# enough: the SV08 print clock was read out of order by a few seconds (74672.7 then 74663.6, mid-print at layer 26),
# a 9 s fall past the 5 s jitter, and the recorder closed a running print as "unknown" and reopened it. A real
# restart lands at (at most) the wall time since the previous read, plus this slack for a slow first read.
NEW_PRINT_CLOCK_SLACK_S = 30.0


def _base(name: Any) -> str:
    return str(name or "").replace("\\", "/").rsplit("/", 1)[-1]


def moonraker_identity(rows: list[dict[str, Any]], filename: str) -> dict[str, Any] | None:
    """Identity of the print running NOW from a raw `/server/history/list` reply, or None.

    There must be exactly one `in_progress` row for this file. Zero means the printer has not written the row yet
    (or is not running this file); two means we cannot tell which, and a guess here is a wrong merge in someone's
    history. Both are None, and the caller retries or falls back."""
    live = [j for j in rows if j.get("status") == "in_progress" and j.get("job_id") not in (None, "")]
    mine = [j for j in live if _base(j.get("filename")) == _base(filename)]
    if len(mine) != 1:
        return None
    j = mine[0]
    try:
        start = float(j["start_time"])
    except (KeyError, TypeError, ValueError):
        return None
    ends = []
    for o in rows:
        if o is j or o.get("status") == "in_progress":
            continue
        try:
            e = float(o["end_time"])
        except (KeyError, TypeError, ValueError):
            continue
        if e <= start + START_SKEW_S:
            ends.append(e)
    return {"key": f"moonraker:{j['job_id']}", "source": "moonraker", "started_epoch": start,
            "prev_end_epoch": max(ends) if ends else None}


def bambu_identity(state: dict[str, Any]) -> dict[str, Any] | None:
    """Identity from a Bambu MQTT status, or None. `task_id` / `subtask_id` of "0" (or empty) mean the print was
    not sent through Bambu's cloud, and the printer has no id for it. Not "0" is the printer's own task number.

    MEASURED, on a Bambu A1 mid-print over the LAN (unscrubbed, `print_type` = `local`): both ids are the single
    character "0", so a LAN print really does arrive here with nothing to key on. The whole status is 65 fields and there
    is NO print start time and NO job id among them -- no `gcode_start_time`, no `job_id`, and `mc_print_line_number`
    stays "0" even at 64% through a print. The only time-like field in all 65 is `mc_remaining_time`, a countdown
    ESTIMATE. So on this firmware there is nothing better available, and a composite key out of filename plus layer plus
    timing is NOT an identity and must not be invented here.

    UNVERIFIED ASSUMPTION, and it decides who is affected: a print started through Bambu's CLOUD is believed to
    populate these ids with real values, which would put cloud jobs on the strong path and confine the gap below
    to LAN and SD-card prints. NOT MEASURED -- it needs a cloud-started print, and starting one is a printer
    command. Anyone who has a cloud job running can settle it by reading `task_id` from a live status.

    THE GAP, stated plainly so it is not rediscovered: with no id, `fallback_continues` decides, and the clock
    test that shuts its one wrong-merge hole needs a cumulative print clock that this printer does not report.
    The layer serves as a weaker boundary (`print_boundary`). Shutting it properly needs a stored layer rate,
    which is a schema change and a separate decision."""
    def real(v: Any) -> str | None:
        s = str(v if v is not None else "").strip()
        return s if s and s.strip("0") else None
    task, sub = real(state.get("task_id")), real(state.get("subtask_id"))
    if task is None and sub is None:
        return None
    return {"key": f"bambu:{task or '-'}:{sub or '-'}", "source": "bambu", "started_epoch": None,
            "prev_end_epoch": None}


def print_boundary(*, print_s_before: float | None, print_s_now: float | None,
                   layer_before: int | None = None, layer_now: int | None = None,
                   since_s: float | None = None) -> bool:
    """Did the PRINTER start a DIFFERENT print between these two observations? A hard signal, printer-sourced.

    Without this the hub has no positive evidence that a new print began: it infers a boundary from having seen an
    inactive tick in between, so a boundary that falls inside a missed poll (a blip, a restart landing in the gap)
    is simply invisible and the old print's identity gets reused for the new one.

    The print clock falling is the answer worth trusting (see PRINT_CLOCK_JITTER_S for why it cannot fall inside
    one print, and why a pause reads as flat rather than as a fall).

    WHEN THE PRINTER KEEPS NO CLOCK the layer is used instead, and it is WEAKER. Every Bambu is in this case:
    `drivers/bambu.py` builds its job dict with no cumulative printing-time field because the printer reports
    none -- the captured A1 status carries 65 fields and the only time-like one is `mc_remaining_time`, an
    ESTIMATE that counts down and is re-estimated mid-print. The layer is a PROGRESS signal, so it cannot tell a
    fresh print from a print cancelled at the same point; it is still strictly better than the nothing that was
    there before, and it never fires on a pause, where the layer holds.

    A false NO is the old behaviour and costs nothing new. A false YES splits one print into two records, so both
    tests demand a real move BACKWARDS, never merely "not forwards". Callers compare two reads from ONE run of the
    hub, never across a restart, so a gap in the hub's sight cannot manufacture a boundary."""
    if print_s_before is not None and print_s_now is not None:
        if print_s_now >= print_s_before - PRINT_CLOCK_JITTER_S:
            return False
        # `since_s`: wall seconds since `print_s_before` was read. A fall to a value a fresh print could not have
        # reached in that time is two reads of ONE print arriving out of order, not a new print.
        return since_s is None or print_s_now <= since_s + NEW_PRINT_CLOCK_SLACK_S
    # A layer of 0 is `int(None or 0)` in both drivers: "the printer did not say" and "the first layer" are the
    # same reading. It is never evidence of anything, so it is never read as having gone backwards.
    if layer_before and layer_now:
        return layer_now < layer_before
    return False


def fallback_continues(prev: dict[str, Any], *, file: str, layer: int | None, now_epoch: float,
                       print_s: float | None = None) -> bool:
    """With NO identity from the printer: is this print the continuation of the earlier record `prev`?

    The honest rule, stricter than the recorder's read-time stitching because it rewrites what a person reads:
    the same file, the earlier record did not end on a state the printer REPORTED (complete / cancelled / error:
    a real end), it was seen alive within PRINT_GAP_S, the print has not gone BACKWARDS (a reprint starts at
    layer 1, a continuation is at or beyond the layer last seen), and -- on a printer that keeps a print clock --
    that clock is longer than the hub's absence, which no print started during the absence could manage.
    Anything we cannot show, we do not merge: a
    leftover fragment is better than a wrong merge. `prev` carries printer_file, end_state, last_seen_epoch,
    last_layer, last_print_s; and `printer_job_id`, which must be empty (a record WITH an identity is never
    matched by guess)."""
    if prev.get("printer_job_id"):
        return False
    if not file or _base(prev.get("printer_file")) != _base(file):
        return False
    if prev.get("end_state") in REPORTED_ENDS:
        return False
    seen = prev.get("last_seen_epoch")
    if seen is None or not (0 <= now_epoch - seen <= PRINT_GAP_S):
        return False
    last = prev.get("last_layer")
    if layer is None or last is None or layer < last:
        return False
    # THE PRINTER'S OWN PRINT CLOCK, where it keeps one, and it is what shuts the one hole the layer test leaves:
    # the only route by which two WHOLE prints could still land in one record. A print cancelled while the hub was
    # down reports no end, and if it was cancelled EARLY it leaves a `last_layer` so low that a fresh print of the
    # same file clears it within minutes.
    #
    # ASKING FOR A BIGGER CLOCK THAN THE EARLIER PIECE'S DOES NOT SHUT IT. A low layer and a low clock arrive
    # together -- that is what "early" means -- so a restart that has been running a while has a bigger clock than
    # the stub it replaced and would be folded anyway. Measured against the four shapes of this scenario, that
    # test folds wrongly in two of them.
    #
    # WHAT DOES SHUT IT: a restart began INSIDE the window the hub was away for, so every second on its clock was
    # printed inside that window and the clock cannot be longer than the window. A continuation's clock also holds
    # everything it printed BEFORE the hub went away. So a clock longer than the absence is proof of printing that
    # no fresh print could have done; anything shorter proves nothing, and what is not proven is not merged.
    #
    # WHAT IT COSTS, stated accurately: the fold is refused whenever the clock is SHORTER than the absence, and
    # that is the only case. A print paused throughout the absence does NOT generally split -- its clock is
    # cumulative, so twenty minutes of printing followed by a twelve-minute paused absence still folds. It splits
    # when the print is YOUNGER than the absence: a print a couple of minutes old when the hub went away for ten.
    # That is the cheaper mistake on purpose -- an incomplete record, never a false one.
    #
    # The absence is measured from `last_seen_epoch`, which the recorder writes every PRESENCE_EVERY_S (30 s) and
    # not on every tick, so it can OVERSTATE the real absence by up to that much. That makes this test stricter,
    # never looser, so the lag can only ever cost a split -- and `last_print_s` lags the same way, which only
    # loosens the fall test above. The two cannot combine into a wrong merge.
    #
    # NO CLOCK, NO GUARANTEE, AND IT IS NOT PRETENDED OTHERWISE: on a Bambu `print_s` is always None (that printer
    # reports no cumulative printing time at all, see `print_boundary`), so this falls through to the layer test
    # alone and the hole stays open there. Shutting it for Bambu needs a discriminator Bambu actually reports.
    if print_s is None:
        return True
    before = prev.get("last_print_s")
    if before is not None and print_s < before - PRINT_CLOCK_JITTER_S:
        return False          # the clock fell across the gap: inside one print it cannot, so this is another print
    return print_s > (now_epoch - seen) + PRINT_CLOCK_JITTER_S
