"""WHY A PRINT IS PAUSED, in a sentence a person can act on. Pure: no printer, no clock, no disk.

THE BUG. The SV08 Max paused at 07:01 and the app said only "Paused, waiting for you." The reason was in the printer's console
(Moonraker `/server/gcode_store`), two lines, one second apart:

    // Nozzle clog detected! Extruded only: 255
    // Pause Print!

`print_stats.message` and `display_status.message` were both empty, so the usual place for a reason had nothing in it.
`moonraker.explain_pause` already read the console but only recognised a runout notice or a `!!` error line, so a clog
(and any other macro's own words) fell through to "did not say why".

WHAT THIS DOES. `klipper_reason` reads the console lines around the pause and returns `{kind, text, at}`. The ORDER
is the printer's own specific words first (clog, runout, jam, an error line), then a filament-change command, then a
pause command, then the filament sensor, then "a macro paused it", then "did not say why". NOTHING IS INFERRED from
timing, layer or printer model: a line is used only if it carries the evidence itself and falls inside the window.

THE PAUSE IS FOUND IN THE LOG, NOT IN THE HUB'S MEMORY. A hub restart in the middle of a pause (every deploy) forgets
when it first saw the pause; the marker line in the console does not. So the window is anchored on the last pause
marker in the log, which makes the answer the same before and after a restart as long as the lines are still in the
store. A RESUME after the marker means that marker is over, and it is not blamed for a later pause.

`text` is ALWAYS non-empty. Unknown is the sentence "Paused, the printer didn't say why." and never a blank.

THREAT MODEL: accidents. A printer macro that prints a misleading line gets the sentence it asked for.
"""
from __future__ import annotations

import re
from typing import Any

#: A specific cause must be this close to the pause marker to be about it. A clog macro writes its line and the marker
#: within the same second; ninety seconds (the old window) let a runout notice from a previous resume be blamed.
CAUSE_BEFORE_S = 20.0
CAUSE_AFTER_S = 10.0
#: When there is no marker line at all but the hub watched the pause begin, the older, wider window around the moment it
#: noticed (`moonraker.PAUSE_LOOKBACK_S`).
SEEN_BEFORE_S = 90.0
SEEN_AFTER_S = 15.0
#: A pause the hub itself sent (audit.jsonl) explains a pause first seen this far either side of it.
AUDIT_BEFORE_S = 15.0
AUDIT_AFTER_S = 60.0

PAUSE_COMMANDS = {"PAUSE", "M25", "PAUSE_PRINT"}
CHANGE_COMMANDS = {"M600", "M601"}
RESUME_COMMANDS = {"RESUME", "M24", "RESUME_PRINT"}

UNKNOWN_TEXT = "Paused, the printer didn't say why."

_TEMP_REPORT = re.compile(r"^\s*(?:ok\s+)?(?:[BCT]\d*:\s*-?\d)")
_MARKER = re.compile(r"^\W*pause(?:d)?[\s_]*print\W*$", re.I)
_RESUME_MARKER = re.compile(r"^\W*(?:print\s+)?resum\w*(?:\s+print)?\W*$", re.I)   # the SV08 really prints "Print resumming!"
_CLOG = re.compile(r"nozzle\s+clog", re.I)
_EXTRUDED = re.compile(r"extruded\s+only\W*(\d+(?:\.\d+)?)", re.I)
_RUNOUT = re.compile(r"runout|run\s+out|out\s+of\s+filament|no\s+filament|filament\s+(?:is\s+)?(?:not\s+detected|missing|empty)",
                     re.I)
_JAM = re.compile(r"filament[^\n]*(?:jam|tangl|stuck|stall|not\s+moving)|(?:jam|tangl)[^\n]*filament|motion\s+sensor", re.I)

#: kinds, strongest evidence first. `specific` ones are the printer saying what is wrong.
SPECIFIC_KINDS = ("printer_message", "clog", "clog_after_skip", "runout", "jam", "error", "filament_change", "sensor",
                  "colour_change")

#: The kinds a PLANNED pause (the slicer's own M600 / M0) may be told apart from: the printer gave no cause of its own, or
#: only said "filament change". Anything the printer said specifically (a clog, a run-out, an error) is never overwritten.
PLANNABLE_KINDS = ("macro_pause", "pause_command", "unknown", "filament_change")


def _body(msg: str) -> str:
    """A console line without Klipper's leading comment/alarm markers and without its trailing spaces."""
    return msg.strip().lstrip("/! ").strip()


def _first_word(line: str) -> str:
    parts = line.strip().split(None, 1)
    return parts[0].upper() if parts else ""


def _times(e: dict[str, Any]) -> float:
    try:
        return float(e.get("time") or 0)
    except (TypeError, ValueError):
        return 0.0


def _clean(entries: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    out = [e for e in entries or [] if isinstance(e, dict) and not _TEMP_REPORT.match(str(e.get("message") or ""))]
    return sorted(out, key=_times)


def find_anchor(entries: list[dict[str, Any]] | None, seen_at: float | None = None) -> float | None:
    """The epoch of the log line that paused the print, or None.

    A marker is the printer's own `Pause Print!` reply, or a pause/filament-change command. The LAST one wins, unless a
    resume came after it (then that pause is over and the marker belongs to history). With `seen_at` (the hub watched
    the pause begin) the marker nearest that moment wins instead, so a stale marker from earlier in the log cannot be
    chosen over the real one."""
    log = _clean(entries)
    marks: list[float] = []
    resumes: list[float] = []
    for e in log:
        msg = str(e.get("message") or "")
        if e.get("type") == "response":
            if _MARKER.match(msg.strip()):
                marks.append(_times(e))
            elif _RESUME_MARKER.match(msg.strip()):
                resumes.append(_times(e))
        elif e.get("type") == "command":
            word = _first_word(msg)
            if word in PAUSE_COMMANDS or word in CHANGE_COMMANDS:
                marks.append(_times(e))
            elif word in RESUME_COMMANDS:
                resumes.append(_times(e))
    if not marks:
        return None
    if seen_at is not None:
        # A marker whose pause was RESUMED before this pause began is history, however near (Mac sweep: a Pause and
        # Resume from the app a minute before a run-out made the run-out read "Paused from PrinterPilot").
        near = [m for m in marks if seen_at - SEEN_BEFORE_S <= m <= seen_at + SEEN_AFTER_S
                and not any(m <= r <= seen_at for r in resumes)]
        if near:
            return max(near)
    last = max(marks)
    if any(r >= last for r in resumes):
        return None
    return last


def _plain(kind: str, **kw: Any) -> str:
    if kind == "clog":
        n = kw.get("extruded")
        how = f" (it only pushed through {n} of the expected filament)" if n else ""
        return f"Paused by the printer: it thinks the nozzle is clogged{how}. Check the nozzle and the camera before resuming."
    if kind == "clog_after_skip":
        return ("Paused by the printer's clog check. This is probably a false alarm caused by skipping objects; the printer "
                "counts the skipped parts' filament as extruded. If the nozzle looks fine, resume from PrinterPilot, which "
                "switches that check off for the rest of this print.")
    if kind == "runout":
        return "Paused by the printer: it says the filament ran out. Load more filament, then resume."
    if kind == "jam":
        return ("Paused by the printer: it thinks the filament has jammed or stopped moving. "
                "Check the filament path and the nozzle before resuming.")
    if kind == "error":
        return f"Paused by the printer after it reported: “{kw['said']}”. Check the camera before resuming."
    if kind == "printer_message":
        return f"Paused by the printer: “{kw['said']}”. Check the camera before resuming."
    if kind == "filament_change":
        return "Paused for a filament change. Swap the filament, then resume."
    if kind == "sensor":
        return f"Paused: the filament sensor ({kw['name']}) reads no filament. Check the spool, then resume."
    if kind == "colour_change":
        return "Paused for a colour change. Swap the filament, then resume."
    if kind == "app":
        return "Paused from PrinterPilot."
    if kind == "pause_command":
        return ("Paused by a pause command sent to the printer, from its own screen, a web page or another app. "
                "The printer doesn't record which.")
    if kind == "macro_pause":
        return "Paused by a macro on the printer, which didn't say why. Check the camera before resuming."
    return UNKNOWN_TEXT


def klipper_reason(entries: list[dict[str, Any]] | None, *, seen_at: float | None = None,
                   message: str | None = None, sensors: dict[str, dict[str, Any]] | None = None,
                   skipped: int = 0) -> dict[str, Any]:
    """Why a Klipper print is paused, from its console `entries` ([{time, type, message}], any order).

    `seen_at`: when the hub first saw the pause, if it WATCHED it begin (None after a restart or a first look).
    `message`: `print_stats.message`, the printer's own field for it, when it is not empty.
    `skipped`: how many objects have been skipped in this print (`exclude_object`). A Sovol clog pause after a skip is
    reported as a probable false alarm, see `clog_after_skip`.
    `sensors`: {name: {enabled, filament_detected}} from the filament sensors, or None/{} when there are none.
    Returns {"kind", "text", "at"} where `at` is the epoch of the pause when the log pins it, else None."""
    said = (message or "").strip()
    if said:
        return {"kind": "printer_message", "text": _plain("printer_message", said=said[:200]), "at": None}
    log = _clean(entries)
    anchor = find_anchor(log, seen_at)
    if anchor is not None:
        lo, hi = anchor - CAUSE_BEFORE_S, anchor + CAUSE_AFTER_S
    elif seen_at is not None:
        lo, hi = seen_at - SEEN_BEFORE_S, seen_at + SEEN_AFTER_S
    else:
        lo = hi = None
    window = [e for e in log if lo is not None and lo <= _times(e) <= hi]

    found: dict[str, dict[str, Any]] = {}
    for e in reversed(window):        # newest first, so the first hit of a kind is the latest
        if e.get("type") != "response":
            continue
        msg = str(e.get("message") or "")
        if _CLOG.search(msg):
            m = _EXTRUDED.search(msg)
            found.setdefault("clog", {"extruded": m.group(1) if m else None})
        elif _RUNOUT.search(msg):
            found.setdefault("runout", {})
        elif _JAM.search(msg):
            found.setdefault("jam", {})
        elif msg.lstrip().startswith("!!"):
            found.setdefault("error", {"said": _body(msg)[:160]})
    if "clog" in found and skipped > 0:
        # VERIFIED AGAINST SOURCE (read-only). Sovol's `CHECK_NOZZLE_CLOG` (buffer_stepper.cfg) pauses when
        # `print_stats.filament_used` rises by more than 50 between its start mark and now, twice, five seconds apart, and
        # that is the ONLY thing it compares. Klipper's `print_stats._update_filament_usage` adds the change in the G-CODE
        # position's E (`gcode_move.position.e`), and `exclude_object` sits BELOW gcode_move in the move chain
        # (`_ignore_move` swallows the move after gcode_move has already counted its E). So the filament of a skipped part
        # is counted as extruded without ever leaving the nozzle. That is the mechanism; whether it is what fired on a
        # given pause is a probability ("probably"), not a measurement, so the words say so.
        return {"kind": "clog_after_skip", "text": _plain("clog_after_skip"), "at": anchor}
    for kind in ("clog", "runout", "jam", "error"):
        if kind in found:
            return {"kind": kind, "text": _plain(kind, **found[kind]), "at": anchor}

    words = [_first_word(str(e.get("message") or "")) for e in window if e.get("type") == "command"]
    if any(w in CHANGE_COMMANDS for w in words):
        return {"kind": "filament_change", "text": _plain("filament_change"), "at": anchor}
    # A sensor that reads NO FILAMENT on a paused printer is a run-out, with or without a console line and whatever
    # was typed: it needs filament before it can resume, so it outranks a bare pause command.
    for name, st in (sensors or {}).items():
        if isinstance(st, dict) and st.get("enabled") and st.get("filament_detected") is False:
            return {"kind": "sensor", "text": _plain("sensor", name=name.split(" ", 1)[-1]), "at": anchor}
    if any(w in PAUSE_COMMANDS for w in words):
        return {"kind": "pause_command", "text": _plain("pause_command"), "at": anchor}
    if anchor is not None:
        return {"kind": "macro_pause", "text": _plain("macro_pause"), "at": anchor}
    return {"kind": "unknown", "text": UNKNOWN_TEXT, "at": None}


def audit_pause_near(rows: list[dict[str, Any]] | None, at: float | None) -> bool:
    """Did THIS hub send a pause for this printer around `at` (epoch)? `rows` are that printer's audit entries
    ({action, decision, ts}); only a pause the printer actually accepted (`decision == "sent"`) counts."""
    if at is None:
        return False
    from datetime import datetime
    for r in rows or []:
        if r.get("action") != "pause" or r.get("decision") != "sent":
            continue
        try:
            t = datetime.fromisoformat(str(r.get("ts")).replace("Z", "+00:00")).timestamp()
        except ValueError:
            continue
        if -AUDIT_BEFORE_S <= t - at <= AUDIT_AFTER_S:
            return True
    return False


def with_audit(reason: dict[str, Any], rows: list[dict[str, Any]] | None, when: float) -> dict[str, Any]:
    """Credit the pause to PrinterPilot when this hub sent one around `when` AND nothing more specific is known.

    The printer's own words (a clog, a runout) are never overwritten: a person pressing Pause in the app within
    seconds of a clog notice is a coincidence worth less than the clog. A bare pause command, a macro pause with no
    words, and "unknown" are the three that an audited pause explains."""
    if reason.get("kind") in ("pause_command", "macro_pause", "unknown") and audit_pause_near(rows, when):
        return {**reason, "kind": "app", "text": _plain("app")}
    return reason


def from_printer_codes(alerts: list[dict[str, Any]] | None) -> dict[str, Any] | None:
    """Bambu: a pause with a standing HMS / `print_error` alert is that alert's sentence. None without one.

    Returns {kind: "printer_code", text, at: None, on_card: bool}. `on_card` is True when a non-`info` code alert is
    already there for the app to show under Needs you (its text is Bambu's own table wording), so the caller must NOT
    add a second alert for it; the reason then only gives the push and the timeline the same words. An `info`-level
    code is not shown there, so the caller does add one."""
    serious = info = None
    for a in alerts or []:
        if not isinstance(a, dict) or not str(a.get("text") or "").strip():
            continue
        if not str(a.get("id") or "").startswith(("hms-", "print-error-")):
            continue
        if a.get("level") == "info":
            info = a
        else:
            serious = a
    best = serious or info
    if best is None:
        return None
    return {"kind": "printer_code", "text": f"Paused by the printer: {str(best['text']).strip()}", "at": None,
            "on_card": serious is not None}


def as_colour_change(reason: dict[str, Any]) -> dict[str, Any]:
    """`reason` restated as the slicer's planned colour change (`pause_forecast` knew a pause was due about now). Only a
    reason the printer gave no cause of its own for is changed; anything specific comes back untouched."""
    if reason.get("kind") not in PLANNABLE_KINDS:
        return reason
    return {**reason, "kind": "colour_change", "text": _plain("colour_change")}


#: pause_reason.kind -> job.paused.kind (the app's small vocabulary).
_PAUSED_KIND = {"colour_change": "colour_change", "filament_change": "colour_change", "runout": "runout", "sensor": "runout",
                "app": "user", "pause_command": "user", "printer_message": "error", "clog": "error",
                "clog_after_skip": "error", "jam": "error", "error": "error", "printer_code": "error"}


def paused_kind(reason: dict[str, Any] | None, stage: Any = None, stage_pause_kind: Any = None) -> str:
    """colour_change | runout | user | error | door | unknown, for `job.paused.kind`. The printer's own stage text
    (`job.stage`, which the Bambu driver adds; read defensively, absent before it does) names a cause the hub's console
    reading cannot: a door, a run-out, a filament change."""
    if (reason or {}).get("kind") == "colour_change":
        return "colour_change"          # the hub's own forecast match; the driver cannot know a pause was planned
    if stage_pause_kind in ("runout", "door", "user", "error"):
        return stage_pause_kind         # the Bambu driver's `job.stage_pause_kind` (workstream A), read from the printer's own stage
    low = str(stage or "").lower()
    if "door" in low or "cover" in low:
        return "door"
    if "ran out" in low or "run out" in low or "runout" in low or "out of filament" in low:
        return "runout"
    if "colour change" in low or "color change" in low or "changing filament" in low or "filament change" in low:
        return "colour_change"
    return _PAUSED_KIND.get(str((reason or {}).get("kind") or ""), "unknown")


# ---- a pause that is over is told in the PAST tense ------------------------------------------------------------------
#: Instructions a pause sentence ends with. Once the print is over (or the pause was resumed) there is nothing to check or
#: swap, so they go.
_TAILS = re.compile(r"\s*(?:Check the (?:nozzle and the camera|filament path and the nozzle|camera|spool)[^.]*\.|"
                    r"Load more filament, then resume\.|Swap the filament, then resume\.|Check the spool, then resume\.|"
                    r"If the nozzle looks fine, resume from PrinterPilot[^.]*\.)", re.I)
_PAST = (
    (r"^Paused for a colour change\.?", "It paused at {when} for a colour change."),
    (r"^Paused for a filament change\.?", "It paused at {when} for a filament change."),
    (r"^Paused by the printer: it thinks the nozzle is clogged", "It paused at {when}: the printer thought the nozzle was clogged"),
    (r"^Paused by the printer: it says the filament ran out\.?", "It paused at {when}: the printer said the filament ran out."),
    (r"^Paused by the printer: it thinks the filament has jammed or stopped moving\.?",
     "It paused at {when}: the printer thought the filament had jammed or stopped moving."),
    (r"^Paused by the printer's clog check\.", "It paused at {when} on the printer's clog check."),
    (r"^Paused by the printer after it reported", "It paused at {when} after the printer reported"),
    (r"^Paused by the printer: ", "It paused at {when}: "),
    (r"^Paused: the filament sensor \(([^)]*)\) reads no filament\.?", r"It paused at {when}: the filament sensor (\1) read no filament."),
    (r"^Paused from PrinterPilot\.?", "It was paused from PrinterPilot at {when}."),
    (r"^Paused by a pause command sent to the printer, from its own screen, a web page or another app\.",
     "It paused at {when} on a pause command sent to the printer, from its own screen, a web page or another app."),
    (r"^Paused by a macro on the printer, which didn't say why\.", "It paused at {when} on a macro on the printer, which didn't say why."),
    (r"^Paused, the printer didn't say why\.?", "It paused at {when}; the printer didn't say why."),
)


def past_tense(text: str, at: float | None = None) -> str:
    """A pause sentence for a pause that is OVER ("It paused at 00:33 for a colour change."), with no instruction left in it.

    The present-tense words ("Check the camera before resuming") were still on the notice three days after the print
    ended. `at` is the epoch the log pinned the pause to; without it the time is left out ("It paused for ..."). Text this
    does not recognise is returned unchanged except for its trailing instructions."""
    when = ""
    if isinstance(at, (int, float)) and at > 0:
        from datetime import datetime
        when = datetime.fromtimestamp(at).strftime("%H:%M")
    out = text
    for pat, new in _PAST:
        if re.search(pat, out):
            new = new.replace("at {when}", f"at {when}") if when else new.replace(" at {when}", "")
            out = re.sub(pat, new, out, count=1)
            break
    out = _TAILS.sub("", out).strip()
    out = out.replace("{when}", "")
    return out
