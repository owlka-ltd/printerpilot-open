"""The time series the tuning advisor reasons over: layer, progress, speed factor and nozzle temperature.

WHY A SEPARATE STORE FROM `eta_history`. That one records the PREDICTION the app was shown -- progress,
remaining, finish, method -- which is the right record for "how did the estimate move". The advisor needs the
INPUTS instead: which layer, at what speed factor, with the nozzle how far below its target. None of those is
in `eta_samples` and adding them would change the meaning of a table whose rows are predictions.

WHY IT COSTS THE PRINTER NOTHING. It is written from the status the hub ALREADY has. `Recorder.run()` ticks
once a second and `MoonrakerDriver.status()` serves a cached snapshot, refreshing from the printer at most every
10 seconds; this store is offered that same dict and writes a row. It never polls, never holds a driver and
never opens a socket. That matters more than it sounds: Moonraker is a single-threaded Python service running on
the printer's own board, and a module that built its own series by polling would starve the printer's web UI --
and the hub's own ETA sampling -- of the status they depend on.

WHY IT KEEPS SO LITTLE. One row per `MIN_GAP_S`, and only while a print is active. The advisor's windows are
minutes long and its thresholds are in layers, so a denser series buys nothing and a 1 Hz series would be
86,400 rows per printer per day.

NEVER RAISES, for the same reason `eta_history.observe` never raises: this is called from the status path, and
a tuning nicety must not be able to take down a customer's printer list.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Callable

from . import paths

log = logging.getLogger(__name__)

ACTIVE_STATES = ("printing", "paused")
# One row per this many seconds per printer. 30 s gives 20 points in the 10-minute window the advisor needs
# before it will quote a finish time, which is plenty to see a settings change land.
MIN_GAP_S = 30.0
# Rows older than this are dropped. A tuning answer is about the print running now; the next one re-measures.
KEEP_S = 7 * 24 * 3600.0

SCHEMA = """
CREATE TABLE IF NOT EXISTS tune_samples (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  printer_id TEXT NOT NULL,
  job_key TEXT NOT NULL,
  at_ms INTEGER NOT NULL,
  layer INTEGER, total_layers INTEGER,
  progress REAL,                -- virtual_sdcard.progress: a BYTE fraction, not a time fraction
  print_duration_s REAL,        -- excludes paused time, which is why it and not total_duration
  speed_factor REAL,            -- 1.0 == 100%. A change here VOIDS any rate window that spans it.
  nozzle_c REAL, nozzle_target_c REAL,
  live_velocity REAL);
CREATE INDEX IF NOT EXISTS tune_samples_job ON tune_samples(printer_id, job_key, at_ms);
"""


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    f = float(v)
    return f if f == f and abs(f) != float("inf") else None


def job_key_for(job: dict[str, Any]) -> str:
    """Which print a row belongs to. The file name plus the start time, so re-printing the same file is a
    different series -- otherwise last night's rate at 300% would be compared against tonight's at 400% and
    reported as a speed-factor measurement, which it is not."""
    return f"{job.get('file') or ''}@{job.get('started_at') or ''}"


class TuneHistory:
    def __init__(self, db_path: Path | None = None, clock: Callable[[], float] = time.time):
        self.db_path = db_path or paths.tune_history_db_path()
        self._clock = clock
        self._lock = threading.RLock()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self.db_path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(SCHEMA)
        self.failed_writes = 0
        self.last_error: str | None = None
        self._last_logged: str | None = None

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # ---- writing -------------------------------------------------------------------------------
    def observe(self, p: dict[str, Any]) -> bool:
        """Offer one Printer dict from the status path. True if a row was written.

        Never raises: any failure is counted and surfaced by `health()` rather than propagated, because the
        caller is the printer-list read and a tuning sample is not worth an error page. The log line is emitted
        only when the error text CHANGES, so a full disk is one line and not one per printer per second."""
        pid = p.get("id")
        job = p.get("job") or {}
        if not pid or p.get("state") not in ACTIVE_STATES or not p.get("online", True) or not job:
            return False
        try:
            with self._lock:
                return self._write(str(pid), job, p)
        except Exception as e:   # deliberately broad; see the docstring
            self.failed_writes += 1
            self.last_error = f"{pid}: {type(e).__name__}: {e}"
            if self.last_error != self._last_logged:
                self._last_logged = self.last_error
                log.warning("tune history sample failed for %s: %s: %s", pid, type(e).__name__, e)
            return False

    def _write(self, pid: str, job: dict[str, Any], p: dict[str, Any]) -> bool:
        now = self._clock()
        key = job_key_for(job)
        row = self._db.execute("SELECT at_ms FROM tune_samples WHERE printer_id=? AND job_key=? "
                               "ORDER BY at_ms DESC LIMIT 1", (pid, key)).fetchone()
        nozzles = (p.get("temps") or {}).get("nozzles") or []
        nozzle = next((n for n in nozzles if n.get("active")), nozzles[0] if nozzles else {})
        speed = _num(p.get("speed_factor"))
        if row is not None and (now * 1000 - row["at_ms"]) < MIN_GAP_S * 1000:
            # Too soon -- EXCEPT when the speed factor has just changed. That sample is the boundary between
            # two rate windows and dropping it would merge them, which is exactly the averaging-across-a-
            # settings-change that gives a wrong finish time.
            prev = self._db.execute("SELECT speed_factor FROM tune_samples WHERE printer_id=? AND job_key=? "
                                    "ORDER BY at_ms DESC LIMIT 1", (pid, key)).fetchone()
            prev_speed = None if prev is None else _num(prev["speed_factor"])
            if speed is None or prev_speed is None or abs(speed - prev_speed) < 1e-6:
                return False
        self._db.execute(
            "INSERT INTO tune_samples (printer_id, job_key, at_ms, layer, total_layers, progress, "
            "print_duration_s, speed_factor, nozzle_c, nozzle_target_c, live_velocity) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (pid, key, int(now * 1000), job.get("layer"), job.get("total_layers"),
             _num(job.get("progress")), _num(job.get("print_duration_s")), speed,
             _num(nozzle.get("current")), _num(nozzle.get("target")), _num(p.get("live_velocity"))))
        self._db.execute("DELETE FROM tune_samples WHERE at_ms < ?", (int((now - KEEP_S) * 1000),))
        self._db.commit()
        self._last_logged = None        # healthy again: the next failure is news worth a log line
        return True

    # ---- reading -------------------------------------------------------------------------------
    def samples(self, printer_id: str, job_key: str) -> list[dict[str, Any]]:
        """Every row for one print, oldest first. Returns [] rather than raising on a read failure, and the
        advisor then reports every step that needed a series as UNKNOWN -- which is the honest outcome, not a
        reason to invent one."""
        try:
            with self._lock:
                rows = self._db.execute(
                    "SELECT at_ms, layer, total_layers, progress, print_duration_s, speed_factor, "
                    "nozzle_c, nozzle_target_c, live_velocity FROM tune_samples "
                    "WHERE printer_id=? AND job_key=? ORDER BY at_ms", (printer_id, job_key)).fetchall()
        except sqlite3.Error as e:
            self.last_error = f"read {printer_id}: {type(e).__name__}: {e}"
            return []
        return [dict(r) for r in rows]

    def health(self) -> dict[str, Any]:
        try:
            with self._lock:
                n = self._db.execute("SELECT COUNT(*) FROM tune_samples").fetchone()[0]
        except sqlite3.Error as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}
        return {"ok": self.failed_writes == 0, "samples": n, "failed_writes": self.failed_writes,
                "last_error": self.last_error}
