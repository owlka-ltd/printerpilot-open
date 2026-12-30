"""THE HUB ANSWERS ONCE FOR BOTH APPS: the verdict line, each printer's group and freshness, and the action cards.

The redesign's navigation and verdict rules. The iPhone and
the Mac used to work out "does this printer need me?" each in their own code, and drifted. Now the hub decides and both
apps draw what it says, so the phone, the Mac, the widget and a notification cannot disagree.

THE ONE RULE THIS FILE KEEPS: **a card may only name an action if the button for that action is on the card.** Every
card is built from `CATALOGUE` below, and `test_overview_cards.py` walks every sentence the catalogue can produce and
fails on one that names an action with no button for it.

FRESHNESS. Each printer carries `heard_at` (when the hub last heard from the printer). The apps count the age THEMSELVES
from it, so a printer goes "not connecting" on its own if the hub also falls silent. One line, 20 s (`THRESHOLDS`): under
it an app says "Updated just now", over it it names the printer that is not connecting. The hub applies the same rule at serve time so a fresh answer is already right.

WHAT THIS NEVER DOES: send anything to a printer. It reads the printer dicts the manager already built. Every button
names an app action; the apps carry it out through the existing paths (the executor's allowlist and confirm cards,
the queue's refusals, the 50 C bed floor). A button here is never an approval.

Pure apart from `Tracker`, which remembers what each printer was last doing so a printer lost MID-PRINT is told apart
from one that was simply switched off (settled question 2: a switched-off printer is not flagged).
"""
from __future__ import annotations

import re
import threading
from datetime import datetime, timezone
from typing import Any, Callable

#: Seconds. Over `stale_s` a printer is NOT CONNECTING (grey card, named on the Printers line); over `lost_s` while it was
#: printing, a "Lost contact ... mid-print" card. ONE 20 s line. `amber_s` is kept equal to it only
#: for installed apps that still read the pair; today's apps use their own 20 s whatever a hub sends.
THRESHOLDS = {"amber_s": 20, "stale_s": 20, "lost_s": 120}

GROUPS = ("needs_you", "check_needed", "done", "on_track", "ready", "off")
#: "Done" (the print finished and its part is still on the plate) is the user's hand needed, so it counts in the headline, but it is
#: not an alarm: no card, no red. An older app does not know the word and draws it like any other unknown group.
COUNTS_AS_NEEDS = ("needs_you", "check_needed", "done")

#: Worst first: a print stopped by a fault, then a paused print, then a "check needed", then anything about an idle
#: printer.
SEVERITY_RANK = {"fault": 0, "lost": 0, "paused": 1, "check": 2, "idle": 3, "done": 3, "info": 4}

#: Every action a button may carry, and what the apps do with it. The apps map each word to an EXISTING path; nothing
#: here is a new printer command. `confirm` actions are always asked about first in the app ("are you sure").
ACTIONS: dict[str, str] = {
    "pause": "POST /v1/printers/{id}/commands pause (allowlisted mid-print)",
    "resume": "POST /v1/printers/{id}/commands resume",
    "stop": "POST /v1/printers/{id}/commands stop, after the app's own 'are you sure' naming what is lost",
    "load_filament": "open the printer page at Filament (Load there is the existing per-slot / per-feeder load)",
    "open_camera": "open the full-screen camera on this printer",
    "skip_object": "open the plate map (Control > Skip an object)",
    "its_fine": "DELETE /v1/printers/{id}/alerts?scope=live&id=<alert> (stops this one check for this one print)",
    "restart_and_reheat": "FIRMWARE_RESTART through the existing approval card; the hub reheats the bed after",
    "restart": "FIRMWARE_RESTART through the existing approval card",
    "restart_anyway": "FIRMWARE_RESTART after a heater fault, through the existing approval card (the user's own approval)",
    "plan_resume": "open the 'plan a resume' explanation (it automates nothing)",
    "see_error": "show the printer's own words for the fault",
    "clear": "DELETE /v1/printers/{id}/alerts?scope=live (and ?id= for one card)",
    "dealt_with": "hide this card on this device until the printer leaves the error state; sends nothing",
    "dismiss": "DELETE /v1/printers/{id}/alerts?scope=live&id=<alert>",
    "find_again": "open the printer's connection settings to re-scan and re-point it (Reconnect)",
    "check_notifications": "open Settings > Notifications",
    "kill_switch_help": "say how the kill switch is turned off (it is the owner's to switch, not the app's)",
}

#: The words a card may NOT use unless the matching button is on it. Lower-case substrings -> required action.
#: Pinned by `test_overview_cards.py::test_no_card_names_an_action_without_its_button`.
ACTION_WORDS: dict[str, tuple[str, ...]] = {
    "resume": ("resume", "plan_resume"),       # after a restart the print cannot simply resume; Plan a resume is the door
    "plan a resume": ("plan_resume",),
    "load more": ("load_filament",),
    "load filament": ("load_filament",),
    "needs a restart": ("restart", "restart_and_reheat", "restart_anyway"),
    "restart it": ("restart", "restart_and_reheat", "restart_anyway"),
    "open the camera": ("open_camera",),
    "clear it": ("clear", "dismiss", "dealt_with"),
    "skip": ("skip_object",),
}


def _button(action: str, label: str, style: str = "normal", confirm: str | None = None,
            args: dict[str, Any] | None = None) -> dict[str, Any]:
    assert action in ACTIONS, action
    b: dict[str, Any] = {"action": action, "label": label, "style": style}
    if confirm:
        b["confirm"] = confirm
    if args:
        b["args"] = args
    return b


def _parse(at: Any) -> float | None:
    if not at:
        return None
    try:
        return datetime.fromisoformat(str(at).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).isoformat().replace("+00:00", "Z")


def _at_text(at: Any) -> str | None:
    """A card's `at` is ISO text on the wire. `pause_reason.at` is an epoch number (the log pins the pause in seconds),
    and passed through as-is it failed the Mac's whole overview read. Text passes through unchanged."""
    if at is None or isinstance(at, bool):
        return None
    if isinstance(at, (int, float)):
        return _iso(float(at)) if at > 0 else None
    return str(at) or None


def age_words(seconds: float) -> str:
    """'3 s', '4 min', '2 h', '3 days'. The same words both apps use for "Updated N ago"."""
    s = max(0, int(seconds))
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60} min"
    if s < 48 * 3600:
        return f"{s // 3600} h"
    return f"{s // 86400} days"


def span_words(seconds: float) -> str:
    """A LENGTH OF TIME in words for a sentence: '12 min', '35 hours', '3 days'. Never a bare minute count past an hour:
    "about 820 min" read as a fresh problem when it had been standing for a day and a half."""
    s = max(0, int(seconds))
    if s < 3600:
        return f"{max(1, s // 60)} min"
    if s < 48 * 3600:
        h = s // 3600
        return f"{h} hour" + ("" if h == 1 else "s")
    return f"{s // 86400} days"


#: The recorder's sentence carries a minute count worked out when it was written ("for about 820 min while it is printing").
_ABOUT_MIN = re.compile(r"\babout (\d+) (min|hours?|days?)\b")
_UNIT_S = {"min": 60, "hour": 3600, "day": 86400}


def _age_text(text: Any, at: Any, now: float | None) -> Any:
    """A card's sentence with any "about N min" counted from when the problem FIRST began (`at`, the alert's first-seen time,
    which survives a hub restart) and said in hours or days. A counter that restarted with the hub told the user a 35-hour-old
    fault was 820 minutes old. Text without such a phrase, or with no usable `at`, is returned unchanged."""
    if not isinstance(text, str) or now is None:
        return text
    began = _parse(_at_text(at))
    if began is None or not _ABOUT_MIN.search(text):
        return text
    return _ABOUT_MIN.sub(lambda m: "about " + span_words(max(now - began, int(m.group(1)) * _UNIT_S[m.group(2).rstrip("s")])),
                          text, count=1)


def age_text_of_alerts(alerts: list[dict[str, Any]], now: float) -> list[dict[str, Any]]:
    """THE SAME AGE ON EVERY SURFACE: a recorder / camera alert's own sentence ("about 13 hours", worked out when it was
    written) is re-counted from when the problem began, exactly as the overview card's body is, so the printer page's alert and
    the Home strip say the same words. Other alerts are returned untouched."""
    out = []
    for a in alerts:
        if str(a.get("id") or "").startswith("recording-stopped") and isinstance(a.get("text"), str):
            a = {**a, "text": _age_text(a["text"], a.get("at"), now)}
        out.append(a)
    return out


_TITLE_ECHO = re.compile(r"^Paused for a (?:colour|filament) change\.\s*", re.I)


def _without_title_echo(text: str | None) -> str | None:
    """The card's title already says "paused for a colour change"; its body does not say it again, only what to do."""
    if not isinstance(text, str):
        return text
    return _TITLE_ECHO.sub("", text).strip() or None


def _stop_confirm(p: dict[str, Any]) -> str:
    """"Stop and lose 3 h 20 m of printing?" -- the confirm names what is lost (section 4)."""
    name = p.get("name") or "this printer"
    elapsed = (p.get("job") or {}).get("elapsed_s")
    try:
        mins = int(float(elapsed) // 60) if elapsed is not None else 0
    except (TypeError, ValueError):
        mins = 0
    if mins >= 60:
        lost = f"{mins // 60} h {mins % 60} m"
    elif mins > 0:
        lost = f"{mins} min"
    else:
        return f"Stop the print on {name}? It cannot be resumed."
    return f"Stop the print on {name} and lose {lost} of printing? It cannot be resumed."


def _live_alerts(p: dict[str, Any]) -> list[dict[str, Any]]:
    """Alerts still being reported (not the resolved notes the bell keeps), newest first, info excluded."""
    rows = [a for a in (p.get("alerts") or [])
            if a.get("live", True) is not False and a.get("level") != "info"
            and not a.get("resolved_at") and not a.get("resolution")]
    return sorted(rows, key=lambda a: str(a.get("at") or ""), reverse=True)


def placement_of(p: dict[str, Any]) -> str:
    """WHERE THE APP DRAWS A CARD. A problem sits BESIDE a live print, never in place of it (the H3C's camera warning replaced the
    printing card, so a 97%-done print showed no progress and no finish time). "beside" while the printer is printing or paused,
    "replace" otherwise. An older app ignores the key and keeps its own rule."""
    return "beside" if str(p.get("state") or "") in ("printing", "paused") else "replace"


def _card(p: dict[str, Any], *, kind: str, severity: str, title: str, body: str | None,
          buttons: list[dict[str, Any]], at: Any = None, alert_id: str | None = None,
          short: str = "needs you", pill: str | None = None, printer_only: bool = False) -> dict[str, Any]:
    """``pill``: when set, the words the apps put in the printer's status pill in place of their own "<state> · needs you".
    ``printer_only``: the card's words send him to the printer's own screen because no button here can act on it."""
    pid = str(p.get("id") or "")
    return {"id": f"{pid}|{kind}|{alert_id or ''}", "printer_id": pid, "printer_name": p.get("name") or pid,
            "kind": kind, "severity": severity, "title": title, "body": body, "at": _at_text(at),
            "alert_id": alert_id, "short": short, "pill": pill, "buttons": buttons,
            "placement": placement_of(p), "printer_only": printer_only}


#: What each button needs the printer to be able to do. A button whose action the printer cannot take is not drawn, because
#: a button that can only fail is worse than none (spec principle 3). Actions not listed here need nothing. A printer whose
#: dict carries no `capabilities` at all is not filtered (an older source that never said).
BUTTON_NEEDS: dict[str, tuple[str, ...]] = {
    "pause": ("pause",), "resume": ("resume",), "stop": ("stop",), "load_filament": ("load", "resume"),
    "skip_object": ("skip_objects",),
}


def can_act(p: dict[str, Any], action: str) -> bool:
    caps = p.get("capabilities")
    if caps is None:
        return True
    need = BUTTON_NEEDS.get(action)
    return need is None or any(c in caps for c in need)


def _runout_way_out(p: dict[str, Any]) -> str:
    """The real way out of a run-out the app cannot act on. Bambu has Handy, so it is named; any other printer has its screen."""
    where = "On the printer or in Bambu Handy" if str(p.get("family") or p.get("brand") or "").lower().startswith("bambu") \
        else "On the printer"
    return f"{where}: use filament from another slot, then tap Resume."


def _filter_buttons(p: dict[str, Any], card: dict[str, Any]) -> dict[str, Any]:
    """Drop the buttons the printer cannot carry out. If that leaves nothing that acts (a Bambu H3C run-out: the app can
    neither load nor resume it), the card says what to do on the printer instead of offering a dead end."""
    kept = [b for b in card["buttons"] if can_act(p, b["action"])]
    if len(kept) == len(card["buttons"]):
        return card
    card = {**card, "buttons": kept}
    acts = [b for b in kept if b["action"] not in ("open_camera", "dismiss", "dealt_with", "clear", "its_fine")]
    if not acts and card["kind"] in ("paused_runout", "paused", "paused_colour"):
        base = (card.get("body") or "").strip()
        way = _runout_way_out(p) if card["kind"] == "paused_runout" else (
            "On the printer's own screen, check it, then tap Resume." if card["kind"] != "paused_colour" else
            "On the printer or in the maker's app: change the filament, then tap Resume.")
        card["body"] = (base + " " + way).strip()
        card["printer_only"] = True
        if p.get("cameras") and not any(b["action"] == "open_camera" for b in kept):
            card["buttons"] = [*kept, _button("open_camera", "Open camera")]
    return card


# ---------------------------------------------------------------------------------------------------- the catalogue
_RUNOUT_KINDS = ("runout", "filament_change", "sensor")
_KLIPPY_IDS = ("klippy-shutdown", "klippy-error")
_EMERGENCY = re.compile(r"\bM112\b|emergency stop", re.I)


def _bed_holding(p: dict[str, Any]) -> str:
    bed = (p.get("temps") or {}).get("bed") or {}
    try:
        t = float(bed.get("target") or 0)
    except (TypeError, ValueError):
        t = 0
    return f" The bed is holding at {t:g}°." if t >= 50 else ""


def cards_for(p: dict[str, Any], *, incident: dict[str, Any] | None = None,
              heater_fault: Callable[[str], str | None] | None = None,
              lost_mid_print: bool = False, now: float | None = None,
              extras: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Every open action card for one printer, worst first, with the buttons this printer can really carry out. Pure.

    ``extras`` (wave 3) is what `print_notices` keeps for this printer: the standing AMS damp reminders, which reel
    run-out cards are dismissed or past, and the frozen notification pictures. None: exactly the cards as before."""
    cards = _cards_for(p, incident=incident, heater_fault=heater_fault, lost_mid_print=lost_mid_print, now=now)
    if extras and p.get("online"):
        cards = cards + notice_cards(p, extras, now=now)
        cards.sort(key=lambda c: SEVERITY_RANK.get(c["severity"], 9))
        cards = [_with_picture(c, extras) for c in cards]
    return [_filter_buttons(p, c) for c in cards]


# ---------------------------------------------------------------------------------------------------- wave 3 cards
#: Which notification's picture a card shows (feature c): the card for a paused print shows the photo its "paused"
#: push carried, and so on. Kinds not listed show none.
CARD_PICTURE_EVENT = {"paused": "print_paused", "paused_runout": "print_paused", "paused_colour": "print_paused",
                      "error": "print_error", "printer_shutdown": "print_error", "heater_fault": "print_error",
                      "emergency_stop": "print_error", "needs_restart": "print_error",
                      # A plain alert card shows a picture only from the push that carried THAT alert (matched by id).
                      "alert": "alert"}


def _with_picture(card: dict[str, Any], extras: dict[str, Any]) -> dict[str, Any]:
    """The card's `picture_url`: the frozen picture of the notice that announced this same situation, or nothing.
    `extras["picture_for"](event, at, alert_id)` does the looking up; an older app ignores the key."""
    look = extras.get("picture_for")
    event = CARD_PICTURE_EVENT.get(card["kind"])
    if look is None or event is None:
        return card
    try:
        url = look(event, card.get("at"), card.get("alert_id"))
    except Exception:            # noqa: BLE001 - a picture is a nicety; it must never hide the card
        url = None
    return {**card, "picture_url": url} if url else card


def _clock_words(at: Any, now: float | None = None) -> str | None:
    """"03:40", or "Tue 03:40" when it is not within the next 20 hours. Local time of this Mac."""
    import time as _time
    ts = _parse(_at_text(at))
    if ts is None:
        return None
    dt = datetime.fromtimestamp(ts)
    ref = _time.time() if now is None else now
    return dt.strftime("%H:%M") if abs(ts - ref) < 20 * 3600 else dt.strftime("%a %H:%M")


def _same_reel_elsewhere(p: dict[str, Any], m: dict[str, Any]) -> dict[str, Any] | None:
    """A Bambu's auto refill: another loaded tray with the same material and colour, which should take over."""
    if not str(p.get("family") or p.get("brand") or "").lower().startswith("bambu"):
        return None
    kind, colour = str(m.get("type") or "").upper(), str(m.get("colour_hex") or "").upper()
    if not kind or not colour:
        return None
    for o in p.get("materials") or []:
        if (isinstance(o, dict) and o.get("slot") != m.get("slot") and str(o.get("type") or "").upper() == kind
                and str(o.get("colour_hex") or "").upper() == colour and o.get("slot") != 254):
            return o
    return None


def runs_out_words(p: dict[str, Any], m: dict[str, Any], now: float | None = None) -> tuple[str, str]:
    """(title, body) of the `reel_runs_out` card and its push. "U1: Head 2 runs out at about 74% (around 03:40)"."""
    name = p.get("name") or p.get("id") or "The printer"
    label = m.get("label") or f"Slot {m.get('slot')}"
    ro = m.get("runs_out") or {}
    verb = "may run out" if ro.get("verdict") == "tight" else "runs out"
    frac = ro.get("at_progress")
    where = (f" at about {round(float(frac) * 100)}%" if isinstance(frac, (int, float)) and not isinstance(frac, bool)
             and 0 < frac < 1 else " during this print")
    clock = _clock_words(ro.get("at"), now)
    title = f"{name}: {label} {verb}{where}" + (f" (around {clock})" if clock else "")
    body = "Load a fresh reel before then, or the printer will pause for it."
    other = _same_reel_elsewhere(p, m)
    if other is not None:
        # The H3C's refill failed on a loose reel end so the warning stays even when one should take over.
        body += f" {other.get('label') or 'Another slot'} has the same filament and should take over."
    return title, body


def notice_cards(p: dict[str, Any], extras: dict[str, Any], now: float | None = None) -> list[dict[str, Any]]:
    """The wave 3 cards: `ams_damp` and `reel_runs_out`. Both sit BESIDE a live print (`placement_of`), never in its
    place. Their buttons are the existing one-card Clear (`dismiss` with the card's own id), which the hub turns into a
    snooze, a done or a dismiss (`HubState.clear_alerts` -> `print_notices`). Pure."""
    from . import ams_dry                                   # local: overview stays importable on its own
    name = p.get("name") or p.get("id") or "The printer"
    out: list[dict[str, Any]] = []
    for row in extras.get("ams_damp") or []:
        unit = row["unit"]
        title, body = ams_dry.card_words(str(name), row)
        aid = f"ams-damp-{unit}"
        out.append(_card(p, kind="ams_damp", severity="info", title=title, body=body, at=row.get("since"),
                         alert_id=aid, short="AMS getting damp", printer_only=True,
                         buttons=[_button("dismiss", "I've dried it", "primary", args={"alert_id": f"ams-dried-{unit}"}),
                                  _button("dismiss", "Dismiss", args={"alert_id": aid})]))
    running = str(p.get("state") or "") in ("printing", "paused")
    hidden = set(extras.get("runs_out_hidden") or [])
    if running:
        for m in p.get("materials") or []:
            ro = m.get("runs_out") if isinstance(m, dict) else None
            if not isinstance(ro, dict) or not ro.get("during_this_print") or m.get("slot") in hidden:
                continue
            title, body = runs_out_words(p, m, now)
            aid = f"reel-runs-out-{m.get('slot')}"
            out.append(_card(p, kind="reel_runs_out", severity="check", title=title, body=body, alert_id=aid,
                             short="reel runs out during this print",
                             buttons=[_button("dismiss", "Dismiss", args={"alert_id": aid})]))
    else:
        # PAST TENSE ONCE THE PRINT HAS ENDED (wave 1's notice rule): what was forecast, said as what was forecast, until
        # he dismisses it or `print_notices` lets it lapse.
        for row in extras.get("runs_out_past") or []:
            if row.get("slot") in hidden:
                continue
            label = row.get("label") or f"Slot {row.get('slot')}"
            aid = f"reel-runs-out-{row.get('slot')}"
            out.append(_card(p, kind="reel_runs_out", severity="info",
                             title=f"{name}: {label} was due to run out during the last print",
                             body=f"Check how much is left on {label} before the next print.", at=row.get("ended_at"),
                             alert_id=aid, short="reel ran low",
                             buttons=[_button("dismiss", "Dismiss", args={"alert_id": aid})]))
    return out


def _cards_for(p: dict[str, Any], *, incident: dict[str, Any] | None, heater_fault: Callable[[str], str | None] | None,
               lost_mid_print: bool, now: float | None) -> list[dict[str, Any]]:
    name = p.get("name") or p.get("id") or "The printer"
    state = str(p.get("state") or "")
    alerts = _live_alerts(p)
    cams = bool(p.get("cameras"))
    cam = [_button("open_camera", "Open camera")] if cams else []
    out: list[dict[str, Any]] = []
    can_console = "gcode_console" in (p.get("capabilities") or [])

    if not p.get("online"):
        if lost_mid_print:
            out.append(_card(p, kind="lost_mid_print", severity="lost", title=f"Lost contact with {name} mid-print",
                             body="The hub has not heard from it for over two minutes while it was printing.",
                             buttons=[_button("find_again", "Find it again", "primary"), *cam],
                             short="lost contact"))
        return out

    # The hub restarted it for you after a mid-print shutdown (shutdown_incident's "restarted for you" notice). It STAYS
    # until he dismisses it, whatever state the printer reads now (tied to the open incident, it vanished the moment
    # Klipper was ready and the app just read "Ready"). Its words are the notice's, written from the live hold.
    notice = next((a for a in alerts if a.get("kind") == "auto_restarted"), None)
    if notice is not None and state != "error":
        aid = str(notice.get("id") or "")
        out.append(_card(p, kind="auto_restarted", severity="fault", title=notice.get("text") or
                         f"{name} shut down and was restarted for you", body=notice.get("body"), at=notice.get("at"),
                         alert_id=aid, buttons=[_button("plan_resume", "Plan a resume", "primary"), *cam,
                                                _button("dismiss", "Dismiss", args={"alert_id": aid})],
                         short="restarted for you", pill=notice.get("pill") or "Restarted for you"))
        return out

    # A FAILED BED SCAN: the printer reads "error" (or idle, when the scan was run by hand) with Klipper still up. The
    # driver raises this only while Klipper has not been restarted since; the executor refuses a start for as long.
    scan = next((a for a in alerts if a.get("kind") == "scan_failed"), None)
    if scan is not None and state not in ("printing", "paused") and can_console:
        out.append(_card(p, kind="needs_restart", severity="fault", title=f"{name} needs a restart before the next print",
                         body=scan.get("text"), at=scan.get("at"), alert_id=scan.get("id"),
                         buttons=[_button("restart", "Restart", "primary"), *cam], short="needs a restart"))
        return out

    if state == "error":
        shutdown = next((a for a in alerts if a.get("kind") == "printer_shutdown"), None)
        klippy = next((a for a in alerts if a.get("id") in _KLIPPY_IDS), None)
        raw = str(p.get("klipper_message") or (klippy or {}).get("detail") or (klippy or {}).get("text") or (shutdown or {}).get("text") or "")
        heater = heater_fault(raw) if (heater_fault and raw) else None
        if heater and can_console:
            out.append(_card(p, kind="heater_fault", severity="fault", title=f"Heater fault on {name}.",
                             body="It was NOT restarted, because reheating a faulty heater is a fire risk.",
                             at=(shutdown or klippy or {}).get("at"), alert_id=(shutdown or klippy or {}).get("id"),
                             buttons=[*cam, _button("see_error", "See the error"),
                                      _button("restart_anyway", "Restart anyway", "danger",
                                              confirm=f"Restart {name} after a heater fault? Only do this if you have "
                                                      "checked the heater. The nozzle is left cold."),
                                      _button("dealt_with", "Mark as dealt with")],
                             short="heater fault"))
        elif shutdown is not None and can_console:
            out.append(_card(p, kind="printer_shutdown", severity="fault", title=shutdown.get("text") or
                             f"{name} shut down mid-print.", body=None, at=shutdown.get("at"), alert_id=shutdown.get("id"),
                             buttons=[_button("restart_and_reheat", "Restart and reheat the bed", "primary"),
                                      _button("plan_resume", "Plan a resume"), *cam], short="shut down mid-print"))
        elif klippy is not None and can_console:
            if _EMERGENCY.search(raw):
                out.append(_card(p, kind="emergency_stop", severity="fault", title="Emergency stop sent.",
                                 body=f"{name} has stopped everything.", at=klippy.get("at"), alert_id=klippy.get("id"),
                                 buttons=[_button("restart", "Restart", "primary")], short="emergency stop"))
            else:
                out.append(_card(p, kind="needs_restart", severity="idle", title=f"{name} needs a restart before the next print",
                                 body=klippy.get("text"), at=klippy.get("at"), alert_id=klippy.get("id"),
                                 buttons=[_button("restart", "Restart", "primary"), _button("dismiss", "Dismiss")],
                                 short="needs a restart"))
        else:
            # The printer's OWN errors. The hub's "notifications are not reaching your phone" condition sits on every
            # printer; it is not why this one stopped, so it never becomes this card's words or its Clear (Mac sweep:
            # a cleared A1 error left "Bambu A1 stopped with an error" reading "Print notifications...").
            errs = [a for a in alerts if a.get("id") != "push-trouble"]
            top = errs[0] if errs else None
            btns = [*cam]
            btns.append(_button("clear", "Dismiss") if errs else _button("dealt_with", "Mark as dealt with"))
            if errs:
                btns.append(_button("dealt_with", "Mark as dealt with"))
            out.append(_card(p, kind="error", severity="fault", title=f"{name} stopped with an error",
                             body=(top or {}).get("text"), at=(top or {}).get("at"), alert_id=(top or {}).get("id"),
                             buttons=btns, short="stopped with an error"))
        return out

    if state == "paused":
        reason = p.get("pause_reason") or {}
        text = reason.get("text") or (alerts[0].get("text") if alerts else None)
        stop = _button("stop", "Stop", "danger", confirm=_stop_confirm(p))
        if reason.get("kind") == "colour_change":
            # A planned pause (the slicer's M600) is not a fault and not a run-out: swap the reel, then Resume.
            out.append(_card(p, kind="paused_colour", severity="paused", title=f"{name} paused for a colour change",
                             body=_without_title_echo(text), at=reason.get("at"),
                             buttons=[_button("resume", "Resume", "primary"), *cam, stop], short="paused for a colour change"))
        elif reason.get("kind") in _RUNOUT_KINDS:
            out.append(_card(p, kind="paused_runout", severity="paused", title=f"{name} paused: filament ran out",
                             body=((text or "") + _bed_holding(p)).strip() or None, at=reason.get("at"),
                             buttons=[_button("load_filament", "Load filament", "primary"),
                                      _button("resume", "Resume"), stop],
                             short="paused, filament ran out"))
        else:
            out.append(_card(p, kind="paused", severity="paused", title=f"{name} is paused",
                             body=text or "Paused, waiting for you.", at=reason.get("at"),
                             buttons=[_button("resume", "Resume", "primary"), *cam, stop], short="paused"))
        return out

    for a in alerts:
        aid = str(a.get("id") or "")
        if aid.startswith("plate-empty") and state == "printing":
            # The "plate looks empty" warning carries Pause and Stop.
            out.append(_card(p, kind="plate_empty", severity="check", title="Nothing seems to be on the plate",
                             body=a.get("text"), at=a.get("at"), alert_id=aid,
                             buttons=[_button("pause", "Pause", "primary"),
                                      _button("stop", "Stop print", "danger", confirm=_stop_confirm(p)), *cam,
                                      _button("its_fine", "It's fine", args={"alert_id": aid})],
                             short="check needed"))
        elif aid == "push-trouble":
            out.append(_card(p, kind="push_trouble", severity="info", title=a.get("text") or "Notifications are not arriving",
                             body=None, at=a.get("at"), alert_id=aid,
                             buttons=[_button("check_notifications", "Check notifications", "primary"),
                                      _button("dismiss", "Dismiss", args={"alert_id": aid})],
                             short="notifications not arriving"))
        elif aid.startswith("recording-stopped"):
            # The HUB's recorder is not saving pictures. That is about the hub, not the print: it is information, never a
            # reason for "1 needs you" (it replaced the H3C's card at 97% and made the headline say check needed).
            out.append(_card(p, kind="recording_fault", severity="info", title="Pictures are not being saved",
                             body=(_age_text(a.get("text"), a.get("at"), now) or "") + " The print itself is not affected.",
                             at=a.get("at"), alert_id=aid,
                             buttons=[*cam, _button("dismiss", "Dismiss", args={"alert_id": aid})],
                             short="not recording"))
        elif aid in ("offline", "driver-error"):
            continue      # a blip; the freshness line already says it
        else:
            sev = "check" if state == "printing" else "idle"
            out.append(_card(p, kind="alert", severity=sev, title=a.get("text") or f"{name} reported a problem",
                             body=None, at=a.get("at"), alert_id=aid,
                             buttons=[*cam, _button("dismiss", "Dismiss", args={"alert_id": aid})],
                             short="check needed" if sev == "check" else "needs you"))
    out.sort(key=lambda c: SEVERITY_RANK.get(c["severity"], 9))
    return out


def group_of(p: dict[str, Any], cards: list[dict[str, Any]]) -> str:
    real = [c for c in cards if c["severity"] != "info"]
    if any(c["severity"] in ("fault", "paused", "lost", "idle") for c in real):
        return "needs_you"
    if real:
        return "check_needed"
    if not p.get("online"):
        return "off"
    if p.get("state") in ("printing", "paused"):
        return "on_track"
    if (p.get("plate") or {}).get("state") == "occupied":
        return "done"        # the print is over and its part is still on the plate: his hand is needed, nothing is wrong
    return "ready"


# ---------------------------------------------------------------------------------------------------- the verdict
def _n_fine(n: int) -> str:
    if n == 1:
        return "The other one is fine"
    return f"The other {n} are fine"


_MAKERS = ("Sovol ", "Bambu Lab ", "Bambu ", "Snapmaker ", "Prusa ", "Creality ", "Elegoo ", "Anycubic ")


def short_name(name: str) -> str:
    """"Sovol SV08 Max" -> "SV08 Max" (the iPhone's `VerdictLine.shortName`; the Mac app has the same list)."""
    for m in _MAKERS:
        if name.startswith(m) and len(name) >= len(m) + 2:
            return name[len(m):]
    return name


def _listed(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _not_connecting(rows: list[dict[str, Any]]) -> str:
    return _listed([short_name(r["name"]) for r in rows]) + (" isn't" if len(rows) == 1 else " aren't") + " connecting"


def verdict(rows: list[dict[str, Any]], stale: set[str], now: float) -> dict[str, Any]:
    """The one sentence at the top of Printers. `rows` are the per-printer entries built by `build`."""
    if not rows:
        return {"tone": "empty", "headline": "No printers yet", "detail": None, "first_printer": None}
    counted = [r for r in rows if r["group"] != "off"]
    off = [r for r in rows if r["group"] == "off"]
    off_line = " ".join(f"{r['name']} is off." for r in off) or None
    needs = sorted((r for r in counted if r["group"] in COUNTS_AS_NEEDS), key=lambda r: r["rank"])
    out = [r for r in counted if r["id"] in stale]
    if needs:
        first = needs[0]
        if len(needs) == 1:
            head = f"1 needs you: {first['name']} {first['short']}"
        else:
            head = f"{len(needs)} need you: " + ", ".join(f"{r['name']} {r['short']}" for r in needs[:3])
        others = sum(1 for r in counted if r["group"] not in COUNTS_AS_NEEDS and r["id"] not in stale)
        # Each part is a sentence with its own full stop: "The other 4 are fine. Prusa MK4 (shed) is off." (it read
        # "The other 4 are fine Prusa MK4 (shed) is off." on the Mac).
        parts = (_n_fine(others) + "." if others else None, _not_connecting(out) + "." if out else None, off_line)
        detail = " ".join(x for x in parts if x) or None
        return {"tone": "needs", "headline": head, "detail": detail, "first_printer": first["id"]}
    # A printer not connecting wins over fine: never say "all fine" about one that has not been heard from.
    if out:
        heard = [t for t in (_parse(r["heard_at"]) for r in out) if t is not None]
        last = f"Last heard {age_words(now - min(heard))} ago." if heard else None
        names = [short_name(r["name"]) for r in counted if r["id"] not in stale]
        if len(counted) == 1:
            head = f"{out[0]['name']} isn't connecting"      # the only one there is: its whole name
        else:
            head = _not_connecting(out) if names else "None of your printers are connecting"
        up = f"{_listed(names)} {'is' if len(names) == 1 else 'are'} up to date." if names else None
        return {"tone": "unknown", "headline": head, "detail": " ".join(x for x in (last, up) if x) or None,
                "first_printer": out[0]["id"]}
    if not counted:
        return {"tone": "fine", "headline": "Nothing is switched on", "detail": off_line, "first_printer": None}
    n = len(counted)
    head = "Your printer is fine" if n == 1 else ("Both printers are fine" if n == 2 else f"All {n} printers are fine")
    return {"tone": "fine", "headline": head, "detail": off_line, "first_printer": None}


# ---------------------------------------------------------------------------------------------------- the tracker
class Tracker:
    """Remembers, per printer, whether it was printing when last heard. Thread-safe; in memory only (a hub restart
    forgets, which errs towards "switched off" for one printer that was lost exactly then -- the recorder's own
    lost-track alert still covers that)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._was_active: dict[str, bool] = {}

    def was_active(self, pid: str) -> bool:
        with self._lock:
            return self._was_active.get(pid, False)

    def lost_mid_print(self, p: dict[str, Any]) -> bool:
        pid = str(p.get("id") or "")
        with self._lock:
            if p.get("online"):
                self._was_active[pid] = p.get("state") in ("printing", "paused")
                return False
            return self._was_active.get(pid, False)


def build(printers: list[dict[str, Any]], *, now: float, tracker: Tracker | None = None,
          incident_of: Callable[[str], dict[str, Any] | None] | None = None,
          heater_fault: Callable[[str], str | None] | None = None,
          kill_switch: bool = False,
          extras_of: Callable[[str], dict[str, Any] | None] | None = None) -> dict[str, Any]:
    """The whole answer for `GET /v1/overview`. Pure apart from the tracker. `extras_of(printer_id)`: see `cards_for`."""
    rows: list[dict[str, Any]] = []
    stale: set[str] = set()
    for p in printers:
        pid = str(p.get("id") or "")
        heard = _parse(p.get("heard_at"))
        age = (now - heard) if heard is not None else None
        lost = False
        if tracker is not None:
            was = tracker.lost_mid_print(p)
            lost = was and (age is None or age > THRESHOLDS["lost_s"])
        inc = None
        if incident_of is not None:
            try:
                inc = incident_of(pid)
            except Exception:      # noqa: BLE001 - a reporter's bug must not hide the printer
                inc = None
        extras = None
        if extras_of is not None:
            try:
                extras = extras_of(pid)
            except Exception:      # noqa: BLE001 - a reporter's bug must not hide the printer
                extras = None
        cards = cards_for(p, incident=inc, heater_fault=heater_fault, lost_mid_print=lost, now=now, extras=extras)
        group = group_of(p, cards)
        if group == "off" and tracker is not None and tracker.was_active(pid):
            group = "on_track"
        if p.get("online") and age is not None and age > THRESHOLDS["stale_s"]:
            stale.add(pid)
        # GONE QUIET MID-PRINT, NOT YET TWO MINUTES: not "off" (that is for a printer switched off while idle) but stale,
        # so its card greys and the verdict names it (independent review). Only past the 20 s line, like any other.
        quiet_mid_print = (tracker is not None and not p.get("online") and not lost
                           and tracker.was_active(pid) and (age is None or age > THRESHOLDS["stale_s"]))
        if quiet_mid_print:
            stale.add(pid)
        rank = min((SEVERITY_RANK.get(c["severity"], 9) for c in cards if c["severity"] != "info"), default=9)
        short = next((c["short"] for c in cards if c["severity"] != "info"), "")
        if group == "done":
            rank, short = SEVERITY_RANK["done"], "is done, take the part off"
        rows.append({"id": pid, "name": p.get("name") or pid, "group": group, "heard_at": p.get("heard_at"),
                     "stale": pid in stale, "rank": rank, "short": short, "plate": p.get("plate"),
                     "cards": cards})
    hub_cards: list[dict[str, Any]] = []
    if kill_switch:
        hub_cards.append({"id": "hub|kill_switch|", "printer_id": None, "printer_name": None, "kind": "kill_switch",
                          "severity": "info", "title": "Everything is paused by the kill switch",
                          "body": "Status and cameras still work. Commands are not sent while it is on.", "at": None,
                          "alert_id": None, "short": "", "buttons": [_button("kill_switch_help", "How to turn it back on",
                                                                              "primary")]})
    flat = sorted((c for r in rows for c in r["cards"]), key=lambda c: SEVERITY_RANK.get(c["severity"], 9))
    return {"at": _iso(now), "thresholds": dict(THRESHOLDS), "verdict": verdict(rows, stale, now),
            "printers": rows, "cards": [*hub_cards, *flat]}


def all_card_texts() -> list[tuple[str, dict[str, Any]]]:
    """Every card the catalogue can produce, over a fixed set of printer situations. For the no-dead-end test."""
    base = {"id": "p1", "name": "SV08 Max", "online": True, "cameras": [{"id": "c"}],
            "capabilities": ["gcode_console", "resume", "start", "pause", "stop"], "temps": {"bed": {"target": 60}},
            "job": {"elapsed_s": 12000}}
    situations: list[tuple[dict[str, Any], dict[str, Any]]] = [
        ({**base, "state": "error", "alerts": [{"id": "shutdown-incident", "kind": "printer_shutdown", "level": "error",
                                                 "text": "SV08 Max shut down at layer 187: a fan stopped."}]}, {}),
        ({**base, "state": "error", "alerts": [{"id": "scan-failed", "kind": "scan_failed", "level": "error",
                                                "text": "The bed scan failed. Restart the printer before the next print."}]}, {}),
        ({**base, "state": "error", "alerts": [{"id": "klippy-shutdown", "level": "error", "text": "Klipper shut down",
                                                 "detail": "Heater extruder not heating at expected rate"}]},
         {"heater": True}),
        ({**base, "state": "error", "alerts": [{"id": "klippy-shutdown", "level": "error", "text": "Stopped",
                                                 "detail": "Shutdown due to M112 command"}]}, {}),
        ({**base, "state": "error", "alerts": [{"id": "klippy-shutdown", "level": "error", "text": "Lost communication",
                                                 "detail": "Lost communication with MCU"}]}, {}),
        ({**base, "state": "error", "alerts": [{"id": "print-error", "level": "error", "text": "Nozzle clog"}]}, {}),
        ({**base, "state": "error", "alerts": []}, {}),
        ({**base, "state": "paused", "pause_reason": {"kind": "runout", "text": "Tray 2 ran out."}, "alerts": []}, {}),
        ({**base, "state": "paused", "pause_reason": {"kind": "app", "text": "You paused it."}, "alerts": []}, {}),
        ({**base, "state": "paused", "pause_reason": {"kind": "colour_change", "text": "Paused for a colour change. Swap the "
                                                                                    "filament, then resume."}, "alerts": []}, {}),
        # A Bambu H3C run-out: the app can neither load nor resume it, so the card says what to do on the printer.
        ({**base, "state": "paused", "family": "bambu", "capabilities": ["status", "camera", "files"],
          "pause_reason": {"kind": "runout", "text": "The filament in slot 2 ran out."}, "alerts": []}, {}),
        ({**base, "state": "printing", "alerts": [{"id": "recording-stopped", "level": "error", "at": "2025-11-15T10:55:35Z",
                                                    "text": "No pictures have been saved from Bambu H3C for about 820 min "
                                                            "while it is printing."}]}, {}),
        ({**base, "state": "printing", "alerts": [{"id": "plate-empty", "level": "error", "text": "The plate looks empty."}]}, {}),
        ({**base, "state": "printing", "alerts": [{"id": "hms-1", "level": "warn", "text": "AMS slot 3 is jammed"}]}, {}),
        ({**base, "state": "idle", "alerts": [{"id": "push-trouble", "level": "warn", "text": "Notifications are not reaching your phone"}]}, {}),
        ({**base, "state": "offline", "online": False, "alerts": []}, {"lost": True}),
        ({**base, "state": "idle", "alerts": [{"id": "auto-recovered-1", "kind": "auto_restarted", "level": "warn",
                                                "text": "SV08 Max shut down and was restarted for you",
                                                "body": "It shut down and PrinterPilot restarted it. The bed is being "
                                                          "held at 60°C so the part stays stuck down, and the nozzle is "
                                                          "left cold. Look at the part on the camera, then plan a resume, "
                                                          "or take the part off and clear the plate."}]}, {}),
    ]
    # Wave 3: an H3C with a damp AMS, a reel forecast to run out mid-print (with a Bambu refill), and the same after.
    h3c = {**base, "name": "H3C", "family": "bambu", "alerts": [],
           "materials": [{"slot": 2, "label": "AMS 1, slot 3", "type": "PETG", "colour_hex": "#000000",
                          "runs_out": {"during_this_print": True, "verdict": "will_run_out", "at_progress": 0.74,
                                       "at": "2025-11-17T03:40:00Z"}},
                         {"slot": 3, "label": "AMS 1, slot 4", "type": "PETG", "colour_hex": "#000000"}]}
    damp = {"ams_damp": [{"unit": "0", "label": "AMS 1", "pct": 46, "material": "PETG", "threshold": 40,
                          "unverified": True}]}
    situations += [({**h3c, "state": "printing"}, {"extras": damp}),
                   ({**h3c, "state": "idle"}, {"extras": {**damp, "runs_out_past": [{"slot": 2, "label": "AMS 1, slot 3",
                                                                                      "ended_at": 1.0}]}})]
    out = []
    for p, opts in situations:
        cards = cards_for(p, incident=opts.get("incident"),
                          heater_fault=(lambda raw: "heater") if opts.get("heater") else (lambda raw: None),
                          lost_mid_print=bool(opts.get("lost")), extras=opts.get("extras"))
        for c in cards:
            out.append((" ".join(x for x in (c["title"], c["body"] or "") if x), c))
    k = build([], now=0.0, kill_switch=True)["cards"][0]
    out.append((k["title"] + " " + (k["body"] or ""), k))
    return out
