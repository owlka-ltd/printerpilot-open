"""The SECOND slicer engine: Bambu Studio's own command line, for the printers no OrcaSlicer can slice yet (the H3C).

WHICH PRINTERS. Keyed on the capability profile, never on a name: a catalogue model carrying ``"slicer": {"engine":
"bambu_studio", ...}`` (catalogue.json) is sliced here, everything else stays on Orca. Today that is the Bambu Lab H3C,
because Bambu Studio 02.09.01.70 is the first and only slicer with its profile.

THE MEASURED RECIPE (measured for this module against the installed
02.09.01.70 at ``~/Applications/BambuStudio-2.09.app``; ``/Applications/BambuStudio.app`` is an older 02.05 with no H3C
and is never used):

* Presets go in FLATTENED, like Orca's: the ``inherits`` chain AND the new ``include`` templates (the H3C machine
  preset pulls its start/end/tool-change G-code from five ``... template ...`` presets) merged, ``"from": "User"``,
  ``inherits`` = the system preset's name, ``compatible_printers`` = the machine's system name.
* Every path must be absolute (``--outputdir`` included).
* Multi-colour: ``--load-filaments "a;b" --load-filament-ids "1,2" --allow-multicolor-oneplate``, and NEVER ``--orient``
  (2.09 drops the per-object filament when orienting: both objects came out in filament 1).
* WHICH PrintTool EACH FILAMENT USES is the customer's choice, and the CLI takes it: ``--filament-map-mode "Nozzle
  Manual" --filament-map 1,1 --filament-nozzle-map <tool per filament> --filament-volume-map ... --extruder-nozzle-count 9
  --extruder-nozzle-volume-type ...``, with ``--slice 1`` (a manual map needs a named plate). Bambu Studio source
  ``src/BambuStudio.cpp:7287-7340`` (v02.09.01.70, 56a57d00) refuses the manual mode with any one missing; measured: the
  slice then writes ``group_id`` = the chosen tool per ``<filament>`` in ``slice_info.config`` and ``filament_nozzle_map``
  in the G-code. On the H3C an AMS 3H tray's slot number IS the PrintTool it feeds (``DevFilaSystem.cpp:195-196``,
  ``ExtruderHelpers.cpp:78-79``), so the tool is the chosen tray's slot.
* The build plate is set by ``curr_bed_type`` in the process file (``--curr_bed_type`` on the command line is refused,
  "setup params error"). Left unset the CLI slices for the Cool Plate at 35 C, which the H3C does not even support
  (``Bambu Lab H3C.json`` ``not_support_bed_type``). So the plate is ALWAYS written, default Textured PEI.
* ``slice_info.config`` comes out with ``printer_model_id`` blank (the CLI looks for ``profiles/BBL/machine_full``, which
  the app bundle does not ship: ``BambuStudio.cpp:2564-2575``). It is patched to the model's code (N10) afterwards;
  Bambu Studio itself refuses to send a file whose model id is not the printer's (``SelectMachine.cpp:2355-2372``).
* Skip-object labels are Bambu's own: ``label_object_enabled`` is true for 2..64 objects and false for one
  (``GCode.cpp:2581-2624``; the CLI forces it false for a single object, ``BambuStudio.cpp:8058-8071``). So a
  one-object plate saying false is CORRECT, not a fault; it is reported, and only a 2..64-object plate without labels is
  a warning.

COLOUR MIXING (Bambu Studio's CMYKW mixing; slicer/mixing.py has the request, the maths and the estimate). Bambu Studio
02.09 mixes with the SAME per-filament keys as OrcaSlicer 2.5 (``filament_is_mixed``, ``filament_mixed_components``,
``filament_mixed_sublayer_ratios``) and the same process key for fine layers (``enable_mixed_color_sublayer``); read from
the CMYKW projects its own app writes. Measured through this command line (20 mm cube, five ``Bambu PLA Palette @BBL H3C``
filaments plus slot 6 = 2,3 at 50:50, Textured PEI, 55 C bed):

* the mixed slot is one more ``--load-filaments`` file, and a loose model is pointed at it with ``--load-filament-ids 6``;
  a project's object or part is pointed at it in ``model_settings.config``, as on Orca;
* under ``Nozzle Manual`` the mixed slot needs an entry in the nozzle map too; it is given its first component's tool;
* whole layers alternate T2 / T1 per layer; fine layers print T1 and T2 in every layer;
* ``slice_info.config`` lists only the PHYSICAL filaments used, with their own tools, so the send (ams_mapping) is the
  same as for any multi-colour file;
* Bambu Studio's own estimate: 0 changes 21m 37s; 99 changes (whole) 32m 35s; 197 changes (fine) 46m 52s, which is
  6.6 s and 7.7 s per extra change (``mixing.H3C_SECONDS``).

Every slice of a mixing job goes through ``heavy_guard`` (one at a time, stopped before memory runs out): a mixed bust is
several GB of G-code, and three at once crashed the Mac mini.

THE 50 C BED FLOOR (bed_floor.py) is asserted on the produced G-code, stricter than on Orca's path: a project whose
G-code states NO bed temperature is refused too, and a refused project is deleted before the refusal.
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import plistlib
import re
import shutil
import time
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from .. import bed_floor, catalogue, hostos, paths
from . import heavy_guard, prime_tower, project_repair, runner, tower_shape
from .profiles import KINDS, ProfileError, ProfileStore, ResolvedPreset

log = logging.getLogger(__name__)

ENGINE = "bambu_studio"
DEFAULT_APP = Path.home() / "Applications" / "BambuStudio-2.09.app"
#: The oldest Bambu Studio that has the H3C profile and the manual nozzle map. Older ones are refused, never tried.
MIN_VERSION = (2, 9, 1, 70)
VENDOR = "BBL"
MODEL_EXTS = (".stl", ".3mf", ".obj", ".step", ".stp")
PLATE_KEY = "curr_bed_type"
DEFAULT_TIMEOUT_S = 900.0
#: `NozzleVolumeType` in Bambu Studio's PrintConfig.hpp:382-390 (v02.09.01.70), by the names presets use.
VOLUME_TYPES = {"standard": 0, "high flow": 1, "hybrid": 2, "tpu high flow": 3, "tpu285": 4, "e3d high flow": 5}

#: Process keys PrinterPilot sets that a Bambu process preset does not always carry (the built-in default applies when
#: absent), so an override for them is written into the process file rather than refused.
PROCESS_KEYS = frozenset({PLATE_KEY, "brim_type", "brim_width", "brim_object_gap", "enable_support", "support_type",
                          "support_threshold_angle", "skirt_loops", "ironing_type", "seam_position",
                          "elefant_foot_compensation", "wall_loops", "top_shell_layers", "bottom_shell_layers",
                          "sparse_infill_density", "sparse_infill_pattern", "layer_height",
                          "initial_layer_print_height", "enable_mixed_color_sublayer"})

MIX_UNAVAILABLE_FIX = "Install Bambu Studio 2.09 or newer on the computer the hub runs on."


def mix_capability(find: Any = None) -> dict[str, Any]:
    """``can_mix`` for a printer Bambu Studio slices: yes when the installed Bambu Studio is one that mixes (02.09.01.70,
    the same version the H3C needs), else no with the reason in plain English. Reads the app's version only."""
    try:
        (find or find_install)()
    except BambuStudioMissing as e:
        return {"can_mix": False, "can_mix_reason": f"Colour mixing on this printer needs Bambu Studio. {e.reason}",
                "can_mix_fix": e.fix or MIX_UNAVAILABLE_FIX, "mix_engine": ENGINE}
    return {"can_mix": True, "can_mix_reason": None, "can_mix_fix": None, "mix_engine": ENGINE}


class BambuStudioMissing(Exception):
    def __init__(self, reason: str, fix: str = ""):
        super().__init__(reason)
        self.reason, self.fix = reason, fix


# ------------------------------------------------------------------------------ which printers, which install
def engine_for(printer: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """The catalogue's ``slicer`` block for this printer when it is sliced by Bambu Studio, else None (Orca)."""
    if not printer:
        return None
    from ..drivers import bambu_models
    family = str(printer.get("family") or "")
    cid = bambu_models.catalogue_id(str(printer.get("model") or "")) if family == "bambu" else None
    model = catalogue.find_model(family, None, cid) if cid else None
    if model is None and printer.get("model"):
        model = catalogue.find_model(family, None, str(printer.get("model")))
    block = (model or {}).get("slicer")
    if isinstance(block, dict) and block.get("engine") == ENGINE:
        return dict(block)
    return None


@dataclass
class Install:
    app: Path
    binary: Path
    profiles_root: Path
    version: str

    @property
    def version_tuple(self) -> tuple[int, ...]:
        return parse_version(self.version)


def parse_version(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", v or ""))


def find_install(app: str | Path | None = None) -> Install:
    """The Bambu Studio to slice with. ``PRINTERPILOT_BAMBU_STUDIO_APP`` overrides the default. Refuses (never guesses)
    when it is missing or older than ``MIN_VERSION``."""
    a = Path(app or os.environ.get("PRINTERPILOT_BAMBU_STUDIO_APP") or DEFAULT_APP).expanduser()
    binary = a / "Contents" / "MacOS" / "BambuStudio"
    profiles = a / "Contents" / "Resources" / "profiles"
    if not (binary.is_file() and os.access(binary, os.X_OK)):
        raise BambuStudioMissing(f"Bambu Studio is not installed at {a}, and it is what slices for this printer.",
                                 "Install Bambu Studio 2.09 or newer (it is the only slicer with this printer's profile).")
    try:
        with open(a / "Contents" / "Info.plist", "rb") as f:
            version = str(plistlib.load(f).get("CFBundleShortVersionString") or "")
    except (OSError, plistlib.InvalidFileException, ValueError):
        version = ""
    if parse_version(version) < MIN_VERSION:
        raise BambuStudioMissing(
            f"The Bambu Studio at {a} is version {version or 'unknown'}; this printer needs 02.09.01.70 or newer.",
            "Install the newer Bambu Studio. Nothing was sliced.")
    if not (profiles / f"{VENDOR}.json").is_file():
        raise BambuStudioMissing(f"Bambu Studio's printer profiles are missing from {a}.", "Reinstall Bambu Studio.")
    return Install(a, binary, profiles, version)


# ------------------------------------------------------------------------------ presets
class BambuProfileStore(ProfileStore):
    """Bambu Studio's bundled profiles, read like Orca's (same layout) plus the ``include`` templates Bambu Studio
    02.09 added: a preset's ``include`` names are merged in after its parent and before its own keys, which is how
    the recipe's ``flat.py`` resolved them and how the measured H3C slices were made."""

    def __init__(self, root: Path):
        super().__init__(root=root)
        self._expanded: dict[Path, dict[str, Any]] = {}

    def _read(self, path: Path) -> dict[str, Any]:  # type: ignore[override]
        if path in self._expanded:
            return self._expanded[path]
        d = super()._read(path)
        incs = d.get("include")
        if not incs:
            return d
        merged: dict[str, Any] = {}
        for name in incs if isinstance(incs, list) else [incs]:
            for kind in KINDS:
                sub = self.vendor_index(VENDOR).lists[kind].get(str(name))
                if sub:
                    merged.update({k: v for k, v in self._read(self.root / VENDOR / sub).items()
                                   if k not in ("name", "type", "inherits", "instantiation", "setting_id", "from")})
                    break
            else:
                raise ProfileError(f"The preset {d.get('name')!r} includes {name!r}, which Bambu Studio does not ship.")
        merged.update({k: v for k, v in d.items() if k != "include"})
        self._expanded[path] = merged
        return merged


_stores: dict[Path, BambuProfileStore] = {}


def store_for(install: Install) -> BambuProfileStore:
    s = _stores.get(install.profiles_root)
    if s is None:
        s = _stores[install.profiles_root] = BambuProfileStore(install.profiles_root)
    return s


def _first(v: Any) -> Any:
    return v[0] if isinstance(v, list) and v else v


def norm_type(t: Any) -> str:
    return re.sub(r"\s+", "", str(_first(t) or "")).upper()


_filament_index: dict[tuple[Path, str], list[dict[str, Any]]] = {}


def filament_index(store: ProfileStore, machine_name: str) -> list[dict[str, Any]]:
    """Every instantiable filament preset compatible with this machine: name, filament_id (Bambu's tray code such as
    GFA00), type. Read once per machine (the 02.09 bundle has ~1,700 filament presets)."""
    key = (Path(store.root), machine_name)
    if key in _filament_index:
        return _filament_index[key]
    out = []
    for name, sub in store.vendor_index(VENDOR).lists["filament"].items():
        try:
            raw = store._read(store.root / VENDOR / sub)
            if raw.get("instantiation") == "false":
                continue
            p = store.resolve(VENDOR, "filament", name)
        except ProfileError:
            continue
        cp = p.settings.get("compatible_printers")
        if not (isinstance(cp, list) and machine_name in cp):
            continue
        out.append({"name": name, "filament_id": str(_first(p.settings.get("filament_id")) or ""),
                    "type": norm_type(p.settings.get("filament_type")),
                    "vendor": str(_first(p.settings.get("filament_vendor")) or "")})
    _filament_index[key] = out
    return out


class FilamentChoiceError(Exception):
    def __init__(self, reason: str, fix: str = ""):
        super().__init__(reason)
        self.reason, self.fix = reason, fix


def choose_filament(store: ProfileStore, machine_name: str, *, ftype: str, tray_info_idx: str | None = None,
                    printer_label: str = "this printer") -> tuple[str, str]:
    """-> (filament preset name, how it was chosen). Bambu's own preset for the reel's code first (the tray reports
    ``tray_info_idx``, e.g. GFA00 = Bambu PLA Basic), else the Generic preset of the same material, else any compatible
    preset of that material. A material Bambu Studio has no preset for on this machine is refused, never substituted."""
    rows = filament_index(store, machine_name)
    want = norm_type(ftype)
    if tray_info_idx:
        exact = [r for r in rows if r["filament_id"] == tray_info_idx and (not want or r["type"] == want)]
        if exact:
            return sorted(exact, key=lambda r: len(r["name"]))[0]["name"], "bambu_preset"
    same = [r for r in rows if r["type"] == want]
    generic = [r for r in same if r["name"].lower().startswith("generic ")]
    if generic:
        return sorted(generic, key=lambda r: len(r["name"]))[0]["name"], "generic"
    if same:
        return sorted(same, key=lambda r: len(r["name"]))[0]["name"], "same_material"
    raise FilamentChoiceError(f"Bambu Studio has no {ftype or 'unknown'} profile for {printer_label}, so I cannot slice "
                              f"for that reel.", "Load a reel of a material Bambu Studio lists for this printer.")


def presets_for(store: ProfileStore, printer: Mapping[str, Any], engine: Mapping[str, Any]) -> dict[str, Any]:
    """``ProfileStore.presets_for``'s shape, from Bambu Studio's profiles, for the machine model the catalogue names."""
    model = str(engine.get("machine_model") or "")
    out = {"printer": printer.get("id") or printer.get("name") or "", "engine": ENGINE,
           "matched_models": [{"vendor": VENDOR, "model": model}], "machine": [], "process": [], "filament": []}
    out["machine"] = store.machines_of([(VENDOR, model)])
    names = {m["name"] for m in out["machine"]}
    for kind in ("process", "filament"):
        for name in store.vendor_index(VENDOR).lists[kind]:
            e = store._compat_entry(VENDOR, kind, name, names)
            if e and e["compatible"] == "yes":
                out[kind].append(e)
    return out


def _as_dict(p: Any) -> tuple[str, dict[str, Any]]:
    if isinstance(p, ResolvedPreset):
        return p.name, dict(p.settings)
    if isinstance(p, Mapping):
        return str(p.get("name") or "preset"), dict(p)
    raise ProfileError("A Bambu Studio preset must be a resolved preset or a settings mapping.")


def flatten_for_cli(kind: str, system_name: str, settings: dict[str, Any], machine_name: str) -> dict[str, Any]:
    """The recipe's shape: values flattened, ``from: User``, ``inherits`` = the system preset's name and, for process
    and filament, ``compatible_printers`` = the machine's system name."""
    d = {k: v for k, v in settings.items() if k not in ("include", "instantiation")}
    d.update({"type": kind, "name": f"{system_name} (PrinterPilot)", "inherits": system_name, "from": "User"})
    if kind != "machine":
        d["compatible_printers"] = [machine_name]
        d["compatible_printers_condition"] = ""
    return d


def _one(v: Any) -> str:
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def _value_like(v: Any, existing: Any) -> Any:
    if isinstance(v, (list, tuple)):
        return [_one(x) for x in v]
    if isinstance(existing, list) and existing:
        return [_one(v)] * len(existing)
    return _one(v)


def route_overrides(overrides: Mapping[str, Any], machine: dict[str, Any], process: dict[str, Any],
                    fils: list[dict[str, Any]], scopes: Mapping[str, str] | None = None) -> dict[str, str]:
    """Write each override into the preset that holds the key (process, then filaments, then machine). A key none
    holds goes where Bambu Studio files it (``PROCESS_KEYS``, else the Orca schema's scope, the two slicers sharing
    their key names); a key with no home is REFUSED in words rather than written where it would be ignored.
    -> {key: preset kind}."""
    routes: dict[str, str] = {}
    for key, val in overrides.items():
        if key in process:
            process[key] = _value_like(val, process[key])
            routes[key] = "process"
        elif any(key in f for f in fils):
            for f in fils:
                f[key] = _value_like(val, f.get(key, [val]))
            routes[key] = "filament"
        elif key in machine:
            machine[key] = _value_like(val, machine[key])
            routes[key] = "machine"
        else:
            scope = "process" if key in PROCESS_KEYS else (scopes or {}).get(key)
            if scope == "process":
                process[key] = _one(val) if not isinstance(val, (list, tuple)) else [_one(x) for x in val]
            elif scope == "filament":
                for f in fils:
                    f[key] = [_one(val)]
            elif scope == "machine":
                machine[key] = _one(val)
            else:
                raise ProfileError(f"Setting {key!r} is not one Bambu Studio can be given for this printer, so it would "
                                   "be ignored. Nothing was sliced.")
            routes[key] = scope
    return routes


@dataclass
class ToolChoice:
    """Which PrintTool a sliced filament goes on (0-based; the H3C's AMS 3H slot that feeds it)."""
    tool: int
    colour_hex: str | None = None


def nozzle_map_args(machine: Mapping[str, Any], tools: list[int]) -> list[str]:
    """The five CLI options that make Bambu Studio put filament i on tool ``tools[i]`` (``BambuStudio.cpp:7287-7340``).
    Refuses a tool the machine does not have."""
    count = int(_first(machine.get("extruder_max_nozzle_count")) or 1)
    vols = [str(x) for x in (machine.get("default_nozzle_volume_type") or [])] or ["Standard"] * count
    vols = (vols + [vols[-1]] * count)[:count]
    for t in tools:
        if not 0 <= t < count:
            raise ProfileError(f"Tool {t + 1} does not exist on this printer (it has {count}).")
    vol_ids = []
    for t in tools:
        vid = VOLUME_TYPES.get(vols[t].strip().lower())
        if vid is None:
            raise ProfileError(f"Tool {t + 1} has a nozzle type Bambu Studio did not name ({vols[t]}).")
        vol_ids.append(vid)
    return ["--filament-map-mode", "Nozzle Manual",
            "--filament-map", ",".join("1" for _ in tools),
            "--filament-nozzle-map", ",".join(str(t) for t in tools),
            "--filament-volume-map", ",".join(str(v) for v in vol_ids),
            "--extruder-nozzle-count", str(count),
            "--extruder-nozzle-volume-type", ",".join(vols)]


# ------------------------------------------------------------------------------ reading the project it made
_SI_FILAMENT = re.compile(rb"<filament\b([^>]*?)/?>")
_SI_OBJECT = re.compile(rb"<object\b([^>]*?)/?>")
_SI_META = re.compile(rb'<metadata\s+key="([^"]+)"\s+value="([^"]*)"')
_ATTR = re.compile(rb'(\w+)="([^"]*)"')


def read_slice_info(project: Path) -> dict[str, Any]:
    """The plate facts a Bambu printer reads: metadata, objects (``identify_id`` = what skip_objects sends), and the
    filaments with the tool (``group_id``) each was sliced for. Pure read."""
    with zipfile.ZipFile(project) as z:
        info = z.read("Metadata/slice_info.config")
        md5 = z.read("Metadata/plate_1.gcode.md5").decode().strip() if "Metadata/plate_1.gcode.md5" in z.namelist() else None
    meta = {k.decode(): v.decode() for k, v in _SI_META.findall(info)}
    objects = []
    for attrs in _SI_OBJECT.findall(info):
        a = {k.decode(): v.decode() for k, v in _ATTR.findall(attrs)}
        if "identify_id" in a:
            objects.append({"id": int(a["identify_id"]), "name": a.get("name") or a["identify_id"]})
    filaments = []
    for attrs in _SI_FILAMENT.findall(info):
        a = {k.decode(): v.decode() for k, v in _ATTR.findall(attrs)}
        try:
            fid = int(a["id"])
        except (KeyError, ValueError):
            continue
        try:
            tool = int(a["group_id"])
        except (KeyError, ValueError):
            tool = None
        filaments.append({"id": fid, "type": a.get("type") or None, "colour_hex": (a.get("color") or None),
                          "tray_info_idx": a.get("tray_info_idx") or None, "tool": tool,
                          "used_g": _f(a.get("used_g")), "used_m": _f(a.get("used_m"))})
    return {"meta": meta, "objects": objects, "filaments": filaments, "gcode_md5": md5}


def _f(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def patch_model_id(project: Path, model_id: str) -> bool:
    """Rewrite ``slice_info.config``'s ``printer_model_id`` to ``model_id`` (blank from the CLI, see the module note).
    Every other member is copied byte for byte. -> whether anything changed."""
    with zipfile.ZipFile(project) as z:
        info = z.read("Metadata/slice_info.config")
    new = re.sub(rb'(<metadata\s+key="printer_model_id"\s+value=")[^"]*(")',
                 lambda m: m.group(1) + model_id.encode() + m.group(2), info)
    if new == info:
        if b'key="printer_model_id"' in info:
            return False
        new = info.replace(b'<metadata key="index"', f'<metadata key="printer_model_id" value="{model_id}"/>\n'
                           f'    <metadata key="index"'.encode(), 1)
    tmp = project.with_suffix(".tmp")
    with zipfile.ZipFile(project) as src, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as dst:
        for item in src.infolist():
            data = new if item.filename == "Metadata/slice_info.config" else src.read(item.filename)
            dst.writestr(item, data)
    os.replace(tmp, project)
    return True


def gcode_config(gcode: Path, keys: set[str]) -> dict[str, str]:
    """``; key = value`` lines Bambu Studio writes into the G-code's config block, for the keys asked about."""
    out: dict[str, str] = {}
    pat = re.compile(rb"^; ([a-z0-9_]+) = (.*)$")
    with gcode.open("rb") as f:
        for line in f:
            if not line.startswith(b"; "):
                continue
            m = pat.match(line.rstrip(b"\r\n"))
            if m and m.group(1).decode() in keys and m.group(1).decode() not in out:
                out[m.group(1).decode()] = m.group(2).decode("utf-8", "replace").strip()
            if len(out) == len(keys):
                break
    return out


def _same_value(want: Any, got: str) -> bool:
    w = ",".join(_one(x) for x in want) if isinstance(want, (list, tuple)) else _one(want)
    parts_w, parts_g = [p.strip() for p in w.split(",")], [p.strip() for p in got.split(",")]
    if len(parts_w) == 1 and len(parts_g) > 1:
        parts_w = parts_w * len(parts_g)

    def n(x: str) -> Any:
        try:
            return float(x.rstrip("%"))
        except ValueError:
            return x
    return len(parts_w) == len(parts_g) and all(n(a) == n(b) for a, b in zip(parts_w, parts_g))


# ------------------------------------------------------------------------------ the slice
async def slice(*args: Any, workdir: Path | None = None, **kw: Any) -> runner.SliceResult:  # noqa: A001
    """Slice with Bambu Studio: ``_slice_once``, and again with a thicker prime tower while the tower comes out too thin for
    its height (``tower_shape.until_sturdy``). Same arguments, same promise: never raises for a failed slice."""
    work = Path(workdir) if workdir else runner.jobs_root() / uuid.uuid4().hex[:12]

    async def once(sturdier: prime_tower.Sturdier | None, n: int) -> runner.SliceResult:
        return await _slice_once(*args, workdir=work / f"sturdier-{n}" if n else work, sturdier=sturdier, **kw)
    res = await tower_shape.until_sturdy(once)
    res.workdir = str(work)
    return res


async def _slice_once(model_path: str | Path, machine: Any, process: Any, filament: Any,
                      overrides: Mapping[str, Any] | None = None, plate_opts: Mapping[str, Any] | None = None, *,
                      engine: Mapping[str, Any] | None = None, tools: list[int] | None = None,
                      colours: list[str | None] | None = None, store: ProfileStore | None = None,
                      workdir: Path | None = None, timeout_s: float = DEFAULT_TIMEOUT_S, on_progress: runner.ProgressCb | None = None,
                      install: Install | None = None, scopes: Mapping[str, str] | None = None,
                      settings_probe: bool = False, filament_ids: int | None = None,
                      guard: "heavy_guard.HeavyGuard | None" = None, sturdier: prime_tower.Sturdier | None = None,
                      **_ignored: Any) -> runner.SliceResult:
    """Slice with Bambu Studio. Same contract as ``runner.slice``: never raises for a failed slice. ``tools[i]`` is the
    PrintTool (0-based) filament i must print on; given, the CLI is told so (Nozzle Manual), absent it chooses.
    ``filament_ids``: the filament a loose model (STL, OBJ, STEP) prints in, 1 when not given. ``guard``: one heavy slice
    at a time, stopped before memory runs out (heavy_guard.py); colour-mixing jobs pass it.
    ``colours[i]`` is the colour written for filament i (the loaded reel's). The result's ``gcode_path`` is the plate's
    plain G-code (what every other part of the hub reads) and ``project_path`` the ``.gcode.3mf`` the printer prints."""
    t0 = time.monotonic()
    engine = dict(engine or {})
    overrides = dict(overrides or {})
    plate_opts = dict(plate_opts or {})
    model = Path(model_path)
    work = Path(workdir) if workdir else runner.jobs_root() / uuid.uuid4().hex[:12]
    res = runner.SliceResult(ok=False, workdir=str(work))
    res.engine = ENGINE

    async def emit(stage: str, pct: float | None = None, msg: str = "") -> None:
        if on_progress is not None:
            r = on_progress(runner.Progress(stage, pct, msg, time.monotonic() - t0, "runner"))
            if asyncio.iscoroutine(r):
                await r

    def fail(kind: str, message: str, **kw: Any) -> runner.SliceResult:
        res.error = runner.SliceError(kind=kind, message=message.replace("OrcaSlicer", "Bambu Studio"), **kw)
        res.duration_s = time.monotonic() - t0
        return res

    await emit("preparing", 0, "slicing again with a sturdier prime tower" if sturdier else "checking inputs")
    try:
        install = install or await asyncio.to_thread(find_install)
    except BambuStudioMissing as e:
        return fail("binary_missing", f"{e.reason} {e.fix}".strip())
    store = store or store_for(install)
    if not model.is_file():
        return fail("bad_input", f"The model file {model} does not exist.")
    if model.suffix.lower() not in MODEL_EXTS:
        return fail("bad_input", f"{model.suffix or 'That file'} is not a model type Bambu Studio slices.")
    if ";" in str(model):
        return fail("bad_input", "The model path contains ';', which Bambu Studio's command line cannot carry.")
    unknown_plate = set(plate_opts) - {"plate", "arrange", "orient"}
    if unknown_plate:
        return fail("bad_input", "These plate options are not available when slicing with Bambu Studio yet: "
                    + ", ".join(sorted(unknown_plate)) + ".")
    try:
        m_name, m = _as_dict(machine)
        p_name, p = _as_dict(process)
        fl = list(filament) if isinstance(filament, (list, tuple)) else [filament]
        fs = [_as_dict(f) for f in fl]
    except ProfileError as e:
        return fail("profile_error", e.reason)
    if tools is not None and len(tools) != len(fs):
        return fail("bad_input", f"{len(fs)} filaments but {len(tools)} tool choices were given; each filament needs one.")
    notes: list[str] = []
    # THE PLATE IS ALWAYS NAMED (module note): the customer's, else the printer's default, never the CLI's Cool Plate.
    plate = str(overrides.get(PLATE_KEY) or p.get(PLATE_KEY) or engine.get("default_plate") or "Textured PEI Plate")
    banned = [x.strip().lower() for x in str(engine.get("not_supported_plates") or "").split(";") if x.strip()]
    if plate.lower() in banned:
        return fail("bad_input", f"This printer does not support the {plate}. Choose another build plate.")
    overrides[PLATE_KEY] = plate
    # NO BRIM unless asked (the cost is hand-trimming).
    overrides.setdefault("brim_type", "no_brim")
    asked = {k: v for k, v in overrides.items()}
    fdicts = [d for _n, d in fs]
    try:
        routes = route_overrides(overrides, m, p, fdicts, scopes)
    except ProfileError as e:
        return fail("profile_error", e.reason)
    for i, d in enumerate(fdicts):
        if colours and i < len(colours) and colours[i]:
            d["filament_colour"] = [str(colours[i])]
    pdir, outdir, ddir = work / "presets", work / "out", paths.data_dir() / "slicer" / "bambu-data"
    try:
        for d in (pdir, outdir, ddir):
            d.mkdir(parents=True, exist_ok=True)
        mf = pdir / "machine.json"
        mf.write_text(json.dumps(flatten_for_cli("machine", m_name, m, m_name)), encoding="utf-8")
        pf = pdir / "process.json"
        pf.write_text(json.dumps(flatten_for_cli("process", p_name, p, m_name)), encoding="utf-8")
        ffs = []
        for i, (n, d) in enumerate(fs):
            f = pdir / f"filament{i + 1}.json"
            f.write_text(json.dumps(flatten_for_cli("filament", n, d, m_name)), encoding="utf-8")
            ffs.append(f)
        # A project that does not name its presets crashes Bambu Studio (project_repair.complete_ids): a copy that does.
        project_in = await asyncio.to_thread(project_repair.complete_ids, model, work / f"{model.stem}-named.3mf",
                                             mf, pf, ffs) or model
        # THE PRIME TOWER (prime_tower.py): where it stands, and preset names that differ, or it is silently dropped.
        arrange = bool(plate_opts.get("arrange", True))
        tower = await asyncio.to_thread(
            prime_tower.prepare, project_in, mf, pf, ffs, arrange=arrange, asked=set(routes), sturdier=sturdier, studio=True,
            bed_name=f"the {_first(m.get('printer_model')) or 'printer'}")
    except (OSError, ValueError) as e:
        return fail("workdir_error", f"Could not write the working files under {work}: {e}")
    if tower.plan.refusal:
        return fail(prime_tower.NO_ROOM, tower.plan.refusal)
    notes.extend(tower.plan.notes)
    multi = len(fs) > 1
    project_name = f"{re.sub(r'[^A-Za-z0-9._-]+', '_', model.stem)[:60] or 'plate'}.gcode.3mf"
    plate_no = int(plate_opts.get("plate") or 1)
    cmd = [str(install.binary), "--datadir", str(ddir), "--debug", "2",
           "--load-settings", f"{mf};{pf}", "--load-filaments", ";".join(str(f) for f in ffs)]
    if model.suffix.lower() != ".3mf":
        # Which filament the loose model prints in: the first, or a mixed slot (colour mixing, measured: an STL given
        # `--load-filament-ids 6` with slot 6 mixed prints every layer alternately on its components).
        cmd += ["--load-filament-ids", str(filament_ids or 1)]
    if multi:
        cmd.append("--allow-multicolor-oneplate")
    cmd += tower.args
    cmd += ["--arrange", "1" if arrange else "0",
            # never with multi-colour: 2.09 drops the per-object filament when it orients (module note)
            "--orient", "1" if (plate_opts.get("orient") and not multi) else "0",
            "--slice", str(plate_no), "--outputdir", str(outdir), "--export-3mf", project_name]
    if plate_opts.get("orient") and multi:
        notes.append("The model was not turned to its best side, because Bambu Studio 2.09 loses the colours when it "
                     "does that on a multi-colour plate.")
    if tools is not None:
        try:
            cmd += nozzle_map_args(m, tools)
        except ProfileError as e:
            return fail("profile_error", e.reason)
    cmd.append(str(tower.model))
    try:
        runner.check_orca_paths_absolute([c for c in cmd if c != "--export-3mf" and c != project_name])
    except runner.RelativeOrcaPathError as e:
        return fail("relative_path", str(e).replace("OrcaSlicer", "Bambu Studio"))
    res.command = cmd
    out_b = b""
    proc = None

    async def waiting(msg: str) -> None:
        await emit("waiting", None, msg)

    try:
        async with (guard.hold(waiting) if guard is not None else contextlib.nullcontext()):
            await emit("slicing", None, "starting Bambu Studio")
            try:
                proc = await hostos.spawn(*cmd, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                                          stderr=asyncio.subprocess.STDOUT, cwd=str(work))
                # A HEAVY SLICE IS WATCHED (heavy_guard.py): stopped, whole process group, before memory runs out.
                comm = asyncio.ensure_future(proc.communicate())
                watcher = asyncio.ensure_future(guard.watch()) if guard is not None else None
                try:
                    done, _ = await asyncio.wait({comm, *([watcher] if watcher else [])}, timeout=timeout_s,
                                                 return_when=asyncio.FIRST_COMPLETED)
                    if comm in done:
                        out_b, _ = comm.result()
                    else:
                        await runner._terminate(proc, proc.pid)
                        comm.cancel()
                        for f in (project_name, f"plate_{plate_no}.gcode"):
                            (outdir / f).unlink(missing_ok=True)
                        if watcher is not None and watcher in done:
                            stop = watcher.result()
                            return fail(stop.kind, f"{stop.reason} {stop.fix}".strip())
                        return fail("timeout", f"The slice did not finish within {int(timeout_s)} s and was stopped.")
                finally:
                    if watcher is not None:
                        watcher.cancel()
                    if not comm.done():
                        comm.cancel()
            except asyncio.CancelledError:
                if proc is not None and proc.returncode is None:
                    await runner._terminate(proc, proc.pid)
                raise
            except OSError as e:
                return fail("spawn_error", f"Bambu Studio could not be started: {e}")
            finally:
                if proc is not None:
                    hostos.release(proc)
    except heavy_guard.GuardRefused as e:
        return fail(e.kind, f"{e.reason} {e.fix}".strip())
    text = runner._tail(out_b or b"", 64 * 1024)
    res.exit_code = proc.returncode
    project = outdir / project_name
    result_json: dict[str, Any] = {}
    try:
        result_json = json.loads((outdir / "result.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    if proc.returncode != 0 or not project.is_file():
        why = str(result_json.get("error_string") or "").strip()
        said = prime_tower.refused_by_slicer("\n".join((why, text)))
        if proc.returncode and said:
            return fail("prime_tower_refused", prime_tower.SLICER_REFUSED, exit_code=proc.returncode, stdout=text,
                        recognised=said)
        return fail("nonzero_exit" if proc.returncode else "no_output",
                    f"Bambu Studio did not slice this (exit code {proc.returncode})"
                    + (f": {why}" if why and why != "Success." else ". Its output is attached."),
                    exit_code=proc.returncode, stdout=text)
    await emit("collecting", None, "reading the result")
    gcode = outdir / f"plate_{plate_no}.gcode"
    try:
        with zipfile.ZipFile(project) as z:
            member = f"Metadata/plate_{plate_no}.gcode"
            if member not in z.namelist():
                return fail("no_output", f"Bambu Studio's project has no {member}. This is NOT a successful slice.")
            with z.open(member) as src, gcode.open("wb") as dst:
                shutil.copyfileobj(src, dst, 1 << 20)
        if engine.get("model_id"):
            patch_model_id(project, str(engine["model_id"]))
        info = read_slice_info(project)
    except (OSError, zipfile.BadZipFile, KeyError) as e:
        return fail("no_output", f"Bambu Studio's project could not be read: {e}")
    # ONE FOOTPRINT FOR N COPIES. Copies made as build items of ONE object (adapt/copies.py does exactly that) come
    # out of Bambu Studio with one `bbox_objects` entry for the whole set, and then Handy offers no skip. Each listed
    # object gets its own footprint from its own G-code label; a file whose list and labels disagree is left as it is
    # and says so.
    from ..drivers import bambu_3mf
    try:
        fixed = await asyncio.to_thread(bambu_3mf.repair_plate_json, project, plate_no)
    except bambu_3mf.ObjectMapError as e:
        notes.append(e.reason)
    except (OSError, zipfile.BadZipFile, ValueError, KeyError) as e:
        notes.append(f"PrinterPilot could not check this plate's object map ({e}), so skipping a single object "
                     "may not be offered for it.")
    else:
        if fixed:
            notes.append(f"Bambu Studio wrote one plate-map footprint for {fixed} objects; PrinterPilot gave each "
                         "its own, so any one of them can be skipped.")
    # THE 50 C FLOOR, ON THE FILE ITSELF, stricter than Orca's path: no stated bed temperature is a refusal too.
    reading = await asyncio.to_thread(bed_floor.read_file, project)
    cold = bed_floor.refusal(reading, "This slice")
    if cold is None and reading.print_bed_c is None:
        cold = ("This slice does not say what temperature the bed is heated to, so PrinterPilot cannot show it is at "
                "least 50°C.", "Slice it again with a build plate chosen.")
    if settings_probe or cold is not None:
        for f in (project, gcode):
            f.unlink(missing_ok=True)
        if cold is not None:
            return fail("bed_too_cold", f"{cold[0]} Nothing was kept. {cold[1]}", exit_code=0)
        res.ok, res.duration_s = True, time.monotonic() - t0
        return res
    # NO TOWER TOO THIN FOR ITS HEIGHT (tower_shape.py); `slice` then makes it again with a thicker one.
    if multi:
        res.tower = await asyncio.to_thread(tower_shape.measure, gcode)
        if res.tower is not None and res.tower.too_thin:
            for f in (project, gcode):
                f.unlink(missing_ok=True)
            return fail(tower_shape.TOO_THIN, f"{tower_shape.sentence(res.tower)}.", exit_code=0)
    if tower.plan.expected and await asyncio.to_thread(prime_tower.missing_from, gcode):
        notes.append(prime_tower.MISSING)
    metrics = runner.parse_gcode_metrics(gcode)
    for k, v in metrics.items():
        setattr(res, k, v)
    plates = result_json.get("sliced_plates") or []
    if res.predicted_time_s is None and plates:
        try:
            res.predicted_time_s = int(float(info["meta"].get("prediction") or 0)) or None
        except ValueError:
            pass
    if res.filament_g is None:
        try:
            res.filament_g = round(float(info["meta"].get("weight") or 0), 2) or None
        except ValueError:
            pass
    res.gcode_path, res.project_path = str(gcode), str(project)
    res.filaments = info["filaments"]
    res.warnings = notes
    # did each asked-for setting take? Read back from the config block Bambu Studio writes into the G-code.
    effects = await asyncio.to_thread(gcode_config, gcode, set(asked))
    for k, v in asked.items():
        got = effects.get(k)
        applied = got is not None and _same_value(v, got)
        res.override_effects[k] = {"requested": v, "resolved": got, "applied": applied, "preset": routes.get(k)}
        if not applied:
            res.warnings.append(f"Override {k}={v!r} did not take effect: Bambu Studio used {got!r}.")
    if tools is not None:
        # BY FILAMENT ID, not by position: slice_info lists only the filaments the plate USES (a mixed slice of filaments
        # 2 and 3 lists ids 2 and 3), so the n-th listed filament is not filament n. Measured.
        for f in info["filaments"]:
            i, got = f["id"] - 1, f.get("tool")
            if got is not None and 0 <= i < len(tools) and got != tools[i]:
                return fail("tool_map_ignored", f"Bambu Studio put filament {i + 1} on PrintTool {got + 1}, not "
                            f"PrintTool {tools[i] + 1} as chosen. Nothing was kept.")
    # SKIP-OBJECT LABELS. Bambu turns them on for 2..64 objects and off for one; only a labelled plate can be skipped.
    objs = info["objects"]
    enabled = str(info["meta"].get("label_object_enabled") or "").lower() == "true"
    res.object_labels = {"engine": ENGINE, "label_object_enabled": enabled, "objects": objs,
                         "skippable": enabled and 1 < len(objs) <= 64}
    if 1 < len(objs) <= 64 and not enabled:
        res.warnings.append("Bambu Studio did not label the objects on this plate, so one object cannot be skipped "
                            "mid-print.")
    res.ok = True
    res.duration_s = time.monotonic() - t0
    await emit("done", 100.0, "finished")
    return res


def md5_of(path: Path) -> str:
    h = hashlib.md5()  # noqa: S324 -- Bambu's own file checksum, not security
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest().upper()
