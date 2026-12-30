"""Crash, hang and abnormal-exit reports from the phone, stored on the customer's own Mac.

He had two crashes that day and nobody could name a cause for either. That is what this closes: the reports arrive here
and can be read without the customer doing anything.

NO THIRD-PARTY CRASH SERVICE, AND THAT IS A PRODUCT DECISION RATHER THAN A PREFERENCE. The app sends its
diagnostics to THIS hub, on the customer's own machine. Sentry, Crashlytics, Bugsnag and friends would each
mean a dependency tree inside the iPhone binary (`docs/POLICY-LICENCES.md`: the iPhone app has zero
third-party code and staying there costs us nothing) and a privacy disclosure that contradicts the shape of
the whole product, which is that the customer's Mac is the backend. The phone side uses MetricKit, which is
part of iOS.

IDEMPOTENT BY PRIMARY KEY, BECAUSE THE PHONE RETRIES. `id` is a content hash the phone computes over the
redacted report. A delivery whose 2xx response was lost gets retried, hits `INSERT OR IGNORE`, and the second
attempt is a no-op that still answers 2xx -- so the phone can clear it. Without that, "never lose a report"
and "never store it twice" would be in conflict, and the phone would hold a delivered report for ever.

A DUPLICATE IS A SUCCESS, NOT A CONFLICT. `store` returns whether the row was new; the route answers 200
either way. Answering 409 would make the phone retry for ever a report this hub already has, which is the
never-lost rule failing closed into an infinite loop.

WHAT IS NOT HERE: anything the phone stripped. `MXCrashDiagnosticObjectiveCExceptionReason.arguments` carries
the values substituted into an exception message, and Apple's own header only promises that it "may have some
pieces redacted" -- "may" and "some" are not a guarantee, so the phone drops that field and the composed
message with it before anything is sent. This module stores what arrives and adds nothing; the redaction is
the phone's job because that is the only place it can be done before the data moves.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
from pathlib import Path
from typing import Any

from . import paths
from .models import now_iso

log = logging.getLogger("printerpilot.crashes")

# The kinds of report the phone can send. MetricKit's diagnostic payload carries the first five; `exit_counts`
# is the one thing that is NOT a diagnostic -- watchdog terminations and out-of-memory kills exist only as
# counters on MXAppExitMetric, with no call stack, so they arrive as their own kind rather than being dressed
# up as a crash with an empty stack.
KINDS = ("crash", "hang", "launch_hang", "cpu_exception", "disk_write_exception", "exit_counts", "ignored_tap")

# A report bigger than this is refused. aiohttp's own default request cap is 1 MiB and would refuse it first
# with an empty reason; this limit is deliberately below that so the refusal comes from here and says why.
# The phone truncates call stacks well under it (`CrashReport.maxStackBytes`), so in normal use it is never
# reached and a report that does reach it is a bug on one side or the other.
MAX_BODY_BYTES = 512 * 1024

# How many reports to keep. Generous: MetricKit hands over at most a day's diagnostics at a time, so a phone
# in trouble produces a handful a day, not thousands. Oldest are dropped past this so a pathological loop
# cannot fill a customer's disk.
MAX_ROWS = 2000

MAX_SUMMARY = 500

# `seq` is the arrival order and `id` is the identity, and they are SEPARATE on purpose.
#
# Keying the table on `id` alone left eviction and the list order to `received_at`, whose resolution is one
# second -- so two reports delivered in the same tick tied, and the tiebreak fell to `id`, which is a content
# hash, i.e. effectively random. "Which report is oldest" was then decided by a hash. `seq` is the true
# arrival order, and because `INSERT OR IGNORE` does not touch an existing row, a RETRIED report keeps its
# original place in it and cannot jump the eviction queue.
SCHEMA = """
CREATE TABLE IF NOT EXISTS crashes (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  id TEXT NOT NULL UNIQUE,
  received_at TEXT NOT NULL,
  occurred_at TEXT,
  kind TEXT NOT NULL,
  app_version TEXT,
  build TEXT,
  os_version TEXT,
  device TEXT,
  summary TEXT,
  body TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS crashes_build ON crashes(build);
"""


class CrashError(Exception):
    """The report could not be accepted. Carries a reason the route turns into a 422."""


def _text(value: Any, limit: int = 200) -> str | None:
    if not isinstance(value, str):
        return None
    v = value.strip()
    return v[:limit] if v else None


def summarise(report: dict[str, Any]) -> str:
    """One readable line for the list view, so "which build, what kind, what killed it" needs no second call.

    Built here rather than trusted from the phone: the list is the thing that gets read first and it must say
    the same thing about every report, including one sent by an older build of the app.
    """
    kind = report.get("kind")
    bits: list[str] = []
    if kind == "crash":
        reason = _text(report.get("termination_reason"))
        exc = report.get("exception_type")
        sig = report.get("signal")
        name = _text(report.get("exception_name"))
        if name:
            bits.append(name)
        if reason:
            bits.append(reason)
        if not bits and isinstance(sig, int):
            bits.append(f"signal {sig}")
        if not bits and isinstance(exc, int):
            bits.append(f"mach exception {exc}")
        if report.get("virtual_memory_region_info"):
            bits.append("bad memory access")
    elif kind == "hang":
        ms = report.get("hang_duration_ms")
        bits.append(f"main thread blocked for {round(ms / 1000, 1)}s" if isinstance(ms, (int, float))
                    else "main thread blocked")
    elif kind == "launch_hang":
        ms = report.get("launch_duration_ms")
        bits.append(f"launch took {round(ms / 1000, 1)}s" if isinstance(ms, (int, float)) else "slow launch")
    elif kind == "exit_counts":
        counts = report.get("exit_counts")
        if isinstance(counts, dict):
            named = {"watchdog": "watchdog timeout", "memory_resource_limit": "out of memory",
                     "bad_access": "bad memory access", "illegal_instruction": "illegal instruction",
                     "memory_pressure": "memory pressure", "cpu_resource_limit": "CPU limit",
                     "abnormal": "abnormal exit"}
            for key, label in named.items():
                n = counts.get(key)
                if isinstance(n, int) and n > 0:
                    bits.append(f"{label} x{n}")
        # The OS's own memory figures for the same day (MiB). `suspended` is what iOS weighs when it picks a
        # background app to end, so it is the one that explains a run of `memory pressure` exits.
        for key, label in (("peak_memory_mb", "peak"), ("suspended_memory_mb", "suspended")):
            mb = report.get(key)
            if isinstance(mb, (int, float)) and not isinstance(mb, bool) and mb > 0:
                bits.append(f"{label} {round(mb)} MB")
    elif kind == "cpu_exception":
        bits.append("used too much CPU in the background")
    elif kind == "disk_write_exception":
        bits.append("wrote too much to disk")
    elif kind == "ignored_tap":
        # Not MetricKit: the app's own record of a close button tapped again with its screen still open (camera X). The steps are
        # in `breadcrumbs` in the body.
        control = _text(report.get("ignored_control"), 60) or "a button"
        ms = report.get("ignored_for_ms")
        bits.append(f"{control} ignored for {round(ms / 1000, 1)}s" if isinstance(ms, (int, float)) and not isinstance(ms, bool)
                    else f"{control} ignored")
    head = ", ".join(bits) if bits else str(kind or "report")
    build = _text(report.get("build"), 40)
    return (f"{head} (build {build})" if build else head)[:MAX_SUMMARY]


def validate(report: Any) -> dict[str, Any]:
    """The report as it will be stored, or `CrashError`.

    Deliberately permissive about everything except the three things the store cannot work without -- an id to
    be idempotent on, a known kind, and a size. A report that arrives with a field we do not recognise is kept
    whole in `body`: a future build of the app that sends more must not have the extra thrown away by a hub
    that has not been updated, because the hub is the customer's and updates on their schedule.
    """
    if not isinstance(report, dict):
        raise CrashError("A crash report must be a JSON object.")
    rid = _text(report.get("id"), 128)
    if not rid:
        raise CrashError("A crash report needs an `id` (the phone's content hash of the report).")
    kind = _text(report.get("kind"), 40)
    if kind not in KINDS:
        raise CrashError("`kind` must be one of: " + ", ".join(KINDS) + ".")
    body = json.dumps(report, separators=(",", ":"), sort_keys=True, default=str)
    if len(body.encode()) > MAX_BODY_BYTES:
        raise CrashError(f"That report is larger than the {MAX_BODY_BYTES // 1024} KB limit.")
    return {"id": rid, "kind": kind, "occurred_at": _text(report.get("occurred_at"), 40),
            "app_version": _text(report.get("app_version"), 40), "build": _text(report.get("build"), 40),
            "os_version": _text(report.get("os_version"), 40), "device": _text(report.get("device"), 60),
            "summary": summarise(report), "body": body}


class CrashStore:
    """Thread-safe store of crash reports. Same shape as `AskStore`: one lazily-opened connection, one lock."""

    def __init__(self, db_path: Path | None = None, max_rows: int = MAX_ROWS):
        self._path = db_path or paths.crashes_db_path()
        self._lock = threading.Lock()
        self._db: sqlite3.Connection | None = None
        self._max_rows = max_rows
        self.failed_writes = 0

    def _conn(self) -> sqlite3.Connection:
        if self._db is None:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            db = sqlite3.connect(self._path, check_same_thread=False)
            db.row_factory = sqlite3.Row
            db.executescript(SCHEMA)
            db.commit()
            self._db = db
        return self._db

    def close(self) -> None:
        with self._lock:
            if self._db is not None:
                self._db.close()
                self._db = None

    def store(self, report: Any) -> tuple[str, bool]:
        """`(id, is_new)`. Raises `CrashError` for a report this hub will never accept.

        `is_new` is False for a report already held, which is a SUCCESS: see the module docstring.

        WHAT PROTECTS THE OTHER ROWS FROM A RETRY IS `OR IGNORE`, NOT the `is_new` guard below. An earlier
        version of this said the opposite, and a test asserting it could not be made to fail -- because
        eviction deletes only rows PAST `max_rows`, so running it on a duplicate (when the count is already at
        or below the cap) deletes nothing whatever. Gating it on `is_new` saves a pointless DELETE on every
        retry and nothing more. The real hazard was `OR REPLACE`, which would refresh `received_at` and let a
        retried OLD report pose as the newest, evicting a genuinely newer one -- see
        `test_a_retried_report_does_not_jump_the_eviction_queue`.
        """
        row = validate(report)
        db = self._conn()
        with self._lock:
            cur = db.execute(
                "INSERT OR IGNORE INTO crashes (id, received_at, occurred_at, kind, app_version, build,"
                " os_version, device, summary, body) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (row["id"], now_iso(), row["occurred_at"], row["kind"], row["app_version"], row["build"],
                 row["os_version"], row["device"], row["summary"], row["body"]))
            is_new = cur.rowcount > 0
            # Only on a real insert: a retry cannot push the count past the cap, so there would be nothing
            # to delete. See the docstring -- this is a saved DELETE, not a guarantee.
            if is_new and self._max_rows > 0:
                db.execute(
                    "DELETE FROM crashes WHERE seq IN (SELECT seq FROM crashes ORDER BY seq DESC"
                    " LIMIT -1 OFFSET ?)", (self._max_rows,))
            db.commit()
        return row["id"], is_new

    def recent(self, limit: int = 50, kind: str | None = None) -> list[dict[str, Any]]:
        """Newest first, WITHOUT the body: the list is for scanning, `get` is for reading one."""
        limit = max(1, min(int(limit), 500))
        db = self._conn()
        sql = ("SELECT id, received_at, occurred_at, kind, app_version, build, os_version, device, summary"
               " FROM crashes")
        args: tuple[Any, ...] = ()
        if kind:
            sql += " WHERE kind=?"
            args = (kind,)
        sql += " ORDER BY seq DESC LIMIT ?"
        with self._lock:
            return [dict(r) for r in db.execute(sql, (*args, limit)).fetchall()]

    def get(self, crash_id: str) -> dict[str, Any] | None:
        """One report in full. The stored `body` is returned parsed, so the reader sees what the phone sent."""
        db = self._conn()
        with self._lock:
            r = db.execute("SELECT * FROM crashes WHERE id=?", (crash_id,)).fetchone()
        if r is None:
            return None
        # `seq` is an internal arrival counter, not part of the wire format: the app and the contract key on
        # `id`, and handing out a row number invites something to start relying on it.
        out = {k: r[k] for k in r.keys() if k not in ("body", "seq")}
        try:
            out["report"] = json.loads(r["body"])
        except ValueError:
            # Stored text that will not parse is still the only copy of that report, so it is handed back as
            # text rather than being hidden behind an error.
            out["report_text"] = r["body"]
        return out

    def health(self) -> dict[str, Any]:
        db = self._conn()
        with self._lock:
            total = db.execute("SELECT COUNT(*) FROM crashes").fetchone()[0]
            crashes = db.execute("SELECT COUNT(*) FROM crashes WHERE kind='crash'").fetchone()[0]
            last = db.execute("SELECT received_at FROM crashes ORDER BY seq DESC LIMIT 1").fetchone()
        return {"total": total, "crashes": crashes, "last_received": last[0] if last else None,
                "failed_writes": self.failed_writes}
