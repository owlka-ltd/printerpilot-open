"""Find a filament profile and import it as a My preset (docs/HUB-API-CONTRACT.md, "Filament profile finder").

The idea is the one in tommasobbianchi's MIT OrcaSlicer plugin `printprofiles` (find a filament's profile, import it).
Nothing of that plugin is used or run: this is a native rebuild on the hub's own pieces.

THE SOURCE IS THE CUSTOMER'S OWN ORCA. Every vendor's filament profiles that OrcaSlicer ships are read from its bundled
profile folder through `ProfileStore` (read-only, offline, nothing fetched): not just the printer's own vendor, so
"Bambu PLA Basic" or "PolyTerra PLA" can be found for a Snapmaker U1.

SEARCH is simple fuzzy matching over brand (`filament_vendor`), material (`filament_type`), the profile's display name
(its name less the "@printer" suffix) and the Orca vendor's name; case and word order do not matter, "+" reads as "plus",
and a one-letter typo in a longer word still matches. Each Orca vendor's variants of one filament ("Bambu PLA Basic
@BBL X1C", "@BBL A1", "0.2 nozzle", ...) are ONE hit, and the same filament shipped by several vendors is one hit too,
the other sources listed under it.

IMPORT keeps the FILAMENT'S values and takes the PRINTER'S from the printer: the preset's parent is a filament profile
Orca already accepts for that printer (the found profile itself when it is compatible as it is, else the slicer's own
profile of the same material for it, chosen exactly as a Spoolman spool's is, `spool_preset.choose_parent`), and the
overrides are the found profile's temperatures, flow ratio, max volumetric speed, cooling, density, diameter, cost,
colour and shrinkage. Kept from the printer's profile, and the reply says why: start/end G-code, retraction, and pressure
advance from a profile made for another printer (it is tuned to that printer's extruder). A max volumetric speed higher
than the printer's own profile for that material is capped at the printer's.

THE BED IS NEVER UNDER 50 C. Every plate temperature from 1 to 49 is set to 50 and the reply says so. A plate temperature of 0 is
Orca's "not for this plate": the parent's own figure is kept for that plate (itself raised to 50 if it is under), so the import
never leaves a plate the printer uses unheated.

THREAT MODEL: ordinary mistakes (a typo, a profile for another printer, a 35 C Cool Plate default). Orca's own profile
folder is trusted as data; a damaged file is skipped, never guessed at.
"""
from __future__ import annotations

import difflib
import re
import threading
import weakref
from dataclasses import dataclass, field
from typing import Any, Callable

from ..bed_floor import FLOOR_C
from . import spool_preset
from .my_presets import MAX_NAME
from .profiles import ProfileError, ProfileStore, ResolvedPreset
from .spool_preset import PLATE_KEYS, _first, _fmt, _num

SOURCE_KIND = "orca_profile"
MAX_LIMIT = 50
DEFAULT_LIMIT = 20
_SHARED = "OrcaFilamentLibrary"

# What an import copies from the found profile, by what the customer would call it. Each is a filament setting.
COPY_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("temperatures", ("nozzle_temperature", "nozzle_temperature_initial_layer", "nozzle_temperature_range_low",
                      "nozzle_temperature_range_high", "temperature_vitrification", "chamber_temperatures")),
    ("flow", ("filament_flow_ratio",)),
    ("speed", ("filament_max_volumetric_speed",)),
    ("cooling", ("fan_min_speed", "fan_max_speed", "fan_cooling_layer_time", "slow_down_layer_time",
                 "slow_down_min_speed", "close_fan_the_first_x_layers", "full_fan_speed_layer", "overhang_fan_speed",
                 "overhang_fan_threshold", "enable_overhang_bridge_fan", "reduce_fan_stop_start_freq",
                 "dont_slow_down_outer_wall", "internal_bridge_fan_speed", "support_material_interface_fan_speed",
                 "ironing_fan_speed")),
    ("material", ("filament_density", "filament_diameter", "filament_cost", "filament_colour", "filament_shrink", "filament_shrinkage_compensation_z", "filament_soluble", "filament_is_support")),
)
PA_KEYS = ("enable_pressure_advance", "pressure_advance")
_LABELS = {
    "nozzle_temperature": "Nozzle temperature", "nozzle_temperature_initial_layer": "Nozzle temperature, first layer",
    "nozzle_temperature_range_low": "Lowest recommended nozzle temperature",
    "nozzle_temperature_range_high": "Highest recommended nozzle temperature",
    "temperature_vitrification": "Softening temperature", "chamber_temperatures": "Chamber temperature",
    "filament_flow_ratio": "Flow ratio", "filament_max_volumetric_speed": "Max volumetric speed (mm³/s)",
    "fan_min_speed": "Part fan, minimum", "fan_max_speed": "Part fan, maximum",
    "fan_cooling_layer_time": "Fan full speed under layer time", "slow_down_layer_time": "Slow down under layer time",
    "slow_down_min_speed": "Slowest print speed when slowing down", "close_fan_the_first_x_layers": "No fan for layers",
    "full_fan_speed_layer": "Full fan from layer", "overhang_fan_speed": "Overhang fan speed",
    "overhang_fan_threshold": "Overhang fan from", "enable_overhang_bridge_fan": "Fan on overhangs and bridges",
    "reduce_fan_stop_start_freq": "Keep the fan running", "dont_slow_down_outer_wall": "Never slow the outer wall",
    "internal_bridge_fan_speed": "Internal bridge fan speed",
    "support_material_interface_fan_speed": "Support interface fan speed", "ironing_fan_speed": "Ironing fan speed",
    "filament_density": "Density (g/cm³)", "filament_diameter": "Diameter (mm)", "filament_cost": "Cost per kg",
    "filament_colour": "Colour", "default_filament_colour": "Default colour", "filament_shrink": "Shrinkage (XY)",
    "filament_shrinkage_compensation_z": "Shrinkage (Z)", "filament_soluble": "Soluble",
    "filament_is_support": "Support material", "enable_pressure_advance": "Pressure advance on",
    "pressure_advance": "Pressure advance", **dict(PLATE_KEYS)}
_PLATE_NAMES = {k: lbl for k, lbl in PLATE_KEYS if not k.endswith("_initial_layer")}


class FinderError(Exception):
    def __init__(self, status: int, reason: str, fix: str = ""):
        super().__init__(reason)
        self.status, self.reason, self.fix = status, reason, fix


# ---------------------------------------------------------------------------------------------- the catalogue
def _tokens(s: str) -> list[str]:
    s = (s or "").lower().replace("+", " plus ")
    return [t for t in re.split(r"[^a-z0-9]+", s) if t]


def display_name(profile: str) -> str:
    """"Bambu PLA Basic @BBL X1C 0.2 nozzle" -> "Bambu PLA Basic"; "eSUN PETG @System" -> "eSUN PETG"."""
    return profile.split(" @")[0].strip() or profile


@dataclass
class Variant:
    vendor: str                       # the Orca vendor folder holding it
    name: str                         # the exact profile name (what an import names)
    compatible_printers: list[str]    # empty: Orca offers it for every printer


@dataclass
class Entry:
    display: str
    brand: str
    material: str
    vendor: str                       # the representative's Orca vendor folder
    vendor_name: str
    settings: dict[str, Any]          # the representative variant, fully resolved
    variants: list[Variant] = field(default_factory=list)
    hay: list[str] = field(default_factory=list)
    hay_joined: str = ""


def _rank_variant(v: Variant) -> tuple:
    """The plain profile first: not tied to a nozzle size, then the shortest name."""
    return ("nozzle" in v.name.lower(), len(v.name), v.name)


class Catalogue:
    """Every instantiable filament profile Orca ships, grouped by filament. Built once per ProfileStore."""

    def __init__(self, store: ProfileStore):
        self.entries: list[Entry] = []
        self.skipped = 0
        groups: dict[tuple[str, str], Entry] = {}
        for vendor in store.vendors():
            try:
                idx = store.vendor_index(vendor)
            except ProfileError:
                self.skipped += 1
                continue
            for name, sub in idx.lists["filament"].items():
                try:
                    raw = store._read(store.root / vendor / sub)
                    if raw.get("instantiation") == "false":
                        continue
                    p = store.resolve(vendor, "filament", name)
                except ProfileError:
                    self.skipped += 1
                    continue
                s = p.settings
                brand = str(_first(s.get("filament_vendor")) or "")
                material = str(_first(s.get("filament_type")) or "")
                cp = s.get("compatible_printers")
                var = Variant(vendor=vendor, name=name, compatible_printers=list(cp) if isinstance(cp, list) else [])
                disp = display_name(name)
                key = (re.sub(r"[^a-z0-9+]", "", disp.lower()), re.sub(r"[^a-z0-9]", "", brand.lower()))
                e = groups.get(key)
                if e is None:
                    e = groups[key] = Entry(display=disp, brand=brand, material=material, vendor=vendor,
                                            vendor_name=idx.name, settings=s)
                e.variants.append(var)
        for e in groups.values():
            # The representative: Orca's shared library first (it is made for every printer), then the plain variant.
            best = min(e.variants, key=lambda v: (v.vendor != _SHARED, bool(v.compatible_printers), *_rank_variant(v)))
            if (best.vendor, best.name) != (e.vendor, e.variants[0].name):
                try:
                    e.settings = store.resolve(best.vendor, "filament", best.name).settings
                    e.vendor = best.vendor
                    e.vendor_name = store.vendor_index(best.vendor).name
                except ProfileError:
                    pass
            words = " ".join((e.brand, e.display, e.material, e.vendor_name))
            e.hay = sorted(set(_tokens(words)))
            e.hay_joined = re.sub(r"[^a-z0-9]", "", words.lower().replace("+", "plus"))
            self.entries.append(e)


_cache: "weakref.WeakKeyDictionary[ProfileStore, Catalogue]" = weakref.WeakKeyDictionary()
_cache_lock = threading.Lock()


def catalogue(store: ProfileStore) -> Catalogue:
    with _cache_lock:
        c = _cache.get(store)
        if c is None:
            c = _cache[store] = Catalogue(store)
        return c


# ---------------------------------------------------------------------------------------------- matching
def _token_score(q: str, e: Entry) -> float:
    if q in e.hay:
        return 1.0
    if len(q) >= 2 and any(h.startswith(q) for h in e.hay):
        return 0.8
    if len(q) >= 3 and q in e.hay_joined:
        return 0.7
    if len(q) >= 4 and any(abs(len(h) - len(q)) <= 2 and difflib.SequenceMatcher(None, q, h).ratio() >= 0.8
                           for h in e.hay):
        return 0.6                          # a typo: "polymker", "polyterr a"
    return 0.0


def score(query: str, e: Entry) -> tuple[float, int]:
    """-> (score, how many query words did not match). Order and case never matter."""
    qs = _tokens(query)
    if not qs:
        return 0.0, 0
    per = [_token_score(q, e) for q in qs]
    missed = sum(1 for x in per if x == 0)
    base = sum(per) / len(qs)
    # Prefer the filament whose own name the query covers best: "esun petg" is eSUN PETG before eSUN PETG+HS.
    own = _tokens(e.display)
    covered = sum(1 for t in own if any(t == q or (len(q) >= 3 and t.startswith(q)) for q in qs)) / max(1, len(own))
    return base + 0.4 * covered, missed


# ---------------------------------------------------------------------------------------------- the printer
@dataclass
class PrinterView:
    name: str
    machines: set[str]                      # this printer's Orca machine presets
    materials: set[str]                     # materials the slicer has a compatible profile of for it (normalised)
    vendor: str | None                      # the printer's Orca vendor
    listed: dict[str, Any]


def printer_view(store: ProfileStore, printer: dict[str, Any]) -> PrinterView:
    listed = store.presets_for(printer)
    mats: set[str] = set()
    for f in listed.get("filament") or []:
        if f.get("compatible") != "yes":
            continue
        try:
            mats.add(_norm(_first(store.resolve(f["vendor"], "filament", f["name"]).settings.get("filament_type"))))
        except ProfileError:
            continue
    models = listed.get("matched_models") or []
    return PrinterView(name=str(printer.get("name") or printer.get("model") or "your printer"),
                       machines={m["name"] for m in listed.get("machine") or []}, materials=mats,
                       vendor=models[0]["vendor"] if models else None, listed=listed)


def _norm(s: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def _fits(v: Variant, machines: set[str]) -> bool:
    return not v.compatible_printers or bool(machines.intersection(v.compatible_printers))


def _bed(settings: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, label in _PLATE_NAMES.items():
        other, first = _num(settings.get(key)), _num(settings.get(f"{key}_initial_layer"))
        if (other or 0) > 0 or (first or 0) > 0:
            out[label] = {"first_layer": first, "other_layers": other}
    return out


def _made_for(variants: list[Variant]) -> list[str]:
    seen: list[str] = []
    for v in variants:
        for m in v.compatible_printers:
            short = re.sub(r"\s*\(?\d\.\d+ ?nozzle\)?$", "", m).strip()
            if short not in seen:
                seen.append(short)
    return seen


def hit(e: Entry, pv: PrinterView | None, s: float) -> dict[str, Any]:
    st = e.settings
    fitting = [v for v in e.variants if pv is not None and _fits(v, pv.machines)]
    rep = min(fitting, key=lambda v: (v.vendor != _SHARED, *_rank_variant(v))) if fitting else \
        min(e.variants, key=lambda v: (v.vendor != e.vendor, *_rank_variant(v)))
    notes: list[str] = []
    compatible: bool | None = None
    importable: bool | None = None
    if pv is not None:
        compatible = bool(fitting)
        importable = compatible or _norm(e.material) in pv.materials
        if compatible:
            notes.append(f"Made to work with your {pv.name}: the slicer accepts it as it is.")
        elif importable:
            made = _made_for(e.variants)
            whom = f"{e.vendor_name} printers" if e.vendor_name and e.vendor != _SHARED else "other printers"
            eg = f" ({', '.join(made[:2])})" if made else ""
            notes.append(f"Made for {whom}{eg}. PrinterPilot will adapt it to your {pv.name}: it keeps this filament's "
                         f"temperatures, flow and cooling, and takes the nozzle, plate and start code from the slicer's "
                         f"own {e.material} profile for your printer.")
        else:
            notes.append(f"The slicer has no {e.material or 'profile of this'} material profile for your {pv.name}, "
                         "so this one cannot be made into a preset for it.")
    low = sorted({f"{lbl} {_fmt(t)}°C" for k, lbl in _PLATE_NAMES.items()
                  for t in (_num(st.get(k)), _num(st.get(f"{k}_initial_layer"))) if t is not None and 0 < t < FLOOR_C})
    if low:
        notes.append(f"It heats some plates to under {_fmt(FLOOR_C)}°C ({', '.join(low)}). PrinterPilot never prints "
                     f"with the bed under {_fmt(FLOOR_C)}°C, so an imported preset uses {_fmt(FLOOR_C)}°C there.")
    others = sorted({v.vendor for v in e.variants if v.vendor != rep.vendor})
    return {
        "name": e.display, "brand": e.brand or None, "material": e.material or None,
        "vendor": rep.vendor, "vendor_name": e.vendor_name, "profile": rep.name,
        "nozzle_c": {"first_layer": _num(st.get("nozzle_temperature_initial_layer")),
                     "other_layers": _num(st.get("nozzle_temperature")),
                     "range": [_num(st.get("nozzle_temperature_range_low")),
                               _num(st.get("nozzle_temperature_range_high"))]},
        "bed_c": _bed(st), "density_g_cm3": _num(st.get("filament_density")),
        "diameter_mm": _num(st.get("filament_diameter")),
        "compatible": compatible, "importable": importable, "made_for": _made_for(e.variants)[:6],
        "variants": len(e.variants), "also_in": others, "notes": notes, "score": round(s, 3)}


def search(store: ProfileStore, query: str, printer: dict[str, Any] | None = None,
           limit: int = DEFAULT_LIMIT) -> dict[str, Any]:
    if not isinstance(query, str) or not _tokens(query):
        raise FinderError(422, "Say what filament to look for.", "Send q, for example q=polymaker pla pro.")
    limit = max(1, min(int(limit), MAX_LIMIT))
    cat = catalogue(store)
    pv = printer_view(store, printer) if printer is not None else None
    n = len(_tokens(query))
    scored = [(score(query, e), e) for e in cat.entries]
    # Every word must match; with nothing found, one unmatched word is forgiven in a query of three or more.
    found = [(s, e) for (s, missed), e in scored if missed == 0]
    if not found and n >= 3:
        found = [(s * 0.8, e) for (s, missed), e in scored if missed == 1]
    hits = [hit(e, pv, s) for s, e in found]
    hits.sort(key=lambda h: (-h["score"], h["compatible"] is False, h["importable"] is False, len(h["name"]),
                             h["name"]))
    out: dict[str, Any] = {"query": query, "results": hits[:limit], "total": len(hits),
                           "searched": {"filaments": len(cat.entries), "vendors": len(store.vendors()),
                                        "source": "OrcaSlicer's bundled profiles on this computer"}}
    if pv is not None:
        out["printer"] = printer.get("id") if printer else None
        if not pv.machines:
            out["note"] = (f"The slicer has no profile for your {pv.name}, so it cannot say what fits it or make a "
                           "preset for it.")
    return out


# ---------------------------------------------------------------------------------------------- import
@dataclass
class Imported:
    name: str
    parent: spool_preset.Parent
    source: ResolvedPreset
    source_vendor: str
    overrides: dict[str, Any]
    copied: list[dict[str, Any]]
    adapted: list[dict[str, Any]]
    kept: list[dict[str, Any]]
    notes: list[str]


def _one(v: Any) -> Any:
    """Orca's shape for an override: a one-item list of the profile's first value (or the scalar as it is)."""
    return [str(v[0])] if isinstance(v, list) else v


def _same(a: Any, b: Any) -> bool:
    fa, fb = _first(a), _first(b)
    na, nb = _num(fa), _num(fb)
    if na is not None and nb is not None:
        return na == nb
    return str(fa) == str(fb)


def _usable(v: Any) -> bool:
    f = _first(v)
    return f is not None and str(f).strip().strip('"') not in ("", "nil")


def build_import(store: ProfileStore, pv: PrinterView, vendor: str, profile: str,
                 known: Callable[[str], bool]) -> Imported:
    try:
        src = store.resolve(vendor, "filament", profile)
    except ProfileError as e:
        raise FinderError(404, f"The slicer has no filament profile called {profile}.",
                          "Search again and import one of the results.") from e
    if not pv.machines:
        raise FinderError(422, f"The slicer has no profiles for your {pv.name}, so a filament preset cannot be made "
                               "for it.", "Update PrinterPilot, or pick the printer's profile by hand in the slicer.")
    s = src.settings
    material = str(_first(s.get("filament_type")) or "")
    brand = str(_first(s.get("filament_vendor")) or "") or None
    disp = display_name(profile)
    cp = s.get("compatible_printers")
    fits = not (isinstance(cp, list) and cp) or bool(pv.machines.intersection(cp))
    if fits:
        parent = spool_preset.Parent(name=profile, vendor=src.vendor, how="as_is", preset=src)
    else:
        try:
            parent = spool_preset.choose_parent(store, pv.listed.get("filament") or [], material, brand, disp)
        except spool_preset.SpoolPresetError as e:
            raise FinderError(422, f"The slicer has no {material} profile for your {pv.name}, so {disp} cannot be "
                                   "adapted to it.", "Pick a filament of a material your printer's profiles cover.") from e
    base = parent.preset.settings
    ov: dict[str, Any] = {}
    copied: list[dict[str, Any]] = []
    adapted: list[dict[str, Any]] = []
    kept: list[dict[str, Any]] = []
    notes: list[str] = []
    if fits:
        notes.append(f"{profile} is made for your {pv.name}, so the slicer uses it as it is.")
    else:
        notes.append(f"{profile} is made for other printers. This preset is based on {parent.name}, the slicer's "
                     f"{material} profile for your {pv.name}, with {disp}'s own temperatures, flow, cooling and "
                     "material figures on top.")

    def lbl(k: str) -> str:
        return _LABELS.get(k, k)

    def put(k: str, v: Any, into: list[dict[str, Any]], why: str | None = None) -> None:
        ov[k] = v
        for rows in (copied, adapted):              # a later, adapted value replaces the copied row for the same key
            rows[:] = [r for r in rows if r["key"] != k]
        row = {"key": k, "label": lbl(k), "value": _first(v)}
        if why:
            row["why"] = why
        into.append(row)

    if not fits:
        for _group, keys in COPY_GROUPS:
            for k in keys:
                if k not in s or not _usable(s[k]) or _same(s[k], base.get(k)) and k in base:
                    continue
                if k == "filament_max_volumetric_speed":
                    mine, theirs = _num(s[k]), _num(base.get(k))
                    if mine is not None and theirs is not None and theirs > 0 and mine > theirs:
                        kept.append({"key": k, "label": lbl(k), "value": _first(base[k]),
                                     "why": f"{disp} allows {_fmt(mine)} mm³/s on the printer it was made for; your "
                                            f"{pv.name}'s own {material} profile allows {_fmt(theirs)}, so that is kept."})
                        continue
                put(k, _one(s[k]), copied)
        pa = [k for k in PA_KEYS if k in s and not _same(s[k], base.get(k))]
        if pa:
            kept.append({"key": "pressure_advance", "label": lbl("pressure_advance"),
                         "value": _first(base.get("pressure_advance")),
                         "why": "pressure advance is tuned to the extruder of the printer a profile is made for, so "
                                f"your {pv.name}'s figure is kept."})
        kept.append({"key": None, "label": "Start and end code, retraction",
                     "value": None, "why": f"these belong to the printer, so they come from {parent.name}."})
    # Every build plate, first layer and the rest: the filament's figure, never under the floor.
    raised: list[str] = []
    for k, label in PLATE_KEYS:
        theirs = _num(s.get(k))
        ours = _num(base.get(k))
        if theirs is not None and theirs > 0:
            want, why = theirs, None
        elif ours is not None and ours > 0:
            want = ours
            why = (f"{disp} is not made for this plate, so {parent.name}'s figure is kept" if theirs == 0 and not fits
                   else None)
        else:
            continue                      # neither heats this plate: it stays "not for this plate"
        if want < FLOOR_C:
            raised.append(f"{label} {_fmt(want)}°C")
            put(k, [_fmt(FLOOR_C)], adapted, f"raised from {_fmt(want)}°C: PrinterPilot never prints with the bed "
                                             f"under {_fmt(FLOOR_C)}°C")
        elif ours is None or want != ours:
            put(k, [_fmt(want)], copied if why is None else adapted, why)
    if raised:
        notes.append(f"{disp} heats some plates to under {_fmt(FLOOR_C)}°C ({', '.join(raised)}). PrinterPilot never "
                     f"prints with the bed under {_fmt(FLOOR_C)}°C, so this preset uses {_fmt(FLOOR_C)}°C there.")
    # The nozzle temperature must sit in the recommended range Orca checks against.
    t = _num(ov.get("nozzle_temperature", base.get("nozzle_temperature")))
    for k, worse in (("nozzle_temperature_range_low", lambda r: t < r), ("nozzle_temperature_range_high", lambda r: t > r)):
        r = _num(ov.get(k, base.get(k)))
        if t is not None and r is not None and worse(r):
            put(k, [_fmt(t)], adapted, "widened to include the nozzle temperature")
    dropped = [k for k in ov if not known(k)]
    for k in dropped:
        ov.pop(k)
    copied[:] = [r for r in copied if r["key"] not in dropped]
    adapted[:] = [r for r in adapted if r["key"] not in dropped]
    if dropped:
        notes.append("This hub's list of slicer settings does not have " + ", ".join(dropped) +
                     ", so those were left as the printer's profile has them.")
    if brand and brand.lower() != "generic" and not fits:
        notes.append(f"The brand ({brand}) is in the preset's name: the slicer does not let a preset change its brand "
                     "setting.")
    # "Bambu Lab" + "Bambu PLA Basic" is "Bambu PLA Basic"; "Polymaker" + "PolyTerra PLA" is "Polymaker PolyTerra PLA".
    named = not brand or brand.lower() == "generic" or bool(set(_tokens(brand)) & set(_tokens(disp)))
    name = disp if named else f"{brand} {disp}"
    name = re.sub(r"\s+", " ", name)[:MAX_NAME].rstrip()
    return Imported(name=name, parent=parent, source=src, source_vendor=src.vendor, overrides=ov, copied=copied,
                    adapted=adapted, kept=kept, notes=notes)
