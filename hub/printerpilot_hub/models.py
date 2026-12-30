"""The contract `Printer` shape (docs/HUB-API-CONTRACT.md), as plain dicts plus a validator."""
from __future__ import annotations

import re
from datetime import datetime, timezone, tzinfo
from typing import Any

FAMILIES = ("moonraker", "bambu", "creality", "elegoo", "prusalink", "flashforge",
            "anycubic", "octoprint", "snapmaker2")
SHAPES = ("bedslinger", "corexy_enclosed", "corexy_open", "idex", "toolchanger", "multihead", "resin")
TIERS = ("watch", "control", "full")
STATES = ("idle", "printing", "paused", "complete", "cancelled", "error", "offline")
ALERT_LEVELS = ("info", "warn", "error")
CAPABILITIES = ("status", "camera", "files", "pause", "resume", "stop", "speed", "fans", "temps",
                "light", "start", "calibrate", "gcode_console", "jog", "extrude",
                # Added. THE SCREEN HAD NOTHING TO ASK. The user, looking at the A1 -- the third time he has had to
                # say that the app must never say "computer says no" about his own machine.
                #
                # Bed mesh, macros and skip-objects had no capability NAME, so the printer screen
                # could not gate on them and gated on nothing: it offered all three to every
                # printer and let the driver refuse after the tap. One section above, every control
                # card already gated on `can(...)` correctly; the tools section was the lone
                # outlier. A row the driver cannot serve must be ABSENT, not apologetic, and the
                # only way the screen can know that is for the capability to have a name.
                "bed_mesh", "macros", "skip_objects",
                # Added (wave 1c). The Z-offset nudge on the live print screen. The hub has long passed
                # `SET_GCODE_OFFSET Z_ADJUST=<-1..1>` mid-print without a card, but no screen could offer it because
                # "this printer takes a babystep" had no name. Bambu is NOT given it: its firmware has no such
                # command, and `gcode_console` is no stand-in (Bambu declares that too).
                "z_offset",
                # Added. Deleting a file from the printer's own storage, from the printer page's Files section.
                # Always behind a confirm card.
                "delete_files",
                # Added (wave 3a): set a reel's colour by tapping its slot. Bambu A1 / H3C only; each material also
                # carries `colour_settable` and the app draws a button only where that is true.
                "set_slot_colour")
# Capabilities that act on the printer. A "watch" tier printer has none of these.
#
# `bed_mesh` and `macros` are deliberately NOT here: both are reads, and a watch-tier printer that
# measures its bed can still be asked what it measured. `skip_objects` IS here, because dropping an
# object from a running plate changes the print.
CONTROL_CAPS = ("pause", "resume", "stop", "speed", "fans", "temps", "light", "start",
                "calibrate", "gcode_console", "jog", "extrude", "skip_objects", "z_offset", "delete_files")

ACTIVE_STATES = ("printing", "paused")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")


def now_iso() -> str:
    return iso(datetime.now(timezone.utc))


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def _ordinal(day: int) -> str:
    suffix = "th" if 11 <= day % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
    return f"{day}{suffix}"


def finish_words(at: datetime, now: datetime | None = None, tz: tzinfo | None = None) -> str | None:
    """When a print will finish, in words, judged by CALENDAR DAY in `tz` (None = this computer's zone):
    "21:38" today, "21:38 +1" tomorrow, then "Thursday 31st at 21:38". None for a day already gone: each caller keeps its
    own wording for that. `tests/fixtures/finish_time_cases.json` holds the Swift, TypeScript and Rust versions to the
    same words."""
    local = at.astimezone(tz)
    today = (now or datetime.now(timezone.utc)).astimezone(tz)
    ahead = (local.date() - today.date()).days
    if ahead < 0:
        return None
    clock = local.strftime("%H:%M")
    if ahead == 0:
        return clock
    if ahead == 1:
        return f"{clock} +1"
    return f"{_WEEKDAYS[local.weekday()]} {_ordinal(local.day)} at {clock}"


def fmt_eta(dt: datetime, now: datetime | None = None) -> str:
    """The hub's own formatted finish time, in the hub's local zone (`finish_words`); "Fri 04:04" for a day gone by."""
    return finish_words(dt, now) or dt.astimezone().strftime("%a %H:%M")


# A finish time this close is near enough certain whatever else is true: even a 20% pace error moves it by
# about a minute, which is inside the rounding the app already does when it says "Sat 23:57".
ETA_CERTAIN_REMAINING_S = 10 * 60
# Past this, a pace error is minutes rather than seconds, but the end of the print is still in sight.
ETA_CONFIDENT_REMAINING_S = 45 * 60


def eta_confidence(progress: float, remaining_s: float | None, base: float) -> float:
    """How far to trust a finish time, 0 to 1. `base` is what the driver worked out from progress alone.

    TIME LEFT OUTRANKS PROGRESS, AND THAT IS THE WHOLE POINT OF THIS FUNCTION. A Bambu A1 at layer 70 of 78, due to finish in
    five minutes, was once still labelled "Fairly sure". Confidence in a finish time is about the SIZE OF THE POSSIBLE ERROR, not
    about the fraction completed. Ten percent of five minutes is thirty seconds; ten percent of ten hours is an
    hour. A prediction five minutes out is nearly certain no matter who made it or how little of it we understand.

    The Bambu driver was the clearest case: it reported a flat 0.7 whenever the printer gave an ETA at all, so a
    Bambu print was "Fairly sure" at 1% and still "Fairly sure" with one layer to go. The number never moved
    because nothing ever moved it.

    This only ever RAISES the driver's own figure, never lowers it. A driver that already knows more than the
    clock does -- a printer reporting its own confidence, a pace estimate from this printer's history -- keeps
    its answer. We are adding the one thing the clock knows and progress does not.
    """
    c = max(0.0, min(1.0, base))
    if remaining_s is None or remaining_s < 0:
        return round(c, 2)
    if remaining_s <= ETA_CERTAIN_REMAINING_S:
        c = max(c, 0.95)
    elif remaining_s <= ETA_CONFIDENT_REMAINING_S:
        c = max(c, 0.8)
    return round(c, 2)


# ---- objects skipped mid-print (Klipper `exclude_object`) ------------------------------------------------------

# Every 10 minutes of possible error in the correction costs 0.05 of confidence, capped at 0.30.
SKIP_CONF_PER_10MIN = 0.05
SKIP_CONF_MAX_PENALTY = 0.30
# We assume the correction is right to within half of itself. Deliberately generous: it is a guess about how the
# plate is printed, not a measurement (see `apportion_skipped`).
SKIP_CORRECTION_ERROR_FRACTION = 0.5


def apportion_skipped(remaining_s: float, total: int, skipped: int) -> float:
    """Remaining seconds once `skipped` of `total` plate objects have been excluded. EQUAL SHARE PER OBJECT.

    JUDGEMENT CALL, stated rather than hidden. Klipper skips an excluded object's moves at execution time, so the file's
    remaining moves still include them and neither the slicer's number nor the pace estimate knows. Taking each object's
    remaining work as 1/total of the remaining time is exact for identical parts printed layer by layer (75 nightlight: layer
    120 of 235, every object visited each layer), and a fair first cut for similar ones.

    Why not weight by the polygon area `exclude_object` also reports: a polygon is the footprint over ALL layers.
    A tall thin pin has a tiny footprint and most of the remaining layers; area weighting would credit the
    skipped pin with almost nothing when it is nearly all of what is left. That is precision we have not got, in
    the wrong direction, so we do not use it.

    Known limits: (a) a print finished object by object (sequential) saves nothing for objects already done, so this
    over-credits there, and the confidence penalty is the only warning; (b) the pace estimate speeds up once objects are
    skipped (their moves consume progress with no time), so it already carries part of the saving and this takes that part
    twice. The error is linear, not squared: up to skipped/total (9.3% for 7 of 75 if the skips came early), scaled by how
    far the print has moved since the skip, about 3.5% (roughly 10 minutes in 17,500 s) for the user's case. THE FINISH TIME
    READS EARLY, not late: someone planning around it can come back to a print that has not finished. THE NOTE UNDER THE
    FINISH TIME is the warning the user can see. The confidence penalty mostly does not reach him: the app's "Reliable"
    cut-off is 0.75, and from 0.95 the label only drops to "Fairly sure" once about 82 minutes or more is saved (measured,
    4920 s; pinned by a test). The user's plate saves about 27 minutes and goes 0.95 to 0.88, which still reads "Reliable".
    """
    if total <= 0 or skipped <= 0:
        return remaining_s
    return remaining_s * (total - min(skipped, total)) / total


def skip_confidence(conf: float, saved_s: float) -> float:
    """LOWER a finish time's confidence for the uncertainty an exclusion adds. The one place this module lowers it.

    `eta_confidence` only ever raises, because the clock knows something progress does not. Here the opposite
    holds: we changed the number by `saved_s` on an assumption about the plate, and are probably wrong by a share
    of that. Cost is in ABSOLUTE seconds, matching the time-left-outranks-progress principle: skipping one object
    with five minutes to go moves the finish by seconds and costs almost nothing, skipping a tenth of a
    twelve-hour plate moves it by an hour and costs visibly. Applied AFTER `eta_confidence`, otherwise its
    near-the-end floor would erase it.
    """
    if saved_s <= 0:
        return round(max(0.0, min(1.0, conf)), 2)
    err_s = saved_s * SKIP_CORRECTION_ERROR_FRACTION
    penalty = min(SKIP_CONF_MAX_PENALTY, err_s / 600.0 * SKIP_CONF_PER_10MIN)
    return round(max(0.0, min(1.0, conf - penalty)), 2)


def skipped_note(total: int, skipped: int) -> str:
    return f"{skipped} of {total} objects skipped, finish time adjusted"


def slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return (s or "printer")[:40].strip("-") or "printer"


def tier_from_capabilities(caps: set[str]) -> str:
    """Honest tiers: Watch = status/camera; Control = validated pause/resume/stop; Full = + files/start."""
    if {"pause", "resume"} <= caps:   # stop availability does not decide the tier
        if {"files", "start", "temps"} <= caps:
            return "full"
        return "control"
    return "watch"


def enforce_tier(caps: set[str]) -> tuple[str, list[str]]:
    """Return (tier, ordered capability list). Watch tier carries no control capabilities."""
    tier = tier_from_capabilities(caps)
    if tier == "watch":
        caps = {c for c in caps if c not in CONTROL_CAPS}
    return tier, [c for c in CAPABILITIES if c in caps]


def blank_printer(identity: dict[str, Any]) -> dict[str, Any]:
    """A contract-shaped Printer with safe defaults, identity fields filled from `identity`."""
    return {
        "id": identity["id"],
        "name": identity.get("name") or identity["id"],
        "colour": identity.get("colour") or "#888888",
        "family": identity["family"],
        "brand": identity.get("brand") or "",
        "model": identity.get("model") or "",
        "shape": identity.get("shape") or "corexy_enclosed",
        "tier": "watch",
        "online": False,
        "state": "offline",
        "job": None,
        "temps": {"nozzles": [], "bed": {"current": 0.0, "target": 0.0}, "chamber": None},
        "materials": [],
        "cameras": [],
        "alerts": [],
        "capabilities": ["status"],
    }


def validate_printer(p: dict[str, Any]) -> list[str]:
    """Return a list of contract violations (empty = valid). Used by tests and the smoke script."""
    errs: list[str] = []
    for k in ("id", "name", "colour", "family", "brand", "model", "shape", "tier", "online", "state",
              "job", "temps", "materials", "cameras", "alerts", "capabilities"):
        if k not in p:
            errs.append(f"missing {k}")
    if errs:
        return errs
    if not SLUG_RE.match(p["id"]):
        errs.append("id not a slug")
    if p["family"] not in FAMILIES:
        errs.append("bad family")
    if p["shape"] not in SHAPES:
        errs.append("bad shape")
    if p["tier"] not in TIERS:
        errs.append("bad tier")
    if p["state"] not in STATES:
        errs.append("bad state")
    if not isinstance(p["online"], bool):
        errs.append("online not bool")
    j = p["job"]
    if j is not None:
        for k in ("file", "started_at", "progress", "layer", "total_layers", "eta_at",
                  "eta_confidence", "thumbnail_url", "plastic_g", "tools_used"):
            if k not in j:
                errs.append(f"job missing {k}")
        if "progress" in j and not (0 <= j["progress"] <= 1):
            errs.append("progress out of range")
    t = p["temps"]
    if not isinstance(t.get("nozzles"), list) or "bed" not in t or "chamber" not in t:
        errs.append("temps malformed")
    for n in t.get("nozzles", []):
        if not {"id", "current", "target"} <= set(n):
            errs.append("nozzle malformed")
    for m in p["materials"]:
        if not {"slot", "tool", "colour_hex", "type", "name", "remaining_pct", "active"} <= set(m):
            errs.append("material malformed")
    for c in p["cameras"]:
        if not {"id", "name", "live_url", "snapshot_url"} <= set(c):
            errs.append("camera malformed")
    for a in p["alerts"]:
        if not {"id", "at", "level", "text"} <= set(a) or a["level"] not in ALERT_LEVELS:
            errs.append("alert malformed")
    for c in p["capabilities"]:
        if c not in CAPABILITIES:
            errs.append(f"unknown capability {c}")
    if p["tier"] == "watch" and any(c in CONTROL_CAPS for c in p["capabilities"]):
        errs.append("watch tier carries control capabilities")
    return errs
