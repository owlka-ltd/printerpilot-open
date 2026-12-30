"""Vendor-tuned values the upstream OrcaSlicer bundle does not carry.

THE GAP. Snapmaker ships its own fork of OrcaSlicer (Snapmaker Orca 2.3.5). Its U1 filament presets carry a per-filament
key, ``filament_retract_length_toolchange``, that upstream OrcaSlicer 2.4.2 does not know (absent from its binary, its
schema and its bundled profiles) and silently ignores. The hub slices with upstream only, so a U1 tool change retracted
the machine's 10 mm for every filament, where Snapmaker tuned 5 mm or less for Silk, Matte, SnapSpeed, Wood and CF PLA,
ABS, ASA, PETG HF, TPU, PVA and BVOH.

WHAT THIS DOES. Upstream DOES have the same quantity at machine level, one value per extruder
(``retract_length_toolchange``). For a Snapmaker U1 slice, each loaded filament whose preset name is in the table below
writes Snapmaker's value into the slot its extruder uses. A value the customer overrides explicitly still wins
(``build_preset_files`` applies this BEFORE the overrides).

WHAT THIS DOES NOT CLAIM. This is "honour the vendor's own tuned value", not "fix a problem we measured". Nobody has
printed the difference, and it is NOT established that a 10 mm retract causes stringing, clogs or bad changes. Measured
only: with upstream 2.4.2, setting extruder 0's ``retract_length_toolchange`` to 5 moves the first T0 to T1 retract from
``G1 E-8.85714`` to ``G1 E-3.85714``, the same change the fork makes when its filament key is 5.

WHERE EACH NUMBER CAME FROM. Every value below is the ``filament_retract_length_toolchange`` of the preset of the same
name, read from ``/Applications/Snapmaker Orca.app/Contents/Resources/profiles/Snapmaker/filament/<name>.json``
(Snapmaker Orca 2.3.5). Nothing is invented. ``tests/test_vendor_tuning.py`` re-reads those files when the fork is
installed and fails if any entry here has drifted from them.

COVERAGE, honestly: this matches on the filament PRESET NAME. The fork and upstream name some U1 presets differently
(for instance upstream has no ``Snapmaker PETG HF``), so a filament whose name is absent here is left at the machine
default, exactly as before. A filament that merely inherits from a listed one is not matched.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

SNAPMAKER_U1_MODEL = "Snapmaker U1"

# preset name -> filament_retract_length_toolchange (mm), from Snapmaker Orca 2.3.5's own U1 filament profiles
FILAMENT_RETRACT_LENGTH_TOOLCHANGE: dict[str, float] = {
    'Generic ABS': 10,
    'Generic ABS @U1 0.2 nozzle': 10,
    'Generic ABS @U1 0.6 nozzle': 10,
    'Generic ABS @U1 0.8 nozzle': 10,
    'Generic ASA': 10,
    'Generic ASA @U1 0.2 nozzle': 10,
    'Generic ASA @U1 0.6 nozzle': 10,
    'Generic ASA @U1 0.8 nozzle': 10,
    'Generic BVOH': 3,
    'Generic PA': 10,
    'Generic PA-CF': 10,
    'Generic PC': 10,
    'Generic PC @U1 0.6 nozzle': 10,
    'Generic PC @U1 0.8 nozzle': 10,
    'Generic PCTG': 10,
    'Generic PETG': 10,
    'Generic PETG @U1 0.2 nozzle': 10,
    'Generic PETG @U1 0.6 nozzle': 10,
    'Generic PETG @U1 0.8 nozzle': 10,
    'Generic PETG HF': 10,
    'Generic PETG HF @U1 0.2 nozzle': 10,
    'Generic PETG HF @U1 0.6 nozzle': 10,
    'Generic PETG HF @U1 0.8 nozzle': 10,
    'Generic PETG-CF': 10,
    'Generic PETG-CF @U1 0.6 nozzle': 10,
    'Generic PETG-CF @U1 0.8 nozzle': 10,
    'Generic PETG-GF': 10,
    'Generic PETG-GF @U1 0.6 nozzle': 10,
    'Generic PETG-GF @U1 0.8 nozzle': 10,
    'Generic PLA': 10,
    'Generic PLA @U1 0.2 nozzle': 10,
    'Generic PLA @U1 0.6 nozzle': 10,
    'Generic PLA @U1 0.8 nozzle': 10,
    'Generic PLA High Speed': 10,
    'Generic PLA High Speed @U1 0.2 nozzle': 10,
    'Generic PLA High Speed @U1 0.6 nozzle': 10,
    'Generic PLA Silk': 10,
    'Generic PLA Silk @U1 0.2 nozzle': 10,
    'Generic PLA Silk @U1 0.6 nozzle': 10,
    'Generic PLA Silk @U1 0.8 nozzle': 10,
    'Generic PLA-CF': 10,
    'Generic PLA-CF @U1 0.6 nozzle': 10,
    'Generic PLA-CF @U1 0.8 nozzle': 10,
    'Generic PVA': 3,
    'Generic Support For PLA': 10,
    'Generic Support For PLA @U1 0.2 nozzle': 10,
    'Generic Support For PLA @U1 0.6 nozzle': 10,
    'Generic Support For PLA @U1 0.8 nozzle': 10,
    'Generic TPU': 2,
    'Generic TPU 95A HF': 4,
    'Generic TPU 95A HF @U1 0.6 nozzle': 4,
    'Generic TPU 95A HF @U1 0.8 nozzle': 4,
    'Generic TPU @U1 0.6 nozzle': 2,
    'Generic TPU @U1 0.8 nozzle': 2,
    'Snapmaker ABS @U1': 5,
    'Snapmaker ABS @U1 0.2 nozzle': 5,
    'Snapmaker ABS @U1 0.6 nozzle': 5,
    'Snapmaker ABS @U1 0.8 nozzle': 5,
    'Snapmaker ASA @U1': 5,
    'Snapmaker ASA @U1 0.2 nozzle': 5,
    'Snapmaker ASA @U1 0.6 nozzle': 10,
    'Snapmaker ASA @U1 0.8 nozzle': 10,
    'Snapmaker Breakaway Support For PLA @U1': 5,
    'Snapmaker Breakaway Support For PLA @U1 0.2 nozzle': 10,
    'Snapmaker Breakaway Support For PLA @U1 0.6 nozzle': 10,
    'Snapmaker Breakaway Support For PLA @U1 0.8 nozzle': 10,
    'Snapmaker PETG HF': 5,
    'Snapmaker PETG HF @U1 0.2 nozzle': 5,
    'Snapmaker PETG HF @U1 0.6 nozzle': 5,
    'Snapmaker PETG HF @U1 0.8 nozzle': 5,
    'Snapmaker PETG Translucent @U1 0.2 nozzle': 10,
    'Snapmaker PETG Translucent @U1 0.4 nozzle': 5,
    'Snapmaker PETG Translucent @U1 0.6 nozzle': 10,
    'Snapmaker PETG Translucent @U1 0.8 nozzle': 10,
    'Snapmaker PLA Basic @U1': 10,
    'Snapmaker PLA Full Spectrum @U1 0.4 nozzle': 10,
    'Snapmaker PLA Glow @U1 0.4 nozzle': 5,
    'Snapmaker PLA Matte @U1': 5,
    'Snapmaker PLA Matte @U1 0.2 nozzle': 2,
    'Snapmaker PLA Matte @U1 0.6 nozzle': 10,
    'Snapmaker PLA Matte @U1 0.8 nozzle': 10,
    'Snapmaker PLA Silk @U1': 5,
    'Snapmaker PLA Silk @U1 0.2 nozzle': 5,
    'Snapmaker PLA Silk @U1 0.6 nozzle': 10,
    'Snapmaker PLA Silk @U1 0.8 nozzle': 10,
    'Snapmaker PLA SnapSpeed @U1': 5,
    'Snapmaker PLA SnapSpeed @U1 0.2 nozzle': 5,
    'Snapmaker PLA SnapSpeed @U1 0.6 nozzle': 5,
    'Snapmaker PLA SnapSpeed @U1 0.8 nozzle': 5,
    'Snapmaker PLA SnapSpeed @U1 base2': 10,
    'Snapmaker PLA Translucent @U1 0.2 nozzle': 5,
    'Snapmaker PLA Translucent @U1 0.4 nozzle': 5,
    'Snapmaker PLA Translucent @U1 0.6 nozzle': 10,
    'Snapmaker PLA Translucent @U1 0.8 nozzle': 10,
    'Snapmaker PLA Wood @U1': 5,
    'Snapmaker PLA Wood @U1 0.4 nozzle': 5,
    'Snapmaker PLA Wood @U1 0.6 nozzle': 5,
    'Snapmaker PLA Wood @U1 0.8 nozzle': 5,
    'Snapmaker PLA-CF @U1': 5,
    'Snapmaker PLA-CF @U1 0.4 nozzle': 5,
    'Snapmaker PLA-CF @U1 0.6 nozzle': 10,
    'Snapmaker PLA-CF @U1 0.8 nozzle': 10,
    'Snapmaker PVA @U1': 4,
    'Snapmaker PVA @U1 0.6 nozzle': 10,
    'Snapmaker PVA @U1 0.8 nozzle': 10,
    'Snapmaker TPU 90A @U1': 2,
    'Snapmaker TPU 90A @U1 0.6 nozzle': 4,
    'Snapmaker TPU 90A @U1 0.8 nozzle': 4,
    'Snapmaker TPU 95A HF @U1': 6,
    'Snapmaker TPU 95A HF @U1 0.6 nozzle': 8,
    'Snapmaker TPU 95A HF @U1 0.8 nozzle': 8,
}


def is_snapmaker_u1(machine: Mapping[str, Any]) -> bool:
    return str(machine.get("printer_model") or "").strip() == SNAPMAKER_U1_MODEL


def apply_toolchange_retract(machine: dict[str, Any], filament_names: list[str],
                             filament_settings: list[Mapping[str, Any]] | None = None) -> dict[int, float]:
    """Write the vendor's value for each listed filament into ``machine['retract_length_toolchange']`` at the slot of
    its extruder (filament slot i prints with extruder i on a toolchanger). Returns {slot: mm} for what changed.
    A machine that is not a Snapmaker U1, or a machine whose per-extruder list is missing, is left alone.

    ORCASLICER 2.5 MAKES THIS UNNECESSARY, so it stands aside there. 2.5 knows ``filament_retract_length_toolchange``
    itself (``PrintConfig.cpp`` at v2.5.1) and Snapmaker's U1 filament presets in it carry it: of this table's 81 names,
    49 carry exactly the value here, and every other is either absent from 2.5.1 or left at the machine's own 10 mm,
    which is the value here too (checked). 2.5's machine lists also have one entry per extruder AND nozzle kind
    (``printer_extruder_id`` 1,1,2,2,...), so slot i is no longer extruder i and writing by slot would hit the wrong
    entry. So when the machine has that layout, or any filament preset of the slice carries the key, nothing is written
    and Orca applies the vendor's own value."""
    if not is_snapmaker_u1(machine):
        return {}
    if machine.get("printer_extruder_id") or any(
            "filament_retract_length_toolchange" in (f or {}) for f in (filament_settings or [])):
        return {}
    cur = machine.get("retract_length_toolchange")
    if not isinstance(cur, list) or not cur:
        return {}
    cur = list(cur)
    changed: dict[int, float] = {}
    for slot, name in enumerate(filament_names):
        v = FILAMENT_RETRACT_LENGTH_TOOLCHANGE.get(name)
        if v is None or slot >= len(cur):
            continue
        new = f"{v:g}"
        if str(cur[slot]) != new:
            cur[slot] = new
            changed[slot] = v
    if changed:
        machine["retract_length_toolchange"] = cur
    return changed


# ============================================================================================================== chamber
# THE TOP COVER (purifier). Snapmaker's own U1 start G-code picks a purifier mode from a value its slicer computes
# (`chamber_cooling_mode`), driven by each filament's `filament_is_high_temperature`. Upstream OrcaSlicer's U1 profile has
# no such block and cannot evaluate that placeholder, so every U1 slice made by the hub carried NO purifier command and no
# WAIT_CHAMBER_TEMP (checked on hub-sliced G-code). We write the vendor's own lines in, as literals.
#
# WHAT SNAPMAKER DOES (measured by running Snapmaker Orca 2.3.5 on a two-colour job, varying one thing at a time):
#   flag 1 (hot)            -> SET_PURIFIER_MODE MODE=3 DESIRE_TEMP=45 FAN_SPEED=0.6 DELAY_OFF=600     (warm chamber)
#   flag 0, or no flag      -> SET_PURIFIER_MODE MODE=1 DESIRE_TEMP=42 ALARM_TEMP=45 FAN_SPEED=0.6 DELAY_OFF=0  (cooling)
#   every filament          -> WAIT_CHAMBER_TEMP TIMEOUT=180 after the bed has heated
# `filament_type` does NOT decide it: ABS with the flag unset gave cooling. PETG is flag 0, so PETG cools.
# Snapmaker's slicer REFUSES a plate that mixes hot and non-hot filaments. We do not (see plan_chamber).
#
# WHAT THE MODES DO (Snapmaker/u1-klipper klippy/extras/purifier.py): MODE=1 arms a cooling alarm, and the PRINT PAUSES if
# the chamber stays above ALARM_TEMP for 240 s. MODE=3 has no temperature alarm (it pauses only on an inner-fan fault).
#
# DELAY_OFF WRITES THE PRINTER'S CONFIG FILE, ON PURPOSE, AND THIS IS NOT A BUG. The firmware compares the value to the
# stored one and writes only when it DIFFERS (`update_snapmaker_config_file`). Snapmaker's own start G-code alternates
# DELAY_OFF=0 (cooling) and DELAY_OFF=600 (warm) between prints, so switching from one kind of print to the other writes
# the file once and a repeat of the same kind writes nothing. That is the vendor's shipped behaviour, accepted by The
# user's coordinator. Do not "fix" it by dropping DELAY_OFF. (The rule against DELAY_OFF is about COMMANDS SENT MID-PRINT
# by an agent; this is start-of-print G-code from the slicer.)
#
# A printer WITHOUT the top cover is safe: the firmware answers "[purifier] purifier not exist!" and carries on.
#
# WHERE EACH NUMBER CAME FROM: the table below is `filament_is_high_temperature` resolved through each preset's `inherits`
# chain inside /Applications/Snapmaker Orca.app/Contents/Resources/profiles/Snapmaker/filament/ (Snapmaker Orca 2.3.5),
# read. `tests/test_vendor_tuning.py` re-reads those files when the app is installed and fails on drift.
#
# COVERAGE, honestly (checked against the installed OrcaSlicer 2.4.2 bundle):
#   * Of the 348 filament presets the hub OFFERS for a U1 (`ProfileStore.presets_for`), NONE carries one of these 24
#     names. Its generics are called `Generic ABS @System`, `Generic PETG @System` and so on, so `_lookup` strips a
#     trailing ` @System` before looking a name up. That is an assumption that `X @System` is the same material as
#     Snapmaker's `X`, which is true for ABS, ASA, PA, PA-CF, PC, PCTG and PETG by their names and types, and nothing
#     stronger. It is what makes an ABS chosen through the app warm rather than cooling.
#     WHICH WAY IT CAN BE WRONG, and why that is the safe way: every name in the table is a generic material name, so
#     stripping `Generic ABS @System` to `Generic ABS` can only ever make a filament that IS that material hot. The error
#     it could make is warm-when-it-should-cool, and it cannot turn a different material warm. Without the strip an ABS
#     chosen through the app would cool, and cooling arms the alarm that pauses the print after 240 s above 45 C.
#   * Six of the 24 names (`Generic ABS`, `Generic ASA`, `Generic PA`, `Generic PA-CF`, `Generic PC`, `Generic PETG`) DO
#     exist in the bundle, but only in the Bambu Lab vendor index (`BBL.json`), which the hub's name lookup falls back
#     to. The Snapmaker-specific names (`Snapmaker ABS @U1 0.6 nozzle` and so on) exist nowhere in upstream.
#   * An earlier version of this comment said no name existed upstream. That was wrong: it was checked against the
#     Snapmaker and OrcaFilamentLibrary indexes only, while the resolver searches every vendor.
#   * A flag carried in the filament's OWN settings (`filament_is_high_temperature`, as a user file or a future bundle
#     would) outranks this table.
FILAMENT_IS_HIGH_TEMPERATURE: dict[str, int] = {
    'Generic ABS': 1,
    'Generic ABS @U1 0.2 nozzle': 1,
    'Generic ABS @U1 0.6 nozzle': 1,
    'Generic ABS @U1 0.8 nozzle': 1,
    'Generic ASA': 1,
    'Generic ASA @U1 0.2 nozzle': 1,
    'Generic ASA @U1 0.6 nozzle': 1,
    'Generic ASA @U1 0.8 nozzle': 1,
    'Generic PA': 1,
    'Generic PA-CF': 1,
    'Generic PC': 1,
    'Generic PC @U1 0.6 nozzle': 1,
    'Generic PC @U1 0.8 nozzle': 1,
    'Generic PCTG': 1,
    'Generic PETG': 0,
    'Generic PETG @U1 0.2 nozzle': 0,
    'Generic PETG HF @U1 0.2 nozzle': 0,
    'Snapmaker ABS @U1 0.2 nozzle': 1,
    'Snapmaker ABS @U1 0.6 nozzle': 1,
    'Snapmaker ABS @U1 0.8 nozzle': 1,
    'Snapmaker ASA @U1 0.2 nozzle': 1,
    'Snapmaker ASA @U1 0.6 nozzle': 1,
    'Snapmaker ASA @U1 0.8 nozzle': 1,
    'Snapmaker PETG HF @U1 0.2 nozzle': 0,
}

PURIFIER_WARM = "SET_PURIFIER_MODE MODE=3 DESIRE_TEMP=45 FAN_SPEED=0.6 DELAY_OFF=600"
PURIFIER_COOL = "SET_PURIFIER_MODE MODE=1 DESIRE_TEMP=42 ALARM_TEMP=45 FAN_SPEED=0.6 DELAY_OFF=0"
WAIT_CHAMBER = "WAIT_CHAMBER_TEMP TIMEOUT=180"


UNPLACED_WARNING = ("This printer profile's start G-code is not Snapmaker's full U1 start sequence, so I did not add the "
                    "top-cover fan settings or the chamber wait to it. This file will not set the purifier mode, so the "
                    "top-cover fans will be off for that print. (The printer switches them off at the end of every "
                    "print and every cancel.)")


@dataclass
class ChamberPlan:
    mode: str                               # "warm" | "cool"
    hot: list[str] = field(default_factory=list)
    cold: list[str] = field(default_factory=list)
    warning: str | None = None
    placement: str = "none"                 # "full" | "mode_only" | "none"

    @property
    def line(self) -> str:
        return PURIFIER_WARM if self.mode == "warm" else PURIFIER_COOL


def _lookup(name: str) -> int | None:
    hit = FILAMENT_IS_HIGH_TEMPERATURE.get(name)
    if hit is None and name.endswith(" @System"):
        hit = FILAMENT_IS_HIGH_TEMPERATURE.get(name[:-len(" @System")])
    return hit


def is_high_temperature(name: str, settings: Mapping[str, Any] | None = None) -> bool:
    """Is this filament flagged hot? Its own settings outrank the vendor table; unlisted means not hot, as in
    Snapmaker's slicer."""
    own = (settings or {}).get("filament_is_high_temperature")
    if isinstance(own, (list, tuple)):
        own = own[0] if own else None
    if own is not None and str(own).strip() in ("0", "1"):
        return str(own).strip() == "1"
    return _lookup(name) == 1


def plan_chamber(filaments: list[tuple[str, Mapping[str, Any] | None]]) -> ChamberPlan:
    """Pick the purifier mode the way Snapmaker does, except that a MIXED plate proceeds with a warning.

    ``filaments`` are the filaments the slice USES, as (preset name, its settings). The adapt engine fills a slot that
    has no colour with a copy of the first assignment's filament (engine.py, "filaments, one per project slot"), so an
    unused slot can only repeat a used filament and cannot flip the plate.

    A plate where every filament is flagged hot is warm; otherwise cooling. A plate that mixes flagged-hot and
    not-hot filaments is the one place we depart from the vendor, who refuses it: it is the customer's printer and the
    app does not say "computer says no". We proceed, say plainly what the trade is, and choose COOLING.

    WHY COOLING, argued rather than assumed. Whichever mode is chosen one filament prints worse. The question is how
    each wrong choice FAILS.
      * Cooling for a hot filament (ABS): the chamber climbs past ALARM_TEMP (45 C), the firmware PAUSES the print after
        240 s, and the customer sees a pause he can resume or cancel. Layer adhesion may suffer; it is loud and recoverable.
      * Warm for a cold filament (PLA): there is NO temperature alarm, a 45 C recirculating chamber softens PLA in the
        extruder (heat creep, jams) and nothing tells anyone until the print has failed, possibly unattended.
    A loud, recoverable failure beats a silent one, so cooling. This is reasoning, not a measurement: nobody has printed
    the mix here.
    """
    hot = [n for n, st in filaments if is_high_temperature(n, st)]
    cold = [n for n, st in filaments if not is_high_temperature(n, st)]
    if hot and not cold:
        return ChamberPlan("warm", hot, cold)
    if not hot:
        return ChamberPlan("cool", hot, cold)
    hn, cn = ", ".join(dict.fromkeys(hot)), ", ".join(dict.fromkeys(cold))
    return ChamberPlan("cool", hot, cold, (
        f"This plate mixes filaments that want different chamber settings: {hn} wants a warm chamber and {cn} wants "
        f"cooling, so one of them will print worse whichever is chosen. I chose cooling for all of them, because if "
        f"that is wrong for {hn} the printer pauses with a chamber-too-warm alarm and you can resume or cancel, whereas "
        f"a warm chamber for {cn} gives no warning at all. Snapmaker's own slicer refuses this combination; I have not."))


def apply_chamber_gcode(machine: dict[str, Any], filaments: list[tuple[str, Mapping[str, Any] | None]]) -> ChamberPlan | None:
    """Write the purifier command and the chamber wait into a Snapmaker U1's start G-code.

    Returns None only when nothing applies: not a U1, or the start G-code already carries a purifier command (as
    Snapmaker's own 0.4 profile does). For a U1 it ALWAYS returns a plan, and ``plan.placement`` says how far it got, so a
    caller cannot mistake "found nowhere to put it" for "done".

    ANCHORS, measured on the FLATTENED profiles the hub actually hands to Orca:
      * ``Snapmaker U1 (0.4 nozzle)``: a bare ``PRINT_START`` then explicit steps, with ``M204 S10000`` and, after the
        bed wait ``M190 S{bed_temperature_initial_layer_single}``, ``G0 Z5 F10000``. This is Snapmaker's own layout:
        mode after ``M204``, wait after ``G0 Z5`` -> placement "full".
      * ``0.2``, ``0.6``, ``0.8``, ``0.4+0.6`` and ``fdm_U1``: NOT the same sequence at all, and NO LINES ARE ADDED. They
        open with ``PRINT_START TOOL_TEMP=... BED_TEMP=...`` and then heat and purge each tool. The live U1's
        ``PRINT_START`` macro (read from Moonraker's configfile) is only an initialiser: it resets flow calibration state,
        zeroes the auto-feed temperatures, then ``M84``, ``G92 E0``, ``M220 S100``. It homes nothing, heats nothing, ignores
        its arguments, and issues no SET_PURIFIER_MODE or WAIT_CHAMBER_TEMP. So "after PRINT_START" is BEFORE any heating (a
        chamber wait there waits on a cold printer), and in a hub slice of the 0.6 the bed is never heated (``BED_TEMP=0``,
        no M140/M190) and nothing homes. A purifier line in that sequence would be a guess about a start sequence that is
        itself not Snapmaker's, so placement stays "none", the slice result carries UNPLACED_WARNING and the log says so. (A
        first version put the lines after PRINT_START; the printer disproved it.)
    """
    if not is_snapmaker_u1(machine):
        return None
    gc = machine.get("machine_start_gcode")
    if isinstance(gc, str) and "SET_PURIFIER_MODE" in gc:
        return None
    plan = plan_chamber(filaments)
    if not isinstance(gc, str):
        return plan
    lines = gc.split("\n")
    stripped = [l.strip() for l in lines]
    block = ["; top cover: " + ("warm chamber" if plan.mode == "warm" else "strong cooling"), plan.line]
    want_wait = "WAIT_CHAMBER_TEMP" not in gc
    m204 = next((i for i, l in enumerate(stripped) if l == "M204 S10000"), None)
    if m204 is not None:
        lines[m204 + 1:m204 + 1] = block
        plan.placement = "mode_only"
        if want_wait:
            stripped = [l.strip() for l in lines]
            bed = next((i for i, l in enumerate(stripped) if l.startswith("M190 S{bed_temperature_initial_layer_single}")), None)
            z = None if bed is None else next(
                (i for i in range(bed + 1, min(bed + 6, len(lines))) if stripped[i] == "G0 Z5 F10000"), None)
            if z is not None:
                lines[z + 1:z + 1] = [WAIT_CHAMBER]
                plan.placement = "full"
        else:
            plan.placement = "full"
    else:
        return plan                                       # placement stays "none": the caller must say so
    machine["machine_start_gcode"] = "\n".join(lines)
    return plan


# ================================================================================================= nozzle profiles
# THE OTHER FOUR U1 MACHINE PROFILES ARE NOT FIT TO PRINT WITH (found, checked on the user's printer).
#
# Upstream OrcaSlicer 2.4.2 ships five Snapmaker U1 machine profiles. Only `Snapmaker U1 (0.4 nozzle)` carries the U1's real
# G-code. The 0.2, 0.6, 0.8 and 0.4+0.6 profiles inherit a generic five-tool toolchanger template whose start G-code is
# `PRINT_START TOOL_TEMP=... BED_TEMP=...` followed by tool heating and purging. Read from a Snapmaker U1 over Moonraker (GET only),
# its `PRINT_START` macro is an initialiser that homes nothing, heats nothing and ignores its arguments, so a hub slice of the 0.6
# had `BED_TEMP=0`, no M140/M190 and no G28 before the tool heating: it would start cold and unhomed. The same profiles also have
# no tool-change G-code, no layer-progress reporting (SET_PRINT_STATS_INFO), no timelapse hooks, no thumbnails, and a generic
# `M601` pause where the 0.4 uses the printer's own `M600` macro.
#
# WHAT SNAPMAKER DOES (Snapmaker Orca 2.3.5, read): its 0.2, 0.6 and 0.8 profiles are the 0.4 profile with 8 to 11 values changed
# (name, nozzle_diameter, printer_variant, layer-height limits, retraction, default process). EVERY *_gcode key is identical to the
# 0.4's (the 0.8 differs from it in whitespace only in change_filament_gcode). So the vendor's own design is "one G-code sequence
# for every nozzle". Snapmaker's own text cannot be used verbatim here (it uses the fork-only `chamber_cooling_mode`), so we use
# upstream's `Snapmaker U1 (0.4 nozzle)` G-code, which is the same design in a form 2.4.2 evaluates and which is the sequence the
# user's printer is running on its current plate.
#
# WHAT IS COPIED: only the G-code/sequence keys below, from the 0.4 profile into each other U1 machine profile. Nozzle
# values (diameter, variant, layer limits, retraction, nozzle type) stay upstream's own for that nozzle, so this changes
# no number. `Snapmaker U1 (0.4+0.6 nozzle)` has no Snapmaker original to compare with; its G-code is the machine's, not the
# nozzle's, so it gets the same, and that part is inference, not measurement.
U1_BASE_PROFILE = "Snapmaker U1 (0.4 nozzle)"
# NO SNAPMAKER ORIGINAL: the fork has no `0.4+0.6` profile at all, so for this one the "G-code is the machine's, not the
# nozzle's" reading is INFERENCE from the 0.2, 0.6 and 0.8 (which do match the 0.4's G-code exactly). The customer is told.
INFERRED_U1_PROFILES = ("Snapmaker U1 (0.4+0.6 nozzle)",)
U1_SHARED_SEQUENCE_KEYS = ("machine_start_gcode", "machine_end_gcode", "change_filament_gcode", "layer_change_gcode",
                           "before_layer_change_gcode", "machine_pause_gcode", "thumbnails")


def complete_u1_machine(profile: dict[str, Any], base: Mapping[str, Any] | None) -> list[str]:
    """Give a non-0.4 Snapmaker U1 machine profile the U1's real G-code sequence. ``profile`` is edited in place.

    Returns what was done as plain sentences (empty when nothing applied). If ``base`` (the resolved 0.4 profile) is
    missing or has no start G-code of the right shape, nothing is changed and the sentence says so, so the caller
    can tell the customer instead of passing the profile off as fit.
    """
    if not is_snapmaker_u1(profile) or profile.get("name") == U1_BASE_PROFILE:
        return []
    start = (base or {}).get("machine_start_gcode")
    if not isinstance(start, str) or "M204 S10000" not in start:
        return [f"{profile.get('name')}: Snapmaker's U1 start sequence was not available to complete this profile, "
                "so it still starts without heating the bed or homing."]
    changed = [k for k in U1_SHARED_SEQUENCE_KEYS if k in base and profile.get(k) != base[k]]
    for k in changed:
        profile[k] = base[k]
    if not changed:
        return []
    said = (f"{profile.get('name')}: upstream OrcaSlicer's profile has no U1 start sequence (it would start without "
            f"heating the bed or homing), so Snapmaker's standard U1 sequence from the 0.4 profile was used "
            f"({len(changed)} G-code settings).")
    if profile.get("name") in INFERRED_U1_PROFILES:
        said += (" Snapmaker's own app has no matching profile for this nozzle combination to check against, so this "
                 "is our inference from the single-nozzle profiles and not a copy of a vendor-matched one.")
    return [said]
