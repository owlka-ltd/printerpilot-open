"""IS THE PART STILL ON THE PLATE? The hub's own bookkeeping, never a printer command.

WHY. The Bambu A1 finished 12 slippers at 10:10 and the app showed it as "Ready", and the queue was free to offer the next job
onto a plate that still held them. A printer says "complete" and, a moment later, nothing at all; whether somebody has taken the
part off is not something any printer reports. So the hub keeps the answer itself:

    state  "occupied"  a print ended (finished, cancelled or failed) and nobody has said the plate is clear
           "Clear" a print is running (it was started on a clear plate) or the user said so (`POST .../plate_cleared`) the hub has
           never seen this printer print and has no reason to think either way

THE RULES, each pinned by `tests/test_plate.py`:
  * a print that ENDS sets occupied, whatever it ended as, and it stays so across a hub restart (the file is on disk);
  * a print that STARTS sets clear: starting a print means the plate was cleared, whoever pressed Start;
  * `plate_cleared` sets clear and is remembered against that print, so a printer that goes on saying "complete" does not
    put the part back on the plate on the next read;
  * an idle printer that enters `error` (no print running, no job file) is NOT occupied: nothing was printed;
  * an idle printer with no record is "unknown", never "occupied": a printer that has sat empty for a month is not "done".

HUB-ONLY. This sends nothing to any printer. The record is a small JSON file in the hub's data directory.
THREAT MODEL: accidents (a forgotten part), not a person lying to the hub about their own plate.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable

from . import hostos, paths
from .models import iso

log = logging.getLogger("printerpilot.plate")

ACTIVE = ("printing", "paused", "preparing", "busy")
ENDED = ("complete", "cancelled", "error")


def _key(p: dict[str, Any]) -> str:
    """Which print is this? Its file. A start time is NOT part of it: a Moonraker print's `started_at` is worked out from the
    clock on every read and moves by seconds (and across a minute boundary), which made a print declared clear read "occupied"
    again on the next read (seen in the made-up workshop). The same file printed twice is still two prints, because a start
    clears `cleared_key` (see `_observe`)."""
    job = p.get("job") if isinstance(p.get("job"), dict) else {}
    last = p.get("last_print") if isinstance(p.get("last_print"), dict) else {}
    return str(job.get("file") or last.get("file") or "")


class PlateTracker:
    """One record per printer: `{state, since, file, key, active, cleared_key}`. Thread-safe; written on every change only."""

    def __init__(self, path: Path | None = None, clock: Callable[[], float] | None = None) -> None:
        self._path = path
        self._clock = clock or time.time
        self._lock = threading.Lock()
        self._rec: dict[str, dict[str, Any]] | None = None

    @property
    def path(self) -> Path:
        return self._path or (paths.data_dir() / "plates.json")

    # ---- the file ----------------------------------------------------------------------------------------------
    def _load(self) -> dict[str, dict[str, Any]]:
        if self._rec is None:
            try:
                doc = json.loads(self.path.read_text(encoding="utf-8"))
                self._rec = {k: v for k, v in doc.items() if isinstance(v, dict)} if isinstance(doc, dict) else {}
            except (OSError, ValueError):
                self._rec = {}
        return self._rec

    def _save(self) -> None:
        # MEMORY DECIDES, DISK REMEMBERS: a full disk must not make the plate forget what it was told this minute.
        try:
            p = self.path
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(self._rec, fh, indent=1)
            hostos.make_private(tmp, created_private=True)   # user-only on Windows too, before it is moved into place
            os.replace(tmp, p)
        except OSError:
            log.warning("could not write the plate record", exc_info=True)

    # ---- the answer --------------------------------------------------------------------------------------------
    def observe(self, pid: str, p: dict[str, Any]) -> dict[str, Any]:
        """Update from this reading and return the `plate` object for the printer. Never raises (a nicety must not hide a printer)."""
        try:
            return self._observe(pid, p)
        except Exception:      # noqa: BLE001
            log.exception("could not work out the plate state of %s", pid)
            return {"state": "unknown", "since": None, "file": None}

    def _observe(self, pid: str, p: dict[str, Any]) -> dict[str, Any]:
        state = str(p.get("state") or "")
        with self._lock:
            recs = self._load()
            rec = recs.get(pid)
            now = self._clock()
            changed = False
            if not p.get("online") and state not in ACTIVE + ENDED:
                pass                      # a printer that is off says nothing new about its plate
            elif state in ACTIVE:
                key = _key(p)
                if rec is None or rec.get("state") != "clear" or not rec.get("active") or rec.get("key") != key:
                    since = rec["since"] if rec and rec.get("state") == "clear" and rec.get("since") else iso_t(now)
                    # A START forgets any earlier "cleared": the same file printed again is a new print on a plate that is
                    # clear only because this print was started on it.
                    rec = {"state": "clear", "since": since, "file": (p.get("job") or {}).get("file"), "key": key,
                           "active": True, "cleared_key": None}
                    changed = True
            elif state == "error" and not (rec is not None and rec.get("active")) and not _job_file(p):
                pass                      # an IDLE printer that fell into `error` had no print to leave a part behind
            elif state in ENDED or (rec is not None and rec.get("active")):
                # The print is over. Occupied unless this very print was already declared clear by hand.
                key = _key(p) or (rec or {}).get("key", "")
                if rec is not None and rec.get("cleared_key") and rec.get("cleared_key") == key:
                    if rec.get("active") or rec.get("state") != "clear":
                        rec = {**rec, "state": "clear", "active": False, "key": key}
                        changed = True
                elif rec is None or rec.get("state") != "occupied" or rec.get("key") != key:
                    ended = _ended_at(p) or iso_t(now)
                    rec = {"state": "occupied", "since": ended, "file": _file_of(p) or (rec or {}).get("file"),
                           "key": key, "active": False, "cleared_key": (rec or {}).get("cleared_key")}
                    changed = True
            if changed and rec is not None:
                recs[pid] = rec
                self._save()
            rec = recs.get(pid)
        if rec is None:
            return {"state": "unknown", "since": None, "file": None}
        return {"state": rec.get("state") or "unknown", "since": rec.get("since"), "file": rec.get("file")}

    def cleared(self, pid: str, p: dict[str, Any] | None = None) -> dict[str, Any]:
        """HUB BOOKKEEPING ONLY. Remembered against the print that just ended, so a printer that keeps saying "complete" does not
        put the part back."""
        with self._lock:
            recs = self._load()
            rec = recs.get(pid) or {}
            key = rec.get("key") or (_key(p) if p else "")
            recs[pid] = {"state": "clear", "since": iso_t(self._clock()), "file": rec.get("file"), "key": key,
                         "active": False, "cleared_key": key}
            self._save()
            r = recs[pid]
        return {"state": "clear", "since": r["since"], "file": r.get("file")}

    def state_of(self, pid: str) -> str:
        with self._lock:
            return (self._load().get(pid) or {}).get("state") or "unknown"


def iso_t(t: float) -> str:
    from datetime import datetime, timezone
    return iso(datetime.fromtimestamp(t, timezone.utc))


def _ended_at(p: dict[str, Any]) -> str | None:
    job = p.get("job") if isinstance(p.get("job"), dict) else {}
    last = p.get("last_print") if isinstance(p.get("last_print"), dict) else {}
    return job.get("ended_at") or last.get("ended_at") or None


def _job_file(p: dict[str, Any]) -> str | None:
    job = p.get("job") if isinstance(p.get("job"), dict) else {}
    return job.get("file") or None


def _file_of(p: dict[str, Any]) -> str | None:
    job = p.get("job") if isinstance(p.get("job"), dict) else {}
    last = p.get("last_print") if isinstance(p.get("last_print"), dict) else {}
    return job.get("file") or last.get("file") or None
