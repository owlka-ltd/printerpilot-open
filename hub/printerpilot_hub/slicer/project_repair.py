"""Make a 3MF saved by a NEWER slicer sliceable by the OrcaSlicer the hub drives.

THE FAILURE (a file "Spiky Test Ball 12X", saved by Bambu Studio 2.9.2.62, opened). Three separate refusals, one
after another, each hidden behind the one before:

1. ``Version Check: File Version 2.9.2.62 not supported by current cli version 2.5.1`` (exit 232). Lifted by the bare
   flag ``--allow-newer-file`` (``runner.ALLOW_NEWER_FILE``). It lifts that check and nothing else.
2. ``raft_first_layer_expansion: -1 not in range [0, 3.4e38]`` (exit 238). Bambu Studio writes -1 for "automatic" in
   settings whose OrcaSlicer bound starts at 0. The hub's presets do not carry that key, so the project's embedded value
   was what Orca read. ``out_of_range`` is the general cure: every numeric setting the project carries is checked against
   the bounds in the bundled settings list (``orca-schema-*.facts.json``, ``min`` / ``max``) and a value outside them is
   removed, so Orca uses the preset's value or its own default. Nothing is guessed: no clamping to a nearby number.
3. ``Unknown label object id!`` (exit 156), thrown while Orca WRITES the G-code, after the slice itself had finished.
   Found by bisecting the 645 embedded settings against a project Orca had written itself: the single culprit is
   ``support_object_skip_flush = 1``. Bambu Studio 2.9 sets it for its own machines; the U1 preset does not carry the
   key, so the embedded 1 won, and with it on Orca 2.5.1 cannot label the plate's objects at export. It is a MACHINE
   setting that belongs to the printer the author used, not to the one this file is being sliced for, and
   ``KNOWN_BAD_EMBEDDED`` is where such a setting is listed, each with what was measured. (The task brief suspected the
   assembly / cut / plate JSON metadata files; all of those were removed in turn and the error stayed. Only this key
   mattered.) Removing the key leaves Orca's own default (off).

WHAT THIS DOES NOT TOUCH. Only ``Metadata/project_settings.config`` changes, in a COPY made next to the slice's other
working files. The customer's file is never edited. Every other entry in the archive, the meshes included, is copied
byte for byte. A project that has no readable settings file is left alone (``repair`` returns None).

THREAT MODEL: accidents (a newer slicer's file, a value Orca refuses). Not a hostile file.
"""
from __future__ import annotations

import json
import logging
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from . import orca_choice

log = logging.getLogger(__name__)

PROJECT_SETTINGS = "Metadata/project_settings.config"
DATA_DIR = Path(__file__).with_name("data")

#: Embedded settings that make Orca fail although their values are legal, and that are removed from a project before it
#: is sliced. Add one only with a measurement: what failed, on which Orca, and what removing it did.
KNOWN_BAD_EMBEDDED: dict[str, str] = {
    "support_object_skip_flush": (
        "OrcaSlicer 2.5.1 stops with \"Unknown label object id!\" when it writes the G-code of a plate while this is on "
        "(Bambu Studio 2.9 sets it; measured 2026-12-19 on the Spiky Test Ball 12X, Core plate; with it off or absent the "
        "same plates slice)"),
}

_NUMERIC_SCALAR = {"coFloat", "coInt", "coPercent", "coFloatOrPercent"}
_NUMERIC_VECTOR = {"coFloats", "coInts", "coPercents"}


@dataclass
class Repair:
    """What was changed in the copy, and the copy's path. ``removed_out_of_range`` maps key -> the value it carried."""
    path: Path
    removed_out_of_range: dict[str, Any] = field(default_factory=dict)
    removed_known_bad: dict[str, Any] = field(default_factory=dict)

    @property
    def count(self) -> int:
        return len(self.removed_out_of_range) + len(self.removed_known_bad)

    def notes(self) -> list[str]:
        """Plain-English sentences for the slice's warnings."""
        out: list[str] = []
        if self.removed_out_of_range:
            shown = ", ".join(f"{k} = {_show(v)}" for k, v in list(self.removed_out_of_range.items())[:6])
            more = len(self.removed_out_of_range) - 6
            out.append(f"This project came from a newer slicer and carried {len(self.removed_out_of_range)} setting value(s) "
                       f"outside what OrcaSlicer accepts ({shown}{f', and {more} more' if more > 0 else ''}). They were left out of the copy "
                       "that was sliced, so OrcaSlicer's own value is used for them.")
        if self.removed_known_bad:
            out.append("The project carried " + ", ".join(sorted(self.removed_known_bad)) + ", a setting from the printer it "
                       "was made for that stops OrcaSlicer from finishing the G-code. It was left out of the copy that was sliced.")
        return out


def _show(v: Any) -> str:
    s = json.dumps(v) if not isinstance(v, str) else v
    return s if len(s) <= 40 else s[:37] + "..."


def schema_path_for(settings_for: str | None = None) -> Path | None:
    """The bundled facts file for the Orca this slice runs on: the one named by ``settings_for`` (an ``orca_tag`` such as
    ``v2.5.1``) when given and bundled, otherwise the active release's. None when neither is on disk."""
    names: list[Path] = []
    if settings_for:
        tag = settings_for if settings_for.startswith("v") else "v" + settings_for
        names += [DATA_DIR / f"orca-schema-{tag}.facts.json", DATA_DIR / "preview" / f"orca-schema-{tag}.facts.json"]
    names.append(DATA_DIR / orca_choice.active().schema_file)
    return next((p for p in names if p.is_file()), None)


def load_bounds(path: Path | None) -> dict[str, tuple[str, float | None, float | None]]:
    """key -> (type, min, max) for every numeric setting that has at least one bound. {} when the file cannot be read."""
    if path is None:
        return {}
    try:
        keys = json.loads(path.read_text(encoding="utf-8")).get("keys", {})
    except (OSError, ValueError, AttributeError):
        log.warning("project_repair: cannot read the settings list %s; value ranges are not checked", path)
        return {}
    out: dict[str, tuple[str, float | None, float | None]] = {}
    for k, d in keys.items():
        if not isinstance(d, dict):
            continue
        t, lo, hi = d.get("type"), d.get("min"), d.get("max")
        if t in _NUMERIC_SCALAR | _NUMERIC_VECTOR and (lo is not None or hi is not None):
            out[k] = (t, lo, hi)
    return out


def _number(v: Any) -> float | None:
    """A setting's number, or None if it is not a plain one ("nil", "10%" of something, text)."""
    if not isinstance(v, str):
        return None
    s = v.strip()
    if s.endswith("%"):
        s = s[:-1]
    try:
        return float(s)
    except ValueError:
        return None


def _outside(value: Any, typ: str, lo: float | None, hi: float | None) -> bool:
    if typ in _NUMERIC_VECTOR:
        items = value if isinstance(value, list) else [value]
    else:
        # a percent-or-mm setting written as a percent is a different scale from its bound: leave it to Orca
        if typ == "coFloatOrPercent" and isinstance(value, str) and value.strip().endswith("%"):
            return False
        items = [value]
    for it in items:
        n = _number(it)
        if n is None:
            continue
        if (lo is not None and n < lo) or (hi is not None and n > hi):
            return True
    return False


def out_of_range(cfg: Mapping[str, Any], bounds: Mapping[str, tuple[str, float | None, float | None]]) -> list[str]:
    """The keys of ``cfg`` whose value lies outside the bounds Orca enforces, in file order."""
    return [k for k, v in cfg.items() if k in bounds and _outside(v, *bounds[k])]


def repair(src: Path, dst: Path, *, settings_for: str | None = None) -> Repair | None:
    """Write ``dst``, a copy of the 3MF ``src`` without the settings that Orca refuses; return what was removed.

    Returns None, and writes nothing, when there is nothing to remove or the file's settings cannot be read (a plain mesh,
    a project with no settings file, JSON we do not understand): the caller then slices the original, as before."""
    try:
        with zipfile.ZipFile(src) as zin:
            try:
                raw = zin.read(PROJECT_SETTINGS)
            except KeyError:
                return None
            cfg = json.loads(raw.decode("utf-8-sig"))
            if not isinstance(cfg, dict):
                return None
            bounds = load_bounds(schema_path_for(settings_for))
            bad_range = out_of_range(cfg, bounds)
            bad_known = [k for k in KNOWN_BAD_EMBEDDED if k in cfg and k not in bad_range and str(cfg[k]).strip() not in ("0", "")]
            if not bad_range and not bad_known:
                return None
            rep = Repair(dst, {k: cfg[k] for k in bad_range}, {k: cfg[k] for k in bad_known})
            for k in (*bad_range, *bad_known):
                del cfg[k]
            _copy_with(zin, dst, cfg)
            return rep
    except (zipfile.BadZipFile, ValueError, UnicodeDecodeError):
        return None            # not a project we can read: slice it as it is, and let Orca say what is wrong with it


#: What Bambu Studio's command line reads from a project's settings without checking it is there
#: (``src/BambuStudio.cpp:2148-2152`` and the printable height just after, v02.09.01.70): one missing is exit -11, no message.
def _ids(machine: Mapping[str, Any], process: Mapping[str, Any], filaments: list[Mapping[str, Any]],
         slots: int) -> dict[str, Any]:
    names = [str(f.get("name") or "filament") for f in filaments] or ["filament"]
    return {"printer_settings_id": str(machine.get("name") or "printer"),
            "print_settings_id": str(process.get("name") or "process"),
            "filament_settings_id": [names[min(i, len(names) - 1)] for i in range(max(1, slots))],
            "nozzle_diameter": machine.get("nozzle_diameter") or ["0.4"],
            "printable_height": machine.get("printable_height") or "250"}


def complete_ids(src: Path, dst: Path, machine_file: Path, process_file: Path, filament_files: list[Path]) -> Path | None:
    """Write ``dst``, a copy of the project ``src`` with the preset names, nozzle and height it does not state filled in
    from the presets it is about to be sliced with (which win anyway). None, and nothing written, when it lacks nothing or
    is not a project. The customer's file is never edited."""
    if src.suffix.lower() != ".3mf":
        return None
    try:
        with zipfile.ZipFile(src) as zin:
            if PROJECT_SETTINGS not in zin.namelist():
                return None
            cfg = json.loads(zin.read(PROJECT_SETTINGS).decode("utf-8-sig"))
            if not isinstance(cfg, dict):
                return None
            colours = cfg.get("filament_colour")
            want = _ids(json.loads(machine_file.read_text(encoding="utf-8")), json.loads(process_file.read_text(encoding="utf-8")),
                        [json.loads(f.read_text(encoding="utf-8")) for f in filament_files],
                        len(colours) if isinstance(colours, list) and colours else len(filament_files))
            missing = {k: v for k, v in want.items() if cfg.get(k) in (None, "", [])}
            if not missing:
                return None
            cfg.update(missing)
            _copy_with(zin, dst, cfg)
            return dst
    except (zipfile.BadZipFile, ValueError, UnicodeDecodeError):
        return None


def _copy_with(zin: zipfile.ZipFile, dst: Path, cfg: dict[str, Any]) -> None:
    """``dst``: every entry of ``zin`` byte for byte, with ``cfg`` as its project settings."""
    tmp = dst.with_suffix(dst.suffix + ".tmp")
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as out:
            for info in zin.infolist():
                data = zin.read(info.filename)
                if info.filename == PROJECT_SETTINGS:
                    data = json.dumps(cfg, indent=4, ensure_ascii=False).encode("utf-8")
                out.writestr(info, data)
        tmp.replace(dst)
    except BaseException:
        tmp.unlink(missing_ok=True)               # a half-written copy must not be left beside the real file
        raise
