"""Drive the OrcaSlicer command line as a separate, unmodified child process.

Measured facts this module is built on (Orca 2.4.2):

* There is no per-key override flag. Settings go in as JSON files via ``--load-settings "machine;process"``
  and ``--load-filaments``.
* The CLI does NOT resolve ``inherits`` for those files, and rejects a file with no ``"from"`` ("from ...
  unsupported", exit 251). Handed a leaf preset that still has ``inherits``, it exits 0 and slices with the
  parents' values silently missing (a leaf whose own file lacks ``compatible_printers`` instead exits 239,
  "process not compatible with printer"; re-measured against the real 2.4.2 and the real Snapmaker U1 presets:
  ``gcode_flavor`` came out ``marlin`` instead of ``klipper``, ``outer_wall_speed`` 60 instead of 200, infill 20%
  instead of 15%; no error anywhere). So every preset is handed over FLATTENED (``profiles.ProfileStore`` does
  that), carrying ``"from": "system"``. Overrides are applied by writing our OWN temporary copy of whichever
  preset already holds the key; no one's source file is edited and nothing is written into the Orca app bundle or
  the user's Orca data directory (``--datadir`` points at a hub-owned directory).
* A setting present in a ``--load-settings`` / ``--load-filaments`` file OUTRANKS the same setting embedded in the
  3MF's ``Metadata/project_settings.config``, key by key; a key the CLI files do not carry keeps the 3MF's value
  (measured: a real SV08 Max 3MF with infill 10% sliced at 15% under the flattened U1 process, and at 10% under a
  process file that did not mention infill). Because we flatten, the presets carry nearly every key, so the 3MF's
  embedded values lose almost everywhere. Per-OBJECT settings in ``model_settings.config`` outrank both.
* The CLI refuses a 3MF saved by a slicer newer than itself with exit 232 and NOTHING on stdout/stderr; the reason
  is only in the log. See ``VERSION_RE`` and ``adapt.rewrite.stamp_orca_version``.
* Failure is normally silent: a non-zero exit and little or no text. We attach every byte we captured (stdout,
  stderr, ``--logfile``) to a typed ``SliceError`` and NEVER invent a reason. Only text Orca actually printed is
  ever interpreted, and the raw text always travels with the interpretation.
* ``--pipe`` takes a named pipe. In our one headless measurement Orca opened it and wrote nothing, so progress
  is: whatever arrives on the pipe or stdout, plus honest stage/elapsed heartbeats from this module.
"""
from __future__ import annotations

import asyncio
import errno
import json
import logging
import os
import re
import shutil
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from typing import Any, Awaitable, Callable, Mapping

from .. import bed_floor, hostos, paths
from . import object_labels, orca_choice, orca_install, orca_version, plate_transform, plates, prime_tower, project_repair, vendor_tuning
from . import skippable_tower, tower_shape
from .profiles import KINDS, ProfileError, ProfileStore, ResolvedPreset, apply_renames

log = logging.getLogger(__name__)

#: The Orca the hub slices with when nothing else is said: OrcaSlicer 2.5.1 (orca_choice.py). While the way-back flag
#: ``orca_use_2_4_2`` is set, ``orca_binary()`` answers 2.4.2's instead; this constant is the normal one.
DEFAULT_ORCA = orca_choice.CURRENT.binary
DEFAULT_TIMEOUT_S = 900.0
KILL_GRACE_S = 2.0
MAX_CAPTURE = 256 * 1024            # bytes of each stream kept; the TAIL is the useful part
#: Orca's bare flag (it takes NO value: "--allow-newer-file 1" makes Orca read "1" as a model file). Without it the CLI refuses any
#: 3MF saved by a slicer newer than itself with exit 232 (Bambu Studio 2.9 files, against OrcaSlicer 2.5.1). It lifts that
#: check and nothing else: a newer file's other differences are repaired by ``project_repair`` before Orca sees the file.
ALLOW_NEWER_FILE = "--allow-newer-file"
MODEL_EXTS = (".stl", ".3mf", ".obj", ".amf", ".step", ".stp")

CONFLICT_RE = re.compile(r"gcode path conflicts? found|found slicing result conflict", re.I)
INCOMPATIBLE_RE = re.compile(r"process not compatible with printer", re.I)
UNKNOWN_FORMAT_RE = re.compile(r"Unknown file format", re.I)
BAD_FROM_RE = re.compile(r"'s from .*unsupported", re.I)
VERSION_RE = re.compile(r"Version Check: File Version (\S+) not supported by current cli version (\S+)", re.I)
# Orca validates values itself and says so on stderr (exit 238 for a value outside its own bounds, e.g.
# "Param values in 3mf/config error: \nlayer_height: invalid value -1.000000"; exit 205 for a combination it
# rejects, e.g. "got error when validate: Too small line width"). Measured on 2.4.2.
INVALID_RE = re.compile(r"Param values in 3mf/config error:[ \t]*\r?\n[^\n]+|got error when validate: [^\n]+")
PCT_RE = re.compile(r"(\d{1,3}(?:\.\d+)?)\s*%")


def orca_binary() -> str:
    env = os.environ.get("PRINTERPILOT_ORCA_BIN")
    if env:
        return env
    if orca_install.on_windows():                 # slice W3: the Program Files / per-user / registry search
        return orca_install.default_windows_binary()
    return orca_choice.active().binary


def orca_datadir() -> Path:
    """Orca's ``--datadir``, one per OrcaSlicer version (orca_choice.py): 2.5.1 writes preset caches into the folder it is
    given, and 2.4.2 must never be handed a folder 2.5 has written into. 2.4.2's is the ``orca-data`` it always used."""
    return orca_choice.active().datadir()


def jobs_root() -> Path:
    return paths.data_dir() / "slicer" / "jobs"


def probe_cube() -> Path:
    """A 20 mm cube as a binary STL, written once under the hub's own data directory. It is the model for the check
    run that asks Orca what it uses for every setting (`SlicerService.defaults_for`): the geometry is irrelevant, it
    only has to be something Orca will slice."""
    import struct
    p = paths.data_dir() / "slicer" / "probe-cube.stl"
    if p.is_file() and p.stat().st_size == 84 + 12 * 50:
        return p
    s = 20.0
    v = [(0, 0, 0), (s, 0, 0), (s, s, 0), (0, s, 0), (0, 0, s), (s, 0, s), (s, s, s), (0, s, s)]
    faces = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5),
             (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    data = bytearray(80) + struct.pack("<I", len(faces))
    for a, b, c in faces:
        data += struct.pack("<12fH", 0, 0, 0, *v[a], *v[b], *v[c], 0)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_bytes(bytes(data))
    os.replace(tmp, p)
    return p


# ------------------------------------------------------------------------------ result types
@dataclass
class SliceError:
    """Why a slice did not produce usable G-code. ``kind`` is ours; ``raw`` is Orca's, verbatim."""
    kind: str
    message: str
    exit_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    log: str = ""
    recognised: str | None = None     # a message Orca itself printed that we matched; None = nothing recognised

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "message": self.message, "exit_code": self.exit_code,
                "recognised": self.recognised, "stdout": self.stdout, "stderr": self.stderr, "log": self.log}


@dataclass
class Progress:
    stage: str                  # preparing | slicing | collecting | done | failed
    percent: float | None = None
    message: str = ""
    elapsed_s: float = 0.0
    source: str = "runner"      # runner | pipe | stdout

    def to_dict(self) -> dict[str, Any]:
        return {"stage": self.stage, "percent": self.percent, "message": self.message,
                "elapsed_s": round(self.elapsed_s, 1), "source": self.source}


@dataclass
class SliceResult:
    ok: bool
    error: SliceError | None = None
    gcode_path: str | None = None
    resolved_settings: dict[str, Any] = field(default_factory=dict)
    predicted_time_s: int | None = None
    filament_g: float | None = None
    grams_per_filament: list[float] | None = None
    filament_mm: float | None = None
    filament_cost: float | None = None
    layer_count: int | None = None
    object_height_mm: float | None = None
    warnings: list[str] = field(default_factory=list)
    # How many build plates Orca actually wrote. 1 for an ordinary file. The CALLER decides what
    # to do about more than one: this is a count, not a verdict, because slicing a chosen plate
    # out of a multi-plate project is a legitimate thing to ask for. The adapt engine refuses
    # when nobody chose (see `AdaptEngine`), rather than quietly reporting plate 1 as the answer.
    plate_count: int = 1
    override_effects: dict[str, dict[str, Any]] = field(default_factory=dict)   # key -> {requested, resolved, applied}
    # What the finished file carries for skip-object (object_labels.LabelCheck.to_dict), or None if it was not read.
    object_labels: dict[str, Any] | None = None
    # The prime tower as it was really sliced (tower_shape.Shape), None when there is none; and whether it can be skipped.
    tower: Any = None
    tower_skippable: bool = False
    workdir: str | None = None
    # Which slicer made this: "orca", or "bambu_studio" (bambu_cli.py). A Bambu Studio slice also carries the project the
    # printer prints (`project_path`, a .gcode.3mf) and the filaments it was sliced with, each with the tool it is on.
    engine: str = "orca"
    project_path: str | None = None
    filaments: list[dict[str, Any]] | None = None
    command: list[str] = field(default_factory=list)
    exit_code: int | None = None
    duration_s: float = 0.0

    def to_dict(self, include_settings: bool = False) -> dict[str, Any]:
        d = {"ok": self.ok, "error": self.error.to_dict() if self.error else None, "gcode_path": self.gcode_path,
             "predicted_time_s": self.predicted_time_s, "filament_g": self.filament_g,
             "grams_per_filament": self.grams_per_filament,
             "filament_mm": self.filament_mm, "filament_cost": self.filament_cost,
             "layer_count": self.layer_count, "object_height_mm": self.object_height_mm,
             "warnings": list(self.warnings), "plate_count": self.plate_count,
             "override_effects": self.override_effects, "object_labels": self.object_labels,
             "tower": {**self.tower.to_dict(), "skippable": self.tower_skippable} if self.tower else None,
             "exit_code": self.exit_code, "duration_s": round(self.duration_s, 2),
             "resolved_setting_count": len(self.resolved_settings)}
        if self.engine != "orca":
            d.update(engine=self.engine, project_path=self.project_path, filaments=self.filaments)
        if include_settings:
            d["resolved_settings"] = self.resolved_settings
        return d


ProgressCb = Callable[[Progress], "Awaitable[None] | None"]


# ------------------------------------------------------------------------------ gcode metrics
def parse_time_s(text: str) -> int | None:
    """'1d 2h 3m 4s' / '15m 22s' / '45s' -> seconds."""
    parts = re.findall(r"(\d+)\s*([dhms])", text)
    if not parts:
        return None
    mult = {"d": 86400, "h": 3600, "m": 60, "s": 1}
    return sum(int(n) * mult[u] for n, u in parts)


def _floats(s: str) -> list[float]:
    return [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", s)]


def size_hint(gcode: Path) -> str:
    """"12.3 MB written" — so a truncation message says how far it got."""
    try:
        return f"{gcode.stat().st_size / 1_000_000:.1f} MB written"
    except OSError:
        return "size unknown"


# Markers Orca writes only AFTER the last layer. Their presence proves it
# reached the end of the file; their total absence is how a truncated write
# (full disk, SIGKILL, crash mid-print) is told apart from a complete file that
# merely omits a value. See `reached_footer` below and the truncation check in
# `slice`.
FOOTER_MARKERS = (
    "; CONFIG_BLOCK_END",
    "; total layers count",
    "; filament used",
    "; total filament used",
    "; estimated printing time",
)


def reached_footer(gcode: Path) -> bool:
    """Did Orca get as far as writing ANY end-of-file marker?

    This is deliberately separate from "are the numbers present". A complete
    file can lack a time estimate (some flavours omit it) and that is a warning,
    not a failure. A file with no footer marker at all never finished being
    written, and that IS a failure — the distinction the first version of the
    truncation guard got wrong by treating a missing time estimate as proof of
    truncation.
    """
    size = gcode.stat().st_size
    with gcode.open("rb") as f:
        f.seek(max(0, size - 65536))
        tail = f.read().decode("utf-8", "replace")
    return any(m in tail for m in FOOTER_MARKERS)


#: Orca's per-filament grams line ("; filament used [g] = 96.03, 21.87"), one value per filament in slice order. The ONE
#: definition: `compare.measure` reads the same line through this.
GRAMS_PER_FILAMENT = re.compile(r"^; filament used \[g\]\s*=\s*(.+)$", re.M)


def parse_gcode_metrics(gcode: Path) -> dict[str, Any]:
    """Read the numbers Orca writes into its G-code (header + footer). Missing values stay None: we never guess."""
    out: dict[str, Any] = {"predicted_time_s": None, "filament_g": None, "filament_mm": None, "filament_cost": None,
                           "layer_count": None, "object_height_mm": None, "filament_mm_per_filament": None,
                           "grams_per_filament": None}
    size = gcode.stat().st_size
    with gcode.open("rb") as f:
        head = f.read(8192).decode("utf-8", "replace")
        f.seek(max(0, size - 65536))
        tail = f.read().decode("utf-8", "replace")
    m = re.search(r"^; max_z_height:\s*([\d.]+)", head, re.M)
    if m:
        out["object_height_mm"] = float(m.group(1))
    m = re.search(r"^; total layer number:\s*(\d+)", head, re.M)
    if m:
        out["layer_count"] = int(m.group(1))
    m = re.search(r"^; total layers count\s*=\s*(\d+)", tail, re.M)
    if m:
        out["layer_count"] = int(m.group(1))
    m = re.search(r"^; filament used \[mm\]\s*=\s*(.+)$", tail, re.M)
    if m:
        # A multi-filament file writes ONE LENGTH PER FILAMENT here ("74218.50, 3890.88" on a real U1 job). The
        # sum is what most callers want, but the parts are kept too: the pre-flight filament check hands them
        # to `filament.fit(need_mm_per_tool=...)`, and summing them first would charge a whole two-colour
        # print to whichever reel happened to be asked about.
        parts = _floats(m.group(1))
        out["filament_mm"] = round(sum(parts), 2)
        out["filament_mm_per_filament"] = [round(p, 2) for p in parts] or None
    m = re.search(r"^; total filament used \[g\]\s*=\s*([\d.]+)", tail, re.M) or \
        re.search(r"^; filament used \[g\]\s*=\s*(.+)$", tail, re.M)
    if m:
        out["filament_g"] = round(sum(_floats(m.group(1))), 2)
    # Grams for EACH filament, so a multi-colour preview can say "96 g red · 22 g white" (redesign, both apps).
    g = GRAMS_PER_FILAMENT.search(tail)
    if g:
        out["grams_per_filament"] = [round(x, 2) for x in _floats(g.group(1))] or None
    m = re.search(r"^; total filament cost\s*=\s*([\d.]+)", tail, re.M) or \
        re.search(r"^; filament cost\s*=\s*(.+)$", tail, re.M)
    if m:
        out["filament_cost"] = round(sum(_floats(m.group(1))), 2)
    m = re.search(r"^; estimated printing time \(normal mode\)\s*=\s*(.+)$", tail, re.M)
    if m:
        out["predicted_time_s"] = parse_time_s(m.group(1))
    else:
        # BAMBU-FLAVOURED G-CODE writes no footer time at all (measured, real 2.4.2, Bambu Lab A1): the only
        # estimate is one HEADER line, "; model printing time: 15m 23s; total estimated time: 21m 38s". The TOTAL is
        # the one a Bambu printer shows (it includes preparation); "model printing time" is printing alone. Every
        # other vendor sampled (Snapmaker, Sovol, Creality, Prusa, Anycubic, Elegoo, Qidi, Voron) writes the footer
        # form above, so this is a fallback and not a replacement. Likewise the cost line is "; filament cost =
        # 0.14" there, with no "total".
        m = re.search(r"^; model printing time:[^\n]*?total estimated time:\s*([^\n]+)$", head, re.M)
        if m:
            out["predicted_time_s"] = parse_time_s(m.group(1))
    return out


# ------------------------------------------------------------------------------ presets and overrides
def _as_settings(preset: Any, kind: str, store: ProfileStore) -> tuple[str, dict[str, Any]]:
    if isinstance(preset, ResolvedPreset):
        return preset.name, dict(preset.settings)
    if isinstance(preset, Mapping):
        d = dict(preset)
        return str(d.get("name") or f"pp-{kind}"), d
    if isinstance(preset, (str, Path)):
        p = store.resolve_file(Path(preset), kind)
        return p.name, dict(p.settings)
    raise ProfileError(f"A {kind} preset must be a resolved preset, a settings mapping or a file path.")


def _first_val(v: Any) -> Any:
    return v[0] if isinstance(v, list) and v else v


def norm_value(v: Any, existing: Any = None) -> Any:
    """Orca's JSON stores every scalar as a string and per-extruder values as lists of strings. A scalar override
    over a list-valued setting is broadcast to the list's length (e.g. one temperature for every extruder)."""
    def one(x: Any) -> str:
        if isinstance(x, bool):
            return "1" if x else "0"
        if isinstance(x, float) and x.is_integer():
            return str(int(x))
        return str(x)
    if isinstance(v, (list, tuple)):
        return [one(x) for x in v]
    if isinstance(existing, list) and existing:
        return [one(v)] * len(existing)
    return one(v)


def _same(a: Any, b: Any) -> bool:
    def num(x: Any):
        try:
            return float(str(x).rstrip("%"))
        except ValueError:
            return None
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    if isinstance(a, list) != isinstance(b, list):
        return False
    na, nb = num(a), num(b)
    return (na == nb) if na is not None and nb is not None else str(a) == str(b)


def mixed_nozzle_bridge_width(machine: Mapping[str, Any], process: Mapping[str, Any]) -> str | None:
    """The bridge line width (mm, as Orca writes it) to pin when the machine's nozzles differ, else None. Run on 2.4.2
    with the real `Snapmaker U1 (0.4+0.6 nozzle)`: unset and `100%` were refused (exit 238); absolute 0.4, 0.38 and 0 each
    sliced when I tried them. Only 0.4, the value this function returns, is pinned by a test. An explicit absolute
    value already within the smallest nozzle is left alone.

    WHY THE SMALLEST NOZZLE: it is the conservative choice (a bridge no wider than any nozzle that might lay it) and almost
    certainly right, but it is a REASONED choice, not a measured one: nobody has printed the mixed profile. Measured only that
    Orca accepts it. At profile defaults no other width key conflicts (the mixed slice succeeds with only this one pinned).

    NOT SPECIALLY HANDLED: a width the CUSTOMER sets as a percentage on some other key, on a machine with mixed nozzles, is
    not clamped here. If Orca refuses it, the generic `invalid_setting` handling is what the customer sees (see
    `classify_failure`, and AdaptEngine, which now puts the setting's name in the sentence)."""
    try:
        nozzles = [float(x) for x in (machine.get("nozzle_diameter") or [])]
    except (TypeError, ValueError):
        return None
    if len(set(nozzles)) < 2:
        return None
    smallest = min(nozzles)
    cur = process.get("bridge_line_width")
    cur = cur[0] if isinstance(cur, list) and cur else cur
    try:
        if cur is not None and not str(cur).strip().endswith("%") and 0 <= float(cur) <= smallest + 1e-9:
            return None
    except ValueError:
        pass
    return f"{smallest:g}"


def nil_missing_filament_overrides(machine: Mapping[str, Any], filaments: list[dict[str, Any]]) -> list[str]:
    """Write ``"nil"`` ("use the printer's own value") into every filament file that lacks a filament override of a
    printer setting (``filament_<key>`` where the machine holds a per-extruder ``<key>``, e.g.
    ``filament_retract_length_toolchange`` over ``retract_length_toolchange``) that another filament of the slice holds.
    Returns the keys filled.

    WHY (measured, real OrcaSlicer 2.5.1, U1, two cubes on extruders 1 and 2): the command line fills a key missing from
    filament N's file with FILAMENT 1's value, not the printer's. Snapmaker PLA Silk @U1 carries
    ``filament_retract_length_toolchange`` 5 and Snapmaker PLA @U1 carries none, so [Silk, PLA] retracted 5 mm leaving
    the PLA head instead of the printer's 10 mm (``--export-settings``: 5,5,5,5; G-code: 5 mm at every tool change),
    while [PLA, Silk] gave the PLA 10. With an explicit ``nil`` the PLA head gets its 10 mm whichever order. Only these
    printer-override keys are filled: for them ``nil`` is the value the preset means, for any other key it is not."""
    if len(filaments) < 2:
        return []
    keys = {k for f in filaments for k in f
            if k.startswith("filament_") and isinstance(machine.get(k[len("filament_"):]), list)}
    filled = set()
    for f in filaments:
        variants = f.get("filament_extruder_variant")
        n = len(variants) if isinstance(variants, list) and variants else 1
        for k in keys - set(f):
            f[k] = ["nil"] * n
            filled.add(k)
    return sorted(filled)


def build_preset_files(machine: Any, process: Any, filaments: list[Any], overrides: Mapping[str, Any],
                       store: ProfileStore, dest: Path, notes: list[str] | None = None) -> tuple[list[Path], Path, list[Path], dict[str, str]]:
    """Write flattened temporary copies of the presets with ``overrides`` applied.
    -> ([machine, process] files, process file, filament files, {override key: preset kind it landed in}).

    Each override key goes into the first preset (process, then filament(s), then machine) that already holds it. A key
    that no preset holds is NOT refused any more (that left 496 of a real U1's 842 declared settings unchangeable): the
    schema says which preset FILE it belongs to (`store.scopes`, read from upstream's Preset.cpp), and it is written
    there. Writing it anywhere else would be wrong in a way Orca does not report: a process key in the machine file is
    simply not read. So a key with no scope, which is a command-line or per-object option and not a preset setting at
    all, is still refused, and the refusal says so. Orca then validates the value as it always did (exit 238 for a
    value outside its bounds), and `override_effects` reports whether it took."""
    dest.mkdir(parents=True, exist_ok=True)
    m_name, m = _as_settings(machine, "machine", store)
    p_name, p = _as_settings(process, "process", store)
    fs = [_as_settings(f, "filament", store) for f in filaments]
    layers: list[tuple[str, str, dict[str, Any]]] = [("process", p_name, p)] + \
        [("filament", n, d) for n, d in fs] + [("machine", m_name, m)]
    # Snapmaker's own per-filament tool-change retract, written into the machine's per-extruder list BEFORE the
    # customer's overrides so an explicit override still wins. See vendor_tuning.py for what this does and does not claim.
    vendor_tuning.apply_toolchange_retract(m, [n for n, _d in fs], [d for _n, d in fs])
    # Sentences a preset wants the customer to read (for example that its profile was completed). They travel with the
    # preset, not as `warnings`, which also holds rename chatter; this is what makes them reach the slice result and, from
    # there, the adapt answer the app shows.
    if notes is not None:
        for preset in (machine, process, *filaments):
            for sentence in getattr(preset, "notes", None) or []:
                if sentence not in notes:
                    notes.append(sentence)
    # A machine whose extruders carry DIFFERENT nozzles (the U1's `0.4+0.6`): Orca resolves the default bridge line width
    # (100%) against the larger nozzle and then refuses it against the smaller one ("Bridge line width must not exceed
    # nozzle diameter: 0.6", exit 238), so such a plate cannot be sliced at all. Pin it to the smallest fitted nozzle.
    clamp = mixed_nozzle_bridge_width(m, p)
    if clamp is not None:
        p["bridge_line_width"] = clamp
        if notes is not None:
            notes.append(f"This printer has different nozzles fitted, so I limited the bridge line width to the smallest "
                         f"one ({clamp}mm). Bridges are the part of the print this can change.")
    # The top-cover purifier mode and the chamber wait, as Snapmaker's own slicer writes them (vendor_tuning.py).
    chamber = vendor_tuning.apply_chamber_gcode(m, fs)
    if chamber is not None and notes is not None:
        if chamber.warning:
            notes.append(chamber.warning)
        if chamber.placement == "none":
            # A U1 slice that cannot carry the purifier lines must not look like one that does.
            log.warning("no place found for the top-cover purifier lines in the start G-code of %r", m_name)
            notes.append(vendor_tuning.UNPLACED_WARNING)
        elif chamber.placement != "full":
            log.info("top-cover purifier lines placed as %s in the start G-code of %r", chamber.placement, m_name)
    renamed_over, _, _ = apply_renames(dict(overrides), store.rename_map, set())
    # The object-label keys are the hub's, not a customer setting (object_labels.py): they are set below whatever was
    # asked, so they are taken out here and never routed, refused or reported as an override.
    forced = object_labels.forced_keys(m)
    asked_labels = {k: renamed_over.pop(k) for k in list(renamed_over) if k in forced}
    routes: dict[str, str] = {}
    def fresh(key: str, val: Any) -> Any:
        """A value for a file that does not hold the key yet, in the shape Orca reads (a list for a list setting)."""
        v = norm_value(val, None)
        return [v] if key in store.list_keys and not isinstance(v, list) else (list(v) if isinstance(v, list) else v)

    for key, val in renamed_over.items():
        for kind, _name, d in layers:
            if key in d:
                if kind == "filament":
                    # A filament setting applies to EVERY filament in the slice, whether or not each file already holds
                    # it: the same rule as a key no preset holds, so the two paths cannot disagree.
                    for k2, _n2, d2 in layers:
                        if k2 == "filament":
                            d2[key] = norm_value(val, d2[key]) if key in d2 else fresh(key, val)
                else:
                    d[key] = norm_value(val, d[key])
                routes[key] = kind
                break
        else:
            scope = store.scopes.get(key) or _RUNNER_SCOPES.get(key)
            if scope is None:
                raise ProfileError(
                    f"Setting {key!r} is not a printer, print or filament setting that a slice can change (the "
                    "chosen presets do not hold it and OrcaSlicer does not file it under any preset), so Orca "
                    "would ignore it. Nothing was sliced.")
            targets = [(k, n, d) for k, n, d in layers if k == scope]
            if not targets:
                raise ProfileError(f"Setting {key!r} belongs to the {scope} preset, which this slice has none of. "
                                   "Nothing was sliced.")
            for _kind, _name, d in targets:        # every filament preset, when the setting is a filament one
                d[key] = fresh(key, val)
            routes[key] = scope
    # EVERY FILAMENT A BED TEMPERATURE FOR THE PLATE (plates.fill_filament_temps): OrcaSlicer 2.5.1 refuses a slice when
    # ANY filament has none for the plate ("Textured PEI Plate does not support filament 2"), where 2.4.2 only read
    # filament 1. Filled in each filament's own file, after the customer's overrides, which it never replaces.
    plate = _first_val(p.get(plates.KEY)) or _first_val(m.get(plates.KEY))
    plate_notes = plates.fill_filament_temps(m, plate, fs, overrides)
    if notes is not None:
        notes.extend(n for n in plate_notes if n not in notes)
    # OBJECT LABELS ARE ALWAYS ON (object_labels.py): written AFTER the customer's overrides so every slice can skip a failed
    # object, and after service.py's limits check and plan diff, which read his overrides and so never see this as his change.
    # An explicit "off" is overruled and said so in a sentence.
    label_notes = object_labels.apply(m, p, asked_labels)
    if notes is not None:
        notes.extend(n for n in label_notes if n not in notes)
    nil_missing_filament_overrides(m, [d for _n, d in fs])
    for kind, name, d in layers:
        d["from"] = "system"          # Orca refuses a settings file without this
        d["type"] = kind
        d["name"] = name
        d.pop("inherits", None)       # the CLI does not follow it; we flattened already

    def write(kind: str, name: str, d: dict[str, Any], i: int) -> Path:
        f = dest / f"{kind}-{i}.json"
        f.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        return f
    mf = write("machine", m_name, m, 0)
    pf = write("process", p_name, p, 0)
    ff = [write("filament", n, d, i) for i, (n, d) in enumerate(fs)]
    return [mf, pf], pf, ff, routes


def plate_args(opts: Mapping[str, Any]) -> list[str]:
    """Translate the supported plate options to CLI flags. Unknown options are an error, not ignored."""
    known = {"plate", "arrange", "orient", "rotate", "rotate_x", "rotate_y", "scale", "repetitions",
             "clone_objects", "skip_objects", "ensure_on_bed"}
    bad = set(opts) - known
    if bad:
        raise ValueError(f"unknown plate option(s): {', '.join(sorted(bad))}")
    a = ["--slice", str(int(opts.get("plate", 0)))]
    a += ["--arrange", "1" if opts.get("arrange", True) else "0"]
    a += ["--orient", "1" if opts.get("orient", False) else "0"]
    # rotate, rotate_x, rotate_y, scale, repetitions and clone_objects are NOT passed to Orca: its command line segfaults or
    # refuses each of them (plate_transform.py), so the hub applies them to the project itself (slice(), below).
    for k, flag in (("skip_objects", "--skip-objects"),):
        if opts.get(k) is not None:
            a += [flag, str(opts[k])]
    if opts.get("ensure_on_bed"):
        a.append("--ensure-on-bed")
    return a


# ------------------------------------------------------------------------------ process handling
async def _drain(stream: asyncio.StreamReader | None, buf: bytearray, on_line: Callable[[str], None] | None) -> None:
    if stream is None:
        return
    pending = b""
    while True:
        chunk = await stream.read(4096)
        if not chunk:
            break
        buf += chunk
        if len(buf) > MAX_CAPTURE:
            del buf[:len(buf) - MAX_CAPTURE]
        if on_line:
            pending += chunk
            *lines, pending = pending.split(b"\n")
            for ln in lines:
                on_line(ln.decode("utf-8", "replace"))


async def _read_fifo(path: Path, on_line: Callable[[str], None], stop: asyncio.Event) -> None:
    """Poll a named pipe without ever blocking: open O_NONBLOCK, read what is there, sleep, repeat."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    except OSError:
        return
    pending = b""
    try:
        while True:
            try:
                chunk = os.read(fd, 4096)
            except BlockingIOError:
                chunk = b""
            except OSError as e:
                if e.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                    chunk = b""
                else:
                    return
            if chunk:
                pending += chunk
                *lines, pending = pending.split(b"\n")
                for ln in lines:
                    if ln.strip():
                        on_line(ln.decode("utf-8", "replace"))
            elif stop.is_set():
                return
            else:
                await asyncio.sleep(0.1)
    finally:
        os.close(fd)


def _exit_code(rc: int | None) -> int | None:
    """What Orca's exit code is called in a result. A Mac's is returned as it came. Windows hands over the unsigned 32 bits, so
    Orca's own refusals (``return -2``) arrive as 4294967294; they are put back to the 254 the Mac shows."""
    return orca_install.normalise_exit(rc) if orca_install.on_windows() else rc


def _kill_group(pgid: int, sig: int, proc: asyncio.subprocess.Process | None = None) -> None:
    # A process group on a Mac; on Windows the child's Job Object, which ends the whole family.
    hostos.kill_process_tree(pgid, sig, proc)


async def _terminate(proc: asyncio.subprocess.Process, pgid: int) -> None:
    """Kill the child's whole process group: SIGTERM, a short grace, then SIGKILL. Orca spawns helpers."""
    _kill_group(pgid, hostos.SIGTERM, proc)
    try:
        await asyncio.wait_for(proc.wait(), KILL_GRACE_S)
    except asyncio.TimeoutError:
        pass
    _kill_group(pgid, hostos.SIGKILL, proc)       # also reaps any helper that ignored SIGTERM
    try:
        await asyncio.wait_for(proc.wait(), KILL_GRACE_S)
    except asyncio.TimeoutError:
        pass


async def _settle(tasks: list[asyncio.Task], secs: float = 3.0) -> None:
    """Let the stream readers finish, but never wait on them forever: a helper that escaped the kill could hold
    the pipes open, and a stuck reader must not turn a finished slice into a hung one."""
    _done, pending = await asyncio.wait(tasks, timeout=secs)
    for t in pending:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


def _tail(b: bytes | bytearray, limit: int = MAX_CAPTURE) -> str:
    return bytes(b[-limit:]).decode("utf-8", "replace")


def _read_log(p: Path) -> str:
    try:
        return _tail(p.read_bytes())
    except OSError:
        return ""


def classify_failure(exit_code: int | None, stdout: str, stderr: str, log: str) -> tuple[str, str, str | None]:
    """-> (kind, message, recognised). Interprets ONLY text Orca printed; otherwise says plainly that it said nothing.
    The one thing read from the exit code itself is a Windows crash (0xC0000005 and its kin), because Windows prints nothing
    for one; it is the same ``nonzero_exit`` the Mac gives a crash, with the cause in words."""
    text = "\n".join((stdout, stderr, log))
    m = CONFLICT_RE.search(text)
    if m:
        return ("conflict", "Orca found a slicing-result conflict on the plate (objects collide or overlap on the "
                "same G-code path). Orca's own message is attached.", m.group(0))
    m = INCOMPATIBLE_RE.search(text)
    if m:
        # Orca does not name a setting here, only that the process preset and the printer preset do not belong together.
        # Say which line it was said on, when that line carries the preset names, and what to do about it.
        line = next((ln.strip() for ln in text.splitlines() if m.group(0).lower() in ln.lower()), m.group(0))
        named = f" Orca said: {line[:200]}" if len(line) > len(m.group(0)) + 2 else ""
        return ("incompatible_preset", "The print-quality settings chosen are not made for this printer, so nothing was "
                "sliced. Pick the process settings that belong to this printer and prepare it again." + named, m.group(0))
    m = UNKNOWN_FORMAT_RE.search(text)
    if m:
        return ("bad_input", "Orca did not recognise the input file format.", m.group(0))
    m = VERSION_RE.search(text)
    if m:
        return ("file_version_unsupported",
                f"This 3MF was saved by a newer slicer (version {m.group(1)}) than the OrcaSlicer installed here "
                f"(command line version {m.group(2)}) accepts. Orca's own message is attached.", m.group(0))
    m = INVALID_RE.search(text)
    if m:
        return ("invalid_setting", "OrcaSlicer refused a setting value as invalid, so nothing was sliced. Orca's own "
                "message, which names the setting, is attached.", m.group(0).replace("\n", " ").strip())
    said = prime_tower.refused_by_slicer(text)
    if said:
        return ("prime_tower_refused", prime_tower.SLICER_REFUSED, said)
    m = BAD_FROM_RE.search(text)
    if m:
        return ("bad_preset_file", "Orca rejected one of the settings files we wrote.", m.group(0))
    crash = orca_install.crash_sentence(exit_code)
    if crash is not None:
        return ("nonzero_exit", crash, None)
    if not (stdout.strip() or stderr.strip()):
        what = f"exit code {exit_code}" if exit_code is not None else "no exit code"
        return ("nonzero_exit", f"OrcaSlicer failed ({what}) and printed no explanation. "
                "The log file contents, if any, are attached.", None)
    return ("nonzero_exit", f"OrcaSlicer failed with exit code {exit_code}. Its output is attached unmodified.", None)


# ------------------------------------------------------------------------------ a model as Orca's own project
async def export_3mf(model_path: str | Path, dest: str | Path, machine: Any, process: Any, filament: Any, *,
                     store: ProfileStore | None = None, orca_path: str | None = None, timeout_s: float = 120.0,
                     datadir: Path | None = None, settings_for: str | None = None) -> tuple[bool, str]:
    """Have OrcaSlicer itself save ``model_path`` (an STL, or a 3MF from another program) as an Orca project at ``dest``.
    -> (ok, why not). Used so per-object settings are always added to a file in the exact form Orca writes
    (object_settings.py), never to one we laid out ourselves.

    MEASURED ON 2.4.2: the export must be given the SAME presets as the slice. A project exported with no presets
    carries Orca's bare defaults, and slicing it then crashes Orca (exit 139, a segmentation fault, nothing printed)
    whatever presets the slice loads. A mesh file has no placement of its own, so it is arranged onto the plate (without
    that the exported project puts it on no plate at all); a 3MF keeps the placement its author saved."""
    store = store or ProfileStore()
    dest = Path(dest)
    try:
        filaments = list(filament) if isinstance(filament, (list, tuple)) else [filament]
        settings_files, _pf, fil_files, _routes = build_preset_files(machine, process, filaments, {}, store,
                                                                     dest.parent / "export-presets")
    except ProfileError as e:
        return False, e.reason
    except OSError as e:
        return False, f"Could not write the working files under {dest.parent}: {e}"
    arrange = "0" if Path(model_path).suffix.lower() == ".3mf" else "1"
    binary = orca_path or orca_binary()
    if not (os.path.isfile(binary) and os.access(binary, os.X_OK)):
        return False, orca_install.not_found_message(binary)
    vc = await asyncio.to_thread(orca_version.check_binary, binary, settings_for)
    if vc.refuses:                       # a different Orca from the one the settings list is for (orca_version.py)
        return False, f"{vc.message} {vc.fix}".strip()
    dest.parent.mkdir(parents=True, exist_ok=True)
    ddir = Path(datadir) if datadir else orca_datadir()
    ddir.mkdir(parents=True, exist_ok=True)
    # Absolute paths only. Given a RELATIVE --export-3mf path Orca 2.4.2 does not write into the working directory: it
    # writes into its own app bundle (Contents/Resources) and still exits 0, which looks like "wrote nothing" and breaks the
    # installed app's code signature ("a sealed resource is missing or invalid"). Measured, by a hand-run experiment, not by
    # the hub. `check_orca_paths_absolute` refuses a relative path before Orca starts.
    cmd = [binary, "--datadir", str(ddir), "--load-settings", ";".join(str(p) for p in settings_files),
           "--load-filaments", ";".join(str(p) for p in fil_files), "--arrange", arrange,
           "--export-3mf", str(dest), str(model_path)]
    try:
        check_orca_paths_absolute(cmd)
    except RelativeOrcaPathError as e:
        return False, str(e)
    try:
        # cwd is the job's own directory: an export writes a log file (00000.log) into the working directory (measured).
        proc = await hostos.spawn(*cmd, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                                  stderr=asyncio.subprocess.STDOUT, cwd=str(dest.parent))
    except OSError as e:
        return False, f"OrcaSlicer could not be started: {e}"
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout_s)
    except asyncio.TimeoutError:
        await _terminate(proc, proc.pid)
        return False, f"OrcaSlicer did not finish preparing the model within {int(timeout_s)} s."
    except asyncio.CancelledError:
        if proc.returncode is None:
            await _terminate(proc, proc.pid)
        raise
    finally:
        hostos.release(proc)             # Windows: closes the job, which ends anything Orca left running
    if proc.returncode != 0 or not dest.is_file() or dest.stat().st_size == 0:
        text = _tail(out or b"", 4000).strip()
        rc = _exit_code(proc.returncode)
        return False, (f"OrcaSlicer could not prepare the model for per-object settings ({orca_install.exit_phrase(rc)})."
                       + (f" Its output: {text}" if text else " It printed nothing."))
    return True, ""


# ------------------------------------------------------------------------------ the slice
def _bed_of(machine: Any, store: ProfileStore) -> tuple[Any, str]:
    """-> (the usable bed from the MACHINE PRESET being sliced for, a name for it in a sentence). The preset is the bed Orca
    itself slices against (``printable_area``, less ``bed_exclude_area``, the priming line and the nozzle-wrap corner), and it
    is the same whether the printer is a Moonraker one or a Bambu one: the driver is not asked, because a Bambu driver reports
    no bed at all and the slice goes to the preset either way. (None, ...) when the preset has no plate: nothing is then
    checked, rather than guessed."""
    from ..adapt import packing
    try:
        name, settings = _as_settings(machine, "machine", store)
    except Exception:                                     # noqa: BLE001
        return None, "the printer"
    model = str(norm_value(settings.get("printer_model")) or "").strip()
    label = f"the {model}" if model else "the printer"
    return packing.usable_bed(settings, name=label), label


#: Where a setting goes when the store has no scope map. A bare ``ProfileStore()`` (what a script builds) carries none,
#: and the runner would refuse ``curr_bed_type`` outright, so the plate could never be set from a script. The value is
#: the measured scope from ``schema._MEASURED_SCOPES``.
_RUNNER_SCOPES = {plates.KEY: "process"}


def _default_plate(machine: Any, process: Any, filaments: list[Any], overrides: dict[str, Any],
                   store: ProfileStore) -> tuple[dict[str, Any], list[str]]:
    """``overrides`` with the printer's own build plate (and, where the table has one, the owner's PLA bed temperature
    for it) added where nobody stated them, plus what to tell the customer.

    The decision is ``plates.choose``, the same one ``service.py`` makes: the plate comes from ``printer_limits.json``
    ``default_bed_plate`` (else the machine profile's own ``default_bed_type``). Anything the overrides or a preset
    already state is left alone, so the service's choice and the customer's both pass through unchanged and a second
    call adds nothing."""
    m = _as_settings(machine, "machine", store)[1]
    p = _as_settings(process, "process", store)[1]
    fs = [_as_settings(f, "filament", store)[1] for f in filaments]
    merged = {**m, **(fs[0] if fs else {}), **p}
    choice = plates.choose(None, m, merged, overrides, can_set=True)
    added = {k: v for k, v in choice.set_to.items() if k not in overrides}
    if not added:
        return overrides, []
    return {**added, **overrides}, list(choice.notes)


def _bed_floor_refusal(gcodes: list[Path]) -> tuple[str, str] | None:
    for g in gcodes:
        r = bed_floor.check_file(g, "This slice")
        if r is not None:
            return r
    return None


# Every Orca option whose value is a file or folder. A relative one is resolved by Orca against a place we do not control, and
# Orca 2.4.2 resolves a relative output path into its own app bundle (see export_3mf), breaking the app's code signature.
_ORCA_PATH_FLAGS = frozenset({"--datadir", "--outputdir", "--export-3mf", "--export-settings", "--logfile", "--pipe",
                              "--load-settings", "--load-filaments", "--load-assemble-list", "--export-stl", "--export-png"})
_ORCA_PATH_LIST_FLAGS = frozenset({"--load-settings", "--load-filaments"})   # ';'-separated lists of files


class RelativeOrcaPathError(ValueError):
    """A non-absolute path was about to be handed to OrcaSlicer. Never resolved silently: the working directory is unknown."""


def check_orca_paths_absolute(cmd: list[str]) -> None:
    """Raise RelativeOrcaPathError unless every path in an Orca command line (every path-valued option, and the model, which
    is the last argument) is absolute. The single door for ``slice`` and ``export_3mf``."""
    def need(what: str, value: str) -> None:
        if value and not (Path(value).is_absolute() or PureWindowsPath(value).is_absolute()):
            raise RelativeOrcaPathError(
                f"PrinterPilot would not start OrcaSlicer: the {what} \"{value}\" is not a full path. OrcaSlicer 2.4.2 "
                "writes a relative path into its own application folder, which damages the installed app, so every path "
                "given to it must be a full path.")
    i = 1                                                     # cmd[0] is the program
    while i < len(cmd) - 1:
        flag = cmd[i]
        if flag in _ORCA_PATH_FLAGS:
            vals = cmd[i + 1].split(";") if flag in _ORCA_PATH_LIST_FLAGS else [cmd[i + 1]]
            for v in vals:
                need(f"path given to {flag}", v)
            i += 2
        else:
            i += 1
    if len(cmd) > 1:
        need("model file", cmd[-1])


async def slice(*args: Any, workdir: Path | None = None, **kw: Any) -> SliceResult:  # noqa: A001 (the spec names it slice)
    """Slice a model: ``_slice_once``, and again with a thicker prime tower while the tower comes out too thin for its height
    (``tower_shape.until_sturdy``). Same arguments, same promise: never raises for a failed slice."""
    work = Path(workdir) if workdir else jobs_root() / uuid.uuid4().hex[:12]

    async def once(sturdier: prime_tower.Sturdier | None, n: int) -> SliceResult:
        return await _slice_once(*args, workdir=work / f"sturdier-{n}" if n else work, sturdier=sturdier, **kw)
    res = await tower_shape.until_sturdy(once)
    res.workdir = str(work)
    return res


async def _slice_once(model_path: str | Path, machine: Any, process: Any, filament: Any,
                      overrides: Mapping[str, Any] | None = None, plate_opts: Mapping[str, Any] | None = None, *,
                      store: ProfileStore | None = None, orca_path: str | None = None, workdir: Path | None = None,
                      timeout_s: float = DEFAULT_TIMEOUT_S, on_progress: ProgressCb | None = None,
                      datadir: Path | None = None, settings_probe: bool = False, settings_for: str | None = None,
                      sturdier: prime_tower.Sturdier | None = None) -> SliceResult:
    """Slice ``model_path``. Never raises for a failed slice: the outcome is ``SliceResult.ok`` and ``.error``.

    ``machine``/``process``/``filament`` are resolved presets, settings mappings, or paths to preset JSON
    (``filament`` may be a list for multi-extruder printers). ``overrides`` maps setting key -> value.

    ``settings_probe=True`` is for a run whose only product is Orca's resolved settings (``service._defaults_run``): the
    G-code is ALWAYS deleted and ``gcode_path`` is None, so nothing it writes can be printed, and that is why the 50 C
    bed floor (``bed_floor.py``) does not apply to it.

    ``settings_for`` is the ``orca_tag`` of the settings list this slice is made with, for the version guard. Left out it
    is the list the hub serves; only the OrcaSlicer preview (``orca_preview.py``) passes its own."""
    t0 = time.monotonic()
    store = store or ProfileStore()
    overrides = dict(overrides or {})
    plate_opts = dict(plate_opts or {})
    model = Path(model_path)
    work = Path(workdir) if workdir else jobs_root() / uuid.uuid4().hex[:12]
    res = SliceResult(ok=False, workdir=str(work))

    async def emit(stage: str, pct: float | None = None, msg: str = "", source: str = "runner") -> None:
        if on_progress is None:
            return
        r = on_progress(Progress(stage, pct, msg, time.monotonic() - t0, source))
        if asyncio.iscoroutine(r):
            await r

    def fail(kind: str, message: str, **kw: Any) -> SliceResult:
        res.error = SliceError(kind=kind, message=message, **kw)
        res.duration_s = time.monotonic() - t0
        return res

    await emit("preparing", 0, "slicing again with a sturdier prime tower" if sturdier else "checking inputs")
    binary = orca_path or orca_binary()
    if not (os.path.isfile(binary) and os.access(binary, os.X_OK)):
        return fail("binary_missing", orca_install.not_found_message(binary))
    # NEVER SLICE WITH A SETTINGS LIST MADE FOR ANOTHER ORCA (orca_version.py). Here, before Orca starts, so every route
    # that slices -- including a script that calls this function directly -- meets the same comparison.
    vc = await asyncio.to_thread(orca_version.check_binary, binary, settings_for)
    if vc.refuses:
        return fail("orca_version_mismatch", f"{vc.message} {vc.fix}".strip())
    if not model.is_file():
        return fail("bad_input", f"The model file {model} does not exist.")
    if model.suffix.lower() not in MODEL_EXTS:
        return fail("bad_input", f"{model.suffix or 'That file'} is not a model type Orca slices "
                    f"({', '.join(MODEL_EXTS)}).")
    if ";" in str(model):
        return fail("bad_input", "The model path contains ';', which Orca's command line cannot carry.")
    try:
        flags = plate_args(plate_opts)
    except ValueError as e:
        return fail("bad_input", str(e))
    prep_notes: list[str] = []
    try:
        filaments = list(filament) if isinstance(filament, (list, tuple)) else [filament]
        # THE PRINTER'S OWN BUILD PLATE, HERE AND NOT ONLY IN service.py. A script that called this function
        # directly named no plate, Orca used the Cool Plate, and a paddle ran its whole print on a 35 C bed. Applied
        # only when neither the caller's overrides nor any preset names a plate; see `_default_plate`.
        overrides, plate_notes = _default_plate(machine, process, filaments, overrides, store)
        prep_notes.extend(plate_notes)
        settings_files, proc_file, fil_files, routes = build_preset_files(
            machine, process, filaments, overrides, store, work / "presets", notes=prep_notes)
    except ProfileError as e:
        return fail("profile_error", e.reason)
    except OSError as e:
        return fail("workdir_error", f"Could not write the working files under {work}: {e}")

    # THE HUB APPLIES THE PLATE CONTROLS ITSELF (plate_transform.py). Orca's command line segfaults on --scale,
    # --rotate-x/-y and (for a mesh) --rotate, and refuses --repetitions and (on a project) --clone-objects, so none of them
    # is passed. A mesh is saved as Orca's own project first, then the tip, turn, size and copies are written into that
    # project's build items, and THAT is sliced. Anything painted or set per object is on the triangles, which do not change.
    to_slice = model
    try:
        xform = plate_transform.parse(plate_opts)
    except plate_transform.PlateTransformError as e:
        return fail("bad_input", e.reason + (" " + e.fix if e.fix else ""))
    # A PROJECT FROM A NEWER SLICER IS REPAIRED FIRST (project_repair.py): settings Orca refuses are left out of a COPY, and the
    # copy is what the rest of this function slices and transforms. The customer's file is never changed.
    if model.suffix.lower() == ".3mf":
        try:
            fixed = await asyncio.to_thread(project_repair.repair, model, work / f"{model.stem}-repaired.3mf",
                                            settings_for=settings_for)
        except OSError as e:
            return fail("workdir_error", f"Could not write the working files under {work}: {e}")
        if fixed is not None:
            to_slice = fixed.path
            prep_notes.extend(fixed.notes())
    if xform.moves_shape or xform.multiplies:
        src = to_slice
        if model.suffix.lower() != ".3mf":
            await emit("preparing", 0, "saving the model as a project")
            src = work / f"{model.stem}-plate.3mf"
            ok, why = await export_3mf(model, src, machine, process, filaments, store=store, orca_path=orca_path,
                                       timeout_s=min(timeout_s, 300.0), datadir=datadir, settings_for=settings_for)
            if not ok:
                return fail("prepare_failed", why)
        await emit("preparing", 0, "tipping, turning, resizing or copying the model")
        to_slice = work / f"{model.stem}-plated.3mf"
        try:
            bed, bed_name = _bed_of(machine, store)
            # A PRIME TOWER NEEDS ITS OWN PIECE OF BED (prime_tower.py): copies are laid out round it, wherever it can
            # stand; only if that works nowhere is the whole bed used, and then the tower's own check below answers.
            tall = xform.scale * (3.0 if xform.rot_x or xform.rot_y else 1.0)      # tipped over, it may be far taller
            beds = await asyncio.to_thread(prime_tower.beds_with_room, src, settings_files[0], proc_file, fil_files, bed,
                                           grow=tall)
            for i, b in enumerate(beds):
                try:
                    done = await asyncio.to_thread(plate_transform.apply, src, to_slice, xform, bed=b, bed_name=bed_name,
                                                   arrange=bool(plate_opts.get("arrange", True)))
                    break
                except plate_transform.PlateTransformError:
                    if i == len(beds) - 1:
                        raise
            # Orca's arrange re-orients what it packs and so undoes a tip or a turn (plate_transform.apply): slice unarranged.
            if not done["keep_arrange"] and flags[flags.index("--arrange") + 1] == "1":
                flags[flags.index("--arrange") + 1] = "0"
                if done["items"] > 1:
                    prep_notes.append("The model was tipped or turned where it stands instead of being re-packed with the "
                                      "others, because packing would have undone it. Check the objects do not touch.")
        except plate_transform.PlateTransformError as e:
            return fail(e.kind, e.reason + (" " + e.fix if e.fix else ""))
        except (OSError, ValueError) as e:
            return fail("workdir_error", f"Could not write the working files under {work}: {e}")

    # THE PRIME TOWER (prime_tower.py): where it stands, and preset names that differ, or Orca silently drops it.
    try:
        tower = await asyncio.to_thread(
            prime_tower.prepare, to_slice, settings_files[0], proc_file, fil_files, bed_name=_bed_of(machine, store)[1],
            arrange=flags[flags.index("--arrange") + 1] == "1", asked=set(routes), sturdier=sturdier)
    except (OSError, ValueError) as e:
        return fail("workdir_error", f"Could not write the working files under {work}: {e}")
    if tower.plan.refusal:
        return fail(prime_tower.NO_ROOM, tower.plan.refusal)
    prep_notes.extend(tower.plan.notes)
    to_slice = tower.model

    outdir, logfile, settings_out = work / "out", work / "orca.log", work / "resolved-settings.json"
    ddir = Path(datadir) if datadir else orca_datadir()
    fifo = work / "progress.pipe"
    try:
        outdir.mkdir(parents=True, exist_ok=True)
        ddir.mkdir(parents=True, exist_ok=True)
        have_fifo = hostos.make_fifo(fifo)        # no named pipes on Windows: progress then comes from stdout only
    except OSError as e:
        return fail("workdir_error", f"Could not prepare {work}: {e}")
    cmd = [binary, "--datadir", str(ddir), "--load-settings", ";".join(str(p) for p in settings_files),
           "--load-filaments", ";".join(str(p) for p in fil_files), ALLOW_NEWER_FILE, *tower.args, *flags, *(["--pipe", str(fifo)] if have_fifo else []),
           "--outputdir", str(outdir), "--export-settings", str(settings_out), "--logfile", str(logfile),
           "--debug", "3", str(to_slice)]
    try:
        check_orca_paths_absolute(cmd)
    except RelativeOrcaPathError as e:
        return fail("relative_path", str(e))
    res.command = cmd

    stage_state: dict[str, Any] = {"pct": None}
    loop = asyncio.get_running_loop()
    bg: set[asyncio.Task] = set()

    def line_cb(source: str) -> Callable[[str], None]:
        def cb(line: str) -> None:
            m = PCT_RE.search(line)
            pct = min(100.0, float(m.group(1))) if m else None
            if pct is not None:
                stage_state["pct"] = pct
            if on_progress is not None and (m or source == "pipe"):
                t = loop.create_task(emit("slicing", stage_state["pct"], line.strip()[:200], source))
                bg.add(t)
                t.add_done_callback(bg.discard)
        return cb

    out_buf, err_buf = bytearray(), bytearray()
    stop = asyncio.Event()
    proc = None
    tasks: list[asyncio.Task] = []
    try:
        await emit("slicing", None, "starting OrcaSlicer")
        proc = await hostos.spawn(
            *cmd, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        # its own process group on a Mac, its own Job Object on Windows: either way we can kill the family
        pgid = proc.pid
        tasks = [asyncio.create_task(_drain(proc.stdout, out_buf, line_cb("stdout"))),
                 asyncio.create_task(_drain(proc.stderr, err_buf, None)),
                 *([asyncio.create_task(_read_fifo(fifo, line_cb("pipe"), stop))] if have_fifo else [])]

        async def heartbeat() -> None:
            while True:
                await asyncio.sleep(2.0)
                await emit("slicing", stage_state["pct"], "slicing", "runner")
        hb = asyncio.create_task(heartbeat())
        tasks.append(hb)
        try:
            await asyncio.wait_for(proc.wait(), timeout_s)
        except asyncio.TimeoutError:
            await _terminate(proc, pgid)
            stop.set()
            await _settle(tasks[:2])
            return fail("timeout", f"The slice did not finish within {int(timeout_s)} s and was stopped "
                        "(the whole OrcaSlicer process group was killed).", exit_code=proc.returncode,
                        stdout=_tail(out_buf), stderr=_tail(err_buf), log=_read_log(logfile))
        hb.cancel()
        stop.set()
        await _settle(tasks)
    except asyncio.CancelledError:
        if proc is not None and proc.returncode is None:
            await _terminate(proc, proc.pid)
        raise
    except FileNotFoundError:
        return fail("binary_missing", f"OrcaSlicer could not be started from {binary}.")
    except OSError as e:
        return fail("spawn_error", f"OrcaSlicer could not be started: {e}")
    finally:
        for t in tasks:
            if not t.done():
                t.cancel()
        if proc is not None and proc.returncode is None:      # belt and braces: never leave the family running
            _kill_group(proc.pid, hostos.SIGKILL, proc)
        if proc is not None:
            hostos.release(proc)

    code = _exit_code(proc.returncode)
    res.exit_code = code
    stdout, stderr, log = _tail(out_buf), _tail(err_buf), _read_log(logfile)
    await emit("collecting", None, "reading the result")
    gcodes = sorted(outdir.glob("plate_*.gcode"))
    if proc.returncode != 0:
        kind, msg, rec = classify_failure(code, stdout, stderr, log)
        await emit("failed", None, msg)
        return fail(kind, msg, exit_code=code, stdout=stdout, stderr=stderr, log=log, recognised=rec)
    if not gcodes:
        kind, msg, rec = classify_failure(0, stdout, stderr, log)
        if kind == "nonzero_exit":
            kind, msg = "no_output", "OrcaSlicer exited 0 but wrote no G-code. This is NOT a successful slice."
        await emit("failed", None, msg)
        return fail(kind, msg, exit_code=0, stdout=stdout, stderr=stderr, log=log, recognised=rec)
    gcode = gcodes[0] if int(plate_opts.get("plate", 0)) == 0 else outdir / f"plate_{int(plate_opts['plate'])}.gcode"
    if not gcode.is_file() or gcode.stat().st_size == 0:
        await emit("failed", None, "empty G-code")
        return fail("empty_output", f"OrcaSlicer exited 0 but {gcode.name} is missing or empty. "
                    "This is NOT a successful slice.", exit_code=0, stdout=stdout, stderr=stderr, log=log)
    res.gcode_path = str(gcode)
    res.warnings = list(prep_notes)
    res.plate_count = len(gcodes)
    if len(gcodes) > 1:
        res.warnings.append(f"{len(gcodes)} plates were produced; reporting {gcode.name}.")
    if CONFLICT_RE.search("\n".join((stdout, stderr, log))):
        res.warnings.append("Orca printed a slicing-conflict message although it exited 0; check the plate.")
    if tower.plan.expected and await asyncio.to_thread(prime_tower.missing_from, gcode):
        res.warnings.append(prime_tower.MISSING)
    metrics = parse_gcode_metrics(gcode)
    for k, v in metrics.items():
        setattr(res, k, v)
    # A TRUNCATED G-CODE IS A FAILED SLICE, NOT A SUCCESS WITH MISSING NUMBERS (review of the slicing
    # engine). Orca writes its totals as a FOOTER, so a file killed part-way through — a full disk, a
    # SIGKILL, a crash after the first layers — is non-empty, exits 0, and used to come back `ok=True`
    # with every metric None and only a warning. The user slices a 75-up plate and prints it; a half-file
    # that looks usable is the one failure here that costs real money.
    #
    # THE TEST IS "DID IT REACH THE FOOTER", NOT "ARE THE NUMBERS THERE", and
    # getting that distinction wrong cost two attempts. First I keyed it on the
    # metrics being absent, which let a truncation through, because Orca writes
    # `total layer number` into the HEADER and that survives. Then I keyed it on
    # the footer NUMBERS, which wrongly failed a complete file that simply omits
    # a time estimate — a case the suite already pinned, and rightly. A missing
    # value is a warning; a missing end-of-file is a failed slice.
    if not reached_footer(gcode):
        await emit("failed", None, "truncated G-code")
        return fail("truncated_output",
                    f"{gcode.name} has no footer totals, so OrcaSlicer did not finish writing it "
                    f"({size_hint(gcode)}). This is NOT a successful slice.",
                    exit_code=0, stdout=stdout, stderr=stderr, log=log)
    # NOTHING IS SLICED WITH THE BED UNDER 50 C (bed_floor.py). Read from the finished G-code itself, so it holds whatever
    # plate, preset or override produced it, and the file is DELETED before the refusal: a cold-bed file that is left in the
    # output folder is one copy away from the printer.
    cold = None if settings_probe else await asyncio.to_thread(_bed_floor_refusal, gcodes)
    if settings_probe or cold is not None:
        for g in gcodes:
            try:
                g.unlink()
            except OSError as e:
                log.error("could not delete the refused cold-bed G-code %s: %s", g, e)
        res.gcode_path = None
        if cold is not None:
            await emit("failed", None, "bed under 50 C")
            return fail("bed_too_cold", f"{cold[0]} Nothing was kept. {cold[1]}", exit_code=0)
    # NO TOWER TOO THIN FOR ITS HEIGHT (tower_shape.py), measured on the finished file. Refused here;
    # `slice` then makes it again with a thicker one.
    if len(fil_files) > 1 and not settings_probe:
        res.tower = await asyncio.to_thread(tower_shape.measure, gcode)
        if res.tower is not None and res.tower.too_thin:
            for g in gcodes:
                g.unlink(missing_ok=True)
            res.gcode_path = None
            return fail(tower_shape.TOO_THIN, f"{tower_shape.sentence(res.tower)}.", exit_code=0)
    if res.predicted_time_s is None:
        res.warnings.append("The G-code carries no time estimate; predicted time is unknown, not zero.")
    try:
        res.resolved_settings = json.loads(settings_out.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        res.warnings.append("Orca did not write the resolved settings dump; override effects cannot be verified.")
    if res.resolved_settings:
        hub_owned = set(object_labels.forced_keys(res.resolved_settings))
        for k, v in overrides.items():
            k2 = store.rename_map.get(k, k)
            if k2 in hub_owned:            # always on, whatever was asked; the slice's notes already say so
                continue
            got = res.resolved_settings.get(k2)
            want = norm_value(v, got)
            applied = got is not None and _same(want, got)
            res.override_effects[k] = {"requested": want, "resolved": got, "applied": applied, "preset": routes.get(k2)}
            if not applied:
                res.warnings.append(f"Override {k}={want!r} did not take effect: Orca resolved it to {got!r}.")
    # SKIP-OBJECT LABELS, CHECKED ON THE FINISHED FILE (object_labels.py). A file without them prints exactly as well,
    # so a shortfall is a warning and never a failed slice. A check that cannot run says so rather than passing.
    if not settings_probe:                                    # a probe's G-code is already gone, unread on purpose
        try:
            machine_view = res.resolved_settings or _as_settings(machine, "machine", store)[1]
            expected = object_labels.expected_instances(model, plate_opts)
            found, label_warnings = await asyncio.to_thread(object_labels.check_gcode, gcode, machine_view, expected)
            res.object_labels = {**found.to_dict(), "expected": expected}
            res.warnings.extend(label_warnings)
        except Exception as e:                                # noqa: BLE001 - see comment above
            log.warning("object label check failed: %s", e)
            res.warnings.append("The finished file could not be checked for object labels, so whether a single object "
                                "can be skipped mid-print is unknown.")
        # THE TOWER GETS A NAME OF ITS OWN TOO, where the printer can skip it safely (skippable_tower.py). After the check
        # above, which counts the model's objects.
        if res.tower is not None and skippable_tower.offered_on(machine_view):
            try:
                res.tower_skippable = await asyncio.to_thread(skippable_tower.make_skippable, gcode, res.tower)
            except OSError as e:
                log.warning("the prime tower was not made skippable: %s", e)
    res.ok = True
    res.duration_s = time.monotonic() - t0
    await emit("done", 100.0, "finished")
    return res
