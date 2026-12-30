"""WHEN to tell the phone, and WHAT to say. `push.py` is the sender; this is the producer.

WHY THIS FILE EXISTS. The transitions were already detected — `Recorder._ledger_step` has always
known when a print starts, pauses, resumes and ends, because the print Ledger needs it — and
nothing was listening. Registration worked, storage worked, and `devices()` had no production
caller at all. This is the wire between the two halves.

IT DOES NOT SEND. Every send goes through `push.PushSender`, which owns signing, the HTTP/2
transport, the topics, and dropping a token Apple says is dead. There is deliberately ONE sender.

THE THREE THINGS THAT FAIL SILENTLY, and what is done about each:

1. **The activity token is not the device token.** A Live Activity's push token is minted by
   ActivityKit when the activity starts, is good only for that one activity, and only works against
   the `.push-type.liveactivity` topic. Sending an activity update to a device token gives a tile
   that never updates and no error anywhere. The app posts its activity token to
   `POST /v1/live-activity-token`; `HubState.register_activity` files it against the PRINTER, and
   `activity_tokens()` is what this module sends to.
2. **`stale_after_s` is how the tile looks stale instead of looking confident.** It is passed
   deliberately, from `STALE_AFTER_S`, which is the same fifteen minutes the app uses for
   `PrintBoard.staleAfter` and `PrintActivityController.staleAfter`. A tile that is dimmed is
   honest; a tile showing a confident percentage from an hour ago is the bug.
3. **Dates in `content-state` are NUMBERS, counted in seconds since 1 JANUARY 2001.** ActivityKit
   decodes the pushed state into the Swift `ContentState` with a plain `JSONDecoder`, whose default
   date strategy (`.deferredToDate`) reads a number as seconds since Apple's reference date, NOT
   since 1970. An ISO string makes the whole update fail to decode ON THE PHONE, silently, with
   nothing said on the hub -- the card simply keeps its old contents.

   THIS SAID "SECONDS SINCE 1970" UNTIL, AND EVERY PUSHED FINISH TIME WAS 31 YEARS OUT. the user's lock
   screen read "done Sun 09:17" for a U1 print the app, correctly, said ends Wed 09:16: the hub sent
   1970-based seconds, the phone read them as 2001-based, and became a date 31 years ahead, at the
   same clock time, which is why it looked like a plausible estimate rather than a fault. `updatedAt` moved
   the same 31 years, so "done" was compared against a "now" in 2057 too and the clock time stayed right;
   only the weekday gave it away. `_apple_seconds` is the only place that converts, and a test pins it
   against the Swift decoder.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from typing import Any

from . import alert_state, ams_dry, overview, pause_forecast
from .push import PushError, PushSender, short_id
from .state import PAUSE_CONDITION_PREFIX, PLATE_CONDITION_PREFIX, RECORDING_CONDITION_PREFIX, STRAIN_CONDITION_PREFIX, HubState

log = logging.getLogger("printerpilot.notices")


def copy_of(value: Any) -> Any:
    import copy
    return copy.deepcopy(value)

# How long an update is good for before iOS should dim the tile. The SAME fifteen minutes as
# `PrintBoard.staleAfter` and `PrintActivityController.staleAfter` in the app, because the app sets
# it when it updates an activity itself and the hub sets it when a push does — two different
# numbers would mean a tile looked stale at different ages depending on which route updated it.
STALE_AFTER_S = 15 * 60

# How long a finished / failed card stays on the lock screen. Matches
# `PrintActivityController.terminalLinger`, for the same reason.
LINGER_AFTER_S = 30 * 60

# THE HUB RETIRES A LOCK-SCREEN CARD ITSELF, JUST BEFORE iOS KILLS IT.
#
# iOS ends every Live Activity eight hours after it started. An ended card is NOT removed: it stays on the lock screen for
# up to four more hours showing its last figures, and its push token dies, so Apple answers 410 to every later push and
# the hub drops the token. Nothing can then end or correct that card. The user's card was started at 07:22, iOS ended it
# at about 15:22 with the H3C dragon at 98% ("done 15:45"), the 15:27 update got 410, the print finished at 15:46 and a
# new print started at 15:50 -- and at 16:51 the lock screen still showed the finished dragon at 98% with Pause and Stop
# buttons. The hub log has the same 410 roughly every eight hours for weeks.
#
# So 15 minutes before the limit, while the token still works, the hub ends the card and dismisses it at once.
# The lock screen then shows nothing rather than a frozen print; if a print is still running the hub then
# starts a fresh card itself (push-to-start, below), so a long print keeps a card with the app closed.
CARD_RETIRE_AFTER_S = 8 * 3600 - 15 * 60

# THE HUB STARTS THE CARD ITSELF (push-to-start). Before this a new print only got a lock-screen card when the user opened
# the app. The app posts ActivityKit's push-to-start token (`POST /v1/live-activity-start-token`); when a print starts and no
# card is registered, or when `_retire_expiring_cards` retires a card while a print is still running, the hub sends one
# `start` push to it. The new card's own update token then arrives through `/v1/live-activity-token` exactly as for a card
# the app started.
#
# ONE CARD. A start is sent only when no fleet card token is registered, and not again until the phone has posted
# the new card's token (or the app has started and registered a card of its own) or this window has passed. The window
# is as long as the card can live: iOS is meant to wake the app to post the new card's token, but if it does not, the
# card is still on the lock screen and a second start would be a second card. The worst case is a hub-started card
# that the hub cannot update until the app is opened, which is still better than no card. Saved in HubState, so a hub
# restart inside the window cannot double it either.
CARD_START_PENDING_S = CARD_RETIRE_AFTER_S

# THE CHANNEL CARD: the fix for the window above being a blind spot. The hub started a card at 06:43 and at 18:18
# and the phone reported neither, so for hours at a time the hub had nothing it could update, and could not try
# again without risking a second card. A card started on a broadcast channel (see `push.py` `CHANNEL_MANAGE_HOSTS`)
# is updatable the moment Apple accepts the start, whatever the app does.
#
# ONE CARD, BY CONSTRUCTION: every card gets a NEW channel, and the hub ENDS the old channel's card before starting
# the next one. So a restart can never leave two cards, even if the first start did land and simply never said so.
# That is what makes the recovery below safe.
#
# RECOVERY: a card the hub started that has not been confirmed by the app within `CHANNEL_CARD_CONFIRM_S` is ended
# and started again, once per card. Only for phones whose app says it confirms (`reports_channel_cards`); an older
# app never confirms, and restarting it would flicker the card every cycle for nothing (its card still updates on
# the channel).
CHANNEL_CARD_CONFIRM_S = 15 * 60
# After Apple refuses to create a channel (Broadcast not switched on for the app), ask again no sooner than this.
# Until then the hub uses per-card tokens, exactly as before.
CHANNEL_RETRY_AFTER_FAIL_S = 6 * 3600
# A finished-with channel is deleted at Apple after this. Longer than the 8 h Apple keeps a stored message, so an
# offline phone still gets the END that took its old card off the lock screen.
CHANNEL_DELETE_AFTER_S = 9 * 3600
# A channel start that reached no phone is tried again on a later walk, no sooner than this.
CHANNEL_START_RETRY_S = 5 * 60

# ONE UPDATE AN HOUR GOES AT PRIORITY 10. A priority-5 update is delivered when iOS sees fit: Apple says they
# "might get grouped and delivered in bursts" and may be throttled "and, in some cases, not delivered". The hub's
# ledger shows Apple accepted an update every five minutes from 16:06 to 18:15 while the lock screen still said
# "Last heard 17:29" at 22:31. One urgent update an hour bounds how far behind the card can fall while staying far
# inside the push budget for an app without `NSSupportsLiveActivitiesFrequentUpdates`.
URGENT_TILE_EVERY_S = 60 * 60
# The Swift type the app's card is declared as, and its static half for the fleet shape. A CONTRACT with
# `PrintActivityAttributes` in `PrinterPilot/Shared/PrintActivityAttributes.swift` (a hub test reads that file): a
# wrong name or key and iOS drops the start silently.
ATTRIBUTES_TYPE = "PrintActivityAttributes"
FLEET_ATTRIBUTES = {"shape": "fleet", "printerId": ""}
# How often the retirement check walks the registry. It is a file read; once a minute is plenty against a
# 15-minute margin.
CARD_RETIRE_CHECK_EVERY_S = 60.0

# The events a print transition produces. These are the hub's own names, the ones the notification
# switches are keyed on (`state.EVENT_TO_PREF`), so `push_allowed` can refuse them.
EVENT_FOR_STATE = {"complete": "print_complete", "error": "print_error", "cancelled": "print_cancelled"}
TERMINAL_EVENTS = ("print_complete", "print_error", "print_cancelled")

# `PrintActivityOutcome.lostTrack` in the app: the printer stopped answering about a print it was doing. Not in
# `TERMINAL_EVENTS`: a lost row sits on a tile that keeps running, and the print may well be fine.
EVENT_LOST = "print_lost"

# `PrintEtaQuality` and `PrintActivityOutcome` in `PrinterPilot/Shared/PrintSnapshot.swift`. These
# strings are a CONTRACT with the app: an unknown case fails the decode as hard as an unknown key.
ETA_ESTIMATING = "estimating"
OUTCOME_FOR_EVENT = {"print_complete": "finished", "print_error": "failed",
                     "print_cancelled": "cancelled", EVENT_LOST: "lostTrack"}
# `EtaInfo.confidence` in the app calls anything at or above this "high". Mirrored rather than
# re-invented, so the lock screen and the app cannot disagree about whether to mark a number a guess.
HIGH_CONFIDENCE = 0.75
# `EtaInfo.nearlyDone` in the app. Progress at or above which a finish time that has already passed
# means "finishing" rather than "we have lost the thread". Mirrored, not re-invented.
NEARLY_DONE = 0.97

# HOW OFTEN THE LOCK-SCREEN CARD IS REFRESHED WHILE A PRINT STANDS PAUSED, and why this exists.
#
# The user's decision, relayed: a pause gets ONE buzz when it looks abandoned, and a card that STAYS. The card
# half is this constant. A pause is a condition, not an event: the U1 stood paused for 4.59 hours and a single
# notification at minute one is a design that assumes he was looking at his phone that minute.
#
# The card already shows a paused print in amber (`PrintSnapshot.needsAttention`), and it already
# survives -- but `STALE_AFTER_S` is fifteen minutes and the hub only pushes on TRANSITIONS, so
# after fifteen minutes iOS dims it and it reads "last heard 15 minutes ago" for the remaining four
# hours. Ten minutes keeps it inside the stale window with room for a missed push.
#
# IT COSTS NO BUZZES. `_send_tile` passes `alert=` only when a push ENDS the activity, so a content
# refresh is silent by construction.
PAUSED_TILE_REFRESH_S = 10 * 60

# HOW OFTEN THE CARD'S PERCENTAGE AND LAYER ARE REFRESHED WHILE A PRINT IS RUNNING.
#
# Previously, nothing did it. The hub pushed on transitions (which were being dropped, see `Recorder._fire`)
# and on the paused refresh above, so with the app closed a running print's card showed whatever it showed at
# the last transition and dimmed after `STALE_AFTER_S`.
#
# PUSH ON A CHANGE, NEVER ON A CLOCK: a whole percent or a layer moved since the last card this printer was on.
# An idle printer, and a printer that is printing but has not moved, cost nothing.
#
# THE CEILING IS ONE PUSH PER FIVE MINUTES ACROSS THE WHOLE FLEET TILE, i.e. at most 12 an hour however many
# printers are running (each push carries every printer's figures, so they do not need a push each). Every one
# is a `priority 5` update (`PushSender.send_live_activity`: only an ending or alerting push is `10`). Apple
# does not publish a number for priority-5 Live Activity updates; 12/hour is the same order as the ten-minute
# paused refresh above (6/hour) that ran all day without a throttle, and well under the several-a-minute that
# apps are known to be cut off at. If Apple ever starts refusing these, the gap is this one constant.
# Transitions are NOT subject to it: a state change is always pushed.
PROGRESS_REFRESH_MIN_GAP_S = 5 * 60

# HOW LONG A PRINTER MAY BE OUT OF SIGHT BEFORE ITS ROW SAYS SO. the card must change when the printer's STATE changes,
# and "the printer went offline" is one. It is shorter than `state.CONNECTION_GRACE_S` (three minutes, which gates the
# NOTIFICATION) on purpose: a notification interrupts him, so a deploy or a Wi-Fi stutter must say nothing; a silent card
# refresh costs nothing and is corrected by the next one the moment the printer is back, so a minute of silence is long
# enough to ride out a stutter and short enough that "Offline" is on the lock screen while it is still news. A blip costs
# two silent pushes (out and back), never a buzz.
OFFLINE_CARD_GRACE_S = 60.0

# `PrintActivityShape.fleetRowLimit` in the app. Most prints the fleet tile draws a row for; the
# COUNT it carries is never capped, because a count that is wrong is worse than no count.
FLEET_ROW_LIMIT = 8

# FIRST LAYER DOWN (wave 3, feature c): "A1: first layer down", with a photo of the plate. Once per job, when the printer
# reports layer 2 (Bambu `layer_num`, Klipper `print_stats.info.current_layer`); a printer that reports no layer counts
# it done at 2 % and three minutes after the start. Never for a job the hub first sees already past that point (a
# resumed job, or a hub restart mid-job), and the per-job "sent" mark is kept in HubState so a restart cannot repeat it.
FIRST_LAYER = 2
FIRST_LAYER_PROGRESS = 0.02
FIRST_LAYER_AFTER_S = 180.0
FIRST_LAYER_RETRY_S = 60.0      # a send that failed is tried again, no more often than this ...
FIRST_LAYER_TRIES = 5           # ... and at most this many times for one job
FIRST_LAYER_MARKS_KEPT = 10     # per printer
RECOVERY_EVENT = "printer_recovery"   # the auto-recovery outcome push: its own event, never deduplicated against print_error
ERROR_MARKS_KEPT = 10           # per printer: jobs that have already had their one `print_error` alert

# HOW LONG THE "WAS DUE TO RUN OUT" CARD STAYS AFTER THE PRINT ENDS (wave 3, feature d). It ends itself, and says so.
RUNS_OUT_PAST_S = 6 * 3600.0


def event_for_alert(alert: dict[str, Any]) -> str:
    """Which notification SWITCH governs a driver alert.

    The hub's alerts carry `{id, at, level, text}` and no event name, but the switches are keyed on
    event names. The ID PREFIX is used rather than the prose because it is the hub's own vocabulary:
    `state.TRANSIENT_ALERT_PREFIXES` defines `offline` and `driver-error`, and both mean the hub
    cannot talk to the printer, which is the "connection" switch.

    Anything unrecognised returns a name `push_allowed` does not know, which it ALLOWS — the hub's
    documented behaviour, and the right way round: failing towards telling him.
    """
    aid = str(alert.get("id") or "")
    if aid.startswith(PAUSE_CONDITION_PREFIX):
        # HIS PAUSE SWITCH GOVERNS IT, not a new tenth one. It is news about a pause, and a toggle
        # the hub had never heard of would be a control that does nothing.
        return "print_paused"
    if aid.startswith(RECORDING_CONDITION_PREFIX):
        # NO SWITCH GOVERNS IT, ON PURPOSE (same reasoning as the plate): "the history, the pauses, the errors and the video
        # are the product", and a recorder that has stopped must not be mutable by switching off an unrelated category.
        return "recording_stopped"
    if aid.startswith(PLATE_CONDITION_PREFIX):
        # A NAME THE SWITCHES DO NOT KNOW, ON PURPOSE: `push_allowed` lets an unknown event through. The most
        # useful thing this hub can tell him is that a print may have died, and he must not be able to lose it
        # by having muted "print errors" for an unrelated reason.
        return "plate_empty"
    if aid.startswith(STRAIN_CONDITION_PREFIX):
        return "host_strain"             # no switch governs it, for the plate's reason: the print may be about to die
    if aid.startswith(("offline", "driver-error")):
        return "connection_lost"
    return "print_error" if alert.get("level") == "error" else "alert"


def _targets(printer: dict[str, Any]) -> list[float]:
    """Every heater target the printer is reporting, as numbers. Absent/unparseable ones are skipped
    rather than counted as zero: "the printer did not say" is not "the printer said off"."""
    temps = printer.get("temps") or {}
    out: list[float] = []
    for n in (temps.get("nozzles") or []):
        t = (n or {}).get("target")
        if isinstance(t, (int, float)) and not isinstance(t, bool):
            out.append(float(t))
    for key in ("bed", "chamber"):
        section = temps.get(key)
        t = (section or {}).get("target") if isinstance(section, dict) else None
        if isinstance(t, (int, float)) and not isinstance(t, bool):
            out.append(float(t))
    return out


def pause_looks_abandoned(printer: dict[str, Any]) -> bool:
    """IS THIS A PAUSE NOBODY IS COMING BACK TO? Pure, so the whole rule is a unit test.

    THE AXIS IS ATTENDED VERSUS ABANDONED, NOT A CLOCK. The user is standing at the printer for a
    filament change; he is not standing at a print that died at 01:09 and was still dead at 05:44. A
    timer cannot tell those apart -- a slow swap and an abandoned print look identical to a stopwatch --
    so the evidence is the HEATERS. # WHY THE HEATERS ARE THE RIGHT EVIDENCE, AND IT IS THE PRINTER'S
    OWN JUDGEMENT RATHER THAN MINE. Checked against the live SV08's config, not assumed: #
    * Its `pause` macro -- which `m600` calls (`m600` is `PAUSE STATE=filament_change`) -- contains
      `M104 S{printer.extruder.target}`, re-asserting the nozzle's OWN CURRENT target, and contains
      no `M140`, no `M104 S0` and no `TURN_OFF_HEATERS`. The bed is never touched. So a planned
      filament change leaves both targets where the print had them, and CANNOT trip this.
      (Note for anyone relying on it: the macro re-asserts the current target, whatever it is. It
      does not set a literal 240.)
    * What does turn them off is Klipper's own `idle_timeout`, which runs `TURN_OFF_HEATERS` after
      its timeout and then the print is in trouble whatever anyone intended -- a cold nozzle needs a
      re-heat before it can resume. Neither `printer.cfg` nor `sovol.cfg` on the SV08 declares an
      `[idle_timeout]` section, so Klipper's documented default applies; the gate does not depend on
      the number, only on the heaters being off, whoever turned them off.
    #
    WHAT WAS PROPOSED AND DROPPED, SO NOBODY ADDS IT BACK THINKING IT HELPS: "and `print_duration`
    is not advancing". `print_duration` EXCLUDES PAUSES by definition (see `job.print_duration_s` in
    the Moonraker driver), so it is frozen during every pause, attended or not. It is true of all of
    them, discriminates nothing, and a test on it could not fail. Two of this branch's own tests were
    already caught pinning nothing; a third was not wanted.
    #
    A printer reporting NO heater targets at all returns False: nothing is known, so nothing is
    claimed.
    """
    if str(printer.get("state") or "") != "paused":
        return False
    targets = _targets(printer)
    return bool(targets) and all(t == 0 for t in targets)


def pause_words(printer: dict[str, Any]) -> str:
    """What the one buzz says. Names the printer, the file and where it stopped, because "a print is
    paused" sends him to the app to find out which."""
    job = printer.get("job") or {}
    file = str(job.get("file") or "")
    where = ""
    layer, total = job.get("layer"), job.get("total_layers")
    if isinstance(layer, int) and isinstance(total, int) and total > 0:
        where = f" at layer {layer} of {total}"
    elif isinstance(job.get("progress"), (int, float)):
        where = f" at {round(float(job['progress']) * 100)}%"
    which = f"{file}{where}" if file else f"The print{where}"
    return (f"{which} is paused and the heaters have gone off, so nothing is keeping it warm. "
            "It needs you before it can carry on.")


def pause_sentence(printer: dict[str, Any]) -> str:
    """WHY it paused, for the banner: the hub's own plain-English reason (`pause_reason`), or the honest "didn't say why". Never the
    old generic line alone, which was the whole complaint (the SV08 paused and the app said only "Paused, waiting for you")."""
    r = printer.get("pause_reason")
    text = str(r.get("text") or "").strip() if isinstance(r, dict) else ""
    return text or "Paused, the printer didn't say why. Check it before you resume."



#: THE NOTIFICATION CARRIES THE CARD'S BUTTONS (redesign, section 3: "the same card, with the same buttons ... as the
#: notification's buttons"). iOS draws the buttons from a CATEGORY the app registers; the hub only names it. Names and
#: their buttons are pinned on both sides (test_push_categories.py, and the app's NotificationCategories):
#:   PP_RUNOUT       Load filament (opens the app at Filament) . Resume
#:   PP_PAUSED       Resume . Stop (opens the app at the Stop confirm, never stops from the lock screen)
#:   PP_PLATE_EMPTY  Pause . Stop (opens the app at the confirm) . It's fine
#:   PP_PRINTER      Open (a tap on the notification opens the printer)
#: A button that sends a command does so through the app's normal path, so the hub's own rules still apply.
PUSH_CATEGORIES = ("PP_RUNOUT", "PP_PAUSED", "PP_PLATE_EMPTY", "PP_PRINTER")
_RUNOUT_KINDS = ("runout", "filament_change", "sensor")


def category_for(printer: dict[str, Any], event: str, alert_id: str | None = None) -> str:
    """Which button set a push carries. Pure."""
    if alert_id and str(alert_id).startswith("plate-empty"):
        return "PP_PLATE_EMPTY"
    if event == "print_paused" and printer.get("state") == "paused":
        kind = (printer.get("pause_reason") or {}).get("kind")
        return "PP_RUNOUT" if kind in _RUNOUT_KINDS else "PP_PAUSED"
    return "PP_PRINTER"

def words(printer: dict[str, Any], event: str) -> tuple[str, str]:
    """The banner. Names the FILE as well as the printer: "Print finished" on its own does not tell
    an owner of three printers which print finished."""
    name = str(printer.get("name") or "Printer")
    job = printer.get("job") or {}
    file = str(job.get("file") or "")
    which = f"{file} on {name}" if file else name
    return {
        "print_complete": ("Print finished", f"{which} is done. Take the plate off when you are ready."),
        "print_error": ("Print failed", f"{which} stopped. Open the printer to see what happened."),
        "print_cancelled": ("Print cancelled", f"{which} was cancelled. Clear the plate before the next print."),
        "print_paused": ("Print paused", f"{which} is paused. {pause_sentence(printer)}"),
        "print_resumed": ("Print resumed", f"{which} is printing again."),
        "print_started": ("Print started", f"{which} has begun."),
    }.get(event, (name, f"{which} needs a look."))


def _epoch(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, datetime):
        dt = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp()
    except ValueError:
        return None


# Seconds from 1970-01-01 to 2001-01-01 UTC: Foundation's `Date.timeIntervalBetween1970AndReferenceDate`.
APPLE_REFERENCE_OFFSET_S = 978_307_200.0


def _apple_seconds(epoch_s: float | None) -> float | None:
    """A Unix timestamp as the number a Swift `Date` decodes by default: seconds since 2001-01-01.
    See point 3 in the module docstring. Only the `content-state` dates go through this; the `aps`
    keys beside it (`timestamp`, `stale-date`) are Unix seconds, as APNs documents them."""
    return None if epoch_s is None else float(epoch_s) - APPLE_REFERENCE_OFFSET_S


def _encode(value: Any) -> Any:
    """Every `datetime` as a Swift `Date` number. See point 3 in the module docstring."""
    if isinstance(value, dict):
        return {k: _encode(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_encode(v) for v in value]
    if isinstance(value, datetime):
        return _apple_seconds(_epoch(value))
    return value


def eta_quality(job: dict[str, Any]) -> str:
    """`exact` only for a confidence the app would also call high. Below that, `rough`: the same
    instant, marked as a guess. An ABSENT confidence is `rough` — a hub that does not say how good
    its estimate is has not earned a confident clock time on a lock screen."""
    raw = job.get("eta_confidence")
    if raw is None:
        return "rough"
    try:
        return "exact" if float(raw) >= HIGH_CONFIDENCE else "rough"
    except (TypeError, ValueError):
        return "exact" if str(raw).strip().lower() in ("high", "certain") else "rough"


def state_label(printer: dict[str, Any]) -> str:
    """`PrinterState.label` in the app. The card prints this word, so it has to be one of its own.

    Every idle printer reads "Ready" (#384: the A1 said "Done" while the SV08 Max and U1 said "Ready"):
    idle, complete and cancelled are one word. How the last print ended is the tile's `outcome`, never the state word. A
    hub-pushed tile and an app-built one must say the same thing."""
    return {"idle": "Ready", "printing": "Printing", "paused": "Paused", "complete": "Ready",
            "cancelled": "Ready", "error": "Error",
            "offline": "Offline"}.get(str(printer.get("state") or ""), "Unknown")


def _snapshot(printer: dict[str, Any], event: str = "update") -> dict[str, Any]:
    """One `PrintSnapshot`, as the app decodes it.

    THE KEY NAMES ARE A CONTRACT with `PrintSnapshot` in `PrinterPilot/Shared/PrintSnapshot.swift`,
    and a test reads that file to check them, because getting one wrong is invisible from here.

    On a terminal event the finish time is dropped and the progress pinned exactly as the app does
    it in `PrintActivityPlanner.ended`: a finished print shows 100 %, a failed one stays where it
    stopped, because "failed at 100 %" is wrong and "finished at 97 %" looks broken.
    """
    import time as _time
    job = printer.get("job") or {}
    outcome = OUTCOME_FOR_EVENT.get(event)
    raw = job.get("progress")
    progress = 0.0 if not isinstance(raw, (int, float)) else max(0.0, min(1.0, float(raw)))
    if outcome == "finished":
        progress = 1.0
    eta_at = None if outcome else _epoch(job.get("eta_at"))
    # A FINISH TIME THAT HAS ALREADY GONE IS REFUSED HERE, as `EtaInfo.printEta` refuses it in the app
    # (`PrinterPilot/Features/Shared/StatusLogic.swift`). The module docstring below has always claimed "a
    # push can never put a time in the past on a tile", and until then that was only true of a TERMINAL push:
    # a routine update carried `eta_at` straight through, so a print past its estimate showed a clock time
    # that had gone -- the exact fault the user caught once before (the U1 showing a finish time eleven
    # minutes ago at 0.5 % done).
    #
    # It got worse with the fleet tile, because the rows are sorted by finish time: a past estimate
    # sorts FIRST, so the stale time became the one the Dynamic Island's compact pair showed.
    #
    # Same two outcomes as the app, same threshold: nearly done means "finishing", early means
    # "estimating". Neither carries a number, so no renderer can leak one.
    past = eta_at is not None and eta_at <= _time.time()
    if past:
        eta_at = None
    eta_quality_now = ("finishing" if progress >= NEARLY_DONE else ETA_ESTIMATING) if past \
        else (ETA_ESTIMATING if eta_at is None else eta_quality(job))
    snapshot = {
        "printerId": str(printer.get("id") or ""),
        "printerName": str(printer.get("name") or ""),
        "colourHex": str(printer.get("colour") or ""),
        "fileName": str(job.get("file") or ""),
        # Rounded to the whole percent, the granularity the app quantises to, so a push and a
        # locally computed update cannot disagree by a fraction no screen can draw.
        "progress": round(progress, 2),
        "layer": job.get("layer"),
        "totalLayers": job.get("total_layers"),
        # The hub does not decide how much the ETA is WORTH beyond this; the app's `EtaInfo.printEta`
        # is the one function every surface uses. With no trustworthy finish time this carries
        # `estimating` or `finishing` and NO NUMBER, which is why a push cannot put a time in the
        # past on a tile. See the refusal above -- that is what makes the sentence true.
        "eta": {"quality": eta_quality_now, "at": _apple_seconds(eta_at)},
        "stateLabel": state_label(printer),
        "outcome": outcome,
    }
    return snapshot


# Which printer states count as a running print, i.e. get a row on the fleet tile. The app's own
# rule is `PrinterState.isActiveJob` and these are the two states it covers.
RUNNING_STATES = ("printing", "paused")


def _is_running(printer: dict[str, Any]) -> bool:
    return str(printer.get("state") or "") in RUNNING_STATES and bool(printer.get("job"))


def _finish_ts(printer: dict[str, Any]) -> float | None:
    """The finish time to SORT on, or None.

    None for a time that has already gone, matching the refusal in `_snapshot` and the app's
    `EtaInfo.printEta`. Without this a print past its estimate sorts to the FRONT -- it has the
    earliest timestamp -- and becomes the print the compact pair names, carrying a time the row
    itself has already refused to print.
    """
    import time as _time
    ts = _epoch((printer.get("job") or {}).get("eta_at"))
    return None if ts is None or ts <= _time.time() else ts


def content_state(printer: dict[str, Any], event: str = "update", *, now: float | None = None) -> dict[str, Any]:
    """A ONE-PRINT content state, for a `perPrint` activity.

    Still used and still correct: the app keeps the `perPrint` shape for a single printer, and the
    counts below say so truthfully rather than being left at zero.
    """
    import time as _time
    return _encode({"prints": [_snapshot(printer, event)],
                    "updatedAt": _apple_seconds(now if now is not None else _time.time()),
                    "printerCount": 1, "runningCount": 1})


def fleet_content_state(printers: list[dict[str, Any]], lead: dict[str, Any] | None = None,
                        event: str = "update", *, now: float | None = None) -> dict[str, Any]:
    """EVERY RUNNING PRINT, for the one activity the app now runs.

    WHY THIS EXISTS AT ALL, because the app-side flip looked free and was not. `PrintActivityShape` claimed
    switching to `.fleet` cost "this constant plus the renderer that already exists for it -- no change to
    the wire format, the planner or the controller". True of the app; false of the hub. A push carrying ONE
    print would overwrite the fleet tile with a single row on the first state change, putting back the exact
    bug the user reported -- and doing it only when the app was closed, which is the hardest case to see and
    the one that matters for an overnight print.

    SAME ORDER AS THE APP'S `orderedSnapshots`: soonest finish first, prints with no finish time
    LAST rather than first, because "we do not know" is not "imminent", and never dropped, because
    dropping one would hide a running printer. Rows are capped at `FLEET_ROW_LIMIT` to match
    `PrintActivityShape.fleetRowLimit`; `runningCount` is NOT capped, so a sixth printer is counted
    even when it has no row.

    `lead` is the printer whose transition triggered this push. It is carried only so a TERMINAL
    event can mark that one print ended; every other print keeps its live figures.
    """
    import time as _time
    lead_id = str((lead or {}).get("id") or "")
    terminal = event in TERMINAL_EVENTS
    running = [p for p in printers if _is_running(p)]
    # A print that has just ENDED is no longer "running", so it would vanish from the list on the
    # very push that announces it. The lead keeps its row for this one push, carrying its outcome.
    if (terminal or event == EVENT_LOST) and lead is not None and not any(str(p.get("id") or "") == lead_id
                                                                          for p in running):
        running.append(lead)
    ordered = sorted(running, key=lambda p: (_finish_ts(p) is None, _finish_ts(p) or 0.0,
                                             str(p.get("id") or "")))
    rows = [_snapshot(p, event if (terminal or event == EVENT_LOST) and str(p.get("id") or "") == lead_id
                      else "update")
            for p in ordered[:FLEET_ROW_LIMIT]]
    # THE ENDED PRINT HAS A ROW BUT IS NOT RUNNING, so it is not counted. Counting it would put
    # "3/3" above a row reading "Done" -- a count contradicting the thing beside it -- and leave the
    # Island claiming three prints were going until the next transition, which with the app closed
    # could be hours.
    return _encode({"prints": rows,
                    "updatedAt": _apple_seconds(now if now is not None else _time.time()),
                    "printerCount": len(printers),
                    "runningCount": sum(1 for p in ordered if _is_running(p))})


class PrintNotices:
    """Turns a print transition into a push. Owns no transport and no credentials."""

    def __init__(self, state: HubState, sender: PushSender,
                 printers: Callable[[], Awaitable[list[dict[str, Any]]]] | None = None) -> None:
        self.state = state
        self.sender = sender
        # HOW THE FLEET TILE LEARNS ABOUT THE OTHER PRINTERS. A transition arrives as ONE printer
        # dict, and the tile has to carry them all, so the only honest options were to pass the
        # whole fleet in or to look it up. This is `PrinterManager.printers` in production
        # (`hub.build_context`). `None` means a caller that has no manager -- the unit tests -- and
        # is handled by SAYING SO at WARNING rather than sending a one-print payload that would
        # quietly collapse the tile to a single row.
        self._printers = printers
        # Strong references to in-flight sends. Without this the event loop may collect a task
        # mid-flight and the push would vanish with no error -- the exact silent loss this whole
        # subsystem exists to prevent.
        self._inflight: set[asyncio.Task[Any]] = set()
        # When each printer's paused card was last kept alive. In memory on purpose: a hub restart
        # re-pushing a silent content refresh costs nothing and loses nothing.
        self._tile_kept: dict[str, float] = {}
        # The state word on the last card sent for each printer, so a resume noticed by the paused-card
        # keeper is not sent again once a card already saying Printing has gone. NOT a once-only guarantee:
        # if the keeper runs in the same loop turn BEFORE the `print_resumed` task has, both send one
        # identical silent refresh.
        self._tile_label: dict[str, str] = {}
        # (whole percent, layer) each printer had on the last card that carried it, and when the last card
        # of any kind went. In memory: a restart seeds from the first sight rather than pushing.
        self._progress_seen: dict[str, tuple[int, Any]] = {}
        self._last_tile_at: float = 0.0
        self._retire_checked_at: float = 0.0     # see `_retire_expiring_cards`
        self._no_start_token_said = False        # "no push-to-start token yet" is logged once per run, not per print
        # ONE CARD AT A TIME (review of #623). Every card start and the channel tending walk run under this lock: two
        # print starts in one tick each awaited Apple between "no card yet" and recording their card, and both started one.
        self._card_lock = asyncio.Lock()
        self._channel_retry_at: dict[str, float] = {}   # env -> when to retry a channel start that reached no phone
        self._last_urgent_tile_at: float = 0.0   # see `URGENT_TILE_EVERY_S`; 0 = the first update after a restart goes at 10
        # THE OFFLINE ROW. The printer as last seen RUNNING (a copy: the live dict is replaced on every read), when
        # we first saw it gone, and which printers' cards already say so. An offline printer is served as a blank
        # one with no job, so without this copy there is nothing to put in its row but a name. In memory on
        # purpose: a hub restart forgets, and the next tick that sees the printer running re-learns it.
        self._last_running: dict[str, dict[str, Any]] = {}
        self._offline_since: dict[str, float] = {}
        self._lost_shown: set[str] = set()
        # In memory: a hub restart may repeat one notice for a pause already inside the hour, which is cheaper than missing one.
        self._pause_told: dict[str, dict[str, Any]] = {}
        self._drift_told: dict[str, int] = {}     # pid -> the pause offset whose estimator/live-pace disagreement he was told of
        # WAVE 3. The pictures (`notice_pictures.NoticePictures`), set by the server at start-up; None means every push
        # is text only. THE HOOK GOES ON THE SHARED SENDER, not on our own sends, so the recorder's print-finished buzz
        # (which calls `PushSender.send` itself) carries its photo too. The sender bounds it and drops it on any failure.
        self.pictures: Any = None
        if hasattr(sender, "decorate"):
            sender.decorate = self._decorate
        # The bookkeeping the wave 3 cards and pushes need, in memory first and saved in HubState (`notice_get/set`).
        self._job_seen: dict[str, str] = {}                 # pid -> the job last seen printing/paused (see `_claim_error`)
        self._first_armed: dict[str, str] = {}              # pid -> the job seen BEFORE its first layer was down
        self._first_tries: dict[str, tuple[int, float]] = {}  # pid -> (attempts, last attempt) for the armed job
        self._ams: dict[str, dict[str, Any]] = {}
        self._runs_out: dict[str, dict[str, Any] | None] = {}
        state.notice_clear = self.notice_clear
        state.picture_for_alert = self.picture_for_alert

    # ---- the entry point the recorder calls ----------------------------------------------------
    def on_print_event(self, printer: dict[str, Any], event: str) -> None:
        """Called from the recorder's tick, which is SYNCHRONOUS and must not wait on Apple.

        So the work is scheduled and the tick returns. Nothing is swallowed: the coroutine records
        every failure through `HubState.record_push_failure`, which `/health` reports.
        """
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            # No loop: a unit test driving the recorder synchronously. Not an error, and not a
            # silent drop either -- say so, because in production there is always a loop.
            log.debug("no event loop, so %r for %s was not pushed", event, printer.get("id"))
            return
        task = loop.create_task(self.announce(printer, event))
        self._inflight.add(task)
        task.add_done_callback(self._inflight.discard)

    async def announce(self, printer: dict[str, Any], event: str) -> None:
        """The alert, and the lock-screen tile, for one transition.

        A TERMINAL EVENT GETS NO ALERT FROM HERE, AND THAT IS NOT AN OVERSIGHT. The recorder's own
        `_ask_how_it_went` already sends the print-finished notification, with the "how was it?" prompt
        attached, keyed on the same three printer-reported states. The comment on `recorder.PUSH_EVENT` is
        explicit about it: a later plain "your print finished" push must send ONE notification for a print, not a second
        one beside this. Sending one here too is two buzzes for one print, which is the thing that comment
        forbids and which the user would notice immediately.

        So for a finish, a failure or a cancellation this ends the TILE and says nothing else --
        and ending the tile is something nothing else does. Pause, resume and start are ours alone
        and do get an alert.
        """
        if event not in TERMINAL_EVENTS:
            await self._alert(printer, event)
        await self._tile(printer, event)
        if event == "print_started":
            # AFTER the tile: an existing card gets the new row by update, and an update Apple answers 410 to (a card
            # iOS has ended) drops its token, so this then starts a fresh one instead of leaving the print cardless.
            await self.start_card("print_started")

    # ---- the alert ------------------------------------------------------------------------------
    async def _alert(self, printer: dict[str, Any], event: str) -> None:
        # ASKED HERE AS WELL AS IN THE SENDER, and not redundantly: `send()` returns an empty list
        # both for a switched-off event and for "there is nobody to send to", and those must not be
        # accounted for the same way. A muted event is the customer's own setting working; an alert
        # with nowhere to go is a failure worth showing in /health.
        if not self.state.push_allowed(event):
            return
        title, body = words(printer, event)
        pid = str(printer.get("id") or "")
        try:
            sent = await self.sender.send(event=event, title=title, body=body,
                                          data={"printerId": pid, "event": event},
                                          collapse_id=f"{pid}:{event}", category=category_for(printer, event))
        except PushError as e:
            self._failed(event, e.reason)
            return
        self._account(event, sent)

    # ---- ONE print_error ALERT PER JOB ----------------------------------------------------------------
    def _error_marks(self) -> dict[str, list[str]]:
        got = self.state.notice_get("print_error_sent")
        return got if isinstance(got, dict) else {}

    def _remember_job(self, printer: dict[str, Any]) -> None:
        """Note which job is running, so an error that arrives after the printer has dropped its job still has one."""
        if str(printer.get("state") or "") in ("printing", "paused"):
            fp = alert_state.job_fingerprint(printer.get("job"))
            if fp:
                pid = str(printer.get("id") or "")
                self._job_seen[pid] = alert_state.canonical_job(fp, {self._job_seen[pid]} if pid in self._job_seen else set())

    def _claim_error(self, printer: dict[str, Any]) -> tuple[str, str] | None:
        """THE ONE `print_error` ALERT A JOB GETS.

        the user restarted the U1 while a job sat paused on a filament runout. The hub sent the urgent "shut down" push, and a
        minute later, when its own reheat gave up, a second `print_error` push. His phone showed two identical errors for one
        event. Whatever the route (the shutdown push, its follow-up, a driver alert), a job now gets ONE.

        Job = file + start time, the same fingerprint the alerts use (`canonical_job` absorbs the start-time wobble).
        Returns (printer id, job key) when this is the job's first, None when it has already had one. A job we cannot
        name is never suppressed: failing towards showing him too much. A NEW job has a new key, so its error is sent.
        Mark it BEFORE the send and `_release_error` it if the send fails, so a failed send is retried."""
        pid = str(printer.get("id") or "")
        remembered = self._job_seen.get(pid)
        cur = alert_state.job_fingerprint(printer.get("job")) or remembered
        if not cur:
            return (pid, "")
        marks = self._error_marks()
        rows = list(marks.get(pid) or [])
        key = alert_state.canonical_job(cur, set(rows) | ({remembered} if remembered else set()))
        if key in rows:
            return None
        marks[pid] = (rows + [key])[-ERROR_MARKS_KEPT:]
        self._keep("print_error_sent", marks)
        return (pid, key)

    def _release_error(self, claim: tuple[str, str]) -> None:
        pid, key = claim
        if not key:
            return
        marks = self._error_marks()
        marks[pid] = [k for k in (marks.get(pid) or []) if k != key]
        self._keep("print_error_sent", marks)

    async def announce_conditions(self, printer: dict[str, Any], *, now: float | None = None) -> None:
        """THE PRINTER HAS STOPPED ANSWERING, AND UNTIL NOBODY WAS EVER TOLD.

        `notify_alert` below was written to send a driver's alerts and had NO PRODUCTION CALLER — only
        `hub/tests/test_print_notices.py`. Registration worked, the sender worked, `/v1/printers`
        reported the condition, and the one thing that would have reached the customer's phone was
        never called by anything. This is the caller. It is driven from `Recorder.tick`, which already
        walks every printer every few seconds INCLUDING the ones the hub cannot reach, so it needs no
        clock and no loop of its own.

        WHAT IT WILL AND WILL NOT SAY. `HubState.due_conditions` owns both rules and is where they are
        argued: nothing is said until the hub has been unable to reach the printer for
        `state.CONNECTION_GRACE_S` (so a deploy, a reboot or a stutter says nothing), and then it is
        said ONCE for that episode (so an outage is not re-announced on every poll, nor on every hub
        restart while it lasts).

        IT CANNOT SWALLOW A REAL STOP. The grace DELAYS; it never cancels. Once the condition has
        stood for three minutes the notification goes, and it goes whether or not the app is running —
        which is the whole point, because the app's own `PrintWatch` hold only draws a lock-screen
        card and only while the app is alive. The two use the same three minutes deliberately; see
        `state.CONNECTION_GRACE_S`.

        NEVER RAISES INTO THE RECORDER. Failures are recorded through `_failed`, which `/health`
        reports, exactly as every other send here is.

        `now` is passed by the tests so the hold can be exercised without waiting three minutes or
        patching the clock. Production never passes it.
        """
        pid = str(printer.get("id") or "")
        self._remember_job(printer)
        for alert in self.state.due_conditions(pid, list(printer.get("alerts") or []), now=now):
            if not await self.notify_alert(printer, alert):
                # The news did not go, so it is not news he has had. Put it back: the clock keeps its
                # start, so the next tick tries again and this is still at most one attempt per tick.
                self.state.untell_condition(pid, str(alert.get("id") or ""), now=now)
        await self._abandoned_pause(printer, now=now)
        await self._first_layer(printer, now=now)
        await self._ams_damp(printer, now=now)
        await self._reel_runs_out(printer, now=now)
        await self._pause_ahead(printer, now=now)
        await self._plate_empty(printer, now=now)
        await self._host_strain(printer, now=now)
        await self._keep_paused_card_alive(printer, now=now)
        await self._reconcile_card(printer, now=now)
        await self._refresh_progress_card(printer, now=now)
        await self._retire_expiring_cards(now=now)

    async def _abandoned_pause(self, printer: dict[str, Any], *, now: float | None = None) -> None:
        """EXACTLY ONE BUZZ when a pause stops looking attended. The user's decision.

        The gate is `pause_looks_abandoned` and the argument for it is there. This half is only the
        bookkeeping, and it is the SAME bookkeeping the connection condition uses -- one piece of
        news per episode, recorded on disk so a hub restart mid-pause does not buzz him again, and
        put back if the send did not go.
        #
        NO GRACE, DELIBERATELY. The hold on a connection condition exists because the hub cannot tell
        a deploy from a dead printer without waiting. Here there is nothing to wait for: the heaters
        being off IS the evidence, and it is the printer's own doing. Adding a timer on top would be
        the clock this design exists to avoid.
        #
        NOT A SECOND BUZZ ABOUT THE SAME FACT. `recorder._fire` already sends `print_paused` at the
        moment of pausing, and that one is unchanged. This fires later and says a different thing --
        the pause has gone cold -- which is why it is worth an interrupt and why there is only one.
        """
        pid = str(printer.get("id") or "")
        live = ([{"id": PAUSE_CONDITION_PREFIX, "at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"), "level": "error",
                  "text": pause_words(printer)}]
                if pause_looks_abandoned(printer) else [])
        for alert in self.state.due_conditions(pid, live, now=now, grace_s=0.0,
                                               prefixes=(PAUSE_CONDITION_PREFIX,)):
            if not await self.notify_alert(printer, alert):
                self.state.untell_condition(pid, str(alert.get("id") or ""), now=now)

    async def _pause_ahead(self, printer: dict[str, Any], *, now: float | None = None) -> None:
        """"THE COLOUR CHANGE COMES ABOUT 22:30", said an hour before and again if the guess moves 20 minutes.

        The prediction is `job.next_pause`, put there by `pause_forecast` from the LIVE pace (told 22:30, came 00:33,
        because the whole-print average was used). This is only the deciding of when to tell his phone. The ordinary "print
        paused" push when it really happens is unchanged. No quiet-hours gate exists in this file and none is added: a
        pause is something he has to be there for, and the push is an ordinary one (not time-sensitive). Put back (not
        marked told) when the send did not go, so the next tick tries again.
        """
        import time as _time
        pid = str(printer.get("id") or "")
        job = printer.get("job") if isinstance(printer.get("job"), dict) else {}
        np_ = job.get("next_pause") if isinstance(job, dict) else None
        if not isinstance(np_, dict) or printer.get("state") != "printing":
            if printer.get("state") not in ("printing", "paused") or not job:
                self._pause_told.pop(pid, None)
                self._drift_told.pop(pid, None)
            return
        stamp = now if now is not None else _time.time()
        try:
            at = datetime.strptime(str(np_["at"]), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
            offset = int(np_["offset"])
        except (KeyError, ValueError, TypeError):
            return
        told = self._pause_told.get(pid)          # the LEAD notice: {"offset", "at"}, what he was last told about the time
        drift = (float(np_.get("disagree_s") or 0) > pause_forecast.DRIFT_S
                 and self._drift_told.get(pid) != offset)
        lead = pause_forecast.should_tell(at, offset, stamp, told)
        # TWO REASONS TO SPEAK, KEPT SEPARATE so one never cancels the other: the ordinary one (an hour out, or the guess
        # moved over 20 minutes), and the estimator and the live pace disagreeing by over ten minutes, once per pause.
        if not (lead or drift):
            return
        event = "pause_forecast"
        if not self.state.push_allowed(event):
            self._pause_told[pid] = {"offset": offset, "at": at}
            self._drift_told[pid] = offset
            return
        name = str(printer.get("name") or "Printer")
        file = str(job.get("file") or "")
        body = f"{np_.get('text', '')}" + (f" ({file})" if file else "")
        try:
            sent = await self.sender.send(event=event, title=f"{name}: {np_.get('label', 'Pause')} coming up", body=body,
                                          data={"printerId": pid, "event": event}, collapse_id=f"{pid}:pause-forecast",
                                          category="PP_PRINTER")
        except PushError as e:
            self._failed(event, e.reason)
            return
        self._account(event, sent)
        if any(getattr(x, "ok", False) for x in sent):
            if lead:
                self._pause_told[pid] = {"offset": offset, "at": at}
            if drift:
                self._drift_told[pid] = offset

    # ---- wave 3: first layer, AMS damp, reel runs out --------------------------------------------------------
    async def _decorate(self, event: str, data: dict[str, Any]) -> dict[str, Any] | None:
        """`PushSender.decorate`: freeze this event's picture (`notice_pictures`), or None."""
        pics = self.pictures
        return None if pics is None else await pics.freeze(event, data)

    def _keep(self, key: str, value: Any) -> None:
        try:
            self.state.notice_set(key, value)
        except OSError as e:          # memory still holds it; only a restart could repeat something
            log.warning("could not save %s: %s", key, e)

    async def _say(self, printer: dict[str, Any], event: str, title: str, body: str, collapse: str) -> bool | None:
        """One wave 3 push. True: delivered, or the customer switched it off, or there is nobody to tell (already
        accounted). False: it failed and may be tried again. Never raises."""
        if not self.state.push_allowed(event):
            return True
        pid = str(printer.get("id") or "")
        try:
            sent = await self.sender.send(event=event, title=title, body=body, data={"printerId": pid, "event": event},
                                          collapse_id=f"{pid}:{collapse}", category="PP_PRINTER")
        except PushError as e:
            self._failed(event, e.reason)
            return False
        self._account(event, sent)
        if not sent or any(getattr(x, "ok", False) for x in sent):
            return True
        return all(getattr(x, "dropped", False) or getattr(x, "status", None) == 410 for x in sent)

    def _first_marks(self) -> dict[str, list[str]]:
        got = self.state.notice_get("first_layer")
        return got if isinstance(got, dict) else {}

    def _mark_first(self, pid: str, key: str) -> None:
        marks = self._first_marks()
        rows = [k for k in (marks.get(pid) or []) if k != key] + [key]
        marks[pid] = rows[-FIRST_LAYER_MARKS_KEPT:]
        self._keep("first_layer", marks)
        self._first_armed.pop(pid, None)
        self._first_tries.pop(pid, None)

    @staticmethod
    def first_layer_down(job: dict[str, Any], now: float) -> bool:
        """Is the first layer down? Pure. Layer 2 when the printer reports layers; else 2 % and 3 minutes in."""
        layer = job.get("layer")
        if isinstance(layer, int) and not isinstance(layer, bool):
            return layer >= FIRST_LAYER
        prog = job.get("progress")
        began = _epoch(job.get("started_at"))
        return (isinstance(prog, (int, float)) and not isinstance(prog, bool) and float(prog) >= FIRST_LAYER_PROGRESS
                and began is not None and now - began >= FIRST_LAYER_AFTER_S)

    async def _first_layer(self, printer: dict[str, Any], *, now: float | None = None) -> None:
        import time as _time
        pid = str(printer.get("id") or "")
        st = str(printer.get("state") or "")
        job = printer.get("job") if isinstance(printer.get("job"), dict) else None
        if st != "printing" or not job:
            if st not in ("printing", "paused") and printer.get("online") is not False and st != "offline":
                self._first_armed.pop(pid, None)       # the job is over (a blip says nothing, so it keeps the arm)
                self._first_tries.pop(pid, None)
            return
        stamp = now if now is not None else _time.time()
        marks = set(self._first_marks().get(pid) or [])
        armed = self._first_armed.get(pid)
        key = alert_state.canonical_job(alert_state.job_fingerprint(job), marks | ({armed} if armed else set()))
        if not key or key in marks:
            return
        down = self.first_layer_down(job, stamp)
        if armed != key:
            if down:
                # FIRST SEEN ALREADY PAST THE FIRST LAYER: a resumed job, or the hub restarted mid-job. Not news.
                self._mark_first(pid, key)
            else:
                self._first_armed[pid] = key
                self._first_tries.pop(pid, None)
            return
        if not down:
            return
        tries, last = self._first_tries.get(pid, (0, 0.0))
        if tries and stamp - last < FIRST_LAYER_RETRY_S:
            return
        name = str(printer.get("name") or "Printer")
        ok = await self._say(printer, "first_layer_done", f"{name}: first layer down", "Have a look before you leave it.",
                             "first-layer")
        if ok or tries + 1 >= FIRST_LAYER_TRIES:
            self._mark_first(pid, key)
        else:
            self._first_tries[pid] = (tries + 1, stamp)

    def _ams_state(self, pid: str) -> dict[str, Any]:
        if pid not in self._ams:
            got = self.state.notice_get(f"ams_dry:{pid}")
            self._ams[pid] = got if isinstance(got, dict) else {}
        return self._ams[pid]

    async def _ams_damp(self, printer: dict[str, Any], *, now: float | None = None) -> None:
        """AMS getting damp (wave 3, feature b). The rules are `ams_dry`'s; this only tells his phone and keeps the books.
        A printer the hub cannot see changes nothing."""
        import time as _time
        if not isinstance(printer.get("ams_units"), list) or printer.get("online") is False:
            return
        pid = str(printer.get("id") or "")
        stamp = now if now is not None else _time.time()
        before = self._ams_state(pid)
        st, pushes = ams_dry.step(printer, before, stamp)
        name = str(printer.get("name") or "Printer")
        for push in pushes:
            if push["kind"] == "dried":
                await self._say(printer, "ams_dried", f"{name}: {push['label']} finished drying",
                                "The filament in it is ready to print.", f"ams-dried-{push['unit']}")
                continue
            row = next((r for r in ams_dry.standing(st, stamp) if r["unit"] == push["unit"]), None)
            if row is None:
                continue
            title, body = ams_dry.card_words(name, row)
            if await self._say(printer, "ams_damp", title, body, f"ams-damp-{push['unit']}"):
                ams_dry.mark_pushed(st, push["unit"], stamp)
        self._ams[pid] = st
        if st != before:
            self._keep(f"ams_dry:{pid}", st)

    def _runs_out_record(self, pid: str) -> dict[str, Any] | None:
        if pid not in self._runs_out:
            got = self.state.notice_get(f"runs_out:{pid}")
            self._runs_out[pid] = got if isinstance(got, dict) else None
        return self._runs_out[pid]

    def _set_runs_out(self, pid: str, rec: dict[str, Any] | None) -> None:
        self._runs_out[pid] = rec
        self._keep(f"runs_out:{pid}", rec)

    async def _reel_runs_out(self, printer: dict[str, Any], *, now: float | None = None) -> None:
        """A reel forecast to run out during this print (wave 3, feature d). The forecast is the printer payload's
        `materials[].runs_out` (made by `reel_forecast`); this pushes once per job per slot, under the pause switch
        (it is the run-out pause coming, like `_pause_ahead`), and remembers what was said so the card can turn to
        the past tense when the print ends."""
        import copy
        import time as _time
        pid = str(printer.get("id") or "")
        st = str(printer.get("state") or "")
        stamp = now if now is not None else _time.time()
        if printer.get("online") is False or st == "offline":
            return
        rec = self._runs_out_record(pid)
        job = printer.get("job") if isinstance(printer.get("job"), dict) else None
        if st not in ("printing", "paused") or not job:
            if rec is not None and rec.get("ended_at") is None:
                self._set_runs_out(pid, {**rec, "ended_at": stamp})
            elif rec is not None and stamp - float(rec.get("ended_at") or 0) > RUNS_OUT_PAST_S:
                self._set_runs_out(pid, None)
            return
        key = alert_state.canonical_job(alert_state.job_fingerprint(job), {rec["job"]} if rec and rec.get("job") else set())
        new = copy.deepcopy(rec) if rec is not None and rec.get("job") == key and rec.get("ended_at") is None else \
            {"job": key, "slots": {}, "ended_at": None}
        forecast = {m.get("slot"): m for m in (printer.get("materials") or [])
                    if isinstance(m, dict) and isinstance(m.get("runs_out"), dict) and m["runs_out"].get("during_this_print")}
        for slot, row in new["slots"].items():
            row["now"] = False
        for slot, m in forecast.items():
            row = new["slots"].setdefault(str(slot), {"told": False, "dismissed": False})
            row.update(now=True, label=m.get("label") or f"Slot {slot}")
            if row["told"] or row["dismissed"]:
                continue
            title, body = overview.runs_out_words(printer, m, stamp)
            if await self._say(printer, "reel_runs_out", title, body, f"runs-out-{slot}"):
                row["told"] = True
        if new != rec:
            self._set_runs_out(pid, new)

    def notice_clear(self, pid: str, alert_id: str) -> bool:
        """A wave 3 card's button (`HubState.clear_alerts` hands these over): AMS Dismiss = snooze 24 h, "I've dried it"
        = done, reel Dismiss = hidden for this print. Bookkeeping only; nothing reaches a printer."""
        import time as _time
        stamp = _time.time()
        for prefix, act in (("ams-damp-", ams_dry.snooze), ("ams-dried-", ams_dry.dried)):
            if alert_id.startswith(prefix):
                st = copy_of(self._ams_state(pid))
                act(st, alert_id[len(prefix):], stamp)
                self._ams[pid] = st
                self._keep(f"ams_dry:{pid}", st)
                return True
        if alert_id.startswith("reel-runs-out-"):
            rec = self._runs_out_record(pid)
            slot = alert_id[len("reel-runs-out-"):]
            if rec is None:
                return False
            rec = copy_of(rec)
            rec["slots"].setdefault(slot, {"told": True})["dismissed"] = True
            self._set_runs_out(pid, rec)
            return True
        return False

    def overview_extras(self, pid: str) -> dict[str, Any]:
        """What `overview.cards_for` needs for this printer's wave 3 cards and card pictures."""
        import time as _time
        stamp = _time.time()
        rec = self._runs_out_record(pid) or {}
        slots = rec.get("slots") or {}
        hidden = [int(k) for k, v in slots.items() if v.get("dismissed") and k.lstrip("-").isdigit()]
        past = [{"slot": int(k), "label": v.get("label"), "ended_at": rec.get("ended_at")}
                for k, v in sorted(slots.items()) if rec.get("ended_at") is not None and v.get("now")
                and not v.get("dismissed") and k.lstrip("-").isdigit()]       # `_reel_runs_out` lets it lapse
        return {"ams_damp": ams_dry.standing(self._ams_state(pid), stamp), "runs_out_hidden": hidden,
                "runs_out_past": past, "picture_for": lambda event, at, aid: self._card_picture(pid, event, at, aid)}

    def _card_picture(self, pid: str, event: str, at: Any, alert_id: str | None) -> str | None:
        import time as _time
        pics = self.pictures
        if pics is None:
            return None
        if alert_id:
            m = pics.latest(pid, alert_id=str(alert_id))
            if m is not None:
                return pics.url(m["notice_id"])
        if event == "alert":
            return None
        began = _epoch(at)
        m = pics.latest(pid, event=event, since=(began - 300) if began is not None else _time.time() - 6 * 3600)
        return pics.url(m["notice_id"]) if m is not None else None

    def picture_for_alert(self, pid: str, alert_id: str) -> str | None:
        """An alert row's picture: the one its own notification carried."""
        pics = self.pictures
        if pics is None or not alert_id:
            return None
        m = pics.latest(pid, alert_id=alert_id)
        return pics.url(m["notice_id"]) if m is not None else None

    async def announce_recording_stopped(self, printer: dict[str, Any], live: list[dict[str, Any]], *,
                                         now: float | None = None) -> None:
        """ONE BUZZ per episode of "the hub has stopped recording this print". Called by the recorder's WATCHDOG, which
        runs as its own task: this must not hang off `announce_conditions`, because that is driven from the very loop
        whose stopping is the news. `live` is the standing alert, or [] once recording is back, which ends the
        episode so a second stoppage is news again. No grace (the watchdog has already waited), put back if the send
        failed, exactly like the abandoned-pause and plate-empty paths."""
        pid = str(printer.get("id") or "")
        for alert in self.state.due_conditions(pid, live, now=now, grace_s=0.0,
                                               prefixes=(RECORDING_CONDITION_PREFIX,)):
            if not await self.notify_alert(printer, alert):
                self.state.untell_condition(pid, str(alert.get("id") or ""), now=now)

    async def _plate_empty(self, printer: dict[str, Any], *, now: float | None = None) -> None:
        """ONE BUZZ per episode of "the plate looks empty while the printer says it is printing". The alert itself
        comes from `plate_watch` through the manager, so it is already in `printer["alerts"]`; this only decides
        when to tell his phone. Same bookkeeping as the abandoned pause: no grace (the camera has already needed 40
        seconds of evidence), once per episode, put back if the send failed.

        THE EPISODE SURVIVES A PRINTER THE HUB CANNOT SEE. An `offline` printer (every hub start, every Wi-Fi blip)
        has no plate alert in its list, which would read as "episode over" and make the reconnect a new one, so
        while the printer is not reachable this does nothing at all: it neither buzzes nor forgets. It forgets only
        when the printer is reachable and the alert is genuinely absent (print over, or the plate back).
        ALERT ONLY: nothing here, or anywhere in the watch, sends a command to a printer."""
        if printer.get("online") is False or str(printer.get("state") or "") == "offline":
            return
        pid = str(printer.get("id") or "")
        live = [a for a in (printer.get("alerts") or []) if str(a.get("id") or "").startswith(PLATE_CONDITION_PREFIX)]
        for alert in self.state.due_conditions(pid, live, now=now, grace_s=0.0, prefixes=(PLATE_CONDITION_PREFIX,)):
            if not await self.notify_alert(printer, alert):
                self.state.untell_condition(pid, str(alert.get("id") or ""), now=now)

    async def _host_strain(self, printer: dict[str, Any], *, now: float | None = None) -> None:
        """ONE BUZZ per print when the printer's own computer is heading for a shutdown (`host_watch`). The plate's rules:
        an unreachable printer neither buzzes nor ends the episode, and a send that failed is tried again."""
        if printer.get("online") is False or str(printer.get("state") or "") == "offline":
            return
        pid = str(printer.get("id") or "")
        live = [a for a in (printer.get("alerts") or []) if str(a.get("id") or "").startswith(STRAIN_CONDITION_PREFIX)
                and a.get("live", True) is not False and not a.get("resolved_at")]
        if not live and printer.get("state") in ("printing", "paused"):
            return          # a hub restart mid-print starts the watch afresh: that is not the end of what the user was told
        for alert in self.state.due_conditions(pid, live, now=now, grace_s=0.0, prefixes=(STRAIN_CONDITION_PREFIX,)):
            if not await self.notify_alert(printer, alert):
                self.state.untell_condition(pid, str(alert.get("id") or ""), now=now)

    async def _keep_paused_card_alive(self, printer: dict[str, Any], *, now: float | None = None) -> None:
        """THE CARD THAT STAYS, which is the other half of the user's decision and costs no buzzes.

        A paused print already has a row and already shows amber. What it did not have was freshness:
        the hub pushes on TRANSITIONS, so fifteen minutes after the pause iOS dims the card and it
        reads "last heard 15 minutes ago" for however many hours the pause lasts. This re-pushes the
        same tile every `PAUSED_TILE_REFRESH_S` while the pause stands, so the state is there
        whenever he next looks.
        #
        SILENT BY CONSTRUCTION: `_send_tile` attaches an alert only when a push ENDS the activity.
        """
        import time as _time
        pid = str(printer.get("id") or "")
        if str(printer.get("state") or "") != "paused":
            was_kept = self._tile_kept.pop(pid, None) is not None
            # THE PAUSE IS OVER AND THE CARD STILL SAYS PAUSED, unless the resume event already told it.
            # The event is detected by the recorder against what it saw on the PREVIOUS tick, so it is
            # missed whenever that memory is gone -- a hub restart in the middle of a pause is the usual way.
            # This path needs no memory of the previous tick beyond "I kept a paused card alive", which
            # lives here. It sends only for a print that is running again (a print that ENDED has its own
            # event, and a card for a printer that dropped off is not a resume), and only if the last card
            # this printer was sent does not already say Printing.
            if (was_kept and str(printer.get("state") or "") == "printing"
                    and self._tile_label.get(pid) != state_label(printer)):
                await self._tile(printer, "update", now=now)
            return
        stamp = now if now is not None else _time.time()
        last = self._tile_kept.get(pid)
        if last is not None and stamp - last < PAUSED_TILE_REFRESH_S:
            return
        self._tile_kept[pid] = stamp
        await self._tile(printer, "update", now=stamp)

    async def notify_alert(self, printer: dict[str, Any], alert: dict[str, Any]) -> bool:
        """A new alert from the printer's driver, as opposed to a state transition.

        Reached from `announce_conditions` for a connection condition. Still callable on its own for a
        one-off driver alert, and still used that way by the tests.

        RETURNS WHETHER THE NEWS CAN BE CONSIDERED DELIVERED, because `announce_conditions` has to
        know: a condition is marked told BEFORE the send is attempted, so without an answer here a
        transient APNs error -- or no device registered at the instant the hold expired -- lost the
        outage for good. True also for a push the CUSTOMER switched off: his setting is not a failure
        and must not make the hub retry for ever.
        """
        event = event_for_alert(alert)
        if not self.state.push_allowed(event):
            return True
        pid = str(printer.get("id") or "")
        aid = str(alert.get("id") or "")
        claim = self._claim_error(printer) if event == "print_error" else None
        if event == "print_error" and claim is None:
            return True             # this job has had its one error alert; "delivered" so the caller does not retry
        try:
            sent = await self.sender.send(
                event=event, title=str(printer.get("name") or "Printer"),
                body=str(alert.get("text") or ""),
                # The app de-dupes its own locally raised banner against this id, so a push and a
                # local notification for the same alert cannot both arrive.
                data={"printerId": pid, "event": event, "alert_id": f"{pid}|{aid}"},
                collapse_id=f"{pid}:{aid}", category=category_for(printer, event, aid))
        except PushError as e:
            if claim:
                self._release_error(claim)
            self._failed(event, e.reason)
            return False
        self._account(event, sent)
        # DELIVERED IF ONE PHONE GOT IT, or if the only thing that stopped it was tokens Apple says
        # are gone -- there is nobody left behind those and `PushSender` has already forgotten them,
        # so retrying would be a loop rather than a notification.
        #
        # NOT "any 410", WHICH WAS THE FIRST CUT AND WAS WRONG: with one stale phone and one live phone whose
        # send failed transiently, the stale one's 410 would have counted the outage as delivered and lost
        # it. Raised by review.
        if any(getattr(x, "ok", False) for x in sent):
            return True
        return bool(sent) and all(getattr(x, "dropped", False) or getattr(x, "status", None) == 410
                                  for x in sent)

    async def announce_shutdown(self, printer: dict[str, Any], incident: dict[str, Any]) -> bool:
        """THE URGENT ONE (shutdown_incident.py, RCA): the printer stopped itself mid-print and its heaters are off.

        Sent at the TIME-SENSITIVE interruption level, never as the ordinary passive "print failed" the same moment
        produces (the recorder holds that one back for a printer with an open incident). The words are the incident's,
        the same ones the Needs-you card shows. It rides the `print_error` event, so the customer's own switch for
        failed-print pushes still governs it, and a setting he made is not a failure. Returns whether it can be
        considered delivered; a switched-off event counts as delivered, exactly like `notify_alert`."""
        event = "print_error"
        if not self.state.push_allowed(event):
            return True
        pid = str(printer.get("id") or incident.get("printer") or "")
        claim = self._claim_error({**printer, "id": pid})
        if claim is None:
            return True
        try:
            sent = await self.sender.send(event=event, title=str(incident.get("title") or "Printer stopped"),
                                          body=str(incident.get("body") or ""),
                                          data={"printerId": pid, "event": event, "incident": "printer_shutdown"},
                                          collapse_id=f"{pid}:shutdown", interruption_level="time-sensitive")
        except PushError as e:
            self._release_error(claim)
            self._failed(event, e.reason)
            return False
        self._account(event, sent)
        if any(getattr(x, "ok", False) for x in sent):
            return True
        return bool(sent) and all(getattr(x, "dropped", False) or getattr(x, "status", None) == 410 for x in sent)

    async def announce_note(self, printer: dict[str, Any], title: str, body: str) -> bool:
        """The AUTO-RECOVERY OUTCOME ("could not be restarted, the bed is cooling" / "restarted, bed back at 55 C").

        NEW INFORMATION, so it is its own event (`printer_recovery`) and is NEVER checked against the job's one `print_error`
        alert (`_claim_error`): the shutdown push and this note both rode `print_error` and read the same on the phone, which
        was the real bug; hiding the note would have hidden that the bed was cooling. His "print errors" switch still governs
        it (`state.EVENT_TO_PREF`). Ordinary level: the urgent one was already sent."""
        import zlib
        event = RECOVERY_EVENT
        if not self.state.push_allowed(event):
            return True
        pid = str(printer.get("id") or "")
        try:
            sent = await self.sender.send(event=event, title=title, body=body,
                                          data={"printerId": pid, "event": event, "incident": "printer_shutdown_followup"},
                                          collapse_id=f"{pid}:recovery-{zlib.crc32(title.encode()):08x}")
        except PushError as e:
            self._failed(event, e.reason)
            return False
        self._account(event, sent)
        return any(getattr(x, "ok", False) for x in sent)

    # ---- the lock-screen tile -------------------------------------------------------------------
    async def _reconcile_card(self, printer: dict[str, Any], *, now: float | None = None) -> None:
        """THE CARD MUST NEVER SAY A STATE THE PRINTER HAS LEFT, WHOEVER FAILED TO NOTICE IT LEAVE.

        The recorder pushes on the EDGE of a state change, which is the fast path and stays. But an edge is a thing
        you can miss -- a hub restart forgets the previous tick, a worker thread drops a callback (it did)
        -- and a card is only ever corrected by a push. So this compares the LEVEL: what the last card said about this
        printer against what the printer says now, every tick, and pushes when they differ. Two things it covers that
        the edges do not:

        * **The printer going offline mid-print.** Nothing pushed a card for it at all: an offline printer is not
          "running", so it simply fell off the tile, or the tile kept its last row for ever. After
          `OFFLINE_CARD_GRACE_S` its row now reads Offline with the print's last known figures and no finish time.
        * **The printer coming BACK.** The card said Offline; the printer says Printing; push. (A paused card is the
          keeper's, above, and a finish is the recorder's terminal event; neither is repeated here.)

        Silent by construction, like every non-ending push here. `now` is for the tests.
        """
        import copy
        import time as _time
        pid = str(printer.get("id") or "")
        stamp = now if now is not None else _time.time()
        st = str(printer.get("state") or "")
        if _is_running(printer):
            self._last_running[pid] = copy.deepcopy(printer)
            self._offline_since.pop(pid, None)
            self._lost_shown.discard(pid)
            # PRINTING ONLY: a paused card has the keeper, which pushes on first sight and on its own timer (and
            # forgets it was keeping the card the moment the printer goes offline, so a paused printer that comes
            # back paused is pushed by it too). If this fired for "Paused" as well, a pause missed by the recorder
            # would be pushed twice in one tick.
            said = self._tile_label.get(pid)
            if st == "printing" and said is not None and said != state_label(printer):
                await self._tile(printer, "update", now=stamp)
            return
        if st == "offline" or printer.get("online") is False:
            last = self._last_running.get(pid)
            if last is None or pid in self._lost_shown:
                return          # nothing was running to lose track of, or the card already says so
            since = self._offline_since.setdefault(pid, stamp)
            if stamp - since < OFFLINE_CARD_GRACE_S:
                return
            self._lost_shown.add(pid)
            # The row is the print as it last stood, labelled Offline: `_is_running` is false for this copy, so it is
            # not counted as running, and `_snapshot` drops its finish time because it carries an outcome.
            await self._tile({**last, "state": "offline"}, EVENT_LOST, now=stamp)
            return
        # Reachable and not running: it finished, failed, was cancelled or went idle. The recorder's terminal event
        # owns the card for the first three. All that is left to do here is to stop remembering, and to take a
        # "Lost track" row off a tile that is still showing other prints.
        self._offline_since.pop(pid, None)
        last = self._last_running.pop(pid, None)
        if pid in self._lost_shown:
            self._lost_shown.discard(pid)
            if last is not None and self._printers is not None:
                try:
                    others = [q for q in await self._printers() if _is_running(q)]
                except Exception:
                    log.exception("could not read the printers to clear %s's Offline row", pid)
                    return
                if others:
                    await self._tile(others[0], "update", now=stamp)

    async def _retire_expiring_cards(self, *, now: float | None = None) -> None:
        """End and dismiss every lock-screen card about to reach iOS's eight-hour limit. See `CARD_RETIRE_AFTER_S`.

        Fleet-wide, though `announce_conditions` calls it once per printer per tick: it is throttled to one walk
        per `CARD_RETIRE_CHECK_EVERY_S`. The token is forgotten once Apple accepted the end (or said it was
        already gone); any other failure keeps it so the next walk tries again. Silent: no alert is attached.

        The same walk tends the CHANNEL cards (`_tend_channel_cards`): retire on the hub's own clock, restart a card
        that never reported in, retry a start that reached no phone, and delete finished channels at Apple."""
        import time as _time
        stamp = now if now is not None else _time.time()
        if stamp - self._retire_checked_at < CARD_RETIRE_CHECK_EVERY_S:
            return
        self._retire_checked_at = stamp
        try:
            async with self._card_lock:
                await self._tend_channel_cards(stamp)
        except Exception:      # noqa: BLE001 - the token cards below must still be retired
            log.exception("could not tend the lock-screen channel cards")
        due = self.state.activities_older_than(CARD_RETIRE_AFTER_S, now=stamp)
        if not due:
            return
        printers: list[dict[str, Any]] = []
        if self._printers is not None:
            try:
                printers = await self._printers()
            except Exception:
                log.exception("could not read the printers for the retiring card's last content; sending it empty")
        # The content barely matters (the card is dismissed at once) but it must decode in the app, and it should
        # never claim more than the printers say now.
        state = fleet_content_state(printers, now=stamp)
        retired_fleet = False
        for rec in due:
            token = str(rec.get("token") or "")
            if not token:
                continue
            try:
                sent = await self.sender.send_live_activity(activity_token=token, content_state=state, ending=True,
                                                            stale_after_s=None, dismiss_after_s=0, alert=None)
            except PushError as e:
                self._failed("liveactivity:retire", e.reason, kind="live_activity")
                continue
            self._account("liveactivity:retire", [sent], kind="live_activity")
            if getattr(sent, "ok", False) or getattr(sent, "dropped", False):
                self.state.drop_activity(token)
                retired_fleet = retired_fleet or rec.get("printer_id") == self.state.FLEET_ACTIVITY_ID
                log.info("retired the lock-screen card for %s after %.1f h, before iOS's 8-hour limit froze it",
                         rec.get("printer_id"), (stamp - float(rec.get("started_ts") or stamp)) / 3600)
        if retired_fleet and self._printers is not None:
            # A LONG PRINT KEEPS A CARD. The card was retired on its age, not because the print ended; if anything is
            # still running, start a fresh one now (the old one is gone, so this is still one card).
            await self.start_card("retired", printers=printers, now=stamp)

    # ---- the channel card (see `CHANNEL_CARD_CONFIRM_S`) -------------------------------------------------
    def _env_of(self, rec: dict[str, Any]) -> str:
        env = rec.get("apns_environment")
        if env in ("production", "sandbox"):
            return str(env)
        return "sandbox" if getattr(self.sender, "sandbox", False) else "production"

    def _env_reports(self, env: str) -> bool:
        """Does a phone in this environment run an app that confirms its channel card? See `CHANNEL_CARD_CONFIRM_S`."""
        return any(self._env_of(t) == env and t.get("reports_channel_cards") for t in self.state.start_tokens())

    async def _read_printers(self, why: str) -> list[dict[str, Any]] | None:
        if self._printers is None:
            return None
        try:
            return await self._printers()
        except Exception:
            log.exception("could not read the printers (%s)", why)
            return None

    async def channel_for_app(self, env: str, *, now: float | None = None) -> str | None:
        """The channel a card the APP starts should listen on: the current one, opened if there is none.
        None when channels are not available (the app then starts a token card, as before)."""
        import time as _time
        stamp = now if now is not None else _time.time()
        return self.state.channel_current(env) or await self._new_channel(env, stamp)

    async def _new_channel(self, env: str, stamp: float) -> str | None:
        """Open a fresh channel for the next card, or None if Apple refused recently (tokens are used instead)."""
        failed = self.state.channel_failed(env)
        if failed and stamp - float(failed.get("ts") or 0) < CHANNEL_RETRY_AFTER_FAIL_S:
            return None
        create = getattr(self.sender, "create_channel", None)
        if not callable(create):
            return None
        try:
            channel = await create(env)
        except PushError as e:
            self.state.mark_channel_failed(env, e.reason, now=stamp)
            log.warning("could not open a broadcast channel for the lock-screen card (%s, %s); using the card's own "
                        "token instead, which needs the app to report it. %s", env, e.reason, e.fix)
            return None
        self.state.set_channel_current(env, channel, now=stamp)
        log.info("opened a lock-screen broadcast channel %s (%s)", short_id(channel), env)
        return channel

    async def _end_channel(self, env: str, channel: str, printers: list[dict[str, Any]], stamp: float, *,
                           event: str = "liveactivity:retire", dismiss_after_s: int = 0,
                           alert: tuple[str, str] | None = None) -> bool:
        """End every card listening on `channel`. True when nothing can still be listening (Apple accepted the end,
        or says the channel is gone); then the channel is retired. False on any other failure: the caller must not
        start another card, or there could be two."""
        try:
            sent = await self.sender.broadcast_live_activity(
                channel_id=channel, environment=env, content_state=fleet_content_state(printers, now=stamp),
                ending=True, stale_after_s=None, dismiss_after_s=dismiss_after_s, alert=alert)
        except PushError as e:
            self._failed(event, e.reason, kind="live_activity")
            return False
        if sent.ok:
            self.state.record_push_sent(event, recipients=1, statuses=[200], kind="live_activity")
        elif not sent.dropped:
            self._failed(event, sent.detail, kind="live_activity")
            return False
        self.state.retire_channel(env, channel, now=stamp)
        return True

    async def _tend_channel_cards(self, stamp: float) -> None:
        cards = self.state.channel_cards()
        for env, card in cards.items():
            age = stamp - float(card.get("started_ts") or stamp)
            retire = age >= CARD_RETIRE_AFTER_S
            recover = (not retire and card.get("by") == "hub" and not card.get("confirmed")
                       and not card.get("recovered") and age >= CHANNEL_CARD_CONFIRM_S and self._env_reports(env))
            if not (retire or recover):
                continue
            printers = await self._read_printers("tending the lock-screen card")
            if printers is None:
                continue
            if any(_is_running(p) for p in printers):
                if recover:
                    log.info("the lock-screen card started %.0f min ago never reported in; starting it again",
                             age / 60)
                if retire:
                    log.info("retiring the lock-screen card after %.1f h, before iOS's 8-hour limit freezes it",
                             age / 3600)
                await self._start_card("retired" if retire else "recovery", printers=printers, now=stamp,
                                       replace_envs={env}, recovered=recover)
            elif retire and await self._end_channel(env, str(card["channel"]), printers, stamp):
                self.state.clear_channel_card(env)
                log.info("retired the lock-screen card after %.1f h; nothing is running", age / 3600)
        for env, at in list(self._channel_retry_at.items()):
            if stamp < at or env in cards:
                continue
            self._channel_retry_at.pop(env, None)
            printers = await self._read_printers("retrying the lock-screen card")
            if printers is not None:
                await self._start_card("retry", printers=printers, now=stamp, replace_envs={env})
        delete = getattr(self.sender, "delete_channel", None)
        if callable(delete):
            for env, channel in self.state.channels_to_delete(CHANNEL_DELETE_AFTER_S, now=stamp):
                if await delete(env, channel):
                    self.state.forget_channel(env, channel)

    async def start_card(self, reason: str, *, printers: list[dict[str, Any]] | None = None,
                         now: float | None = None, replace_envs: set[str] | None = None,
                         recovered: bool = False) -> bool:
        """See `_start_card`. Serialised by `_card_lock`, so two starts can never both see "no card"."""
        async with self._card_lock:
            return await self._start_card(reason, printers=printers, now=now, replace_envs=replace_envs,
                                          recovered=recovered)

    async def _start_card(self, reason: str, *, printers: list[dict[str, Any]] | None = None,
                          now: float | None = None, replace_envs: set[str] | None = None,
                          recovered: bool = False) -> bool:
        """START the fleet card from the hub (push-to-start), if and only if one is needed. True if a start went.

        Nothing is sent when: a fleet card TOKEN is registered (a card an older app started; it gets updates
        instead); no phone has posted a push-to-start token (logged once); or NOTHING IS RUNNING when this runs --
        the printers are re-read here, not taken from the event, so a print that finished or was cancelled in between
        gets no card. The rows are built from the printers' live state, so the card is about the CURRENT job of each
        printer and nothing else; its buttons act on the printer, through the hub's own state-checked route.

        PER APNs ENVIRONMENT, ON A CHANNEL when one can be opened: a phone environment that already has a channel
        card is left alone unless it is in `replace_envs`, in which case its card is ENDED first and only then is
        the new one started (never two cards). Where no channel can be opened the old token route runs, with its
        `CARD_START_PENDING_S` window."""
        import time as _time
        stamp = now if now is not None else _time.time()
        if self.state.activity_tokens(self.state.FLEET_ACTIVITY_ID):
            return False
        tokens = self.state.start_tokens()
        if not tokens:
            if not self._no_start_token_said:
                self._no_start_token_said = True
                log.info("no phone has given the hub a push-to-start token yet, so a new print's lock-screen card "
                         "starts only when the app is opened (%s)", reason)
            return False
        if printers is None:
            if self._printers is None:
                return False
            try:
                printers = await self._printers()
            except Exception:
                log.exception("could not read the printers, so no lock-screen card was started (%s)", reason)
                return False
        running = [p for p in printers if _is_running(p)]
        if not running:
            return False
        state = fleet_content_state(printers, now=stamp)
        lead = sorted(running, key=lambda p: (_finish_ts(p) is None, _finish_ts(p) or 0.0, str(p.get("id") or "")))[0]
        title, body = words(lead, "print_started") if reason == "print_started" else (
            str(lead.get("name") or "Printer"), f"{(lead.get('job') or {}).get('file') or 'Your print'} is still printing.")
        by_env: dict[str, list[dict[str, Any]]] = {}
        for rec in tokens:
            by_env.setdefault(self._env_of(rec), []).append(rec)
        went = False
        by_token: list[dict[str, Any]] = []
        for env, recs in by_env.items():
            if replace_envs is not None and env not in replace_envs:
                continue
            card = self.state.channel_card(env)
            if card is not None and (replace_envs is None or env not in replace_envs):
                continue           # a card is already listening; it gets updates instead
            # END WHATEVER MAY BE LISTENING BEFORE STARTING. The recorded card, or -- with none recorded -- the current
            # channel, on which an app may have started a card it never managed to report.
            old = str(card["channel"]) if card else self.state.channel_current(env)
            if old and not await self._end_channel(env, old, printers, stamp):
                if card:
                    continue       # it may still be on the lock screen: a second card is worse than a late one
            if card:
                self.state.clear_channel_card(env)
            channel = await self._new_channel(env, stamp)
            if channel is None:
                by_token.extend(recs)
                continue
            ok = False
            for rec in recs:
                try:
                    sent = await self.sender.start_live_activity(
                        start_token=str(rec["token"]), apns_environment=rec.get("apns_environment"),
                        attributes_type=ATTRIBUTES_TYPE, attributes=dict(FLEET_ATTRIBUTES),
                        # `channelId` tells the app which channel this card listens on, so it can confirm it.
                        content_state={**state, "channelId": channel}, stale_after_s=STALE_AFTER_S,
                        alert=(title, body), channel_id=channel)
                except PushError as e:
                    self._failed("liveactivity:start", e.reason, kind="live_activity")
                    continue
                self._account("liveactivity:start", [sent], kind="live_activity")
                ok = ok or bool(getattr(sent, "ok", False))
            if ok:
                self.state.set_channel_card(env, channel, started_ts=stamp, by="hub", recovered=recovered)
                self._channel_retry_at.pop(env, None)
                log.info("asked the phone to start a lock-screen card on channel %s (%s, %d running)",
                         short_id(channel), reason, len(running))
            else:
                # Nothing reached a phone: no card to wait for. Tried again on a later walk, not on every tick.
                self.state.retire_channel(env, channel, now=stamp)
                self._channel_retry_at[env] = stamp + CHANNEL_START_RETRY_S
            went = went or ok
        if by_token:
            went = await self._start_by_token(by_token, reason, state, title, body, len(running), stamp) or went
        return went

    async def _start_by_token(self, recs: list[dict[str, Any]], reason: str, state: dict[str, Any], title: str,
                              body: str, running: int, stamp: float) -> bool:
        """The pre-channel route: the new card's update token must come back through the app. One start, then
        nothing more until the token arrives or `CARD_START_PENDING_S` passes (see that constant)."""
        pending = self.state.start_pending_since()
        if pending is not None and 0 <= stamp - pending < CARD_START_PENDING_S:
            return False
        self.state.mark_start_sent(now=stamp)
        went = False
        for rec in recs:
            try:
                sent = await self.sender.start_live_activity(
                    start_token=str(rec["token"]), apns_environment=rec.get("apns_environment"),
                    attributes_type=ATTRIBUTES_TYPE, attributes=dict(FLEET_ATTRIBUTES),
                    content_state=state, stale_after_s=STALE_AFTER_S, alert=(title, body))
            except PushError as e:
                self._failed("liveactivity:start", e.reason, kind="live_activity")
                continue
            self._account("liveactivity:start", [sent], kind="live_activity")
            went = went or bool(getattr(sent, "ok", False))
        if not went:
            # Nothing reached a phone, so there is no card to wait for: the next print start (or retire) may try again.
            self.state.clear_start_pending()
        else:
            log.info("asked the phone to start a lock-screen card (%s, %d running)", reason, running)
        return went

    @staticmethod
    def _progress_key(printer: dict[str, Any]) -> tuple[int, Any]:
        job = printer.get("job") or {}
        raw = job.get("progress")
        pct = round(float(raw) * 100) if isinstance(raw, (int, float)) and not isinstance(raw, bool) else -1
        return (pct, job.get("layer"))

    async def _refresh_progress_card(self, printer: dict[str, Any], *, now: float | None = None) -> None:
        """Keep a RUNNING print's card current: push when its percent or layer moved, at most once per
        `PROGRESS_REFRESH_MIN_GAP_S` across the fleet. Silent by construction (`_send_tile` attaches an alert
        only to an ending push). See the constant for the rate argument."""
        import time as _time
        pid = str(printer.get("id") or "")
        if str(printer.get("state") or "") != "printing" or not printer.get("job"):
            self._progress_seen.pop(pid, None)
            return
        key = self._progress_key(printer)
        seen = self._progress_seen.get(pid)
        if seen is None:
            self._progress_seen[pid] = key       # first sight: nothing to compare with, and nothing to announce
            return
        stamp = now if now is not None else _time.time()
        if key == seen or stamp - self._last_tile_at < PROGRESS_REFRESH_MIN_GAP_S:
            return
        await self._tile(printer, "update", now=stamp)

    async def _tile(self, printer: dict[str, Any], event: str, *, now: float | None = None) -> None:
        """Updates whichever tile the app is running: the fleet one, or this printer's own.

        BOTH ARE TRIED, and that is not belt-and-braces. The shape is the app's choice, a phone
        upgrading mid-print can briefly have a token of each kind, and a token for a shape the app
        is no longer using simply has no activity behind it -- Apple answers 410 and `_account`
        already forgets it. Sending to the registered tokens and letting Apple say which are dead is
        how this registry has always worked.
        """
        pid = str(printer.get("id") or "")
        ending = event in TERMINAL_EVENTS
        self._tile_label[pid] = state_label(printer)
        import time as _time
        self._last_tile_at = now if now is not None else _time.time()
        if str(printer.get("state") or "") == "printing":
            self._progress_seen[pid] = self._progress_key(printer)
        title, body = words(printer, event)

        stamp = self._last_tile_at
        urgent = stamp - self._last_urgent_tile_at >= URGENT_TILE_EVERY_S
        fleet_state, fleet_ending = await self._fleet_state(printer, event)
        sent_any = await self._send_tile(self.state.activity_tokens(self.state.FLEET_ACTIVITY_ID),
                                         fleet_state, event, fleet_ending, title, body, urgent=urgent)
        sent_any = await self._send_channel_tile(fleet_state, event, fleet_ending, title, body, urgent=urgent,
                                                 now=stamp) or sent_any
        sent_any = await self._send_tile(self.state.activity_tokens(pid),
                                         content_state(printer, event if (ending or event == EVENT_LOST) else "update"),
                                         event, ending, title, body, urgent=urgent) or sent_any
        if urgent and sent_any:
            self._last_urgent_tile_at = stamp

    async def _send_channel_tile(self, state: dict[str, Any] | None, event: str, ending: bool, title: str,
                                 body: str, *, urgent: bool, now: float) -> bool:
        """The fleet payload to every CHANNEL card (one per APNs environment). True if Apple accepted one.

        An ending push ends the card for good, so its channel is retired with it; a channel Apple says is gone takes
        its card record with it (nothing can reach that card again, and the next start opens a new channel)."""
        if state is None:
            return False
        accepted = False
        for env, card in self.state.channel_cards().items():
            channel = str(card["channel"])
            try:
                sent = await self.sender.broadcast_live_activity(
                    channel_id=channel, environment=env, content_state={**state, "channelId": channel}, ending=ending,
                    stale_after_s=None if ending else STALE_AFTER_S,
                    dismiss_after_s=LINGER_AFTER_S if ending else None,
                    alert=(title, body) if ending else None, urgent=urgent)
            except PushError as e:
                self._failed(f"liveactivity:{event}", e.reason, kind="live_activity")
                continue
            if sent.ok:
                accepted = True
                self.state.record_push_sent(f"liveactivity:{event}", recipients=1, statuses=[200],
                                            kind="live_activity")
            elif not sent.dropped:
                self._failed(f"liveactivity:{event}", sent.detail, kind="live_activity")
                continue
            if ending or sent.dropped:
                self.state.clear_channel_card(env)
                self.state.retire_channel(env, channel, now=now)
        return accepted

    async def _fleet_state(self, printer: dict[str, Any],
                           event: str) -> tuple[dict[str, Any] | None, bool]:
        """The fleet payload and whether this push ENDS the tile.

        A FINISH IS NOT THE END OF A FLEET TILE UNLESS IT WAS THE LAST PRINT, and that distinction
        is the whole reason this returns the flag rather than reusing the caller's. A `perPrint`
        activity is about one print, so that print finishing ends it. A fleet activity is about all
        of them: ending it on the first finish would take two still-running prints off his lock
        screen, and `_send_tile` would drop the push token with them -- so the tile could not come
        back without the app being opened.

        NONE IS NEVER SENT AS A ONE-PRINT FALLBACK. A single print pushed to a fleet tile replaces
        every row with one row, which is the bug this whole change exists to fix -- and it would do
        it only with the app closed. Better a tile that misses one update and says so in the log
        (its figures are an absolute clock time, so it is late rather than wrong) than a tile that
        confidently shows one of three prints.
        """
        if self._printers is None:
            log.warning("no printer source, so the fleet tile was not updated for %r on %s",
                        event, printer.get("id"))
            return None, False
        try:
            printers = await self._printers()
        except Exception:
            log.exception("could not read the printers, so the fleet tile was not updated for %r", event)
            return None, False
        state = fleet_content_state(printers, lead=printer, event=event)
        for q in printers:             # the one card carries every printer's current figures
            if str(q.get("state") or "") == "printing" and q.get("job"):
                self._progress_seen[str(q.get("id") or "")] = self._progress_key(q)
        others_running = any(_is_running(p) and str(p.get("id") or "") != str(printer.get("id") or "")
                             for p in printers)
        return state, (event in TERMINAL_EVENTS and not others_running)

    async def _send_tile(self, tokens: list[str], state: dict[str, Any] | None, event: str,
                         ending: bool, title: str, body: str, *, urgent: bool = False) -> bool:
        """True if Apple accepted at least one."""
        if not tokens or state is None:
            # NOT a failure. There is simply no Live Activity of this shape: the customer may have
            # switched them off, or the print began before the app ever ran.
            return False
        accepted = False
        for token in tokens:
            try:
                sent = await self.sender.send_live_activity(
                    activity_token=token, content_state=state, ending=ending,
                    # PASSED, NEVER DEFAULTED. Point 2 of the module docstring.
                    stale_after_s=None if ending else STALE_AFTER_S,
                    dismiss_after_s=LINGER_AFTER_S if ending else None,
                    # A terminal card is worth a banner of its own; a progress update is not.
                    alert=(title, body) if ending else None,
                    **({"urgent": True} if urgent and not ending else {}))
            except PushError as e:
                self._failed(f"liveactivity:{event}", e.reason)
                continue
            self._account(f"liveactivity:{event}", [sent], kind="live_activity")
            accepted = accepted or bool(getattr(sent, "ok", False))
            if ending:
                # The token dies with the activity, so keeping it guarantees a 410 next time.
                self.state.drop_activity(token)
        return accepted

    # ---- never lose an alert silently -----------------------------------------------------------
    def _account(self, event: str, sent: list[Any], kind: str = "alert") -> None:
        """A delivery is recorded as a delivery and NOTHING ELSE IS.

        `PushSender.send` returns one result per device INCLUDING failures, and an empty list means
        there was nobody to send to. Both are recorded here, because the return value is gone the
        moment this coroutine ends and "it was lost somewhere" is not an answer.
        """
        if not sent:
            reason = self.sender.missing_reason() or "there was nowhere to send it"
            log.warning("%r reached nobody: %s", event, reason)
            self.state.record_push_failure("no_recipients", reason, event=event)
            if kind == "alert":
                self.state.record_push_outcome(False, reason, event)
            return
        delivered = [s for s in sent if getattr(s, "ok", False)]
        if delivered:
            # WRITTEN DOWN, because before this nothing recorded a push that went and a 4.59-hour
            # silence could not be explained. `HubState.record_push_sent` carries the argument, and
            # the warning that an APNs 200 means ACCEPTED and never DISPLAYED.
            self.state.record_push_sent(event, recipients=len(delivered),
                                        statuses=[getattr(s, "status", None) for s in delivered],
                                        kind=kind)
            if kind == "alert":
                self.state.record_push_outcome(True)
        told_nobody = True
        for s in sent:
            if getattr(s, "ok", False):
                continue
            # A token Apple says is gone is NOT a lost alert: there is no longer anyone to deliver
            # to, and `PushSender` has already dropped it (`Sent.dropped`). Anything else is real.
            if getattr(s, "dropped", False) or getattr(s, "status", None) == 410:
                log.info("a phone is no longer registered; it has been forgotten")
                continue
            detail = str(getattr(s, "detail", "") or getattr(s, "status", "") or "unknown")
            told_nobody = False
            self._failed(event, detail, kind=kind, outcome=not delivered)
        if kind == "alert" and not delivered and told_nobody:
            # Every token was one Apple says is gone, and they are forgotten now: nobody is left to tell.
            self.state.record_push_outcome(
                False, "No phone has registered for notifications yet, so there is nowhere to send one.", event)

    def _failed(self, event: str, detail: str, kind: str = "alert", *, outcome: bool = True) -> None:
        """`outcome=False` is for ONE device failing while another received it: logged and ledgered, but it must
        not turn the customer-facing notice on, because he was told."""
        if outcome:
            log.error("push NOT delivered for %s: %s", event, detail)
        else:
            # ANOTHER PHONE GOT IT. Saying "NOT delivered" here is what made the hub's log claim that a finished
            # print reached nobody when `push_sent` shows it was accepted for his live phone.
            log.warning("push for %s failed on one phone but was delivered to another: %s", event, detail)
        self.state.record_push_failure(kind, detail, event=event)
        if kind == "alert" and outcome:
            self.state.record_push_outcome(False, detail, event)

    # ---- for the producers that send on their own (the recorder's print-finished buzz) ----------
    def account_send(self, event: str, sent: list[Any]) -> None:
        """Record what `PushSender.send` returned. **Exists because the print-finished buzz threw it away.**

        `Recorder._send_ask_pushes` called `send()` and discarded the list, so a finish that reached nobody left
        one WARNING in a log and nothing in `push_failures`, `push_sent` or `/health`: for days every print
        finish failed and every status surface said all was well. A push the customer switched off returns
        `[]` and is not a failure."""
        if not sent and self.sender.missing_reason() is None:
            return
        self._account(event, sent)

    def account_error(self, event: str, reason: str) -> None:
        """A send that raised (no Apple key, no HTTP/2 library): the same trouble, reported the same way."""
        self._failed(event, reason)

    # ---- what /health says ----------------------------------------------------------------------
    def health(self) -> dict[str, Any]:
        """Says plainly whether pushes can be sent, and never quotes anything secret."""
        reason = self.sender.missing_reason()
        fails = self.state.push_failures()
        sends = self.state.pushes_sent()
        return {"configured": reason is None,
                "devices": len(self.state.devices()),
                # ACCEPTED BY APPLE, NOT SEEN BY HIM. See `HubState.record_push_sent`.
                "recent_sends": len(sends),
                "last_send": sends[-1] if sends else None,
                "live_activities": len(self.state.activities()),
                "recent_failures": len(fails),
                "last_failure": fails[-1] if fails else None,
                "detail": reason or "ready"}
