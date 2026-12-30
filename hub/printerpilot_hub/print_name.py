"""What to CALL a print. Rows were titled "0.15mm layer, 1 walls, 19% infill".

The Bambu A1 reports a MakerWorld job by its slicer PROFILE name, not by the model's name, so eleven different prints
all arrive called "0.2mm layer, 2 walls, 15% infill". A name that is only slicer settings is not a name. The rule:

* A file name that LOOKS LIKE SETTINGS is shown as the model's real title when the hub has captured one (the ``Title``
  in the 3MF the printer is running), otherwise as "Unnamed model"; the settings words move to the detail line.
* The model's real title is, in order: the 3MF's ``Title``, then the name of its plate
  (``plater_name`` in ``Metadata/model_settings.config``) when the 3MF was read WHOLE and carries exactly one such name;
  otherwise nothing. A candidate that itself looks like slicer settings is skipped: those words are not a name.
* A file name the customer chose is NEVER replaced, even if a title is known, but it is CLEANED: no extension,
  underscores become spaces, repeated spaces collapse ("Macaroon_fidget-U1-9up" reads "Macaroon fidget-U1-9up").

``looks_like_settings`` must match ``PrintName.looksLikeSettings`` in ``PrinterPilot/Features/Jobs/JobsLogic.swift``
exactly; both test suites pin the same examples.

THREAT MODEL: this stops ACCIDENTAL confusing names. It is a display rule over names the customer's own slicer made; it is
not built to resist anything adversarial (a file deliberately named to look like settings, or a 3MF with a misleading
Title).
"""
from __future__ import annotations

import re
import zipfile
from pathlib import Path
from typing import Iterable, Mapping

UNNAMED = "Unnamed model"

_EXT = re.compile(r"(\.gcode\.3mf|\.gcode|\.gco|\.gc|\.3mf|\.stl)$", re.I)
_LAYER = re.compile(r"^(\d+_)?\d+(\.\d+)?\s*mm\s+layer\b")
_WALLS_INFILL = re.compile(r"\b\d+\s+walls?\b.*\b\d+(\.\d+)?%\s*infill\b")
_LEADING_INDEX = re.compile(r"^\d+_")


def looks_like_settings(stem: str) -> bool:
    s = (stem or "").lower()
    return bool(_LAYER.search(s) or _WALLS_INFILL.search(s))


def stem(file: str | None) -> str:
    """The base name without its slicer/model extension, trimmed."""
    base = (file or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
    return _EXT.sub("", base).strip()


def clean(stem_: str) -> str:
    """A real file name CLEANED for display: underscores become spaces and runs of spaces collapse. Must match
    ``PrintName.clean`` on the phone and ``print_name::clean`` on the Mac."""
    return " ".join((stem_ or "").replace("_", " ").split())


def display(file: str | None, title: str | None = None) -> tuple[str, str | None]:
    """(display_name, display_detail) for a print's file name and, if the hub captured one, the model's real title."""
    s = stem(file)
    if looks_like_settings(s):
        t = (title or "").strip()
        return (t or UNNAMED), _LEADING_INDEX.sub("", s)
    return (clean(s) or UNNAMED), None


_PLATER = re.compile(r'<metadata\s+key="plater_name"\s+value="([^"]*)"', re.I)


def _usable(candidate: str | None) -> str | None:
    t = " ".join((candidate or "").split())
    return t if t and not looks_like_settings(t) and t.lower() != UNNAMED.lower() else None


def choose_title(meta: Mapping[str, str] | None, plate_names: Iterable[str] = ()) -> str | None:
    """The model's real title from what a 3MF says about itself, or ``None``. Pure.

    Title, then the plate's name (``ProfileTitle`` is a slicer PROFILE's name, e.g. "AMS (2 Options)", not a model's); the plate name counts only when the file carries exactly ONE distinct
    non-empty plate name (with several, which one is this print is not known, and a guess is worse than "Unnamed model").
    A candidate that looks like slicer settings is skipped. Never invents a name."""
    meta = meta or {}
    for key in ("Title",):
        t = _usable(meta.get(key))
        if t:
            return t
    plates = {u for u in (_usable(n) for n in plate_names) if u}
    return next(iter(plates)) if len(plates) == 1 else None


def read_title(path: Path, *, whole: bool) -> str | None:
    """A 3MF's real title (``choose_title``). ``whole`` says the file is the complete 3MF; the plate name lives in
    ``Metadata/model_settings.config``, which a front-of-file read (``drivers/zip_head.py``) does not carry, so it is
    consulted only when ``whole`` is true. Best effort: an unreadable file is ``None``."""
    from .adapt import source as adapt_source
    meta = adapt_source._model_metadata(Path(path))
    plates: list[str] = []
    if whole:
        try:
            with zipfile.ZipFile(path) as z:
                plates = _PLATER.findall(z.read("Metadata/model_settings.config").decode("utf-8", "replace"))
        except (OSError, KeyError, zipfile.BadZipFile, RuntimeError):
            plates = []
    return choose_title(meta, plates)
