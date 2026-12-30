"""The hub's OWN ETA history: one point per meaningful change in a printer's predicted finish.

Why a store of its own, not the Print Ledger. The ledger's `eta_predictions` rows carry only (at, predicted
finish, method) with no progress or elapsed time, are keyed to a ledger attempt (which exists only when the
recorder is running and the ledger is writable), and its tables are append-only with triggers that abort any
DELETE. This history MUST be pruned (see RETAIN_* below), and the chart needs progress and remaining time,
so it would have meant widening a spec'd, trigger-protected schema. A small separate file keeps the ledger's
"nothing is ever deleted behind your back" promise intact.

Threat model: this records what the hub itself observed so the app can draw the "ETA drift" chart. It stops
accidental loss and unbounded growth; it is not tamper-proof and it is not a source of truth for outcomes
(that is the ledger).

Sampling happens in `Manager.printer()`, i.e. each time the hub refreshes a printer's status, AFTER the
legacy daemon's overlay, so the point is the ETA the app was actually shown. It reads and writes only the
hub's own files: it sends nothing to any printer and does not depend on the kill switch.

A job is one run of one file on one printer. A new job starts when the file changes, when progress falls
more than JOB_RESTART_DROP_PCT below the last sample (a reprint), or when no tick has been seen for
JOB_GAP_S (the hub was down, or the printer was off, long enough that it is not the same run). Otherwise a
restart of the hub, or a brief "offline" blip mid-print, continues the same job.

A point is written only when it adds information: the first one for a job, then at most one per
MIN_INTERVAL_S, and only if progress moved by MIN_PROGRESS_STEP points or the predicted finish moved by
MIN_FINISH_SHIFT_S. A tick with no ETA (progress too low for a pace estimate, printer reports none) writes
nothing, because there is no prediction to plot.

A sample that cannot be written is NEVER dropped quietly: it is counted in `failed_writes`, kept in
`last_error`, logged, and shown by `health()` (GET /v1/health).

Retention: RETAIN_JOBS newest jobs per printer, and nothing from a job whose last sample is older than
RETAIN_DAYS. Pruned when a job opens and at most hourly. A job stops accepting points at MAX_POINTS_PER_JOB;
those refused are counted in `capped`.
"""
from __future__ import annotations

import logging
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from . import paths
from .models import ACTIVE_STATES, finish_words

log = logging.getLogger("printerpilot.eta_history")

MIN_INTERVAL_S = 60.0
MIN_PROGRESS_STEP = 1.0        # percentage points
MIN_FINISH_SHIFT_S = 300.0
JOB_GAP_S = 30 * 60.0
JOB_RESTART_DROP_PCT = 1.0
RETAIN_JOBS = 10
RETAIN_DAYS = 14
MAX_POINTS_PER_JOB = 2000
PRUNE_EVERY_S = 3600.0

SCHEMA = """
CREATE TABLE IF NOT EXISTS eta_samples (
  id INTEGER PRIMARY KEY AUTOINCREMENT, printer_id TEXT NOT NULL, job_key TEXT NOT NULL, file TEXT NOT NULL,
  at_ms INTEGER NOT NULL, progress_pct REAL NOT NULL, elapsed_s REAL, remaining_s REAL NOT NULL,
  finish_ts INTEGER NOT NULL, method TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS eta_samples_job ON eta_samples(printer_id, job_key, at_ms);
"""


def _finish_str(ts: float) -> str:
    """A predicted finish in words, as of this request; dated when that day has gone."""
    at = datetime.fromtimestamp(ts, timezone.utc)
    return finish_words(at) or at.astimezone().strftime("%a %d %b %H:%M")


def _parse_iso(text: Any) -> float | None:
    if not isinstance(text, str):
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _num(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


class EtaHistory:
    def __init__(self, db_path: Path | None = None, clock: Callable[[], float] = time.time):
        self.db_path = db_path or paths.eta_history_db_path()
        self._clock = clock
        self._lock = threading.RLock()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self.db_path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(SCHEMA)
        self._open: dict[str, dict[str, Any]] = {}     # printer id -> last written point (cache of the DB)
        self._last_prune = 0.0
        self._last_logged: str | None = None
        self.failed_writes = 0
        self.capped = 0
        self.last_error: str | None = None

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # ---- writing ----------------------------------------------------------------------------------
    def observe(self, p: dict[str, Any]) -> bool:
        """Offer one Printer dict. True if a point was written. Never raises: ANY failure while sampling (a
        bad disk, a malformed number) is counted and surfaced by `health()`, so a problem here cannot take
        down a status read. The warning is logged when the error text changes, not on every tick, so a dead
        disk is one line, not one per second per printer; `failed_writes` still counts every tick."""
        pid = p.get("id")
        job = p.get("job") or {}
        if not pid or p.get("state") not in ACTIVE_STATES or not p.get("online", True) or not job:
            return False
        point = self._point(job)
        if point is None:
            return False
        try:
            with self._lock:
                wrote = self._write(pid, str(job.get("file") or ""), point)
            self._last_logged = None            # healthy again: the next failure is news
            return wrote
        except Exception as e:   # deliberately broad: the contract above is "never takes down a status read"
            self.failed_writes += 1
            self.last_error = f"{pid}: {type(e).__name__}: {e}"
            if self.last_error != self._last_logged:
                self._last_logged = self.last_error
                log.warning("eta history sample failed for %s: %s: %s", pid, type(e).__name__, e)
            return False

    def _point(self, job: dict[str, Any]) -> dict[str, Any] | None:
        """(progress %, remaining, finish, method) from the job as the app was shown it, or None if the job
        carries no usable prediction. Never invents a number: a missing field means no point."""
        now = self._clock()
        prog = _num(job.get("progress"))
        if prog is None or not 0 <= prog <= 1:
            return None
        finish = _parse_iso(job.get("eta_at"))
        remaining = _num(job.get("remaining_s"))
        if finish is None and remaining is not None:
            finish = now + remaining
        if finish is None:
            return None
        if remaining is None:
            remaining = finish - now
        return {"at": now, "progress": prog * 100.0, "elapsed_s": _num(job.get("elapsed_s")),
                "remaining_s": max(0.0, remaining), "finish": finish,
                "method": str(job.get("eta_method") or "unknown")}

    def _write(self, pid: str, file: str, pt: dict[str, Any]) -> bool:
        last = self._open.get(pid) or self._latest(pid)
        job_key = None
        # The gap is measured from the last TICK we saw (`seen`), not the last point WRITTEN: a long pause with a
        # frozen ETA writes no points for hours yet is plainly the same job. After a restart only the last point
        # is known, so `seen` falls back to it, and a hub that was down for 30+ minutes starts a new job.
        if last and last["file"] == file and 0 <= pt["at"] - last.get("seen", last["at"]) < JOB_GAP_S \
                and pt["progress"] >= last["progress"] - JOB_RESTART_DROP_PCT:
            job_key = last["job_key"]
        if job_key is None:
            job_key = f"{pid}-{int(pt['at'])}"
            self._prune(pt["at"], force=True)
        elif (pt["at"] - last["at"] < MIN_INTERVAL_S or
              (abs(pt["progress"] - last["progress"]) < MIN_PROGRESS_STEP
               and abs(pt["finish"] - last["finish"]) < MIN_FINISH_SHIFT_S)):
            last["seen"] = pt["at"]
            self._open[pid] = last
            return False
        else:
            n = self._db.execute("SELECT COUNT(*) FROM eta_samples WHERE printer_id=? AND job_key=?",
                                 (pid, job_key)).fetchone()[0]
            if n >= MAX_POINTS_PER_JOB:
                self.capped += 1
                last["seen"] = pt["at"]
                self._open[pid] = last
                return False
            self._prune(pt["at"])
        self._db.execute(
            "INSERT INTO eta_samples(printer_id,job_key,file,at_ms,progress_pct,elapsed_s,remaining_s,finish_ts,method)"
            " VALUES(?,?,?,?,?,?,?,?,?)",
            (pid, job_key, file, int(pt["at"] * 1000), pt["progress"], pt["elapsed_s"], pt["remaining_s"],
             int(pt["finish"]), pt["method"]))
        self._db.commit()
        self._open[pid] = {"job_key": job_key, "file": file, "at": pt["at"], "progress": pt["progress"],
                           "finish": pt["finish"], "seen": pt["at"]}
        return True

    def _latest(self, pid: str) -> dict[str, Any] | None:
        r = self._db.execute("SELECT job_key,file,at_ms,progress_pct,finish_ts FROM eta_samples "
                             "WHERE printer_id=? ORDER BY id DESC LIMIT 1", (pid,)).fetchone()
        return None if r is None else {"job_key": r["job_key"], "file": r["file"], "at": r["at_ms"] / 1000,
                                       "progress": r["progress_pct"], "finish": float(r["finish_ts"])}

    def _prune(self, now: float, force: bool = False) -> None:
        if not force and now - self._last_prune < PRUNE_EVERY_S:
            return
        self._last_prune = now
        self._db.execute(
            "DELETE FROM eta_samples WHERE (printer_id, job_key) IN ("
            " SELECT printer_id, job_key FROM eta_samples GROUP BY printer_id, job_key HAVING MAX(at_ms) < ?)",
            (int((now - RETAIN_DAYS * 86400) * 1000),))
        self._db.execute(
            "DELETE FROM eta_samples WHERE id IN (SELECT id FROM ("
            " SELECT id, DENSE_RANK() OVER (PARTITION BY printer_id ORDER BY job_last DESC, job_key DESC) AS r FROM ("
            "  SELECT id, printer_id, job_key, MAX(at_ms) OVER (PARTITION BY printer_id, job_key) AS job_last"
            "  FROM eta_samples)) WHERE r > ?)", (RETAIN_JOBS,))
        self._db.commit()

    def delete_printer(self, pid: str) -> int:
        with self._lock:
            self._open.pop(pid, None)
            n = self._db.execute("DELETE FROM eta_samples WHERE printer_id=?", (pid,)).rowcount
            self._db.commit()
            return n

    # ---- reading ----------------------------------------------------------------------------------
    def series(self, pid: str) -> list[dict[str, Any]]:
        """The newest job's points, oldest first, in the analytics contract shape (docs/HUB-API-EXTENSIONS.md):
        elapsed_h / remaining_h in HOURS, progress in PERCENT (0-100, as the daemon sends it), finish_ts in
        unix seconds. Raises sqlite3.Error if the file cannot be read: the caller must not turn that into
        "no history"."""
        with self._lock:
            latest = self._latest(pid)
            if latest is None:
                return []
            rows = self._db.execute("SELECT * FROM eta_samples WHERE printer_id=? AND job_key=? ORDER BY at_ms, id",
                                    (pid, latest["job_key"])).fetchall()
        start_ms = rows[0]["at_ms"]
        out = []
        for r in rows:
            # Some printers report no elapsed time (Bambu): fall back to time since the hub first saw the job.
            elapsed_s = r["elapsed_s"] if r["elapsed_s"] is not None else (r["at_ms"] - start_ms) / 1000
            out.append({"elapsed_h": round(elapsed_s / 3600, 3),
                        "finish_str": _finish_str(r["finish_ts"]),
                        "finish_ts": r["finish_ts"], "progress": round(r["progress_pct"], 1),
                        "remaining_h": round(r["remaining_s"] / 3600, 3)})
        return out

    def health(self) -> dict[str, Any]:
        with self._lock:
            try:
                n = self._db.execute("SELECT COUNT(*) FROM eta_samples").fetchone()[0]
            except sqlite3.Error as e:
                return {"readable": False, "samples": None, "failed_writes": self.failed_writes,
                        "capped": self.capped, "last_error": self.last_error or f"{type(e).__name__}: {e}"}
        return {"readable": True, "samples": n, "failed_writes": self.failed_writes, "capped": self.capped,
                "last_error": self.last_error}
