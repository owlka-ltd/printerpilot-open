"""Make a "My preset" filament preset from a spool in the customer's own Spoolman (docs/HUB-API-CONTRACT.md,
"A filament preset from a Spoolman spool").

The idea is the one in StodgyWaif's MIT OrcaSlicer plugin (Spoolman inventory -> filament presets). Nothing of that
plugin is used or run: this is a native rebuild on the hub's own pieces. The spool is read through the printer's
Moonraker Spoolman proxy (`MoonrakerDriver.spoolman_spools`, a GET), the parent is one of the Orca system filament
profiles the hub already lists for that printer (`ProfileStore.presets_for`), and the result is an ordinary entry in
"My presets" (`my_presets.py`): a parent filament name plus the overrides that make it THIS spool.

WHAT IS SET, and only when Spoolman has the figure: the colour, diameter, density, cost per kg (from the spool's price
and net weight), nozzle temperature for the first layer and the rest, and the bed temperature for every build plate the
parent profile prints on. Everything else is inherited from the parent and the answer says which.

THE BED IS NEVER UNDER 50 C. A bed figure from Spoolman under 50 is raised to 50, and so is any plate temperature the parent
profile carries between 1 and 49 (Orca's Cool Plate for PLA is 35, which is the setting that failed a print), and the answer says
so in words. A plate temperature of 0 is Orca's "this filament is not for that plate" and is left alone.

`filament_vendor` is not a setting a slice may change (the schema marks it unsettable), so the brand goes in the
preset's name and its `vendor` field instead, and the answer says so.

THREAT MODEL: ordinary mistakes -- a Spoolman with half its fields empty, an odd figure typed into it, a material Orca has
no profile for on this printer. Not a hostile Spoolman.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable

from .. import colour_names
from ..bed_floor import FLOOR_C
from .my_presets import MAX_NAME
from .profiles import ProfileError, ProfileStore, ResolvedPreset

SOURCE_KIND = "spoolman"

# The bed temperature of each build plate, first layer and the rest. All are filament settings (`coInts`).
PLATE_KEYS: tuple[tuple[str, str], ...] = (
    ("hot_plate_temp", "High Temp Plate"), ("hot_plate_temp_initial_layer", "High Temp Plate, first layer"),
    ("textured_plate_temp", "Textured PEI Plate"), ("textured_plate_temp_initial_layer", "Textured PEI Plate, first layer"),
    ("cool_plate_temp", "Cool Plate"), ("cool_plate_temp_initial_layer", "Cool Plate, first layer"),
    ("textured_cool_plate_temp", "Textured Cool Plate"),
    ("textured_cool_plate_temp_initial_layer", "Textured Cool Plate, first layer"),
    ("eng_plate_temp", "Engineering Plate"), ("eng_plate_temp_initial_layer", "Engineering Plate, first layer"),
    ("supertack_plate_temp", "SuperTack Plate"), ("supertack_plate_temp_initial_layer", "SuperTack Plate, first layer"),
)
_LABELS = {"filament_colour": "Colour", "filament_diameter": "Diameter (mm)", "filament_density": "Density (g/cm³)",
           "filament_cost": "Cost per kg", "nozzle_temperature": "Nozzle temperature",
           "nozzle_temperature_initial_layer": "Nozzle temperature, first layer",
           "nozzle_temperature_range_low": "Lowest recommended nozzle temperature",
           "nozzle_temperature_range_high": "Highest recommended nozzle temperature",
           "filament_vendor": "Brand", **dict(PLATE_KEYS)}
# What the answer lists as inherited when Spoolman did not supply it (the settings a customer would ask about).
_REPORTED = ("filament_colour", "filament_diameter", "filament_density", "filament_cost", "nozzle_temperature",
             "nozzle_temperature_initial_layer", *[k for k, _ in PLATE_KEYS])

# Figures outside these are a typo in Spoolman, not a filament: they are not used, and the answer says so.
EXTRUDER_RANGE = (150.0, 350.0)
BED_RANGE = (1.0, 130.0)
DIAMETER_RANGE = (1.0, 3.5)
DENSITY_RANGE = (0.5, 3.0)


class SpoolPresetError(Exception):
    def __init__(self, status: int, reason: str, fix: str = ""):
        super().__init__(reason)
        self.status, self.reason, self.fix = status, reason, fix


def _norm(s: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def _first(v: Any) -> Any:
    return v[0] if isinstance(v, list) and v else (None if isinstance(v, list) else v)


def _num(v: Any) -> float | None:
    try:
        f = float(_first(v))
    except (TypeError, ValueError):
        return None
    return f


def _fmt(x: float) -> str:
    return str(int(x)) if float(x).is_integer() else f"{x:g}"


def _tokens(s: str) -> set[str]:
    return {t for t in re.split(r"[^a-z0-9+]+", s.lower()) if t}


# ---------------------------------------------------------------------------------------------- the parent profile
@dataclass
class Parent:
    name: str
    vendor: str                      # the Orca vendor folder it was found in
    how: str                         # "brand_and_material" | "generic" | "material_only"
    preset: ResolvedPreset

    def sentence(self, brand: str | None, material: str) -> str:
        if self.how == "brand_and_material":
            return f"Based on {self.name}, the slicer's own profile for {brand} {material} on this printer."
        if self.how == "generic":
            why = f"The slicer has no {brand} {material} profile for this printer, so this is" if brand else "This is"
            return f"{why} based on {self.name}, the slicer's generic {material} profile."
        return (f"The slicer has no {brand + ' ' if brand else ''}{material} profile of its own and no generic one for "
                f"this printer, so this is based on {self.name}, another {material} profile for it.")


def _is_brand(want: str, have: str) -> bool:
    """"Bambu Lab" and "Bambu" are one brand; "Generic" is not a brand at all."""
    w, h = _norm(want), _norm(have)
    if not w or not h or "generic" in (w, h):
        return False
    return w == h or w in h or h in w


def choose_parent(store: ProfileStore, listed: Iterable[dict[str, Any]], material: str, brand: str | None,
                  spool_name: str | None) -> Parent:
    """The closest system filament profile Orca lists for this printer, as the parent of the new preset.

    Only profiles of the SAME material count (`filament_type`, compared ignoring case and punctuation, so Spoolman's
    "pla" is Orca's "PLA"). Among those: one of the spool's own brand first, then a generic one, then any. Ties go to the
    profile whose name shares most words with Spoolman's filament name ("Silk" picks the silk profile), then to one that
    is not tied to a nozzle size, then to the shortest name (the plain profile, not a variant)."""
    want = _norm(material)
    if not want:
        raise SpoolPresetError(422, "Spoolman does not say what material this spool is.",
                               "Fill in the filament's material in Spoolman, then try again.")
    words = _tokens(spool_name or "") - _tokens(material) - _tokens(brand or "")
    tiers: dict[str, list[tuple[tuple, str, ResolvedPreset, str]]] = {"brand_and_material": [], "generic": [],
                                                                       "material_only": []}
    for e in listed:
        if e.get("compatible", "yes") != "yes":
            continue
        try:
            p = store.resolve(e["vendor"], "filament", e["name"])
        except ProfileError:
            continue
        if _norm(_first(p.settings.get("filament_type"))) != want:
            continue
        fvendor = str(_first(p.settings.get("filament_vendor")) or "")
        shown = e["name"].split("@")[0]
        key = (-len(words & _tokens(shown)), "nozzle" in e["name"].lower(), len(e["name"]), e["name"])
        if brand and (_is_brand(brand, fvendor) or _is_brand(brand, shown.split(" ")[0])):
            tiers["brand_and_material"].append((key, e["name"], p, e["vendor"]))
        elif _norm(fvendor) == "generic" or e["name"].lower().startswith("generic"):
            tiers["generic"].append((key, e["name"], p, e["vendor"]))
        else:
            tiers["material_only"].append((key, e["name"], p, e["vendor"]))
    for how, found in tiers.items():
        if found:
            _key, name, preset, vendor = min(found, key=lambda t: t[0])
            return Parent(name=name, vendor=vendor, how=how, preset=preset)
    raise SpoolPresetError(422, f"The slicer has no {material} filament profile for this printer, so there is nothing "
                                f"to base a preset on.",
                           "Check the material in Spoolman is spelled as the slicer knows it (for example PLA or PETG).")


# ---------------------------------------------------------------------------------------------- the preset
def preset_name(spool: dict[str, Any]) -> str:
    """"<Brand> <Material> <colour name> (spool #id)", cut to fit My presets' name limit without losing the spool id.

    The colour name is the customer's own words where Spoolman has them: the filament's name less the brand and material
    ("PolyLite PLA Blue" -> "PolyLite Blue"). Only a filament with no name of its own is named from its hex ("blue")."""
    drop = _tokens(str(spool.get("brand") or "")) | _tokens(str(spool.get("material") or ""))
    own = " ".join(w for w in str(spool.get("name") or "").split() if w.lower() not in drop)
    hexv = colour_names.normalise_hex(spool.get("colour_hex"))
    colour = own or (colour_names.colour_name(hexv) if hexv else None)
    head = " ".join(str(x).strip() for x in (spool.get("brand"), spool.get("material"), colour) if x and str(x).strip())
    tail = f" (spool #{spool['id']})"
    room = MAX_NAME - len(tail)
    head = re.sub(r"\s+", " ", head)[:room].rstrip() or "Spoolman"
    return head + tail


@dataclass
class Built:
    name: str
    overrides: dict[str, Any]
    set: list[dict[str, Any]]
    inherited: list[dict[str, Any]]
    notes: list[str]


def _in(x: float | None, rng: tuple[float, float]) -> bool:
    return x is not None and rng[0] <= x <= rng[1]


def build(spool: dict[str, Any], parent: Parent) -> Built:
    """The overrides that make `parent` into this spool, with what was set and why, what was inherited, and notes.
    Values are written in Orca's own shape (a one-item list of text), as the profile files hold them."""
    base = parent.preset.settings
    ov: dict[str, Any] = {}
    did: list[dict[str, Any]] = []
    notes: list[str] = [parent.sentence(spool.get("brand"), str(spool.get("material") or ""))]

    def put(key: str, value: float | str, why: str) -> None:
        text = value if isinstance(value, str) else _fmt(value)
        ov[key] = [text]
        did.append({"key": key, "label": _LABELS.get(key, key), "value": text, "from": why})

    hexv = colour_names.normalise_hex(spool.get("colour_hex"))
    if hexv:
        put("filament_colour", hexv, "Spoolman")
    d = spool.get("diameter_mm")
    if _in(d, DIAMETER_RANGE):
        put("filament_diameter", d, "Spoolman")
    elif d is not None:
        notes.append(f"Spoolman says the diameter is {_fmt(d)} mm, which is not a filament diameter, so the profile's "
                     "own figure is used.")
    rho = spool.get("density_g_cm3")
    if _in(rho, DENSITY_RANGE):
        put("filament_density", rho, "Spoolman")
    elif rho is not None:
        notes.append(f"Spoolman says the density is {_fmt(rho)} g/cm³, which is not a filament density, so the "
                     "profile's own figure is used.")
    price, net = spool.get("price"), spool.get("nominal_weight_g")
    if price and net:
        put("filament_cost", round(price / (net / 1000.0), 2), "Spoolman: the spool's price for its weight")
        notes.append(f"Cost per kg is worked out from Spoolman's price ({_fmt(price)}) for a {_fmt(net)} g spool, in "
                     "whatever currency you use in Spoolman.")
    elif price:
        notes.append("Spoolman has a price for this spool but not its weight, so the cost per kg is the profile's own.")

    t = spool.get("extruder_temp_c")
    if _in(t, EXTRUDER_RANGE):
        put("nozzle_temperature", t, "Spoolman")
        put("nozzle_temperature_initial_layer", t, "Spoolman")
        lo, hi = _num(base.get("nozzle_temperature_range_low")), _num(base.get("nozzle_temperature_range_high"))
        if lo is not None and t < lo:
            put("nozzle_temperature_range_low", t, "widened to include Spoolman's temperature")
        if hi is not None and t > hi:
            put("nozzle_temperature_range_high", t, "widened to include Spoolman's temperature")
    elif t is not None:
        notes.append(f"Spoolman says to print at {_fmt(t)}°C, which is outside {_fmt(EXTRUDER_RANGE[0])}-"
                     f"{_fmt(EXTRUDER_RANGE[1])}°C, so the profile's nozzle temperature is used.")

    bed = spool.get("bed_temp_c")
    if bed is not None and not _in(bed, BED_RANGE):
        notes.append(f"Spoolman says the bed should be {_fmt(bed)}°C, which is not a bed temperature, so the profile's "
                     "is used.")
        bed = None
    if bed is not None and bed < FLOOR_C:
        notes.append(f"Spoolman says the bed should be {_fmt(bed)}°C. PrinterPilot never prints with the bed under "
                     f"{_fmt(FLOOR_C)}°C, so this preset uses {_fmt(FLOOR_C)}°C.")
    raised: list[str] = []
    for key, label in PLATE_KEYS:
        cur = _num(base.get(key))
        if cur is None or cur <= 0:
            continue                       # 0 is Orca's "not for this plate"; a key the parent lacks stays absent
        if bed is not None:
            put(key, max(bed, FLOOR_C), "Spoolman" if bed >= FLOOR_C else f"Spoolman, raised to {_fmt(FLOOR_C)}°C")
        elif cur < FLOOR_C:
            put(key, FLOOR_C, f"raised from the profile's {_fmt(cur)}°C")
            raised.append(f"{label} {_fmt(cur)}°C")
    if raised:
        notes.append(f"{parent.name} heats some plates to under {_fmt(FLOOR_C)}°C ({', '.join(raised)}). PrinterPilot "
                     f"never prints with the bed under {_fmt(FLOOR_C)}°C, so this preset raises them to "
                     f"{_fmt(FLOOR_C)}°C.")
    if bed is None and spool.get("bed_temp_c") is None:
        notes.append("Spoolman has no bed temperature for this filament, so the bed follows the profile.")
    if spool.get("extruder_temp_c") is None:
        notes.append("Spoolman has no nozzle temperature for this filament, so the nozzle follows the profile.")
    if spool.get("brand"):
        notes.append(f"The brand ({spool['brand']}) is in the preset's name: the slicer does not let a preset change "
                     "its brand setting.")

    inherited = [{"key": k, "label": _LABELS.get(k, k), "value": _first(base[k])}
                 for k in _REPORTED if k not in ov and k in base]
    return Built(name=preset_name(spool), overrides=ov, set=did, inherited=inherited, notes=notes)


def eligibility(spool: dict[str, Any], made: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """`make_preset` for one row of the Spoolman spool list: whether a preset can be made, and the one already made."""
    p = made.get(str(spool.get("id")))
    out: dict[str, Any] = {"eligible": True, "preset_id": p["id"] if p else None,
                           "preset_name": p["name"] if p else None}
    if spool.get("archived"):
        out.update(eligible=False, why_not="Spoolman has this spool archived.")
    elif not spool.get("material"):
        out.update(eligible=False, why_not="Spoolman does not say what material this spool is.")
    return out
