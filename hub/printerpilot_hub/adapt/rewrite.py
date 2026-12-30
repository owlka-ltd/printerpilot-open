"""Build the adapted 3MF: the source's model and plate, the TARGET's settings.

The project settings are assembled from the target's own machine, process and filament presets, plus the carried
intent departures. Source settings are never copied across: those classed ``unknown`` are kept verbatim in a
sidecar inside the 3MF (``Metadata/printerpilot_adapt.json``), shown read-only and applied nowhere.
"""
from __future__ import annotations

import json
import re
import zipfile
import zlib
from pathlib import Path
from typing import Any, Callable

from ..slicer.profiles import ResolvedPreset
from ..slicer.runner import norm_value
from .materials import MaterialPlan
from .source import PROJECT_SETTINGS

MODEL_SETTINGS = "Metadata/model_settings.config"
MODEL_FILE = "3D/3dmodel.model"
SIDECAR = "Metadata/printerpilot_adapt.json"
_ARTIFACT = re.compile(r"^Metadata/(plate_\d+\.gcode(\.md5)?|slice_info\.config|plate_\d+\.json)$")
# `filament_id` is the preset's identity (a SCALAR string), not a per-slot value. Written into the project as a
# per-slot list it makes Orca 2.4.2 die with SIGSEGV right after loading the 3MF (measured against the real
# binary; found by bisecting a crashing adapted file down to this one key). Orca's own project export carries
# `filament_ids` instead, and never `filament_id`.
_FILAMENT_SKIP = {"compatible_printers", "compatible_printers_condition", "name", "type", "setting_id",
                  "instantiation", "inherits", "from", "filament_settings_id", "filament_id"}


def has_painting(path: Path) -> bool:
    """Does the model carry colours painted onto its surface by slot number?"""
    try:
        with zipfile.ZipFile(path) as z:
            for info in z.infolist():
                if not info.filename.lower().endswith(".model"):
                    continue
                tail = b""
                with z.open(info) as f:
                    while True:
                        chunk = f.read(1 << 20)
                        if not chunk:
                            break
                        buf = tail + chunk
                        if b"paint_color" in buf or b"mmu_segmentation" in buf:
                            return True
                        tail = buf[-32:]
    except (OSError, zipfile.BadZipFile, RuntimeError, zlib.error):
        return False
    return False


def assemble_config(machine: ResolvedPreset, process: ResolvedPreset, filaments: list[ResolvedPreset], *,
                    overrides: dict[str, Any], colours: list[str], flush_matrix: list[str],
                    source_version: str | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    """-> (project settings, diagnostics). ``filaments`` has one preset per project slot, in slot order."""
    cfg: dict[str, Any] = {}
    cfg.update(machine.settings)
    cfg.update(process.settings)
    m = len(filaments)
    keys: list[str] = []
    for p in filaments:
        for k in p.settings:
            if k not in _FILAMENT_SKIP and k not in keys:
                keys.append(k)
    for k in keys:
        col: list[Any] = []
        for p in filaments:
            v = p.settings.get(k, filaments[0].settings.get(k, ""))
            col.append(v[0] if isinstance(v, list) and v else ("" if isinstance(v, list) else v))
        cfg[k] = [str(x) for x in col]
    cfg["filament_settings_id"] = [p.name for p in filaments]
    cfg["printer_settings_id"] = machine.name
    cfg["print_settings_id"] = process.name
    if machine.settings.get("printer_model"):
        cfg["printer_model"] = machine.settings["printer_model"]
    cfg["filament_colour"] = list(colours)[:m] + ["#FFFFFF"] * max(0, m - len(colours))
    cfg["flush_volumes_matrix"] = list(flush_matrix)
    cfg["flush_volumes_vector"] = ["140"] * (2 * m)
    cfg["from"] = "project"
    cfg["name"] = "project_settings"
    cfg.pop("inherits", None)
    cfg.pop("different_settings_to_system", None)
    if source_version:
        cfg["version"] = source_version
    applied, skipped = {}, []
    for k, v in overrides.items():
        if k in cfg:
            cfg[k] = norm_value(v, cfg[k])
            applied[k] = cfg[k]
        else:
            skipped.append(k)
    return cfg, {"slots": m, "applied": applied, "not_in_profile": skipped}


def remap_extruders(xml: str, remap: dict[int, int]) -> str:
    """Rewrite per-object / per-part ``extruder`` metadata (1-based) through ``remap``. Objects that carry no
    extruder (so use slot 1) get one if slot 1 moves."""
    def sub(m: re.Match[str]) -> str:
        n = int(m.group(2))
        return f'{m.group(1)}{remap.get(n, n)}{m.group(3)}'
    xml = re.sub(r'(<metadata\s+key="extruder"\s+value=")(\d+)("\s*/?>)', sub, xml)
    if remap.get(1, 1) != 1:
        def add(m: re.Match[str]) -> str:
            block = m.group(0)
            if 'key="extruder"' in block.split("<part", 1)[0]:
                return block
            head_end = block.index(">") + 1
            return block[:head_end] + f'\n    <metadata key="extruder" value="{remap[1]}"/>' + block[head_end:]
        xml = re.sub(r"<object\b[^>]*>.*?</object>", add, xml, flags=re.S)
    return xml


# ---------------------------------------------------------------------------------------------- painted colours
# A colour PAINTED onto a model's surface is stored per triangle as a hex string (`paint_color` / `mmu_segmentation`
# on a <triangle>). It is the slicer's triangle-selector tree, read as nibbles FROM THE END OF THE STRING: a nibble's
# low two bits are the number of splits (0 = a leaf, n = n+1 children follow); a leaf's upper two bits are its state,
# where state 3 or more is written as 0b11 and a second nibble holding (state - 3). State n IS extruder n (1-based),
# state 0 is "not painted". Measured on Busy Gecko 3.0: all 55,826 paint strings in the file read to exactly their
# last nibble, and writing them back unchanged reproduced every one byte for byte.
_PAINT_ATTR = re.compile(rb'((?:paint_color|mmu_segmentation)=")([0-9A-Fa-f]*)(")')


def _paint_nibbles(s: str) -> list[int]:
    return [int(c, 16) for c in reversed(s)]


class PaintUnreadable(ValueError):
    """A painted-colour string that is not a well-formed tree. Never guessed at: the file is not written."""


def remap_paint_string(s: str, remap: dict[int, int]) -> str:
    """Rewrite the leaf states of one paint string through ``remap`` (1-based extruder -> 1-based extruder).
    Raises ``ValueError`` for a string that is not a well-formed tree, so a caller never writes half-understood data."""
    try:
        nib = _paint_nibbles(s)
    except ValueError:
        raise PaintUnreadable("paint string is not hex") from None
    out: list[int] = []
    pos = 0

    def node() -> None:
        nonlocal pos
        if pos >= len(nib):
            raise PaintUnreadable("paint string ends inside a node")
        n = nib[pos]
        pos += 1
        splits = n & 3
        if splits:
            out.append(n)
            for _ in range(splits + 1):
                node()
            return
        st = n >> 2
        if st == 3:
            if pos >= len(nib):
                raise PaintUnreadable("paint string ends inside a state")
            st = 3 + nib[pos]
            pos += 1
        st = remap.get(st, st) if st else 0
        if st < 3:
            out.append(st << 2)
        else:
            if st - 3 > 15:
                raise PaintUnreadable("state out of range")
            out.extend([0xC, st - 3])

    node()
    if pos != len(nib):
        raise PaintUnreadable("paint string has nibbles left over")
    return "".join(f"{x:X}" for x in reversed(out))


def remap_paint_bytes(data: bytes, remap: dict[int, int]) -> tuple[bytes, int]:
    """-> (data with every paint string remapped, how many strings changed). Raises ValueError on a malformed one."""
    changed = 0

    def sub(m: re.Match[bytes]) -> bytes:
        nonlocal changed
        old = m.group(2).decode()
        new = remap_paint_string(old, remap)
        if new != old.upper():
            changed += 1
        return m.group(1) + new.encode() + m.group(3)
    return _PAINT_ATTR.sub(sub, data), changed


_ORCA_TAG = re.compile(r'(<metadata\s+name="OrcaSlicer"\s*>)[^<]*(</metadata>)')
_APP_TAG = re.compile(r'<metadata\s+name="Application"\s*>[^<]*</metadata>')
_META_LINE = re.compile(r'[ \t]*<metadata\s+key="([^"]+)"\s+value="[^"]*"\s*/>[ \t]*\r?\n?')


def stamp_orca_version(xml: str, version: str) -> str:
    """Say in ``3D/3dmodel.model`` that this project was written for ``version`` of Orca.

    WHY. The Orca 2.4.2 command line refuses any 3MF whose saving slicer is NEWER than itself, with exit 232 and no
    message on stdout or stderr (the reason is only in ``--logfile``: "Version Check: File Version 2.6.0.51 not
    supported by current cli version 2.4.2"). The version it compares is the ``OrcaSlicer`` metadata tag when the
    file has one, and otherwise the version inside ``Application`` (``BambuStudio-02.06.00.51``). Measured: Bambu
    Studio 02.04.99 passes, 02.05.00 and up is refused, and an ``OrcaSlicer`` tag at or below the CLI's own version
    overrides the Application string. Every MakerWorld file saved by a current Bambu Studio is therefore
    unsliceable until it carries that tag. The tag is TRUE of the adapted file: its settings were rebuilt from the
    installed Orca's own profiles. Nothing outside this derived copy is touched."""
    if not re.fullmatch(r"[\w.\-]+", version or ""):
        return xml
    tag = f'<metadata name="OrcaSlicer">{version}</metadata>'
    if _ORCA_TAG.search(xml):
        return _ORCA_TAG.sub(lambda m: m.group(1) + version + m.group(2), xml, count=1)
    m = _APP_TAG.search(xml) or re.search(r"<model\b[^>]*>", xml)
    return xml if m is None else xml[:m.end()] + "\n " + tag + xml[m.end():]


def strip_object_settings(xml: str, drop: Callable[[str], bool]) -> tuple[str, dict[str, int]]:
    """Remove per-object / per-part setting overrides for which ``drop(key)`` is true, from ``model_settings.config``.
    -> (xml, {key: how many were removed}).

    WHY. Orca honours a setting written on an individual object, and it outranks every preset and the project
    config (measured: ``outer_wall_speed``/``outer_wall_acceleration`` on each object changed the predicted time of
    an adapted slice). The project settings are rebuilt from the target, but this file was copied across untouched,
    so a designer's per-object speed or acceleration, tuned on the SOURCE printer, reached the target and was
    reported as ``ready`` with nothing said. Only keys inside ``<object>`` blocks are considered: plate-level
    metadata is structure, not an override."""
    removed: dict[str, int] = {}

    def block(m: re.Match[str]) -> str:
        def one(mm: re.Match[str]) -> str:
            k = mm.group(1)
            if drop(k):
                removed[k] = removed.get(k, 0) + 1
                return ""
            return mm.group(0)
        return _META_LINE.sub(one, m.group(0))
    return re.sub(r"<object\b[^>]*>.*?</object>", block, xml, flags=re.S), removed


def write_adapted(src: Path, dst: Path, cfg: dict[str, Any], *, remap: dict[int, int], sidecar: dict[str, Any],
                  orca_version: str | None = None, drop_object_key: Callable[[str], bool] | None = None
                  ) -> dict[str, Any]:
    """Copy ``src`` to ``dst`` with the new project settings. Everything else is byte-for-byte, except that the
    model file is stamped with ``orca_version`` (see ``stamp_orca_version``) and per-object overrides for which
    ``drop_object_key`` is true are removed (see ``strip_object_settings``)."""
    tmp = dst.with_suffix(dst.suffix + ".tmp")
    try:
        return _write_adapted(src, dst, tmp, cfg, remap, sidecar, orca_version, drop_object_key)
    except BaseException:
        tmp.unlink(missing_ok=True)          # a half-written copy must not be left beside the real file
        raise


def _write_adapted(src, dst, tmp, cfg, remap, sidecar, orca_version, drop_object_key) -> dict[str, Any]:
    stripped: list[str] = []
    obj_dropped: dict[str, int] = {}
    wrote_cfg = False
    painted_changed = 0
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as out:
        for info in zin.infolist():
            name = info.filename
            if name == SIDECAR:
                continue
            if _ARTIFACT.match(name):
                stripped.append(name)
                continue
            data = zin.read(name)
            if name == PROJECT_SETTINGS:
                data = json.dumps(cfg, indent=4, ensure_ascii=False).encode("utf-8")
                wrote_cfg = True
            elif name == MODEL_SETTINGS:
                text = data.decode("utf-8")
                if drop_object_key is not None:
                    text, obj_dropped = strip_object_settings(text, drop_object_key)
                if any(k != v for k, v in remap.items()):
                    text = remap_extruders(text, remap)
                data = text.encode("utf-8")
            elif name.lower().endswith(".model"):
                if any(k != v for k, v in remap.items()) and (b"paint_color" in data or b"mmu_segmentation" in data):
                    data, n = remap_paint_bytes(data, remap)
                    painted_changed += n
                if name == MODEL_FILE and orca_version:
                    data = stamp_orca_version(data.decode("utf-8"), orca_version).encode("utf-8")
            out.writestr(info, data)
        if not wrote_cfg:
            out.writestr(PROJECT_SETTINGS, json.dumps(cfg, indent=4, ensure_ascii=False))
        out.writestr(SIDECAR, json.dumps(sidecar, indent=2, ensure_ascii=False, default=str))
    tmp.replace(dst)
    return {"slice_artifacts_stripped": stripped, "object_settings_dropped": obj_dropped,
            "painted_regions_remapped": painted_changed}


def read_sidecar(path: Path) -> dict[str, Any] | None:
    try:
        with zipfile.ZipFile(path) as z:
            return json.loads(z.read(SIDECAR))
    except (OSError, KeyError, ValueError, zipfile.BadZipFile):
        return None
