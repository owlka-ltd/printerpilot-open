"""Where a Bambu Studio slice's PROJECT lives between the slice and the send.

The rest of the hub (queue, pre-flight, layer view, bed floor, kept copies) works on the plate's plain G-code, and the
queue copies and renames that file. The printer, though, must get Bambu Studio's own ``.gcode.3mf`` (its
``slice_info.config`` carries the filaments, the tool each is on and the object ids skip-object needs; the hub's own
wrapper, ``drivers/bambu_3mf.wrap``, carries one filament and refuses more). So the project is filed here under the MD5
of its plate G-code, the same checksum Bambu writes into ``Metadata/plate_1.gcode.md5``, and found again from any copy
of that G-code, whatever it has been renamed to. Beside it, a small JSON says what the slice was made for: the printer,
the trays the customer chose (``trays``) and each filament's tool.

Threat model: an ordinary mix-up (a copied, renamed or re-queued file). A G-code edited after slicing simply has no
project and is sent the old way (single filament only).
"""
from __future__ import annotations

import json
import os
import shutil
import time
import zipfile
from pathlib import Path
from typing import Any

from .. import paths
from .bambu_cli import md5_of

KEEP = 200


def root() -> Path:
    return paths.data_dir() / "slicer" / "bambu-projects"


def _paths(md5: str) -> tuple[Path, Path]:
    d = root()
    return d / f"{md5}.gcode.3mf", d / f"{md5}.json"


def remember(project: str | Path, meta: dict[str, Any]) -> str:
    """File ``project`` (a Bambu Studio .gcode.3mf) with ``meta``. -> the plate G-code's MD5 (its key)."""
    project = Path(project)
    with zipfile.ZipFile(project) as z:
        md5 = z.read("Metadata/plate_1.gcode.md5").decode().strip().upper()
    d = root()
    d.mkdir(parents=True, exist_ok=True)
    proj, side = _paths(md5)
    tmp = proj.with_suffix(".tmp")
    shutil.copyfile(project, tmp)
    os.replace(tmp, proj)
    side.write_text(json.dumps({**meta, "gcode_md5": md5, "filed_at": time.time()}), encoding="utf-8")
    _prune(d)
    return md5


def _prune(d: Path) -> None:
    sides = sorted(d.glob("*.json"), key=lambda p: p.stat().st_mtime)
    for s in sides[:max(0, len(sides) - KEEP)]:
        s.unlink(missing_ok=True)
        (d / (s.stem + ".gcode.3mf")).unlink(missing_ok=True)


def lookup(md5: str) -> tuple[Path, dict[str, Any]] | None:
    proj, side = _paths(md5.upper())
    if not (proj.is_file() and side.is_file()):
        return None
    try:
        return proj, json.loads(side.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def find_for(path: str | Path) -> tuple[Path, dict[str, Any]] | None:
    """The filed project for this file: a plain G-code (by its MD5) or a Bambu project (by its plate's MD5)."""
    p = Path(path)
    try:
        if zipfile.is_zipfile(p):
            with zipfile.ZipFile(p) as z:
                if "Metadata/plate_1.gcode.md5" not in z.namelist():
                    return None
                return lookup(z.read("Metadata/plate_1.gcode.md5").decode().strip())
        return lookup(md5_of(p))
    except (OSError, zipfile.BadZipFile, KeyError):
        return None
