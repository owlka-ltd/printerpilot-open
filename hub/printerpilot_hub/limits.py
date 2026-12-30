"""What each printer will accept, checked when a file is SLICED, with a fix for every refusal.

THE PROBLEM. A slice can carry a value one printer tolerates and another refuses, and the result is a file that
simply dies on the second machine with nothing said until it is on the bed. Orca flags some of these and leaves
you stuck. This module knows each printer's limits, checks the settings the slice is about to use against the
printer it is DESTINED for, and when a value is out of range says so in plain English and offers the way out:
the nearest legal value, or the printer of his that would take it as it is.

WHERE THE LIMITS COME FROM, and why there are two sources:

* ``printer_limits.json`` -- facts about the MACHINE that no Orca profile states (its heaters' ceilings, whether it has a
  chamber heater, how low its Z axis goes). Every value carries its source and a basis: ``machine`` (read from the printer's
  own configuration), ``spec`` (the maker's published figure) or ``owner`` (recorded observation). A printer or a field not
  in the file is UNKNOWN and is not checked.
* The destination's own resolved Orca machine profile -- the layer-height range it declares. Not copied into the
  table, because the profile is the single place Orca itself reads it from and a copy would drift.

TWO SEVERITIES, and the line between them is the point:

* ``stop``  -- the machine itself says no (a heater ceiling, an axis limit it reports, a layer height its own
  profile forbids). Slicing is refused, and the refusal carries ``fix``: the legal value to use instead.
* ``look``  -- worth knowing and not provably fatal: an ``owner`` observation (a negative Z offset on a printer
  whose own configuration allows it), or a setting the printer will quietly ignore (a chamber temperature on a
  machine with no chamber heater). The slice goes ahead, and the sentence says what to do.

An unknown limit never produces either. ``Report.unchecked`` says plainly which questions could not be asked, so
"nothing wrong" is never read as "everything checked".

NOTHING HERE TALKS TO A PRINTER. The live, per-send version of some of these checks is ``preflight.py``, which asks
the machine moments before a send; this runs earlier, with no printer needed, so a file is right before it exists.

THREAT MODEL: ordinary mistakes (a hotter bed than the machine reaches, a Z offset carried over from another
printer's profile). It does not defend against someone hand-editing G-code.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from .slicer.profiles import _norm, identity_names

STOP, LOOK = "stop", "look"
TABLE_PATH = Path(__file__).with_name("printer_limits.json")

# Orca names the plate in use with `curr_bed_type`; each plate has its own temperature settings.
PLATE_KEYS = {
    "Cool Plate": ("cool_plate_temp", "cool_plate_temp_initial_layer", "cool plate"),
    "Engineering Plate": ("eng_plate_temp", "eng_plate_temp_initial_layer", "engineering plate"),
    "High Temp Plate": ("hot_plate_temp", "hot_plate_temp_initial_layer", "high temp plate"),
    "Textured PEI Plate": ("textured_plate_temp", "textured_plate_temp_initial_layer", "textured PEI plate"),
    "Textured Cool Plate": ("textured_cool_plate_temp", "textured_cool_plate_temp_initial_layer",
                            "textured cool plate"),
    "Supertack Plate": ("supertack_plate_temp", "supertack_plate_temp_initial_layer", "supertack plate"),
}
NOZZLE_KEYS = ("nozzle_temperature", "nozzle_temperature_initial_layer")
# The rules whose settings live in a FILAMENT preset (an override of one applies to every filament in a slice).
FILAMENT_RULES = frozenset({"bed_temp", "nozzle_temp", "chamber"})
LAYER_KEYS = (("layer_height", "layer height"), ("initial_layer_print_height", "first layer height"))


# ------------------------------------------------------------------------------------------------- the table
def load_table(path: Path = TABLE_PATH) -> dict[str, Any]:
    doc = json.loads(path.read_text(encoding="utf-8"))
    bad = validate(doc)
    if bad:
        raise ValueError("printer_limits.json is invalid: " + "; ".join(bad))
    return doc


def validate(doc: dict[str, Any]) -> list[str]:
    """Every value must say where it came from. A number with no source is how a guess gets into a table."""
    errs: list[str] = []
    for mk, model in (doc.get("models") or {}).items():
        if not model.get("aliases"):
            errs.append(f"{mk}: no aliases, so nothing could ever match it")
        for field_name, entry in model.items():
            if field_name in ("name", "aliases"):
                continue
            if not isinstance(entry, dict) or "value" not in entry:
                errs.append(f"{mk}.{field_name}: not a {{value, basis, source}} entry")
                continue
            if entry.get("basis") not in ("machine", "spec", "owner"):
                errs.append(f"{mk}.{field_name}: basis must be machine, spec or owner")
            if not str(entry.get("source") or "").strip():
                errs.append(f"{mk}.{field_name}: no source")
    return errs


_TABLE: dict[str, Any] | None = None


def table() -> dict[str, Any]:
    global _TABLE
    if _TABLE is None:
        _TABLE = load_table()
    return _TABLE


def model_for(printer: Mapping[str, Any] | None, profile_model: str | None = None,
              tbl: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """The table entry for this printer, or None when it is not in the table. ``printer`` is a paired-printer entry;
    ``profile_model`` is the Orca machine profile's ``printer_model``, used when no printer was named."""
    names: set[str] = set()
    if printer:
        names |= identity_names(dict(printer))
    if profile_model:
        names.add(_norm(profile_model))
    names.discard("")
    for model in (tbl or table())["models"].values():
        if names & set(model["aliases"]):
            return model
    return None


def _val(model: dict[str, Any] | None, key: str) -> Any:
    e = (model or {}).get(key)
    return e["value"] if isinstance(e, dict) else None


# -------------------------------------------------------------------------------------------------- results
@dataclass
class Issue:
    rule: str                       # bed_temp | nozzle_temp | chamber | z_offset | layer_height | gcode_*
    key: str                        # the setting
    label: str                      # its plain name
    value: Any
    severity: str
    sentence: str                   # what is wrong, in plain English
    fix: str                        # what to do about it. Never empty: a refusal with no way forward is a dead end
    set_to: dict[str, Any] = field(default_factory=dict)       # the settings that apply the fix, {} when none can
    elsewhere: list[str] = field(default_factory=list)         # his printers that would take it as it is

    def to_dict(self) -> dict[str, Any]:
        return {"rule": self.rule, "key": self.key, "label": self.label, "value": self.value,
                "severity": self.severity, "sentence": self.sentence, "fix": self.fix, "set_to": self.set_to,
                "elsewhere": self.elsewhere}


@dataclass
class Report:
    target: str = ""
    issues: list[Issue] = field(default_factory=list)
    unchecked: list[str] = field(default_factory=list)

    @property
    def stops(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == STOP]

    @property
    def looks(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == LOOK]

    def fixes(self) -> dict[str, Any]:
        """The settings that apply every offered fix, ready to merge into a slice's overrides."""
        out: dict[str, Any] = {}
        for i in self.issues:
            out.update(i.set_to)
        return out

    def headline(self) -> str:
        if self.stops:
            return self.stops[0].sentence
        if self.looks:
            return self.looks[0].sentence
        return ""

    def to_dict(self) -> dict[str, Any]:
        return {"target": self.target, "stop": [i.to_dict() for i in self.stops],
                "look": [i.to_dict() for i in self.looks], "unchecked": list(self.unchecked)}


# ------------------------------------------------------------------------------------------------- helpers
def _nums(v: Any) -> list[float | None]:
    """Every number in a setting that may be a scalar or a list of them; None where one cannot be read."""
    items = v if isinstance(v, (list, tuple)) else [v]
    out: list[float | None] = []
    for x in items:
        try:
            if isinstance(x, bool):
                raise ValueError
            out.append(float(str(x).strip().rstrip("%")))
        except (TypeError, ValueError):
            out.append(None)
    return out


def _fmt(x: float) -> str:
    return f"{x:.4f}".rstrip("0").rstrip(".") if x != int(x) else str(int(x))


def _shaped(original: Any, new: list[float | None]) -> Any:
    """The new value in the SAME shape as the old one (a list stays a list, a scalar stays a scalar), as strings:
    that is how Orca presets store numbers, and an override of a different shape is silently not applied."""
    vals = [_fmt(n) if n is not None else o for n, o in zip(new, original if isinstance(original, (list, tuple))
                                                           else [original])]
    return vals if isinstance(original, (list, tuple)) else vals[0]


def _name(entry: Mapping[str, Any] | None, model: dict[str, Any] | None) -> str:
    return str((entry or {}).get("name") or (model or {}).get("name") or "this printer")


def _others(owned: list[Mapping[str, Any]], target_id: str | None, ok) -> list[str]:
    out = []
    for p in owned:
        if target_id is not None and str(p.get("id")) == target_id:
            continue
        m = model_for(p)
        if m is not None and ok(m):
            out.append(str(p.get("name") or p.get("id")))
    return out


def _or_use(names: list[str]) -> str:
    if not names:
        return ""
    return f" Or print this on your {' or '.join(names)}, which takes it as it is."


# -------------------------------------------------------------------------------------------------- the check
def check_settings(settings: Mapping[str, Any], printer: Mapping[str, Any] | None, *,
                   owned: list[Mapping[str, Any]] | None = None, machine: Mapping[str, Any] | None = None,
                   tbl: dict[str, Any] | None = None) -> Report:
    """Check the settings a slice is about to use against the printer it is for.

    ``settings`` is the MERGED set (machine + filament + process + the caller's overrides). ``machine`` is the
    resolved Orca machine profile of the destination, for the layer-height range and for naming the model when
    ``printer`` is None. Returns a ``Report``; never raises for a value it cannot read (that value is skipped).
    """
    owned = list(owned or [])
    machine = machine or {}
    model = model_for(printer, str(machine.get("printer_model") or "") or None, tbl)
    pname = _name(printer, model)
    pid = str(printer.get("id")) if printer and printer.get("id") is not None else None
    rep = Report(target=pname)
    if model is None:
        rep.unchecked.append(f"I do not know the limits of the {pname}, so its temperatures and Z height were not "
                             "checked.")

    # ---- bed temperature, for the plate that will be used
    max_bed = _val(model, "bed_temp_max_c")
    if max_bed is not None:
        # The plate in use is `curr_bed_type` when the file sets it, else the machine's own `default_bed_type` (the
        # Snapmaker U1 profile states "Textured PEI Plate"). Neither: Orca's own default is not something this
        # module will assume, so the bed is reported as unchecked instead.
        plate = str(settings.get("curr_bed_type") or settings.get("default_bed_type") or "")
        if plate in PLATE_KEYS:
            keys = PLATE_KEYS[plate]
            for k in keys[:2]:
                vals = _nums(settings.get(k))
                over = [v for v in vals if v is not None and v > max_bed]
                if over:
                    worst = max(over)
                    where = "first layer " if k.endswith("_initial_layer") else ""
                    elsewhere = _others(owned, pid, lambda m, w=worst: (_val(m, "bed_temp_max_c") or 0) >= w)
                    rep.issues.append(Issue(
                        "bed_temp", k, f"{where}bed temperature ({keys[2]})", worst, STOP,
                        f"The {where}bed temperature for the {keys[2]} is {_fmt(worst)} °C and your {pname} "
                        f"cannot heat its bed above {_fmt(max_bed)} °C.",
                        f"Lower it to {_fmt(max_bed)} °C, the hottest your {pname} reaches." + _or_use(elsewhere),
                        {k: _shaped(settings.get(k), [min(v, max_bed) if v is not None else None for v in vals])},
                        elsewhere))
        else:
            rep.unchecked.append("The bed temperature was not checked, because neither the file nor the printer's "
                                 "profile says which build plate it is for.")

    # ---- nozzle temperature
    max_noz = _val(model, "nozzle_temp_max_c")
    if max_noz is not None:
        for k in NOZZLE_KEYS:
            vals = _nums(settings.get(k))
            over = [v for v in vals if v is not None and v > max_noz]
            if over:
                worst = max(over)
                where = "first layer " if k.endswith("_initial_layer") else ""
                elsewhere = _others(owned, pid, lambda m, w=worst: (_val(m, "nozzle_temp_max_c") or 0) >= w)
                rep.issues.append(Issue(
                    "nozzle_temp", k, f"{where}nozzle temperature", worst, STOP,
                    f"The {where}nozzle temperature is {_fmt(worst)} °C and your {pname} cannot heat its nozzle "
                    f"above {_fmt(max_noz)} °C.",
                    f"Lower it to {_fmt(max_noz)} °C, the hottest your {pname} reaches." + _or_use(elsewhere),
                    {k: _shaped(settings.get(k), [min(v, max_noz) if v is not None else None for v in vals])},
                    elsewhere))

    # ---- a chamber temperature on a printer with no chamber heater
    if model is not None and _val(model, "chamber_heater") is False:
        vals = _nums(settings.get("chamber_temperature"))
        want = [v for v in vals if v is not None and v > 0]
        if want:
            elsewhere = _others(owned, pid, lambda m: _val(m, "chamber_heater") is True)
            rep.issues.append(Issue(
                "chamber", "chamber_temperature", "chamber temperature", max(want), LOOK,
                f"This asks for a heated chamber ({_fmt(max(want))} °C) and your {pname} has no chamber heater, so "
                "the request is ignored and the print runs without the heat it expects.",
                "Set the chamber temperature to 0, and expect to need a warmer room or a draught shield for this "
                "material." + _or_use(elsewhere),
                {"chamber_temperature": _shaped(settings.get("chamber_temperature"),
                                                [0.0 if v is not None else None for v in vals])},
                elsewhere))

    # ---- Z offset
    z = _nums(settings.get("z_offset"))
    z = z[0] if z else None
    if model is not None and z is not None and z < 0:
        floor = _val(model, "z_hard_floor_mm")
        ok_neg = _val(model, "z_negative_ok")
        takes = _others(owned, pid, lambda m, zz=z: _val(m, "z_negative_ok") is True)
        if floor is not None and z < floor:
            rep.issues.append(Issue(
                "z_offset", "z_offset", "Z offset", z, STOP,
                f"The Z offset is {_fmt(z)} mm, which puts the nozzle {_fmt(-z)} mm below the bed. Your {pname} "
                f"cannot move lower than {_fmt(floor)} mm, so it would stop part-way with a 'move out of range' "
                "error.",
                f"Set the Z offset to {'0' if ok_neg is False else _fmt(floor)}." + _or_use(takes),
                {"z_offset": _fmt(0.0 if ok_neg is False else floor)}, takes))
        elif ok_neg is False:
            rep.issues.append(Issue(
                "z_offset", "z_offset", "Z offset", z, LOOK,
                f"The Z offset is {_fmt(z)} mm, which puts the nozzle {_fmt(-z)} mm below the bed. Bambu printers "
                f"accept that, and other printers have been seen to stop on it. Your {pname} may refuse it.",
                "Set the Z offset to 0 unless you meant this." + _or_use(takes),
                {"z_offset": "0"}, takes))
    elif model is None and z is not None and z < 0:
        rep.unchecked.append(f"The Z offset is {_fmt(z)} mm, below the bed, and I do not know how low your {pname} "
                             "can go.")

    # ---- layer height, from the destination's own profile
    lo = _nums(machine.get("min_layer_height"))
    hi = _nums(machine.get("max_layer_height"))
    lo, hi = (lo[0] if lo else None), (hi[0] if hi else None)
    for k, label in LAYER_KEYS:
        v = _nums(settings.get(k))
        v = v[0] if v else None
        if v is None:
            continue
        if hi is not None and v > hi + 1e-9:
            rep.issues.append(Issue(
                "layer_height", k, label, v, STOP,
                f"The {label} is {_fmt(v)} mm and your {pname} is set up for no more than {_fmt(hi)} mm.",
                f"Use {_fmt(hi)} mm, the thickest it allows.", {k: _fmt(hi)}))
        elif lo is not None and v < lo - 1e-9:
            rep.issues.append(Issue(
                "layer_height", k, label, v, STOP,
                f"The {label} is {_fmt(v)} mm and your {pname} is set up for no less than {_fmt(lo)} mm.",
                f"Use {_fmt(lo)} mm, the thinnest it allows.", {k: _fmt(lo)}))
    return rep


def check_gcode(scan: Any, printer: Mapping[str, Any] | None, *, owned: list[Mapping[str, Any]] | None = None,
                machine: Mapping[str, Any] | None = None, tbl: dict[str, Any] | None = None) -> list[Issue]:
    """The same limits applied to the FINISHED file, via ``gcode_scan.Scan``: what the printer will actually be
    told, which is not always what the settings said (a start macro or a plugin can add a move). Only hard limits
    here, and no ``set_to``: a finished file cannot be patched, so the fix is to slice again."""
    owned = list(owned or [])
    model = model_for(printer, str((machine or {}).get("printer_model") or "") or None, tbl)
    if model is None:
        return []
    pname = _name(printer, model)
    out: list[Issue] = []
    floor = _val(model, "z_hard_floor_mm")
    mz = getattr(scan, "min_z", None)
    if floor is not None and mz is not None and getattr(scan, "moves_trustworthy", True) and mz < floor:
        out.append(Issue("gcode_z", "min_z", "lowest Z in the file", mz, STOP,
                         f"The sliced file moves down to Z {_fmt(mz)} mm and your {pname} cannot go lower than "
                         f"{_fmt(floor)} mm, so it would stop with a 'move out of range' error.",
                         "Slice it again with the Z offset at 0."))
    for attr, key, label in (("bed_target_c", "bed_temp_max_c", "bed"), ("nozzle_target_c", "nozzle_temp_max_c",
                                                                      "nozzle")):
        mx, got = _val(model, key), getattr(scan, attr, None)
        if mx is not None and got is not None and got > mx:
            out.append(Issue(f"gcode_{label}", attr, f"{label} temperature in the file", got, STOP,
                             f"The sliced file heats the {label} to {_fmt(got)} °C and your {pname} stops at "
                             f"{_fmt(mx)} °C.",
                             f"Slice it again with the {label} temperature at {_fmt(mx)} °C or lower."
                             + _or_use(_others(owned, str((printer or {}).get("id")) if printer else None,
                                               lambda m, g=got, k=key: (_val(m, k) or 0) >= g))))
    return out
