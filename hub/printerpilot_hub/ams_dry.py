"""IS AN AMS GETTING DAMP? The reminder rules for wave 3 feature (b). PURE: the input is the printer's ``ams_units``,
its ``materials``, the previous state and the time; the output is the new state and what to say. It sends nothing to a
printer and nothing to a phone (``print_notices`` does the telling, ``overview`` draws the card).

THE THRESHOLDS ARE ASSUMED, NOT MEASURED. Bambu's wiki suggests drying when the AMS humidity indicator reaches level C
to E; these numbers are our reading of that guidance, not a measurement on the user's reels:

* PLA, PETG, ABS, ASA, PC (and anything not listed): damp over 40 %.
* TPU, PA (nylon), PVA, PET-CF and anything carbon- or glass-filled ("-CF", "-GF"): damp over 25 %.

The threshold for an AMS (or, on an AMS 3H, a ZONE) is the most sensitive material loaded in it.

THE RULES (spec "Reminder logic"):

* It must stay over the threshold for ``DWELL_S`` (6 h) before it counts. A door opened or a fresh reel settling is a
  short spike, not a damp AMS.
* It clears once the reading has been ``CLEAR_MARGIN`` (5) points under the threshold for ``CLEAR_DWELL_S`` (1 h),
  or the moment drying starts.
* At most ONE push per AMS per ``PUSH_GAP_S`` (24 h), and one per episode: a standing reminder is not repeated.
* While the printer is printing or paused the push waits for the print to end, unless more than ``MID_PRINT_PUSH_S``
  (6 h) of the print is left: there is nothing he can do about it now.
* Drying finished (``drying.active`` true -> false): one push, "H3C: AMS 1 finished drying".
* Dismiss snoozes the card for ``SNOOZE_S`` (24 h). "I've dried it" clears it until the next 6 h breach.

An AMS with ``sensor: false`` (the A1's AMS lite reports a placeholder, not a reading) never makes a reminder.
"""
from __future__ import annotations

from typing import Any

NORMAL_PCT = 40
SENSITIVE_PCT = 25
DWELL_S = 6 * 3600.0
CLEAR_MARGIN = 5
CLEAR_DWELL_S = 3600.0
PUSH_GAP_S = 24 * 3600.0
SNOOZE_S = 24 * 3600.0
MID_PRINT_PUSH_S = 6 * 3600.0

_SENSITIVE_PREFIXES = ("TPU", "PA", "PVA")
_SENSITIVE_PARTS = ("-CF", "-GF")


def sensitive(material_type: str) -> bool:
    t = (material_type or "").strip().upper()
    return t.startswith(_SENSITIVE_PREFIXES) or any(x in t for x in _SENSITIVE_PARTS) or t.endswith(("CF", "GF"))


def threshold_for(types: list[str]) -> tuple[int, str | None]:
    """(damp threshold, the material that sets it). The most sensitive loaded material wins; with none, 40 %."""
    named = [t for t in types if (t or "").strip()]
    for t in named:
        if sensitive(t):
            return SENSITIVE_PCT, t.strip()
    return NORMAL_PCT, (named[0].strip() if named else None)


def _pct(v: Any) -> int | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return int(round(v)) if 1 <= v <= 100 else None


def areas(unit: dict[str, Any], materials: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The parts of one AMS that have their own reading: its zones (AMS 3H), else the whole unit.

    The slots of a whole unit are the unit's own ``slots`` when it lists them, else the materials whose ``ams_unit`` is
    this unit (the hub's numbering, ``bambu_mapping.unit_numbers``, is the same on both)."""
    n = unit.get("unit")
    zones = unit.get("zones")
    if isinstance(zones, list) and zones:
        out = []
        for z in zones:
            if not isinstance(z, dict):
                continue
            slots = [s for s in (z.get("slots") or []) if isinstance(s, int)]
            out.append({"key": f"{n}:{z.get('zone')}", "pct": _pct(z.get("humidity_pct")), "slots": slots})
        return out
    slots = unit.get("slots")
    if not isinstance(slots, list):
        slots = [m.get("slot") for m in materials if m.get("ams_unit") == n]
    return [{"key": f"{n}", "pct": _pct(unit.get("humidity_pct")), "slots": [s for s in slots if isinstance(s, int)]}]


def unit_damp(unit: dict[str, Any], materials: list[dict[str, Any]]) -> bool | None:
    """THE `ams_units[].damp` FLAG the apps colour amber: is any reading of this AMS (any zone) over the threshold of the
    most sensitive material loaded there RIGHT NOW? The instant reading, not the 6 h reminder. None when there is no
    sensor or no reading (the app then shows nothing). Pure, so whoever builds `ams_units` uses the one threshold table."""
    if not isinstance(unit, dict) or unit.get("sensor") is False:
        return None
    mats = [m for m in materials or [] if isinstance(m, dict)]
    seen = False
    for a in areas(unit, mats):
        if a["pct"] is None:
            continue
        seen = True
        if a["pct"] > threshold_for(_types_in(a["slots"], mats))[0]:
            return True
    return False if seen else None


def _types_in(slots: list[int], materials: list[dict[str, Any]]) -> list[str]:
    want = set(slots)
    return [str(m.get("type") or "") for m in materials if m.get("slot") in want]


def _drying(unit: dict[str, Any]) -> bool:
    d = unit.get("drying")
    return isinstance(d, dict) and bool(d.get("active"))


def step(printer: dict[str, Any], prev: dict[str, Any] | None, now: float) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """One look at a printer. Returns (new state, things to push).

    A push is ``{"kind": "damp"|"dried", "unit", "label", "pct", "material", "threshold"}``. The caller marks a damp push
    as sent with ``mark_pushed`` once it went, so a failed send is tried again on the next look."""
    st: dict[str, Any] = {"areas": dict((prev or {}).get("areas") or {}), "units": dict((prev or {}).get("units") or {})}
    pushes: list[dict[str, Any]] = []
    units = printer.get("ams_units")
    if not isinstance(units, list):
        return st, pushes
    materials = [m for m in (printer.get("materials") or []) if isinstance(m, dict)]
    pstate = str(printer.get("state") or "")
    left = (printer.get("job") or {}).get("remaining_s") if isinstance(printer.get("job"), dict) else None
    for unit in units:
        if not isinstance(unit, dict) or unit.get("sensor") is False:
            continue
        n = str(unit.get("unit"))
        u = dict(st["units"].get(n) or {})
        drying = _drying(unit)
        label = str(unit.get("label") or f"AMS {n}")
        if u.get("drying") and not drying:
            pushes.append({"kind": "dried", "unit": n, "label": label})
        u["drying"] = drying
        u["label"] = label
        u["unverified"] = bool(unit.get("unverified"))
        for a in areas(unit, materials):
            s = dict(st["areas"].get(a["key"]) or {})
            s["unit"] = n
            limit, material = threshold_for(_types_in(a["slots"], materials))
            s["threshold"], s["material"] = limit, material
            pct = a["pct"]
            if drying:
                s.update(standing=False, over_since=None, under_since=None)
            elif pct is None:
                pass                                   # no reading: nothing changes, nothing is invented
            elif pct > limit:
                s["pct"] = pct
                s["over_since"] = s.get("over_since") or now
                s["under_since"] = None
                if not s.get("standing") and now - float(s["over_since"]) >= DWELL_S:
                    s.update(standing=True, since=now, pushed=False)
            else:
                s["pct"] = pct
                if s.get("standing"):
                    if pct <= limit - CLEAR_MARGIN:
                        s["under_since"] = s.get("under_since") or now
                        if now - float(s["under_since"]) >= CLEAR_DWELL_S:
                            s.update(standing=False, over_since=None, under_since=None)
                    else:
                        s["under_since"] = None
                else:
                    s["over_since"] = None             # the 6 hours must be unbroken
            st["areas"][a["key"]] = s
        # One push per AMS: the worst standing area of this unit, once per episode, at most once a day.
        standing = [s for s in st["areas"].values() if s.get("unit") == n and s.get("standing")]
        if standing and not any(s.get("pushed") for s in standing):
            mid_print = pstate in ("printing", "paused")
            long_left = isinstance(left, (int, float)) and left > MID_PRINT_PUSH_S
            recent = u.get("last_push") is not None and now - float(u["last_push"]) < PUSH_GAP_S
            snoozed = float(u.get("snoozed_until") or 0) > now
            if not recent and not snoozed and (not mid_print or long_left):
                worst = max(standing, key=lambda s: s.get("pct") or 0)
                pushes.append({"kind": "damp", "unit": n, "label": label, "pct": worst.get("pct"),
                               "material": worst.get("material"), "threshold": worst.get("threshold")})
        st["units"][n] = u
    return st, pushes


def mark_pushed(st: dict[str, Any], unit: str, now: float) -> None:
    """The damp push for this AMS went: one per episode, and none again for 24 h."""
    u = st["units"].setdefault(str(unit), {})
    u["last_push"] = now
    for s in st["areas"].values():
        if s.get("unit") == str(unit) and s.get("standing"):
            s["pushed"] = True


def snooze(st: dict[str, Any], unit: str, now: float) -> None:
    """Dismiss: hide the card (and hold its push) for 24 h."""
    st.setdefault("units", {}).setdefault(str(unit), {})["snoozed_until"] = now + SNOOZE_S


def dried(st: dict[str, Any], unit: str, now: float) -> None:
    """I've dried it: done. The reminder clears and needs a fresh 6 h over the threshold to come back."""
    for s in (st.get("areas") or {}).values():
        if s.get("unit") == str(unit):
            s.update(standing=False, over_since=None, under_since=None, pushed=False)
    st.setdefault("units", {}).setdefault(str(unit), {}).pop("snoozed_until", None)


def standing(st: dict[str, Any] | None, now: float) -> list[dict[str, Any]]:
    """The damp reminders to show as cards: one per AMS, its worst area, unless snoozed. Sorted by unit."""
    out = []
    st = st or {}
    for n, u in sorted((st.get("units") or {}).items()):
        if float(u.get("snoozed_until") or 0) > now:
            continue
        rows = [s for s in (st.get("areas") or {}).values() if s.get("unit") == n and s.get("standing")]
        if not rows:
            continue
        worst = max(rows, key=lambda s: s.get("pct") or 0)
        out.append({"unit": n, "label": u.get("label") or f"AMS {n}", "pct": worst.get("pct"),
                    "material": worst.get("material"), "threshold": worst.get("threshold"),
                    "since": worst.get("since"), "unverified": bool(u.get("unverified"))})
    return out


def card_words(printer_name: str, row: dict[str, Any]) -> tuple[str, str]:
    """(title, body) of the ``ams_damp`` card and its push. Names the real way out on the printer: the app cannot
    start drying (that would be a new printer command, outside this wave)."""
    title = f"{printer_name}: {row['label']} is getting damp ({row.get('pct')}%)"
    material, limit = row.get("material"), row.get("threshold") or NORMAL_PCT
    first = (f"It holds {material}, which prints best under {limit}% humidity. " if material
             else f"Filament prints best under {limit}% humidity. ")
    body = first + "Dry it on the printer: AMS > Drying. Or swap in a fresh desiccant pack."
    if row.get("unverified"):
        body += " (Not yet checked against your printer.)"
    return title, body
