"""The print queue (docs/HUB-API-CONTRACT.md, "Queue"): a list of what to print NEXT.

His queues are NAMED and each is linked to one printer, several, or all of them (see "NAMED QUEUES" below); an entry
is in one queue. The queue NEVER starts a print by itself. A 3D printer cannot know its bed is clear, so a new job started the moment a
printer went idle would, in the ordinary case, put a first layer on top of the last finished part. When a printer
is free and an entry is next, `ready_prompts()` says so and the customer starts it with one tap
(`QueueService.start`), which uploads the file and starts it. Auto-start without a human is not built, on purpose.

Storage follows `state.py` (one JSON file, written atomically, mode 0600), NOT `ledger.py`. The ledger is append-only by design,
with triggers that abort every UPDATE and DELETE, and a queue is the opposite: entries are reordered and removed. The list is a
handful of rows, so one atomic file is enough. Version 2 adds `queues` and `seeded`; a version 1 file reads as having neither, and
`ensure_defaults` files its jobs into the queues they were already effectively in. Unlike `state.py`, an unreadable file is an
ERROR here, never "treat as empty": that would silently drop the customer's queue and the next write would overwrite it.

Each entry holds its own COPY of the prepared file (`<data dir>/queue/files/<id>/`), because the adapt/slice work
folder is pruned and an entry has to survive a hub restart and still be printable.

Every refusal carries `reason` and `fix` in plain English. Nothing on a printer is ever deleted, truncated or
overwritten by this module (see `Driver.upload_gcode` for the free-space rule).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import threading
import time
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from . import bed_floor, hostos, paths, preflight
from .prepared_maps import PreparedMaps
from .audit import AuditLog
from .drivers.base import DriverError, NoRoom, Unsupported
from .ledger import new_ulid
from .models import now_iso

log = logging.getLogger("printerpilot.queue")

FILE_SUFFIXES = (".gcode", ".gco", ".gc")
#: A SLICED BAMBU PROJECT (`x.gcode.3mf`, as Bambu Studio exports it) is a file the queue takes too (starting prints on the H3C is
#: essential). Only a project that carries its plate's G-code: an unsliced 3MF is a model, and goes through Prepare. It prints
#: only on a Bambu printer (`QueueService.start`), which runs it as it is.
PROJECT_SUFFIXES = (".3mf",)


def is_sliced_project(path: Path) -> bool:
    """A `.3mf` holding a sliced plate (`Metadata/plate_<n>.gcode`): what a Bambu printer prints. Read-only."""
    if Path(path).suffix.lower() not in PROJECT_SUFFIXES:
        return False
    try:
        with zipfile.ZipFile(path) as z:
            return any(re.fullmatch(r"Metadata/plate_\d+\.gcode", n) for n in z.namelist())
    except (OSError, zipfile.BadZipFile):
        return False
# A printer in one of these states has finished (or never started) and can be given a job. "error" is
# deliberately not here: something is wrong and a person has to look first.
FREE_STATES = ("idle", "complete", "cancelled")
MAX_ENTRIES = 200
#: How long after a failed background send it is tried again (on the next queue read after that).
PRELOAD_RETRY_S = 300
#: How often a printer's file list is read to confirm the queue's "on the printer" records still hold (seconds).
LOADED_RECHECK_S = 60
LOADED_LIST_TIMEOUT_S = 20
MAX_QUEUES = 50
MAX_QUEUE_NAME = 60
_NAME_BAD = re.compile(r"[^A-Za-z0-9 ._()+\-]")

# NAMED QUEUES A queue is `{id, name, printers}` where `printers` is a list of printer ids or `"all"`. Out of the box every
# printer has its own queue and there is one "All printers" queue, so the feature works before he has set anything up; after
# that they are his to add, rename, relink, reorder and delete, and a default he deleted is never put back (`seeded` remembers
# which printers have had theirs).
#
# The ORDER OF THE QUEUES is a priority: when a printer is free it is offered the next job from the first queue linked
# to it that has one, then the next queue, in the order he set.
ALL = "all"
ALL_PRINTERS_NAME = "All printers"

# WHAT AN ENTRY IS. A queue holds what he wants to print next, added from wherever he sees it, so an entry is one of
# four kinds. Only the first two can be started; the other two sit in the queue so they are not forgotten, and say in
# their row what has to happen first.
#   "file" the hub's own copy of a prepared G-code file (the only kind before this change; an entry with no
#                   `kind` is this one).
#   "printer_file"  a file already on one printer's own storage (`on_printer` + `printer_path`). It is started where it
#                   is: nothing is uploaded, and it can only ever print on that printer.
#   "model"         a Library model that has not been prepared yet (`library_id`). Preparing it in Make puts the
#                   prepared file in its place (`POST /v1/queue {..., replaces}`).
#   "link"          a MakerWorld / Printables page (`url`), not downloaded yet.
KIND_FILE, KIND_PRINTER_FILE, KIND_MODEL, KIND_LINK = "file", "printer_file", "model", "link"
KINDS = (KIND_FILE, KIND_PRINTER_FILE, KIND_MODEL, KIND_LINK)
STARTABLE_KINDS = (KIND_FILE, KIND_PRINTER_FILE)


def kind_of(entry: dict[str, Any]) -> str:
    k = entry.get("kind")
    return k if k in KINDS else KIND_FILE


def startable(entry: dict[str, Any]) -> bool:
    """Can a Start ever be offered for this entry as it is? Only a prepared file is; a model or a link is not yet."""
    return kind_of(entry) in STARTABLE_KINDS


#: The file kinds the bed floor reads. A model (.stl, a project with no G-code) says nothing about the bed yet.
_PRINTABLE_SUFFIXES = (".gcode", ".gco", ".g", ".3mf")


def cold_bed(path: Path, name: str) -> tuple[str, str] | None:
    """``(reason, fix)`` when this file heats the bed to under 50 C (bed_floor.py), else None."""
    if path.suffix.lower() not in _PRINTABLE_SUFFIXES or not path.is_file():
        return None
    try:
        return bed_floor.refusal(bed_floor.read_file_cached(path), name)
    except (OSError, zipfile.BadZipFile) as e:      # unreadable is "cannot tell", which the floor never refuses on
        log.warning("bed floor could not read %s: %s", path, e)
        return None


class QueueError(Exception):
    """A refusal or failure, in words the customer can read. `status` is the HTTP status the route returns."""

    def __init__(self, status: int, reason: str, fix: str = "", **extra: Any):
        super().__init__(reason)
        self.status, self.reason, self.fix, self.extra = status, reason, fix, extra


def display_name(file_name: str) -> str:
    """"Owl_Nightlight.gcode" -> "Owl Nightlight": what the customer calls it."""
    stem = file_name.rsplit(".", 1)[0] if "." in file_name else file_name
    return re.sub(r"\s+", " ", stem.replace("_", " ")).strip() or file_name


def safe_remote_name(file_name: str) -> str:
    """A plain, printer-safe file name: no folders, no odd characters, never empty, kept short."""
    base = Path(file_name).name
    if base.lower().endswith(".3mf"):
        # A sliced project keeps its own ending, `.gcode.3mf` included: it is what tells a Bambu printer what it is.
        ending = ".gcode.3mf" if base.lower().endswith(".gcode.3mf") else ".3mf"
        stem = _NAME_BAD.sub("_", base[: -len(ending)]).strip(" .") or "print"
        return f"{stem[:100]}{ending}"
    stem, dot, ext = base.rpartition(".")
    if not dot:
        stem, ext = base, "gcode"
    stem = _NAME_BAD.sub("_", stem).strip(" .") or "print"
    return f"{stem[:100]}.{ext.lower() if ext.lower() in ('gcode', 'gco', 'gc') else 'gcode'}"


# ---------------------------------------------------------------------------------------------------- queues
def links(queue: dict[str, Any], printer_id: str) -> bool:
    """Is this printer one the queue prints on?"""
    ps = queue.get("printers")
    return ps == ALL or (isinstance(ps, list) and printer_id in ps)


def sole_printer(queue: dict[str, Any] | None) -> str | None:
    """The one printer a queue is linked to, or None (several, all, or none)."""
    ps = (queue or {}).get("printers")
    return ps[0] if isinstance(ps, list) and len(ps) == 1 else None


def queue_of(entry: dict[str, Any], queues: list[dict[str, Any]]) -> dict[str, Any]:
    """The queue an entry is in.

    An entry written before named queues has no `queue_id`, only `target_printer` (one printer, or None for "any").
    It is read as being in the queue linked to exactly that printer, or the "All printers" queue, and when no such
    queue exists (none seeded yet, or he deleted it) as being in an unnamed one with those same links -- so an old
    entry prints exactly where it always would have, and is never silently dropped."""
    qid = entry.get("queue_id")
    if qid:
        hit = next((q for q in queues if q["id"] == qid), None)
        if hit is not None:
            return hit
    target = entry.get("target_printer")
    if target:
        hit = next((q for q in queues if q.get("printers") == [target]), None)
        return hit or {"id": f"printer:{target}", "name": "", "printers": [target], "implicit": True}
    hit = next((q for q in queues if q.get("printers") == ALL), None)
    return hit or {"id": ALL, "name": ALL_PRINTERS_NAME, "printers": ALL, "implicit": True}


def public_queue(q: dict[str, Any], entries: list[dict[str, Any]], queues: list[dict[str, Any]]) -> dict[str, Any]:
    """A queue as the apps read it: its links, and its jobs' ids in print order."""
    ids = [e["id"] for e in entries if queue_of(e, queues)["id"] == q["id"]]
    return {"id": q["id"], "name": q.get("name") or "", "printers": q.get("printers"),
            "all_printers": q.get("printers") == ALL, "entry_ids": ids, "implicit": bool(q.get("implicit"))}


def all_queues(queues: list[dict[str, Any]], entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """His queues in his order, then any unnamed queue an old entry is in (so no entry is ever left unshown)."""
    out = list(queues)
    seen = {q["id"] for q in queues}
    for e in entries:
        q = queue_of(e, queues)
        if q["id"] not in seen:
            seen.add(q["id"])
            out.append(q)
    return out


def clean_queue_name(raw: Any) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise QueueError(422, "A queue needs a name.", "Give it a short name, like Christmas batch.")
    name = re.sub(r"\s+", " ", raw).strip()
    if len(name) > MAX_QUEUE_NAME:
        raise QueueError(422, f"That name is longer than {MAX_QUEUE_NAME} characters.", "Use a shorter name.")
    return name


def clean_links(raw: Any, known: list[str]) -> str | list[str]:
    """`"all"`, or a non-empty list of known printer ids, de-duplicated, in the order given."""
    if raw == ALL:
        return ALL
    if not isinstance(raw, list) or not raw or not all(isinstance(x, str) for x in raw):
        raise QueueError(422, "Say which printers this queue prints on.",
                         "Pick one printer, several, or All printers.")
    unknown = [x for x in raw if x not in known]
    if unknown:
        raise QueueError(404, "One of those printers is not paired with this hub.", "Pick from your printers.")
    return list(dict.fromkeys(raw))


# ---------------------------------------------------------------------------------------------------- store
class QueueStore:
    def __init__(self, path: Path | None = None, files_dir: Path | None = None):
        self._path = path
        self._files = files_dir
        self._lock = threading.RLock()

    @property
    def path(self) -> Path:
        return self._path or (paths.data_dir() / "queue.json")

    @property
    def files_dir(self) -> Path:
        return self._files or (paths.data_dir() / "queue" / "files")

    # ---- file ------------------------------------------------------------------------------------
    def _load_doc(self) -> dict[str, Any]:
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {"entries": [], "queues": [], "seeded": []}
        except OSError as e:
            raise QueueError(503, "The hub could not read the queue.", "Check the hub's disk and try again.") from e
        try:
            doc = json.loads(raw)
            entries = doc["entries"]
            if not isinstance(entries, list) or not all(isinstance(e, dict) and e.get("id") for e in entries):
                raise ValueError("entries has the wrong shape")
            queues = doc.get("queues", [])
            if not isinstance(queues, list) or not all(isinstance(q, dict) and q.get("id") for q in queues):
                raise ValueError("queues has the wrong shape")
            seeded = doc.get("seeded", [])
            if not isinstance(seeded, list):
                raise ValueError("seeded has the wrong shape")
        except (ValueError, KeyError, TypeError) as e:
            # Never treated as empty: the next write would replace the customer's queue with nothing.
            raise QueueError(503, "The queue file on the hub is damaged, so the hub has left it alone.",
                             f"Your queue is still in {self.path.name}. Ask for help rather than adding to it.",
                             detail=str(e)) from e
        return {"entries": entries, "queues": queues, "seeded": seeded}

    def _load(self) -> list[dict[str, Any]]:
        return self._load_doc()["entries"]

    def _save_doc(self, doc: dict[str, Any]) -> None:
        p = self.path
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({"version": 2, "queues": doc["queues"], "seeded": doc["seeded"],
                           "entries": doc["entries"]}, fh, indent=1)
            hostos.make_private(tmp, created_private=True)
            hostos.replace(tmp, p)
        except OSError as e:
            raise QueueError(503, "The hub could not save the queue.",
                             "Check the hub's disk has room and try again. Nothing was changed.") from e

    def _save(self, entries: list[dict[str, Any]]) -> None:
        doc = self._load_doc()
        doc["entries"] = entries
        self._save_doc(doc)

    # ---- reads ------------------------------------------------------------------------------------
    def entries(self) -> list[dict[str, Any]]:
        with self._lock:
            return self._load()

    def queues(self) -> list[dict[str, Any]]:
        with self._lock:
            return self._load_doc()["queues"]

    def snapshot(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """(queues, entries) read together, so a view never pairs one write's queues with another's entries."""
        with self._lock:
            doc = self._load_doc()
            return doc["queues"], doc["entries"]

    def get(self, entry_id: str) -> dict[str, Any] | None:
        return next((e for e in self.entries() if e["id"] == entry_id), None)

    def file_path(self, entry: dict[str, Any]) -> Path:
        return self.files_dir / entry["id"] / entry.get("file_name", "")

    # ---- queues -----------------------------------------------------------------------------------
    def ensure_defaults(self, printers: list[tuple[str, str]]) -> bool:
        """Give every paired printer its own queue, and the hub one "All printers" queue, ONCE each.

        `printers` is `[(id, name)]` in the hub's order. A printer is seeded the first time it is seen and never
        again, so a default he deleted stays deleted. Returns True when anything was written."""
        with self._lock:
            doc = self._load_doc()
            seeded = set(doc["seeded"])
            changed = False
            for pid, name in printers:
                if pid in seeded:
                    continue
                if not any(q.get("printers") == [pid] for q in doc["queues"]):
                    doc["queues"].append({"id": new_ulid(), "name": (name or pid)[:MAX_QUEUE_NAME],
                                          "printers": [pid], "created_at": now_iso()})
                doc["seeded"].append(pid)
                seeded.add(pid)
                changed = True
            if ALL not in seeded:
                if not any(q.get("printers") == ALL for q in doc["queues"]):
                    doc["queues"].append({"id": new_ulid(), "name": ALL_PRINTERS_NAME, "printers": ALL,
                                          "created_at": now_iso()})
                doc["seeded"].append(ALL)
                changed = True
            # An entry from before named queues is given the queue it was already in, so relinking that queue later
            # carries the entry with it instead of leaving it behind in an unnamed one.
            for e in doc["entries"]:
                if e.get("queue_id"):
                    continue
                q = queue_of(e, doc["queues"])
                if not q.get("implicit"):
                    e["queue_id"] = q["id"]
                    # A job he queued for ONE printer keeps meaning exactly that printer (`compatible`), even when
                    # the file was prepared for another: before named queues that was his explicit choice.
                    if e.get("target_printer"):
                        e["pinned_printer"] = e["target_printer"]
                    e.pop("target_printer", None)
                    changed = True
            if changed:
                self._save_doc(doc)
            return changed

    def create_queue(self, name: str, printers: str | list[str]) -> dict[str, Any]:
        with self._lock:
            doc = self._load_doc()
            if len(doc["queues"]) >= MAX_QUEUES:
                raise QueueError(422, f"There are already {MAX_QUEUES} queues.", "Delete one you no longer use first.")
            q = {"id": new_ulid(), "name": name, "printers": printers, "created_at": now_iso()}
            doc["queues"].append(q)
            self._save_doc(doc)
            return q

    def edit_queue(self, queue_id: str, *, name: str | None = None,
                   printers: str | list[str] | None = None) -> dict[str, Any] | None:
        with self._lock:
            doc = self._load_doc()
            q = next((q for q in doc["queues"] if q["id"] == queue_id), None)
            if q is None:
                return None
            if name is not None:
                q["name"] = name
            if printers is not None:
                q["printers"] = printers
            self._save_doc(doc)
            return q

    def delete_queue(self, queue_id: str, move_to: str | None = None) -> bool:
        """Delete a queue. A queue with jobs in it is only deleted with `move_to`, the queue they go to (at its end):
        deleting a queue must never quietly delete the jobs he lined up in it."""
        with self._lock:
            doc = self._load_doc()
            q = next((q for q in doc["queues"] if q["id"] == queue_id), None)
            if q is None:
                return False
            mine = [e for e in doc["entries"] if queue_of(e, doc["queues"])["id"] == queue_id]
            if mine:
                dest = next((d for d in doc["queues"] if d["id"] == move_to and d["id"] != queue_id), None)
                if dest is None:
                    n = len(mine)
                    raise QueueError(409, f"{q['name']} still has {n} job{'s' if n != 1 else ''} in it.",
                                     "Say which queue they should move to, or remove them first. Nothing was changed.")
                ids = {e["id"] for e in mine}
                for e in mine:
                    e["queue_id"] = dest["id"]
                    e.pop("target_printer", None)
                doc["entries"] = [e for e in doc["entries"] if e["id"] not in ids] + mine
            doc["queues"] = [x for x in doc["queues"] if x["id"] != queue_id]
            self._save_doc(doc)
            return True

    def order_queues(self, ids: list[str]) -> list[dict[str, Any]]:
        with self._lock:
            doc = self._load_doc()
            by_id = {q["id"]: q for q in doc["queues"]}
            if len(ids) != len(set(ids)) or set(ids) != set(by_id):
                raise QueueError(409, "Your queues changed while you were reordering them.",
                                 "Pull down to refresh, then drag again. Nothing was changed.")
            doc["queues"] = [by_id[i] for i in ids]
            self._save_doc(doc)
            return doc["queues"]

    # ---- writes -----------------------------------------------------------------------------------
    @staticmethod
    def _place(entries: list[dict[str, Any]], entry: dict[str, Any], replaces: str | None) -> list[dict[str, Any]]:
        """`entries` with `entry` added: at the end, or in the place of `replaces` when that is still there (a model
        that has just been prepared takes its own model row's place, so preparing it never loses its turn)."""
        if replaces:
            for i, e in enumerate(entries):
                if e["id"] == replaces:
                    return entries[:i] + [entry] + entries[i + 1:]
        return entries + [entry]

    def add(self, source: Path, *, name: str | None, target_printer: str | None = None,
            prepared_for: dict[str, Any] | None, adapt_job: str | None = None, queue_id: str | None = None,
            replaces: str | None = None, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        # NOTHING IS QUEUED WITH THE BED UNDER 50 C (bed_floor.py). Read from the file itself, before anything is copied, so a
        # cold-bed file never becomes a job.
        cold = cold_bed(source, (name or "").strip() or display_name(source.name))
        if cold is not None:
            raise QueueError(422, cold[0], cold[1])
        with self._lock:
            entries = self._load()
            replaced = next((e for e in entries if e["id"] == replaces), None) if replaces else None
            if len(entries) >= MAX_ENTRIES and replaced is None:
                raise QueueError(422, f"The queue already has {MAX_ENTRIES} jobs.", "Remove some before adding more.")
            eid = new_ulid()
            file_name = safe_remote_name(source.name)
            dest = self.files_dir / eid / file_name
            try:
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, dest)
            except OSError as e:
                hostos.rmtree(dest.parent, ignore_errors=True)
                raise QueueError(507, f"The hub could not keep a copy of {file_name}.",
                                 "Check the hub's disk has room and try again.") from e
            entry = {"id": eid, "kind": KIND_FILE, "name": (name or "").strip() or display_name(file_name),
                     "file_name": file_name, "size_bytes": dest.stat().st_size, "target_printer": target_printer,
                     "queue_id": queue_id, "prepared_for": prepared_for, "adapt_job": adapt_job,
                     "added_at": now_iso(), "problem": None, **(extra or {})}
            if replaced is not None and not queue_id:
                entry["queue_id"], entry["target_printer"] = replaced.get("queue_id"), replaced.get("target_printer")
            try:
                self._save(self._place(entries, entry, replaces))
            except QueueError:
                hostos.rmtree(dest.parent, ignore_errors=True)
                raise
            if replaced is not None:
                hostos.rmtree(self.files_dir / replaced["id"], ignore_errors=True)
            return entry

    def add_reference(self, kind: str, *, name: str, queue_id: str | None, target_printer: str | None = None,
                      prepared_for: dict[str, Any] | None = None, fields: dict[str, Any] | None = None
                      ) -> dict[str, Any]:
        """An entry that holds no file of its own: a file on a printer, a Library model, or a site link."""
        if kind not in (KIND_PRINTER_FILE, KIND_MODEL, KIND_LINK):
            raise ValueError(f"not a reference kind: {kind}")
        with self._lock:
            entries = self._load()
            if len(entries) >= MAX_ENTRIES:
                raise QueueError(422, f"The queue already has {MAX_ENTRIES} jobs.", "Remove some before adding more.")
            entry = {"id": new_ulid(), "kind": kind, "name": name.strip() or "Untitled", "size_bytes": 0,
                     "target_printer": target_printer, "queue_id": queue_id, "prepared_for": prepared_for,
                     "adapt_job": None, "added_at": now_iso(), "problem": None, **(fields or {})}
            self._save(entries + [entry])
            return entry

    def move(self, entry_id: str, queue_id: str, *, name: str | None = None) -> dict[str, Any] | None:
        """Put an entry in another queue, LAST: after what is already lined up there, never ahead of it."""
        with self._lock:
            entries = self._load()
            hit = next((e for e in entries if e["id"] == entry_id), None)
            if hit is None:
                return None
            hit["queue_id"] = queue_id
            hit.pop("target_printer", None)
            hit.pop("pinned_printer", None)          # he chose a new queue; the old one-printer choice is replaced
            if name is not None:
                hit["name"] = name
            self._save([e for e in entries if e["id"] != entry_id] + [hit])
            return hit

    def rename(self, entry_id: str, name: str) -> dict[str, Any] | None:
        with self._lock:
            entries = self._load()
            hit = next((e for e in entries if e["id"] == entry_id), None)
            if hit is None:
                return None
            hit["name"] = name
            self._save(entries)
            return hit

    def remove(self, entry_id: str) -> bool:
        with self._lock:
            entries = self._load()
            kept = [e for e in entries if e["id"] != entry_id]
            if len(kept) == len(entries):
                return False
            self._save(kept)
            hostos.rmtree(self.files_dir / entry_id, ignore_errors=True)   # the hub's own copy, never a printer's file
            return True

    def reorder(self, ids: list[str], queue_id: str | None = None) -> list[dict[str, Any]]:
        """`ids` must be exactly the ids in the queue, once each, in the new order.

        With a `queue_id`, `ids` must be exactly the ids in THAT queue. They are put back into the places that queue's
        entries already held in the whole list, so reordering one queue never moves another queue's jobs, and a phone
        that has not seen a job just added to a different queue is not refused."""
        with self._lock:
            doc = self._load_doc()
            entries = doc["entries"]
            pool = entries if queue_id is None else \
                [e for e in entries if queue_of(e, doc["queues"])["id"] == queue_id]
            by_id = {e["id"]: e for e in pool}
            if len(ids) != len(set(ids)) or set(ids) != set(by_id):
                raise QueueError(409, "The queue changed while you were reordering it.",
                                 "Pull down to refresh the queue, then drag again. Nothing was changed.")
            if queue_id is None:
                ordered = [by_id[i] for i in ids]
            else:
                it = iter(ids)
                ordered = [by_id[next(it)] if e["id"] in by_id else e for e in entries]
            doc["entries"] = ordered
            self._save_doc(doc)
            return ordered

    def set_loaded(self, entry_id: str, loaded: dict[str, Any] | None) -> None:
        """Record where this job's file is on its printer (`QueueService._preload`); None forgets it."""
        with self._lock:
            entries = self._load()
            for e in entries:
                if e["id"] == entry_id:
                    if loaded is None:
                        e.pop("loaded", None)
                    else:
                        e["loaded"] = loaded
                    self._save(entries)
                    return

    def set_problem(self, entry_id: str, problem: dict[str, Any] | None) -> None:
        with self._lock:
            entries = self._load()
            for e in entries:
                if e["id"] == entry_id:
                    e["problem"] = problem
                    self._save(entries)
                    return


# ---------------------------------------------------------------------------------------------------- who can print what
def compatible(entry: dict[str, Any], printer: dict[str, Any]) -> bool:
    """Can this entry's FILE go on this printer, whatever queue it is in?

    A file on a printer's own storage prints only there. A prepared file prints on the printer it was prepared for,
    or one of the same brand and model: G-code is written for one machine, and a file on a different machine is a
    crash waiting to happen. An entry written before named queues with a `target_printer` keeps meaning exactly that
    printer. Which printers a QUEUE prints on is `links`; a Start needs both."""
    pid = printer.get("id")
    if kind_of(entry) == KIND_PRINTER_FILE:
        return entry.get("on_printer") == pid
    if not entry.get("queue_id") and entry.get("target_printer"):
        return pid == entry["target_printer"]
    if entry.get("pinned_printer"):
        return pid == entry["pinned_printer"]
    pf = entry.get("prepared_for") or {}
    if pf.get("printer_id") and pf["printer_id"] == pid:
        return True
    brand, model = str(pf.get("brand") or "").casefold(), str(pf.get("model") or "").casefold()
    return bool(brand and model and brand == str(printer.get("brand") or "").casefold()
                and model == str(printer.get("model") or "").casefold())


def can_take(entry: dict[str, Any], printer: dict[str, Any], queues: list[dict[str, Any]]) -> bool:
    """Its queue prints on this printer AND its file suits it."""
    return links(queue_of(entry, queues), printer.get("id", "")) and compatible(entry, printer)


#: What a waiting job says while the last print is still on the plate (the A1 finished 12 slippers and the queue was free to offer
#: the next job onto them). The queue never starts or offers onto an occupied plate; it waits.
PLATE_WAITING = "Take the last print off, then tap Plate cleared."


def plate_occupied(printer: dict[str, Any]) -> bool:
    """The hub's own bookkeeping (`plate.py`) says a print ended here and nobody has said the plate is clear."""
    return (printer.get("plate") or {}).get("state") == "occupied"


def free_to_start(printer: dict[str, Any]) -> bool:
    # A printer the hub cannot start a print on is never offered a Start: the prompt would promise a tap that
    # start() has to refuse. The test is the `start` CAPABILITY and nothing else, which is why no printer is
    # named here -- a comment that lists today's examples goes stale on the day the list changes.
    # A printer Klipper has shut down reads Idle after a finished print (calm, moonraker.parse_status) but needs a restart
    # first: it is not offered a Start. A live `klippy-*` alert is how that is known.
    stopped = any(str(a.get("id") or "").startswith("klippy-") for a in (printer.get("alerts") or []))
    return bool(printer.get("online") and printer.get("state") in FREE_STATES and not stopped
                and not plate_occupied(printer) and "start" in (printer.get("capabilities") or []))


def stuck_reasons(entries: list[dict[str, Any]], printers: list[dict[str, Any]], queues: list[dict[str, Any]] | None = None,
                  cold: dict[str, tuple[str, str]] | None = None) -> dict[str, dict[str, str]]:
    """entry id -> {"reason", "fix", "fix_action"} for a job that CANNOT start as it is. Pure.

    *The queue does NOT skip past a refused job.* It waits until the stuck job is fixed or removed, and the stuck job's row carries
    the fix. A job is stuck when:

    * a Start was refused and the refusal is still on the row (`problem`, written by `QueueService._refuse`);
    * its file heats the bed under 50 C (`cold`, worked out by the service from the file itself) -- it could never start;
    * no printer its queue prints on can print its file (sliced for a different machine).

    `fix_action` names the button: `prepare_again` (slice it again, which opens the model page) or `retry` (Try again: the
    normal Start for that job, which re-runs every check). Remove is always offered beside it."""
    queues = queues or []
    cold = cold or {}
    out: dict[str, dict[str, str]] = {}
    for e in entries:
        if not startable(e):
            continue
        if e["id"] in cold:
            reason, fix = cold[e["id"]]
            out[e["id"]] = {"reason": reason, "fix": fix, "fix_action": "prepare_again"}
            continue
        prob = e.get("problem") or {}
        if prob.get("reason"):
            # "retry" (Try again) is the normal Start for this job, which runs every check again and clears the problem
            # when they pass. A refusal can be transient (a dropped connection, a printer that was busy, space freed since)
            # and a queue frozen behind it with only Remove as the way out would be worse than the skip it replaced
            # (independent review). Remove is always offered beside it.
            out[e["id"]] = {"reason": str(prob["reason"]), "fix": str(prob.get("fix") or ""), "fix_action": "retry"}
            continue
        if printers and not any(can_take(e, p, queues) for p in printers):
            out[e["id"]] = {"reason": "Can't start: no printer in this queue can print this file.",
                            "fix": "Prepare it again for one of them.", "fix_action": "prepare_again"}
    return out


def ready_prompts(entries: list[dict[str, Any]], printers: list[dict[str, Any]],
                  busy: set[str] = frozenset(), queues: list[dict[str, Any]] | None = None,
                  stuck: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """One prompt per free printer that has something next: "SV08 Max is free. Start Owl Nightlight?".

    For each free printer, in the hub's printer order: the queues linked to it, IN THE ORDER HE PUT THE QUEUES IN, and
    within each queue its jobs in order; the first job it can print is offered. Each printer and each job is used
    once. A model or a link not yet prepared is never offered: there is nothing a Start could send. `busy` holds job
    ids already being sent. Pure.

    THIS ONLY EVER ASKS. Nothing here, or anything that reads it, starts a print: only the customer can see that the
    bed is clear."""
    queues = queues or []
    free = [p for p in printers if free_to_start(p)]
    pending = [e for e in entries if e["id"] not in busy and startable(e)]
    by_queue: dict[str, list[dict[str, Any]]] = {}
    order: list[dict[str, Any]] = []
    for e in pending:
        q = queue_of(e, queues)
        if q["id"] not in by_queue:
            by_queue[q["id"]] = []
            order.append(q)
    # Real queues in his order first; an implicit queue (an old entry whose queue is gone) after them.
    rank = {q["id"]: i for i, q in enumerate(queues)}
    order.sort(key=lambda q: rank.get(q["id"], len(rank)))
    for e in pending:
        by_queue[queue_of(e, queues)["id"]].append(e)
    taken: set[str] = set()
    stuck = stuck or {}
    out = []
    for p in free:
        pick = None
        for q in order:
            if not links(q, p["id"]):
                continue
            # A QUEUE WITH A STUCK JOB WAITS (decision 3b): only the jobs AHEAD of the first stuck one may be offered.
            # Before this a refused job was passed over and the next one offered, so the queue ran out of order.
            jobs = by_queue[q["id"]]
            first_stuck = next((i for i, e in enumerate(jobs) if e["id"] in stuck), len(jobs))
            pick = next((e for e in jobs[:first_stuck] if e["id"] not in taken and compatible(e, p)), None)
            if pick is not None:
                break
        if pick is None:
            continue
        taken.add(pick["id"])
        name = p.get("name") or p["id"]
        q = queue_of(pick, queues)
        out.append({"printer_id": p["id"], "printer_name": name, "entry_id": pick["id"], "entry_name": pick["name"],
                    "queue_id": q["id"], "queue_name": q.get("name") or "",
                    "message": f"{name} is free. Start {pick['name']}?"})
    return out


def _why_printer_cannot(printer: dict[str, Any]) -> str:
    """One plain clause for why this printer cannot take a job now ("Snapmaker U1 is printing")."""
    name = printer.get("name") or printer.get("id") or "The printer"
    state = str(printer.get("state") or "")
    if not printer.get("online"):
        return f"{name} is offline"
    if any(str(a.get("id") or "").startswith("klippy-") for a in (printer.get("alerts") or [])):
        return f"{name} has stopped and needs a restart"
    if state == "paused":
        return f"{name} is paused"
    if state in ("printing", "preparing", "busy"):
        return f"{name} is printing"
    if state not in FREE_STATES:
        return f"{name} is not ready"
    if plate_occupied(printer):
        return f"the last print is still on {name}'s plate"
    if "start" not in (printer.get("capabilities") or []):
        return f"{name} cannot start a print from here"
    return ""


def blocked_reasons(entries: list[dict[str, Any]], printers: list[dict[str, Any]], ready: list[dict[str, Any]],
                    busy: set[str] = frozenset(), queues: list[dict[str, Any]] | None = None,
                    stuck: dict[str, Any] | None = None) -> dict[str, str]:
    """entry id -> a plain sentence saying why a job that could be started has no Start offered. Pure; reads only.

    Only entries that WOULD be startable are described (a model or a link has its own wording), and an entry
    being offered right now, or being sent, has no reason. Nothing here decides or starts anything."""
    queues = queues or []
    offered = {r["entry_id"] for r in ready}
    taken_printers = {r["printer_id"] for r in ready}
    stuck = stuck or {}
    out: dict[str, str] = {}
    # Which stuck job, if any, is ahead of each job in its own queue (decision 3b: the queue waits behind it).
    ahead: dict[str, dict[str, Any]] = {}
    first_stuck_in: dict[str, dict[str, Any]] = {}
    for e in entries:
        if not startable(e) or e["id"] in busy:
            continue
        qid = queue_of(e, queues)["id"]
        if qid in first_stuck_in:
            ahead[e["id"]] = first_stuck_in[qid]
        elif e["id"] in stuck:
            first_stuck_in[qid] = e
    for e in entries:
        if e["id"] in offered or e["id"] in busy or not startable(e):
            continue
        if e["id"] in stuck:
            out[e["id"]] = stuck[e["id"]]["reason"]
            continue
        if e["id"] in ahead:
            out[e["id"]] = (f"Waiting: {ahead[e['id']].get('name') or 'the job'} is ahead of it and can't start. "
                            "Fix that job or remove it, and this one moves up.")
            continue
        usable = [p for p in printers if can_take(e, p, queues)]
        if not usable:
            out[e["id"]] = ("Can't start yet: no printer in this queue can print this file. "
                            "Prepare it again for one of them.")
            continue
        waiting_on_plate = [p for p in usable if plate_occupied(p) and p.get("online") and p.get("state") in FREE_STATES]
        if waiting_on_plate and not any(free_to_start(p) for p in usable):
            who = waiting_on_plate[0].get("name") or waiting_on_plate[0].get("id") or "the printer"
            out[e["id"]] = f"Waiting: take the last print off {who}, then tap Plate cleared."
            continue
        clauses = [c for c in (_why_printer_cannot(p) for p in usable) if c]
        # Free printers in this queue that the FILE does not suit: the queue says "any printer", so a maker watching an
        # idle Voron and A1 needs to be told why this job waits for the busy SV08 Max (real-maker check).
        q = queue_of(e, queues)
        passed_over = [p for p in printers if p not in usable and links(q, p.get("id", "")) and free_to_start(p)]
        if clauses and passed_over and len(usable) == 1:
            for_whom = usable[0].get("name") or usable[0].get("id") or "one printer"
            out[e["id"]] = (f"Can't start yet: {clauses[0]}. This file was made for {for_whom}, so the other printers in "
                            "this queue can't print it. Prepare it again to print it on another printer now.")
        elif clauses and passed_over:
            out[e["id"]] = ("Can't start yet: " + ", ".join(clauses[:3]) + ". This file was made for those printers, so "
                            "the others in this queue can't print it. Prepare it again to print it on another printer now.")
        elif clauses:
            out[e["id"]] = "Can't start yet: " + ", ".join(clauses[:3]) + "."
        elif any(p["id"] in taken_printers for p in usable):
            out[e["id"]] = "Can't start yet: waiting for the job ahead of it in the queue."
    return out


# ---------------------------------------------------------------------------------------------------- printing now
_JOB_SUFFIXES = (".gcode.3mf", ".3mf", ".gcode", ".gco", ".gc")
_COPY_NUMBER = re.compile(r" \(\d+\)$")


def job_stem(name: str) -> str:
    """What a printer calls a job, made comparable: no folder, no job ending (`.gcode.3mf`, `.3mf`, `.gcode`...: a Bambu
    reports its job without them), no ` (2)` a non-clobbering upload added, case and space/underscore ignored."""
    base = str(name or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
    changed = True
    while changed:
        changed = False
        for suf in _JOB_SUFFIXES:
            if base.lower().endswith(suf) and len(base) > len(suf):
                base = base[: -len(suf)]
                changed = True
                break
    base = _COPY_NUMBER.sub("", base)
    return re.sub(r"[\s_]+", "_", base).strip("_").casefold()


def _when(raw: Any) -> datetime | None:
    """An ISO time from a row or a printer's job, timezone-aware, or None."""
    if not isinstance(raw, str) or not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def job_stem_display(name: str) -> str:
    """The file's name as a printer's Files screen shows it: no folder, no `.gcode.3mf` / `.3mf` / `.gcode` ending."""
    base = str(name or "").replace("\\", "/").rsplit("/", 1)[-1]
    for suf in (".gcode.3mf", ".3mf", ".gcode", ".gco", ".gc"):
        if base.lower().endswith(suf):
            return base[: -len(suf)]
    return base


def printing_now(entries: list[dict[str, Any]], printers: list[dict[str, Any]],
                 queues: list[dict[str, Any]] | None = None) -> dict[str, str]:
    """entry id -> the printer that is printing (or paused on) this job's file right now. Pure.

    A job started outside the queue (from the printer's screen, Bambu Studio, an FTP upload) is still in the queue,
    and offering it as Ready would invite printing it twice. Matched by file name (`job_stem`) on a printer the job could
    print on; one entry per printing job. It is NOT removed: he decides that.

    A job queued AFTER that print started is another copy he wants ("print another one"), not this print: it is left
    alone, so it stays Ready rather than vanishing. When either time is unknown the name match stands."""
    queues = queues or []
    out: dict[str, str] = {}
    for p in printers:
        if p.get("state") not in ("printing", "paused"):
            continue
        job = p.get("job") or {}
        js = job_stem(job.get("file") or "")
        if not js:
            continue
        started = _when(job.get("started_at"))
        for e in entries:
            if e["id"] in out or not startable(e) or not can_take(e, p, queues):
                continue
            added = _when(e.get("added_at"))
            if started is not None and added is not None and added > started:
                continue
            names = [e.get("file_name"), e.get("printer_path"), (e.get("loaded") or {}).get("path")]
            if any(n and job_stem(n) == js for n in names):
                out[e["id"]] = p["id"]
                break
    return out


def _same_file(listing: list[dict[str, Any]], file_name: str, size: int) -> dict[str, Any] | None:
    """The file in `listing` that is this one: the same name (or the same name with a ` (2)` a non-clobbering upload
    added) AND the same size. The exact name first. None when there is none."""
    low = file_name.lower()
    ending = next((suf for suf in _JOB_SUFFIXES if low.endswith(suf)), "")
    stem = file_name[: len(file_name) - len(ending)] if ending else file_name
    copy = re.compile(re.escape(stem) + r" \(\d+\)" + re.escape(ending) + r"$", re.I)
    rows = [r for r in listing if int(r.get("size") or -1) == size]
    exact = next((r for r in rows if str(r.get("name") or "") == file_name), None)
    return exact or next((r for r in rows if copy.fullmatch(str(r.get("name") or ""))), None)


# ---------------------------------------------------------------------------------------------------- sending + starting
@dataclass
class Transfer:
    """One tap on Start: check room, send the file, start it. Kept in memory; the queue entry is the durable part."""
    entry_id: str
    printer_id: str
    printer_name: str
    file_name: str
    total_bytes: int
    state: str = "checking"          # checking | uploading | starting | started | refused | failed
    sent_bytes: int = 0
    free_bytes: int | None = None      # None = the printer could not say
    space_known: bool = True
    reason: str = ""
    fix: str = ""
    # What the pre-flight check found, as `preflight.Report.to_dict()`. None until it has run. It is carried on
    # the transfer rather than only in the refusal so that the things that did NOT block -- a worth-a-look
    # warning, a check that was skipped -- still reach the phone on a send that went ahead.
    preflight: dict[str, Any] | None = None
    # A multi-tool Bambu start (drivers/bambu_mapping.py): the start arguments the customer confirmed, and what each
    # colour was paired with. None for every other printer.
    tray_args: dict[str, Any] | None = None
    tray_pairs: list[dict[str, Any]] | None = None
    # READY MEANS LOADED: the file was already put on this printer when it was queued (`QueueService._preload`), so the
    # start uses that copy and sends nothing. `wait_preload`: it was still being put there when Start was pressed.
    preloaded: str | None = None
    wait_preload: bool = False
    from_printer: bool = False
    updated_at: float = field(default_factory=time.time)

    @property
    def active(self) -> bool:
        return self.state in ("checking", "uploading", "starting")

    def to_dict(self) -> dict[str, Any]:
        return {"entry_id": self.entry_id, "printer_id": self.printer_id, "printer_name": self.printer_name,
                "file_name": self.file_name, "state": self.state, "sent_bytes": self.sent_bytes,
                "total_bytes": self.total_bytes, "free_bytes": self.free_bytes,
                "reason": self.reason, "fix": self.fix, "preflight": self.preflight,
                "sent_before": self.from_printer,
                **({"trays": self.tray_pairs} if self.tray_pairs is not None else {})}


LIST_TRIES, LIST_AGAIN_S = 4, 10.0       # how often a printer is asked for its file list straight after a send


class QueueService:
    def __init__(self, store: QueueStore, manager: Any, executor: Any, audit: AuditLog | None = None,
                 kill_switch: Callable[[], bool] = paths.kill_switch_active, filament: Any = None,
                 prepared_maps: PreparedMaps | None = None,
                 on_sent: Callable[[str, str, Path, str | None], None] | None = None, preload: bool = True):
        self.store, self.manager, self.executor = store, manager, executor
        # Told (printer, name on the printer, the local file, the adapt job) once a file has been sent and started, so
        # the print keeps its own G-code and model (print_files.py). Blocking; run off the loop. Its failure is logged
        # and never touches the print.
        self._on_sent = on_sent
        # The user's colour answer from Make, recorded against the finished file (prepared_maps.py). Without it a queue start
        # carried no head mapping and a multi-colour file on a multi-head printer was refused.
        self.prepared_maps = prepared_maps if prepared_maps is not None else PreparedMaps()
        self.audit = audit or AuditLog()
        self._kill = kill_switch
        self._puts: dict[tuple[str, str, int, int], asyncio.Task] = {}      # put_on_printer: sends still going
        self._put_done: dict[tuple[str, str, int, int], dict[str, Any]] = {}  # and what each confirmed send became
        # How to reach `filament.FilamentService` for the "is there enough left on the reel" pre-flight check.
        #
        # A CALLABLE, NOT THE SERVICE, and the difference is a whole feature. `QueueService` is built ONCE, on
        # the first queue request, and the filament service is built lazily on ITS first request -- so a
        # service captured here could be None for the lifetime of the hub purely because of the order the two
        # were first touched, and the check would report itself skipped on every send until a restart. Resolved
        # per send instead, so it starts working the moment it exists. Raised in review.
        self._filament: Callable[[], Any] = (filament if callable(filament) else lambda: filament)
        self.transfers: dict[str, Transfer] = {}
        self._tasks: set[asyncio.Task] = set()
        # READY MEANS LOADED: a queued G-code goes onto its printer in the background (`_preload`). One send per printer at a
        # time, and never alongside a Start's own send to it (`_printer_lock`).
        self.preload_enabled = preload
        self._printer_locks: dict[str, asyncio.Lock] = {}
        self._loaded_checked: dict[str, float] = {}      # printer id -> when its file list last confirmed the records
        self._preloads: dict[str, asyncio.Task] = {}
        self._loading: dict[str, dict[str, int]] = {}

    @property
    def filament(self) -> Any:
        """The filament service right now, or None. Never raises: a broken lookup is a skipped check."""
        try:
            return self._filament()
        except Exception as e:                    # noqa: BLE001 - a lookup must not be able to stop a print
            log.warning("could not reach the filament service for a pre-flight check: %s", e)
            return None

    # ---- reading ---------------------------------------------------------------------------------------
    def busy_entries(self) -> set[str]:
        return {t.entry_id for t in self.transfers.values() if t.active}

    def public(self, e: dict[str, Any], queues: list[dict[str, Any]]) -> dict[str, Any]:
        """One entry as the apps read it. `target_printer` is still filled in -- the printer, when the entry's queue
        prints on exactly one -- so an app from before named queues keeps showing where a job will print."""
        q = queue_of(e, queues)
        pub = {k: v for k, v in e.items() if k != "file_name"}
        pub["kind"] = kind_of(e)
        pub["queue_id"] = q["id"]
        pub["target_printer"] = sole_printer(q)
        pub["startable"] = startable(e)
        # WHERE THE HUB KEEPS THIS JOB'S FILE, so the app can open its layers (`/v1/preview/toolpaths {path}`) from the queue row
        # (layers on any G-code, a queue job included). Only for a job that holds a file of its own.
        if kind_of(e) == KIND_FILE and e.get("file_name"):
            fp = self.store.file_path(e)
            if fp.is_file():
                pub["file_path"] = str(fp)
        t = self.transfers.get(e["id"])
        pub["transfer"] = t.to_dict() if t else None
        pub["loaded"] = self._loaded_view(e)
        return pub

    def _loaded_view(self, e: dict[str, Any]) -> dict[str, Any] | None:
        """`loaded` as the apps read it: the record, with live progress while sending. A record left at "sending" by a
        hub that stopped mid-send is shown as what it is, a send that did not finish."""
        ld = e.get("loaded")
        if not isinstance(ld, dict):
            return None
        out = dict(ld)
        if out.get("state") == "sending":
            live = self._loading.get(e["id"])
            pname = out.get("printer_name") or "the printer"
            if live is None:
                # Not "it will be sent when you press Print": on a printer PrinterPilot cannot start there is no such
                # Print. `retry_failed_preloads` sends it again on this same queue read.
                out.update(state="failed", sentence=f"Could not put it on the {pname}: the hub stopped while sending it. "
                                                    "PrinterPilot is sending it again.")
            else:
                out.update(sent_bytes=live["sent"], total_bytes=live["total"])
                pct = int(100 * live["sent"] / live["total"]) if live["total"] else 0
                out["sentence"] = f"Sending to the {pname}… {pct}%"
        return out

    def view(self) -> dict[str, Any]:
        queues, entries = self.store.snapshot()
        return {"queues": [public_queue(q, entries, queues) for q in all_queues(queues, entries)],
                "entries": [self.public(e, queues) for e in entries], "ready": []}

    async def view_with_ready(self) -> dict[str, Any]:
        printers = await self.manager.printers()
        try:
            await asyncio.to_thread(self.store.ensure_defaults, [(p["id"], p.get("name") or p["id"]) for p in printers])
        except QueueError as e:
            log.error("could not set up the default queues: %s", e.reason)
        await self.reconcile_loaded(printers)
        doc = self.view()
        queues, entries = self.store.snapshot()
        self.retry_failed_preloads(entries)
        cold = await asyncio.to_thread(self._cold_beds, entries)
        stuck = stuck_reasons(entries, printers, queues, cold)
        # PRINTING NOW: a job whose file a printer is already printing is never offered as Ready again.
        now = printing_now(entries, printers, queues)
        busy = self.busy_entries() | set(now)
        doc["ready"] = ready_prompts(entries, printers, busy, queues, stuck)
        # `blocked_reason`: why a startable job has no Start offered. A new key on the row; apps that do not read it are unaffected.
        why = blocked_reasons(entries, printers, doc["ready"], busy, queues, stuck)
        names = {p["id"]: p.get("name") or p["id"] for p in printers}
        on_screen = self._start_on_printer_sentences(entries, printers, queues)
        for row in doc["entries"]:
            row["printing_now"] = now.get(row["id"])
            row["blocked_reason"] = why.get(row["id"])
            # NEVER A DEAD END (beside a printer reading Ready). Where PrinterPilot cannot start it, the file is on the printer:
            # say what to tap.
            said = on_screen.get(row["id"]) or {}
            row["start_on_printer"] = said.get("sentence")
            # The same, in two parts ("UX is poor": the whole paragraph sat on every Jobs row): the steps on the
            # printer's screen, and how to let PrinterPilot start it instead (None when that is not the reason).
            row["start_on_printer_steps"] = said.get("steps")
            row["start_from_app"] = said.get("from_app")
            if row["start_on_printer"] and not now.get(row["id"]):
                row["blocked_reason"] = row["start_on_printer"]
            if row["printing_now"]:
                row["blocked_reason"] = f"Printing now on the {names.get(row['printing_now'])}."
            # `stuck`: this job cannot start as it is, and its queue waits behind it. `fix_action` is the button the
            # row carries: `prepare_again` or `remove`. Remove is always offered beside it.
            row["stuck"] = stuck.get(row["id"])
        return doc

    def _start_on_printer_sentences(self, entries: list[dict[str, Any]], printers: list[dict[str, Any]],
                                    queues: list[dict[str, Any]]) -> dict[str, dict[str, str | None]]:
        """entry id -> how to start it from the printer's own screen, for a free printer PrinterPilot cannot start (a
        Bambu A1, whose start has never been sent to the machine; an H3C refusing unsigned commands). Pure but for
        asking the driver why start is withheld. Never raises. -> {sentence, steps, from_app}."""
        out: dict[str, dict[str, str | None]] = {}
        by_id = {p["id"]: p for p in printers}
        for e in entries:
            try:
                if not startable(e) or kind_of(e) not in (KIND_FILE, KIND_PRINTER_FILE):
                    continue
                pid = e.get("on_printer") if kind_of(e) == KIND_PRINTER_FILE else sole_printer(queue_of(e, queues))
                p = by_id.get(pid or "")
                if p is None or not p.get("online") or "start" in (p.get("capabilities") or []):
                    continue
                if str(p.get("state") or "") not in FREE_STATES:
                    continue
                name = p.get("name") or pid
                ld = e.get("loaded") or {}
                shown = job_stem_display(str(e.get("printer_path") or ld.get("path") or e.get("file_name") or ""))
                steps = f"open Files, choose {shown}, then tap Print"
                if ld.get("state") == "missing":
                    continue                      # the file is gone from the printer: there is nothing to tap there
                if kind_of(e) == KIND_PRINTER_FILE or ld.get("state") == "on_printer":
                    sentence = f"It is on the {name}. Start it on the printer's screen: {steps}."
                elif ld.get("state") == "sending":
                    sentence = f"It is being put on the {name} now. Then start it on the printer's screen: {steps}."
                else:
                    sentence = f"Start it on the {name}'s screen once it is there: {steps}."
                drv = self.manager.get_driver(pid)
                withheld = getattr(drv, "start_withheld", None)
                from_app = None
                if callable(withheld) and withheld() is not None:
                    from_app = (f"To start it from PrinterPilot instead, turn on LAN Only and then Developer Mode in the "
                                f"{name}'s network settings (that turns off Bambu Handy for it).")
                    sentence += " " + from_app
                out[e["id"]] = {"sentence": sentence, "steps": f"On the printer's screen: {steps}.", "from_app": from_app}
            except Exception:                           # noqa: BLE001 - a missing sentence must never break the queue
                log.exception("could not word how to start %s on its printer", e.get("id"))
        return out

    def _cold_beds(self, entries: list[dict[str, Any]]) -> dict[str, tuple[str, str]]:
        """entry id -> (reason, fix) for every queued file whose bed is under 50 C. Cached per file (path, size, mtime),
        so a queue read does not re-open every file. Never raises: an unreadable file is "cannot tell"."""
        out: dict[str, tuple[str, str]] = {}
        cache = self.__dict__.setdefault("_cold_cache", {})
        for e in entries:
            if kind_of(e) != KIND_FILE or not e.get("file_name"):
                continue
            try:
                path = self.store.file_path(e)
                st = path.stat()
            except (OSError, KeyError, QueueError):
                continue
            key = (str(path), st.st_size, st.st_mtime)
            if key not in cache:
                cache[key] = cold_bed(path, str(e.get("name") or e["file_name"]))
            if len(cache) > 512:      # one entry per file version; a long uptime must not grow it for ever
                cache.clear()
                cache[key] = cold_bed(path, str(e.get("name") or e["file_name"]))
            if cache[key] is not None:
                out[e["id"]] = cache[key]
        return out

    # ---- starting --------------------------------------------------------------------------------------
    def _audit(self, printer_id: str, decision: str, **fields: Any) -> None:
        try:
            self.audit.write(printer=printer_id, action="queue_upload", decision=decision, **fields)
        except OSError as e:
            log.error("could not write the audit log for a queue upload: %s", e)

    async def start(self, entry_id: str, printer_id: str | None, *, send_anyway: bool = False,
                    mapping_confirmed: bool = False, allow_colour_mismatch: bool = False,
                    trays: dict[str, Any] | None = None) -> Transfer:
        """Everything that can be refused is refused HERE, before the response, so the phone hears about it at once.
        On success the send continues in the background and the returned `Transfer` is polled.

        `send_anyway` overrides a PRE-FLIGHT stop and nothing else. A stop means the machine's own numbers say the file
        will not print, and the customer is told which one and what to do; it is still their printer, so they can
        overrule it. Every other refusal in this method is unaffected -- `send_anyway` does not make room on a full
        printer, does not reach an offline one, and does not start a print on a busy one."""
        entry = self.store.get(entry_id)
        if entry is None:
            raise QueueError(404, "That job is not in the queue any more.", "Pull down to refresh the queue.")
        if self._kill():
            raise QueueError(503, "The PrinterPilot kill switch is on.", "Starting prints is paused. Status and cameras still work.")
        if entry_id in self.busy_entries():
            raise QueueError(409, f"{entry['name']} is already being sent.", "Wait for it to finish.")
        if not startable(entry):
            what = "downloaded and prepared" if kind_of(entry) == KIND_LINK else "prepared"
            raise QueueError(409, f"{entry['name']} has not been {what} yet, so there is no file to start.",
                             "Tap Prepare on it in the queue. The prepared file takes its place in the queue.")
        printers = {p["id"]: p for p in await self.manager.printers()}
        queues = self.store.queues()
        queue = queue_of(entry, queues)
        pid = printer_id or sole_printer(queue) or (entry.get("on_printer") if kind_of(entry) == KIND_PRINTER_FILE else None)
        if pid is None:
            ready = [r for r in ready_prompts([entry], list(printers.values()), queues=queues)
                     if r["entry_id"] == entry_id]
            if not ready:
                raise QueueError(409, f"No printer that can print {entry['name']} is free right now.",
                                 "Wait for one to finish and clear its bed, then try again.")
            pid = ready[0]["printer_id"]
        printer = printers.get(pid)
        if printer is None:
            raise QueueError(404, "No such printer.", "Pick one of your printers.")
        name = printer.get("name") or pid
        if kind_of(entry) == KIND_PRINTER_FILE and entry.get("on_printer") != pid:
            raise QueueError(422, f"{entry['name']} is a file on another printer's own storage, so it can only print there.",
                             "Start it on the printer it is on.")
        if (str(entry.get("file_name") or "").lower().endswith(PROJECT_SUFFIXES)
                and str(printer.get("family") or "") != "bambu"):
            raise QueueError(422, f"{entry['name']} is a Bambu Studio project, which only a Bambu printer can print.",
                             "Start it on a Bambu printer, or prepare the model again for this one.")
        if not compatible(entry, printer):
            pf = entry.get("prepared_for") or {}
            was = " ".join(x for x in (pf.get("brand"), pf.get("model")) if x) or "another printer"
            raise QueueError(422, f"{entry['name']} was prepared for {was}, not for {name}.",
                             "Prepare the file again for this printer, or start it on the printer it was made for.")
        if not links(queue, pid):
            where = queue.get("name") or "its queue"
            raise QueueError(422, f"{entry['name']} is in {where}, which does not print on {name}.",
                             f"Start it on one of that queue's printers, or move it to a queue that prints on {name}.")
        if any(t.active and t.printer_id == pid for t in self.transfers.values()):
            raise QueueError(409, f"A file is already being sent to {name}.", "Wait for it to finish.")
        drv = self.manager.get_driver(pid)
        if drv is None or not printer.get("online"):
            raise QueueError(502, f"The hub cannot reach {name} right now.", "Check the printer is on and on the network.")
        if "start" not in drv.capabilities:
            # The printer's own reason first (a Bambu demanding signed commands names the setting that fixes it).
            withheld = getattr(drv, "start_withheld", None)
            why = withheld() if callable(withheld) else None
            if why is not None:
                raise QueueError(422, why[0], why[1] + " The file was not sent.")
            raise QueueError(422, f"PrinterPilot cannot start prints on {name} yet.",
                             "The file was not sent. Start this job from the printer itself.")
        try:
            state = await drv.current_state()
        except DriverError as e:
            raise QueueError(502, e.reason, e.fix) from e
        if state not in FREE_STATES:
            raise QueueError(409, f"{name} is {state} right now, so it cannot take a new job.",
                             "Wait until it has finished and its bed is clear.")
        if kind_of(entry) == KIND_PRINTER_FILE:
            return await self._start_on_printer(entry, pid, name, drv, state)
        path = self.store.file_path(entry)
        if not path.is_file():
            self._problem(entry_id, f"The hub's copy of {entry['name']} is missing.", "Remove it from the queue and add it again.")
            raise QueueError(409, f"The hub's copy of {entry['name']} is missing.", "Remove it from the queue and add it again.")

        t = Transfer(entry_id, pid, name, entry["file_name"], path.stat().st_size)
        # WHICH TRAY TAKES EACH COLOUR, on a multi-tool Bambu (the H3C). Checked HERE, before anything is sent: an
        # unconfirmed choice, a missing tray, a different material or (unless the customer said so) a different colour
        # is refused now, in words, rather than after a long upload. The same check runs again at the start itself.
        if getattr(drv, "needs_tray_mapping", None) is not None and drv.needs_tray_mapping():
            from .drivers.bambu_mapping import MappingProblem
            if not mapping_confirmed:
                raise QueueError(422, f"Which tray each colour of {entry['name']} comes from has not been confirmed.",
                                 "Check the trays for each colour, then start it again.", needs_tray_confirmation=True)
            try:
                plan = await asyncio.to_thread(drv.check_local_start, path, trays=trays,
                                               allow_colour_mismatch=allow_colour_mismatch)
            except MappingProblem as e:
                self._audit(pid, "refused_tray_mapping", file=entry["file_name"], reason=e.reason)
                raise QueueError(422, e.reason, e.fix, **e.extra) from e
            t.tray_args = {"mapping_confirmed": True, "allow_colour_mismatch": allow_colour_mismatch,
                           **({"trays": trays} if trays is not None else {})}
            t.tray_pairs = plan["pairs"]
        # READY MEANS LOADED: the file is already on this printer (put there when it was queued), or is being put there
        # now. Only the UPLOAD is skipped; every check above and below still runs. A copy that has gone, or changed
        # size, is forgotten and the file is sent as before.
        ld = entry.get("loaded") or {}
        if ld.get("printer_id") == pid and ld.get("state") == "on_printer":
            t.preloaded = await self._still_on_printer(drv, ld)
            if t.preloaded is None:
                self._set_loaded(entry_id, None)
        elif (ld.get("printer_id") == pid and ld.get("state") == "sending" and entry_id in self._loading) \
                or self._preload_running(entry_id):
            # Still being put there, or about to be ("Print now" adds and starts at once, so the background send may not
            # have said "sending" yet): wait for it under the printer's lock and use its copy, never send a second one.
            t.wait_preload = True
        # THE FREE-SPACE RULE, checked before the response. A file that KNOWN free space says will not fit is refused
        # here: nothing is sent, nothing on the printer is touched, and the entry stays. A printer that cannot say how
        # much room it has (`free_bytes` None) is let through, by the user's decision; `_run` explains a failure.
        try:
            if t.preloaded is None and not t.wait_preload:
                t.free_bytes = await drv.require_room(t.total_bytes, entry["file_name"])
        except NoRoom as e:
            self._refuse(entry_id, t, "refused", e.reason, e.fix, free=e.free_bytes)
            self._audit(pid, "refused_no_room", file=entry["file_name"], bytes=t.total_bytes, free=e.free_bytes)
            raise QueueError(507, e.reason, e.fix, file_bytes=e.file_bytes, free_bytes=e.free_bytes) from e
        except DriverError as e:
            self._refuse(entry_id, t, "failed", e.reason, e.fix)
            raise QueueError(502, e.reason, e.fix) from e

        # THE PRE-FLIGHT CHECK. Read-only against both the file and the printer, so it changes nothing on
        # either and is safe even though the printer may be mid-print. It runs AFTER the cheap refusals above,
        # because there is no point reading an 11 MB file to tell someone their printer is unplugged.
        #
        # It never prevents a send on its own account: a check that could not run is reported as skipped and the
        # file goes. Only a STOP holds the send, and only until the customer says send anyway.
        #
        # SHOWN AS "checking" FROM HERE, so the queue says so while the file is read and a second tap is refused.
        self.transfers[entry_id] = t
        try:
            try:
                report = await preflight.run(path, drv, printer, filament=self.filament)
            except Exception as e:                # a broken check must never be the reason a print cannot start
                log.exception("pre-flight check failed, sending anyway")
                report = preflight.Report([preflight.Finding(
                    "preflight", preflight.SKIPPED, "The hub could not check this file before sending it.",
                    "The file was sent anyway. Nothing is known to be wrong with it.",
                    {"error": f"{type(e).__name__}"})])
            # THE BED FLOOR (bed_floor.py) is NOT a pre-flight stop: `send_anyway` does not reach it.
            cold = await asyncio.to_thread(cold_bed, path, entry["name"])
        except BaseException:                     # cancelled or broken: never left "checking" for ever
            self.transfers.pop(entry_id, None)
            raise
        t.preflight = report.to_dict()
        if cold is not None:
            self._refuse(entry_id, t, "refused", cold[0], cold[1])
            self._audit(pid, "refused_bed_under_50c", file=entry["file_name"])
            raise QueueError(422, cold[0], cold[1])
        if report.blocked and not send_anyway:
            first = report.stops[0]
            self._refuse(entry_id, t, "refused", report.headline(), first.fix)
            self._audit(pid, "refused_preflight", file=entry["file_name"],
                        checks=[f.check for f in report.stops])
            raise QueueError(412, report.headline(), first.fix, preflight=t.preflight)
        if report.blocked:
            self._audit(pid, "sent_despite_preflight", file=entry["file_name"],
                        checks=[f.check for f in report.stops])

        t.space_known = t.free_bytes is not None or t.preloaded is not None or t.wait_preload
        t.state = "uploading"
        self._problem(entry_id, None)
        task = asyncio.create_task(self._run(t, drv, path, state), name=f"queue-send-{entry_id}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return t

    async def _start_on_printer(self, entry: dict[str, Any], pid: str, name: str, drv: Any, state: str) -> Transfer:
        """A file already on this printer's own storage: nothing is uploaded and no room is needed, so the free-space
        rule and the pre-flight check (which reads the hub's own copy of a file) do not apply. It starts the way the
        printer's Files page starts a file, through the normal command path with `expect_state`. Asked first: is the
        file still there? A file deleted on the printer since it was queued is said in words, not sent as a start."""
        remote = str(entry.get("printer_path") or "")
        try:
            await drv.file_metadata(remote)
        except Unsupported as e:                      # this printer cannot say; the start itself reads the file
            log.info("could not ask %s about %s before starting it: %s", pid, remote, type(e).__name__)
        except DriverError as e:
            why = f"{entry['name']} is no longer on {name}, or {name} would not say."
            self._problem(entry["id"], why, "Remove it from the queue, or check the printer's files.")
            raise QueueError(409, why, "Remove it from the queue, or check the printer's files.", detail=e.reason) from e
        except Exception as e:                        # noqa: BLE001 - anything else: try the start, which checks the file
            log.info("could not ask %s about %s before starting it: %s", pid, remote, type(e).__name__)
        t = Transfer(entry["id"], pid, name, remote, 0, state="starting", space_known=True)
        self.transfers[entry["id"]] = t
        self._problem(entry["id"], None)
        task = asyncio.create_task(self._run_on_printer(t, drv, remote, state), name=f"queue-start-{entry['id']}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return t

    async def _run_on_printer(self, t: Transfer, drv: Any, remote: str, state: str) -> None:
        try:
            now = await drv.current_state()
            if now not in FREE_STATES:
                raise DriverError(f"{t.printer_name} became {now} before the job could start.",
                                  "It was not started. Try again when it is free and its bed is clear.")
            args: dict[str, Any] = {"file": remote}
            try:
                heads = await asyncio.to_thread(self.prepared_maps.on_printer, t.printer_id, remote)
            except Exception:                         # noqa: BLE001 -- a lookup that fails is "no record"
                heads = None
            if heads:
                try:
                    ft = await drv.file_tools(remote)
                except Exception:                     # noqa: BLE001 -- the driver then refuses in words if it needs one
                    ft = {}
                tools = [r.get("tool") for r in ft.get("tools") or []]
                if ft.get("needs_mapping") and tools and all(isinstance(x, int) and x in heads for x in tools):
                    args.update({"mapping": [heads[x] for x in tools], "tools": tools})
            r = await self.executor.execute(t.printer_id, {"action": "start", "args": args, "expect_state": now})
            if r.status != 200:
                raise DriverError(r.body.get("reason") or "The printer did not start the job.", r.body.get("fix") or "")
        except DriverError as e:
            self._refuse(t.entry_id, t, "failed", e.reason, e.fix)
            self._audit(t.printer_id, "failed", file=remote, reason=e.reason, on_printer=True)
            return
        except asyncio.CancelledError:
            self._refuse(t.entry_id, t, "failed", "The hub stopped while starting the job.",
                         "The job is still in your queue. Start it again.")
            raise
        except Exception as e:                        # never leave a transfer "starting" forever, never hide why
            log.exception("queue start on printer failed")
            self._refuse(t.entry_id, t, "failed", "Something unexpected went wrong while starting the job.",
                         "The job is still in your queue. Try again; if it keeps happening, check the hub's log.")
            self._audit(t.printer_id, "failed", file=remote, reason=f"{type(e).__name__}: {e}")
            return
        t.state, t.updated_at = "started", time.time()
        self._audit(t.printer_id, "started_on_printer", file=remote)
        try:
            self.store.remove(t.entry_id)
        except QueueError as e:
            log.error("started but could not leave the queue: %s", e.reason)
            t.reason, t.fix = "Started, but it could not be taken off the queue.", "Remove it from the queue yourself."

    async def _recorded_mapping(self, t: Transfer, drv: Any, path: Path, stored: str) -> dict[str, Any]:
        """`{"mapping", "tools"}` for the start, from the answer recorded for THIS file on THIS printer, or `{}`.

        `{}` is the old behaviour exactly: a file that needs a mapping is then refused by the driver in words, never
        started with a guessed one. A record that does not cover every colour the printer says the file uses is not
        used either -- a partial map would leave the rest to the firmware's identity default."""
        try:
            heads = await asyncio.to_thread(self.prepared_maps.for_file, path, t.printer_id)
        except Exception:                             # noqa: BLE001 -- a lookup that fails is "no record"
            log.exception("could not read the recorded colour mapping")
            return {}
        if not heads:
            return {}
        try:
            await asyncio.to_thread(self.prepared_maps.remember_on_printer, t.printer_id, stored, heads,
                                    t.total_bytes)
        except OSError:
            log.exception("could not record the colour mapping against the printer's copy")
        try:
            ft = await drv.file_tools(stored)
        except DriverError:
            return {}
        if not ft.get("needs_mapping"):
            return {}
        tools = [r.get("tool") for r in ft.get("tools") or []]
        if not tools or not all(isinstance(x, int) and x in heads for x in tools):
            return {}
        return {"mapping": [heads[x] for x in tools], "tools": tools}

    def _problem(self, entry_id: str, reason: str | None, fix: str = "") -> None:
        try:
            self.store.set_problem(entry_id, {"reason": reason, "fix": fix, "at": now_iso()} if reason else None)
        except QueueError as e:
            log.error("could not record a queue problem: %s", e.reason)

    def _refuse(self, entry_id: str, t: Transfer, state: str, reason: str, fix: str, free: int | None = None) -> None:
        t.state, t.reason, t.fix, t.updated_at = state, reason, fix, time.time()
        if free is not None:
            t.free_bytes = free
        self.transfers[entry_id] = t
        self._problem(entry_id, reason, fix)      # stays on the entry, so the queue row itself says why

    @staticmethod
    def _unknown_space_note(t: Transfer, fix: str) -> str:
        """When a send fails to a printer that could not report its room, say so: the file may simply not have fit."""
        if t.space_known:
            return fix
        return (f"{fix} {t.printer_name} could not tell the hub how much room it had before the file was sent, so the "
                f"hub tried anyway. It may not have fitted. Nothing was deleted and the job is still in your queue.").strip()

    async def _run(self, t: Transfer, drv: Any, path: Path, state: str) -> None:
        def progress(sent: int, total: int) -> None:
            t.sent_bytes, t.total_bytes, t.updated_at = sent, total, time.time()

        try:
            stored = await self._send_or_reuse(t, drv, path, progress)
            t.sent_bytes = t.total_bytes
            t.state = "starting"
            now = await drv.current_state()          # the bed may have been used while the file travelled
            if now not in FREE_STATES:
                raise DriverError(f"{t.printer_name} became {now} while the file was being sent.",
                                  f"The file is on {t.printer_name} as {stored} but was not started.")
            if t.tray_args is not None:
                args: dict[str, Any] = {"file": stored, **t.tray_args}
            else:
                args = {"file": stored, **(await self._recorded_mapping(t, drv, path, stored))}
            r = await self.executor.execute(t.printer_id, {"action": "start", "args": args,
                                                           "expect_state": now})
            if r.status != 200:
                reason = r.body.get("reason") or "The printer did not start the job."
                raise DriverError(reason, (r.body.get("fix") or "") + f" The file is on {t.printer_name} as {stored}.")
        except NoRoom as e:
            self._refuse(t.entry_id, t, "refused", e.reason, e.fix, free=e.free_bytes)
            self._audit(t.printer_id, "refused_no_room", file=t.file_name, bytes=t.total_bytes, free=e.free_bytes)
            return
        except DriverError as e:
            self._refuse(t.entry_id, t, "failed", e.reason, self._unknown_space_note(t, e.fix))
            self._audit(t.printer_id, "failed", file=t.file_name, reason=e.reason, space_known=t.space_known)
            return
        except asyncio.CancelledError:
            self._refuse(t.entry_id, t, "failed", "The hub stopped while sending the file.",
                         "The job is still in your queue. Start it again.")
            raise
        except Exception as e:                        # never leave a transfer "uploading" forever, never hide why
            log.exception("queue send failed")
            self._refuse(t.entry_id, t, "failed", "Something unexpected went wrong while sending the file.",
                         self._unknown_space_note(t, "The job is still in your queue. Try again; if it keeps happening, "
                                                     "check the hub's log."))
            self._audit(t.printer_id, "failed", file=t.file_name, reason=f"{type(e).__name__}: {e}")
            return
        t.state, t.updated_at = "started", time.time()
        self._audit(t.printer_id, "started_from_printer_copy" if t.from_printer else "sent", file=stored,
                    bytes=t.total_bytes)
        if self._on_sent is not None:
            entry = self.store.get(t.entry_id) or {}
            try:
                await asyncio.to_thread(self._on_sent, t.printer_id, stored, path, entry.get("adapt_job"))
            except Exception:                         # noqa: BLE001 - keeping a copy is extra; the print has started
                log.exception("could not keep the sent file with its print")
        try:
            self.store.remove(t.entry_id)             # it is on a printer now; it is no longer "next"
        except QueueError as e:
            log.error("started but could not leave the queue: %s", e.reason)
            t.reason, t.fix = "Started, but it could not be taken off the queue.", "Remove it from the queue yourself."

    # ---- READY MEANS LOADED -------------------------------------------------------------
    # A prepared file queued for ONE printer is put on that printer's own storage in the background, when it is queued, so
    # the job is there to see on the printer and Print does not wait on an upload. The rules are the queue's own: the bed
    # floor first (never weakened), the pre-flight check (nothing goes when it would stop the print), the free-space rule
    # (inside `upload_gcode`), nothing on the printer overwritten or deleted, and a file already there with the same name
    # and size is ADOPTED rather than sent again. Uploading while the printer prints is allowed (the printer need not be
    # idle for an upload). Nothing here ever STARTS a print.
    def _printer_lock(self, pid: str) -> asyncio.Lock:
        lock = self._printer_locks.get(pid)
        if lock is None:
            lock = self._printer_locks[pid] = asyncio.Lock()
        return lock

    def _set_loaded(self, entry_id: str, loaded: dict[str, Any] | None) -> None:
        try:
            self.store.set_loaded(entry_id, loaded)
        except QueueError as e:
            log.error("could not record where a queued file is: %s", e.reason)

    @staticmethod
    def _loaded(state: str, pid: str, pname: str, path: str | None, size: int | None, sentence: str) -> dict[str, Any]:
        return {"state": state, "printer_id": pid, "printer_name": pname, "path": path, "size_bytes": size,
                "at": now_iso(), "sentence": sentence}

    async def reconcile_loaded(self, printers: list[dict[str, Any]], now: float | None = None) -> int:
        """A queue entry says "on the printer, ready to print" only while the printer still has the file. The record is
        written when the file is sent or adopted and was never read again until a Start, so "Borealis dragon light" and
        "Sample+Malta globes" kept saying it was on the H3C for eight days after both files had gone. Read each online
        printer's own file list (read-only, at most once a minute per printer) and mark a record whose file is gone, or
        changed size, as `missing`. A listing that fails, a printer that is offline and a record with no size prove
        nothing, so they change nothing. Never sends, deletes or starts anything. Returns how many it marked."""
        now = time.time() if now is None else now
        try:
            entries = self.store.entries()
        except QueueError:
            return 0
        by_id = {p["id"]: p for p in printers}
        wanted: dict[str, list[dict[str, Any]]] = {}
        for e in entries:
            ld = e.get("loaded") or {}
            pid = ld.get("printer_id")
            if ld.get("state") == "on_printer" and pid in by_id and by_id[pid].get("online") and ld.get("size_bytes") \
                    and str(ld.get("path") or "") and e["id"] not in self._loading:
                wanted.setdefault(pid, []).append(e)
        marked = 0
        for pid, rows in wanted.items():
            if now - self._loaded_checked.get(pid, 0.0) < LOADED_RECHECK_S:
                continue
            drv = self.manager.get_driver(pid)
            lister = getattr(drv, "uploaded_files", None)
            if not callable(lister):
                continue
            # Stamped BEFORE the call, so a printer whose listing hangs or fails costs one wait a minute, not one per read.
            self._loaded_checked[pid] = now
            try:
                listing = await asyncio.wait_for(lister(), LOADED_LIST_TIMEOUT_S)
            except Exception as ex:                   # noqa: BLE001 - cannot confirm either way: change nothing
                log.info("could not list %s's files to confirm the queue: %s", pid, type(ex).__name__)
                continue
            pname = by_id[pid].get("name") or pid
            for e in rows:
                ld = e.get("loaded") or {}
                name = str(ld.get("path") or "").rsplit("/", 1)[-1]
                if any(str(r.get("name") or "") == name and int(r.get("size") or -1) == int(ld.get("size_bytes") or -2)
                       for r in listing):
                    continue
                if (self.store.get(e["id"]) or {}).get("loaded") != ld:
                    continue                          # re-sent or changed while the list was being read: that record is newer
                self._set_loaded(e["id"], {**{k: v for k, v in ld.items() if k not in ("retry_after",)},
                                           "state": "missing", "at": now_iso(),
                                           "sentence": f"No longer on the {pname}: the file is not in its storage. "
                                                       "Send it again, or remove it from the queue."})
                self._audit(pid, "loaded_record_missing", file=e.get("file_name"))
                marked += 1
        return marked

    async def _still_on_printer(self, drv: Any, ld: dict[str, Any]) -> str | None:
        """The name to start, when the copy recorded in `ld` is still on the printer at the same size; else None (gone,
        changed, or the printer would not list its files -- the file is then sent as before)."""
        name = str(ld.get("path") or "").rsplit("/", 1)[-1]
        if not name:
            return None
        try:
            listing = await drv.uploaded_files()
        except Exception as e:                        # noqa: BLE001 - cannot confirm: send it again, as before
            log.info("could not confirm the queued copy is still on the printer: %s", type(e).__name__)
            return None
        hit = next((r for r in listing if str(r.get("name") or "") == name
                    and int(r.get("size") or -1) == int(ld.get("size_bytes") or -2)), None)
        return name if hit is not None else None

    async def _remember_on(self, drv: Any, stored: str, path: Path) -> None:
        """Tell a driver that keeps a record of what it sent (Bambu: each project's filaments and tools, for a mapped
        start) about a copy it did not send this run."""
        hook = getattr(drv, "remember_on_printer", None)
        if not callable(hook):
            return
        try:
            await asyncio.to_thread(hook, stored, path)
        except Exception:                             # noqa: BLE001 - the start then refuses in words, never guesses
            log.exception("could not record the printer's copy of a queued file")

    async def _send_or_reuse(self, t: Transfer, drv: Any, path: Path, progress: Callable[[int, int], None]) -> str:
        """The upload step of a Start: the printer's own copy when it is there (nothing sent), else `upload_gcode`.
        Under the printer's lock, so a background send to it finishes first."""
        async with self._printer_lock(t.printer_id):
            if t.preloaded is not None or t.wait_preload:
                ld = (self.store.get(t.entry_id) or {}).get("loaded") or {}
                name = await self._still_on_printer(drv, ld) \
                    if ld.get("state") == "on_printer" and ld.get("printer_id") == t.printer_id else None
                if name is not None:
                    await self._remember_on(drv, name, path)
                    t.from_printer = True
                    t.sent_bytes = t.total_bytes
                    return name
                self._set_loaded(t.entry_id, None)
            return await drv.upload_gcode(path, t.file_name, progress)

    async def preload_target(self, entry: dict[str, Any]) -> tuple[str, dict[str, Any], Any]:
        """(printer id, printer, driver) this queued job's file would be put on, or QueueError saying why it is not."""
        name = entry.get("name") or "This job"
        fname = str(entry.get("file_name") or "").lower()
        if kind_of(entry) != KIND_FILE or not fname:
            raise QueueError(422, f"{name} is not a prepared file, so there is nothing to put on a printer yet.",
                             "Prepare it first.")
        if not (fname.endswith(FILE_SUFFIXES) or fname.endswith(".gcode.3mf")):
            raise QueueError(422, f"{name} is not a file a printer prints.", "Prepare it first.")
        queue = queue_of(entry, self.store.queues())
        pid = sole_printer(queue)
        if pid is None:
            raise QueueError(422, f"{queue.get('name') or 'Its queue'} prints on more than one printer, so the hub does "
                             f"not know which one to put {name} on yet.",
                             "It is sent when you press Print on a printer.")
        printer = next((p for p in await self.manager.printers() if p["id"] == pid), None)
        drv = self.manager.get_driver(pid)
        if printer is None or drv is None:
            raise QueueError(404, "No such printer.", "Pick one of your printers.")
        pname = printer.get("name") or pid
        if not compatible(entry, printer):
            raise QueueError(422, f"{name} was not prepared for {pname}.", "Prepare it again for this printer.")
        if fname.endswith(PROJECT_SUFFIXES) and str(printer.get("family") or "") != "bambu":
            raise QueueError(422, f"{name} is a Bambu Studio project, which only a Bambu printer can print.", "")
        can_up, can_list = getattr(drv, "can_upload", None), getattr(drv, "can_list_files", None)
        if not (callable(can_up) and can_up() and callable(can_list) and can_list()):
            raise QueueError(422, f"PrinterPilot cannot put files on {pname} yet.", "It is sent when you press Print.")
        return pid, printer, drv

    def request_preload(self, entry_id: str) -> bool:
        """Put this job's file on its printer in the background. Returns at once; False when one is already running."""
        if not self.preload_enabled:
            return False
        running = self._preloads.get(entry_id)
        if running is not None and not running.done():
            return False
        task = asyncio.create_task(self._preload(entry_id), name=f"queue-preload-{entry_id}")
        self._preloads[entry_id] = task
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        task.add_done_callback(lambda _t: self._preloads.pop(entry_id, None) if self._preloads.get(entry_id) is _t
                               else None)
        return True

    def retry_failed_preloads(self, entries: list[dict[str, Any]], now: float | None = None) -> int:
        """Send again every queued file whose last background send failed at least `PRELOAD_RETRY_S` ago. Called on a
        queue read, so it runs while someone is looking and costs nothing otherwise; `request_preload` refuses a second
        send of one job, and `_preload` adopts a copy that is already there rather than sending it twice. Returns how
        many were asked for."""
        now = time.time() if now is None else now
        asked = 0
        for e in entries:
            ld = e.get("loaded") or {}
            due = ld.get("retry_after")
            failed_due = ld.get("state") == "failed" and isinstance(due, (int, float)) and due <= now
            # A send the hub stopped in the middle of (a restart): nothing is sending it now, so it is due at once.
            orphaned = ld.get("state") == "sending" and e["id"] not in self._loading and not self._preload_running(e["id"])
            if not (failed_due or orphaned):
                continue
            if self.request_preload(e["id"]):
                asked += 1
        return asked

    def _preload_running(self, entry_id: str) -> bool:
        task = self._preloads.get(entry_id)
        return task is not None and not task.done()

    def cancel_preload(self, entry_id: str) -> None:
        task = self._preloads.pop(entry_id, None)
        if task is not None and not task.done():
            task.cancel()

    async def backfill_preloads(self) -> int:
        """At hub start: every queued single-printer G-code not yet on its printer, ONE AT A TIME. Returns how many were
        tried. Gentle by construction: each send finishes before the next is looked at."""
        if not self.preload_enabled:
            return 0
        try:
            entries = self.store.entries()
        except QueueError as e:
            log.error("could not read the queue to put its files on their printers: %s", e.reason)
            return 0
        tried = 0
        for e in entries:
            if (e.get("loaded") or {}).get("state") in ("on_printer", "missing") or kind_of(e) != KIND_FILE:
                continue                          # "missing": taken off the printer on purpose; sent again only when asked
            try:
                await self.preload_target(e)
            except QueueError:
                continue
            tried += 1
            log.info("putting queued %s on its printer (catching up after a restart)", e.get("file_name"))
            await self._preload(e["id"])
        return tried

    async def _preload(self, entry_id: str) -> None:
        entry = self.store.get(entry_id)
        if entry is None:
            return
        try:
            pid, printer, drv = await self.preload_target(entry)
        except QueueError:
            # No longer a job for one printer that can take files (moved queue, printer removed): a pending retry is
            # disarmed, so a queue read does not start a task that can only do this again.
            ld = entry.get("loaded") or {}
            if ld.get("retry_after") is not None:
                self._set_loaded(entry_id, {k: v for k, v in ld.items() if k != "retry_after"})
            return
        pname = printer.get("name") or pid

        def failed(why: str) -> None:
            why = why.strip().rstrip(".")
            # NEVER A DEAD END: on a printer PrinterPilot cannot start (the H3C without Developer Mode) there is no Print
            # to send it, so "it will be sent when you press Print" was false. Every failed send is tried again by itself
            # (`retry_failed_preloads`), and the sentence says which of the two will happen.
            then = ("It will be sent when you press Print, or tried again in a few minutes."
                    if "start" in (printer.get("capabilities") or []) else
                    "PrinterPilot tries again in a few minutes.")
            ld = self._loaded("failed", pid, pname, None, None, f"Could not put it on the {pname}: {why}. {then}")
            ld["retry_after"] = time.time() + PRELOAD_RETRY_S
            self._set_loaded(entry_id, ld)

        async with self._printer_lock(pid):
            entry = self.store.get(entry_id)
            if entry is None:
                return
            ld = entry.get("loaded") or {}
            if ld.get("state") == "on_printer" and ld.get("printer_id") == pid:
                return
            if self._kill():
                log.info("not putting %s on %s: the kill switch is on", entry.get("file_name"), pid)
                return
            if any(t.active and t.printer_id == pid for t in self.transfers.values()):
                return                                # a Start is sending to it; that send puts the file there itself
            path = self.store.file_path(entry)
            if not path.is_file():
                return
            if not printer.get("online"):
                failed(f"the {pname} is not connected")
                return
            # THE BED FLOOR FIRST (bed_floor.py). A file under 50 C never reaches a printer.
            cold = await asyncio.to_thread(cold_bed, path, entry["name"])
            if cold is not None:
                self._problem(entry_id, cold[0], cold[1])
                self._audit(pid, "preload_refused_bed_under_50c", file=entry["file_name"])
                return
            # THE PRE-FLIGHT CHECK, as before any upload. A stop holds the send; Print shows it.
            try:
                report = await preflight.run(path, drv, printer, filament=self.filament)
            except Exception:                         # noqa: BLE001 - a broken check never blocks, as at Start
                log.exception("pre-flight check failed before a background send")
                report = None
            if report is not None and report.blocked:
                failed(report.headline())
                self._audit(pid, "preload_refused_preflight", file=entry["file_name"],
                            checks=[f.check for f in report.stops])
                return
            size = path.stat().st_size
            try:
                listing = await drv.uploaded_files()
            except Exception as e:                    # noqa: BLE001 - said on the row; Print sends it as before
                failed(f"it would not list its files ({type(e).__name__})")
                self._audit(pid, "preload_failed", file=entry["file_name"], reason=f"listing: {type(e).__name__}")
                return
            same = _same_file(listing, entry["file_name"], size)
            if same is not None:
                stored = str(same.get("name"))
                await self._remember_on(drv, stored, path)
                self._set_loaded(entry_id, self._loaded("on_printer", pid, pname, str(same.get("path") or stored),
                                                        size, f"On the {pname}, ready to print."))
                self._audit(pid, "preload_adopted", file=stored, bytes=size)
                return
            live = self._loading[entry_id] = {"sent": 0, "total": size}

            def progress(sent: int, total: int) -> None:
                live["sent"], live["total"] = sent, total

            self._set_loaded(entry_id, self._loaded("sending", pid, pname, None, None, f"Sending to the {pname}…"))
            try:
                stored = await drv.upload_gcode(path, entry["file_name"], progress)
            except DriverError as e:                  # NoRoom included: its reason names the sizes
                failed(e.reason)
                self._audit(pid, "preload_failed", file=entry["file_name"], reason=e.reason)
                return
            except asyncio.CancelledError:
                failed("the hub stopped while sending it")
                raise
            except Exception as e:                    # noqa: BLE001 - never left "sending" for ever, never hidden
                log.exception("background send of a queued file failed")
                failed("the send did not finish")
                self._audit(pid, "preload_failed", file=entry["file_name"], reason=f"{type(e).__name__}: {e}")
                return
            finally:
                self._loading.pop(entry_id, None)
            wire = live["total"] or size
            await self._remember_on(drv, stored, path)
            if self.store.get(entry_id) is None:
                self._audit(pid, "preload_sent_entry_removed", file=stored, bytes=wire)
                return
            self._set_loaded(entry_id, self._loaded("on_printer", pid, pname, stored, wire,
                                                    f"On the {pname}, ready to print."))
            self._audit(pid, "preload_sent", file=stored, bytes=wire)

    # ---- PUT A FILE ON A PRINTER, AND STOP THERE (the chat uploads by itself) -------------------------
    async def put_on_printer(self, pid: str, path: Path, wait_s: float | None = None) -> dict[str, Any] | None:
        """Send ``path`` to ``pid``'s own storage and prove it arrived. NEVER starts it. -> {name, bytes, adopted}, or None
        when it is still going after ``wait_s``: the send carries on, and asking again about the same file waits for that
        same send (never a second copy). Raises QueueError in words. Same rules as a queued file's background send."""
        st = path.stat()
        key = (pid, str(path), st.st_size, st.st_mtime_ns)
        task = self._puts.get(key)
        if task is None or task.done():               # one that ended unasked is history: look at the printer again now
            task = asyncio.create_task(self._put_on_printer(pid, path, key), name=f"put-on-{pid}")
            self._puts[key] = task
            self._tasks.add(task)
            task.add_done_callback(self._put_ended)
        finished, _ = await asyncio.wait({task}, timeout=wait_s)
        if not finished:
            return None
        if self._puts.get(key) is task:
            del self._puts[key]
        return task.result()

    def _put_ended(self, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:       # nobody may ever ask again: it is still written down
            log.warning("a file asked for in chat was not put on the printer: %s", task.exception())

    async def _listed_after(self, drv: Any, pname: str, stored: str) -> list[dict[str, Any]]:
        """The printer's file list straight after a send. A Bambu can refuse a sign-in while it is still writing, and that
        says nothing about the file, so it is asked again before giving up. So is a list without the file in it: a folder
        the printer would not read comes back empty."""
        for left in range(LIST_TRIES - 1, -1, -1):
            try:
                listing = await drv.uploaded_files()
                if not left or any(str(r.get("name") or "") == stored for r in listing):
                    return listing
            except DriverError as e:
                if not left:
                    raise QueueError(502, f"{stored} was sent, but {pname} would not list its files afterwards, so I cannot "
                                          f"say it arrived: {e.reason}",
                                     "Ask again in a minute and I will check; it is not sent twice.") from e
            await asyncio.sleep(LIST_AGAIN_S)
        raise AssertionError("unreachable")

    async def _put_on_printer(self, pid: str, path: Path, key: tuple[str, str, int, int]) -> dict[str, Any]:
        """``_put_done[key]`` is what this same file became on the printer last time (a Bambu stores it under another name
        and size), so asking twice never leaves two copies there."""
        before = self._put_done.get(key)
        printer = next((p for p in await self.manager.printers() if p["id"] == pid), None)
        drv = self.manager.get_driver(pid)
        if printer is None or drv is None:
            raise QueueError(404, "No such printer.", "Pick one of your printers.")
        pname = printer.get("name") or pid
        if path.name.lower().endswith(PROJECT_SUFFIXES) and str(printer.get("family") or "") != "bambu":
            raise QueueError(422, f"{path.name} is a Bambu project, which {pname} cannot print.", "Nothing was sent.")
        if not (drv.can_upload() and drv.can_list_files()):
            raise QueueError(422, f"PrinterPilot cannot put files on {pname} yet.", "Nothing was sent.")
        async with self._printer_lock(pid):
            if self._kill():
                raise QueueError(409, "PrinterPilot's printer controls are switched off.", "Nothing was sent.")
            if not printer.get("online"):
                raise QueueError(502, f"{pname} is not connected.", "Nothing was sent.")
            cold = await asyncio.to_thread(cold_bed, path, path.name)            # the bed floor first; no way round it
            if cold is not None:
                self._audit(pid, "put_refused_bed_under_50c", file=path.name)
                raise QueueError(422, cold[0], f"{cold[1]} Nothing was sent.")
            try:
                report = await preflight.run(path, drv, printer, filament=self.filament)
            except Exception:                         # noqa: BLE001 - a broken check never blocks, as at Start
                log.exception("pre-flight check failed before putting a file on a printer")
                report = None
            if report is not None and report.blocked:
                self._audit(pid, "put_refused_preflight", file=path.name, checks=[f.check for f in report.stops])
                raise QueueError(412, report.headline(), f"{report.stops[0].fix} Nothing was sent.",
                                 preflight=report.to_dict())
            # Not a refusal, but said: a file made for ANOTHER printer is only a "look", and once stored it can be
            # started at the printer's own screen without PrinterPilot's start checks.
            worth_a_look = [f"{f.sentence} {f.fix}".strip() for f in report.looks] if report is not None else \
                ["The usual checks could not run on this file."]
            size = path.stat().st_size
            remote = safe_remote_name(path.name)
            wire = {"bytes": size}

            def progress(_sent: int, total: int) -> None:
                wire["bytes"] = total                 # a Bambu is sent the G-code wrapped as a project: another size

            try:
                listing = await drv.uploaded_files()
                if before is not None and any(r.get("name") == before["name"] and int(r.get("size") or -1) == before["bytes"]
                                              for r in listing):
                    return {**before, "adopted": True, "look": worth_a_look}
                same = _same_file(listing, remote, size)
                if same is not None:
                    await self._remember_on(drv, str(same["name"]), path)
                    return {"name": str(same["name"]), "bytes": size, "adopted": True, "look": worth_a_look}
                stored = await drv.upload_gcode(path, remote, progress)
            except DriverError as e:
                self._audit(pid, "put_failed", file=remote, reason=e.reason)
                raise QueueError(502, f"It could not be put on {pname}: {e.reason}", e.fix) from e
            self._put_done[key] = {"name": stored, "bytes": wire["bytes"]}       # before the proof: a retry checks this one
            listing = await self._listed_after(drv, pname, stored)
            row = next((r for r in listing if str(r.get("name") or "") == stored), None)
            if row is None or int(row.get("size") or -1) != wire["bytes"]:
                self._audit(pid, "put_not_confirmed", file=stored, bytes=wire["bytes"], found=(row or {}).get("size"))
                raise QueueError(502, f"{pname} does not list {stored} at its full size, so do not print it.",
                                 "Send it again.")
            self._audit(pid, "put_on_printer", file=stored, bytes=wire["bytes"])
            return {"name": stored, "bytes": wire["bytes"], "adopted": False, "look": worth_a_look}

    async def wait_idle(self) -> None:
        if self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    async def close(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*list(self._tasks), return_exceptions=True)


def health(store: QueueStore) -> dict[str, Any]:
    try:
        return {"ok": True, "entries": len(store.entries())}
    except QueueError as e:
        return {"ok": False, "entries": 0, "error": e.reason}
