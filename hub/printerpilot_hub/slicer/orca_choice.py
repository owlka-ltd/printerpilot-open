"""Which OrcaSlicer the hub slices with: 2.5.1, or 2.4.2 while the way-back flag is set.

WHY. Compare OrcaSlicer 2.5 on his real files and do not switch the hub to 2.5 until 2.5.0 is released stable. 2.5.0 came out
stable and 2.5.1 so the hub now slices with 2.5.1, installed BESIDE 2.4.2 as ``/Applications/OrcaSlicer-2.5.1.app``. If a print
from 2.5.1 comes out wrong, the way back must be one small step and no reinstall, so 2.4.2 stays installed and a flag file returns
to it:

* NO FLAG (normal): ``CURRENT``, OrcaSlicer 2.5.1, its settings list ``orca-schema-v2.5.1.facts.json``, its own presets
  (read from the app's compiled ``.opc`` files by ``orca_opc.py``) and its own ``--datadir`` ``orca-data-2.5.1``.
* FLAG ``<config dir>/orca_use_2_4_2`` EXISTS: ``PREVIOUS``, OrcaSlicer 2.4.2 exactly as it was before the switch: its
  app ``/Applications/OrcaSlicer.app``, its list ``orca-schema-v2.4.2.facts.json``, its JSON presets and the ``--datadir``
  it always used (``orca-data``). The file's first non-blank line, if any, is the 2.4.2 app's path. Delete the file to
  go back to 2.5.1. No restart: every slice asks again (the same convention as ``orca_preview`` and
  ``printer_auto_recovery_off``).

The two never share a ``--datadir``: OrcaSlicer 2.5 writes preset caches into the data folder it is given, and 2.4.2
should never be handed a folder 2.5 has written into.

Everything that depends on the choice asks ``active()``: ``runner.orca_binary`` / ``runner.orca_datadir``,
``profiles.default_root`` (the presets of the app that will slice), ``service.bundled_schema_path`` /
``service.schema_choice`` (the list for that version) and ``manifest.default_app``. The version guard
(``orca_version.py``) is unchanged and still compares the app that will run against the list that will be used, so a
flag pointing at an app that is not 2.4.2 is refused in plain English, never sliced with the wrong list.

``PRINTERPILOT_ORCA_BIN`` (an operator's binary) still wins over both, as before; on Windows the installed Orca is found
by ``orca_install`` and only the settings list follows this choice.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .. import paths

FLAG_FILE = "orca_use_2_4_2"


@dataclass(frozen=True)
class Release:
    version: str          # as a person reads it, e.g. "2.5.1"
    app: str              # the Mac app bundle
    schema_file: str      # the bundled settings list (slicer/data/)
    datadir_name: str     # under <data dir>/slicer/
    can_mix: bool         # OrcaSlicer's "mixed colour" (colour mixing) exists from 2.5

    @property
    def tag(self) -> str:
        return "v" + self.version

    @property
    def binary(self) -> str:
        return binary_for(self.app)

    def datadir(self) -> Path:
        return paths.data_dir() / "slicer" / self.datadir_name


CURRENT = Release("2.5.1", "/Applications/OrcaSlicer-2.5.1.app", "orca-schema-v2.5.1.facts.json", "orca-data-2.5.1", True)
PREVIOUS = Release("2.4.2", "/Applications/OrcaSlicer.app", "orca-schema-v2.4.2.facts.json", "orca-data", False)


def binary_for(app: str | Path) -> str:
    """``/Applications/X.app`` -> its ``Contents/MacOS/OrcaSlicer``; any other path is taken to be the program itself."""
    p = Path(app).expanduser()
    if p.suffix == ".app":
        return str(p / "Contents" / "MacOS" / "OrcaSlicer")
    return str(p)


def flag_path() -> Path:
    return paths.config_dir() / FLAG_FILE


def back_on_previous() -> tuple[bool, str]:
    """(flag set?, the 2.4.2 app path). Never raises: an unreadable flag file is NOT set."""
    f = flag_path()
    app = PREVIOUS.app
    try:
        if not f.is_file():
            return False, app
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                app = line
                break
        return True, app
    except OSError:
        return False, app


def active() -> Release:
    """The release every slice uses right now."""
    on, app = back_on_previous()
    if not on:
        return CURRENT
    return PREVIOUS if app == PREVIOUS.app else Release(PREVIOUS.version, app, PREVIOUS.schema_file,
                                                        PREVIOUS.datadir_name, PREVIOUS.can_mix)


def to_dict() -> dict[str, Any]:
    """What ``GET /v1/slicer/version`` reports as ``orca_choice``."""
    r = active()
    back = r.version != CURRENT.version
    return {"version": r.version, "app": r.app, "normal_version": CURRENT.version, "set_back": back,
            "flag_file": str(flag_path()),
            "message": (f"This hub is set back to OrcaSlicer {r.version}. Delete {flag_path()} to return to "
                        f"OrcaSlicer {CURRENT.version}." if back else
                        f"This hub slices with OrcaSlicer {CURRENT.version}. To go back to OrcaSlicer {PREVIOUS.version}, "
                        f"create an empty file named {FLAG_FILE} in {paths.config_dir()}.")}


MIX_NEEDS_25 = ("Colour mixing needs OrcaSlicer 2.5, and this hub is set back to OrcaSlicer 2.4.2, so nothing was sliced. "
                "Normal slicing is not affected.")
MIX_NEEDS_25_FIX = f"To mix colours again, delete the file {FLAG_FILE} in the hub's settings folder."


def mix_capability() -> dict[str, Any]:
    """What ``GET /v1/slicer/version`` reports about colour mixing (``can_mix``, ``can_mix_reason``, ``can_mix_fix``).

    The apps offer "Mix a colour" on ``can_mix`` alone. Previously, they offered it only while the OrcaSlicer 2.5 PREVIEW
    was on; the preview was retired when 2.5.1 became the normal slicer, which hid mixing although the hub still slices a
    mix. True on 2.5.1; false, with the reason in plain English, while the way-back flag sends the hub to 2.4.2 (the same
    words a mixed slice is refused with then, ``service.mix_engine``). Reads only the flag file: no slicer runs."""
    if active().can_mix:
        return {"can_mix": True, "can_mix_reason": None, "can_mix_fix": None}
    return {"can_mix": False, "can_mix_reason": MIX_NEEDS_25.replace(", so nothing was sliced", ""),
            "can_mix_fix": MIX_NEEDS_25_FIX}


# ------------------------------------------------------------------------------------------- Compare
# COMPARE SETTINGS, BACK ON THE NORMAL SLICER (bring "Compare settings" back). It used to slice a file on the normal OrcaSlicer and
# on the 2.5 PREVIEW and say what differs (slicer/compare.py); it went away with the preview. The hub now keeps TWO real OrcaSlicers
# installed side by side (2.5.1, and 2.4.2 for the way-back flag), so a comparison is the same request on the one the hub slices with
# and on THE OTHER ONE, each with its own presets, settings list and --datadir, exactly as that version would slice it if the hub
# were switched to it. The apps gate their Compare button on ``can_compare`` the way "Mix a colour" is gated on ``can_mix``.

def other() -> Release:
    """The OrcaSlicer a comparison slices with: the one the hub is NOT slicing with now (2.4.2 normally; 2.5.1 while the
    way-back flag is set)."""
    return PREVIOUS if active().version == CURRENT.version else CURRENT


COMPARE_ON_WINDOWS = ("Compare slices a file on two versions of OrcaSlicer installed side by side, and on Windows "
                      "PrinterPilot installs only one.")


def compare_capability(*, windows: bool = False) -> dict[str, Any]:
    """What ``GET /v1/slicer/version`` reports about Compare for an OrcaSlicer printer: ``can_compare``, the reason and fix
    when it cannot, and ``compare_with`` (the other version, e.g. "2.4.2") / ``compare_name`` for the button. Reads only
    the flag file and whether the other app's program exists: no slicer runs. The version check of that app is the
    service's (``SlicerService.compare_capability_for``)."""
    a, o = active(), other()
    out: dict[str, Any] = {"compare_with": o.version, "compare_name": f"OrcaSlicer {o.version}",
                           "compare_engine": "orcaslicer", "can_compare_fix": None, "can_compare_reason": None,
                           "compare_note": None}
    if windows:
        return {**out, "can_compare": False, "can_compare_reason": COMPARE_ON_WINDOWS}
    if not Path(o.binary).is_file():
        return {**out, "can_compare": False,
                "can_compare_reason": (f"Compare slices this on OrcaSlicer {a.version} and on OrcaSlicer {o.version}, and "
                                       f"OrcaSlicer {o.version} is not installed on the computer that runs the hub."),
                "can_compare_fix": f"Install OrcaSlicer {o.version} at {o.app} to compare."}
    return {**out, "can_compare": True}
