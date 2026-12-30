"""A PRINTER THAT STOPS ITSELF MID-PRINT IS AN EMERGENCY WITH A CLOCK ON IT, NOT A "PRINT FAILED".

WHY THIS FILE EXISTS. At 21:27 the SV08 Max's controller board
shut Klipper down ("Move queue overflow") at layer 43 of 109. Klipper switches every heater off when it does that, so the bed
starts cooling at once and the parts let go in about fifteen minutes. The hub pushed an ordinary "stopped this print / the printer
reported it as failed" at 21:27:08, Apple accepted it, and the user did not understand that the print was still saveable for a
quarter of an hour. The print was lost.

WHAT THIS DOES, in the order it happens:

1. `observe` is called by the recorder for every printer every tick. A Klipper printer (SV08, U1) that goes to
   `webhooks.state` shutdown/error while it was printing or paused, or a Bambu that was printing and stops with a fault,
   opens ONE incident. (A print that fails with Klipper still READY is an ordinary failed print and is not this.)
2. The incident carries the plain-English message, which is also the Needs-you card's text (`alerts_for`) and the push
   and email body. One wording, three places, so they cannot disagree.
3. `evidence` is saved on its own task: klippy.log (Moonraker's logs root), the G-code console and the print state,
   under `<data dir>/incidents/<printer>-<timestamp>/`. An RCA must never depend on /tmp again.
4. If the person later approves a restart (the executor's ordinary 428 card, since FIRMWARE_RESTART always needs one),
   `note_command` hears about it and `advance` sets the bed back to the print's bed temperature once Klipper is
   READY. It never restarts anything itself and never moves anything: the only thing it can send is one bed target,
   through the same executor every other command uses.

WHAT HAPPENS WHEN THE PRINTER REFUSES OR CANNOT BE REACHED (the question the review missed):
* The evidence copy is read-only GETs. A printer on hold (`printer_hold`) is still read; one that is unreachable
  leaves the failure written into incident.json and is never retried forever.
* The reheat waits at most `REHEAT_WAIT_S` for Klipper to be ready, tries at most `REHEAT_TRIES` times, `REHEAT_RETRY_S`
  apart, and then GIVES UP AND SAYS SO. A held printer is waited on and never sent anything. A refused or unreachable
  one is counted. Nothing is ever sent without bound, which is exactly the defect of the 267 sends that night.
* Every send goes through the executor (kill switch, state check, audit), and a reheat only goes to a printer whose
  state is `idle`: if someone started something else in the meantime the reheat is cancelled, not forced.

AUTOMATIC RECOVERY (widened): a Klipper printer that shuts down mid-print, OR while the hub is holding its bed warm (a bed set by
hand under the `bed_hold` opt-in, or the hold after an earlier recovery), is restarted by the hub itself and its bed set back,
with the nozzle left cold. See the AUTOMATIC RECOVERY block below for what it does and every case in which it does not. That one
FIRMWARE_RESTART is the only command this file sends without a person's approval, and it goes through
`executor.auto_recovery_restart`, which no HTTP request can reach.

THREAT MODEL, stated so it is not reviewed against one it never claimed (the review bar): this defends against an
accident, such as a missed notification or a stale restart. It is not built to resist someone forging the record.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable

from . import paths
from .alert_state import NOT_STARTED_LEAD

log = logging.getLogger("printerpilot.incidents")

ACTIVE = ("printing", "paused")
#: The alert ids Moonraker's driver raises when Klipper itself has stopped (`parse_status`).
KLIPPY_ALERT_IDS = ("klippy-shutdown", "klippy-error")
#: The hub's own alert id, and the `kind` the app keys the "Restart and reheat the bed" button on.
ALERT_ID = "printer-shutdown"
ALERT_KIND = "printer_shutdown"
# "RESTARTED FOR YOU" STAYS UNTIL HE DISMISSES IT. The automatic recovery (the printer safety rules, AUTOMATIC RECOVERY) must
# tell him it happened and that the bed is being held. The incident closes the moment Klipper is ready again, so a card
# tied to the open incident vanished within seconds and the app just read "Ready". The notice is its own record instead:
# one per recovery (`auto-recovered-<detected epoch>`), saved with the holds, reported as an alert until he dismisses it
# (the alert lifecycle's Dismiss / Undo / bell) or the printer starts printing again.
NOTICE_PREFIX = "auto-recovered-"
NOTICE_KIND = "auto_restarted"
#: How long the heaters-off warning says the parts last. The RCA's measured window.
WINDOW_WORDS = "about 15 minutes"

#: Reheat limits. Generous enough for a firmware restart (it takes the SV08 about a minute), bounded so nothing
#: can be sent for ever.
REHEAT_WAIT_S = 5 * 60.0
REHEAT_TRIES = 3
REHEAT_RETRY_S = 20.0
#: A reheat is only armed while the incident is still OPEN (the printer still stopped) and recent. Found by the independent review
#: of an earlier change: an incident that closed because Klipper was restarted from Mainsail used to stay armable, so a FIRMWARE_RESTART approved
#: three days later set a bed target from a print that ended days ago. After this long the bed has been cold for ages, the parts are
#: off the plate, and heating an idle printer nobody is watching is not what "restart and reheat" meant.
REHEAT_MAX_AGE_S = 2 * 3600.0
#: Seconds. A restart the person approved still arms the reheat when the incident closed this recently: the restart
#: itself can close it (Klipper back before the executor reports the send), and that must not skip the bed.
RESTART_CLOSE_RACE_S = 30.0
#: The bed band the safety profile passes unasked on an idle printer. Outside it the target is never offered.
BED_MIN, BED_MAX = 40.0, 110.0
#: Evidence caps: a klippy.log is tens of MB. Past this it is cut, and the incident says so.
LOG_CAP_BYTES = 200 * 1024 * 1024
#: The folder ending, and how many are kept per printer, for prints that failed with Klipper still up.
FAILED_SUFFIX, FAILED_KEEP = "-failed-print", 10

# ---- AUTOMATIC RECOVERY ------------------------------------------------------------------------
# *"As soon as a print fails you should restart the printer and heat the bed. if that had happened automatically the bed would have
# been sitting at >60C the whole time."* The SV08 had shut down at 01:04 ("Exception in Hotend_fan"), every heater went off, and
# the half-printed shield sat on a 21 C bed until morning. And on the rate limit: *"if a failure happened some time ago and it
# happens again then restart and reheat the bed. fast regular failures are probably more dangerous than occasional ones."*
#
# A HELD BED COUNTS. At 07:02 the SV08 shut down ("Exception in Hotend_fan") while it was idle, holding a bed set by hand at 65 C
# under a half-printed shield, and the old rule here refused to restart a bed held by hand. The bed went cold until a person
# restarted it. So a printer a printer that shuts down while the hub is holding its bed warm, by hand (`bed_hold`) or after a
# recovery, is recovered exactly like a mid-print shutdown, back to the HELD target. An idle printer the hub is NOT holding is still
# never restarted.
#
# WHAT IT DOES, in order: save the evidence (state, file, position, layer, Z, klippy.log) -> FIRMWARE_RESTART through the
# executor's one sanctioned path -> once Klipper is READY, set the bed to the print's bed temperature (never under 50 C) (or the
# held target) -> leave the nozzle COLD (a hot nozzle sitting in the part melts it, and a hot nozzle re-tripped the fan fault) ->
# push to the app (not email) -> keep the bed there for days.
#
# WHAT IT NEVER DOES (each pinned by a mutation test): restart after a heater, thermistor or thermal fault (reheating a
# faulty heater is a fire risk) or after an emergency stop someone pressed; restart an idle printer whose bed it is not
# holding (an incident only opens from printing/paused, or from a printer it is holding warm); restart twice inside
# AUTO_RESTART_MIN_GAP_S (the second failure gives up and alerts); restart a held printer; touch a Bambu; move anything.
AUTO_RESTART_MIN_GAP_S = 15 * 60.0
#: The bed is never set under this, whatever the print used (the printer safety rules, the 50 C floor).
AUTO_BED_FLOOR = 50.0
#: The evidence is saved before the restart, but a printer that will not hand over klippy.log must not hold the bed cold.
EVIDENCE_WAIT_S = 60.0
#: Klipper's idle_timeout turns every heater off after its timeout (86400 s on the SV08). Re-sending the same bed target
#: resets that clock (klippy/extras/idle_timeout.py: a heater command syncs print time), so the hold re-asserts well
#: inside it. It never fights a person: a target that is no longer the held one ends the hold.
HOLD_REASSERT_S = 6 * 3600.0
HOLD_MAX_S = 10 * 24 * 3600.0
#: After a send, the printer's reported target may lag a tick or two; a mismatch inside this is not "a person changed it".
HOLD_SETTLE_S = 120.0
#: Lower-case substrings of Klipper's reason that rule automatic recovery OUT. A failed FAN ("Exception in heater_fan
#: hotend_fan") is not a heater fault even when the fan's name contains "heater": the fan's name is cut out before these are
#: matched (`auto_block_for_reason`). A dead hotend fan is safe to recover from because recovery leaves the nozzle cold.
NO_AUTO_HEATER = ("heater", "not heating", "thermistor", "adc out of range", "thermal", "verify_heater", "max_power",
                  "thermocouple", "max31",
                  "temperature")
#: "Shutdown due to webhooks request" is the emergency-stop button on the printer's own screen or web page.
NO_AUTO_ESTOP = ("m112", "webhooks request", "emergency stop", "emergency_stop", "estop")
#: Switch automatic recovery off without a rebuild: create this file in the hub's config dir.
AUTO_OFF_FILE = "printer_auto_recovery_off"
#: OPT-IN BED HOLD FOR A BED HEATED BY HAND. A file named after the printer id in this directory of the hub's config dir
#: (the same convention as `printer_hold`) makes the hub adopt and hold a bed target that a person set on that IDLE printer,
#: exactly as it holds one after an automatic recovery: re-sent inside idle_timeout, never under AUTO_BED_FLOOR, released
#: the moment the target changes or a print starts. Why: the SV08's bed was set to 65 C by hand to keep a half-printed part
#: stuck down for a week, and Klipper's idle_timeout would have switched it off after a day because nothing re-sent it. If
#: the printer shuts down while held, it is recovered automatically.
BED_HOLD_DIR = "bed_hold"


def auto_block_for_reason(klipper_text: str | None) -> str | None:
    """Why Klipper's own reason rules automatic recovery out, in words for the person, or None. Pure."""
    low = str(klipper_text or "").lower().strip()
    # The Moonraker driver's stand-in when Klipper gave no message is not a reason either.
    if not low or low.startswith("klipper is in an error state"):
        return "the printer did not say why it stopped"
    if any(k in low for k in NO_AUTO_ESTOP):
        return "it was an emergency stop, which someone may have pressed on purpose"
    # A fan's config name is not a heater fault: "Exception in heater_fan hotend_fan" is a dead fan, and recovery leaves
    # the nozzle cold, so the name is cut out before the heater words are looked for. Any OTHER heater word still blocks.
    low = _FAN_EXC_NAME.sub(" ", low)
    if any(k in low for k in NO_AUTO_HEATER):
        return "it was a heater or temperature-sensor fault, and reheating a faulty heater is a fire risk"
    return None


def auto_bed(value: Any) -> float | None:
    """The bed temperature automatic recovery sets: the print's own, raised to 50 C if lower. None if none is known."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if not v or v != v or v <= 0 or v > BED_MAX:
        return None
    return max(v, AUTO_BED_FLOOR)

#: Klipper's wording to ours. Substrings, lower case, first match wins. A reason that matches nothing is still said,
#: in Klipper's words, rather than hidden behind a generic sentence.
_PLAIN = (
    ("verify_heater", "a heater was not warming up the way it should, so it switched everything off"),
    ("move queue overflow", "its controller ran out of room for queued moves"),
    ("timer too close", "its controller could not keep up with the moves it was sent"),
    ("stepper too far in past", "a motor move reached its controller too late"),
    ("lost communication with mcu", "it lost contact with its controller board"),
    ("unable to connect", "it lost contact with its controller board"),
    ("mcu protocol error", "its controller board sent something it did not understand"),
    ("not heating at expected rate", "a heater was not warming up the way it should, so it switched everything off"),
    ("exceeded max_power", "a heater was drawing too much power"),
    ("adc out of range", "a temperature sensor gave a reading it could not trust"),
    ("thermistor", "a temperature sensor gave a reading it could not trust"),
    ("will exceed max_duration", "its own computer froze for a moment, so its main board switched everything off to be safe"),
    ("missed scheduling of next", "its own computer froze for a moment, so its main board switched everything off to be safe"),
    ("rescheduled timer in the past", "its controller could not keep up with the moves it was sent"),
    ("probe_eddy_current", "the bed scan failed, because the bed sensor gave a reading it could not use"),
    ("m112", "an emergency stop was triggered"),
    ("emergency stop", "an emergency stop was triggered"),
    ("webhooks request", "an emergency stop was triggered"),
    ("thermocouple", "a temperature sensor gave a reading it could not trust"),
)

#: Klipper reports a failed fan as "Exception in <fan name>". The fan's config name is jargon; what the user needs is which fan. Each
#: says what happened and why the printer stopped; FAN_NEXT says what to do. The hotend fan is the one that has actually stopped the
#: SV08 Max (26 and).
_FAN_WORDS = (
    (("hotend", "heater_fan", "extruder"), "the hotend fan stopped, so the printer shut itself down to protect the hotend"),
    (("part", "cooling_fan", "fan0"), "the part-cooling fan stopped, so the printer shut itself down for safety"),
    (("controller", "board", "mcu"), "the controller-board fan stopped, so the printer shut itself down for safety"),
)
_FAN_ANY = "a cooling fan stopped, so the printer shut itself down for safety"
FAN_NEXT = "Check the fan spins freely and its plug is pushed in, then restart the printer."
HOTEND_FAN_NEXT = "Check the hotend fan spins freely and its plug is pushed in, then restart the printer."
#: A fan named without Klipper's "Exception in" ("Hotend fan stopped", "heater_fan hotend_fan stalled"): the same fan words.
_FAN_NAMED = re.compile(r"\b((?:hotend|heater|part|cooling|controller|board|mcu|extruder)[ _-]?fan\w*)", re.I)
_FAN_EXC = re.compile(r"exception in\s+['\"]?([\w .-]*)", re.I)
#: "exception in <fan name>": Klipper's section name, one or two words ("Hotend_fan", "heater_fan hotend_fan"), the
#: last ending in a fan word. Used only to cut the name out; any word after it is still read.
_FAN_EXC_NAME = re.compile(r"exception in\s+['\"]?(?:[\w.-]+\s+)?[\w.-]*fan[\w.-]*", re.I)
#: Klipper gave a reason we have no plain words for (e.g. "MCU 'mcu' shutdown: ?60"). Say so honestly; the raw text goes to the
#: email's technical detail, never into this sentence. (Was "the printer reported an internal error" until then.)
UNKNOWN_CAUSE = "it stopped itself without saying why"
#: It DID give a reason, in words, that we have no plain sentence for. Saying "without saying why" then is untrue when the
#: reason is in the log. The words themselves are in the email's technical detail and the incident.
UNTRANSLATED_CAUSE = "it stopped itself for a reason PrinterPilot has no plain words for yet"


def _fan_name(low: str) -> str | None:
    m = _FAN_EXC.search(low)
    if m and "fan" in m.group(1).lower():
        return m.group(1).lower()
    m = _FAN_NAMED.search(low)
    return m.group(1).lower() if m else None


def _fan_cause(low: str) -> str | None:
    name = _fan_name(low)
    if name is None:
        return None
    for keys, words in _FAN_WORDS:
        if any(k in name for k in keys):
            return words
    return _FAN_ANY


def next_step(text: str | None) -> str:
    """What to do about a shutdown, in one sentence, when the cause tells us; "" when it does not (the card's buttons say)."""
    name = _fan_name(klipper_reason(text).lower())
    if name is None:
        return ""
    return HOTEND_FAN_NEXT if any(k in name for k in _FAN_WORDS[0][0]) else FAN_NEXT


def klipper_reason(text: str | None) -> str:
    """The one-line cause out of Klipper's multi-line `state_message`.

    "MCU 'mcu' shutdown: Move queue overflow\\nThis is generally indicative of ..." gives "Move queue overflow". With no
    `shutdown:` marker the first non-empty line is the reason. Never raises, never returns None."""
    t = str(text or "").strip()
    if not t:
        return ""
    m = re.search(r"shutdown:\s*([^\n]+)", t, re.I)
    line = m.group(1) if m else next((ln for ln in t.splitlines() if ln.strip()), "")
    return line.strip().rstrip(".")[:160]


#: The Snapmaker U1 names its four toolhead boards e0..e3 ("Lost communication with MCU 'e3'"); a customer counts toolheads
#: from 1. The main board is plain 'mcu' and stays "controller board".
_TOOLHEAD_MCU = re.compile(r"lost communication with mcu\s*'e(\d+)'", re.I)


def toolhead_lost(text: str | None) -> int | None:
    """The customer's toolhead number (1-based) named by a "Lost communication with MCU 'eN'" message, else None."""
    m = _TOOLHEAD_MCU.search(str(text or ""))
    return int(m.group(1)) + 1 if m else None


#: "Sensor 'heater_bed' temperature -45.257 not in range -10.000:110.000" (Klipper's own check, error 0003-0526 on the U1).
_SENSOR_RANGE = re.compile(r"sensor\s+'([^']+)'\s+temperature\s+(-?[\d.]+)\s+not in range", re.I)


def _heater_words(name: str) -> str:
    n = name.strip().lower()
    if "bed" in n:
        return "bed"
    m = re.fullmatch(r"extruder(\d*)", n)
    if m:
        return f"nozzle {int(m.group(1)) + 1}" if m.group(1) else "nozzle"
    if "chamber" in n:
        return "chamber"
    return n.replace("_", " ")


def sensor_out_of_range(text: str | None) -> tuple[str, float] | None:
    """(heater in customer words, reading in C) from a "temperature ... not in range" shutdown, else None."""
    m = _SENSOR_RANGE.search(str(text or ""))
    if not m:
        return None
    try:
        return _heater_words(m.group(1)), float(m.group(2))
    except ValueError:
        return None


def plain_cause(text: str | None) -> str:
    """Klipper's reason in words a customer can read ("its controller ran out of room for queued moves")."""
    head = toolhead_lost(text)
    if head is not None:
        return f"it lost contact with toolhead {head}"
    sensor = sensor_out_of_range(text)
    if sensor is not None:
        what, reading = sensor
        return (f"the {what}'s temperature sensor reads {reading:.0f} \u00b0C, which cannot be real. "
                f"Usually a loose {what}-sensor plug")
    reason = klipper_reason(text)
    low = reason.lower()
    fan = _fan_cause(low)
    if fan:
        return fan
    for needle, words in _PLAIN:
        if needle in low:
            return words
    if reason:
        # The raw wording is engineering detail: it goes at the bottom of the email (`email_body`), never into the sentence.
        return UNTRANSLATED_CAUSE if re.search(r"[a-z]{3}", low) and low != "printer is shutdown" else UNKNOWN_CAUSE
    return "it hit a fault and stopped itself"


def klippy_fault_text(text: str | None) -> str:
    """The alert sentence for a printer whose Klipper is shut down or in error NOW, from Klipper's current `state_message`."""
    nxt = next_step(text)
    return f"Shut down: {plain_cause(text)}." + (f" {nxt}" if nxt else "")


def finished_then_stopped(text: str | None) -> str:
    """The Needs-you / alert sentence for a printer whose print FINISHED and which Klipper has since shut down. The print is
    fine, so nothing here claims a failure, a cooling bed or parts coming loose (that is `compose`, for a stop mid-print)."""
    return f"Print finished. The printer has since stopped: {plain_cause(text)}. It needs a restart before the next print."


def bed_target_ok(value: Any) -> float | None:
    """The remembered bed target if it is one the hub may set without a card (40 to 110), else None."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if BED_MIN <= v <= BED_MAX else None


def compose(p: dict[str, Any], *, bed: float | None, layer: Any = None, klipper_text: str | None = None) -> tuple[str, str]:
    """(title, body) for one printer. Pure. The body is also the Needs-you card's text.

    Klipper: says the printer stopped itself and why, that the heaters are off, the parts may come loose in about fifteen
    minutes, and what to do. Bambu: a print-stopping fault, said plainly, with no claim about a heater it did not turn off."""
    name = str(p.get("name") or p.get("model") or "Your printer")
    where = f" at layer {layer}" if isinstance(layer, int) and layer > 0 else ""
    if str(p.get("family")) == "bambu":
        why = next((str(a.get("text")) for a in (p.get("alerts") or []) if a.get("level") == "error" and a.get("text")), "")
        why = why.strip().rstrip(".")
        if why.startswith(NOT_STARTED_LEAD):
            # It never printed a layer (H3C: "stopped mid-print ... at layer 102", the PREVIOUS print's layer, for
            # a file it refused at the start). No layer, no "mid-print": the reason, and what to do.
            reason = why[len(NOT_STARTED_LEAD):].strip()
            return (f"{name} did not start the print",
                    "The printer rejected the file before printing anything" + (f": {reason}." if reason else ".")
                    + " Nothing was printed. Open PrinterPilot to see what it needs.")
        title = f"{name} stopped mid-print with a fault"
        body = (f"The printer stopped this print{where}" + (f": {why}." if why else ".")
                + " Open PrinterPilot to see what it needs.")
        return title, body
    title = f"{name} shut down mid-print, the bed is cooling"
    warm = f" (it was holding {bed:g} C)" if bed else ""
    body = (f"The printer stopped itself{where}: {plain_cause(klipper_text)}. Its heaters are off, so the bed is cooling{warm} "
            f"and the parts may come loose in {WINDOW_WORDS}. Open PrinterPilot to restart it and reheat the bed.")
    return title, body


def _stamp(now: float) -> str:
    return datetime.fromtimestamp(now, timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _safe(pid: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", pid)[:60] or "printer"


class ShutdownIncidents:
    """Owns the open incidents. Everything it is given is a callable, so tests need no hub, no network and no phone.

    execute(printer_id, body) -> executor.Result the ONLY way a command leaves (kill switch, state check, audit)
    announce(printer, incident) -> awaitable push (+ email) when an incident opens followup(printer, incident, title,
    body) a plain note when the reheat could not be done save_log(pid, dest, cap) -> awaitable[dict] Moonraker logs
    root -> a file; {"bytes", "truncated"} or raises snapshot(pid) -> awaitable[dict] print state + G-code console as
    JSON-able data held(pid) -> bool the per-printer hold file: True means send NOTHING
    """

    def __init__(self, *, execute: Callable[[str, dict[str, Any]], Awaitable[Any]] | None = None,
                 announce: Callable[[dict[str, Any], dict[str, Any]], Awaitable[None]] | None = None,
                 followup: Callable[[dict[str, Any], dict[str, Any], str, str], Awaitable[None]] | None = None,
                 save_log: Callable[[str, Path, int], Awaitable[dict[str, Any]]] | None = None,
                 snapshot: Callable[[str], Awaitable[dict[str, Any]]] | None = None,
                 held: Callable[[str], bool] | None = None,
                 clock: Callable[[], float] = time.time, root: Path | None = None,
                 auto_recover: Callable[[str], bool] | None = None,
                 note: Callable[[dict[str, Any], dict[str, Any], str, str], Awaitable[None]] | None = None,
                 bed_hold_opt_in: Callable[[str], bool] | None = None,
                 save_previous: Callable[[str, Path, int], Awaitable[dict[str, Any]]] | None = None) -> None:
        """`auto_recover(pid)` says whether automatic recovery is on for this printer (None: off, which is what every
        test that predates it gets). `note` is the PUSH-ONLY channel for the "it restarted itself" message; `followup`
        stays the alert channel for anything that needs a person."""
        self._execute, self._announce, self._followup = execute, announce, followup
        self._auto_recover, self._note = auto_recover, note
        self._bed_hold_opt_in = bed_hold_opt_in
        self._save_previous = save_previous
        self._save_log, self._snapshot, self._held = save_log, snapshot, held or (lambda pid: False)
        self._clock = clock
        self._root = root
        self._open: dict[str, dict[str, Any]] = {}       # printer id -> its newest incident (open, or closed with a reheat pending)
        self._last: dict[str, dict[str, Any]] = {}       # printer id -> what it was doing while it was printing
        self._tasks: set[asyncio.Task] = set()
        self._last_restart: dict[str, float] = {}       # printer id -> when it was last restarted automatically
        self._hold: dict[str, dict[str, Any]] = {}       # printer id -> the bed it is being held at after a recovery
        self._notice: dict[str, dict[str, Any]] = {}     # printer id -> "restarted for you", until dismissed (NOTICE_PREFIX)
        self._load()
        self._load_auto()

    # ---- disk -------------------------------------------------------------------------------------
    @property
    def root(self) -> Path:
        return self._root or (paths.data_dir() / "incidents")

    def _write(self, inc: dict[str, Any]) -> None:
        """Best effort. A disk problem is logged and never stops the incident being announced."""
        try:
            d = Path(inc["dir"])
            d.mkdir(parents=True, exist_ok=True)
            tmp = d / "incident.json.tmp"
            tmp.write_text(json.dumps(inc, indent=2, default=str))
            os.replace(tmp, d / "incident.json")
        except Exception as e:      # noqa: BLE001
            log.warning("could not write the incident record %s: %s: %s", inc.get("dir"), type(e).__name__, e)

    def _load(self) -> None:
        """Pick up what a hub restart interrupted: an incident still open, or one with a reheat still waiting, in the
        last six hours. Anything unreadable is skipped (it is evidence, not state)."""
        try:
            dirs = sorted(self.root.glob("*/incident.json"), key=lambda f: f.stat().st_mtime, reverse=True)
        except OSError:
            return
        now = self._clock()
        for f in dirs:
            try:
                inc = json.loads(f.read_text())
                pid = str(inc["printer"])
                if pid in self._open or now - float(inc["detected_at"]) > 6 * 3600:
                    continue
                if inc.get("state") == "open" or (inc.get("reheat") or {}).get("state") == "waiting":
                    self._open[pid] = inc
            except Exception:      # noqa: BLE001
                continue

    @property
    def _auto_path(self) -> Path:
        return self.root / "auto_recovery.json"

    def _load_auto(self) -> None:
        """The rate-limit clock and the bed holds survive a hub restart: forgetting the last restart would let a hub restart
        turn two quick failures into two restarts."""
        try:
            data = json.loads(self._auto_path.read_text())
            self._last_restart = {str(k): float(v) for k, v in (data.get("last_restart") or {}).items()}
            self._hold = {str(k): dict(v) for k, v in (data.get("hold") or {}).items()}
            self._notice = {str(k): dict(v) for k, v in (data.get("notice") or {}).items()}
        except FileNotFoundError:
            pass
        except Exception as e:      # noqa: BLE001
            log.warning("could not read %s (%s); automatic recovery starts with no history", self._auto_path, e)

    def _save_auto(self) -> None:
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            tmp = self._auto_path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"last_restart": self._last_restart, "hold": self._hold, "notice": self._notice},
                                      indent=2, default=str))
            os.replace(tmp, self._auto_path)
        except Exception as e:      # noqa: BLE001
            log.warning("could not write %s: %s: %s", self._auto_path, type(e).__name__, e)

    def holding(self, pid: str) -> dict[str, Any] | None:
        return self._hold.get(pid)

    # ---- reading ----------------------------------------------------------------------------------
    def is_open(self, pid: str) -> bool:
        inc = self._open.get(pid)
        return bool(inc and inc.get("state") == "open")

    def incident(self, pid: str) -> dict[str, Any] | None:
        return self._open.get(pid)

    def alerts_for(self, pid: str) -> list[dict[str, Any]]:
        """The Needs-you card's text, in the shape every alert has, while the printer is still stopped. The app keys the
        restart button on `kind`. Joined by the manager before the alert lifecycle, like the recording-stopped alert."""
        inc = self._open.get(pid)
        if inc and inc.get("state") == "open":
            return [{"id": ALERT_ID, "at": inc["detected_iso"], "level": "error", "kind": ALERT_KIND, "text": inc["message"]}]
        n = self._notice.get(pid)
        return [self._notice_alert(pid, n)] if n else []

    def notice(self, pid: str) -> dict[str, Any] | None:
        return self._notice.get(pid)

    def _notice_alert(self, pid: str, n: dict[str, Any]) -> dict[str, Any]:
        """The "restarted for you" alert, worded from what is true NOW: the bed being held, or why it is not."""
        name = n.get("name") or "The printer"
        where = f" at layer {n['layer']}" if isinstance(n.get("layer"), int) and n["layer"] > 0 else ""
        hold = self._hold.get(pid)
        bed = (hold or {}).get("bed") or n.get("bed")
        # ``pill``: the few words the apps show in the printer's status pill (Mac and iPhone), instead of a generic
        # "Stopped · needs you" for a printer that is restarted and safe.
        if hold and hold.get("bed"):
            now = (f"The bed is being held at {float(hold['bed']):g}°C so the part stays stuck down, and the nozzle is "
                   "left cold.")
            pill = f"Restarted for you · bed held at {float(hold['bed']):g}°C"
        elif n.get("reheat") == "gave_up":
            now = (f"The bed could not be reheated: set it to {float(bed):g}°C yourself." if bed
                   else "The bed could not be reheated: set the bed temperature yourself.")
            pill = "Restarted · set the bed yourself"
        elif n.get("reheat") == "done":
            now = (f"The bed was set back to {float(bed):g}°C; it is no longer being held because it was changed."
                   if bed else "The bed is no longer being held because it was changed.")
            pill = "Restarted for you"
        else:
            now = f"The bed is being reheated to {float(bed):g}°C; the nozzle is left cold." if bed else \
                "The bed is being reheated; the nozzle is left cold."
            pill = f"Restarted for you · bed heating to {float(bed):g}°C" if bed else "Restarted for you · bed heating"
        cause = f": {n['cause']}" if n.get("cause") else ""
        nxt = f" {n['next']}" if n.get("next") else ""
        detail = (f"It shut down{where}{cause}. PrinterPilot restarted it. {now}{nxt} Look at the part on the camera, then "
                  "plan a resume, or take the part off and clear the plate.")
        return {"id": n["id"], "at": n.get("at"), "level": "warn", "kind": NOTICE_KIND,
                "text": f"{name} shut down and was restarted for you", "body": detail, "pill": pill}

    def _drop_notice(self, pid: str) -> None:
        if self._notice.pop(pid, None) is not None:
            self._save_auto()

    # ---- the recorder's two calls -------------------------------------------------------------------
    def _remember(self, pid: str, p: dict[str, Any]) -> None:
        job = p.get("job") or {}
        mem = self._last.setdefault(pid, {})
        bed = ((p.get("temps") or {}).get("bed") or {}).get("target")
        if bed_target_ok(bed) is not None:
            mem["bed"] = float(bed)             # only a real target: a shut-down printer reads 0, which must not overwrite it
        if job.get("layer") is not None:
            mem["layer"] = job.get("layer")
        if job.get("file"):
            mem["file"] = job.get("file")

    @staticmethod
    def _is_stop(p: dict[str, Any]) -> bool:
        alerts = p.get("alerts") or []
        if str(p.get("family")) == "moonraker":
            return any(a.get("id") in KLIPPY_ALERT_IDS for a in alerts)
        if str(p.get("family")) == "bambu":
            return any(a.get("level") == "error" for a in alerts)
        return False

    async def observe(self, p: dict[str, Any], prev_state: str | None) -> dict[str, Any] | None:
        """Called every tick for every printer. Returns the incident if THIS call opened it. Never raises."""
        try:
            return await self._observe(p, prev_state)
        except Exception as e:      # noqa: BLE001 - a bug here must never touch recording or printing
            log.exception("shutdown-incident check failed for %s: %s", p.get("id"), e)
            return None

    async def _observe(self, p: dict[str, Any], prev_state: str | None) -> dict[str, Any] | None:
        pid, st = str(p.get("id") or ""), p.get("state")
        online = p.get("online", True)
        if not pid or not online:
            return None                     # silence is not evidence either way
        if st in ACTIVE:
            self._remember(pid, p)
            self._drop_notice(pid)          # printing again: he has dealt with the recovery
        inc = self._open.get(pid)
        opened = None
        if inc and inc.get("state") == "open" and st != "error":
            inc["state"], inc["closed_at"] = "closed", self._clock()
            self._write(inc)
        elif ((not inc or inc.get("state") != "open") and st == "error" and self._is_stop(p)
              and (prev_state in ACTIVE or pid in self._hold)):
            # A printer this hub is holding warm after a recovery that shuts down AGAIN is the same print's emergency,
            # not an idle printer's boot-time shutdown, so it opens an incident too (and meets the 15-minute rule).
            opened = self._open_incident(p)
        elif (st == "error" and prev_state not in (None, "error", "offline") and str(p.get("family")) == "moonraker"
              and not self._is_stop(p)):
            self._keep_failed_print(p)
        await self._advance(p)
        self._adopt_manual_hold(p)
        await self._keep_hold(p)
        return opened

    def _open_incident(self, p: dict[str, Any]) -> dict[str, Any]:
        pid = str(p["id"])
        now = self._clock()
        mem = dict(self._last.get(pid) or {})
        self._notice.pop(pid, None)         # a new shutdown replaces the old "restarted for you" (saved below)
        held_before = self._hold.pop(pid, None)
        if held_before is not None:
            # Shut down while being held: the bed to restore is the one the hold was keeping, never an older print's
            # (`_last` can remember a print from days ago). Layer and file come from the hold when it knows them.
            for k in ("layer", "file"):
                if held_before.get(k) is not None:
                    mem[k] = held_before[k]
            if held_before.get("bed") is not None:
                mem["bed"] = held_before["bed"]
            self._save_auto()
        klipper_text = str(p.get("klipper_message") or "") or next((str(a.get("detail") or a.get("text")) for a in (p.get("alerts") or [])
                            if a.get("id") in KLIPPY_ALERT_IDS), "")
        bed = mem.get("bed")
        title, body = compose(p, bed=bed, layer=mem.get("layer"), klipper_text=klipper_text)
        manual_hold = bool(held_before and held_before.get("manual"))
        if manual_hold:
            # A BED SET BY HAND is recovered like a print (a held bed counts), but the words must not claim a print was running.
            # The action sentence is the same as `compose`'s so the recovery wording below replaces it in both cases.
            name = str(p.get("name") or p.get("model") or "Your printer")
            title = f"{name} shut down while holding the bed warm"
            body = (f"The printer stopped itself: {plain_cause(klipper_text)}. Its heaters are off, so the bed is cooling"
                    f"{f' (it was holding {bed:g} C)' if bed else ''}. Open PrinterPilot to restart it and reheat the bed.")
        inc = {"printer": pid, "name": p.get("name"), "family": p.get("family"), "state": "open",
               "detected_at": now, "detected_iso": datetime.fromtimestamp(now, timezone.utc).isoformat().replace("+00:00", "Z"),
               "title": title, "message": f"{title}. {body}", "body": body,
               "klipper_text": klipper_text, "layer": mem.get("layer"), "file": mem.get("file"), "bed_target": bed,
               "dir": str(self.root / f"{_safe(pid)}-{_stamp(now)}"),
               "print_state": {k: p.get(k) for k in ("id", "name", "family", "state", "online", "job", "temps", "alerts")},
               "evidence": {}, "reheat": None, "announced": None, "after_recovery": held_before is not None}
        block = self._auto_block(p, inc, klipper_text, now)
        if block is None:
            bed_set = auto_bed(bed)
            inc["auto_recovery"] = {"state": "starting", "bed": bed_set, "at": now}
            inc["body"] = body = body.replace(
                "Open PrinterPilot to restart it and reheat the bed.",
                f"PrinterPilot is restarting it and setting the bed back to {bed_set:g} C now, with the nozzle left cold "
                "so the part is not melted. It will tell you how that goes.")
        else:
            inc["auto_recovery"] = {"state": "not_attempted", "reason": block, "at": now}
            if self._auto_recover is not None and self._auto_recover(pid):
                inc["body"] = body = f"{body} It was not restarted automatically: {block}."
        inc["message"] = f"{title}. {body}"
        self._open[pid] = inc
        self._write(inc)
        if block is None:
            self._spawn(self._recover(p, inc))
        else:
            self._spawn(self._keep_evidence(inc))
        self._spawn(self._keep_previous_log(inc))      # on its own: the restart and the bed never wait for it
        self._spawn(self._tell(p, inc))
        return inc

    # ---- automatic recovery ---------------------------------------------------------------------------
    def _auto_block(self, p: dict[str, Any], inc: dict[str, Any], klipper_text: str, now: float) -> str | None:
        """Why this incident must NOT be recovered automatically, or None when it may be. Every exclusion the user set."""
        pid = inc["printer"]
        if self._auto_recover is None or not self._auto_recover(pid):
            return "automatic recovery is switched off"
        if inc.get("family") != "moonraker":
            return "this kind of printer cannot be restarted from PrinterPilot"
        why = auto_block_for_reason(klipper_text)
        if why:
            return why
        if self._held(pid):
            return "this printer is on hold, so PrinterPilot sends it nothing"
        if auto_bed(inc.get("bed_target")) is None:
            return "no bed temperature was known for this print"
        last = self._last_restart.get(pid)
        if last is not None and now - last < AUTO_RESTART_MIN_GAP_S:
            mins = max(1, int((now - last) // 60))
            return (f"it already restarted itself {mins} minute{'s' if mins != 1 else ''} ago and stopped again, and "
                    "failing twice in quick succession is a sign something is wrong")
        return None

    async def _recover(self, p: dict[str, Any], inc: dict[str, Any]) -> None:
        """Evidence first, then the one restart. The reheat that follows is the existing `note_command` -> `_advance`
        path, armed by the executor's `on_sent` exactly as for a restart a person approved."""
        pid, ar = inc["printer"], inc["auto_recovery"]
        try:
            await asyncio.wait_for(self._keep_evidence(inc), timeout=EVIDENCE_WAIT_S)
        except asyncio.TimeoutError:
            inc["evidence"]["note"] = (f"the restart went ahead after {EVIDENCE_WAIT_S:g} s without all the evidence, "
                                       "so the bed was not left cooling")
        except Exception as e:      # noqa: BLE001
            inc["evidence"]["note"] = f"evidence step failed: {type(e).__name__}: {e}"
        if self._held(pid):
            ar.update(state="not_attempted", reason="the printer was put on hold before it could be restarted")
            self._write(inc)
            return
        now = self._clock()
        self._last_restart[pid] = now       # recorded BEFORE the send: an attempt counts, whatever it returns
        self._save_auto()
        why = ""
        try:
            from .executor import AUTO_RECOVERY
            res = await self._execute(pid, {"action": "gcode", "args": {"line": "FIRMWARE_RESTART"},
                                            "expect_state": "error"}, sanctioned=AUTO_RECOVERY)
            status = getattr(res, "status", None)
            if status == 200:
                ar.update(state="restarted", restarted_at=now)
                self._write(inc)
                self._notice[pid] = {"id": f"{NOTICE_PREFIX}{int(float(inc.get('detected_at') or now))}",
                                     "at": datetime.fromtimestamp(now, timezone.utc).isoformat().replace("+00:00", "Z"),
                                     "name": inc.get("name"), "layer": inc.get("layer"), "file": inc.get("file"),
                                     "cause": plain_cause(inc.get("klipper_text")) if inc.get("klipper_text") else None,
                                     "next": next_step(inc.get("klipper_text")) or None,
                                     "bed": ar.get("bed") or inc.get("bed_target"), "reheat": "waiting"}
                self._save_auto()
                return
            body = getattr(res, "body", None) or {}
            why = str(body.get("reason") or body.get("error") or f"HTTP {status}")
        except Exception as e:      # noqa: BLE001
            why = f"{type(e).__name__}: {e}"
        ar.update(state="failed", reason=why)
        inc["email_technical"] = why[:300]
        self._write(inc)
        await self._alert(p, inc, f"{inc.get('name') or 'The printer'} could not be restarted automatically",
                          "PrinterPilot tried to restart it and could not. The bed is cooling, so check it. Open PrinterPilot to restart it and reheat the bed.")

    async def _alert(self, p: dict[str, Any], inc: dict[str, Any], title: str, body: str) -> None:
        if self._followup is not None:
            try:
                await self._followup(dict(p), inc, title, body)
            except Exception as e:      # noqa: BLE001
                log.error("could not send the alert for %s: %s", inc["printer"], e)

    async def _push_note(self, p: dict[str, Any], inc: dict[str, Any], title: str, body: str) -> None:
        if self._note is not None:
            try:
                await self._note(dict(p), inc, title, body)
            except Exception as e:      # noqa: BLE001
                log.error("could not push the recovery note for %s: %s", inc["printer"], e)

    def _start_hold(self, inc: dict[str, Any], bed: float) -> None:
        now = self._clock()
        self._hold[inc["printer"]] = {"bed": bed, "since": now, "last_sent": now, "incident": inc.get("dir"),
                                      "print_bed": inc.get("bed_target"), "layer": inc.get("layer"),
                                      "file": inc.get("file")}
        self._save_auto()

    def _end_hold(self, pid: str, why: str) -> None:
        if self._hold.pop(pid, None) is not None:
            log.info("stopped holding the bed on %s: %s", pid, why)
            self._save_auto()

    def _adopt_manual_hold(self, p: dict[str, Any]) -> None:
        """Start holding a bed target a person set by hand on an opted-in, idle Klipper printer (see BED_HOLD_DIR). Never under
        AUTO_BED_FLOOR or over BED_MAX, never on a printer with an open incident or on hold, never while it prints. The first
        re-send happens on the next tick, which restarts Klipper's idle clock at once. If the printer then shuts down, it is
        recovered automatically like a mid-print shutdown (a held bed counts), with every exclusion in `_auto_block` still
        applying."""
        pid = str(p.get("id") or "")
        if (not pid or pid in self._hold or self._bed_hold_opt_in is None or str(p.get("family")) != "moonraker"
                or p.get("state") != "idle" or self.is_open(pid) or self._held(pid)):
            return
        try:
            if not self._bed_hold_opt_in(pid):
                return
            target = float(((p.get("temps") or {}).get("bed") or {}).get("target"))
        except Exception:      # noqa: BLE001
            return
        if not (AUTO_BED_FLOOR <= target <= BED_MAX):
            return
        self._hold[pid] = {"bed": target, "since": self._clock(), "last_sent": 0.0, "manual": True,
                           "print_bed": target, "layer": None, "file": None, "incident": None}
        log.info("holding the bed on %s at %g C (set by hand; bed hold is on for this printer)", pid, target)
        self._save_auto()

    async def _keep_hold(self, p: dict[str, Any]) -> None:
        """Hold the bed at its recovery temperature for days, without ever fighting a person."""
        pid = str(p.get("id"))
        h = self._hold.get(pid)
        if not h:
            return
        now, st = self._clock(), p.get("state")
        if st in ACTIVE:
            return self._end_hold(pid, f"the printer is {st} again")
        if now - float(h["since"]) > HOLD_MAX_S:
            return self._end_hold(pid, "the hold reached its time limit")
        if st != "idle":
            return
        target = ((p.get("temps") or {}).get("bed") or {}).get("target")
        try:
            target = float(target)
        except (TypeError, ValueError):
            return
        if abs(target - float(h["bed"])) > 0.5:
            if now - float(h["last_sent"]) < HOLD_SETTLE_S:
                return
            return self._end_hold(pid, f"the bed target is now {target:g} C, so someone changed it")
        if now - float(h["last_sent"]) < HOLD_REASSERT_S or self._held(pid):
            return
        h["last_sent"] = now
        self._save_auto()
        try:
            res = await self._execute(pid, {"action": "temp", "args": {"heater": "bed", "target": int(h["bed"])},
                                            "expect_state": "idle"})
            if getattr(res, "status", None) != 200:
                log.warning("bed hold re-send to %s was not accepted: %s", pid, getattr(res, "body", None))
        except Exception as e:      # noqa: BLE001
            log.warning("bed hold re-send to %s failed: %s", pid, e)

    # ---- announcing -------------------------------------------------------------------------------
    def _spawn(self, coro: Awaitable[Any]) -> None:
        try:
            task = asyncio.get_running_loop().create_task(coro)
        except RuntimeError:
            coro.close()      # type: ignore[attr-defined]
            return
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def drain(self) -> None:
        """Wait for in-flight announcements and evidence copies (the tests, and a clean shutdown)."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    async def _tell(self, p: dict[str, Any], inc: dict[str, Any]) -> None:
        if self._announce is None:
            inc["announced"] = "no announcer wired"
        else:
            try:
                inc["announced"] = (await self._announce(dict(p), inc)) or "sent"
            except Exception as e:      # noqa: BLE001
                inc["announced"] = f"failed: {type(e).__name__}: {e}"
                log.error("could not announce the shutdown of %s: %s", inc["printer"], e)
        self._write(inc)

    async def _keep_evidence(self, inc: dict[str, Any]) -> None:
        """klippy.log + the print state, saved before anything else can overwrite them. Read-only; each part is
        independent, and a failure of one is written down, not retried for ever."""
        pid, d = inc["printer"], Path(inc["dir"])
        ev: dict[str, Any] = inc["evidence"]
        if self._snapshot is not None:
            try:
                snap = await self._snapshot(pid)
                (d / "printer_state.json").write_text(json.dumps(snap, indent=2, default=str))
                ev["printer_state"] = "saved"
            except Exception as e:      # noqa: BLE001
                ev["printer_state"] = f"failed: {type(e).__name__}: {e}"
        if self._save_log is not None:
            try:
                got = await self._save_log(pid, d / "klippy.log", LOG_CAP_BYTES)
                ev["klippy_log"] = {"saved": True, **{k: v for k, v in got.items() if k in ("bytes", "truncated")}}
            except NotImplementedError:
                ev["klippy_log"] = "not applicable: this printer keeps no klippy.log"
            except Exception as e:      # noqa: BLE001
                ev["klippy_log"] = f"failed: {type(e).__name__}: {e}"
                log.warning("could not copy klippy.log for %s: %s", pid, e)
        self._write(inc)

    async def _keep_previous_log(self, inc: dict[str, Any], cap: int = LOG_CAP_BYTES) -> None:
        """The log before this one. A printer that starts a new log every few hours has often just thrown away the start of
        the story (a failed scan can be hours before the stop)."""
        if self._save_previous is None:
            return
        try:
            got = await self._save_previous(inc["printer"], Path(inc["dir"]) / "klippy.previous.log", cap)
            inc["evidence"]["previous_log"] = {"saved": got.get("name") is not None, **got}
        except NotImplementedError:
            inc["evidence"]["previous_log"] = "not applicable: this printer keeps no klippy.log"
        except Exception as e:      # noqa: BLE001
            inc["evidence"]["previous_log"] = f"failed: {type(e).__name__}: {e}"
            log.warning("could not copy the previous klippy.log for %s: %s", inc["printer"], e)
        self._write(inc)

    def _keep_failed_print(self, p: dict[str, Any]) -> None:
        """A print that failed with Klipper still up (a failed bed scan at the start, say) is no emergency and is not
        announced here, but its logs are kept: a failed start can be the cause of the next print's shutdown,
        and would otherwise leave nothing behind. The newest `FAILED_KEEP` per printer stay; older ones of THIS kind are removed."""
        pid, now = str(p["id"]), self._clock()
        d = self.root / f"{_safe(pid)}-{_stamp(now)}{FAILED_SUFFIX}"
        inc = {"printer": pid, "name": p.get("name"), "family": p.get("family"), "state": "closed", "kind": "failed_print",
               "detected_at": now, "dir": str(d), "evidence": {}, "reheat": None,
               "print_state": {k: p.get(k) for k in ("id", "name", "family", "state", "online", "job", "temps", "alerts")}}
        self._write(inc)
        self._spawn(self._keep_evidence(inc))
        self._spawn(self._keep_previous_log(inc))
        try:
            mine = sorted(f for f in self.root.glob(f"*{FAILED_SUFFIX}")
                          if re.fullmatch(re.escape(_safe(pid)) + r"-\d{8}T\d{6}Z" + FAILED_SUFFIX, f.name))
            for old in mine[:-FAILED_KEEP]:
                shutil.rmtree(old, ignore_errors=True)
        except OSError as e:
            log.warning("could not tidy the failed-print logs of %s: %s", pid, e)

    # ---- the restart, and the reheat that follows it ---------------------------------------------------
    def note_command(self, printer_id: str, action: str, args: dict[str, Any], forms: list[str] | None = None) -> None:
        """The executor calls this after a command was SENT (not merely asked). A FIRMWARE_RESTART/RESTART the person
        approved for a printer with a Klipper incident arms the reheat. Nothing here sends anything."""
        try:
            inc = self._open.get(printer_id)
            # OPEN, or closed a moment ago by THIS restart: the executor tells us only after the printer confirmed it,
            # and a Klipper that is back that fast lets the recorder's tick close the incident first (Mac sweep: an
            # approved "Restart and reheat the bed" restarted the U1 and left its bed cold).
            just_closed = (inc or {}).get("state") == "closed" and \
                self._clock() - float((inc or {}).get("closed_at") or 0) <= RESTART_CLOSE_RACE_S
            if not inc or inc.get("family") != "moonraker" or inc.get("reheat") or not (inc.get("state") == "open"
                                                                                        or just_closed):
                return
            lines = forms if forms else [str((args or {}).get("line", ""))]
            if not any((ln.split() or [""])[0].upper() in ("FIRMWARE_RESTART", "RESTART") for ln in lines):
                return
            bed = bed_target_ok((inc.get("auto_recovery") or {}).get("bed") or inc.get("bed_target"))
            now = self._clock()
            if now - float(inc.get("detected_at") or 0) > REHEAT_MAX_AGE_S:
                inc["reheat"] = {"state": "skipped", "reason": "the shutdown was too long ago for the bed to be worth reheating", "at": now}
            elif bed is None:
                inc["reheat"] = {"state": "skipped", "reason": "no bed temperature was known for this print", "at": now}
            else:
                inc["reheat"] = {"state": "waiting", "bed": bed, "since": now, "tries": 0, "next_at": 0.0}
            self._write(inc)
        except Exception:      # noqa: BLE001
            log.exception("could not arm the reheat for %s", printer_id)

    async def _advance(self, p: dict[str, Any]) -> None:
        pid = str(p.get("id"))
        inc = self._open.get(pid)
        rh = (inc or {}).get("reheat")
        if not inc or not rh or rh.get("state") != "waiting":
            return
        now, st = self._clock(), p.get("state")
        if now - rh["since"] > REHEAT_WAIT_S:
            return await self._give_up(p, inc, "the printer did not come back ready in time" if st == "error"
                                       else "the printer could not be sent the bed temperature in time")
        if st == "error":
            return                                   # not ready yet: keep waiting, send nothing
        if st != "idle":
            rh.update(state="cancelled", reason=f"the printer is now {st}, so the bed was left alone", at=now)
            self._write(inc)
            return
        if self._held(pid):
            return                                   # on hold: the hub sends it nothing. Wait; the clock above still runs
        if now < rh["next_at"]:
            return
        rh["tries"] += 1
        rh["next_at"] = now + REHEAT_RETRY_S
        why = ""
        try:
            res = await self._execute(pid, {"action": "temp", "args": {"heater": "bed", "target": int(rh["bed"])},
                                            "expect_state": "idle"})
            status = getattr(res, "status", None)
            if status == 200:
                rh.update(state="done", at=now)
                self._write(inc)
                ar = inc.get("auto_recovery") or {}
                if pid in self._notice:
                    self._notice[pid].update(reheat="done", bed=float(rh["bed"]))
                if ar.get("state") == "restarted":
                    ar.update(state="done", at=now)
                    self._start_hold(inc, float(rh["bed"]))
                    self._write(inc)
                    name = inc.get("name") or "The printer"
                    where = f" at layer {inc['layer']}" if isinstance(inc.get("layer"), int) and inc["layer"] > 0 else ""
                    await self._push_note(p, inc, f"{name} restarted itself, the bed is back at {rh['bed']:g} C",
                                          f"It shut down{where}: {plain_cause(inc.get('klipper_text'))}. PrinterPilot "
                                          f"restarted it and set the bed back to {rh['bed']:g} C so the part stays stuck "
                                          "down. The nozzle is left cold so it cannot melt the part. The bed will be held "
                                          "there until you change it. Nothing has moved."
                                          + (f" {next_step(inc.get('klipper_text'))}" if next_step(inc.get('klipper_text'))
                                             else ""))
                return
            body = getattr(res, "body", None) or {}
            why = str(body.get("reason") or body.get("error") or f"HTTP {status}")
        except Exception as e:      # noqa: BLE001
            why = f"{type(e).__name__}: {e}"
        rh["last_error"] = why
        self._write(inc)
        if rh["tries"] >= REHEAT_TRIES:
            await self._give_up(p, inc, why)

    async def _give_up(self, p: dict[str, Any], inc: dict[str, Any], why: str) -> None:
        rh = inc["reheat"]
        rh.update(state="gave_up", reason=why, at=self._clock())
        self._write(inc)
        n = self._notice.get(str(inc.get("printer")))
        if n is not None:
            n["reheat"] = "gave_up"
            self._save_auto()
        bed = rh.get("bed")
        title = f"{inc.get('name') or 'The printer'} restarted, but the bed was not reheated"
        inc["email_technical"] = why[:300]
        body = (f"The printer restarted but the bed could not be reheated. Set the bed to {bed:g} C yourself in PrinterPilot." if bed
                else "The printer restarted but the bed could not be reheated. Set the bed temperature yourself in PrinterPilot.")
        if self._followup is not None:
            try:
                await self._followup(dict(p), inc, title, body)
            except Exception as e:      # noqa: BLE001
                log.error("could not report the failed reheat for %s: %s", inc["printer"], e)


# ---- the owner's email: the second channel (RCA section 5: "There is no second channel.") ---------------------
OWNER_NOTIFY = "~/.config/printerpilot/notify.py"
NOTIFY_SOURCE = "printerpilot_hub_shutdown"


def owner_email_command(title: str, body: str, *, script: str | None = None) -> list[str] | None:
    """The argv that sends the owner an urgent email through the private tooling's notify path, or None when that path is
    not on this machine (a customer's Mac). The title is tagged [INCIDENT] and the priority is 5, so
    `critical_alerts.is_critical` exempts it from duplicate suppression and nothing in the path consults quiet hours:
    it goes at any hour."""
    path = Path(os.environ.get("PRINTERPILOT_OWNER_NOTIFY") or script or OWNER_NOTIFY).expanduser()
    if not path.is_file():
        return None
    py = os.environ.get("PRINTERPILOT_OWNER_NOTIFY_PYTHON") or next(
        (c for c in ("/opt/homebrew/bin/python3.11", "/opt/homebrew/bin/python3", "/usr/bin/python3") if Path(c).exists()),
        sys.executable)
    tagged = title if title.startswith("[INCIDENT]") else f"[INCIDENT] {title}"
    return [py, str(path), tagged, body, "5", "rotating_light,printer"]


TECHNICAL_LABEL = "Technical detail (for support):"
MEANS_STOPPED = ("your print has stopped and the printer has switched itself off. The bed is cooling, so the part can come "
                 "loose within about fifteen minutes. It needs you soon.")
MEANS_FOLLOWUP = "the printer still needs you. Open PrinterPilot and follow the steps there."


def email_body(body: str, technical: str | None = None, means: str = MEANS_STOPPED) -> str:
    """The email's text: the plain body, a "What it means:" line, and the raw engineering reason ONLY at the very bottom
    under a label (every email plain English, engineering detail out of the inbox). Pure."""
    out = f"{body.rstrip()}\n\nWhat it means: {means}"
    tech = str(technical or "").strip()
    if tech:
        out += f"\n\n{TECHNICAL_LABEL}\n{tech}"
    return out


def plain_part(text: str) -> str:
    """The part of an email body above the technical-detail label (what the plain-English rules apply to)."""
    return text.split(TECHNICAL_LABEL, 1)[0]


async def send_owner_email(title: str, body: str, *, technical: str | None = None, means: str = MEANS_STOPPED,
                           run: Callable[..., Awaitable[Any]] | None = None) -> str:
    """Send it. Returns a short outcome word for the incident record; never raises. `run` is injected by the tests."""
    argv = owner_email_command(title, email_body(body, technical, means))
    if argv is None:
        return "no owner email path on this machine"
    runner = run or _run
    try:
        out = await asyncio.wait_for(runner(argv, {**os.environ, "NOTIFY_SOURCE": NOTIFY_SOURCE}), timeout=90)
        return str(out)[:80]
    except Exception as e:      # noqa: BLE001
        log.error("owner email failed: %s: %s", type(e).__name__, e)
        return f"failed: {type(e).__name__}"


async def _run(argv: list[str], env: dict[str, str]) -> str:
    proc = await asyncio.create_subprocess_exec(*argv, env=env, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.STDOUT)
    out, _ = await proc.communicate()
    text = out.decode(errors="replace").strip().splitlines()
    return (text[-1] if text else "") if proc.returncode == 0 else f"exit {proc.returncode}"
