"""Putting a customer's file somewhere else without ever losing it or overwriting anything.

THREAT MODEL: this guards against ordinary failures, not a hostile caller: a disk that fills halfway through a
copy, a destination that already holds a file of the same name, a source that is edited while it is being read,
a volume that cannot hard-link, a crash between two steps.

THE RULES, in the order they are enforced:

  1. The bytes are COPIED to a hidden part file inside the destination folder first. Nothing at the
     destination's real name exists until the copy is complete.
  2. The copy is VERIFIED by reading it back and comparing its SHA-256 to what was read from the source, and the
     source must not have changed (size and modified time) while it was being read. Any mismatch deletes the part
     file and raises; the original has not been touched.
  3. The part file is PUBLISHED under its name with an operation that fails when the name is taken (`os.link`,
     or an exclusive create where hard links are unavailable). It can never replace a file. When the name is
     taken the next free one is used ("benchy 2.3mf") and the caller is told, in `Placed.renamed`.
  4. Only the caller removes the original, and only after steps 1 to 3 succeeded.
"""
from __future__ import annotations

import hashlib
import os
import uuid
from dataclasses import dataclass
from pathlib import Path

from . import hostos

CHUNK = 1 << 20
MAX_NAME_TRIES = 10000


class PlaceError(Exception):
    """A file could not be put where it was asked to go. ``reason`` and ``fix`` are plain English."""

    def __init__(self, reason: str, fix: str = ""):
        super().__init__(reason)
        self.reason, self.fix = reason, fix


@dataclass
class Placed:
    path: Path
    renamed: bool          # True when the wanted name was taken and another was used
    wanted: str


def _fix_for(e: OSError) -> str:
    busy = hostos.busy_fix(e)
    if busy:               # another program has the file open (Windows)
        return busy
    if e.errno == 28:      # ENOSPC
        return "The Mac's disk is full. Free some space and try again."
    return f"Check that the PrinterPilot folder can be written to. ({e.strerror})"


def stage_copy(src: Path, folder: Path) -> Path:
    """Copy ``src`` into a hidden part file inside ``folder`` and verify it. Returns the part file.
    On ANY failure the part file is removed and PlaceError is raised; ``src`` is only ever read."""
    part = folder / f".pp-incoming-{uuid.uuid4().hex}.part"
    try:
        before = src.stat()
        h_src = hashlib.sha256()
        with src.open("rb") as r, part.open("wb") as w:
            while chunk := r.read(CHUNK):
                h_src.update(chunk)
                w.write(chunk)
            w.flush()
            os.fsync(w.fileno())
        after = src.stat()
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise PlaceError("The file changed while it was being copied, so nothing was moved.",
                             "Close the program that is editing it, then try again.")
        h_dst = hashlib.sha256()
        with part.open("rb") as r:
            while chunk := r.read(CHUNK):
                h_dst.update(chunk)
        if h_dst.digest() != h_src.digest() or part.stat().st_size != before.st_size:
            raise PlaceError("The copy did not match the original, so nothing was moved.",
                             "Your original is untouched. Try again.")
        return part
    except PlaceError:
        _quiet_unlink(part)
        raise
    except OSError as e:
        _quiet_unlink(part)
        raise PlaceError("The file could not be copied, so nothing was moved. Your original is untouched.", _fix_for(e)) from None


def _candidates(name: str):
    stem, dot, ext = name.rpartition(".")
    if not dot or not stem:
        stem, ext = name, ""
    yield name
    for n in range(2, MAX_NAME_TRIES):
        yield f"{stem} {n}.{ext}" if ext else f"{stem} {n}"


def free_name(folder: Path, name: str) -> Path | None:
    """A path in ``folder`` under ``name`` that nothing occupies yet, or None when every candidate is taken.

    For MOVING a file somewhere that is not the PrinterPilot folder -- the Mac's Trash, which very often already
    holds a file of the same name. ``publish`` is the right call for anything landing IN the folder: it reserves
    the name atomically and cannot replace a file. This only looks, so the caller must be one for which the
    ordinary accident (a same-named file already there) is the thing to avoid, not a race.
    """
    for cand in _candidates(name):
        p = folder / cand
        if not p.exists():
            return p
    return None


def publish(part: Path, folder: Path, name: str) -> Placed:
    """Give the finished part file its real name WITHOUT replacing anything. Consumes ``part``."""
    for i, cand in enumerate(_candidates(name)):
        dest = folder / cand
        try:
            os.link(part, dest)
        except FileExistsError:
            continue
        except OSError:
            # No hard links here (some external and network volumes). Reserve the name exclusively instead; the
            # only thing replaced is the empty placeholder this call just created.
            try:
                fd = os.open(dest, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
            except FileExistsError:
                continue
            except OSError as e:
                _quiet_unlink(part)
                raise PlaceError("The file could not be saved in the PrinterPilot folder. Your original is untouched.",
                                 _fix_for(e)) from None
            os.close(fd)
            try:
                hostos.replace(part, dest)
            except OSError as e:
                _quiet_unlink(dest)
                _quiet_unlink(part)
                raise PlaceError("The file could not be saved in the PrinterPilot folder. Your original is untouched.",
                                 _fix_for(e)) from None
            return Placed(dest, i > 0, name)
        _quiet_unlink(part)
        return Placed(dest, i > 0, name)
    _quiet_unlink(part)
    raise PlaceError("There are too many files with that name in the PrinterPilot folder.", "Rename some of them.")


def commit_over(part: Path, dest: Path) -> None:
    """Give the finished part file the name ``dest``, REPLACING what is there, in ONE step. Consumes ``part``.

    This is the only function in this module that may replace a customer's file, and it exists for SAVE -- the
    customer has asked for this file to become the new version of that one. ``publish`` is still the right call
    for everything else, including Save As, because it can never replace anything.

    WHY A RENAME AND NOT A WRITE. A save that opens the target and writes into it has destroyed the original the
    instant it writes its first byte: if the hub is killed, the disk fills, or the phone drops mid-save, what is
    left is half of one file and none of the other, and the customer's work is gone. ``os.rename`` over an
    existing name is atomic within a filesystem, so a reader of ``dest`` sees either every old byte or every new
    byte and never a mixture, and an interruption before it leaves the ORIGINAL untouched. ``part`` is created by
    ``stage_copy`` inside the PrinterPilot folder, which is the destination's folder for every save this hub makes.
    It is NOT guaranteed in general: a target inside a SUB-folder that is its own mount point is on another
    filesystem, and there ``os.replace`` raises ``EXDEV``. That is handled rather than assumed away -- the error
    below removes the part file and reports that nothing was changed, so the original survives that case too.

    The directory entry is flushed afterwards so the swap survives a power cut, not merely a crash of this
    process. A platform that will not let us fsync a directory is not a reason to fail: the rename has already
    happened and is already atomic.
    """
    try:
        hostos.replace(part, dest)
    except OSError as e:
        _quiet_unlink(part)
        raise PlaceError(f"{dest.name} could not be saved, so it was not changed. Your file is as it was.",
                         _fix_for(e)) from None
    try:
        fd = os.open(dest.parent, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def preview_name(folder: Path, name: str) -> str:
    """The name ``publish`` would use right now. A forecast for the prompt; the real answer is in ``Placed``."""
    for cand in _candidates(name):
        if not os.path.lexists(folder / cand):
            return cand
    return name


def _quiet_unlink(p: Path) -> None:
    try:
        hostos.unlink(p)
    except OSError:
        pass


def folder_unusable(e: OSError) -> tuple[str, str]:
    """(reason, fix) for a PrinterPilot folder that cannot be created or written. One wording, used by the folder
    routes AND by the download fallback, so the customer is never left to guess why they have no folder."""
    if isinstance(e, hostos.FileBusy):
        return ("Another program has that file open.", hostos.busy_fix(e) or "")
    if isinstance(e, PermissionError):
        return ("macOS has not let the hub use your PrinterPilot folder.",
                "On the Mac, open System Settings, Privacy & Security, Files and Folders (or Full Disk Access) and "
                "allow the PrinterPilot hub to use Documents.")
    return ("The hub could not use your PrinterPilot folder.", f"Check the Mac's disk. ({e.strerror})")


STALE_PART_SECONDS = 3600


def sweep_stale_parts(folder: Path) -> None:
    """Remove hidden part files a crash left behind mid-copy. They are ours (``.pp-incoming-*.part``), they are
    partial copies of a customer's file, and with iCloud Desktop & Documents on they would be uploaded. Only ones
    over an hour old: a younger one may be a copy in progress."""
    import time
    try:
        for p in folder.glob(".pp-incoming-*.part"):
            try:
                if time.time() - p.stat().st_mtime > STALE_PART_SECONDS:
                    hostos.unlink(p)
            except OSError:
                pass
    except OSError:
        pass
