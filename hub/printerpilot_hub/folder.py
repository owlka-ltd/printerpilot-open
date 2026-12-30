"""The customer's PrinterPilot folder: the one place their work lives, and the three-way question asked when a file
is opened from anywhere else.

Docs/HUB-API-CONTRACT.md, "The PrinterPilot folder". A default folder on the customer's computer where everything they open
or build lives until they explicitly delete it; opening a file from elsewhere asks whether to (1) MOVE it in, (2) put a COPY
in, or (3) LEAVE it where it is.

THREAT MODEL: this guards against ordinary mistakes: a disk that fills mid-copy, a name already taken at the
destination, an interrupted move, a customer who answers a prompt and forgets what they chose. It is not built to
resist a caller who is trying to defeat it. Every path the phone sends still goes through ``FileBrowser.resolve``,
so this is not a way to reach a file the browser would refuse.

THE RULES THAT PROTECT THE CUSTOMER'S WORK:
  * Nothing is moved or copied unless the customer chose it (``choose``). ``open`` never touches a file; it
    reports what to do. A file opened before this existed is not tidied.
  * A move is copy, verify, record, THEN remove the original (``safe_files``). Every failure before the last step
    leaves the original exactly where it was and says so.
  * Nothing at the destination is ever overwritten. A taken name gets the next free one, and the answer says so.
  * "Leave it where it is" is permanent: the hub never deletes such a file, including through the Library.

State (remembered answers, recents) is kept in ``<data>/folder_state.json``, NOT inside the customer's folder,
which holds only their files.
"""
from __future__ import annotations

import json
import os
import shutil
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import hostos, paths, safe_files, thumbnails, winshell
from .drivers.base import human_bytes
from .filebrowse import FileBrowseError, FileBrowser, _inside
from .library import (LIBRARY_ACCEPTED, LOC_FOLDER, LOC_IN_PLACE, LibraryError, LibraryStore, _KIND_WORDS,
                      safe_file_name)
from .library import _loc as _loc_of
from .print_queue import display_name

CHOICES = ("move", "copy", "leave")
MAX_RECENTS_KEPT = 200
RECENTS_SHOWN = 20
# The longest file name a rename may produce, in BYTES, matching `_name_for_save_as`: HFS+/APFS cap a name at 255
# bytes and a name near that limit is unreadable on a phone anyway.
MAX_FILE_NAME_BYTES = 200


class _EditedSinceCopy(Exception):
    pass


class FolderError(Exception):
    def __init__(self, status: int, reason: str, fix: str = ""):
        super().__init__(reason)
        self.status, self.reason, self.fix = status, reason, fix


def _iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _real(p: str | Path) -> str:
    return os.path.realpath(str(p))


class PrinterPilotFolder:
    def __init__(self, files: FileBrowser, library: LibraryStore, folder: Path | None = None, state: Path | None = None):
        self._files = files
        self._library = library
        self._folder = folder
        self._state = state
        self._lock = threading.RLock()

    # -- where things are
    @property
    def folder(self) -> Path:
        return self._folder if self._folder is not None else paths.printerpilot_folder()

    @property
    def state_path(self) -> Path:
        return self._state if self._state is not None else paths.folder_state_path()

    def ensure(self) -> Path:
        """The folder, created if it is not there yet. Creating an empty folder moves nothing of the customer's."""
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            reason, fix = safe_files.folder_unusable(e)
            raise FolderError(500, reason, fix) from None
        safe_files.sweep_stale_parts(self.folder)
        return Path(_real(self.folder))

    def info(self) -> dict[str, Any]:
        p = self.ensure()
        return {"path": str(p), "name": p.name, "exists": True}

    # -- the state file
    def _load(self) -> dict[str, Any]:
        try:
            raw = self.state_path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {"version": 1, "choices": {}, "recents": [], "designs": {}}
        except OSError as e:
            raise FolderError(500, "The hub could not read its list of your files.", f"Check the hub's disk. ({e.strerror})") from None
        try:
            doc = json.loads(raw)
            if not isinstance(doc.get("choices"), dict) or not isinstance(doc.get("recents"), list):
                raise ValueError("shape")
        except (ValueError, AttributeError):
            # Never treated as empty: that would forget which files were moved, and ask again about files that are
            # no longer where the customer last saw them.
            raise FolderError(500, "The hub's list of your opened files is damaged, so it was not changed.",
                              "Your files are untouched in their folders.") from None
        # `designs` arrived later than this file did, so a state file written before it is NORMAL and must not be
        # an error. A damaged one is normalised rather than refused because the worst it costs is one design
        # publishing a second file in the folder under a free name -- nothing is lost, and refusing the whole
        # state file would stop recents and remembered choices working for a map nothing else reads.
        if not isinstance(doc.get("designs"), dict):
            doc["designs"] = {}
        return doc

    def _save(self, doc: dict[str, Any]) -> None:
        p = self.state_path
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_name(p.name + ".tmp")
            tmp.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
            hostos.replace(tmp, p)
        except OSError as e:
            raise FolderError(500, "The hub could not save its list of your files.", f"Check the hub's disk. ({e.strerror})") from None

    # -- recents
    def touch(self, path: str | Path) -> None:
        """Record that the customer just worked on this file. Newest first, once per file."""
        with self._lock:
            doc = self._load()
            real = _real(path)
            doc["recents"] = [{"path": real, "at": _iso()}] + [r for r in doc["recents"] if r.get("path") != real]
            del doc["recents"][MAX_RECENTS_KEPT:]
            self._save(doc)

    def _touch_note(self, path: str | Path, notes: list[str]) -> None:
        try:
            self.touch(path)
        except FolderError as e:
            notes.append(f"{e.reason} It will not show under Recent files.")

    def recents(self, limit: int = RECENTS_SHOWN) -> list[dict[str, Any]]:
        """The last ``limit`` files the customer worked on, newest first. A file that is no longer there is not
        listed (it is not something they can work on), and is skipped BEFORE counting, so the list is the last
        ``limit`` files that exist, not the last ``limit`` events."""
        with self._lock:
            doc = self._load()
        folder = _real(self.folder)
        out: list[dict[str, Any]] = []
        for r in doc["recents"]:
            p = Path(str(r.get("path", "")))
            if not p.is_file():
                continue
            kind = _KIND_WORDS.get(p.suffix.lower(), "File")
            in_folder = _inside(_real(p), folder)
            where = "In your PrinterPilot folder" if in_folder else f"In {p.parent.name or str(p.parent)}"
            out.append({"path": str(p), "name": p.name, "opened_at": r.get("at"), "in_folder": in_folder,
                        "detail": f"{kind}, {human_bytes(p.stat().st_size)}. {where}."})
            if len(out) >= limit:
                break
        return out

    # -- the folder itself (docs/HUB-API-CONTRACT.md, "The PrinterPilot folder")
    def files(self, printed: dict[str, str] | None = None) -> dict[str, Any]:
        """EVERYTHING in the customer's PrinterPilot folder, with the dates they can sort by.

        So this is a LISTING OF A FOLDER, not a window over an event log. ``recents`` answers "what did you open
        through PrinterPilot", which is a different and much smaller question -- it had ONE entry while 24 of his
        models sat in the folder, because files copied in by Finder were never "opened" and so were never
        recorded. A list that can only show what it was told about will show one file again however it is sorted.

        Each file carries:
          ``modified``      -- ``st_mtime``. When the file last CHANGED. True for every file, so it is the date
                               that makes this list useful on the first day.
          ``last_opened``   -- the hub's own record of opening this file (the same record ``recents`` reads).
                               ``null`` for a file it has never opened. NOT ``st_atime``: see below.
          ``last_printed``  -- from the print ledger, supplied by the caller (``last_printed.attribute``), because
                               the ledger is not this class's to know about. ``null`` when no print can honestly
                               be attributed to this file.

        ``st_atime`` IS NOT USED AND MUST NOT BE. Measured on the user's own folder: all 24 files had an access time
        inside the SAME THREE SECONDS (14:17:45-48), the moment a bulk copy read them, and macOS's own "Date Last Opened"
        (``kMDItemLastUsedDate``) was null for every one. Access time is rewritten by anything that reads a file,
        including this hub generating a thumbnail, so it measures OUR activity and not the customer's. Sorting by it would
        have put the list in an arbitrary order and called it "last accessed", which is a worse failure than the one this
        method fixes: a wrong answer is harder to notice than a short list.

        Folders inside are not listed -- this is a flat list of work, not a file browser -- but they are COUNTED
        and reported in ``folders``, so a customer who has put models in a sub-folder is told they are there
        rather than silently shown fewer files than they have.
        """
        folder = self.ensure()
        try:
            listing = self._files.list_dir(str(folder))
        except FileBrowseError as e:
            raise self._fail(e) from None
        with self._lock:
            doc = self._load()
        opened = {_real(r.get("path", "")): r.get("at") for r in doc["recents"] if r.get("path")}
        printed = printed or {}

        out: list[dict[str, Any]] = []
        folders = 0
        for e in listing["entries"]:
            if e.get("is_dir"):
                folders += 1
                continue
            p = Path(str(e["path"]))
            # EVERY KIND THE LIBRARY ACCEPTS, not just the five the file BROWSER calls a model.
            #
            # `list_dir`'s `is_model` is `.3mf/.stl/.gcode/.gco/.gc`, and `LIBRARY_ACCEPTED` also takes `.step`, `.stp`
            # and `.obj` -- which `LibraryStore._place` puts straight into THIS folder. So a STEP download from Printables
            # (which happened: the user had one refused and the CAD kernel reads STEP natively) sat in the folder and this
            # listing did not count it. That is the "one file of twenty-four" bug in miniature, and it is also a model
            # missing from the ONLY list of his models. Found by an independent review of that change, not by a test.
            #
            # The browser's narrower list is left alone deliberately: it feeds the adapt flow, whose `INSPECTABLE`
            # is narrower still, and widening it there would offer to adapt a file the engine refuses.
            if p.suffix.lower() not in LIBRARY_ACCEPTED:
                continue
            size = e.get("size")
            if size is None:
                continue                     # `list_dir` omits it only for a thing that is not a plain file
            out.append({
                # `kind` comes from `list_dir` for the five it knows, and from the suffix for the three it does
                # not (STEP/STP/OBJ) -- a row with no kind at all would draw a blank icon and sort as "File".
                "path": str(p), "name": p.name, "kind": e.get("kind") or p.suffix.lower().lstrip("."),
                "kind_word": _KIND_WORDS.get(p.suffix.lower(), "File"),
                "size": size, "size_text": human_bytes(size),
                "modified": e.get("modified"),
                "last_opened": opened.get(_real(p)),
                "last_printed": printed.get(p.name),
                # Whether this file's FORMAT can carry a slicer's render, so the phone asks only for the rows that
                # could answer. A question about the format, not the contents: see `thumbnails.could_have_one`.
                "has_thumbnail": thumbnails.could_have_one(p.name),
            })
        return {"path": str(folder), "name": folder.name, "items": out, "folders": folders,
                "truncated": bool(listing.get("truncated"))}

    # -- saving (docs/HUB-API-CONTRACT.md, "The PrinterPilot folder")
    #
    # THE ONE RULE: an interrupted save must leave the ORIGINAL intact. Both routes therefore copy the new bytes
    # to a hidden part file inside the folder and VERIFY them (`safe_files.stage_copy`, SHA-256, source unchanged)
    # before anything at a real name is touched. Only then:
    #   save     -> `commit_over`, one atomic rename over the target. Every old byte or every new byte, never a mix.
    #   save_as  -> `publish`, which CANNOT replace a file: a taken name gets the next free one and says so.
    # A crash at any point before the rename leaves a `.pp-incoming-*.part` file, swept after an hour, and the
    # customer's file exactly as it was.
    def _name_for_save_as(self, raw: Any, src: Path) -> str:
        """A file name the customer may save as, or a refusal. A NAME, never a path: ``publish`` joins it onto the
        folder, so a separator or a ``..`` in here would write outside the folder."""
        if not isinstance(raw, str) or not raw.strip():
            raise FolderError(422, "A name is required to save a copy.", "Type a name for the new file.")
        name = raw.strip()
        if "/" in name or "\\" in name or "\x00" in name or name in (".", ".."):
            raise FolderError(422, "A file name cannot contain a slash.", "Use letters, numbers, spaces and dashes.")
        if name.startswith("."):
            raise FolderError(422, "A file name cannot start with a dot.", "Names starting with a dot are hidden on a Mac.")
        if len(name.encode("utf-8")) > 200:
            raise FolderError(422, "That name is too long.", "Use a shorter name.")
        # Keep the file readable as what it is: a 3MF saved as "my model" is a 3MF nothing can open.
        if Path(name).suffix.lower() != src.suffix.lower():
            name += src.suffix
        return name

    def _adapt_root(self) -> Path:
        """Where the hub writes the files it produces itself (``adapt/engine.py``: ``data_dir()/adapt/<id>/``)."""
        return paths.data_dir() / "adapt"

    def _source_file(self, raw: Any) -> Path:
        """The file whose bytes are being saved. TWO kinds are allowed and nothing else.

        THE EDITOR'S OUTPUT IS NOT BROWSABLE, and missing that broke Save entirely. When the customer prepares or
        changes a file, the hub writes the result to ``data_dir()/adapt/<id>/...`` -- inside ``~/.local/share``,
        which begins with a dot, so ``FileBrowser.model_file`` refuses it with *403 "Hidden files and folders are
        not shared."* Sending a save's source through the browser therefore failed EVERY real save while passing
        every test, because the tests put their source on a fake Desktop. So the hub's own adapt output is
        accepted explicitly.

        It is the ADAPT root, not the whole data directory: that directory also holds the ledger, the credentials
        store and the Library's files, and none of those is something a save should be able to copy into the
        customer's folder under a name of its choosing.

        Anything outside the adapt root still goes through the browser, so saving from one of the customer's own
        files is confined exactly as it was.
        """
        if not isinstance(raw, str) or not raw.strip() or "\x00" in raw or not os.path.isabs(raw):
            raise FolderError(422, "There is nothing to save.", "Prepare or change the file first.")
        real = Path(_real(raw))
        if _inside(str(real), _real(self._adapt_root())):
            if real.suffix.lower() not in _KIND_WORDS:
                raise FolderError(422, "That is not a model file.", "")
            if not real.is_file():
                # The hub clears old adapt working directories, so this is the ordinary "you left it too long".
                raise FolderError(404, "Your changed file is not there any more.",
                                  "Prepare or change the file again, then save it.")
            return real
        try:
            return Path(self._files.model_file(raw))
        except FileBrowseError as e:
            raise self._fail(e) from None

    def _target_file(self, raw: Any) -> Path:
        """The file being REPLACED. Always one of the customer's own, so always through the browser."""
        try:
            return Path(self._files.model_file(raw))
        except FileBrowseError as e:
            raise self._fail(e) from None

    def save(self, source: Any, target: Any) -> dict[str, Any]:
        """Make ``target`` hold the bytes of ``source``. ``target`` MUST already be a file in the PrinterPilot
        folder: this replaces the customer's file, so it is only ever done to one they are editing."""
        src = self._source_file(source)
        dest = self._target_file(target)
        with self._lock:
            folder = self.ensure()
            if not _inside(str(dest), str(folder)):
                raise FolderError(422, f"{dest.name} is not in your PrinterPilot folder, so Save cannot change it.",
                                  "Use Save as to put a copy in your PrinterPilot folder instead.")
            notes: list[str] = []
            try:
                part = safe_files.stage_copy(src, folder)
                safe_files.commit_over(part, dest)
            except safe_files.PlaceError as e:
                raise FolderError(500, e.reason, e.fix) from None
            try:
                self._library.register(f"mac:{_real(dest)}", dest, LOC_FOLDER)
            except (LibraryError, OSError):
                notes.append("The file is saved, but your Library list could not be updated.")
            self._touch_note(dest, notes)
            return {"saved": True, "path": str(dest), "name": dest.name, "renamed": False, "notes": notes}

    def save_as(self, source: Any, name: Any) -> dict[str, Any]:
        """Save ``source`` into the PrinterPilot folder under ``name``, leaving everything already there alone.
        A name already taken gets the next free one and ``renamed`` is true: nothing is ever replaced."""
        src = self._source_file(source)
        wanted = self._name_for_save_as(name, src)
        with self._lock:
            folder = self.ensure()
            notes: list[str] = []
            try:
                part = safe_files.stage_copy(src, folder)
                placed = safe_files.publish(part, folder, wanted)
            except safe_files.PlaceError as e:
                raise FolderError(500, e.reason, e.fix) from None
            final = placed.path
            if placed.renamed:
                notes.append(f"A file called {wanted} was already in your PrinterPilot folder, so this one was "
                             f"saved as {final.name}. Nothing was replaced.")
            try:
                self._library.register(f"mac:{_real(final)}", final, LOC_FOLDER)
            except (LibraryError, OSError):
                notes.append("The file is saved, but your Library list could not be updated.")
            self._touch_note(final, notes)
            return {"saved": True, "path": str(final), "name": final.name, "renamed": placed.renamed, "notes": notes}

    # -- opening
    def _fail(self, e: FileBrowseError) -> FolderError:
        return FolderError(e.status, e.reason, e.fix)

    def open(self, raw: Any) -> dict[str, Any]:
        """Decide what opening this file means. Never moves or copies anything.

        ``decision`` is one of: ``in_folder`` (already in the PrinterPilot folder), ``in_library`` (a file the hub
        already holds), ``remembered`` (the customer answered for this file before; ``path`` is where to work on it),
        or ``ask`` (show ``options`` and send the answer to ``choose``)."""
        if not isinstance(raw, str) or not raw.strip() or "\x00" in raw or not os.path.isabs(raw):
            raise FolderError(422, "path is required.", "Pick a file first.")
        notes: list[str] = []
        stale: str | None = None
        with self._lock:
            doc = self._load()
            real = _real(raw)
            rec = doc["choices"].get(real) or next((r for r in doc["choices"].values() if _real(r.get("path", "")) == real), None)
            if rec is not None:
                cur = Path(str(rec.get("path", "")))
                if cur.is_file():
                    self._touch_note(cur, notes)
                    return {"decision": "remembered", "choice": rec.get("choice"), "path": str(cur), "name": cur.name,
                            "notes": notes}
                stale = ("You chose to " + {"move": "move this file into", "copy": "keep a copy of this file in",
                                           "leave": "leave this file where it was, away from"}.get(str(rec.get("choice")), "use")
                         + " your PrinterPilot folder before, but that file is not there now, so you are being asked again.")
            entry = self._library.entry_for_path(raw)
            if entry is not None and rec is None:
                p = self._library.file_path(entry)
                if p is not None:
                    self._touch_note(p, notes)
                    return {"decision": "in_library", "path": str(p), "name": p.name, "notes": notes}
            try:
                src = Path(self._files.model_file(raw))
            except FileBrowseError as e:
                raise self._fail(e) from None
            folder = self.ensure()
            if _inside(str(src), str(folder)):
                self._touch_note(src, notes)
                return {"decision": "in_folder", "path": str(src), "name": src.name, "notes": notes}
            out = {"decision": "ask", "path": str(src), "name": src.name, "options": self._options(src, folder), "notes": notes}
            if stale:
                out["note"] = stale
            return out

    def _place_of(self, src: Path) -> dict[str, Any] | None:
        try:
            real = _real(src)
            best = None
            for pl in self._files.places():
                if _inside(real, pl["path"]) and (best is None or len(pl["path"]) > len(best["path"])):
                    best = pl
            return best
        except OSError:
            return None

    def _options(self, src: Path, folder: Path) -> list[dict[str, Any]]:
        """The three answers, each with what it will DO written out, so nothing is discovered after the choice."""
        where = src.parent.name or str(src.parent)
        result = safe_files.preview_name(folder, src.name)
        clash = (f" A file called {src.name} is already in the folder, so this one will be saved as {result}."
                 if result != src.name else "")
        place = self._place_of(src)
        cloud = (f" It will also disappear from {place['name']} on every device that syncs it."
                 if place and place.get("kind") == "cloud" else "")
        return [
            {"choice": "move", "title": "Move it to your PrinterPilot folder", "result_name": result,
             "consequence": f"The file leaves {where} and lives in your PrinterPilot folder from now on. "
                            f"Every future edit is made there.{cloud}{clash}"},
            {"choice": "copy", "title": "Put a copy in your PrinterPilot folder", "result_name": result,
             "consequence": f"The original in {where} is left untouched. Every future edit is made on the copy in "
                            f"your PrinterPilot folder.{clash}"},
            {"choice": "leave", "title": "Leave it where it is", "result_name": src.name,
             "consequence": f"Nothing is moved or copied. Edits are made to the file in {where}, and it is not kept "
                            f"in your PrinterPilot folder."},
        ]

    # -- choosing
    def choose(self, raw: Any, choice: Any) -> dict[str, Any]:
        """Carry out the customer's answer for one file, once. The ONLY place a file is moved or copied."""
        if choice not in CHOICES:
            raise FolderError(422, 'choice must be "move", "copy" or "leave".', "")
        try:
            src = Path(self._files.model_file(raw))
        except FileBrowseError as e:
            raise self._fail(e) from None
        if choice == "move" and os.path.islink(raw):
            # Moving would take the file the shortcut points at and leave the shortcut broken.
            raise FolderError(422, "That is a shortcut to a file somewhere else, so it cannot be moved.",
                              "Choose to put a copy in your PrinterPilot folder, or leave it where it is.")
        notes: list[str] = []
        with self._lock:
            folder = self.ensure()
            if _inside(str(src), str(folder)):
                raise FolderError(422, "That file is already in your PrinterPilot folder.", "Nothing needs to be moved.")
            doc = self._load()
            key = _real(src)
            old = doc["choices"].get(key)
            if old is not None and Path(str(old.get("path", ""))).is_file():
                raise FolderError(409, "You already chose what to do with this file.",
                                  "Reset that choice for the file first, then choose again.")
            if choice == "leave":
                final, renamed = src, False
                self._record(doc, key, choice, final)
            else:
                try:
                    before = src.stat()
                except OSError:
                    raise FolderError(404, "That file is not there any more.", "Go back and pick it again.") from None
                try:
                    part = safe_files.stage_copy(src, folder)
                    placed = safe_files.publish(part, folder, src.name.lstrip(".") or "model")
                except safe_files.PlaceError as e:
                    raise FolderError(500, e.reason, e.fix) from None
                final, renamed = placed.path, placed.renamed
                try:
                    self._record(doc, key, choice, final)
                except FolderError:
                    _unlink(final)          # nothing is recorded, so nothing may be left behind
                    raise
                if choice == "move":
                    try:
                        now = src.stat()
                        if (now.st_size, now.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
                            # Edited after it was verified and before it was removed: removing it would lose the edit.
                            raise _EditedSinceCopy()
                        hostos.unlink(src)
                    except FileNotFoundError:
                        # The original is already gone (a cloud-sync client removed it, say). That is the goal of a
                        # move, and the copy in the folder is now the ONLY copy: keep it and keep the record.
                        # Rolling back here would delete the customer's last copy.
                        pass
                    except _EditedSinceCopy:
                        self._undo_move(key, final, "The file changed while it was being moved, so nothing was changed.",
                                        "Your file is still where it was, with your latest edit. Try again.")
                    except OSError as e:
                        self._undo_move(key, final, "The original could not be moved, so nothing was changed.",
                                        "Your file is still where it was. Check you are allowed to change that folder. "
                                        f"({e.strerror})")
            if renamed:
                notes.append(f"A file called {src.name} was already in the folder, so this one was saved as {final.name}. "
                             "Nothing was replaced.")
            view = None
            try:
                view = self._library.register(f"mac:{key}", final, LOC_IN_PLACE if choice == "leave" else LOC_FOLDER)
            except (LibraryError, OSError):
                notes.append("The file is in place, but it could not be added to your Library list.")
            self._touch_note(final, notes)
            return {"decision": "chosen", "choice": choice, "path": str(final), "name": final.name,
                    "renamed": renamed, "library": view, "notes": notes}

    def _undo_move(self, key: str, final: Path, reason: str, fix: str) -> None:
        """The original is still in place and could not be removed: put the books back to "nothing happened" (no
        record, no stray copy) and say so. Only ever called while the original STILL EXISTS; if it does not, the
        copy is the only one and must never be deleted."""
        try:
            doc = self._load()
            doc["choices"].pop(key, None)
            self._save(doc)
            _unlink(final)
        except FolderError:
            raise FolderError(500, "The file was copied into your PrinterPilot folder but the original could not be "
                              "removed.", "Both copies are safe. Delete the original yourself if you want it gone.") from None
        raise FolderError(500, reason, fix)

    def _record(self, doc: dict[str, Any], key: str, choice: str, final: Path) -> None:
        doc["choices"][key] = {"choice": choice, "path": str(final), "name": final.name, "chosen_at": _iso()}
        self._save(doc)

    # -- renaming and deleting a file in the folder (docs/HUB-API-CONTRACT.md)
    #
    # Swipe-to-delete and long-press-rename were working features of the Library listing and nothing else offered them, so
    # the folder has to carry them or the collapse loses two things he asked to keep.
    #
    # THESE ARE NOT THE LIBRARY'S VERSIONS, and the difference matters:
    #   * `library.rename` changes a DISPLAY NAME and deliberately leaves the file alone, because the file's name
    #     is part of the `path` an adapt flow was already handed. Here the name IS the file's name -- there is no
    #     separate display name for a file in a folder -- so this renames on disk and then re-points everything
    #     that remembered the old path.
    #   * `library.delete` never deletes a file in this folder ("the file is deleted by the customer, in Finder").
    #     A swipe on a folder row has to actually remove the file or the gesture is a lie, so this one does -- by
    #     MOVING IT TO THE TRASH. See `paths.trash_dir`: a mis-swipe is the ordinary accident and the Trash is the
    #     undo every Mac customer already has. Nothing here ever unlinks a model.
    def _folder_file(self, raw: Any) -> Path:
        """One of the customer's own files, inside the PrinterPilot folder. Confinement is `FileBrowser.model_file`,
        exactly as for save, plus the folder check: these two routes may only touch the one folder."""
        try:
            p = Path(self._files.model_file(raw))
        except FileBrowseError as e:
            raise self._fail(e) from None
        if not _inside(str(p), str(self.ensure())):
            raise FolderError(422, f"{p.name} is not in your PrinterPilot folder, so it cannot be changed here.",
                              "Only files in that folder can be renamed or deleted from the app.")
        return p

    def _name_for_rename(self, raw: Any, src: Path) -> str:
        """The new file name, or a refusal. The KIND of file never changes: a model's suffix says what it is, and
        the slicer, the viewer and the adapt flow all read it, so a customer who types no suffix keeps theirs and
        one who types a different model suffix is refused rather than silently given a file that lies about its
        format."""
        if not isinstance(raw, str) or not raw.strip():
            raise FolderError(422, "A new name is required.", "Type a name for the file.")
        name = raw.strip()
        if "/" in name or "\\" in name or "\x00" in name or name in (".", ".."):
            raise FolderError(422, "A file name cannot contain a slash.", "Use letters, numbers, spaces and dashes.")
        if name.startswith("."):
            raise FolderError(422, "A file name cannot start with a dot.", "Names starting with a dot are hidden on a Mac.")
        keep = src.suffix
        typed = Path(name).suffix
        if typed.lower() in _KIND_WORDS:
            if typed.lower() != keep.lower():
                raise FolderError(422, f"{src.name} is a {_KIND_WORDS.get(keep.lower(), 'model file')} and renaming it "
                                       f"cannot turn it into a {_KIND_WORDS.get(typed.lower(), 'different kind')}.",
                                  f"Keep the {keep} ending, or leave the ending off and it is kept for you.")
            name = name[: -len(typed)] + keep
        else:
            name = name + keep
        if not Path(name).stem.strip(" ."):
            raise FolderError(422, "A file needs a name, not only an ending.", "Type a name for the file.")
        if len(name.encode("utf-8")) > MAX_FILE_NAME_BYTES:
            raise FolderError(422, "That name is too long.", "Use a shorter name.")
        return name

    def rename(self, raw: Any, new_name: Any) -> dict[str, Any]:
        """Rename one file in the PrinterPilot folder. NOTHING is ever replaced: a name already taken is refused
        and the file is left exactly as it was.

        A name already in use is rejected by LOOKING FIRST, not by the rename call itself, because `os.rename` on
        a POSIX filesystem silently destroys what is at the destination. That closes the accident (two files,
        one name typed by hand) and not a race, which is this module's stated threat model."""
        src = self._folder_file(raw)
        with self._lock:
            folder = self.ensure()
            # BEFORE THE FILE MOVES, because `entry_for_path` finds an entry by asking whether its file is still
            # there -- so once the rename has happened the old entry is unfindable and the Library would be left
            # pointing at a name that no longer exists. Found by `test_a_rename_re_points_...`, which failed on
            # exactly this when the lookup was after the move.
            entry = self._library_entry(src)
            wanted = self._name_for_rename(new_name, src)
            if wanted == src.name:
                return {"path": str(src), "name": src.name, "renamed": False, "notes": []}
            dest = folder / wanted
            # SAME FILE, DIFFERENT SPELLING, is not a clash. APFS is case-INSENSITIVE by default, so
            # `Turnip.3mf` -> `turnip.3mf` makes `dest.exists()` true about the very file being renamed, and
            # refusing it would tell the customer another file has that name when none does. `os.rename` onto
            # the same file is a no-op on the bytes and does change the case, which is what was asked for.
            if dest.exists() and not _same_file(dest, src):
                raise FolderError(409, f"A file called {wanted} is already in your PrinterPilot folder.",
                                  f"Pick another name. {src.name} was not changed.")
            try:
                hostos.rename(src, dest)
            except OSError as e:
                reason, fix = safe_files.folder_unusable(e)
                raise FolderError(500, f"{src.name} could not be renamed, so it was not changed. {reason}", fix) from None
            notes = self._retarget(src, dest, entry)
            return {"path": str(dest), "name": dest.name, "renamed": True, "notes": notes}

    def delete(self, raw: Any) -> dict[str, Any]:
        """Put one file in the PrinterPilot folder into the Mac's Trash. It is MOVED, never unlinked, so the
        customer can put it back the way they already know how.

        The answer says where the file went, in words, because "deleted" and "in the Trash" are different
        promises and only one of them is true."""
        src = self._folder_file(raw)
        with self._lock:
            self.ensure()
            entry = self._library_entry(src)              # before it moves; see `rename`
            final, where = self._move_out(src)
            notes = self._retarget(src, None, entry)
            if where == "held":
                notes.append(f"Your Mac's Trash could not be used, so the file was moved to {final.parent} instead. "
                             "It is not deleted.")
            if where == "recycle":
                return {"deleted": True, "name": src.name, "path": str(src), "trashed": True, "where": "Recycle Bin",
                        "note": (f"{src.name} is in the Recycle Bin. Empty the Recycle Bin to remove it for good, or open the "
                                 "Recycle Bin and choose Restore if you did not mean to."),
                        "notes": notes}
            return {"deleted": True, "name": src.name, "path": str(src), "trashed": where == "trash",
                    "where": str(final),
                    "note": (f"{src.name} is in your Mac's Trash. Empty the Trash to remove it for good, or drag it "
                             "back if you did not mean to." if where == "trash"
                             else f"{src.name} was moved to {final.parent}. It is not deleted."),
                    "notes": notes}

    def _move_out(self, src: Path) -> tuple[Path, str]:
        """Move ``src`` to the Trash, else to the hub's holding directory. Returns (where it is now, which one).
        `shutil.move` copies then removes when the two are on different volumes, so the file exists throughout:
        an interruption leaves the original, never a half file and no original.

        On Windows the file goes to the RECYCLE BIN or is not deleted: there is no holding-folder fallback, because "the Recycle
        Bin cannot take it" is answered in words and the file is left exactly where it was (`winshell.send_to_recycle_bin`)."""
        if winshell.use_recycle_bin():
            try:
                winshell.send_to_recycle_bin(src)
            except winshell.RecycleBinUnavailable as e:
                raise FolderError(500, e.reason, "Nothing was deleted. Delete it in File Explorer if you are sure.") from None
            return src, "recycle"
        for folder, kind in ((paths.trash_dir(), "trash"), (paths.deleted_holding_dir(), "held")):
            try:
                folder.mkdir(parents=True, exist_ok=True)
                dest = safe_files.free_name(folder, src.name)
                if dest is None:
                    continue
                hostos.move(src, dest)
                return dest, kind
            except (OSError, ValueError):
                # ValueError as well as OSError: a `PRINTERPILOT_TRASH_DIR` holding a NUL byte raises that from
                # `os.mkdir` rather than an OSError, and a misconfigured Trash must fall through to the holding
                # directory, not crash a delete that is still perfectly possible.
                continue
        raise FolderError(500, f"{src.name} could not be moved to the Trash, so it was NOT deleted.",
                          "Check the disk on your Mac, or delete it in Finder.")

    def _library_entry(self, src: Path) -> dict[str, Any] | None:
        """``src``'s Library entry, if it has one. A Library that cannot be read is not a reason to refuse a
        rename or a delete of the customer's own file, so it answers None and `_retarget` says so in a note."""
        try:
            return self._library.entry_for_path(str(src))
        except (LibraryError, OSError):
            return None

    def _retarget(self, old: Path, new: Path | None, entry: dict[str, Any] | None) -> list[str]:
        """Follow the file. Everything that remembered where it was is pointed at where it is now, or forgets it
        when it has gone: the recent-files record, any remembered move/copy/leave answer, and its Library entry.

        A failure here is reported as a NOTE and never undoes the rename or the delete -- the file has already
        moved, and claiming otherwise would be the worse lie. The caller puts the notes on screen.
        """
        notes: list[str] = []
        old_real, new_real = _real(old), (_real(new) if new is not None else None)
        try:
            doc = self._load()
            before = json.dumps(doc, sort_keys=True)
            doc["recents"] = [r for r in doc["recents"] if _real(r.get("path", "")) != old_real]
            if new_real is not None:
                doc["recents"].insert(0, {"path": new_real, "at": _iso()})
            for key, rec in list(doc["choices"].items()):
                if _real(rec.get("path", "")) != old_real:
                    continue
                if new is None:
                    doc["choices"].pop(key, None)
                else:
                    rec["path"], rec["name"] = str(new), new.name
            for did, rec in list(doc["designs"].items()):
                if not isinstance(rec, dict) or _real(str(rec.get("path", ""))) != old_real:
                    continue
                if new is None:
                    doc["designs"].pop(did, None)
                else:
                    doc["designs"][did] = _design_mark(new)
            if json.dumps(doc, sort_keys=True) != before:
                self._save(doc)
        except FolderError as e:
            notes.append(f"{e.reason} The file itself is where this change put it.")
        try:
            if entry is not None:
                cid = entry.get("client_id")
                if new is None:
                    self._library.delete(str(entry["id"]))
                elif isinstance(cid, str) and cid:
                    # `register` only takes the two locations a file the customer can see has. `_folder_file` has
                    # already proved this one is in the PrinterPilot folder, so "stored" here would be an
                    # inconsistent entry rather than a fact, and mapping it is how the Library stops disagreeing
                    # with the disk instead of raising at the customer.
                    loc = _loc_of(entry)
                    self._library.register(cid, new, LOC_IN_PLACE if loc == LOC_IN_PLACE else LOC_FOLDER,
                                           name=display_name(new.name))
        except (LibraryError, OSError) as e:
            notes.append(f"Your Library list still points at the old name ({e}).")
        return notes

    # -- a design the customer made, mirrored into the folder they can see
    def place_design(self, design_id: Any, name: Any, src: Path) -> dict[str, Any]:
        """Keep the newest build of one CAD design as a file in the customer's PrinterPilot folder.

        -- new models included. A design built here used to live ONLY in `<data>/cad/designs/<id>/`, inside
        `~/.local/share`, which is hidden: the one thing the customer made themselves was the one thing not in the
        folder they look in.

        ONE FILE PER DESIGN, not one per revision. The folder is a list of work, and a design with eleven
        versions is one piece of work; every version is still in the CAD store, which is the record. So the
        first build PUBLISHES (never replacing anything already there, whatever it is called) and remembers the
        file it got; later builds replace THAT file atomically.

        THE RECORD IS AN IDENTITY, NOT A NAME, and the first cut got this wrong. It remembered the path alone and
        reused it whenever a file was at it -- so a customer who deleted the design's file in Finder and then
        downloaded one of their own under that name had THEIRS replaced by the next build. Caught by
        `test_a_recorded_path_is_only_reused_while_it_is_still_that_designs_file`, which the first cut failed.
        The device and inode make the record mean "this file", so anything else at the name goes down the
        `publish` path, which cannot replace a thing.
        """
        did = str(design_id)
        with self._lock:
            folder = self.ensure()
            doc = self._load()
            recorded = doc["designs"].get(did)
            target: Path | None = None
            if isinstance(recorded, dict):
                p = Path(str(recorded.get("path") or ""))
                mark = _design_mark(p)
                if (mark is not None and mark == recorded and _inside(_real(p), str(folder))):
                    target = p
            try:
                part = safe_files.stage_copy(src, folder)
                if target is not None:
                    safe_files.commit_over(part, target)
                    final, renamed = target, False
                else:
                    placed = safe_files.publish(part, folder, safe_file_name(f"{name}.3mf"))
                    final, renamed = placed.path, placed.renamed
            except safe_files.PlaceError as e:
                raise FolderError(500, e.reason, e.fix) from None
            notes: list[str] = []
            # RE-RECORDED EVERY TIME, not only on the first build: `commit_over` is a rename, so the file at that
            # name has a NEW inode afterwards and a record kept from last time would no longer match it -- which
            # would send every build down the publish path and fill the folder with versions.
            mark = _design_mark(final)
            if mark is not None and doc["designs"].get(did) != mark:
                doc["designs"][did] = mark
                self._save(doc)
            try:
                self._library.register(f"design:{did}", final, LOC_FOLDER, name=str(name))
            except (LibraryError, OSError):
                notes.append("The design is in your PrinterPilot folder, but your Library list was not updated.")
            self._touch_note(final, notes)
            return {"path": str(final), "name": final.name, "renamed": renamed, "notes": notes}

    # -- changing your mind
    def forget(self, raw: Any) -> dict[str, Any]:
        """Forget the answer for one file, so the next time it is opened it asks again. Moves and deletes nothing.
        ``raw`` may be the original place or where the file lives now."""
        if not isinstance(raw, str) or not raw.strip() or not os.path.isabs(raw):
            raise FolderError(422, "path is required.", "Pick a file first.")
        with self._lock:
            doc = self._load()
            real = _real(raw)
            key = real if real in doc["choices"] else next(
                (k for k, r in doc["choices"].items() if _real(r.get("path", "")) == real), None)
            if key is None:
                raise FolderError(404, "There is no remembered choice for that file.", "")
            rec = doc["choices"].pop(key)
            self._save(doc)
        return {"forgotten": True, "origin": key, "path": rec.get("path"),
                "note": "The file was not moved or deleted. You will be asked again next time you open it."}

    def choices(self) -> list[dict[str, Any]]:
        with self._lock:
            doc = self._load()
        out = []
        for key, r in sorted(doc["choices"].items(), key=lambda kv: str(kv[1].get("chosen_at", "")), reverse=True):
            cur = Path(str(r.get("path", "")))
            out.append({"origin": key, "path": str(cur), "name": cur.name, "choice": r.get("choice"),
                        "chosen_at": r.get("chosen_at"), "exists": cur.is_file()})
        return out


def _same_file(a: Path, b: Path) -> bool:
    """Whether these two names are the SAME file on disk. True for two spellings of one name on a
    case-insensitive volume, which APFS is by default. False rather than raising when either cannot be stat'd:
    the caller is deciding whether to refuse, and "I could not tell" must not read as "they are the same"."""
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def _design_mark(p: Path) -> dict[str, Any] | None:
    """WHICH FILE a design's mirror is, as something that cannot be impersonated by a name.

    The path alone is not an identity: the customer can delete the file in Finder and download one of their own
    under the same name, and `place_design` would then have replaced theirs. The device and inode say "this
    file"; both change when the file is replaced or recreated, so a stale record stops matching rather than
    quietly pointing at a stranger.

    ``None`` when there is no file there to identify, which is the ordinary case before the first build.
    """
    try:
        st = p.stat()
    except OSError:
        return None
    if not p.is_file():
        return None
    return {"path": str(p), "dev": st.st_dev, "ino": st.st_ino}


def _unlink(p: Path) -> None:
    try:
        hostos.unlink(p)
    except OSError:
        pass
