"""State-bound command executor (docs/HUB-API-CONTRACT.md, "Commands").

Order of checks, each one audited:
  kill switch (503) -> known printer (404) -> well-formed request (422) -> live state read ->
  expect_state matches (409) -> safety profile / confirm token (428) -> send -> audit.

Rules (mirror the printer safety rules; the allowlist itself is DATA in safety_profiles.json):
  * `printing` / `paused`: a command passes unconfirmed ONLY if the exact form the driver would send is a
    `verified` entry in that printer's profile. No entry, `verified: false` or an unknown printer means a
    428 card, never a hard refusal.
  * `FIRMWARE_RESTART`, `RESTART`, `M112` ALWAYS need a token, whatever the state. ONE exception: the app's own
    Emergency stop button (`app_confirmed_estop`), which the app has already asked about.
  * A profile entry may set `card_always` (e.g. U1 stop via its own CANCEL_PRINT): card in every state.
  * A confirm token lasts 60 s, is single-use, and is bound to printer + action + args + state.

NOTHING IS BANNED, DANGEROUS THINGS ARE PROTECTED. Most of this file already worked that way. What did not, and
now does:

  * **A percentage outside the hub's old window used to be a 422.** `HARD_PCT = {"speed": (10, 300), ...}`
    refused 400% outright, and the same window was copied into the Moonraker driver. The authority on what
    a printer accepts is the printer: Klipper takes `S` on M220/M221 as `above=0.` (upstream
    `klippy/extras/gcode_move.py`), and a printer that refuses a line answers in its own words, which the
    driver returns as a 502. A hub-side window only hid that answer. Now the only thing either layer refuses
    is a value no printer can express at all -- zero or less -- and everything else goes to a card through
    `out_of_range`.
  * **`ACTIONS` is a closed list of 15, and that is NOT a ban, because `gcode` is in it.** Anything a printer's
    own command language can say is sayable through `gcode`, which is profile-checked line by line exactly like a
    typed action. The typed actions are a vocabulary for the app's buttons, not the limit of what can be sent.
    Bambu was the exception until then -- it had no `gcode` path at all, so on that family the closed list WAS the
    limit; it now sends `gcode_line`, the same way it already sent M106/M104/M140.
  * **The watch-only stub families still send nothing.** That is a limit and not a ban: there is no
    implementation of those protocols here to send anything with, and they say so rather than refusing.

THE DISTINCTION THIS FILE HAS TO KEEP STRAIGHT. A 422 may only ever mean "the hardware or the protocol
cannot express this" -- a Bambu has four speed settings and no fifth, Klipper's M220 has no meaning at
zero. It may never mean "we would rather not". That one is a card.

The executor is the only caller of `Driver.send()` in the hub.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import secrets
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

from . import bed_floor, paths
from .audit import AuditLog
from .safety import Decision, Profiles
from .ledger import Ledger
from .drivers.base import BadArgs, DriverError, PrinterOffline, Unsupported
from .models import ACTIVE_STATES

ACTIONS = ("pause", "resume", "stop", "speed", "flow", "fan", "light", "temp", "start", "calibrate", "gcode",
           "jog", "home", "extrude", "exclude_object", "delete_file", "slot_colour")
# The two actions carrying a percentage. There is no hub-side WINDOW on either any more: the narrower
# 50-150 / 80-120 ranges in safety_profiles.json decide what passes WITHOUT a card, and outside those the
# answer is a card. A value the printer genuinely cannot express is refused by the DRIVER, which is the only
# layer that knows what its own protocol can say.
PCT_ACTIONS = ("speed", "flow")
HOME_AXES = ("XY", "Z", "ALL")
#: A console line that starts a print.
_STARTS_PRINT = re.compile(r"\s*(?:SDCARD_PRINT_FILE\w*|START_PRINT|PRINT_START|M24)\b", re.I)
ALWAYS_CONFIRM_WORDS = ("FIRMWARE_RESTART", "RESTART", "M112")
TOKEN_TTL_S = 60
# Typed actions that need a card in EVERY state, like the always-confirm words above. Deleting a file from the
# printer's own storage cannot be undone from here (added with the printer page's Files section).
ALWAYS_CARD_ACTIONS = ("delete_file",)

# Typed actions that have a universal, profile-checked meaning. start / calibrate / jog / home / extrude /
# exclude_object do not: they are never pre-approved mid-print (idle: free; printing or paused: a card).
#
# `temp` JOINED THIS LIST, with the live controls. A temperature nudge is as reversible as a speed or flow change, and
# carding every one was the over-asking the card bar forbids. It passes unasked ONLY inside the profile's working band
# (nozzle 170-300, bed 40-110); OFF, or a cold target, mid-print still cards, because a heater switched off is the one
# temperature change that kills a print (the U1 pause with its heaters off).
PROFILED_ACTIONS = ("pause", "resume", "stop", "speed", "flow", "fan", "light", "temp")


#: *Load filament IS allowed in the app while a print is paused for filament run-out*, so he can reload and resume from the app.
#: Before this, every load mid-print was a raw `gcode` line outside the profile, so it carded, and the "Load filament" button on the
#: run-out card led to an approval for the one thing the pause exists for.
#:
#: NARROW ON PURPOSE: only while the printer reads `paused`, only when the hub's own reason for the pause is a run-out
#: (`pause_reason` kind below), and only these exact load forms, one tool each. Nothing else changes: a load while
#: printing, or for any other pause, still cards; a retract still cards; the 50 C bed floor still runs first. This is the
#: APP's rule for a tap by the owner in the app. It does not touch the Claude-side printer-safety hook, which is separate.
RUNOUT_PAUSE_KINDS = ("runout", "filament_change", "sensor")
RUNOUT_LOAD_FORMS = (
    re.compile(r"LOAD_FILAMENT(?: TOOL=\d{1,2})?"),                         # the generic Klipper load macro
)


def runout_load(forms: list[str], state: str, pause_kind: str | None) -> bool:
    """True when every form is a filament LOAD and the printer is paused because it ran out (decision 1a). Pure."""
    if state != "paused" or pause_kind not in RUNOUT_PAUSE_KINDS or not forms:
        return False
    return all(any(rx.fullmatch(f.strip().upper()) for rx in RUNOUT_LOAD_FORMS) for f in forms)


class DriverLike(Protocol):
    identity: dict[str, Any]

    def commands_for(self, action: str, args: dict[str, Any]) -> list[str]: ...

    async def current_state(self) -> str: ...
    async def send(self, action: str, args: dict[str, Any]) -> dict[str, Any]: ...


#: The one sanction `execute` accepts. See `auto_recovery_restart`.
AUTO_RECOVERY = "shutdown_auto_recovery"


def auto_recovery_restart(sanctioned: str | None, action: str, forms: list[str], state: str) -> bool:
    """True only for the automatic restart the user sanctioned. Exactly one `FIRMWARE_RESTART` line, sent as `gcode`, to a
    printer whose state is `error` (Klipper shut down), and only from `shutdown_incident`. Not RESTART, not M112, not on a
    working printer."""
    return (sanctioned == AUTO_RECOVERY and action == "gcode" and state == "error"
            and [f.strip().upper() for f in forms] == ["FIRMWARE_RESTART"])


@dataclass
class Result:
    status: int
    body: dict[str, Any] = field(default_factory=dict)


def _words(line: str) -> list[str]:
    return line.strip().split()


def gcode_lines(args: dict[str, Any]) -> list[str]:
    raw = str(args.get("line", ""))
    return [x for x in re.split(r"[\r\n]+", raw) if x.strip()]


# THE EMERGENCY STOP IS NEVER HELD FOR A CARD. The app asks "Are you sure?" itself, on the spot, and only then sends; the request
# says so with `confirmed_in_app: "emergency_stop"`. For exactly that request, a lone `M112` and nothing else, the hub sends at
# once with no 428 round trip. Everything else is unchanged: an `M112` typed into a console or sent by chat (no marker), an
# `M112` bundled with other lines, a restart, a cancel, a file delete, all still card. THREAT MODEL: accidents (a stray single
# tap); the two taps are the app's.
APP_ESTOP_MARK = "emergency_stop"


def app_confirmed_estop(body: dict[str, Any], action: str, forms: list[str]) -> bool:
    """True only for the app's confirmed Emergency stop: the marker, a `gcode` action, and exactly one line, `M112`."""
    if body.get("confirmed_in_app") != APP_ESTOP_MARK or action != "gcode" or len(forms) != 1:
        return False
    return [w.upper() for w in _words(forms[0])] == ["M112"]


def gcode_always_confirm(line: str) -> bool:
    w = _words(line)
    if not w:
        return False
    first = w[0].upper()
    # Match the command word anywhere a command can start, so "m112" and "  restart" are caught.
    return first in ALWAYS_CONFIRM_WORDS


def validate(action: str, args: dict[str, Any], universal: dict[str, Any] | None = None) -> None:
    """Contract argument ranges (from the profile file's universal list). Raises BadArgs (-> 422)."""
    universal = universal or Profiles().universal
    def num(key: str, lo: float, hi: float) -> float:
        try:
            v = float(args[key])
        except (KeyError, TypeError, ValueError):
            raise BadArgs(f"{key} is required and must be a number", f"Send {key} as a number.") from None
        if not lo <= v <= hi:
            raise BadArgs(f"{key} must be between {lo:g} and {hi:g}", f"Choose a value from {lo:g} to {hi:g}.")
        return v

    def pct_above_zero() -> float:
        """A speed or flow percentage. Only zero and below are refused, and that is not policy:
        Klipper's M220/M221 declare `above=0.`, and a Bambu speed setting is a positive level, so
        there is no printer here for which zero means anything. Every positive value is accepted
        and then CLASSIFIED -- outside the profile's range it is a card, not a refusal."""
        try:
            v = float(args["pct"])
        except (KeyError, TypeError, ValueError):
            raise BadArgs("pct is required and must be a number", "Send pct as a number.") from None
        if not math.isfinite(v) or v <= 0:
            raise BadArgs("pct must be above zero",
                          "A printer has no setting for zero speed or zero flow. Pick a percentage "
                          "above zero -- anything outside the usual range will ask you first.")
        return v

    if action not in ACTIONS:
        raise BadArgs(f"unknown action {action!r}", "Use one of: " + ", ".join(ACTIONS) + ".")
    if action in PCT_ACTIONS:
        pct_above_zero()
    elif action == "fan":
        if not str(args.get("name", "")):
            raise BadArgs("fan name is required", "Say which fan.")
        num("pct", 0, 100)
    elif action == "light":
        if not isinstance(args.get("on"), bool):
            raise BadArgs("light needs on: true or false", "Send on as true or false.")
        if args.get("mode") not in (None, "flashing") or (args.get("mode") and not args["on"]):
            raise BadArgs("light mode can only be flashing, with on: true", "Send mode flashing together with on true.")
    elif action == "jog":
        if str(args.get("axis", "")).upper() not in ("X", "Y", "Z"):
            raise BadArgs("axis must be X, Y or Z", "Pick X, Y or Z.")
        num("distance", -100, 100)
    elif action == "home":
        if str(args.get("axes", "")).upper() not in HOME_AXES:
            raise BadArgs("axes must be XY, Z or ALL", "Pick XY, Z or ALL.")
    elif action == "extrude":
        num("length", -200, 200)
    elif action == "exclude_object":
        names = args.get("names")
        if not isinstance(names, list) or not names or not all(isinstance(n, str) and n for n in names):
            raise BadArgs("names must be a list of object names", "Pick the objects to skip.")
    elif action == "temp":
        if not str(args.get("heater", "")):
            raise BadArgs("heater is required", "Say which heater.")
        num("target", 0, 350)
    elif action == "start":
        if not str(args.get("file", "")):
            raise BadArgs("file is required", "Pick a file to print.")
    elif action == "calibrate":
        if not str(args.get("kind", "")):
            raise BadArgs("kind is required", "Say which calibration.")
    elif action == "gcode":
        if not gcode_lines(args):
            raise BadArgs("line is required", "Type a G-code line.")
    elif action == "delete_file":
        if not str(args.get("path", "")):
            raise BadArgs("path is required", "Pick a file to delete.")
    elif action == "slot_colour":
        slot = args.get("slot")
        if isinstance(slot, bool) or not isinstance(slot, int) or slot < 0:
            raise BadArgs("slot is required and must be a whole number", "Say which reel slot.")
        if not re.fullmatch(r"#?[0-9A-Fa-f]{6}", str(args.get("colour_hex", "")).strip()):
            raise BadArgs("colour_hex must be six hex digits", "Pick a colour from the list.")


@dataclass
class Classification:
    needs_token: bool
    reason: str          # ok | allowlisted | always_confirm | irreversible | card_always | unknown_printer | not_in_profile | unverified
    detail: str = ""


def out_of_range(action: str, args: dict[str, Any], universal: dict[str, Any] | None) -> bool:
    """speed / flow outside the printer-safety range (50-150 / 80-120): always a card, whatever the state."""
    if universal is None or action not in PCT_ACTIONS:
        return False
    try:
        v = float(args.get("pct"))
    except (TypeError, ValueError):
        return False
    return not universal[action]["min"] <= v <= universal[action]["max"]


def classify(profile, action: str, args: dict[str, Any], forms: list[str], state: str,
             universal: dict[str, Any] | None = None) -> Classification:
    """The whole mid-print policy in one pure function.

    `forms` are the command forms the driver would send (for `gcode`, the raw lines). Pass unconfirmed
    mid-print only if every form is a verified entry in the printer's profile; otherwise a card.
    """
    if any(gcode_always_confirm(f) for f in forms):
        return Classification(True, "always_confirm")
    if action in ALWAYS_CARD_ACTIONS:
        return Classification(True, "irreversible")
    if out_of_range(action, args, universal):
        return Classification(True, "out_of_range")
    if action in PROFILED_ACTIONS:
        decision: Decision = profile.check(action, forms)
    elif action == "gcode":
        decision = profile.check(None, forms)
    else:
        decision = Decision(False, "unknown_printer" if not profile.known else "not_in_profile")
        decision.detail = action
    if decision.card_always:
        return Classification(True, "card_always", decision.detail)
    if state in ACTIVE_STATES and not decision.allowed:
        return Classification(True, decision.reason, decision.detail)
    return Classification(False, "allowlisted" if state in ACTIVE_STATES else "ok")


def _heater_words(heater: Any) -> str:
    """'heater_bed' -> 'bed', 'extruder1' -> 'nozzle 2': the words a person uses, never the Klipper object name."""
    h = str(heater or "").lower()
    if "bed" in h:
        return "bed"
    if "chamber" in h:
        return "chamber"
    m = re.fullmatch(r"(?:extruder|tool|nozzle)\D*(\d*)", h)
    if m:
        return f"nozzle {int(m.group(1)) + 1}" if m.group(1) else "nozzle"
    return "heater"


_ACTION_TITLES = {
    "start": "Start this print on {n}?", "calibrate": "Run a calibration on {n}?", "jog": "Move the print head on {n}?",
    "home": "Home the axes on {n}?", "extrude": "Move filament through the nozzle on {n}?",
    "exclude_object": "Skip objects in the print on {n}?", "delete_file": "Delete a file from {n}?",
    "slot_colour": "Change a reel's colour on {n}?",
    "stop": "Stop the print on {n}?", "pause": "Pause the print on {n}?", "resume": "Resume the print on {n}?",
    "speed": "Change the print speed on {n}?", "flow": "Change the flow rate on {n}?", "fan": "Change a fan on {n}?",
    "light": "Change the light on {n}?",
}


def _card_title(name: str, action: str, args: dict[str, Any], forms: list[str] | None) -> str:
    if action == "temp":
        part = _heater_words(args.get("heater"))
        target = args.get("target")
        try:
            off = float(target) == 0
        except (TypeError, ValueError):
            off = False
        return f"Turn the {part} heater off on {name}?" if off else f"Change the {part} temperature on {name}?"
    if action == "gcode":
        text = " ".join(forms or []).upper()
        if "M112" in text:
            return f"Emergency stop {name}?"
        if "FIRMWARE_RESTART" in text or re.search(r"\bRESTART\b", text):
            return f"Restart {name}'s controller?"
        return f"Send a custom command to {name}?"
    if action in _ACTION_TITLES:
        return _ACTION_TITLES[action].format(n=name)
    return f"Do this on {name}?"


EXPIRED_WORDS = {
    "token_expired": "That OK expired after a minute, so nothing was sent. Check it and tap Do it again.",
    "unknown_token": "That OK is no longer valid, so nothing was sent. Check it and tap Do it again.",
    "token_mismatch": "The printer changed since you were asked, so nothing was sent. Check it and tap Do it again.",
}


def describe_card(printer_id: str, action: str, args: dict[str, Any], state: str, reason: str,
                  forms: list[str] | None = None, name: str | None = None, token_problem: str = "") -> dict[str, str]:
    """Plain-English approval card shown by the app: title, what happens, why we are asking.

    `name` is the printer's real name (falls back to the id). `token_problem` is why a PREVIOUS "Do it" did not
    count; the clients only display title / what_happens / why_risky, so the reason leads `why_risky`."""
    card = _describe_card(name or printer_id, action, args, state, reason, forms)
    card["title"] = _card_title(name or printer_id, action, args, forms)
    if token_problem:
        card["why_risky"] = (EXPIRED_WORDS.get(token_problem, "That OK did not count, so nothing was sent. "
                                               "Check it and tap Do it again.") + " " + card["why_risky"])
    return card


def _describe_card(printer_id: str, action: str, args: dict[str, Any], state: str, reason: str,
                   forms: list[str] | None = None) -> dict[str, str]:
    if action == "gcode":
        what = f"Send this G-code line to {printer_id}: " + " / ".join(gcode_lines(args))
    elif action == "temp":
        part = _heater_words(args.get("heater"))
        try:
            off = float(args.get("target")) == 0
        except (TypeError, ValueError):
            off = False
        what = (f"Turn the {part} heater off on {printer_id}." if off else
                f"Set the {part} temperature on {printer_id} to {args.get('target')}°C.")
    elif action == "start":
        what = f"Start printing {args.get('file')} on {printer_id}."
        # A card says what it DOES. A mapped start does not just start a file, it commits each of the file's
        # colours to a named head -- which is the whole thing that went wrong and the one detail worth
        # reading before approving hours of filament.
        m = args.get("mapping")
        if isinstance(m, list) and m and all(isinstance(h, int) and not isinstance(h, bool) for h in m):
            pairs = ", ".join(f"colour {t + 1} from head {h + 1}" for t, h in enumerate(m))
            what += f" Printing {pairs}."
        trays = args.get("trays")
        if isinstance(trays, dict) and trays:
            # A multi-tool Bambu start names its trays (drivers/bambu_mapping.py): say which reel each colour uses.
            pairs = ", ".join(f"colour {k} from tray {v}" for k, v in sorted(trays.items(), key=lambda kv: str(kv[0])))
            what += f" Printing {pairs}."
    elif action == "calibrate":
        what = f"Run the {args.get('kind')} calibration on {printer_id}."
    elif action == "jog":
        what = f"Move the {str(args.get('axis')).upper()} axis on {printer_id} by {args.get('distance')} mm."
    elif action == "home":
        what = f"Home the {args.get('axes')} axes on {printer_id}."
    elif action == "extrude":
        what = (f"{'Push' if float(args.get('length') or 0) > 0 else 'Pull back'} "
                f"{abs(float(args.get('length') or 0)):g} mm of filament on {printer_id}.")
    elif action == "delete_file":
        name = str(args.get("path") or "").rsplit("/", 1)[-1]
        what = f"Delete {name} from {printer_id}'s own storage."
    elif action == "slot_colour":
        what = (f"Change the colour of slot {args.get('slot')} on {printer_id} to {args.get('colour_hex')}. "
                f"It does not touch the print.")
    elif action == "exclude_object":
        what = f"Skip these objects for the rest of the print on {printer_id}: " + ", ".join(args.get("names") or [])
    else:
        what = f"Run '{action}' on {printer_id}."
        if forms:
            what += " The command sent is: " + " / ".join(forms)
    if reason == "card_always":
        why = (f"{printer_id} cancels with its own command, which we have not verified as safe to send without "
               f"asking, so this always needs your confirmation. A cancelled print cannot be resumed.")
    elif reason == "irreversible" and action == "delete_file":
        why = ("A file deleted from the printer cannot be brought back from here. Any copy PrinterPilot keeps on this "
               "Mac is not touched.")
    elif reason == "always_confirm":
        why = "This restarts or emergency-stops the printer's controller and always needs your confirmation."
    elif reason == "out_of_range":
        why = (f"{action} {args.get('pct')}% is outside the range that is safe to change without asking, "
               f"so we are checking with you first.")
    elif action == "temp" and state in ACTIVE_STATES:
        why = (f"{printer_id} is {state} right now, and this temperature is outside the range we change without "
               f"asking. Turning a heater off or down this far mid-print can freeze the nozzle or loosen the part.")
    elif action == "exclude_object" and state in ACTIVE_STATES:
        why = (f"{printer_id} is {state} right now. Skipping an object cannot be undone for this print, and "
               f"picking the wrong one throws away good work.")
    elif reason == "unknown_printer":
        why = (f"We do not have a verified list of safe commands for this type of printer yet, so we ask before "
               f"sending anything while it is {state}.")
    elif reason == "unverified":
        why = (f"We have not verified this command on this printer yet, and it is {state} right now, so we are "
               f"asking first.")
    elif state in ACTIVE_STATES:
        why = (f"{printer_id} is {state} right now. This action is not one of the few that are known safe "
               f"mid-print for this printer, and it could ruin the print.")
    else:
        why = "This changes the printer in a way that is hard to undo."
    return {"title": "", "what_happens": what, "why_risky": why}


class Executor:
    def __init__(self, get_driver: Callable[[str], DriverLike | None], audit: AuditLog | None = None,
                 clock: Callable[[], float] = time.time,
                 kill_switch: Callable[[], bool] = paths.kill_switch_active,
                 profiles: Profiles | None = None, ledger: Ledger | None = None,
                 on_sent: Callable[[str, str, dict[str, Any], list[str]], None] | None = None,
                 pause_kind: Callable[[str], str | None] | None = None):
        self.ledger = ledger
        # Why the hub thinks this printer is paused (`Manager.pause_kind`), for `runout_load`. None: never lifts a card.
        self.pause_kind = pause_kind
        # Told after a command was really SENT and the printer took it (200), never after a card or a refusal. Observation
        # only, exactly like `_ledger_note`: it cannot change a decision or a response and a fault in it is swallowed.
        # Its one customer is `shutdown_incident`, which must learn that a person approved a FIRMWARE_RESTART.
        self.on_sent = on_sent
        self.profiles = profiles or Profiles()
        self._get_driver = get_driver
        self.audit = audit or AuditLog()
        self._clock = clock
        self._kill = kill_switch
        self._tokens: dict[str, tuple[str, float]] = {}

    # ---- confirm tokens ----------------------------------------------------------------
    @staticmethod
    def _binding(printer_id: str, action: str, args: dict[str, Any], state: str) -> str:
        blob = json.dumps({"p": printer_id, "a": action, "g": args, "s": state}, sort_keys=True)
        return hashlib.sha256(blob.encode()).hexdigest()

    def _issue(self, binding: str) -> str:
        now = self._clock()
        self._tokens = {t: v for t, v in self._tokens.items() if v[1] > now}
        tok = secrets.token_urlsafe(24)
        self._tokens[tok] = (binding, now + TOKEN_TTL_S)
        return tok

    def _redeem(self, token: str, binding: str) -> str:
        """Return '' if the token is good (and consume it), else the reason it is not."""
        entry = self._tokens.get(token)
        if entry is None:
            return "unknown_token"
        want, expires = entry
        if self._clock() >= expires:
            self._tokens.pop(token, None)
            return "token_expired"
        if want != binding:
            return "token_mismatch"  # kept: a wrong-binding attempt must not burn the real token
        self._tokens.pop(token, None)
        return ""

    def _ledger_note(self, printer_id: str, action: str, args: Any, token: Any, status: int, decision: str,
                     payload: dict[str, Any], extra: dict[str, Any]) -> None:
        """Mirror the audited command into the Ledger when a print is live. Observation only: it can never
        change a decision or a response, and a ledger failure is swallowed (the ledger reports it itself)."""
        if self.ledger is None:
            return
        try:
            aid = self.ledger.live_attempt(printer_id)
            if aid is None:
                return
            tok = payload.get("confirm_token") or token    # a card id is a hash of the token, never the token
            card = hashlib.sha256(str(tok).encode()).hexdigest()[:16] if tok else None
            self.ledger.record_command(aid, action, args if isinstance(args, dict) else {"args": str(args)},
                                       card, extra.get("actual_state"), f"{decision} ({status})" + (f" [printer: {extra['printer_outcome']}]"
                                                              if extra.get("printer_outcome") else ""))
            if decision == "sent" and token and extra.get("classification") not in ("ok", "allowlisted"):
                self.ledger.note_intervention(aid, "approval")      # a human approved a card for this command
        except Exception:
            pass

    # ---- main entry -----------------------------------------------------------------------
    async def _cold_resume(self, drv) -> tuple[str, str] | None:
        """``(reason, fix)`` when the printer reports a bed target under 50 C, else None. A printer that reports no bed
        target at all is not refused: there is nothing to judge it by. ``status`` shows that as 0, so a driver with a
        ``resume_bed_target`` is asked for the figure to judge."""
        try:
            p = await drv.status()
            target = float(p["temps"]["bed"]["target"])
        except (DriverError, KeyError, TypeError, ValueError):
            return None
        judged = getattr(drv, "resume_bed_target", None)
        if judged is not None:
            target = judged()
        if target is None or target >= bed_floor.FLOOR_C:
            return None
        wanted = None
        name = str((p.get("job") or {}).get("file") or "")
        reader = getattr(drv, "bed_reading", None)
        if name and reader is not None:
            try:
                wanted = (await reader(name)).print_bed_c
            except DriverError:
                pass
        now = f"set to {target:g}°C" if target > 0 else "off"
        first = f"Set the bed to {wanted:g}°C (what this file prints at)" \
            if wanted is not None and wanted >= bed_floor.FLOOR_C else "Set the bed to 50°C or more"
        return (f"The bed is {now}, and PrinterPilot does not print with the bed under 50°C. Nothing was sent.",
                f"{first}, wait for it to warm, then resume." + getattr(drv, "RESUME_REFUSED_HINT", ""))

    async def execute(self, printer_id: str, body: dict[str, Any], *, sanctioned: str | None = None) -> Result:
        """`sanctioned` is a KEYWORD that only Python callers inside the hub can pass; no HTTP body reaches it. Its one value is `AUTO_RECOVERY`: `shutdown_incident`'s automatic FIRMWARE_RESTART of
        a printer that shut itself down mid-print or while the hub was holding its bed warm. It lifts the confirm card for exactly that one line, on a printer that reads `error`, and nothing
        else: every other check (kill switch, state, audit) still runs."""
        action = str(body.get("action", ""))
        args = body.get("args") or {}
        # The reprint sheet in shipped apps spells the file of a start "filename" (StartFlow.args, `fileKey`).
        if action == "start" and isinstance(args, dict) and not args.get("file") and args.get("filename"):
            args = {**args, "file": args["filename"]}
        expect = body.get("expect_state")
        token = body.get("confirm_token")
        base = {"printer": printer_id, "action": action, "args": args, "expect_state": expect,
                "token_used": bool(token)}

        def done(status: int, decision: str, payload: dict[str, Any], **extra: Any) -> Result:
            self.audit.write(**base, decision=decision, http_status=status, **extra)
            self._ledger_note(printer_id, action, args, token, status, decision, payload, extra)
            return Result(status, payload)

        if self._kill():
            return done(503, "blocked_kill_switch", {
                "error": "kill_switch", "reason": "The PrinterPilot kill switch is on, so commands are paused.",
                "fix": "Status and cameras still work. To turn it off, delete the kill_switch_printerpilot and "
                       "kill_switch files in the .claude folder on the Mac that runs the hub."})
        drv = self._get_driver(printer_id)
        if drv is None:
            return done(404, "unknown_printer", {"error": "not_found", "reason": "No such printer."})
        if not isinstance(args, dict):
            return done(422, "rejected_bad_args", {"error": "bad_request", "reason": "args must be an object."})
        try:
            validate(action, args, self.profiles.universal)
        except BadArgs as e:
            return done(422, "rejected_bad_args", {"error": "bad_request", "reason": e.reason, "fix": e.fix})
        if not expect:
            return done(422, "rejected_no_expect_state", {
                "error": "bad_request", "reason": "expect_state is required.",
                "fix": "Send the state the app is showing, so the hub can refuse if it changed."})
        try:
            state = await drv.current_state()
        except DriverError as e:
            return done(502, "failed_state_read", {"error": "printer_unreachable", "reason": e.reason, "fix": e.fix})
        if state == "offline":
            return done(502, "blocked_offline", {
                "error": "printer_unreachable", "reason": "The hub cannot see this printer right now.",
                "fix": "Check the printer is on and on the network."}, actual_state=state)
        if state != expect:
            return done(409, "blocked_state_mismatch", {
                "error": "state_changed", "reason": "The printer changed under you. Nothing was sent.",
                "expected": expect, "actual": state}, actual_state=state)

        # What would actually be sent? Pure: nothing goes to the printer here.
        try:
            forms = gcode_lines(args) if action == "gcode" else drv.commands_for(action, args)
        except Unsupported as e:
            return done(422, "rejected_unsupported", {"error": "unsupported", "reason": e.reason, "fix": e.fix},
                        actual_state=state)
        except BadArgs as e:
            return done(422, "rejected_bad_args", {"error": "bad_request", "reason": e.reason, "fix": e.fix},
                        actual_state=state)
        if action == "slot_colour" and len(forms) == 1:
            base["form"] = forms[0]          # the canonical form, so the audit line says exactly what was (or would be) sent
        # A REEL THE RUNNING JOB IS USING KEEPS ITS COLOUR (wave 3a). Not a card: even a confirmed one must not change what
        # the printer believes is loaded under a running print. Checked before the card so none is ever issued for it.
        locked = drv.colour_locked(args) if action == "slot_colour" and state in ACTIVE_STATES \
            and getattr(drv, "colour_locked", None) is not None else None
        if locked:
            return done(409, "blocked_slot_in_use", {
                "error": "slot_in_use", "reason": locked, "fix": "Change this colour after the print."},
                actual_state=state)
        # NOTHING PRINTS WITH THE BED UNDER 50 C (bed_floor.py). A refusal, not a card: there is no approval route for
        # this one (the printer safety rules, "the one exception to nothing is banned").
        cold_start = bed_floor.cold_start_in(forms) if action == "gcode" else None
        if cold_start is not None:
            return done(422, "rejected_bed_floor", {
                "error": "bed_floor", "reason": f"PrinterPilot does not start a print with the bed at {cold_start:g}°C: "
                                                "under 50°C the first layer will not stick.",
                "fix": "Choose 50°C or more."}, actual_state=state)
        cold = bed_floor.cold_bed_in(forms) if state in ("printing", "paused") else None
        if cold is not None:
            return done(422, "rejected_bed_floor", {
                "error": "bed_floor", "reason": f"PrinterPilot does not set the bed to {cold:g}°C while a print is on "
                                                "it: under 50°C the print can come loose.",
                "fix": "Choose 50°C or more, or switch the bed off once the print has finished."}, actual_state=state)
        # A FAILED BED SCAN MUST BE FOLLOWED BY A RESTART (host_watch.py). A refusal, not a card: the way
        # on is the restart, and the printer's own proof that the sensor stopped lifts it.
        check = getattr(drv, "start_refusal", None)
        if check is not None and state not in ACTIVE_STATES and (action == "start" or (action == "gcode" and any(_STARTS_PRINT.match(f) for f in forms))):
            no = await check()
            if no is not None:
                return done(422, "rejected_needs_restart", {"error": "needs_restart", "reason": no[0], "fix": no[1]},
                            actual_state=state)
        # CARRYING A PAUSED PRINT ON is printing: a bed that idled off, or was turned down, is set first, by the person.
        # The hub does not heat it for them.
        if state == "paused" and (action == "resume" or (action == "gcode" and bed_floor.resumes(forms))):
            held = await self._cold_resume(drv)
            if held is not None:
                return done(422, "rejected_bed_floor", {"error": "bed_floor", "reason": held[0], "fix": held[1]},
                            actual_state=state)
        profile = self.profiles.for_printer(drv.identity)
        cls = classify(profile, action, args, forms, state, self.profiles.universal)
        needs_token, why = cls.needs_token, cls.reason
        if needs_token and auto_recovery_restart(sanctioned, action, forms, state):
            needs_token, why = False, "auto_recovery"
        if needs_token and app_confirmed_estop(body, action, forms):
            needs_token, why = False, "app_confirmed_estop"
        if needs_token and action == "gcode" and why not in ("always_confirm",):
            try:
                kind = self.pause_kind(printer_id) if self.pause_kind is not None else None
            except Exception:      # noqa: BLE001 - an unknown reason never lifts a card
                kind = None
            if runout_load(forms, state, kind):
                needs_token, why = False, "runout_load"
        if needs_token:
            binding = self._binding(printer_id, action, args, state)
            bad = ""
            if token:
                bad = self._redeem(str(token), binding)
                if not bad:
                    needs_token = False
            if needs_token:
                new = self._issue(binding)
                return done(428, "confirm_required", {
                    "error": "confirm_required", "confirm_token": new, "expires_in_s": TOKEN_TTL_S,
                    "card": describe_card(printer_id, action, args, state, why, forms,
                                          name=str((getattr(drv, "identity", None) or {}).get("name") or "") or None, token_problem=bad),
                    **({"token_problem": bad} if bad else {})},
                    actual_state=state, classification=why, token_problem=bad or None)

        try:
            result = await drv.send(action, args)
        except Unsupported as e:
            return done(422, "rejected_unsupported", {"error": "unsupported", "reason": e.reason, "fix": e.fix},
                        actual_state=state)
        except BadArgs as e:
            return done(422, "rejected_bad_args", {"error": "bad_request", "reason": e.reason, "fix": e.fix},
                        actual_state=state)
        except PrinterOffline as e:
            return done(502, "failed_offline", {"error": "printer_unreachable", "reason": e.reason, "fix": e.fix},
                        actual_state=state)
        except DriverError as e:
            return done(502, "failed_driver", {"error": "printer_error", "reason": e.reason, "fix": e.fix},
                        actual_state=state)
        # A driver that can SEE what the printer did about a command says so in `outcome`. A printer that refused, or
        # did nothing, is not a success: the app shows a 2xx as done, so this is a plain error instead, and the audit
        # line and the print's command timeline both carry the outcome word. (Skip objects on a Bambu.)
        outcome = result.get("outcome") if isinstance(result, dict) else None
        if outcome == "unconfirmed":
            # The printer did not answer and the driver cannot tell whether it acted (a Bambu still showing an OLD
            # "command verification failed" warning). Not a success the app would show as done, and not "nothing changed"
            # either, which could be false for a Stop that worked: its own words, and check the screen.
            return done(502, "sent_unconfirmed", {
                "error": "printer_did_not_confirm",
                "reason": str(result.get("reason") or "No confirmation from the printer."),
                "fix": str(result.get("fix") or "Check the printer's screen to see whether it did.")},
                actual_state=state, classification=why, printer_outcome=outcome,
                printer_reply=result.get("printer_reply"))
        if outcome in ("rejected", "no_effect"):
            # `refusal` names WHY a printer refused when the driver knows (a Bambu that only takes signed commands:
            # "signed_commands_only"). It reaches the app and the audit line, so a refusal is never read as "no effect".
            refusal = result.get("refusal") if isinstance(result.get("refusal"), str) else None
            return done(502, "sent_" + outcome, {
                "error": "printer_did_not_act",
                "reason": str(result.get("reason") or "The printer did not do it."),
                # A driver that knows WHY the printer refused (a Bambu demanding signed commands) says what to do
                # about it; "try again" would only be refused again.
                "fix": str(result.get("fix") or "Nothing changed on the print. Check the printer's screen, then try again."),
                **({"refusal": refusal} if refusal else {})},
                actual_state=state, classification=why, printer_outcome=outcome,
                printer_reply=result.get("printer_reply"), **({"refusal": refusal} if refusal else {}))
        if self.on_sent is not None:
            try:
                self.on_sent(printer_id, action, args, forms)
            except Exception:      # noqa: BLE001 - a listener's bug is never the command's failure
                pass
        body_out: dict[str, Any] = {"ok": True, "state": state, "result": result}
        if isinstance(result, dict) and isinstance(result.get("response"), str):
            body_out["response"] = result["response"]   # the printer's reply text, for the console
        return done(200, "sent", body_out, actual_state=state, classification=why,
                    **({"printer_outcome": outcome, "printer_reply": result.get("printer_reply")}
                       if outcome == "accepted" else {}))
