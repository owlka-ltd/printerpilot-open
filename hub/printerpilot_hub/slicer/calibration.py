"""OrcaSlicer's Calibration menu, reachable from the phone (PLAN B4).

WHAT THIS IS. Orca's GUI builds each calibration print by loading one of its OWN bundled models
(``OrcaSlicer.app/Contents/Resources/calib/``), cutting it to the range asked for, changing a list of settings, and then changing
ONE value as the print climbs (a temperature, a pressure-advance figure, a wall speed). The value-per-height part lives inside the
GUI's G-code writer (``CalibMode``), which the command line cannot be asked to use. So the hub produces the same print through
mechanisms the command line DOES honour, each measured on the real 2.4.2:

* the model is Orca's own file, read from the installed app at run time and never copied into this repository (Orca is
  AGPL; we run it as a separate program and read its data files, we do not take its source). Orca itself opens the
  ``.drc`` (its CLI reads Draco; measured) and saves it as a project, so the mesh comes to us in Orca's own format;
* the cut is done here, on that mesh, at exactly the heights the GUI cuts at, and capped flat (see ``cut_mesh``). It has to
  be: Orca's CLI cannot cut, and an object sunk below the bed (the GUI's other way of hiding the bottom) makes the 2.4.2
  CLI crash (exit 139, measured twice);
* a G-code command at a height is ``Metadata/custom_gcode_per_layer.xml`` in the project, Orca's own per-layer custom
  G-code (type 4, "Custom"), which the CLI honours: a ``M104 S199`` at ``top_z=5.2`` came out at the head of the 5.25 mm
  layer (measured on a U1 slice);
* a setting that changes with height is a height range (``object_settings.py``, the C2 work), Orca's own
  ``layer_config_ranges.xml``;
* the rest is per-object settings and the ordinary preset overrides every slice already uses.

Every test's effect is checked on the FINISHED G-code before the job reports done (``verify``): a calibration print
without its steps in it costs plastic and an evening and tells the customer something false, so it fails instead.

WHAT IS DELIBERATELY NOT HERE, and why (also served by ``GET /v1/slicer/calibrations`` so the phone can say it):
pressure-advance LINE and PATTERN (Orca draws them in its own G-code generator, there is no model to slice); the
RETRACTION tower (Orca changes the retraction length inside its G-code writer at each layer; retraction length is not a
setting a height range can carry, and the only other route, firmware retraction, needs a printer section we cannot see
without contacting the printer); INPUT SHAPING and CORNERING (they re-program the printer's motion settings, which stay
changed after the print: printer-control work, outside this lane by PLAN section 3).

THE USER'S RULE: no brim unless the test needs one. Orca's GUI adds a brim to most towers; here it is OFF by default and offered as a
choice, with the reason a customer might want it.

THREAT MODEL: accidents (an impossible range, a test the printer cannot run, Orca changing its files under us), not a
hostile caller.
"""
from __future__ import annotations

import math
import os
import re
import struct
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence
from xml.sax.saxutils import quoteattr


CUSTOM_GCODE = "Metadata/custom_gcode_per_layer.xml"
EPS = 1e-4                      # the GUI cuts this far either side of a block face, so the cut never lands ON a flat face


class CalibrationError(Exception):
    def __init__(self, status: int, reason: str, fix: str = "", **extra: Any):
        super().__init__(reason)
        self.status, self.reason, self.fix, self.extra = status, reason, fix, extra


def calib_root(orca_binary: str | None = None) -> Path:
    """Where the installed Orca keeps its calibration models: ``<app>/Contents/Resources/calib``, next to the binary the
    hub runs (``PRINTERPILOT_ORCA_CALIB`` overrides it)."""
    env = os.environ.get("PRINTERPILOT_ORCA_CALIB")
    if env:
        return Path(env)
    from . import orca_install
    from .runner import orca_binary as _bin
    if orca_install.on_windows():          # slice W3: <folder of orca-slicer.exe>\resources\calib
        return orca_install.calib_root(orca_binary or _bin())
    return Path(orca_binary or _bin()).resolve().parents[1] / "Resources" / "calib"


# ------------------------------------------------------------------------------------------ the printer this is for
def _first(v: Any) -> Any:
    return v[0] if isinstance(v, list) and v else v


def _f(v: Any, default: float | None = None) -> float | None:
    try:
        s = str(_first(v)).strip().rstrip("%")
        return float(s)
    except (TypeError, ValueError):
        return default


@dataclass
class Target:
    """The settings a calibration is planned against: machine + filament + process merged, as the slice will see them."""
    settings: dict[str, Any]
    vendor: str = ""
    notes: list[str] = field(default_factory=list)     # what was assumed choosing the presets, for the customer

    def num(self, key: str, default: float) -> float:
        v = _f(self.settings.get(key))
        return default if v is None else v

    @property
    def nozzle(self) -> float:
        n = self.num("nozzle_diameter", 0.4)
        return n if n > 0 else 0.4

    @property
    def flavor(self) -> str:
        return str(_first(self.settings.get("gcode_flavor")) or "marlin").lower()

    @property
    def is_bambu(self) -> bool:
        v = (self.vendor or "").lower()
        model = str(self.settings.get("printer_model") or "").lower()
        return v in ("bbl", "bambu lab", "bambulab") or model.startswith("bambu lab")

    @property
    def max_height(self) -> float:
        return self.num("printable_height", 250.0)

    def bed_centre(self) -> tuple[float, float]:
        pts = self.settings.get("printable_area") or []
        xy = []
        for p in pts if isinstance(pts, list) else []:
            try:
                a, b = str(p).split("x")
                xy.append((float(a), float(b)))
            except ValueError:
                continue
        if not xy:
            return 100.0, 100.0
        xs, ys = [p[0] for p in xy], [p[1] for p in xy]
        return (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2

    def bed_size(self) -> tuple[float, float]:
        pts = [str(p).split("x") for p in (self.settings.get("printable_area") or [])]
        try:
            xs, ys = [float(a) for a, _ in pts], [float(b) for _, b in pts]
            return max(xs) - min(xs), max(ys) - min(ys)
        except ValueError:
            return 200.0, 200.0


def flow_mm3_per_mm(width: float, height: float) -> float:
    """Cross-section of one extruded line, as Orca's ``Flow`` models it (a rectangle with rounded ends)."""
    return height * (width - height * (1 - math.pi / 4))


# ------------------------------------------------------------------------------------------ parameters
@dataclass
class Param:
    key: str
    label: str
    unit: str
    default: Any
    kind: str = "number"                       # number | integer | choice | bool
    min: float | None = None
    max: float | None = None
    step: float | None = None                  # the increment the phone's control should use
    multiple_of: float | None = None           # the value must be a multiple of this (the temperature tower's 5 °C)
    choices: list[dict[str, str]] | None = None
    help: str = ""

    def to_dict(self) -> dict[str, Any]:
        d = {"key": self.key, "label": self.label, "unit": self.unit, "kind": self.kind, "default": self.default}
        for k in ("min", "max", "step", "multiple_of", "choices"):
            if getattr(self, k) is not None:
                d[k] = getattr(self, k)
        if self.help:
            d["help"] = self.help
        return d

    def check(self, raw: Any) -> Any:
        if raw is None:
            return self.default
        if self.kind == "bool":
            if isinstance(raw, bool):
                return raw
            raise CalibrationError(422, f"{self.label} must be true or false.")
        if self.kind == "choice":
            ok = [c["value"] for c in self.choices or []]
            if raw not in ok:
                raise CalibrationError(422, f"{self.label} must be one of: {', '.join(ok)}.")
            return raw
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise CalibrationError(422, f"{self.label} must be a number.")
        v = float(raw)
        if not math.isfinite(v):
            raise CalibrationError(422, f"{self.label} must be a number.")
        if self.kind == "integer" and v != int(v):
            raise CalibrationError(422, f"{self.label} must be a whole number.")
        if self.min is not None and v < self.min - 1e-9 or self.max is not None and v > self.max + 1e-9:
            raise CalibrationError(422, f"{self.label} must be between {self.min:g} and {self.max:g} {self.unit}.".rstrip())
        if self.multiple_of and abs(v / self.multiple_of - round(v / self.multiple_of)) > 1e-6:
            raise CalibrationError(422, f"{self.label} must be a multiple of {self.multiple_of:g} {self.unit}, "
                                   "because that is how the model is labelled.")
        return int(v) if self.kind == "integer" else v


# ------------------------------------------------------------------------------------------ what a test produces
@dataclass
class Band:
    """One step of the test: the layers from ``from_mm`` to ``to_mm`` are printed at ``value``."""
    from_mm: float
    to_mm: float
    value: float
    gcode: str = ""                             # the command that starts this band, if it is a G-code command
    first_layer_z: float = 0.0                  # the top of the band's first layer (where Orca writes the command)
    setting_value: float | None = None          # what the height range sets, when that differs from ``value``

    @property
    def set_to(self) -> float:
        return self.value if self.setting_value is None else self.setting_value

    def to_dict(self, unit: str, setting: str = "") -> dict[str, Any]:
        d = {"from_mm": round(self.from_mm, 4), "to_mm": round(self.to_mm, 4), "value": round(self.value, 4),
             "unit": unit}
        if self.gcode:
            d["gcode"] = self.gcode
        if setting:
            d["setting"] = {"key": setting, "value": round(self.set_to, 4)}
        return d


@dataclass
class Plan:
    """Everything needed to produce one calibration print. Values are in Orca's own string form."""
    test: str
    model: str                                  # path under calib_root()
    kind: str                                   # "tower" (one mesh we cut) or "objects" (Orca's multi-object 3MF)
    overrides: dict[str, Any] = field(default_factory=dict)          # preset overrides, as on /v1/slicer/slice
    object_overrides: dict[str, str] = field(default_factory=dict)   # the tower object's own settings
    per_object: dict[str, dict[str, str]] = field(default_factory=dict)  # objects kind: object name -> settings
    cut: tuple[float | None, float | None] = (None, None)            # keep model z in [lo, hi] (model's own z, bottom 0)
    scale: tuple[float, float, float] = (1.0, 1.0, 1.0)
    bands: list[Band] = field(default_factory=list)
    band_unit: str = ""
    band_setting: str = ""                      # the height-range setting carrying the band value, if any
    band_gcode: bool = False                    # bands are G-code commands (custom_gcode_per_layer.xml)
    layer_height: float = 0.2
    first_layer: float = 0.2
    height_mm: float = 0.0
    notes: list[str] = field(default_factory=list)
    flow: tuple[bool, float] | None = None      # flow tests: (linear?, the filament's current flow ratio)

    def summary(self) -> dict[str, Any]:
        return {"test": self.test, "model": self.model, "height_mm": round(self.height_mm, 3),
                "layer_height": self.layer_height, "first_layer_height": self.first_layer,
                "bands": [b.to_dict(self.band_unit, self.band_setting) for b in self.bands],
                "per_object": {k: dict(v) for k, v in self.per_object.items()}, "notes": list(self.notes)}


def layer_tops(first: float, lh: float, height: float) -> list[float]:
    """The top of every layer Orca prints for an object ``height`` tall, first layer ``first``, then ``lh``. The last
    layer is the one that reaches the top (Orca's own slicing grid with precise_z_height off)."""
    tops = [round(first, 6)]
    while tops[-1] < height - 1e-6:
        tops.append(round(tops[-1] + lh, 6))
    return tops


def bands_by_layer(first: float, lh: float, height: float, value_at: Callable[[float, float], float]) -> list[Band]:
    """Group consecutive layers with the same ``value_at(bottom, top)`` into bands."""
    out: list[Band] = []
    bottom = 0.0
    for top in layer_tops(first, lh, height):
        v = value_at(bottom, top)
        if out and abs(out[-1].value - v) < 1e-9:
            out[-1].to_mm = top
        else:
            out.append(Band(bottom, top, v, first_layer_z=top))
        bottom = top
    return out


def _g(x: float, places: int = 4) -> str:
    s = f"{x:.{places}f}".rstrip("0").rstrip(".")
    return s or "0"


def pressure_advance_gcode(target: Target, pa: float) -> str | None:
    """The command for one pressure-advance value, in the form Orca's own ``GCodeWriter::set_pressure_advance`` writes
    for this firmware. None for a printer this hub does not send one to (Bambu: see the test's ``available``)."""
    f = target.flavor
    if target.is_bambu:
        return None
    if f == "klipper":
        return f"SET_PRESSURE_ADVANCE ADVANCE={_g(pa)}"
    if f == "reprapfirmware":
        return f"M572 D0 S{_g(pa)}"
    if f == "repetier":
        return f"M233 X{_g(pa)} Y{_g(pa)}"
    return f"M900 K{_g(pa)}"


# ------------------------------------------------------------------------------------------ the catalogue
@dataclass
class Test:
    id: str
    name: str
    group: str
    model: str
    tells: str
    read: str
    params: Callable[[Target], list[Param]]
    plan: Callable[[Target, dict[str, Any]], Plan]
    available: Callable[[Target], str | None] = lambda t: None

    def describe(self, target: Target | None, root: Path) -> dict[str, Any]:
        why = None if target is None else self.available(target)
        if why is None and not (root / self.model).is_file():
            why = (f"This computer's OrcaSlicer has no {Path(self.model).name} calibration model, so this test "
                   "cannot be made. Install or update OrcaSlicer.")
        d = {"id": self.id, "name": self.name, "group": self.group, "what_it_tells_you": self.tells,
             "how_to_read": self.read, "available": why is None,
             "params": [p.to_dict() for p in self.params(target or Target({}))]}
        if why:
            d["why_not"] = why
        return d

    def check_params(self, target: Target, raw: Mapping[str, Any] | None) -> dict[str, Any]:
        raw = dict(raw or {})
        ps = {p.key: p for p in self.params(target)}
        unknown = sorted(set(raw) - set(ps))
        if unknown:
            raise CalibrationError(422, f"{self.name} has no setting called {', '.join(unknown)}.",
                                   f"Use: {', '.join(ps)}.")
        return {k: p.check(raw.get(k)) for k, p in ps.items()}


BRIM = lambda why: Param("brim", "Brim", "", False, kind="bool",  # noqa: E731
                         help=f"Off unless you turn it on. {why}")

# ---- temperature tower -------------------------------------------------------------------------------------------
_TEMP_DEFAULTS = {"ABS": (270, 230), "ASA": (270, 230), "PETG": (250, 230), "PCTG": (280, 240), "TPU": (240, 210),
                  "PA-CF": (320, 280), "PET-CF": (320, 280)}
TEMP_TOP, TEMP_BOTTOM, TEMP_STEP, TEMP_BLOCK = 500, 155, 5, 10.0     # the model's labels: 500 °C at the foot, 5 °C a block


def _temp_params(t: Target) -> list[Param]:
    ftype = str(_first(t.settings.get("filament_type")) or "PLA").upper()
    hi, lo = _TEMP_DEFAULTS.get(ftype, (230, 190))
    return [Param("start", "Hottest (bottom block)", "°C", hi, kind="integer", min=TEMP_BOTTOM + TEMP_STEP, max=TEMP_TOP,
                  step=TEMP_STEP, multiple_of=TEMP_STEP),
            Param("end", "Coolest (top block)", "°C", lo, kind="integer", min=TEMP_BOTTOM, max=TEMP_TOP - TEMP_STEP,
                  step=TEMP_STEP, multiple_of=TEMP_STEP),
            BRIM("Orca puts a 5 mm brim on this tower; turn it on if tall narrow prints come loose on your bed.")]


def _temp_plan(t: Target, p: dict[str, Any]) -> Plan:
    start, end = int(p["start"]), int(p["end"])
    if start < end + TEMP_STEP:
        raise CalibrationError(422, "The bottom block must be at least 5 °C hotter than the top block.",
                               f"For example {end + 20} down to {end}.")
    scale = round(t.nozzle / 0.4, 6)
    blocks = (start - end) // TEMP_STEP + 1
    block_h = TEMP_BLOCK * scale
    height = blocks * block_h
    if height > t.max_height:
        raise CalibrationError(422, f"{blocks} blocks make a tower {height:g} mm tall, taller than this printer can "
                               f"print ({t.max_height:g} mm).", "Choose a smaller temperature range.")
    lh = round(t.nozzle / 2, 4)
    plan = Plan("temperature_tower", "temperature_tower/temperature_tower.drc", "tower",
                cut=((TEMP_TOP - start) / TEMP_STEP * TEMP_BLOCK + EPS, (TEMP_TOP - end) / TEMP_STEP * TEMP_BLOCK + TEMP_BLOCK - EPS),
                scale=(scale, scale, scale), band_unit="°C", band_gcode=True, layer_height=lh, first_layer=lh,
                height_mm=height)
    plan.overrides = {"nozzle_temperature": start, "nozzle_temperature_initial_layer": start, "layer_height": lh,
                      "initial_layer_print_height": lh, "enable_wrapping_detection": 0, "resonance_avoidance": 0}
    plan.object_overrides = {"alternate_extra_wall": "0", "seam_slope_type": "none", "overhang_reverse": "0",
                             "precise_z_height": "0", **_brim(p, "outer_only", 5.0)}
    # One band per block, exactly as the tower is labelled. A layer belongs to the block its top is in.
    plan.bands = bands_by_layer(lh, lh, height, lambda bot, top: start - TEMP_STEP * math.floor((top - 1e-6) / block_h))
    for b in plan.bands:
        b.gcode = f"M104 S{int(b.value)}"
    return plan


# ---- flow ratio --------------------------------------------------------------------------------------------------
_PATTERN = Param("top_surface_pattern", "Top surface pattern", "", "archimedeanchords", kind="choice",
                 choices=[{"value": "archimedeanchords", "label": "Archimedean chords"},
                          {"value": "monotonic", "label": "Monotonic"}],
                 help="Orca's own default is Archimedean chords: its circles make over- and under-extrusion easy to see.")


def _flow_params(t: Target) -> list[Param]:
    return [_PATTERN]


def _flow_modifier(name: str) -> float | None:
    """Orca names each tile ``flowrate_<modifier>`` with ``m`` for minus (``flowrate_m5`` is -5)."""
    m = re.fullmatch(r"flowrate_(m?)(\d+(?:\.\d+)?)", name.strip())
    if not m:
        return None
    return -float(m.group(2)) if m.group(1) else float(m.group(2))


def _flow_plan(model: str, linear: bool, pass_: int) -> Callable[[Target, dict[str, Any]], Plan]:
    def plan(t: Target, p: dict[str, Any]) -> Plan:
        nozzle = t.nozzle
        lh = nozzle / 2.0
        first = max(t.num("initial_layer_print_height", lh), lh)
        cur = t.num("filament_flow_ratio", 1.0) or 1.0
        fmvs = t.num("filament_max_volumetric_speed", 15.0)
        mm3 = flow_mm3_per_mm(nozzle * 1.2, lh)
        if linear:
            max_infill = fmvs / (mm3 * (cur + (0.035 if pass_ == 2 else 0.05)) / cur)
        else:
            max_infill = fmvs / (mm3 * (1.2 if pass_ == 1 else 1.0))
        solid = math.floor(min(t.num("internal_solid_infill_speed", max_infill), max_infill))
        top = math.floor(min(t.num("top_surface_speed", max_infill), max_infill))
        xy = nozzle / 0.6
        xy = xy if xy > 1.2 else 1.0                    # the GUI only ever enlarges
        pl = Plan(f"flow_{'yolo' if linear else 'pass'}{pass_}", model, "objects", layer_height=round(lh, 4),
                  first_layer=round(first, 4), scale=(xy, xy, (first + 9 * lh) / 2), height_mm=first + 9 * lh)
        pl.overrides = {"layer_height": round(lh, 4), "initial_layer_print_height": round(first, 4),
                        "alternate_extra_wall": 0, "reduce_crossing_wall": 1, "enable_wrapping_detection": 0,
                        "max_volumetric_extrusion_rate_slope": 0, "resonance_avoidance": 0, "brim_type": "no_brim"}
        common = {"wall_loops": "1", "only_one_wall_top": "1", "thick_internal_bridges": "0",
                  "enable_extra_bridge_layer": "disabled", "internal_bridge_density": "100%",
                  "sparse_infill_density": "35%", "min_width_top_surface": "100%", "bottom_shell_layers": "2",
                  "top_shell_layers": "5", "top_shell_thickness": "0", "bottom_shell_thickness": "0",
                  "detect_thin_wall": "1", "filter_out_gap_fill": "0", "sparse_infill_pattern": "rectilinear",
                  "top_surface_line_width": _g(nozzle * 1.2), "internal_solid_infill_line_width": _g(nozzle * 1.2),
                  "top_surface_pattern": str(p["top_surface_pattern"]), "top_solid_infill_flow_ratio": "1",
                  "infill_direction": "45", "solid_infill_direction": "135", "align_infill_direction_to_model": "1",
                  "ironing_type": "no ironing", "internal_solid_infill_speed": str(solid),
                  "top_surface_speed": str(top), "seam_slope_type": "none", "gap_fill_target": "nowhere",
                  "calib_flowrate_topinfill_special_order": "1"}
        pl.band_unit = "flow ratio"
        pl.object_overrides = common                # every square; each also gets its own print_flow_ratio
        pl.flow = (linear, cur)
        pl.notes.append(f"Your filament's flow ratio is {cur:g}. Each square is printed at that ratio changed by the "
                        "number on it." if linear else
                        f"Your filament's flow ratio is {cur:g}. Each square is printed at that ratio changed by the "
                        "percentage on it.")
        return pl
    return plan


def flow_ratio_for(name: str, linear: bool, cur: float) -> float | None:
    mod = _flow_modifier(name)
    if mod is None:
        return None
    return (cur + mod) / cur if linear else 1.0 + mod / 100.0


# ---- pressure advance tower -------------------------------------------------------------------------------------
PA_TOWER_HEIGHT = 60.0


def _pa_params(t: Target) -> list[Param]:
    return [Param("start", "Starting value", "", 0.0, min=0.0, max=2.0, step=0.001),
            Param("end", "Ending value", "", 0.1, min=0.0, max=2.0, step=0.001,
                  help="0.1 suits a direct-drive extruder; Orca uses 1.0 for a Bowden tube."),
            Param("step", "Change per millimetre", "", 0.002, min=0.0001, max=0.5, step=0.001),
            BRIM("Orca puts small brim ears on the corners of this tower; turn them on if its corners lift.")]


def _pa_available(t: Target) -> str | None:
    if t.is_bambu:
        return ("Bambu printers measure pressure advance themselves (flow dynamics calibration, on the printer's own "
                "screen), so PrinterPilot does not send a test that overrides it.")
    return None


def _pa_plan(t: Target, p: dict[str, Any]) -> Plan:
    start, end, step = float(p["start"]), float(p["end"]), float(p["step"])
    if end <= start:
        raise CalibrationError(422, "The ending value must be above the starting value.")
    height = math.ceil((end - start) / step - 1e-9) + 1
    if height > PA_TOWER_HEIGHT:
        raise CalibrationError(422, f"That is {height} steps of 1 mm, and Orca's tower is {PA_TOWER_HEIGHT:g} mm tall.",
                               "Use a bigger step or a smaller range.")
    lh, first = t.num("layer_height", 0.2), t.num("initial_layer_print_height", 0.2)
    nozzle = t.nozzle
    lw = _f(t.settings.get("line_width")) or nozzle * 1.05
    wall_speed = math.floor(min(max(100.0, t.num("outer_wall_speed", 100.0)),
                                t.num("filament_max_volumetric_speed", 15.0) / flow_mm3_per_mm(lw, lh)))
    pl = Plan("pressure_advance_tower", "pressure_advance/tower_with_seam.drc", "tower", cut=(None, float(height)),
              band_unit="", band_gcode=True, layer_height=lh, first_layer=first, height_mm=float(height))
    pl.overrides = {"overhang_reverse": 0, "precise_z_height": 0,     # set by Orca's calib_pa for every PA test
                    "enable_wrapping_detection": 0, "slow_down_layer_time": 1, "max_volumetric_extrusion_rate_slope": 0,
                    # The test is the ONLY thing setting pressure advance: Orca's own per-filament and adaptive values
                    # would otherwise be written over the bands (measured: see the real-Orca test).
                    "enable_pressure_advance": 0, "adaptive_pressure_advance": 0, "resonance_avoidance": 0}
    pl.object_overrides = {"alternate_extra_wall": "0", "outer_wall_speed": str(wall_speed),
                           "inner_wall_speed": str(wall_speed), "seam_position": "back", "wall_loops": "2",
                           "top_shell_layers": "0", "bottom_shell_layers": "0", "sparse_infill_density": "0%",
                           "seam_slope_type": "none", **_brim(p, "brim_ears", 6.0)}
    if p.get("brim"):
        pl.object_overrides["brim_ears_max_angle"] = "135"
    # As Orca's writer: the value for a layer is start + step x (whole millimetres of the layer's top).
    # The last layer can top out just past the cut (51.05 on a 51 mm tower) and is held at the ending value, the one
    # place this differs from the GUI, which would print it one step beyond what the customer asked for.
    pl.bands = bands_by_layer(first, lh, float(height),
                              lambda bot, top: round(min(end, start + math.floor(top + 1e-9) * step), 6))
    for b in pl.bands:
        b.gcode = pressure_advance_gcode(t, b.value) or ""
    return pl


NOT_A_VASE = ("Orca prints this test as a spiral vase. Its command line refuses a vase whose wall speed changes with "
              "height, so here it is one ordinary wall per layer with the seam lined up on one side: the same speeds at "
              "the same heights, plus a seam line. Read the walls away from the seam.")

# ---- max volumetric speed ---------------------------------------------------------------------------------------
VOL_TOWER_HEIGHT = 280.0


def _vol_params(t: Target) -> list[Param]:
    return [Param("start", "Starting flow", "mm³/s", 5.0, min=0.5, max=100.0, step=0.5),
            Param("end", "Ending flow", "mm³/s", 20.0, min=1.0, max=200.0, step=0.5),
            Param("step", "Increase per millimetre", "mm³/s", 0.5, min=0.05, max=10.0, step=0.05),
            BRIM("Orca puts a 5 mm brim inside and outside this vase; turn it on if its thin wall comes loose.")]


def _vol_plan(t: Target, p: dict[str, Any]) -> Plan:
    start, end, step = float(p["start"]), float(p["end"]), float(p["step"])
    if end <= start:
        raise CalibrationError(422, "The ending flow must be above the starting flow.")
    height = (end - start + 1) / step
    nozzle = t.nozzle
    lw, lh = nozzle * 1.75, round(nozzle * 0.8, 4)
    first = t.num("initial_layer_print_height", 0.2)
    if height > min(VOL_TOWER_HEIGHT, t.max_height):
        raise CalibrationError(422, f"That range needs a {height:g} mm tall test, taller than "
                               f"{min(VOL_TOWER_HEIGHT, t.max_height):g} mm.", "Use a bigger step or a smaller range.")
    mm3 = flow_mm3_per_mm(lw, lh) * t.num("filament_flow_ratio", 1.0)
    bw, _bh = t.bed_size()
    xscale = min(1.0, (bw - 10) / 180.0)               # the GUI narrows the model to fit the bed
    pl = Plan("max_volumetric_speed", "volumetric_speed/SpeedTestStructure.drc", "tower", cut=(None, height),
              scale=(xscale, 1.0, 1.0), band_unit="mm³/s", band_setting="outer_wall_speed", layer_height=lh,
              first_layer=first, height_mm=height)
    pl.overrides = {"filament_max_volumetric_speed": 200, "slow_down_layer_time": 0, "resonance_avoidance": 0,
                    "spiral_mode": 0, "timelapse_type": 0, "max_volumetric_extrusion_rate_slope": 0,
                    "enable_wrapping_detection": 0}
    pl.notes.append(NOT_A_VASE)
    if t.num("max_layer_height", lh) < lh:
        pl.overrides["max_layer_height"] = lh
    pl.object_overrides = {"enable_overhang_speed": "0", "wall_loops": "1", "alternate_extra_wall": "0",
                           "top_shell_layers": "0", "bottom_shell_layers": "0", "sparse_infill_density": "0%",
                           "outer_wall_line_width": _g(lw), "layer_height": _g(lh), "precise_z_height": "0",
                           "seam_position": "aligned", **_brim(p, "outer_and_inner", 5.0)}
    # As Orca's writer: the wall speed for a layer is (start + step x the layer's top height) mm³/s, as mm/s for this line.
    # Reported in mm³/s (what the customer reads off the print); the height range sets the matching wall speed.
    pl.bands = bands_by_layer(first, lh, height,
                              lambda bot, top: round(round(min(end, start + top * step) / mm3) * mm3, 4))
    for b in pl.bands:
        b.setting_value = round(b.value / mm3)
    pl.notes.append(f"Each mm/s of wall speed here is {mm3:.4f} mm³/s of plastic (a {lw:g} mm line, {lh:g} mm layers).")
    return pl


# ---- VFA --------------------------------------------------------------------------------------------------------
VFA_TOWER_HEIGHT = 300.0


def _vfa_params(t: Target) -> list[Param]:
    return [Param("start", "Starting speed", "mm/s", 40.0, min=5.0, max=1000.0, step=5),
            Param("end", "Ending speed", "mm/s", 200.0, min=10.0, max=1000.0, step=5),
            Param("step", "Increase per 5 mm band", "mm/s", 10.0, min=1.0, max=200.0, step=1),
            BRIM("Orca puts a 3 mm brim on this vase; turn it on if it comes loose.")]


def _vfa_plan(t: Target, p: dict[str, Any]) -> Plan:
    start, end, step = float(p["start"]), float(p["end"]), float(p["step"])
    if end <= start:
        raise CalibrationError(422, "The ending speed must be above the starting speed.")
    height = 5 * ((end - start) / step + 1)
    if height > min(VFA_TOWER_HEIGHT, t.max_height):
        raise CalibrationError(422, f"That range needs a {height:g} mm tall test, taller than "
                               f"{min(VFA_TOWER_HEIGHT, t.max_height):g} mm.", "Use a bigger step or a smaller range.")
    lh, first = t.num("layer_height", 0.2), t.num("initial_layer_print_height", 0.2)
    pl = Plan("vfa", "vfa/vfa.drc", "tower", cut=(None, height), band_unit="mm/s", band_setting="outer_wall_speed",
              layer_height=lh, first_layer=first, height_mm=height)
    pl.overrides = {"slow_down_layer_time": 0, "enable_overhang_speed": 0, "timelapse_type": 0, "wall_loops": 1,
                    "alternate_extra_wall": 0, "top_shell_layers": 0, "bottom_shell_layers": 1,
                    "sparse_infill_density": "0%", "detect_thin_wall": 0, "spiral_mode": 0,
                    "enable_wrapping_detection": 0, "precise_z_height": 0, "resonance_avoidance": 0}
    pl.object_overrides = {"seam_position": "aligned", **_brim(p, "outer_only", 3.0)}
    pl.notes.append(NOT_A_VASE)
    pl.bands = bands_by_layer(first, lh, height, lambda bot, top: round(min(end, start + math.floor(top / 5.0) * step)))
    return pl


def _brim(p: Mapping[str, Any], kind: str, width: float) -> dict[str, str]:
    if p.get("brim"):
        return {"brim_type": kind, "brim_width": _g(width), "brim_object_gap": "0"}
    return {"brim_type": "no_brim"}


FLOW_READ_PERCENT = ("Look at the top of each square in good light and pick the smoothest one: no gaps between the lines "
                     "and no ridges. Your new flow ratio is your current one times (100 + the number on that square) / 100.")
FLOW_READ_LINEAR = ("Pick the smoothest square (no gaps, no ridges). Your new flow ratio is your current one plus the "
                    "number printed on that square.")

TESTS: dict[str, Test] = {t.id: t for t in [
    Test("temperature_tower", "Temperature tower", "temperature", "temperature_tower/temperature_tower.drc",
         "Which nozzle temperature this filament prints best at: each 10 mm block is printed 5 °C cooler than the one "
         "below it.",
         "Each block is labelled with its temperature. Pick the block with the cleanest overhangs, the least stringing "
         "and the best bridge; that is the temperature to put in the filament profile.",
         _temp_params, _temp_plan),
    Test("flow_pass1", "Flow ratio, pass 1", "flow", "filament_flow/flowrate-test-pass1.3mf",
         "Whether this filament is over- or under-extruding, to within 5%: nine squares from -20% to +20%.",
         FLOW_READ_PERCENT, _flow_params, _flow_plan("filament_flow/flowrate-test-pass1.3mf", False, 1)),
    Test("flow_pass2", "Flow ratio, pass 2", "flow", "filament_flow/flowrate-test-pass2.3mf",
         "The fine version of pass 1, run after it: ten squares from 0% to -9% in 1% steps.",
         FLOW_READ_PERCENT, _flow_params, _flow_plan("filament_flow/flowrate-test-pass2.3mf", False, 2)),
    Test("flow_yolo", "Flow ratio, YOLO", "flow", "filament_flow/Orca-LinearFlow.3mf",
         "Orca's one-print flow test: eleven squares from -0.05 to +0.05 on your current flow ratio.",
         FLOW_READ_LINEAR, _flow_params, _flow_plan("filament_flow/Orca-LinearFlow.3mf", True, 1)),
    Test("flow_yolo_fine", "Flow ratio, YOLO (perfectionist)", "flow", "filament_flow/Orca-LinearFlow_fine.3mf",
         "The finer one-print flow test: sixteen squares from -0.04 to +0.035 in 0.005 steps.",
         FLOW_READ_LINEAR, _flow_params, _flow_plan("filament_flow/Orca-LinearFlow_fine.3mf", True, 2)),
    Test("pressure_advance_tower", "Pressure advance tower", "pressure_advance", "pressure_advance/tower_with_seam.drc",
         "How much pressure advance this filament needs: the value rises by the step every millimetre of the tower.",
         "Find the height where the corners are sharpest without a gap or a bulge just after them. Measure it in mm "
         "from the bed: the value is the starting value plus that height times the step (the phone lists each band). "
         "The printer keeps the last value until it restarts or the next print sets its own.",
         _pa_params, _pa_plan, _pa_available),
    Test("max_volumetric_speed", "Max volumetric speed", "speed", "volumetric_speed/SpeedTestStructure.drc",
         "How much plastic per second the hot end can melt: the wall is printed faster the higher it goes.",
         "Find the height where the wall first goes rough, thin or gappy. The limit is the starting flow plus that "
         "height in mm times the increase per millimetre; put a little less than that in the filament profile.",
         _vol_params, _vol_plan),
    Test("vfa", "Vertical fine artifacts (VFA)", "speed", "vfa/vfa.drc",
         "Which wall speeds make fine vertical ripples on this printer: the wall gets faster every 5 mm.",
         "Each 5 mm band is one speed (listed by the phone). Pick the fastest band whose walls are still smooth, and keep "
         "outer wall speeds out of the bands that ripple.",
         _vfa_params, _vfa_plan),
]}

NOT_OFFERED: list[dict[str, str]] = [
    {"id": "pressure_advance_line", "name": "Pressure advance, line method",
     "why_not": "Orca draws this test line by line in its own G-code generator; there is no model for the hub to slice, "
                "so it cannot be made faithfully outside Orca's own window. The pressure advance tower measures the same thing."},
    {"id": "pressure_advance_pattern", "name": "Pressure advance, pattern method",
     "why_not": "Orca generates this pattern in its own G-code generator, not from a model, so the hub cannot reproduce "
                "it faithfully. The pressure advance tower measures the same thing."},
    {"id": "retraction_tower", "name": "Retraction tower",
     "why_not": "Orca changes the retraction length inside its own G-code writer at every layer. Retraction length is not a "
                "setting a height range can carry, and doing it with firmware retraction needs a section in the printer's "
                "own configuration that the hub cannot check without contacting the printer."},
    {"id": "input_shaping", "name": "Input shaping (frequency and damping)",
     "why_not": "These tests re-program the printer's motion settings, which stay changed after the print. That is "
                "printer control, not slicing, and belongs with the printer's own tuning screens."},
    {"id": "cornering", "name": "Cornering (jerk / square corner velocity)",
     "why_not": "This test re-programs the printer's cornering limit, which stays changed after the print. That is "
                "printer control, not slicing, and belongs with the printer's own tuning screens."},
]


def catalogue(target: Target | None, root: Path | None = None) -> dict[str, Any]:
    root = root or calib_root()
    return {"calib_models": str(root), "tests": [t.describe(target, root) for t in TESTS.values()],
            "not_offered": [dict(x) for x in NOT_OFFERED]}


# ------------------------------------------------------------------------------------------ meshes
# Plain Python, no numpy: the hub's own environment does not carry it (requirements.txt), and the largest model here (the
# temperature tower, 212,484 triangles) cuts in about two seconds this way.
Vec = tuple[float, float, float]
Tri = tuple[int, int, int]
_VERTEX_RE = re.compile(r'<vertex x="([^"]+)" y="([^"]+)" z="([^"]+)"')
_TRI_RE = re.compile(r'<triangle v1="(\d+)" v2="(\d+)" v3="(\d+)"')
_COMP_RE = re.compile(r'<component\s+[^>]*p:path="([^"]+)"[^>]*transform="([^"]+)"')
_ITEM_RE = re.compile(r'<item objectid="(\d+)"[^>]*transform="([^"]+)"')


def _m(tr: str) -> list[float]:
    """A 3MF transform: 12 numbers, row-vector convention (p' = p R + t, R the first nine read row by row)."""
    m = [float(x) for x in tr.split()]
    if len(m) != 12:
        raise CalibrationError(500, "OrcaSlicer saved a transform the hub cannot read. Nothing was sliced.")
    return m


def _apply(m: Sequence[float], p: Sequence[float]) -> Vec:
    x, y, z = p
    return (x * m[0] + y * m[3] + z * m[6] + m[9], x * m[1] + y * m[4] + z * m[7] + m[10],
            x * m[2] + y * m[5] + z * m[8] + m[11])


def read_project_mesh(project: Path) -> tuple[list[Vec], list[Tri], str]:
    """The single object's mesh in an Orca project, in the object's own frame (the component transform applied).
    -> (vertices, triangles, the object's name)."""
    with zipfile.ZipFile(project) as z:
        main = z.read("3D/3dmodel.model").decode("utf-8")
        comps = _COMP_RE.findall(main)
        if len(comps) != 1:
            raise CalibrationError(500, f"OrcaSlicer saved the calibration model as {len(comps)} parts, not one, so the "
                                   "hub cannot cut it. Nothing was sliced.")
        path, transform = comps[0]
        mesh = z.read(path.lstrip("/")).decode("utf-8")
        names = re.findall(r'<metadata key="name" value="([^"]*)"', z.read("Metadata/model_settings.config").decode())
    m = _m(transform)
    v = [_apply(m, (float(a), float(b), float(c))) for a, b, c in _VERTEX_RE.findall(mesh)]
    t = [(int(a), int(b), int(c)) for a, b, c in _TRI_RE.findall(mesh)]
    if not v or not t:
        raise CalibrationError(500, "OrcaSlicer saved the calibration model with no mesh. Nothing was sliced.")
    return v, t, (names[0] if names else Path(path).stem)


def _loops(edges: list[tuple[int, int]]) -> list[list[int]]:
    nxt: dict[int, int] = {}
    for a, b in edges:
        if a in nxt:
            raise CalibrationError(500, "The calibration model's cut outline is not a simple closed shape, so the hub "
                                   "cannot close it. Nothing was sliced.")
        nxt[a] = b
    loops, seen = [], set()
    for s in list(nxt):
        if s in seen:
            continue
        loop, cur = [], s
        while cur not in seen:
            seen.add(cur)
            loop.append(cur)
            if cur not in nxt:
                raise CalibrationError(500, "The calibration model's cut outline is open, so the hub cannot close it. "
                                       "Nothing was sliced.")
            cur = nxt[cur]
        if cur != s:
            raise CalibrationError(500, "The calibration model's cut outline is tangled. Nothing was sliced.")
        loops.append(loop)
    return loops


def _area(pts: Sequence[tuple[float, float]]) -> float:
    return 0.5 * sum(pts[i - 1][0] * pts[i][1] - pts[i][0] * pts[i - 1][1] for i in range(len(pts)))


def _contains(poly: Sequence[tuple[float, float]], p: tuple[float, float]) -> bool:
    inside, j = False, len(poly) - 1
    for i in range(len(poly)):
        (xi, yi), (xj, yj) = poly[i], poly[j]
        if (yi > p[1]) != (yj > p[1]) and p[0] < (xj - xi) * (p[1] - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def _cross(a, b, c) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _ear_clip(pts: Sequence[tuple[float, float]], ids: list[int], ccw: bool) -> list[Tri]:
    """Triangulate one polygon given as a single outline (holes already bridged in, so a point may appear twice),
    keeping its winding. ``ccw`` is its winding seen from +z. A straight run becomes a zero-area triangle rather than
    being dropped, so every edge of the outline stays shared with the side walls and the mesh stays closed."""
    idx = list(range(len(ids)))
    out: list[Tri] = []
    sign = 1.0 if ccw else -1.0
    while len(idx) > 3:
        n = len(idx)
        for k in range(n):
            i0, i1, i2 = idx[k - 1], idx[k], idx[(k + 1) % n]
            a, b, c = pts[i0], pts[i1], pts[i2]
            cr = sign * _cross(a, b, c)
            if cr < -1e-12:
                continue                          # a reflex corner is never an ear
            if cr > 1e-12 and any(
                    sign * _cross(a, b, pts[j]) >= -1e-12 and sign * _cross(b, c, pts[j]) >= -1e-12
                    and sign * _cross(c, a, pts[j]) >= -1e-12
                    for j in idx if j not in (i0, i1, i2) and pts[j] not in (a, b, c)):
                continue
            out.append((ids[i0], ids[i1], ids[i2]))
            idx.pop(k)
            break
        else:
            raise CalibrationError(500, "The hub could not close the cut in the calibration model. Nothing was sliced.")
    out.append((ids[idx[0]], ids[idx[1]], ids[idx[2]]))
    return out


def _segments_cross(p1, p2, q1, q2) -> bool:
    """True when segment p1-p2 properly crosses q1-q2 (touching at an end does not count)."""
    d1, d2 = _cross(q1, q2, p1), _cross(q1, q2, p2)
    d3, d4 = _cross(p1, p2, q1), _cross(p1, p2, q2)
    return ((d1 > 1e-12 and d2 < -1e-12) or (d1 < -1e-12 and d2 > 1e-12)) and \
        ((d3 > 1e-12 and d4 < -1e-12) or (d3 < -1e-12 and d4 > 1e-12))


def _bridge(outer: list[int], hole: list[int], others: Sequence[list[int]], xy: Mapping[int, tuple[float, float]]) -> list[int]:
    """Join ``hole`` into ``outer`` along a straight cut from the hole's right-most point to the nearest outer point it
    can see, giving one outline that walks round the outside, in and round the hole, and back out."""
    m = max(range(len(hole)), key=lambda i: xy[hole[i]][0])
    pm = xy[hole[m]]
    edges = [(lp[i - 1], lp[i]) for lp in (outer, hole, *others) for i in range(len(lp))]
    for k in sorted(range(len(outer)), key=lambda i: (xy[outer[i]][0] - pm[0]) ** 2 + (xy[outer[i]][1] - pm[1]) ** 2):
        pp = xy[outer[k]]
        if not any(_segments_cross(pm, pp, xy[a], xy[b]) for a, b in edges
                   if hole[m] not in (a, b) and outer[k] not in (a, b)):
            return outer[:k + 1] + hole[m:] + hole[:m + 1] + outer[k:]
    raise CalibrationError(500, "The hub could not close the cut in the calibration model. Nothing was sliced.")


def _cap(loops: list[list[int]], verts: Sequence[Vec]) -> list[Tri]:
    """Close the cut. Each outline that sits inside another is a hole in it (its winding is the opposite one, because
    the mesh is consistently wound); holes are bridged into their outline, then each outline is triangulated."""
    xy = {i: (verts[i][0], verts[i][1]) for lp in loops for i in lp}
    shapes = [[xy[i] for i in lp] for lp in loops]
    depth = [sum(1 for j, b in enumerate(shapes) if j != i and _contains(b, a[0])) for i, a in enumerate(shapes)]
    out: list[Tri] = []
    for i, lp in enumerate(loops):
        if depth[i] % 2:
            continue
        holes = [loops[j] for j in range(len(loops)) if depth[j] == depth[i] + 1 and _contains(shapes[i], shapes[j][0])]
        poly = list(lp)
        for n, h in enumerate(sorted(holes, key=lambda h: -max(xy[x][0] for x in h))):
            poly = _bridge(poly, h, holes[n + 1:], xy)
        out.extend(_ear_clip([xy[x] for x in poly], poly, ccw=_area(shapes[i]) > 0))
    return out


def cut_mesh(v: Sequence[Vec], t: Sequence[Tri], z: float, keep: str) -> tuple[list[Vec], list[Tri]]:
    """Cut a closed mesh with the plane at height ``z`` and keep the part ``"below"`` or ``"above"`` it, closed with a flat
    cap (holes in the outline are kept as holes). An outline that is not made of closed loops is refused rather than
    written open."""
    kept = [(p[2] - z <= 0) == (keep == "below") for p in v]
    verts: list[Vec] = list(v)
    edge_pt: dict[tuple[int, int], int] = {}

    def on_plane(i: int, j: int) -> int:
        key = (i, j) if i < j else (j, i)
        hit = edge_pt.get(key)
        if hit is None:
            a, b = v[key[0]], v[key[1]]
            s = (z - a[2]) / (b[2] - a[2])
            verts.append((a[0] + s * (b[0] - a[0]), a[1] + s * (b[1] - a[1]), z))
            hit = edge_pt[key] = len(verts) - 1
        return hit

    tris: list[Tri] = []
    cap: list[tuple[int, int]] = []
    for tri in t:
        n = kept[tri[0]] + kept[tri[1]] + kept[tri[2]]
        if n == 3:
            tris.append(tri)
            continue
        if n == 0:
            continue
        a, b, c = tri
        for _ in range(3):                         # rotate (keeping the winding) so the odd vertex out comes first
            if kept[a] == (n == 1):
                break
            a, b, c = b, c, a
        pab, pac = on_plane(a, b), on_plane(a, c)
        if n == 1:                                 # only a kept: triangle a, pab, pac; its open edge runs pab -> pac
            tris.append((a, pab, pac))
            cap.append((pac, pab))
        else:                                      # b and c kept: quad pab, b, c, pac; its open edge runs pac -> pab
            tris.append((pab, b, c))
            tris.append((pab, c, pac))
            cap.append((pab, pac))
    tris.extend(_cap(_loops(cap), verts))
    used = sorted({i for tri in tris for i in tri})
    remap = {old: new for new, old in enumerate(used)}
    return [verts[i] for i in used], [(remap[a], remap[b], remap[c]) for a, b, c in tris]


def bounds(v: Sequence[Vec]) -> tuple[Vec, Vec]:
    xs, ys, zs = zip(*v)
    return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))


def shape_tower(v: Sequence[Vec], t: Sequence[Tri], plan: Plan, centre: tuple[float, float]) -> tuple[list[Vec], list[Tri]]:
    """Cut and scale the tower and put it on the bed: bottom at z 0, centred."""
    lo0, hi0 = bounds(v)
    v = [(x, y, z - lo0[2]) for x, y, z in v]
    t = list(t)
    lo, hi = plan.cut
    if hi is not None and hi < hi0[2] - lo0[2] - 1e-9:
        v, t = cut_mesh(v, t, hi, "below")
    if lo is not None and lo > 1e-9:
        v, t = cut_mesh(v, t, lo, "above")
    sx, sy, sz = plan.scale
    (x0, y0, z0), (x1, y1, _z1) = bounds(v)
    dx, dy = centre[0] - sx * (x0 + x1) / 2, centre[1] - sy * (y0 + y1) / 2
    return [(sx * x + dx, sy * y + dy, sz * (z - z0)) for x, y, z in v], t


def write_stl(path: Path, v: Sequence[Vec], t: Sequence[Tri]) -> None:
    pack = struct.Struct("<12fH").pack
    with open(path, "wb") as f:
        f.write(b"PrinterPilot calibration model".ljust(80, b" "))
        f.write(struct.pack("<I", len(t)))
        for a, b, c in t:
            p, q, r = v[a], v[b], v[c]
            u = (q[0] - p[0], q[1] - p[1], q[2] - p[2])
            w = (r[0] - p[0], r[1] - p[1], r[2] - p[2])
            n = (u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0])
            ln = math.sqrt(n[0] ** 2 + n[1] ** 2 + n[2] ** 2) or 1.0
            f.write(pack(n[0] / ln, n[1] / ln, n[2] / ln, *p, *q, *r, 0))


def place_objects(project: Path, dst: Path, scale: Sequence[float], centre: tuple[float, float]) -> None:
    """Re-place every object of an Orca project: scaled by ``scale`` (x, y, z) about its own origin and unrotated, the
    layout kept (spacing scaled with x/y), the whole group centred on the bed, each object standing on it.

    Orca's flow model files state their layout and an arrange would re-pack it. A mesh Orca has just imported is
    arranged by Orca first (exporting one without arranging puts it on no plate at all, measured), and may come back
    rotated; this puts it back the way the model was made."""
    sx, sy, sz = (float(x) for x in scale)
    with zipfile.ZipFile(project) as zin:
        main = zin.read("3D/3dmodel.model").decode("utf-8")
        boxes: dict[str, tuple[Vec, Vec]] = {}
        for oid, body in re.findall(r'<object id="(\d+)"[^>]*>(.*?)</object>', main, re.S):
            pts: list[Vec] = []
            for path, tr in _COMP_RE.findall(body):
                m = _m(tr)
                mesh = zin.read(path.lstrip("/")).decode("utf-8")
                pts.extend(_apply(m, (float(a), float(b), float(c))) for a, b, c in _VERTEX_RE.findall(mesh))
            if pts:
                boxes[oid] = bounds(pts)
        items = _ITEM_RE.findall(main)
        if not items or any(o not in boxes for o, _ in items):
            raise CalibrationError(500, "OrcaSlicer saved the calibration model with nothing on the plate. Nothing was sliced.")

        def mid(b: tuple[Vec, Vec]) -> Vec:
            return tuple((b[0][i] + b[1][i]) / 2 for i in range(3))  # type: ignore[return-value]
        now = {oid: _apply(_m(tr), mid(boxes[oid])) for oid, tr in items}       # each object's centre on the plate now
        gx = (min(p[0] for p in now.values()) + max(p[0] for p in now.values())) / 2
        gy = (min(p[1] for p in now.values()) + max(p[1] for p in now.values())) / 2

        def item(mt: re.Match[str]) -> str:
            oid = mt.group(1)
            c, lo = mid(boxes[oid]), boxes[oid][0]
            wx, wy = centre[0] + (now[oid][0] - gx) * sx, centre[1] + (now[oid][1] - gy) * sy
            out = [sx, 0, 0, 0, sy, 0, 0, 0, sz, wx - sx * c[0], wy - sy * c[1], -sz * lo[2]]
            return mt.group(0).replace(mt.group(2), " ".join(f"{x:.9g}" for x in out))
        main = _ITEM_RE.sub(item, main)
        tmp = dst.with_name(dst.name + ".tmp")
        try:
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
                for info in zin.infolist():
                    data = main.encode("utf-8") if info.filename == "3D/3dmodel.model" else zin.read(info)
                    zout.writestr(info, data)
            tmp.replace(dst)
        finally:
            tmp.unlink(missing_ok=True)


def custom_gcode_xml(bands: Sequence[Band], extruder: int = 1) -> str:
    """Orca's own ``custom_gcode_per_layer.xml``: one type-4 (Custom) entry per band, at the top of its first layer."""
    lines = ['<?xml version="1.0" encoding="utf-8"?>', "<custom_gcodes_per_layer>", "<plate>", '<plate_info id="1"/>']
    for b in bands:
        if b.gcode:
            g = quoteattr(b.gcode)
            lines.append(f'<layer top_z="{_g(b.first_layer_z, 6)}" type="4" extruder="{extruder}" color="" '
                         f'extra={g} gcode={g}/>')
    lines += ['<mode value="SingleExtruder"/>', "</plate>", "</custom_gcodes_per_layer>"]
    return "\n".join(lines) + "\n"


def add_custom_gcode(project: Path, bands: Sequence[Band]) -> None:
    tmp = project.with_name(project.name + ".tmp")
    try:
        with zipfile.ZipFile(project) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
            for info in zin.infolist():
                if info.filename != CUSTOM_GCODE:
                    zout.writestr(info, zin.read(info))
            zout.writestr(CUSTOM_GCODE, custom_gcode_xml(bands))
        tmp.replace(project)
    finally:
        tmp.unlink(missing_ok=True)


# ------------------------------------------------------------------------------------------ reading the result
@dataclass
class Layer:
    z: float
    lines: list[str] = field(default_factory=list)


_LAYER_Z = re.compile(r"^(?:;Z:|; Z_HEIGHT:)\s*(-?\d+(?:\.\d+)?)\s*$")


def gcode_layers(path: str | Path) -> list[Layer]:
    """The G-code split at Orca's layer markers: ``;Z:`` for most printers, ``; Z_HEIGHT:`` for a Bambu machine
    (measured on the A1 profile, which writes no ``;Z:`` at all). Anything before the first marker is layer z=0."""
    out = [Layer(0.0)]
    with open(path, errors="replace") as f:
        for ln in f:
            m = _LAYER_Z.match(ln)
            if m:
                out.append(Layer(float(m.group(1))))
                continue
            out[-1].lines.append(ln.rstrip("\n"))
    return out


def commands_by_layer(layers: Sequence[Layer], pattern: str) -> list[tuple[float, str]]:
    rx = re.compile(pattern)
    return [(lay.z, ln.split(";")[0].strip()) for lay in layers for ln in lay.lines if rx.match(ln)]


def feature_name(line: str) -> str:
    """``;TYPE:Outer wall`` (most printers) or ``; FEATURE: Outer wall`` (a Bambu machine, measured on the A1) -> the name."""
    return line.split(":", 1)[1].strip()


def outer_wall_speeds(layers: Sequence[Layer]) -> dict[float, float]:
    """The fastest extruding move of each layer's outer wall, in mm/s."""
    out: dict[float, float] = {}
    typ, feed = None, None                    # Orca writes ;TYPE: and F only when they change, so both carry over layers
    for lay in layers:
        best = None
        for ln in lay.lines:
            if ln.startswith((";TYPE:", "; FEATURE:")):
                typ = feature_name(ln)
                continue
            if not ln.startswith(("G1", "G2", "G3")):
                continue
            m = re.search(r"\bF(\d+(?:\.\d+)?)", ln)
            if m:
                feed = float(m.group(1))
            # An extruding MOVE: a bare "G1 E.8" is the un-retract, at the retraction speed, not the wall's.
            if typ == "Outer wall" and feed and re.search(r"\bE\d*\.?\d", ln) and " E-" not in ln \
                    and re.search(r"\b[XY]-?\d", ln):
                best = feed if best is None else max(best, feed)
        if best is not None:
            out[round(lay.z, 4)] = best / 60.0
    return out


def verify(plan: Plan, gcode: str | Path) -> tuple[bool, str, dict[str, Any]]:
    """Did the stepping reach the finished file? -> (ok, sentence, evidence)."""
    layers = gcode_layers(gcode)
    if plan.band_gcode:
        want = [(b.first_layer_z, b.gcode) for b in plan.bands if b.gcode]
        head = re.escape(want[0][1].split()[0]) if want else "$^"
        got = commands_by_layer(layers, rf"^{head}\b")
        missing = [(z, g) for z, g in want
                   if not any(abs(gz - z) < 0.011 and gg.replace(" ", "") == g.replace(" ", "") for gz, gg in got)]
        ev = {"expected": [{"z": z, "gcode": g} for z, g in want], "found": [{"z": z, "gcode": g} for z, g in got]}
        if missing:
            z, g = missing[0]
            return False, (f"The finished file is missing {len(missing)} of the {len(want)} steps of this test (the first "
                           f"missing is {g} at {z:g} mm), so it would not test anything. It was not kept."), ev
        return True, f"All {len(want)} steps are in the finished file.", ev
    if plan.band_setting == "outer_wall_speed":
        speeds = outer_wall_speeds(layers)
        bad, checked = [], 0
        for b in plan.bands:
            zs = [z for z in speeds if b.from_mm + 1e-6 < z <= b.to_mm + 1e-6]
            if not zs or b.from_mm < plan.first_layer + 1e-6:
                continue                      # the first layer is printed at Orca's first-layer speed, as in the GUI
            checked += 1
            got = [speeds[z] for z in zs]
            if not all(abs(s - b.set_to) <= max(1.0, 0.02 * b.set_to) for s in got):
                bad.append((b, got))
        ev = {"bands_checked": checked, "speeds": {str(z): round(s, 2) for z, s in sorted(speeds.items())}}
        if checked == 0 or bad:
            first = f" (from {bad[0][0].from_mm:g} mm the wall should run at {bad[0][0].set_to:g} mm/s and runs at " \
                    f"{bad[0][1][0]:.0f})" if bad else ""
            return False, (f"The finished file's wall speeds do not follow the test{first}, so it would not test "
                           "anything. It was not kept."), ev
        return True, f"The wall speed steps through all {checked} bands in the finished file.", ev
    if plan.flow is not None and plan.per_object:
        # Every square's bottom is the same solid layer, so the plastic each one lays there, against the 0 square's,
        # is its flow ratio. Orca narrows the line spacing a little as the flow rises (measured: +20% lays 19.5% more),
        # so a quarter of each step is allowed, which still tells every square from its neighbours.
        e = extrusion_by_object(gcode, "Bottom surface")
        want = {n: float(v["print_flow_ratio"]) for n, v in plan.per_object.items()}
        base = next((e.get(n) for n, w in want.items() if abs(w - 1) < 1e-9), None)
        ev = {"bottom_surface_ratio": {n: round(e[n] / base, 4) for n in want if base and e.get(n)}, "expected": want}
        bad = [n for n, w in want.items() if not base or not e.get(n) or abs(e[n] / base - w) > 0.25 * abs(w - 1) + 0.002]
        if bad:
            return False, (f"The finished file does not print {bad[0]} at its flow ratio, so the squares would not "
                           "differ the way the test needs. It was not kept."), ev
        return True, f"All {len(want)} squares print at their own flow ratio in the finished file.", ev
    return True, "", {}


def extrusion_by_object(gcode: str | Path, feature: str) -> dict[str, float]:
    """Millimetres of filament each object extrudes on one feature (``;TYPE:`` name), keyed by the object's name.

    Only moves that lay a line count (an X or Y move with positive E), and the feature is forgotten when an object starts
    or stops. OrcaSlicer 2.5.1 (measured on the U1 flow squares) writes the next object's ``; printing object`` line
    before its first ``;TYPE:``, with the un-retract (``G1 E.8``, no X/Y) in between, so the previous square's ``Bottom
    surface`` was still in force and the un-retract was counted as the next square's plastic: every square read about 2%
    off its ratio and the flow test was refused. 2.4.2 files read the same either way."""
    out: dict[str, float] = {}
    obj = typ = None
    with open(gcode, errors="replace") as f:
        for ln in f:
            if ln.startswith("EXCLUDE_OBJECT_START") or ln.startswith("; printing object "):    # Klipper / every printer
                m = re.search(r"NAME=(\S+)", ln) or re.match(r"; printing object (\S+)", ln)
                new = m.group(1).split("_id_")[0] if m else None
                if new != obj:
                    typ = None
                obj = new
            elif ln.startswith("EXCLUDE_OBJECT_END") or (ln.startswith("; stop printing object ")
                                                          and "unique label id" not in ln):
                # A Bambu file writes "; stop printing object, unique label id: N" for the PREVIOUS object after the
                # next one's "; printing object" line (measured on the A1), so only the named stop ends an object.
                obj = typ = None
            elif ln.startswith((";TYPE:", "; FEATURE:")):
                typ = feature_name(ln)
            elif obj and typ == feature and ln.startswith(("G1", "G2", "G3")) and re.search(r"\s[XY]-?\d*\.?\d", ln):
                m = re.search(r"\bE(\d*\.?\d+)", ln)
                if m:
                    out[obj] = out.get(obj, 0.0) + float(m.group(1))
    return out
