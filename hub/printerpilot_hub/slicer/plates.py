"""Which build plate a slice is FOR, decided per printer, so the bed temperature is never Orca's accident.

THE TRAP (and measured again on Orca 2.4.2). Orca's command line slices for ``Cool Plate`` unless it is told otherwise,
whatever the printer: it ignores a machine profile's own ``default_bed_type`` (the Snapmaker U1 profile states "Textured PEI
Plate" and the CLI still wrote ``curr_bed_type = Cool Plate``). The first-layer bed temperature is then the filament's
figure for THAT plate:

    printer what a plain CLI slice got what the user's own files for it use SV08 Max Cool Plate, bed 35 C High Temp Plate,
    65 C (22 of 22 files) U1 Cool Plate, bed 0 C (M140 S0, cold bed) Textured PEI Plate, 65 C (15 of 18 files) A1 Cool
    Plate, bed 35 C Textured PEI Plate, 65 C

so a PLA print on the SV08 started on a 35 C bed and did not stick.

WHERE THE ANSWER COMES FROM. ``printer_limits.json`` carries ``default_bed_plate`` per printer, each with its basis and the
count of files behind it. A printer not in that table falls back to the machine profile's own ``default_bed_type``; a
printer with neither is left to Orca, and nothing here pretends to know better.

WHAT THIS NEVER DOES: override the customer. A ``curr_bed_type`` in the request's overrides, or one stated by a preset the
customer chose, is left alone. And it never invents a temperature: if the filament has no figure for the plate (the U1's
Snapmaker PLA states one for the high temp plate only), the customer is TOLD the bed will be cold -- and the slice is then
refused outright, because the finished file heats the bed to under 50 C (``bed_floor.py``).

WHERE IT RUNS. ``service.py`` calls ``choose`` with the paired printer; ``runner.slice`` calls it again, with no printer
(the machine profile's ``printer_model`` finds the table entry), for any caller that named no plate. That second call is
what covers a script that drives the runner directly, which is how a paddle came to print on a 35 C bed.

THREAT MODEL: a default nobody chose. It is not defence against a hand-edited preset.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from .. import limits

KEY = "curr_bed_type"


@dataclass
class Choice:
    set_to: dict[str, Any] = field(default_factory=dict)     # {"curr_bed_type": plate} when this module chose one, else {}
    plate: str | None = None                                  # the plate the slice will really use, if known
    notes: list[str] = field(default_factory=list)            # plain English for the customer


def _first(v: Any) -> Any:
    return v[0] if isinstance(v, (list, tuple)) and v else v


def _temp(settings: Mapping[str, Any], plate: str, initial: bool = True) -> float | None:
    keys = limits.PLATE_KEYS.get(plate)
    if not keys:
        return None
    raw = _first(settings.get(keys[1] if initial else keys[0]))
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def choose(printer: Mapping[str, Any] | None, machine: Mapping[str, Any], preset_settings: Mapping[str, Any],
           overrides: Mapping[str, Any], *, can_set: bool = True) -> Choice:
    """``preset_settings`` is machine + filament + process merged WITHOUT overrides; ``overrides`` are the customer's.

    ``can_set`` is whether the runner can route ``curr_bed_type`` into a preset at all. It can only when the settings
    catalogue lists the key (or a preset already holds it): the runner REFUSES a key it cannot place, so setting one
    blindly would turn "the plate was Orca's default" into "nothing was sliced". When it cannot, the slice runs as it
    always did and the customer is told which plate it used."""
    out = Choice()
    model = limits.model_for(printer, str(machine.get("printer_model") or "") or None)
    stated = overrides.get(KEY) or preset_settings.get(KEY)
    if stated:
        out.plate = str(_first(stated))                # theirs. Say nothing about the plate, only check the bed below
    else:
        table_plate = limits._val(model, "default_bed_plate")
        plate = table_plate or _first(machine.get("default_bed_type")) or None
        if plate and plate in limits.PLATE_KEYS and not can_set:
            out.notes.append(f"I could not choose the {plate} for this slice, so Orca used its own default, the Cool "
                             f"Plate. Check the bed temperature before you print.")
        elif plate and plate in limits.PLATE_KEYS:
            out.set_to, out.plate = {KEY: plate}, str(plate)
            why = "what your files for this printer use" if table_plate else "what this printer's own profile says"
            out.notes.append(f"Sliced for the {plate} ({why}). Orca's default would have been the Cool Plate.")
    # A plate with no bed temperature in the filament means a cold bed. Only a printer KNOWN to have a heated bed is
    # told so; for an unknown one the figure could be deliberate.
    if out.plate and limits._val(model, "bed_temp_max_c"):
        merged = {**preset_settings, **overrides, **out.set_to}
        t = _temp(merged, out.plate)
        # A PLA with no figure for this printer's plate gets the owner's own figure, when the table has one (the U1's bundled
        # Snapmaker PLA states 0 for the Textured PEI plate; a Snapmaker U1 files use 65 C). Only a value nobody stated is
        # filled: a temperature in the customer's overrides is theirs, and is then checked like any other.
        owner_c = limits._val(model, "pla_bed_temp_c")
        keys = limits.PLATE_KEYS.get(out.plate)
        if t is not None and t <= 0 and owner_c and keys and str(_first(merged.get("filament_type")) or "").upper() == "PLA" \
                and not any(k in overrides for k in keys[:2]):
            out.set_to.update({keys[0]: str(owner_c), keys[1]: str(owner_c)})
            out.notes.append(f"This filament has no bed temperature for the {out.plate}, so I used {owner_c}°C, what "
                             f"your own PLA files for this printer use.")
        elif t is not None and t <= 0 and has_fallback(merged, out.plate) and keys and not any(k in overrides for k in keys[:2]):
            pass                     # the slice fills it per filament (fill_filament_temps) and says which figure it used
        elif t is not None and t <= 0:
            out.notes.append(
                f"This filament has no bed temperature for the {out.plate}, so the bed will stay cold and the first "
                f"layer may not stick. Set the bed temperature for that plate in Slicer settings if you want it heated.")
    return out


# ============================================================================== EVERY filament gets a temperature for the plate
# WHY (OrcaSlicer 2.5.1). 2.4.2 heated the bed from filament 1 and ignored what the others said about the plate. 2.5.1 checks
# EVERY filament: a filament with no temperature (0) for the plate the slice is for is refused, "Textured PEI Plate does not
# support filament 2" (measured: Snapmaker PLA Silk @U1 + Snapmaker PLA @U1 on the U1), and Snapmaker ABS @U1 alone on the U1's
# Textured PEI plate exits 195. ``choose`` looks at the merged settings only, so it cannot see filament 2. This fills each
# filament's figure for the plate, in its own preset file, from, in order:
#   1. the owner's PLA figure for this printer (``pla_bed_temp_c``, a PLA only), as ``choose`` already did for filament 1;
#   2. the SAME filament's figure for the closest plate (``CLOSEST``: a textured PEI sheet runs at the smooth PEI / High Temp
#      figure, which is how Snapmaker's and Bambu's own profiles pair them; Snapmaker ABS @U1 states 100 C there);
#   3. nothing: the filament is left as it is and the customer gets a plain sentence. A temperature is never invented.
# A plate temperature the customer set (in the overrides) is theirs and is never replaced. The 50 C bed floor
# (``bed_floor.py``) still checks the finished file, and the printer's own maximum still applies (limits.py).
CLOSEST = {
    "Textured PEI Plate": ("High Temp Plate", "Engineering Plate"),
    "High Temp Plate": ("Textured PEI Plate", "Engineering Plate"),
    "Engineering Plate": ("High Temp Plate", "Textured PEI Plate"),
    "Cool Plate": ("Textured Cool Plate", "Supertack Plate"),
    "Textured Cool Plate": ("Cool Plate", "Supertack Plate"),
    "Supertack Plate": ("Cool Plate", "Textured Cool Plate"),
}


def _num(v: Any) -> float | None:
    try:
        return float(_first(v))
    except (TypeError, ValueError):
        return None


def _shape(old: Any, value: str) -> Any:
    return [value] * len(old) if isinstance(old, list) and old else ([value] if isinstance(old, list) else value)


def fill_filament_temps(machine: Mapping[str, Any], plate: str | None, filaments: list[tuple[str, dict[str, Any]]],
                        overrides: Mapping[str, Any], printer: Mapping[str, Any] | None = None) -> list[str]:
    """Give each filament (``(name, settings)``, edited in place) a bed temperature for ``plate`` where it has none.
    -> sentences for the customer. Only for a printer KNOWN to have a heated bed (``bed_temp_max_c``), as in ``choose``."""
    keys = limits.PLATE_KEYS.get(str(plate or ""))
    if not keys:
        return []
    model = limits.model_for(printer, str(machine.get("printer_model") or "") or None)
    max_c = limits._val(model, "bed_temp_max_c")
    if not max_c or any(k in overrides for k in keys[:2]):
        return []
    owner_c = limits._val(model, "pla_bed_temp_c")
    notes: list[str] = []
    for i, (name, d) in enumerate(filaments, start=1):
        cur, cur_first = _num(d.get(keys[0])), _num(d.get(keys[1]))
        if (cur or 0) > 0 and (cur_first or 0) > 0:
            continue
        label = f"filament {i} ({name})" if len(filaments) > 1 else name
        if owner_c and str(_first(d.get("filament_type")) or "").upper() == "PLA":
            v, v1, why = float(owner_c), float(owner_c), "what your own PLA files for this printer use"
        else:
            v = v1 = None
            why = ""
            for other in CLOSEST.get(str(plate), ()):
                ok = limits.PLATE_KEYS[other]
                a, b = _num(d.get(ok[0])), _num(d.get(ok[1]))
                if (a or 0) > 0:
                    v, v1, why = a, (b if (b or 0) > 0 else a), f"its own temperature for the {other}"
                    break
        if v is None:
            notes.append(f"{label[0].upper() + label[1:]} has no bed temperature for the {plate}, and none for a similar "
                         f"plate, so PrinterPilot cannot pick a safe one. OrcaSlicer will not slice it for this plate: set "
                         f"the bed temperature for the {plate} in Slicer settings, or choose another plate.")
            continue
        v, v1 = min(v, float(max_c)), min(v1, float(max_c))
        if (cur or 0) <= 0:
            d[keys[0]] = _shape(d.get(keys[0]), f"{v:g}")
        if (cur_first or 0) <= 0:
            d[keys[1]] = _shape(d.get(keys[1]), f"{v1:g}")
        notes.append(f"{label[0].upper() + label[1:]} has no bed temperature for the {plate}, so I used {v:g}°C, {why}.")
    return notes


def has_fallback(settings: Mapping[str, Any], plate: str, owner_pla_c: Any = None) -> bool:
    """Would ``fill_filament_temps`` find a figure for this filament? (``choose`` then does not say the bed stays cold.)"""
    if owner_pla_c and str(_first(settings.get("filament_type")) or "").upper() == "PLA":
        return True
    return any((_num(settings.get(limits.PLATE_KEYS[o][0])) or 0) > 0 for o in CLOSEST.get(plate, ()))


# ------------------------------------------------------------------------------------------------ the brim
BRIM_KEY = "brim_type"
ORCA_DEFAULT_BRIM = "auto_brim"
_BRIM_WORDS = {"auto_brim": "automatic", "outer_only": "outside-only", "inner_only": "inside-only",
               "outer_and_inner": "inside-and-outside", "brim_ears": "brim ears", "painted": "painted"}


def brim(preset_settings: Mapping[str, Any], overrides: Mapping[str, Any], *, can_set: bool = True) -> Choice:
    """NO BRIM UNLESS HE ASKED (the cost is trimming it off by hand, and he is happy with one that is genuinely needed). The stock
    Sovol SV08 MAX profile ships ``auto_brim``, which is how his 255% dragon got one; the Bambu Studio path already forced
    ``no_brim`` (``bambu_cli.py``) and the Orca path did not.

    His own ``brim_type`` in the request is kept, with its reason stated. Otherwise the slice is set to ``no_brim``, and
    when the preset wanted a brim, a sentence says it was turned off and how to turn it back on."""
    out = Choice(plate=None)
    asked = _first(overrides.get(BRIM_KEY)) if BRIM_KEY in overrides else None
    if asked is not None:
        if str(asked) not in ("no_brim", "none", ""):
            out.notes.append(f"Brim: {_BRIM_WORDS.get(str(asked), str(asked))}, because you asked for one.")
        return out
    if not can_set:                         # a settings list with no brim_type (as ``choose``'s plate): leave it to Orca
        return out
    out.set_to[BRIM_KEY] = "no_brim"
    # A preset that does not set it gets Orca's own default, the automatic brim (OrcaSlicer PrintConfig.cpp, btAutoBrim):
    # the Snapmaker U1's stock process profile is one. So that brim was turned off too, and he is told.
    preset = str(_first(preset_settings.get(BRIM_KEY)) or ORCA_DEFAULT_BRIM)
    if preset not in ("no_brim", "none", ""):
        # Said as what PrinterPilot did, not as a fact about the preset: "the preset's automatic brim is off" read as a
        # contradiction next to the preset's own "Brim: Automatic" (real-maker check).
        out.notes.append(f"No brim: PrinterPilot turned off the preset's {_BRIM_WORDS.get(preset, preset)} brim, so there is "
                         "nothing to trim. Turn Brim on in the settings if this part needs one to stay down.")
    return out
