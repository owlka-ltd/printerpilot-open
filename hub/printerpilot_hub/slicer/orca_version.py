"""Is the OrcaSlicer that will slice the one PrinterPilot's settings list was made for?

WHY THIS EXISTS. The hub serves a settings list (the schema) made from ONE Orca release: the bundled
``orca-schema-v2.4.2.facts.json``, or a generated or operator-chosen one, each carrying ``orca_tag``. Orca is DETECTED on the
customer's computer, never bundled, so nothing stopped a customer installing OrcaSlicer 2.5 (134 new settings, one removed,
and in its own words "expect every print's G-code to change") and getting a slice nobody had measured against a list that
does not describe it. Now:

* EQUAL versions slice as before.
* A DIFFERENT version is refused, in plain English naming both versions, before Orca is started. That refusal lives in
  ``runner.slice`` and ``runner.export_3mf`` -- the only two places the hub starts Orca to slice or to prepare a model -- so
  every route (slice, ask, adapt, chat, CAD print time, fuse, calibration, per-object settings, painting, the settings
  check run and the size estimate) is covered by the same comparison. ``SlicerService.submit`` and ``submit_calibration``
  ask the same question first so the caller gets an HTTP 409 instead of a failed job.
* A version that CANNOT BE READ is NOT refused. It is not proven to be different, and on Windows the version comes from the
  installer's registry entry or from asking Orca itself, either of which can be missing (a portable copy) or time out (a busy
  PC); refusing then would stop a customer whose Orca is in fact the right one. It is reported instead
  (``matches: null`` and a sentence) in ``GET /v1/slicer/schema`` and ``GET /v1/slicer/version`` and as a job warning.

COMPARED IN FULL. A leading ``v`` is dropped (``v2.4.2`` is the schema's tag, ``2.4.2`` what the app says) and case is
ignored, but the patch number and any pre-release suffix count: ``2.5.0-beta`` is not ``2.5.0``. The 2.5.0 beta's own
build sets ``MACOSX_BUNDLE_SHORT_VERSION_STRING`` to ``SoftFever_VERSION``, which is ``"2.5.0-beta"`` at the ``v2.5.0-beta``
tag (``version.inc``, read from the source, not from an installed copy), so a Mac with the beta reads ``2.5.0-beta``. A
fourth component of zero (``2.4.2.0``, a shape a Windows registry entry can take) is the same version as ``2.4.2``.

THE VERSION IS READ FROM THE PROGRAM THAT WILL RUN, not from ``/Applications`` regardless: on a Mac the ``.app`` around the
binary (so an operator's ``PRINTERPILOT_ORCA_BIN`` pointing at a 2.5 copy is checked as 2.5), on Windows
``orca_install.installed_version`` for the binary's folder. A Mac binary outside an app bundle has no Info.plist and is
"unknown". Reads are cached by the file's size and mtime; the Windows read can start Orca (up to 30 s), so callers on the
event loop use ``asyncio.to_thread``.
"""
from __future__ import annotations

import json
import plistlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import orca_install

REFUSAL_STATUS = 409
_plist_cache: dict[tuple[str, int, int], str | None] = {}
_tag_cache: dict[tuple[str, int, int], str | None] = {}


def normalise(v: Any) -> str | None:
    """``"v2.4.2"`` -> ``"2.4.2"``; ``"2.5.0-Beta"`` -> ``"2.5.0-beta"``; ``"2.4.2.0"`` -> ``"2.4.2"``; unreadable -> None."""
    s = str(v or "").strip()
    if s[:1] in ("v", "V") and s[1:2].isdigit():
        s = s[1:]
    if not s or s.lower() == "unknown":
        return None
    m = re.match(r"^(\d+(?:\.\d+)*)(.*)$", s)
    if m:
        parts = m.group(1).split(".")
        while len(parts) > 3 and int(parts[-1]) == 0:
            parts.pop()
        s = ".".join(parts) + m.group(2)
    return s.lower()


def shown(v: str | None) -> str:
    """The version as a person reads it: no leading ``v``."""
    s = str(v or "").strip()
    return s[1:] if s[:1] in ("v", "V") and s[1:2].isdigit() else s


@dataclass(frozen=True)
class VersionCheck:
    installed: str | None          # as read, without a leading "v"; None when it could not be read
    settings_for: str | None       # the served settings list's Orca version, without a leading "v"; None if there is none
    matches: bool | None           # None = could not tell (nothing is refused for that)
    message: str = ""
    fix: str = ""

    @property
    def refuses(self) -> bool:
        return self.matches is False

    def to_dict(self) -> dict[str, Any]:
        return {"installed": self.installed, "settings_for": self.settings_for, "matches": self.matches,
                "message": self.message, "fix": self.fix}


def _computer() -> str:
    return "PC" if orca_install.on_windows() else "Mac"


def compare(installed: str | None, settings_for: str | None) -> VersionCheck:
    """THE comparison. Every slicing route ends here (``check_binary``)."""
    inst, want = shown(installed) or None, shown(settings_for) or None
    if normalise(want) is None:
        # No settings list at all: the hub already says so wherever the list is needed. Nothing to compare against.
        return VersionCheck(inst if normalise(inst) else None, None, None,
                            "PrinterPilot's list of slicer settings is missing, so it cannot check which OrcaSlicer "
                            "version it was made for.", "Reinstall or update PrinterPilot on the computer that runs it.")
    if normalise(inst) is None:
        return VersionCheck(None, want, None,
                            f"PrinterPilot could not tell which version of OrcaSlicer is installed on this {_computer()}, "
                            f"so it cannot check that it matches PrinterPilot's settings list, which is for OrcaSlicer "
                            f"{want}. Slicing still works, but a different version could give results nobody has checked.",
                            f"If you are not sure you have OrcaSlicer {want}, install it from {orca_install.DOWNLOAD_PAGE}.")
    if normalise(inst) == normalise(want):
        return VersionCheck(inst, want, True, f"OrcaSlicer {inst} matches PrinterPilot's settings list.", "")
    how = (f"download the Windows installer for OrcaSlicer {want} from {orca_install.DOWNLOAD_PAGE} and run it"
           if orca_install.on_windows() else
           f"download OrcaSlicer {want} for macOS from {orca_install.DOWNLOAD_PAGE} and put it in your Applications "
           "folder in place of the copy that is there now")
    return VersionCheck(
        inst, want, False,
        f"This {_computer()} has OrcaSlicer {inst} installed, but PrinterPilot's settings list is for OrcaSlicer {want}. "
        "Slicing with a mismatched list could produce a print nobody has checked, so PrinterPilot won't slice until "
        "they match.",
        f"Install OrcaSlicer {want} on this {_computer()}: {how}, then slice again. Or keep OrcaSlicer {inst} and "
        "wait for a PrinterPilot update with a settings list for it.")


def app_bundle(binary: str | Path) -> Path | None:
    """``/Applications/X.app/Contents/MacOS/OrcaSlicer`` -> ``/Applications/X.app``; anything else -> None."""
    p = Path(binary)
    if p.parent.name == "MacOS" and p.parent.parent.name == "Contents" and p.parent.parent.parent.suffix == ".app":
        return p.parent.parent.parent
    return None


def _read_plist_version(plist: Path) -> str | None:
    try:
        st = plist.stat()
    except OSError:
        return None
    key = (str(plist), st.st_mtime_ns, st.st_size)
    if key not in _plist_cache:
        try:
            info = plistlib.loads(plist.read_bytes())
            v = str(info.get("CFBundleShortVersionString") or info.get("CFBundleVersion") or "").strip() or None
        except (OSError, plistlib.InvalidFileException, ValueError):
            return None                       # not cached: a half-written plist during an update is read again next time
        _plist_cache[key] = v
    return _plist_cache[key]


def installed_version(binary: str | Path) -> str | None:
    """The version of the Orca at ``binary``, or None when it cannot be told. Never raises. May start Orca on Windows."""
    try:
        if orca_install.on_windows():
            return orca_install.installed_version(orca_install.app_folder(binary))
        app = app_bundle(binary)
        return _read_plist_version(app / "Contents" / "Info.plist") if app is not None else None
    except Exception:                         # noqa: BLE001 - "could not tell" is an answer, never a crash
        return None


def served_settings_version() -> str | None:
    """``orca_tag`` of the settings list the hub serves now (``service.schema_choice``), or None if there is none."""
    from .service import schema_choice        # local: service imports runner, which imports this module
    p = schema_choice()[0]
    try:
        st = p.stat() if p is not None else None
    except OSError:
        st = None
    if p is None or st is None:
        return None
    key = (str(p), st.st_mtime_ns, st.st_size)
    if key not in _tag_cache:
        try:
            tag = json.loads(p.read_text(encoding="utf-8")).get("orca_tag")
        except (OSError, ValueError, AttributeError):
            return None
        _tag_cache[key] = str(tag) if tag else None
    return _tag_cache[key]


def check_binary(binary: str | Path, settings_for: str | None = None) -> VersionCheck:
    """Blocking (see the module note): call it with ``asyncio.to_thread`` from the event loop.

    ``settings_for`` is the ``orca_tag`` of the settings list THIS slice is made with. Left out (every ordinary slice), it
    is the list the hub serves. The OrcaSlicer preview (``orca_preview.py``) passes its own list's tag, so a preview
    slice is compared against the list it really uses: the preview binary must match the preview list exactly as the
    normal binary must match the normal one. It never skips the comparison."""
    return compare(installed_version(binary), settings_for if settings_for is not None else served_settings_version())
