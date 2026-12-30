"""The customer's Library: the models they have added, plus the designs they made with the CAD engine.

docs/HUB-API-CONTRACT.md, "Library". Two stores feed one list:
  * models added through ``POST /v1/library/models`` (share sheet, import, bookmarks): kept here, in
    ``<data>/library/``: an ``index.json`` and one folder per model holding the file as received;
  * CAD designs: NOT copied. They are read from the CAD store at list time, so there is one record of a
    design and the Library can never disagree with it.

THREAT MODEL: this guards against ordinary mistakes (a re-sent upload, a file deleted by hand, a damaged index,
an awkward file name). It is not built to resist a caller who is trying to get round it.

Nothing is invented. A size is reported only when the file is on disk to measure; there is no print time and no
thumbnail for a stored file because nothing here knows them.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import hostos, paths, safe_files
from .adapt.engine import INSPECTABLE
from .drivers.base import human_bytes
from .print_queue import display_name

_BAD = re.compile(r"[^A-Za-z0-9 ._()+-]+")
# WHAT THE LIBRARY HOLDS is wider than what the adapt flow can inspect (`INSPECTABLE`, which reads meshes and G-code). A
# STEP download from Printables was refused as "not a single model file". The CAD kernel (build123d on Open CASCADE)
# reads STEP natively, so STEP/STP and OBJ are kept here; the adapt flow keeps its own narrower list and says so when it
# is handed one of these.
LIBRARY_ACCEPTED = INSPECTABLE + (".step", ".stp", ".obj")
# WHERE A MODEL'S FILE LIVES, which decides what deleting it from the Library may touch: "stored" the hub's own copy
#   under <data>/library/files (the only kind before this change). Deleting removes it. "folder" a file in the
#   customer's PrinterPilot folder. It is the customer's, in a folder they can see, so a
#              Library delete takes it off the list and does NOT delete it.
#   "in_place" a file the customer chose to LEAVE where it was (Desktop, Downloads, a cloud drive). Never deleted
#              by the hub, whatever happens to its Library entry.
# Only "stored" is ever deleted by this module. An entry with no `location` is "stored".
LOC_STORED, LOC_FOLDER, LOC_IN_PLACE = "stored", "folder", "in_place"
DESIGN_PREFIX = "design-"
#: An entry the hub kept because a printer printed it (print_files.py), not because the customer added it.
ORIGIN_PRINTER = "printer"
#: The only fields `set_fields` may write: the links between a print's file and its model.
PRINT_FILE_FIELDS = ("origin", "printed_on", "printer_file", "source_model_id", "sha256")
MAX_NAME = 200
_KIND_WORDS = {".3mf": "3MF file", ".stl": "STL file", ".gcode": "G-code file", ".gco": "G-code file",
               ".gc": "G-code file", ".step": "STEP file", ".stp": "STEP file", ".obj": "OBJ file"}


class LibraryError(Exception):
    def __init__(self, status: int, reason: str, fix: str = ""):
        super().__init__(reason)
        self.status, self.reason, self.fix = status, reason, fix


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def safe_file_name(raw: str) -> str:
    """One plain file name: no folders, no odd characters, never empty, kept short. The suffix is kept."""
    base = Path(str(raw).replace("\\", "/")).name
    stem, dot, ext = base.rpartition(".")
    if not dot:
        stem, ext = base, ""
    stem = _BAD.sub("_", stem).strip(" .") or "model"
    ext = _BAD.sub("", ext).lower()[:8]
    return f"{stem[:100]}.{ext}" if ext else stem[:100]


def check_suffix(name: str) -> None:
    if Path(name).suffix.lower() not in LIBRARY_ACCEPTED:
        raise LibraryError(422, f"{name} is not a kind of file the hub can use.",
                           "Add a 3MF, STL, STEP, OBJ or G-code file.")


def _loc(entry: dict[str, Any]) -> str:
    loc = entry.get("location")
    return loc if loc in (LOC_FOLDER, LOC_IN_PLACE) else LOC_STORED


class LibraryStore:
    def __init__(self, root: Path | None = None, folder: Path | None = None):
        self._root = root
        self._folder = folder         # None: the customer's PrinterPilot folder (paths.printerpilot_folder())

    @property
    def folder(self) -> Path:
        return self._folder if self._folder is not None else paths.printerpilot_folder()

    @property
    def root(self) -> Path:
        return self._root if self._root is not None else paths.data_dir() / "library"

    @property
    def _index(self) -> Path:
        return self.root / "index.json"

    # -- reading
    def _load(self) -> list[dict[str, Any]]:
        """The stored entries. A missing index is an empty Library; an UNREADABLE one is an error, never an empty
        Library, because saying "nothing here" about models that are merely unreadable sends people looking for
        files that are not gone."""
        try:
            raw = self._index.read_text(encoding="utf-8")
        except FileNotFoundError:
            return []
        except OSError as e:
            raise LibraryError(500, "The hub could not read your Library.", f"Check the hub's disk. ({e.strerror})") from None
        try:
            doc = json.loads(raw)
            models = doc["models"]
            if not isinstance(models, list) or not all(isinstance(m, dict) and isinstance(m.get("id"), str) for m in models):
                raise ValueError("shape")
        except (ValueError, KeyError, TypeError):
            raise LibraryError(500, "The hub's Library list is damaged, so it was not shown.",
                               "Your model files are untouched in the hub's library folder.") from None
        return models

    def _save(self, models: list[dict[str, Any]]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self._index.with_name("index.json.tmp")
        tmp.write_text(json.dumps({"version": 1, "models": models}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        hostos.replace(tmp, self._index)

    def file_path(self, entry: dict[str, Any]) -> Path | None:
        """Where the entry's file is, if it is still there. The stored name is re-reduced, so a hand-edited index
        cannot point outside the model's own folder."""
        name = entry.get("file")
        if entry.get("bookmark") or not isinstance(name, str) or not name:
            return None
        if _loc(entry) != LOC_STORED:
            # An absolute path the hub itself wrote when it placed or registered the file; never from a caller.
            raw = entry.get("file_path")
            if not isinstance(raw, str) or not os.path.isabs(raw):
                return None
            p = Path(raw)
            return p if p.is_file() else None
        p = self.root / "files" / str(entry["id"]).replace("/", "_").replace("\\", "_") / safe_file_name(name)
        return p if p.is_file() else None

    def view(self, entry: dict[str, Any]) -> dict[str, Any]:
        """The wire shape the app parses (`LibraryItem`). Absent means unknown, never a guess."""
        out: dict[str, Any] = {"id": entry["id"], "name": str(entry.get("name") or "Untitled model"), "kind": "model"}
        if entry.get("added_at"):
            out["updated_at"] = entry["added_at"]
        if entry.get("bookmark"):
            out["bookmark"] = True
            out["detail"] = "A link only. The model has not been downloaded."
        else:
            p = self.file_path(entry)
            if p is None and _loc(entry) != LOC_STORED:
                out["detail"] = ("The file is no longer where it was kept. It may have been moved or deleted on your Mac. "
                                 "Removing it here does not touch any file.")
            elif p is None:
                out["detail"] = "The file is no longer on the hub. Add it again to use it."
            else:
                out["path"] = str(p)
                kind = _KIND_WORDS.get(p.suffix.lower(), "File")
                out["detail"] = f"{kind}, {human_bytes(p.stat().st_size)}"
                loc = _loc(entry)
                if loc == LOC_FOLDER:
                    out["detail"] += ". In your PrinterPilot folder; removing it here does not delete the file."
                elif loc == LOC_IN_PLACE:
                    out["detail"] += f". Left where it was, in {p.parent.name or str(p.parent)}; removing it here does not delete the file."
                else:
                    out["detail"] += ". Kept by PrinterPilot; removing it here deletes this copy."
                    if entry.get("folder_problem"):
                        out["detail"] += (" It is NOT in your PrinterPilot folder, because that folder could not be used. "
                                          + str(entry["folder_problem"]))
            out["location"] = _loc(entry)
        for k in ("source_url", "source_site", "author", "license", "thumbnail_url"):
            if isinstance(entry.get(k), str) and entry[k]:
                out[k] = entry[k]
        # A PRINT'S OWN FILE (print_files.py): the G-code a printer printed, kept by the hub whoever sent it, and the
        # model it was made from when that is known. Absent on every other entry.
        for k in ("origin", "printed_on", "printer_file", "source_model_id"):
            if isinstance(entry.get(k), str) and entry[k]:
                out[k] = entry[k]
        if entry.get("origin") == ORIGIN_PRINTER and out.get("path"):
            on = f" on {entry['printed_on']}" if entry.get("printed_on") else ""
            out["detail"] = (f"{_KIND_WORDS.get(Path(out['path']).suffix.lower(), 'File')}, "
                             f"{human_bytes(Path(out['path']).stat().st_size)}. The file printed{on}, kept by PrinterPilot.")
        return out

    def keep(self, staged: Path, name: str, client_id: str, fields: dict[str, Any]) -> dict[str, Any]:
        """Keep a file the HUB fetched or was handed (a print's G-code), in its own hidden store -- never the customer's
        folder: a printer's job can be hundreds of megabytes and the customer did not choose to add it. One entry per
        ``client_id`` (callers use the content hash), so the same bytes are kept once. ``staged`` is moved in.
        Returns the stored entry (not the view)."""
        name = safe_file_name(name)
        models = self._load()
        entry = next((m for m in models if m.get("client_id") == client_id), None)
        if entry is not None and self.file_path(entry) is not None:
            self.discard(staged)
            return entry
        if entry is None:
            entry = {"id": "m-" + uuid.uuid4().hex[:12], "client_id": client_id, "bookmark": False,
                     "added_at": _iso(time.time())}
            models.append(entry)
        d = self.root / "files" / entry["id"]
        d.mkdir(parents=True, exist_ok=True)
        hostos.replace(staged, d / name)
        entry.update({"file": name, "location": LOC_STORED, "name": name})
        entry.pop("file_path", None)
        entry.update({k: v for k, v in fields.items() if v is not None})
        self._save(models)
        return entry

    def restore_suffix(self, mid: str, suffix: str) -> Path | None:
        """Rename a STORED file to its name plus ``suffix`` (``print_files.heal_suffixless``), keeping the display name in
        step when it was the file name. Returns the new path, or None when there is nothing to do. Only the hub's own
        hidden store is touched, never a file in the customer's folder."""
        models = self._load()
        entry = next((m for m in models if m.get("id") == mid), None)
        if entry is None or _loc(entry) != LOC_STORED:
            return None
        old = self.file_path(entry)
        if old is None:
            return None
        name = safe_file_name(old.name + suffix)
        new = old.with_name(name)
        if new.exists():
            return None
        hostos.replace(old, new)
        if entry.get("name") == entry.get("file"):
            entry["name"] = name
        entry["file"] = name
        self._save(models)
        return new

    def set_fields(self, mid: str, fields: dict[str, Any]) -> None:
        """Set (or, with None, clear) the print-file fields on one entry. Unknown ids are ignored: a link to an entry
        the customer has since removed is simply not written."""
        models = self._load()
        entry = next((m for m in models if m.get("id") == mid), None)
        if entry is None:
            return
        changed = False
        for k, v in fields.items():
            if k not in PRINT_FILE_FIELDS:
                raise ValueError(f"not a print-file field: {k}")
            if v is None:
                changed |= entry.pop(k, None) is not None
            elif entry.get(k) != v:
                entry[k], changed = v, True
        if changed:
            self._save(models)

    def entries(self) -> list[dict[str, Any]]:
        """The stored entries as they are on disk (not the wire view). Raises LibraryError when unreadable."""
        return self._load()

    def entry(self, mid: str) -> dict[str, Any] | None:
        try:
            return next((m for m in self._load() if m.get("id") == mid), None)
        except LibraryError:
            return None

    def list_models(self, include_printed: bool = False) -> list[dict[str, Any]]:
        """The Library, newest first. A print's own G-code that the hub fetched from a printer (``origin: printer``) is
        left out unless asked for: apps already on phones match a print to a Library model by NAME, and a kept
        ``Benchy.gcode`` beside ``Benchy.3mf`` would turn their one match into two and they would show nothing. Those
        files are reached through the print they belong to (``files`` on a print, ``GET /v1/print-files``)."""
        rows = sorted(self._load(), key=lambda m: str(m.get("added_at", "")), reverse=True)
        return [self.view(m) for m in rows if include_printed or m.get("origin") != ORIGIN_PRINTER]

    # -- writing
    def add(self, meta: dict[str, Any], staged: Path | None, part_name: str | None) -> tuple[dict[str, Any], bool]:
        """Add a model, or find the one already added under ``client_id``. Returns (view, created).
        ``staged`` is the received file, already on the same disk; it is moved in, or discarded."""
        cid = meta.get("client_id")
        if not isinstance(cid, str) or not cid.strip() or len(cid) > 128:
            raise LibraryError(422, "The request had no client_id.", "Send the id the app gave this model.")
        kind = meta.get("kind")
        if kind not in ("file", "bookmark"):
            raise LibraryError(422, "kind must be \"file\" or \"bookmark\".", "")
        models = self._load()
        existing = next((m for m in models if m.get("client_id") == cid), None)
        name: str | None = None
        if kind == "file":
            if staged is None:
                raise LibraryError(422, "No file came with this model.", "Send the file as the \"file\" part.")
            name = safe_file_name(meta.get("filename") or part_name or "model")
            check_suffix(name)
        else:
            url = meta.get("source_url")
            if not isinstance(url, str) or not re.match(r"https?://\S+$", url):
                raise LibraryError(422, "A link needs a web address.", "Send source_url starting with http:// or https://.")

        if existing is not None:
            # A re-send of something we already hold returns it. If the file has gone missing, the re-send is the
            # chance to put it back: without this, "add it again" would be a promise that does nothing.
            if kind == "file" and existing.get("file") is not None and self.file_path(existing) is None and staged is not None:
                self._place(existing, staged, name)
                self._save(models)
            return self.view(existing), False

        mid = "m-" + uuid.uuid4().hex[:12]
        entry: dict[str, Any] = {"id": mid, "client_id": cid, "added_at": _iso(time.time()), "bookmark": kind == "bookmark"}
        for k in ("source_url", "source_site", "author", "license", "thumbnail_url"):
            if isinstance(meta.get(k), str) and meta[k].strip():
                entry[k] = meta[k].strip()[:2000]
        title = meta.get("title")
        entry["name"] = (title.strip()[:200] if isinstance(title, str) and title.strip()
                         else display_name(name) if name else _site_name(entry))
        if kind == "file":
            self._place(entry, staged, name)
        models.append(entry)
        self._save(models)
        return self.view(entry), True

    def _place(self, entry: dict[str, Any], staged: Path, name: str | None) -> None:
        """Keep a received file. It goes into the customer's PrinterPilot folder, where they can see it, under a
        name that is never already taken (a same-named file there is NEVER replaced). If that folder cannot be
        written, the hub's own hidden copy is used instead and the entry says so (`location: "stored"`), because
        refusing a download over a permissions problem would lose the download."""
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            part = safe_files.stage_copy(staged, self.folder)
            placed = safe_files.publish(part, self.folder, str(name))
        except (OSError, safe_files.PlaceError) as e:
            # NOT SILENT. The download is kept (refusing it would lose it) but the entry carries WHY the folder was
            # not used and where to grant access, and `view` puts that in the detail the customer reads.
            if isinstance(e, safe_files.PlaceError):
                problem = f"{e.reason} {e.fix}".strip()
            else:
                reason, fix = safe_files.folder_unusable(e)
                problem = f"{reason} {fix}"
            d = self.root / "files" / entry["id"]
            d.mkdir(parents=True, exist_ok=True)
            hostos.replace(staged, d / str(name))
            entry["file"] = name
            entry["location"] = LOC_STORED
            entry["folder_problem"] = problem
            entry.pop("file_path", None)
            return
        entry.pop("folder_problem", None)
        entry["file"] = placed.path.name
        entry["file_path"] = str(placed.path)
        entry["location"] = LOC_FOLDER
        try:
            hostos.unlink(staged)
        except OSError:
            pass

    def register(self, client_id: str, path: Path, location: str, name: str | None = None) -> dict[str, Any]:
        """List a file the customer already has on the Mac, WITHOUT copying or moving it. ``location`` says whether
        it is in the PrinterPilot folder or was left where it was. One entry per ``client_id``: registering the
        same one again updates it in place. Returns the wire view."""
        if location not in (LOC_FOLDER, LOC_IN_PLACE):
            raise LibraryError(500, "Internal: a registered file must be in the folder or in place.", "")
        models = self._load()
        entry = next((m for m in models if m.get("client_id") == client_id), None)
        created = entry is None
        if entry is None:
            entry = {"id": "m-" + uuid.uuid4().hex[:12], "client_id": client_id, "bookmark": False}
        entry.update({"file": path.name, "file_path": str(path), "location": location,
                      "added_at": _iso(time.time())})
        entry["name"] = name or display_name(path.name)
        if created:
            models.append(entry)
        self._save(models)
        return self.view(entry)

    def entry_for_path(self, raw: str) -> dict[str, Any] | None:
        """The entry whose file is exactly ``raw`` (symlinks resolved), or None. Used to let the hub open a model
        it already holds, wherever it keeps it."""
        try:
            want = os.path.realpath(raw)
            for m in self._load():
                p = self.file_path(m)
                if p is not None and os.path.realpath(p) == want:
                    return m
        except LibraryError:
            return None
        return None

    def _find(self, models: list[dict[str, Any]], mid: str) -> dict[str, Any]:
        if mid.startswith(DESIGN_PREFIX):
            raise LibraryError(422, "This is a design made in the CAD engine, so it is not stored in the Library list.",
                               "Rename or remove it from the Design screen, where it was made.")
        entry = next((m for m in models if m["id"] == mid), None)
        if entry is None:
            raise LibraryError(404, "No such model in your Library.", "It may already have been removed. Refresh the list.")
        return entry

    def rename(self, mid: str, name: Any) -> dict[str, Any]:
        """Change the DISPLAY name only. The stored file keeps its name, because that name is part of the ``path``
        the adapt flow was given: renaming must never break a model that was already adapted."""
        models = self._load()
        entry = self._find(models, mid)
        if not isinstance(name, str) or not name.strip():
            raise LibraryError(422, "The new name was blank.", "Type a name for the model.")
        name = name.strip()
        if len(name) > MAX_NAME:
            raise LibraryError(422, f"That name is too long ({len(name)} characters; the limit is {MAX_NAME}).",
                               "Use a shorter name.")
        entry["name"] = name
        self._save(models)
        return self.view(entry)

    def delete(self, mid: str) -> None:
        """Remove the entry AND its stored file, but ONLY a file the hub itself stores (`location: "stored"`).
        A file in the customer's PrinterPilot folder or left in place is never deleted here. There is no undo, so it is done in an order that cannot leave a
        half state: the file's folder is first moved aside (if that fails nothing has changed), then the index is
        saved without the entry (if that fails the folder is moved back), and only then is the folder deleted."""
        models = self._load()
        entry = self._find(models, mid)
        if _loc(entry) != LOC_STORED:
            # THE CUSTOMER'S OWN FILE: in their PrinterPilot folder, or left where they keep it. Taking it off the
            # Library list is all that happens. The file is deleted by the customer, in Finder, and never here.
            self._save([m for m in models if m is not entry])
            return
        folder = self.root / "files" / str(entry["id"]).replace("/", "_").replace("\\", "_")
        aside = folder.with_name(f".deleting-{folder.name}") if folder.exists() else None
        if aside is not None:
            try:
                if aside.exists():
                    hostos.rmtree(aside)
                hostos.replace(folder, aside)
            except OSError as e:
                raise LibraryError(500, "The hub could not delete this model's file, so the model is still in your Library.",
                                   hostos.busy_fix(e) or f"Check the hub's disk and try again. ({e.strerror})") from None
        try:
            self._save([m for m in models if m is not entry])
        except OSError as e:
            fix = f"Check the hub's disk and try again. ({e.strerror})"
            if aside is not None:
                try:
                    hostos.replace(aside, folder)
                except OSError as e2:
                    # Two failures in a row: the entry is still listed but its file is in the aside folder.
                    fix = (f"The model's file could not be put back and is in {aside}. Move it back to {folder} "
                           f"by hand, or the model will not open. ({e2.strerror})")
            raise LibraryError(500, "The hub could not update your Library, so the model was not deleted.", fix) from None
        if aside is not None:
            try:
                hostos.rmtree(aside)
            except OSError as e:
                raise LibraryError(500, "The model is removed from your Library, but the hub could not delete its file.",
                                   f"The file is in {aside}. " + (hostos.busy_fix(e) or f"Delete that folder by hand. ({e.strerror})")) from None

    def staging_dir(self) -> Path:
        d = self.root / "incoming"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def discard(self, staged: Path | None) -> None:
        if staged is not None:
            try:
                hostos.unlink(staged)
            except OSError:
                pass


def _site_name(entry: dict[str, Any]) -> str:
    return entry.get("source_site") or re.sub(r"^https?://(www\.)?", "", entry.get("source_url", "")).split("/")[0] or "Saved link"


def design_items(summaries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """CAD designs as Library projects. Read-only view of the CAD store's own summaries."""
    out = []
    for s in summaries:
        did = str(s.get("id"))
        n = int(s.get("revisions") or 0)
        if s.get("damaged"):
            detail = "This design's files could not be read."
        elif n == 0:
            detail = "A design with nothing built yet."
        else:
            detail = f"Your design, {n} version{'s' if n != 1 else ''}."
        item: dict[str, Any] = {"id": f"{DESIGN_PREFIX}{did}", "name": str(s.get("name") or did), "kind": "project", "detail": detail}
        if s.get("created_at"):
            item["updated_at"] = s["created_at"]
        out.append(item)
    return out
