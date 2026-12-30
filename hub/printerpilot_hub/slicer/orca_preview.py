"""The OrcaSlicer PREVIEW: a newer Orca installed beside the normal one, used only when asked, to compare slices.

WHY. OrcaSlicer 2.5.0 is in beta. He asked for it to be installed side by side, "load its settings into the app behind a flag,
and compare slices of the real files for the U1 and SV08 Max", and NOT to switch the hub to 2.5 until 2.5.0 is released
stable. So this is additive and OFF by default:

* OFF (no flag file): nothing changes. Every slice uses the normal Orca (``runner.orca_binary()``), the normal settings
  list (``service.schema_choice()``), the normal profile folder and the normal ``--datadir``. A request that asks for the
  preview is refused in plain English. ``GET /v1/slicer/version`` says the preview is off.
* ON (``<config dir>/orca_preview`` exists): ``GET /v1/slicer/schema?orca=preview`` serves the preview's settings list,
  a slice request may carry ``"orca": "preview"``, and ``POST /v1/slicer/compare`` slices the same request on both and
  says what differs. The file's first non-blank line, if any, is the preview app's path (default
  ``DEFAULT_APP``); an empty file means the default. Delete the file to switch it off; no restart is needed.

WHAT A PREVIEW SLICE USES. The preview binary, the preview settings list (``data/preview/orca-schema-*.facts.json``, a subfolder
``service.bundled_schema_path`` never looks in), its own ``--datadir`` (``orca-preview-data``, never the normal one), and THE
NORMAL 2.4.2 JSON PROFILES. OrcaSlicer 2.5 ships its printer profiles as compiled ``.opc`` files that the hub cannot read
(measured: 71 ``.opc`` files and one ``.json`` in the 2.5.0-beta bundle), so a preview slice is "the 2.5 slicer on today's
presets", which is also the comparison that isolates the slicer itself.

THE VERSION GUARD STILL HOLDS ON BOTH PATHS (``orca_version.py``). A preview slice passes the preview list's tag as
``settings_for``, so the preview binary must match the preview list exactly as the normal binary must match the normal
list; a preview app that turns out to be some other version is refused the same way. Nothing here repoints
``ManifestStore``, ``runner.DEFAULT_ORCA``, the profile folder or ``runner.orca_datadir()``, and a preview slice is never
recorded as "last good".

RETIRED FOR NOW. 2.5.0 became stable and the hub moved to 2.5.1 for normal slicing (``orca_choice.py``), which also reads 2.5's
own presets (``orca_opc.py``), so the 2.5.0-beta list was removed from ``data/preview/``. With no preview list shipped the
preview is OFF whatever the flag file says (``read`` reports ``on: false`` and ``available: false``), so an app sees no preview
segment and no Compare button, and a request that still asks for it is refused saying there is no preview right now. The
machinery stays for the next release: put its list in ``data/preview/`` and set ``DEFAULT_APP``.

Threat model: accidents (a preview slice leaking into normal slicing, or a mismatched list), not a deliberate operator.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .. import paths
from . import orca_version

FLAG_FILE = "orca_preview"
DEFAULT_APP = "/Applications/OrcaSlicer-preview.app"      # no preview ships now (see RETIRED above)
PREVIEW_SCHEMA_DIR = Path(__file__).with_name("data") / "preview"
REFUSAL_STATUS = 409
PROFILES_NOTE = ("A preview slice uses the printer, print and filament presets of the OrcaSlicer PrinterPilot normally "
                 "slices with, not the preview's own.")
NO_PREVIEW = ("There is no OrcaSlicer preview at the moment: PrinterPilot slices with OrcaSlicer 2.5.1 now, so nothing "
              "was sliced with a preview. Normal slicing is not affected.")
NOT_FOR_PRINTING = ("This was sliced with the OrcaSlicer preview, which PrinterPilot does not use for normal slicing. It "
                    "is for comparing with the normal slice; nobody has checked it on a real print.")


def flag_path() -> Path:
    return paths.config_dir() / FLAG_FILE


def preview_schema_path() -> Path | None:
    """The preview settings list that ships with the hub (newest by name), or None."""
    d = PREVIEW_SCHEMA_DIR
    files = sorted(d.glob("orca-schema-*.facts.json")) if d.is_dir() else []
    return files[-1] if files else None


def preview_tag(path: Path | None = None) -> str | None:
    p = path or preview_schema_path()
    if p is None:
        return None
    try:
        tag = json.loads(p.read_text(encoding="utf-8")).get("orca_tag")
    except (OSError, ValueError, AttributeError):
        return None
    return str(tag) if tag else None


def binary_for(app: str | Path) -> str:
    """``/Applications/X.app`` -> its ``Contents/MacOS/OrcaSlicer``; any other path is taken to be the program itself."""
    p = Path(app).expanduser()
    if p.suffix == ".app":
        return str(p / "Contents" / "MacOS" / "OrcaSlicer")
    return str(p)


def datadir() -> Path:
    """The preview's own ``--datadir``: never the normal ``runner.orca_datadir()``, never Orca's own user data."""
    return paths.data_dir() / "slicer" / "orca-preview-data"


@dataclass(frozen=True)
class Preview:
    on: bool
    app: str
    binary: str
    schema_path: Path | None
    settings_for: str | None          # the preview list's orca_tag, e.g. "v2.5.0-beta"

    def to_dict(self) -> dict[str, Any]:
        return {"on": self.on, "available": self.schema_path is not None, "app": self.app, "binary": self.binary,
                "settings_for": orca_version.shown(self.settings_for) or None, "flag_file": str(flag_path()),
                "used_for_normal_slicing": False, "profiles_note": PROFILES_NOTE}


def read() -> Preview:
    """The flag as it is now. Never raises: an unreadable flag file is OFF."""
    f = flag_path()
    on = False
    app = DEFAULT_APP
    try:
        if f.is_file():
            on = True
            for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if line and not line.startswith("#"):
                    app = line
                    break
    except OSError:
        on = False
    sp = preview_schema_path()
    # No preview list ships (RETIRED above): off, whatever the flag file says, so no app offers what cannot run.
    return Preview(on and sp is not None, app, binary_for(app), sp, preview_tag(sp))


def refusal_off() -> tuple[str, str]:
    """(reason, fix) when a caller asks for the preview while it is off."""
    return ("The OrcaSlicer preview is switched off on this hub, so nothing was sliced with it. Normal slicing is not "
            "affected.",
            f"To try the preview, create an empty file named {FLAG_FILE} in {paths.config_dir()} (or put the preview "
            f"app's path in it; the default is {DEFAULT_APP}). Delete the file to switch it off again.")


def refusal_no_schema() -> tuple[str, str]:
    return ("The OrcaSlicer preview's settings list is missing from this install, so nothing was sliced with it.",
            "Reinstall or update PrinterPilot on the computer that runs the hub.")


def require() -> Preview:
    """The preview, or ``PreviewOff`` with the plain-English refusal."""
    p = read()
    if p.schema_path is None:
        raise PreviewOff(NO_PREVIEW, "Slice without asking for the preview.")
    if not p.on:
        raise PreviewOff(*refusal_off())
    if p.schema_path is None or p.settings_for is None:
        raise PreviewOff(*refusal_no_schema())
    return p


class PreviewOff(Exception):
    def __init__(self, reason: str, fix: str):
        super().__init__(reason)
        self.reason, self.fix = reason, fix


def wants_preview(value: Any) -> bool:
    """``orca`` in a request: absent / ``"normal"`` -> False; ``"preview"`` -> True; anything else -> ValueError."""
    if value in (None, "", "normal"):
        return False
    if value == "preview":
        return True
    raise ValueError('orca must be "preview" or left out.')


def schema_differences(normal: Any, preview: Any) -> dict[str, Any]:
    """Which settings the preview list adds, drops, or gives another type. Pure; takes two ``Schema`` objects."""
    a, b = normal.keys, preview.keys
    return {"new": sorted(set(b) - set(a)), "removed": sorted(set(a) - set(b)),
            "changed_type": {k: [a[k].type, b[k].type] for k in sorted(set(a) & set(b)) if a[k].type != b[k].type}}
