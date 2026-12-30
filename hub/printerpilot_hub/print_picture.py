"""A picture of the THING A PRINT MADE.

One question, answered in one place: given a print the hub recorded, what picture of it do we show? Every client asks
``GET /v1/prints/{print_id}/picture`` rather than working it out, because the old way (each client matching the print's
NAME against the PrinterPilot folder) found nothing for most prints: an SV08 or U1 job lives on the printer, and the
A1 reports a job name ("0.2mm layer, 2 walls, 15% infill") that is not a file name at all.

THE RULE (twice: first, then, with screenshots): A picture of the MODEL, always: the render inside the file, or one the hub draws. The camera is a separate button on a
printing job, and the photo of how a print came out lives in its details; it is NEVER a row's picture, not even as a last resort (old Bambu A1 jobs whose 3MF is gone
from the printer showed camera photos in the Jobs list; they now show the placeholder and a sentence). A generic icon only when there is no render at all, and then a
sentence says why. A tile never changes picture between refreshes.

THE ORDER, for every print, running or ended; the answer always says which one was used (``X-Picture-Source``):

0. THE MODEL FIRST. A print linked to the model it was made from (``print_files``) shows that model: the plate of copies, the
                 3MF's own picture (``project``), or the hub's solid drawing of the model (``drawn``). The G-code's layers are the
                 Layers view, opened on purpose. Only with no linked model does the order below apply.
1. ``embedded``  the slicer's own thumbnail inside the file (3MF preview, or the base64 block in G-code), found in the
                 PrinterPilot folder and the Library by name, then
2. ``project``   the picture in the 3MF the G-code was sliced from (``gcode_preview.from_source``), then
3. ``printer``   the render in the PRINTER'S OWN copy: Moonraker serves the G-code's thumbnail (asked for in the
                 background, 202 "being fetched" while it is coming, never a lesser picture because a printer is slow);
                 for a Bambu, the plate picture (``Metadata/plate_<n>.png``) the recorder read out of the FRONT of the
                 job's 3MF on the SD card (the same single read that yields the model title; ``drivers/zip_head.py``),
                 then
4. ``drawn``     a drawing the hub already made of that file (only a CACHED one, a request never starts a render), then
5. ``drawn`` a drawing the hub makes from the PRINTER'S copy of the G-code, when that copy has no thumbnail and the Mac has none
                 (none of a Snapmaker U1 G-codes carry one). Started only for a RUNNING print: one download of the file being
                 printed, then a drawing; 202 meanwhile (``server._printer_drawing``), then
6. ``none``      an honest placeholder that carries a SENTENCE saying why (``X-Picture-Why``). There is NO camera step:
                 ``camera`` is not a source any more, at either size, and a kept entry that says ``camera`` is a miss.

Queue items, queue candidates and files use the render sources only.

STABLE: a render of a file does not change while it prints, so a found render is remembered in memory for a running print
too (``RENDER_CACHE_MAX``, keyed printer + file name + size). A slow printer turns a render that was found into the same
render, and one that has not been found yet into a 202, not into a camera frame or ``none``.

THE FOLDER MATCH IS UNIQUE-OR-NOTHING, the rule ``JobsLogic.thumbnail`` already used on the phone: two files answering
to one name draw nothing, because a wrong picture labelled as the right one is worse than a gap.

A FINISHED PRINT'S PICTURE IS KEPT. Once a print has ended, the answer is written to ``print_pictures/`` (a few KB to a
few hundred KB each) so the history keeps its pictures after the model file is moved or deleted and after the
recorder clears old camera frames. A print still running is never kept: its best picture changes. Each kept picture
records the rule version it was chosen under (``RULE_VERSION``); one kept under an older rule is a miss.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

from . import hostos, thumbnails

SOURCES = ("embedded", "project", "drawn", "printer", "none")      # no "camera": see THE RULE above

_EXT = re.compile(r"(\.gcode\.3mf|\.3mf|\.gcode|\.gco|\.gc|\.stl)$", re.I)
_SIZE_OK = ("small", "large")


@dataclass
class Picture:
    data: bytes | None
    source: str                    # one of SOURCES
    why: str | None = None         # a sentence for the customer, set only when there is no picture
    pending: bool = False          # a drawing is on its way: ask again


def bare(name: str) -> str:
    """A print's name without its file extension, lower-cased and trimmed."""
    return _EXT.sub("", (name or "").strip()).strip().lower()


def match_local(file_name: str, candidates: Iterable[dict[str, Any]],
                stem: Callable[[str], str] | None = None) -> Path | None:
    """The ONE local file this print's name points at, or ``None``.

    ``candidates`` are ``{"name", "path"}`` dicts (the PrinterPilot folder, then the Library). An exact name wins;
    otherwise the name without its extension; otherwise the customer's own stem (``file_verdict.slice_stem``). At every
    step, more than one hit means "cannot tell" and stops the search rather than falling to a weaker rule."""
    rows = [c for c in candidates if c.get("path") and c.get("name")]
    if not (file_name or "").strip():
        return None
    for key in (lambda n: n, bare, (lambda n: stem(n) if stem else "")):
        want = key(file_name)
        if not want:
            continue
        hits = {str(c["path"]) for c in rows if key(c["name"]) == want}
        if len(hits) == 1:
            return Path(next(iter(hits)))
        if len(hits) > 1:
            return None
    return None


def no_picture_sentence(file_name: str, file_state: str | None = None, file_sentence: str | None = None,
                        printing: bool = False) -> str:
    """Why there is no picture of the model, in words a customer can read. The camera is not mentioned as a stand-in:
    it is never a picture of the model.

    It says the file is GONE only when the hub's own record of the print's file says so (``file_state`` "gone"), or for
    a finished print the hub has no record for at all. A copy that failed, or one not yet made, says THAT: the H3C's
    card said "the file is no longer on the printer" while the printer was listing it."""
    if not bare(file_name):
        return "The hub has no file name for this print, so there is no picture of the model."
    if file_state not in (None, "gone"):
        return ("There is no picture of this model yet. "
                + (file_sentence or "The hub has not copied this print's file from the printer yet.")).strip()
    if file_state is None and printing:
        return "There is no picture of this model yet: the hub has not copied this print's file from the printer."
    return ("There is no picture of this model: the file is no longer on the printer or on this Mac, "
            "and the hub never kept a render of it.")


# --------------------------------------------------------------------------------------------- the kept copy
#: THE CAP. Kept pictures are bounded by BYTES, and the oldest-written go first. 48 MiB is about 600 large embedded
#: renders or several thousand small ones; a history that outgrows it loses only the oldest pictures, which are then
#: worked out again from whatever still exists (a miss, not an error). This Mac has filled to 0 bytes before, so
#: nothing here is allowed to grow without a ceiling.
MAX_KEPT_BYTES = 48 * 1024 * 1024

#: Which picture rule a kept picture was chosen under. Rule 1 (no number was written) put the model render first; rule 2 put the
#: photo first. A kept entry without THIS number is a miss, so anything kept under rule 2 (which may be a camera frame) is worked
#: out again. Rule 3: the camera is never a row's picture; there is no camera step and no camera source. Rule 4: a print of several
#: copies shows the whole plate. A picture kept under rule 3 may be ONE copy of a plate (the Snapmaker U1's nine macaroons were kept
#: as one), so it is worked out again. Rule 5: a plate picture is drawn from one full-quality picture per copy, not a thinned share
#: of one triangle budget; a plate kept under rule 4 is speckled and is drawn again. Rule 6: a model drawing uses every triangle (up
#: to 2.5M) at 3x, not a fifth of them at 2x. Rule 7: the linked MODEL comes first, and no picture is ever the old height-rainbow
#: G-code drawing.
RULE_VERSION = 7


class Kept:
    """Finished prints' pictures, on disk. Atomic writes; a broken file is a miss, never an error."""

    def __init__(self, root: Path, max_bytes: int = MAX_KEPT_BYTES):
        self.root = root
        self.max_bytes = max_bytes

    def prune(self) -> int:
        """Delete oldest-written pictures until the folder is within its cap. Returns how many pictures went."""
        try:
            files = [(f.stat().st_mtime, f.stat().st_size, f) for f in self.root.iterdir() if f.suffix == ".img"]
        except OSError:
            return 0
        total = sum(sz for _, sz, _ in files)
        gone = 0
        for _, sz, f in sorted(files):
            if total <= self.max_bytes:
                break
            for victim in (f, f.with_suffix(".json")):
                try:
                    hostos.unlink(victim)
                except OSError:
                    pass
            total -= sz
            gone += 1
        return gone

    def _paths(self, print_id: str, size: str) -> tuple[Path, Path]:
        safe = re.sub(r"[^A-Za-z0-9._-]", "_", print_id)
        return self.root / f"{safe}.{size}.img", self.root / f"{safe}.{size}.json"

    def get(self, print_id: str, size: str) -> Picture | None:
        img, meta = self._paths(print_id, size)
        try:
            data = img.read_bytes()
            doc = json.loads(meta.read_text())
            source, rule = doc["source"], doc.get("rule")
        except (OSError, ValueError, KeyError):
            return None
        if not data or source not in SOURCES or source == "none" or rule != RULE_VERSION:
            return None          # an older rule, or a source that is not a picture of the model (e.g. "camera"), is a miss
        return Picture(data, source)

    def put(self, print_id: str, size: str, pic: Picture) -> None:
        if not pic.data or pic.pending or pic.source not in SOURCES or pic.source == "none":
            return
        img, meta = self._paths(print_id, size)
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            for dest, blob in ((img, pic.data), (meta, json.dumps({"source": pic.source, "rule": RULE_VERSION}).encode())):
                fd, tmp = tempfile.mkstemp(dir=self.root)
                with os.fdopen(fd, "wb") as f:
                    f.write(blob)
                hostos.replace(tmp, dest)
            self.prune()
        except OSError:
            pass                 # a picture that could not be kept is asked for again; nothing is lost

    def forget(self, print_id: str) -> None:
        for size in _SIZE_OK:
            for p in self._paths(print_id, size):
                try:
                    hostos.unlink(p)
                except OSError:
                    pass


def local_picture(path: Path, prefer: str, *, drawn: Callable[[Path], bytes | None] | None,
                  project: Callable[[Path, str], tuple[bytes, Path] | None] | None) -> tuple[bytes, str] | None:
    """(picture, source) for one local file, in the order embedded, project, drawn. Never starts a render."""
    data = thumbnails.extract(path, prefer)
    if data:
        return data, "embedded"
    if project is not None and path.suffix.lower() in (".gcode", ".gco", ".gc"):
        found = project(path, prefer)
        if found:
            return found[0], "project"
    if drawn is not None and path.suffix.lower() in (".3mf", ".stl"):
        data = drawn(path)
        if data:
            return data, "drawn"
    return None


def safe_size(raw: str | None) -> str:
    return raw if raw in _SIZE_OK else "small"
