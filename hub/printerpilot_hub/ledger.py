"""The Print Ledger (docs/SPEC-PRINT-LEDGER.md sections 1-4): an append-only record of every print attempt.

Threat model: this stops ACCIDENTAL edits and deletes (a future code path, a bad migration). It is not
tamper-proof: anyone with the file can open it with sqlite3 and change anything.

Append-only is enforced in two layers. The module's API never issues UPDATE or DELETE on a ledger table
(except `delete_attempt` / `delete_all`, the customer's own deletion). And SQLite triggers abort any UPDATE,
and any DELETE outside a deletion call, so a later code path that forgets the rule fails loudly.

Because nothing may be updated, "what happened" facts (outcome, usable objects, ...) are separate insert-only
rows in `attempt_facts`, one per (attempt, field). Setting a field that already has a value is a CORRECTION,
and a correction is a new attempt row that `supersedes` the old one. The old row stays exactly as it was.

`null` means "not known", never zero: a field never written reads back as None.

A failed write never raises into the print path (spec 3.3): hub-internal writers return None / False and
the failure is counted and shown by `health()`.

Bed mesh per print. The mesh Klipper held WHEN A PRINT STARTED is stored with that print, so a history entry
can show what the bed looked like for it. It is captured at START (by the recorder, at the same transition
that opens the attempt) because that is the only moment the answer is certain: the live mesh can be re-probed
or swapped mid-print or the next day, and reading it at the end or on a later poll would attribute a mesh to a
print it did not belong to. It is content-addressed (`bed_mesh_blobs`, same pattern as `settings_blobs`)
because a mesh is a few hundred floats that changes only on a re-probe, so ten prints between probes share
one stored copy. The attempt row carries `bed_mesh_sha256` plus `bed_mesh_status`, and a read yields one of
FIVE states, never an empty grid:
  captured      the mesh was recorded (`bed_mesh_sha256` set)
  unsupported   the printer cannot say (no probe, or never ran a mesh): "not measured", NOT "flat"
  unreachable   the printer could not be reached at start: "could not ask"
  failed        the read broke some other way
  not_recorded  the attempt predates this feature (status NULL): no claim either way
Capture is best-effort history; it never stops or delays a print.

What `captured` claims, exactly: the mesh in place when the hub first saw this print, NOT necessarily at
print start. A print already running when the hub starts reads `not_recorded` (the persisted attempt is
found, so no capture happens), but if the hub opens a NEW attempt mid-print, the mesh is read at that
later moment.

One print is ONE record, however many times the hub restarts. A Snapmaker U1 printed one 6.47 h file and the ledger held it as 4.68
h + 1.78 h, the second marked `success`: the hub restarted mid-print and opened a fresh attempt. The identity that survives a
restart is the PRINTER's own (`print_identity.py`), so two mutable side tables hang off the append-only `attempts` rows and leave
them exactly as they were written:
  attempt_print  what the printer said this print is (`printer_job_id`), the file, whether the hub watched it
                 BEGIN (`observed_from`: start / mid_print / not_recorded), how it ended, and when it was last seen.
  attempt_events what HAPPENED inside the print: `hub_restart` (the hub was away from A to B; the print is not
                 split by it; only ever written when an earlier piece was opened by a PREVIOUS run of the hub),
                 `record_split` (the hub was running throughout but ended a piece and opened the next), and `pause` (paused at A, resumed at B, layer, and the printer's own measure of it).
  attempt_time   the printer's own `print_duration` / `total_duration`, last seen: printing time and wall clock.
  attempt_folds  "fragment F is an earlier piece of attempt S". A fragment is hidden from `attempts()`; S reads
                 back with the earliest piece's start, and the commands / ETAs / interventions of every piece
                 counted once. Deleting a fold row gives the fragment back: nothing is rewritten.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import paths
from .models import now_iso
from .print_identity import (PRINT_GAP_S, REPORTED_ENDS, SAME_TICK_S, START_SEEN_S, START_SKEW_S,
                             fallback_continues)

log = logging.getLogger("printerpilot.ledger")

OUTCOMES = ("success", "partial", "failed", "cancelled_by_user", "cancelled_by_printer", "unknown")
# WHERE "HOW IT ENDED" CAME FROM, and why this is not the same question as `outcome`.
#
# `outcome` of "unknown" was ONE word for three different facts, and 139 of the user's 182 prints carried it, so
# "unknown" was the answer for the large majority of his history and could not be read as anything at all:
#   printer        the printer itself reported the end (`end_state` is its own word). The record is complete.
#   not_observed   the hub was NOT WATCHING when this print ended -- it lost sight of the printer, or it was
#                  restarted. NOBODY ever said how it went. This is "I do not know", and it is emphatically
#                  not "it failed": the print was very probably still running at the moment we stopped looking.
#   reconciled     we did not see it end, and we asked the printer afterwards and it told us. `end_state` is
#                  the printer's own verdict, learned late. The append-only `outcome` fact still reads
#                  "unknown" -- that is the honest record of what the HUB knew at the time -- and this says
#                  the truth was recovered since.
# It lives on `attempt_print` (a mutable side table) and not in `attempt_facts`, because an `attempt_facts`
# row may never be rewritten: a verdict that arrives after the fact has nowhere to go in an append-only table.
OUTCOME_SOURCES = ("printer", "not_observed", "reconciled")
FAILURE_CLASSES = ("adhesion", "spaghetti", "layer_shift", "clog", "runout", "warp", "support_failure",
                   "collision", "power", "user_error", "other")
SOURCES = ("project", "imported_gcode", "printer_sdcard")   # or "reprint:<attempt_id>"
BLESSED_KEYS = ("orca_version", "profiles_version", "schema_version", "intent_map_version")
# How much of an attempt's ETA history a read carries (`Ledger._assemble`).
ETA_MODES = ("all", "ends", "none")

# Columns of `attempts`, written once at start. attempt_id / supersedes are managed by the module.
IDENTITY_FIELDS = ("started_at", "project_revision", "source", "model_ref", "gcode_sha256", "settings_sha256",
                   *BLESSED_KEYS, "cad_engine", "printer_id", "family", "brand", "model", "variant",
                   "firmware_version", "nozzle_diameter", "nozzle_type", "nozzle_status", "settings_status",
                   "chamber_temp_at_start", "ambient_if_known")
# "What happened" fields, each an insert-only row in `attempt_facts`.
FACT_FIELDS = ("ended_at", "outcome", "usable_objects", "attempted_objects", "failure_class", "failure_detail",
               "failed_at_layer", "failed_at_height_mm", "failed_at_elapsed_s", "recording_id")

# `nozzle_status` says why the nozzle columns are empty, exactly as `bed_mesh_status` does for the mesh:
#   captured      the printer reported a nozzle (diameter and/or type; whichever it could not say stays NULL)
#   unsupported   the printer cannot say what is fitted: "unknown", never a default
#   unreachable   the printer could not be asked at start
#   failed        the read broke, or returned something that is not a nozzle
#   ambiguous     the printer answered but gave no single nozzle (e.g. mixed diameters on a toolchanger)
#   not_recorded  the attempt predates this feature (status NULL)
# The values are what the PRINTER reports as fitted (Klipper: its configured nozzle_diameter). They are never the
# nozzle a sliced file was made for, which is a different fact and is not stored here.
NOZZLE_STATES = ("captured", "unsupported", "unreachable", "failed", "ambiguous")
BED_MESH_STATES = ("captured", "unsupported", "unreachable", "failed")
# `settings_status` says why `settings_sha256` is empty, exactly as `bed_mesh_status` does for the mesh. The slicer
# settings are read from the sliced file's own embedded config (`gcode_settings.py`), and a column that is empty for
# an unstated reason is how `firmware_version` sat unwritten for months. NULL reads back as `not_recorded`.
#   captured      the file's config block was read; `settings_sha256` points at it
#   no_block      the end of the file carries no slicer config (another slicer, or stripped)
#   failed        a block was there and could not be read, or the read broke
#   unsupported   this printer cannot serve the end of the file it is printing
#   unreachable   the printer could not be asked within the allowed time at print start
#   ambiguous     the file holding the settings could not be tied to THIS print (Bambu: missing, or its layer
#                 count differs from the printer's own), so it was not read rather than risk another job's settings
#   tail_only     the settings sit at the END of a file the printer cannot seek in (Bambu A1 FTPS: REST is 502),
#                 so they are unreachable without downloading the whole file
#   pending       NOT READ YET, and a later tick will try (Bambu: the printer is still preparing, so its layer count
#                 is not yet this print's). Only ever a transient value: `note_settings` replaces it with `captured`
#                 or with the reason the tries ran out, and a finished attempt never reads back as pending.
SETTINGS_STATES = ("captured", "no_block", "failed", "unsupported", "unreachable", "ambiguous", "tail_only",
                   "pending")
APPEND_ONLY_TABLES = ("attempts", "attempt_facts", "settings_blobs", "bed_mesh_blobs", "materials", "commands",
                      "eta_predictions", "interventions")

SCHEMA = """
CREATE TABLE IF NOT EXISTS ledger_control (deleting INTEGER NOT NULL);
INSERT INTO ledger_control(deleting) SELECT 0 WHERE NOT EXISTS (SELECT 1 FROM ledger_control);
CREATE TABLE IF NOT EXISTS settings_blobs (
  settings_sha256 TEXT PRIMARY KEY, blob TEXT NOT NULL, first_seen TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS bed_mesh_blobs (
  bed_mesh_sha256 TEXT PRIMARY KEY, blob TEXT NOT NULL, first_seen TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS attempts (
  attempt_id TEXT PRIMARY KEY, supersedes TEXT, created_at TEXT NOT NULL,
  started_at TEXT NOT NULL, project_revision TEXT, source TEXT, model_ref TEXT, gcode_sha256 TEXT,
  settings_sha256 TEXT,
  orca_version TEXT, profiles_version TEXT, schema_version TEXT, intent_map_version TEXT, cad_engine TEXT,
  printer_id TEXT NOT NULL, family TEXT, brand TEXT, model TEXT, variant TEXT, firmware_version TEXT,
  nozzle_diameter REAL, nozzle_type TEXT, chamber_temp_at_start REAL, ambient_if_known REAL);
CREATE INDEX IF NOT EXISTS attempts_printer ON attempts(printer_id, started_at);
CREATE INDEX IF NOT EXISTS attempts_supersedes ON attempts(supersedes);
CREATE INDEX IF NOT EXISTS attempts_gcode ON attempts(gcode_sha256);
CREATE INDEX IF NOT EXISTS attempts_model_ref ON attempts(model_ref);
CREATE TABLE IF NOT EXISTS attempt_facts (
  id INTEGER PRIMARY KEY AUTOINCREMENT, attempt_id TEXT NOT NULL, field TEXT NOT NULL,
  value TEXT NOT NULL, at TEXT NOT NULL, UNIQUE(attempt_id, field));
CREATE TABLE IF NOT EXISTS materials (
  id INTEGER PRIMARY KEY AUTOINCREMENT, attempt_id TEXT NOT NULL, slot TEXT, type TEXT, brand TEXT,
  colour TEXT, spool_id TEXT);
CREATE INDEX IF NOT EXISTS materials_attempt ON materials(attempt_id);
CREATE TABLE IF NOT EXISTS commands (
  id INTEGER PRIMARY KEY AUTOINCREMENT, attempt_id TEXT NOT NULL, at TEXT NOT NULL, action TEXT NOT NULL,
  args TEXT, approval_card_id TEXT, state_before TEXT, result TEXT);
CREATE INDEX IF NOT EXISTS commands_attempt ON commands(attempt_id);
CREATE TABLE IF NOT EXISTS eta_predictions (
  id INTEGER PRIMARY KEY AUTOINCREMENT, attempt_id TEXT NOT NULL, at TEXT NOT NULL,
  predicted_finish TEXT NOT NULL, method TEXT);
CREATE INDEX IF NOT EXISTS eta_attempt ON eta_predictions(attempt_id);
CREATE TABLE IF NOT EXISTS attempt_print (
  attempt_id TEXT PRIMARY KEY, printer_job_id TEXT, printer_file TEXT, observed_from TEXT, end_state TEXT,
  last_seen_epoch REAL, last_layer INTEGER, printer_start_epoch REAL, last_print_s REAL,
  outcome_source TEXT);
CREATE INDEX IF NOT EXISTS attempt_print_job ON attempt_print(printer_job_id);
CREATE TABLE IF NOT EXISTS attempt_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, attempt_id TEXT NOT NULL, kind TEXT NOT NULL, at_epoch REAL NOT NULL,
  end_epoch REAL, layer INTEGER, detail TEXT);
CREATE INDEX IF NOT EXISTS attempt_events_attempt ON attempt_events(attempt_id);
CREATE TABLE IF NOT EXISTS attempt_time (
  attempt_id TEXT PRIMARY KEY, print_s REAL, total_s REAL);
CREATE TABLE IF NOT EXISTS attempt_settings (
  attempt_id TEXT PRIMARY KEY, settings_sha256 TEXT, settings_status TEXT NOT NULL, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS attempt_folds (
  fragment_id TEXT PRIMARY KEY, into_id TEXT NOT NULL, folded_at TEXT NOT NULL, why TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS attempt_folds_into ON attempt_folds(into_id);
CREATE TABLE IF NOT EXISTS interventions (
  id INTEGER PRIMARY KEY AUTOINCREMENT, attempt_id TEXT NOT NULL, at TEXT NOT NULL, kind TEXT);
CREATE INDEX IF NOT EXISTS interventions_attempt ON interventions(attempt_id);
"""


def _guard_sql() -> str:
    out = []
    for t in APPEND_ONLY_TABLES:
        out.append(f"CREATE TRIGGER IF NOT EXISTS {t}_no_update BEFORE UPDATE ON {t} "
                   f"BEGIN SELECT RAISE(ABORT, 'the ledger is append-only: supersede instead'); END;")
        out.append(f"CREATE TRIGGER IF NOT EXISTS {t}_no_delete BEFORE DELETE ON {t} "
                   f"WHEN (SELECT deleting FROM ledger_control LIMIT 1) = 0 "
                   f"BEGIN SELECT RAISE(ABORT, 'the ledger is append-only: only customer deletion may delete'); END;")
    return "\n".join(out)


# ---- ULID --------------------------------------------------------------------------------------------
_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def new_ulid(ms: int | None = None) -> str:
    """48-bit ms timestamp + 80 random bits, Crockford base32: 26 chars, sorts by time."""
    n = ((int(time.time() * 1000) if ms is None else ms) << 80) | secrets.randbits(80)
    return "".join(_CROCKFORD[(n >> (5 * i)) & 31] for i in range(25, -1, -1))


class LedgerError(Exception):
    """The ledger could not be read or written."""


def _iso(v: Any) -> str:
    if v is None:
        return now_iso()
    if isinstance(v, datetime):
        return v.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return str(v)


BLIND_KINDS = ("hub_restart", "printer_unreachable")
#: The most a printer's words are trusted to be about THIS pause: they must arrive within this many seconds of the
#: pause being first seen, and be new since the tick before. Beyond that a message is just a message.
WHY_WINDOW_S = 60
#: A hub-sent pause command explains a pause first seen within this many seconds AFTER the command was recorded...
HUB_PAUSE_SEEN_AFTER_S = 30
#: ...or this many seconds BEFORE it (the command is written once the printer has answered, so a tick can see the
#: pause first).
HUB_PAUSE_WRITTEN_AFTER_S = 120
#: A pause "spans a blind spot" when the hub could not see the printer for at least this long during it AND that
#: is at least a tenth of the paused time. Below that the number is as good as any a person could read off a clock.
BLIND_MIN_S = 60
BLIND_MIN_SHARE = 0.10
WHY_TEXT_MAX = 200
OBSERVED_SOURCES = ("printer_log", "printer_command", "sensor", "pause_reason")


def _union_overlap(blind: list[tuple[float, float]], lo: float, hi: float) -> float:
    """Seconds of [lo, hi] covered by any blind interval, counting overlapping intervals once."""
    clipped = sorted((max(b0, lo), min(b1, hi)) for b0, b1 in blind if b1 > lo and b0 < hi)
    total, cur_end = 0.0, None
    for b0, b1 in clipped:
        if cur_end is None or b0 > cur_end:
            total += b1 - b0
            cur_end = b1
        elif b1 > cur_end:
            total += b1 - cur_end
            cur_end = b1
    return total


def pause_account(rows: list[tuple[float, float | None, int | None, dict[str, Any]]],
                  blind: list[tuple[float, float]], paused_s: float) -> tuple[list[dict[str, Any]], int, bool]:
    """Per pause: when, how long, and WHY if the record knows -- plus how much of the paused time the hub was blind for.

    `why` is `printer` (the printer's own words, verbatim), `hub` (this hub sent the pause), or None, which is
    "nobody recorded a reason" and is never filled in by guessing."""
    log: list[dict[str, Any]] = []
    unwatched = 0.0
    for at, end, layer, d in rows:
        why = d.get("why") if isinstance(d.get("why"), dict) else None
        src = why.get("source") if why else None
        entry = {"at": _epoch_iso(at), "ended_at": _epoch_iso(end) if end is not None else None,
                 "duration_s": round(end - at) if end is not None else None, "layer": layer,
                 # `printer_log` is the printer's own words, so it is `printer` to every client that already exists.
                 # `printer_command` and `sensor` are the hub's plain sentence about something the printer recorded;
                 # they keep their own names so a client never quotes them as if the printer had said them.
                 #
                 # `pause_reason` is the hub's plain-English reason (pause_reason.py: "it thinks the nozzle is clogged").
                 # It goes out as `printer_command`, because that is the one existing wire word that every installed app
                 # (build 34 included) already shows as a plain sentence after "Paused"; a new word would fall to the app's
                 # default and read "The printer did not say why" over a stored reason.
                 "why": ("printer" if src == "printer_log" else "printer_command" if src == "pause_reason"
                         else src if src in ("printer", "hub", "printer_command", "sensor") else None),
                 "said": (why.get("text") or None) if src in ("printer", "printer_log", "printer_command", "sensor",
                                                                "pause_reason") else None}
        if not why and d.get("why_checked"):
            entry["checked"] = d["why_checked"]
        if end is not None:
            u = _union_overlap(blind, at, end)
            entry["unwatched_s"] = round(u)
            unwatched += u
        else:
            entry["unwatched_s"] = None
        log.append(entry)
    unwatched_s = round(unwatched)
    flagged = bool(log) and unwatched_s >= BLIND_MIN_S and unwatched_s >= BLIND_MIN_SHARE * paused_s
    return log, unwatched_s, flagged


def _epoch_iso(e: float) -> str:
    return datetime.fromtimestamp(e, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(v: str) -> datetime | None:
    try:
        return datetime.fromisoformat(v.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None


def _mesh_is_a_grid(m: Any) -> bool:
    """True only for a dict whose `mesh` is a non-empty list of non-empty lists. Never raises."""
    try:
        g = m["mesh"]
        return isinstance(g, list) and bool(g) and all(isinstance(r, list) and r for r in g)
    except Exception:
        return False


def _normalise_nozzle(fields: dict[str, Any]) -> None:
    """Make the three nozzle fields tell one story, in place. A diameter must be a real, positive number or it is
    dropped (and the attempt says `failed`): 0, a negative, NaN or a string is a bad read, never a nozzle. A type
    is kept only as a non-empty string. Any value present means `captured`; none means the stated status, which
    may be absent (== not recorded) but may never claim `captured` with nothing captured."""
    d, t, st = fields.get("nozzle_diameter"), fields.get("nozzle_type"), fields.get("nozzle_status")
    if st is not None and st not in NOZZLE_STATES:
        raise ValueError(f"bad nozzle_status: {st!r}")
    bad = False
    if d is not None:
        try:
            d = float(d) if not isinstance(d, bool) else float("nan")
        except (TypeError, ValueError):
            d = float("nan")
        if not (d == d and 0 < d < 10):
            d, bad = None, True
    if t is not None:
        t = t.strip() if isinstance(t, str) else ""
        if not t:
            t, bad = None, True
    fields["nozzle_diameter"], fields["nozzle_type"] = d, t
    if d is not None or t is not None:
        fields["nozzle_status"] = "captured"
    elif bad:
        fields["nozzle_status"] = "failed"
    elif st == "captured":
        fields["nozzle_status"] = "failed"


def bed_mesh_hash(mesh: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(mesh, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def settings_hash(settings: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(settings, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _check_facts(f: dict[str, Any]) -> None:
    """Raises ValueError for a value outside the spec's vocabulary. `None` is always allowed (= not known)."""
    if f.get("outcome") is not None and f["outcome"] not in OUTCOMES:
        raise ValueError(f"outcome must be one of {', '.join(OUTCOMES)}")
    if f.get("failure_class") is not None and f["failure_class"] not in FAILURE_CLASSES:
        raise ValueError(f"failure_class must be one of {', '.join(FAILURE_CLASSES)}")
    for k in ("usable_objects", "attempted_objects", "failed_at_layer"):
        if f.get(k) is not None and (not _is_int(f[k]) or f[k] < 0):
            raise ValueError(f"{k} must be a whole number, 0 or more")
    u, a = f.get("usable_objects"), f.get("attempted_objects")
    if u is not None and a is not None and u > a:
        raise ValueError("usable_objects cannot exceed attempted_objects")


def _check_source(src: Any) -> None:
    if src is None or src in SOURCES or (isinstance(src, str) and src.startswith("reprint:") and len(src) > 8):
        return
    raise ValueError("source must be project, imported_gcode, printer_sdcard or reprint:<attempt_id>")


class Ledger:
    def __init__(self, db_path: Path | None = None):
        self.db_path = db_path or paths.ledger_db_path()
        self._lock = threading.RLock()
        self._db: sqlite3.Connection | None = None
        self._live: dict[str, str] = {}       # printer_id -> attempt_id currently being printed
        # Attempts THIS Ledger object opened, i.e. this run of the hub. It is how `continue_print` tells "the hub
        # restarted" from "the hub was running the whole time": an earlier piece opened by this very object cannot
        # have been left behind by a restart. A new Ledger (a new hub process) starts empty, so every piece it did
        # not open was opened by an earlier run. Deliberately a set of ids and not a timestamp comparison, so it
        # needs no clock (tests drive fake ones) and cannot be fooled by a skewed one.
        self._opened_here: set[str] = set()
        self.failed_writes = 0
        self.last_error: str | None = None

    # ---- connection (lazy: constructing a Ledger can never fail) ------------------------------
    def _fail(self, e: Exception, what: str) -> None:
        self.failed_writes += 1
        self.last_error = f"{what}: {type(e).__name__}: {e}"
        log.error("ledger write failed (%s): %s", what, e)

    def _conn(self) -> sqlite3.Connection:
        if self._db is not None:
            return self._db
        try:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            db = sqlite3.connect(self.db_path, timeout=1.0, check_same_thread=False)
            db.row_factory = sqlite3.Row
            db.executescript(SCHEMA + _guard_sql())
            # Ledgers created before bed meshes existed lack these columns. ADD COLUMN is not an UPDATE, so the
            # append-only triggers do not see it, and old rows read NULL == "not recorded" (never "flat").
            have = {r[1] for r in db.execute("PRAGMA table_info(attempts)")}
            for col in ("bed_mesh_sha256", "bed_mesh_status", "nozzle_status", "settings_status"):
                if col not in have:
                    db.execute(f"ALTER TABLE attempts ADD COLUMN {col} TEXT")
            # Same reasoning one table over: a ledger written before the printer's print clock was recorded has
            # no column for it, and NULL there reads as "never seen", which is what it was.
            pcols = {r[1] for r in db.execute("PRAGMA table_info(attempt_print)")}
            if "last_print_s" not in pcols:
                db.execute("ALTER TABLE attempt_print ADD COLUMN last_print_s REAL")
            # And one more: a ledger written before `outcome_source` has no column for it. NULL reads as "not
            # recorded", which for the prints is exactly true -- nothing ever said where their outcome came from,
            # because nothing recorded one.
            if "outcome_source" not in pcols:
                db.execute("ALTER TABLE attempt_print ADD COLUMN outcome_source TEXT")
            db.commit()
        except (sqlite3.Error, OSError) as e:
            raise LedgerError(f"cannot open the ledger: {type(e).__name__}: {e}") from e
        self._db = db
        return db

    def close(self) -> None:
        with self._lock:
            if self._db is not None:
                self._db.close()
                self._db = None

    # ---- internals -----------------------------------------------------------------------------
    def _facts(self, db: sqlite3.Connection, attempt_id: str) -> dict[str, Any]:
        out: dict[str, Any] = {k: None for k in FACT_FIELDS}
        for r in db.execute("SELECT field,value FROM attempt_facts WHERE attempt_id=?", (attempt_id,)):
            out[r["field"]] = json.loads(r["value"])
        return out

    def _insert_facts(self, db: sqlite3.Connection, attempt_id: str, facts: dict[str, Any], at: str) -> None:
        for k, v in facts.items():
            if v is not None:    # never written == not known
                db.execute("INSERT INTO attempt_facts(attempt_id,field,value,at) VALUES(?,?,?,?)",
                           (attempt_id, k, json.dumps(v), at))

    def _assemble(self, db: sqlite3.Connection, row: sqlite3.Row, with_children: bool = True,
                  eta: str = "all") -> dict[str, Any]:
        """`eta` says how much of the ETA history to read: "all" (every prediction), "ends" (`_eta_ends`: the few that
        any reader of a whole print uses) or "none" (the key is left out). Only `with_children` attempts carry it."""
        if eta not in ETA_MODES:
            raise ValueError(f"eta must be one of {ETA_MODES}")
        aid = row["attempt_id"]
        a = {k: row[k] for k in row.keys() if k != "created_at"}
        a["bed_mesh_status"] = a["bed_mesh_status"] or "not_recorded"
        a["nozzle_status"] = a["nozzle_status"] or "not_recorded"
        a["settings_status"] = a["settings_status"] or ("captured" if a.get("settings_sha256") else "not_recorded")
        # A LATER READ OF THE SETTINGS (`note_settings`). `attempts` is append-only and its settings columns are
        # written once, at open; a printer that cannot yet say which file it is printing is read again on a later
        # tick, and the answer lives in this mutable side table. It never overrides a capture made at open.
        late = db.execute("SELECT settings_sha256, settings_status FROM attempt_settings WHERE attempt_id=?",
                          (aid,)).fetchone()
        if late is not None and not a.get("settings_sha256"):
            a["settings_sha256"], a["settings_status"] = late["settings_sha256"], late["settings_status"]
        if a["settings_status"] == "pending" and (a.get("settings_sha256") is None):
            ended = db.execute("SELECT 1 FROM attempt_facts WHERE attempt_id=? AND field='ended_at'", (aid,)).fetchone()
            if ended:
                a["settings_status"] = "ambiguous"     # it ended without the read ever happening: never "pending"
        a["blessed_tuple"] = {k: a.pop(k) for k in BLESSED_KEYS}
        a.update(self._facts(db, aid))
        sup = db.execute("SELECT attempt_id FROM attempts WHERE supersedes=? ORDER BY attempt_id", (aid,)).fetchall()
        a["superseded_by"] = sup[-1][0] if sup else None
        sc = db.execute("SELECT * FROM attempt_print WHERE attempt_id=?", (aid,)).fetchone()
        a["printer_job_id"] = sc["printer_job_id"] if sc else None
        a["printer_file"] = sc["printer_file"] if sc else None
        a["observed_from"] = (sc["observed_from"] if sc else None) or "not_recorded"
        # THE PRINTER'S OWN VERDICT, AND WHERE IT CAME FROM -- recorded by `note_end_state` and, until now, NEVER READ
        # BACK. `_assemble` is the only way anything reaches `attempt()`, so `howwasit.open_ask`'s `end_state or
        # attempt.get("end_state")` fallback could not ever fire: the key was absent from every attempt dict the hub has
        # ever built. Anything downstream asking "how did this end?" saw only the attributed `outcome`, which is
        # "unknown" for every print the hub did not witness the end of -- so a print the PRINTER had plainly called
        # `complete` still read as a shrug. ONLY A REAL VERDICT IS SURFACED. `note_end_state` used to be handed the
        # printer's raw state whatever it was, so the user's ledger holds 43 rows saying `end_state`, 3 "printing" and 1
        # "idle" -- the state at the moment the hub gave up looking, recorded as though it were how the print ended.
        # Reading "offline" here as a verdict is worse than reading nothing: it is a claim the printer never made.
        # Anything outside `REPORTED_ENDS` is therefore "no end was reported", which is what those rows mean.
        es = (sc["end_state"] if sc else None)
        a["end_state"] = es if es in REPORTED_ENDS else None
        a["outcome_source"] = (sc["outcome_source"] if sc else None)
        # When the PRINTER says the print began. `started_at` is what the hub saw; the two differ exactly when the
        # hub joined mid-print (observed_from == "mid_print"), and this is the true start of the whole print.
        pse = sc["printer_start_epoch"] if sc else None
        a["printer_started_at"] = (datetime.fromtimestamp(pse, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                                   if pse is not None else None)
        # Earlier pieces of this same print (hub restarts): the record starts where the FIRST piece did.
        frags = db.execute("SELECT a.attempt_id, a.started_at FROM attempt_folds f JOIN attempts a "
                           "ON a.attempt_id=f.fragment_id WHERE f.into_id=? ORDER BY a.started_at, a.attempt_id",
                           (aid,)).fetchall()
        a["fragments"] = [f[0] for f in frags]
        if frags and frags[0][1] < a["started_at"]:
            a["started_at"] = frags[0][1]
        ids = [aid] + a["fragments"]
        mark = ",".join("?" * len(ids))
        self._assemble_timeline(db, a, ids, mark)
        a["interventions"] = db.execute(f"SELECT COUNT(*) FROM interventions WHERE attempt_id IN ({mark})",
                                        ids).fetchone()[0]
        a["materials"] = [{k: m[k] for k in ("slot", "type", "brand", "colour", "spool_id")} for m in
                          db.execute("SELECT * FROM materials WHERE attempt_id=? ORDER BY id", (aid,))]
        if with_children:
            a["commands"] = [{"at": c["at"], "action": c["action"], "args": json.loads(c["args"] or "null"),
                              "approval_card_id": c["approval_card_id"], "state_before": c["state_before"],
                              "result": c["result"]}
                             for c in db.execute(f"SELECT * FROM commands WHERE attempt_id IN ({mark}) "
                                                 "ORDER BY at, id", ids)]
            if eta == "all":
                a["eta_predictions"] = [{"at": e["at"], "predicted_finish": e["predicted_finish"], "method": e["method"]}
                                        for e in db.execute(f"SELECT * FROM eta_predictions WHERE attempt_id IN ({mark}) "
                                                            "ORDER BY at, id", ids)]
            elif eta == "ends":
                a["eta_predictions"] = self._eta_ends(db, ids, mark, a["started_at"])
            # The `interventions` count above says HOW MANY; this says WHEN and WHAT, for a screen that tells the
            # story of one print. Read-only and additive: the count is unchanged.
            a["intervention_log"] = [{"at": i["at"], "kind": i["kind"]}
                                     for i in db.execute(f"SELECT * FROM interventions WHERE attempt_id IN ({mark}) "
                                                         "ORDER BY at, id", ids)]
        return a

    @staticmethod
    def _eta_ends(db: sqlite3.Connection, ids: list[str], mark: str, started_at: str) -> list[dict[str, Any]]:
        """THE ETA HISTORY, THINNED TO WHAT ITS READERS USE. The recorder writes a prediction every tick, so one long
        print holds ~100,000 of them (105,492 on one SV08 Max print, 10 MB of JSON for ONE attempt, and 52 MB for that
        printer's list; the relay refuses a frame over 1 MiB). Every client reader of the list -- the phone's and the
        Mac's `EstimateStory` -- uses exactly two of them: the EARLIEST and the LATEST prediction whose finish lands
        after the start (a finish before the start is a bad record and both clients drop it).

        So this returns at most four rows, in time order and in the full shape: the earliest and latest of all, and the
        earliest and latest whose `predicted_finish` is after `started_at`. A client's first/last estimate is then
        exactly what the full history gives it, judged against the attempt's own start (string comparison is exact
        here: `_iso` writes one fixed format). `?full=1` on the routes still returns every prediction."""
        q = f"SELECT id, at, predicted_finish, method FROM eta_predictions WHERE attempt_id IN ({mark})"
        picks: dict[int, sqlite3.Row] = {}
        for extra, args, order in (("", ids, "at, id"), ("", ids, "at DESC, id DESC"),
                                   (" AND predicted_finish > ?", [*ids, started_at], "at, id"),
                                   (" AND predicted_finish > ?", [*ids, started_at], "at DESC, id DESC")):
            r = db.execute(f"{q}{extra} ORDER BY {order} LIMIT 1", args).fetchone()
            if r is not None:
                picks[r["id"]] = r
        return [{"at": e["at"], "predicted_finish": e["predicted_finish"], "method": e["method"]}
                for e in sorted(picks.values(), key=lambda e: (e["at"], e["id"]))]

    def _insert_materials(self, db: sqlite3.Connection, attempt_id: str, materials: list[dict[str, Any]] | None) -> None:
        for m in materials or []:
            db.execute("INSERT INTO materials(attempt_id,slot,type,brand,colour,spool_id) VALUES(?,?,?,?,?,?)",
                       (attempt_id, None if m.get("slot") is None else str(m["slot"]), m.get("type"), m.get("brand"),
                        m.get("colour"), m.get("spool_id")))

    def _row(self, db: sqlite3.Connection, attempt_id: str) -> sqlite3.Row | None:
        return db.execute("SELECT * FROM attempts WHERE attempt_id=?", (attempt_id,)).fetchone()

    # ---- writing: the hot path (never raises into a print) -------------------------------------------
    def start_attempt(self, printer_id: str, *, settings: dict[str, Any] | None = None,
                      blessed_tuple: dict[str, Any] | None = None, materials: list[dict[str, Any]] | None = None,
                      bed_mesh: dict[str, Any] | None = None, bed_mesh_status: str | None = None,
                      **fields: Any) -> str | None:
        """Open an attempt. Returns its id, or None if the ledger could not be written (the print goes ahead).

        `fields` are any of IDENTITY_FIELDS. `settings` is the full resolved settings dump: it is stored once,
        keyed by its hash, however many attempts use it. `bed_mesh` is the driver's mesh dict (stored once per
        distinct mesh); otherwise `bed_mesh_status` says why there is none (BED_MESH_STATES, not "captured").
        Neither given = "not recorded".
        """
        try:
            bad = set(fields) - set(IDENTITY_FIELDS)
            if bad:
                raise ValueError(f"unknown field(s): {', '.join(sorted(bad))}")
            _check_source(fields.get("source"))
            _normalise_nozzle(fields)
            started = _iso(fields.pop("started_at", None))
            bt = blessed_tuple or {}
            if set(bt) - set(BLESSED_KEYS):
                raise ValueError("unknown blessed_tuple key")
            # `settings` must be a non-empty mapping or it is not settings. Anything else is recorded as a FAILED
            # read, and the attempt still opens: a print is never dropped because its settings were malformed.
            if settings is not None and not (isinstance(settings, dict) and settings):
                log.warning("start_attempt got settings that are not a non-empty mapping (%s)", type(settings).__name__)
                settings, fields["settings_status"] = None, "failed"
            if settings is not None:
                fields["settings_sha256"] = settings_hash(settings)
                fields["settings_status"] = "captured"
            elif fields.get("settings_status") is not None and (fields["settings_status"] not in SETTINGS_STATES
                                                                or fields["settings_status"] == "captured"):
                # a status that names no real reason, or "captured" with nothing captured: say "failed", keep the print
                log.warning("start_attempt got settings_status %r with no settings", fields["settings_status"])
                fields["settings_status"] = "failed"
            mesh_sha = None
            if bed_mesh is not None:
                if not _mesh_is_a_grid(bed_mesh):
                    # an empty grid must never be stored: it would read back as a flat bed
                    bed_mesh, bed_mesh_status = None, "failed"
                else:
                    mesh_sha, bed_mesh_status = bed_mesh_hash(bed_mesh), "captured"
            elif bed_mesh_status is not None and (bed_mesh_status not in BED_MESH_STATES
                                                  or bed_mesh_status == "captured"):
                raise ValueError(f"bad bed_mesh_status: {bed_mesh_status!r}")
        except Exception as e:   # a malformed call must not stop a print either
            with self._lock:
                self._fail(e, "start_attempt")
            return None
        with self._lock:
            try:
                db = self._conn()
                aid = new_ulid()
                cols = {"attempt_id": aid, "created_at": now_iso(), "started_at": started, "printer_id": printer_id,
                        **{k: fields.get(k) for k in IDENTITY_FIELDS if k not in ("started_at", "printer_id")},
                        **{k: bt.get(k) for k in BLESSED_KEYS},
                        "bed_mesh_sha256": mesh_sha, "bed_mesh_status": bed_mesh_status}
                with db:
                    if mesh_sha is not None:
                        db.execute("INSERT OR IGNORE INTO bed_mesh_blobs(bed_mesh_sha256,blob,first_seen) VALUES(?,?,?)",
                                   (mesh_sha, json.dumps(bed_mesh, sort_keys=True, default=str), now_iso()))
                    if settings is not None:
                        db.execute("INSERT OR IGNORE INTO settings_blobs(settings_sha256,blob,first_seen) VALUES(?,?,?)",
                                   (cols["settings_sha256"], json.dumps(settings, sort_keys=True, default=str), now_iso()))
                    db.execute(f"INSERT INTO attempts({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
                               list(cols.values()))
                    self._insert_materials(db, aid, materials)
                self._live[printer_id] = aid
                self._opened_here.add(aid)
                return aid
            except (LedgerError, sqlite3.Error, OSError) as e:
                self._fail(e, "start_attempt")
                return None

    def live_attempt(self, printer_id: str) -> str | None:
        with self._lock:
            return self._live.get(printer_id)

    def _append(self, what: str, sql: str, args: tuple, attempt_id: str | None) -> bool:
        if attempt_id is None:
            return False
        with self._lock:
            try:
                with self._conn() as db:
                    db.execute(sql, args)
                return True
            except (LedgerError, sqlite3.Error, OSError) as e:
                self._fail(e, what)
                return False

    def record_command(self, attempt_id: str | None, action: str, args: dict[str, Any] | None,
                       approval_card_id: str | None, state_before: str | None, result: str | None) -> bool:
        return self._append("record_command",
                            "INSERT INTO commands(attempt_id,at,action,args,approval_card_id,state_before,result) "
                            "VALUES(?,?,?,?,?,?,?)",
                            (attempt_id, now_iso(), action, json.dumps(args, sort_keys=True, default=str),
                             approval_card_id, state_before, result), attempt_id)

    def record_eta(self, attempt_id: str | None, predicted_finish: Any, method: str | None) -> bool:
        return self._append("record_eta",
                            "INSERT INTO eta_predictions(attempt_id,at,predicted_finish,method) VALUES(?,?,?,?)",
                            (attempt_id, now_iso(), _iso(predicted_finish), method), attempt_id)

    def note_intervention(self, attempt_id: str | None, kind: str | None = None) -> bool:
        """A human had to touch something. Each call is one insert-only row; the count is derived."""
        return self._append("note_intervention", "INSERT INTO interventions(attempt_id,at,kind) VALUES(?,?,?)",
                            (attempt_id, now_iso(), kind), attempt_id)

    def finish_attempt(self, attempt_id: str | None, outcome: str, *, end_time_unknown: bool = False,
                       **fields: Any) -> bool:
        """Record how it ended. False if there was nothing to write or it was already finished (a
        correction is `supersede`). Raises ValueError for an outcome / failure_class outside the vocabulary.

        `end_time_unknown` leaves `ended_at` unwritten instead of stamping "now": for a record the hub held open
        across its own restart, "now" is only when it LOOKED, which can be hours after the print ended."""
        if attempt_id is None:
            return False
        bad = set(fields) - (set(FACT_FIELDS) - {"outcome", "usable_objects", "attempted_objects"})
        if bad:
            raise ValueError(f"unknown field(s): {', '.join(sorted(bad))}")
        facts = {"outcome": outcome, **fields}
        facts["ended_at"] = _iso(fields.get("ended_at")) if fields.get("ended_at") is not None else now_iso()
        if end_time_unknown:
            facts.pop("ended_at")        # never written == not known
        _check_facts(facts)
        if outcome is None:
            raise ValueError("outcome is required (use 'unknown' when it is not known)")
        with self._lock:
            try:
                db = self._conn()
                with db:
                    if self._row(db, attempt_id) is None:
                        return False
                    if db.execute("SELECT 1 FROM attempt_facts WHERE attempt_id=? AND field='outcome'",
                                  (attempt_id,)).fetchone():
                        return False
                    self._insert_facts(db, attempt_id, facts, now_iso())
                for p, a in list(self._live.items()):
                    if a == attempt_id:
                        del self._live[p]
                return True
            except (LedgerError, sqlite3.Error, OSError) as e:
                self._fail(e, "finish_attempt")
                return False

    def held_attempt(self, printer_id: str) -> str | None:
        """The newest attempt of this printer that a previous run of the hub left OPEN: no outcome, not folded
        into a later record, not superseded. Read-only. This is what a restarted hub is holding open until it
        has looked at the printer (see `Recorder.startup`)."""
        with self._lock:
            try:
                open_ = [h for h in self._heads(self._conn(), printer_id, "") if h["outcome"] is None]
            except (LedgerError, sqlite3.Error, OSError) as e:
                self._fail(e, "held_attempt")
                return None
        live = self._live.get(printer_id)
        open_ = [h for h in open_ if h["attempt_id"] != live]
        return open_[-1]["attempt_id"] if open_ else None

    def close_orphans(self) -> int:
        """Attempts with no outcome that nothing is tracking (a crashed hub): outcome `unknown`, honestly.
        `ended_at` is left unwritten because it is not known. `outcome_source` is stamped `not_observed` so the
        record says WHY it is unknown: nobody watched it end (and the reconciler may still learn how)."""
        n = 0
        with self._lock:
            try:
                db = self._conn()
                rows = db.execute(
                    "SELECT attempt_id FROM attempts WHERE attempt_id NOT IN "
                    "(SELECT attempt_id FROM attempt_facts WHERE field='outcome') AND attempt_id NOT IN "
                    "(SELECT supersedes FROM attempts WHERE supersedes IS NOT NULL)").fetchall()
                live = set(self._live.values())
                for r in rows:
                    if r[0] not in live:
                        with db:
                            self._insert_facts(db, r[0], {"outcome": "unknown"}, now_iso())
                            db.execute("INSERT INTO attempt_print(attempt_id,outcome_source) VALUES(?,?) "
                                       "ON CONFLICT(attempt_id) DO UPDATE SET "
                                       "outcome_source=COALESCE(attempt_print.outcome_source, excluded.outcome_source)",
                                       (r[0], "not_observed"))
                        n += 1
            except (LedgerError, sqlite3.Error, OSError) as e:
                self._fail(e, "close_orphans")
        return n

    # ---- one print, one record (the printer's identity; see print_identity.py) ---------------------------------
    def _assemble_timeline(self, db: sqlite3.Connection, a: dict[str, Any], ids: list[str], mark: str) -> None:
        """events, restarts, pauses, and the two durations. Wall clock = what the customer waited (from the
        printer's own start when it told us, else the first piece's start). Printing time = the printer's own
        `print_duration` (it stops during a pause and is not ours to double count); when the printer gave none,
        wall clock minus the pauses, and `printing_s_source` says "derived"."""
        ev = []
        blind: list[tuple[float, float]] = []      # stretches the hub could not see the printer (epoch, epoch)
        pause_rows: list[tuple[float, float | None, int | None, dict[str, Any]]] = []
        for e in db.execute(f"SELECT * FROM attempt_events WHERE attempt_id IN ({mark}) ORDER BY at_epoch, id", ids):
            d = json.loads(e["detail"] or "{}")
            end = e["end_epoch"]
            if e["kind"] in BLIND_KINDS and end is not None and end > e["at_epoch"]:
                blind.append((e["at_epoch"], end))
            if e["kind"] == "pause":
                pause_rows.append((e["at_epoch"], end, e["layer"], d))
            ev.append({"kind": e["kind"], "at": _epoch_iso(e["at_epoch"]),
                       "ended_at": _epoch_iso(end) if end is not None else None,
                       "duration_s": round(end - e["at_epoch"]) if end is not None else None, "layer": e["layer"],
                       "printer_measured_s": d.get("printer_measured_s"), "note": d.get("note")})
        a["events"] = ev
        a["restarts"] = sum(1 for e in ev if e["kind"] == "hub_restart")
        # How many times, and for how long, the hub could not SEE the printer during this print. Counted
        # separately from `restarts` because they are different events with different causes: this one is the
        # network or the printer, that one is this Mac. A print with a 40 s hole in it is still one print.
        unseen = [e for e in ev if e["kind"] == "printer_unreachable"]
        a["unreachable_spells"] = len(unseen)
        a["unreachable_s"] = sum(e["duration_s"] or 0 for e in unseen)
        pauses = [e for e in ev if e["kind"] == "pause"]
        a["pauses"] = len(pauses)
        a["paused_s"] = sum(e["duration_s"] or 0 for e in pauses)
        a["pause_log"], a["paused_unwatched_s"], a["paused_has_blind_spot"] = pause_account(
            pause_rows, blind, a["paused_s"])
        a["wall_s"] = a["printing_s"] = a["printing_s_source"] = None
        end, begin = _parse(a.get("ended_at") or ""), _parse(a["started_at"])
        if a.get("printer_started_at"):
            begin = _parse(a["printer_started_at"]) or begin
        if end and begin:
            a["wall_s"] = max(0, round((end - begin).total_seconds()))
            ps = [r[0] for r in db.execute(f"SELECT print_s FROM attempt_time WHERE attempt_id IN ({mark}) "
                                           "AND print_s IS NOT NULL", ids)]
            if ps:
                a["printing_s"], a["printing_s_source"] = round(max(ps)), "printer"
            else:
                a["printing_s"], a["printing_s_source"] = max(0, a["wall_s"] - a["paused_s"]), "derived"

    def note_settings(self, attempt_id: str | None, *, settings: dict[str, Any] | None = None,
                      status: str = "failed") -> bool:
        """The result of a LATER read of an attempt's slicer settings. With `settings`, the attempt becomes
        `captured`; without, `status` (one of `SETTINGS_STATES`) says why not. An attempt that already captured its
        settings at open is left alone. Never raises."""
        if attempt_id is None:
            return False
        if settings is not None and not (isinstance(settings, dict) and settings):
            settings, status = None, "failed"
        if settings is None and (status not in SETTINGS_STATES or status == "captured"):
            status = "failed"
        sha = settings_hash(settings) if settings is not None else None
        with self._lock:
            try:
                with self._conn() as db:
                    row = self._row(db, attempt_id)
                    if row is None or row["settings_sha256"]:
                        return False
                    if sha:
                        db.execute("INSERT OR IGNORE INTO settings_blobs(settings_sha256,blob,first_seen) VALUES(?,?,?)",
                                   (sha, json.dumps(settings, sort_keys=True, default=str), now_iso()))
                    db.execute("INSERT INTO attempt_settings(attempt_id,settings_sha256,settings_status,at) VALUES(?,?,?,?) "
                               "ON CONFLICT(attempt_id) DO UPDATE SET settings_sha256=excluded.settings_sha256, "
                               "settings_status=excluded.settings_status, at=excluded.at",
                               (attempt_id, sha, "captured" if sha else status, now_iso()))
                return True
            except (LedgerError, sqlite3.Error, OSError) as e:
                self._fail(e, "note_settings")
                return False

    def note_time(self, attempt_id: str | None, *, print_s: float | None, total_s: float | None) -> bool:
        """The printer's own clocks, last seen. Overwritten each time: the printer's number is cumulative."""
        if print_s is None and total_s is None:
            return False
        return self._append(
            "note_time",
            "INSERT INTO attempt_time(attempt_id,print_s,total_s) VALUES(?,?,?) ON CONFLICT(attempt_id) DO UPDATE SET "
            "print_s=COALESCE(excluded.print_s,print_s), total_s=COALESCE(excluded.total_s,total_s)",
            (attempt_id, print_s, total_s), attempt_id)

    def sync_pause(self, attempt_id: str | None, paused: bool, *, at_epoch: float, layer: int | None,
                   print_s: float | None = None, total_s: float | None = None,
                   printer_said: str | None = None, observed: dict[str, Any] | None = None,
                   checked: list[str] | None = None) -> None:
        """Make the pause events agree with what the printer says NOW. Stateless, so a hub restart in the middle of
        a pause carries the one open pause over instead of opening another. Never raises.

        WHY it paused is recorded only from what is actually known, and otherwise left empty:
          * `printer_said`: the printer's own words that arrived NEW since the previous tick (the caller's job to
            guarantee), accepted only while the pause is under `WHY_WINDOW_S` old;
          * a `pause` command this hub sent and recorded in `commands` around the moment the pause was first seen.
          * `observed`: {"source": "printer_log"|"printer_command"|"sensor", "text"} the driver read from the printer's
            own console log or filament sensor on the tick the pause was first noticed (`explain_pause`), same window;
          * `checked`: when nothing was found, what was looked at, kept so "unknown" says what was ruled out.
        Nothing is ever inferred from timing alone, from the layer, or from the printer type."""
        if attempt_id is None:
            return
        with self._lock:
            try:
                db = self._conn()
                ids = [attempt_id] + [r[0] for r in db.execute(
                    "SELECT fragment_id FROM attempt_folds WHERE into_id=?", (attempt_id,))]
                mark = ",".join("?" * len(ids))
                op = db.execute(f"SELECT * FROM attempt_events WHERE kind='pause' AND end_epoch IS NULL "
                                f"AND attempt_id IN ({mark}) ORDER BY at_epoch DESC LIMIT 1", ids).fetchone()
                gap = None if print_s is None or total_s is None else total_s - print_s
                with db:
                    if paused and op is None:
                        d0: dict[str, Any] = {"gap0": gap}
                        why = self._why_paused(db, ids, mark, at_epoch, at_epoch, printer_said, observed)
                        if why:
                            d0["why"] = why
                        elif checked:
                            d0["why_checked"] = [str(c)[:200] for c in checked][:6]
                        db.execute("INSERT INTO attempt_events(attempt_id,kind,at_epoch,layer,detail) VALUES(?,?,?,?,?)",
                                   (attempt_id, "pause", at_epoch, layer, json.dumps(d0)))
                    elif paused and op["attempt_id"] != attempt_id:
                        db.execute("UPDATE attempt_events SET attempt_id=? WHERE id=?", (attempt_id, op["id"]))
                    elif paused and op is not None:
                        d1 = json.loads(op["detail"] or "{}")
                        if not d1.get("why"):
                            why = self._why_paused(db, ids, mark, op["at_epoch"], at_epoch, printer_said, observed)
                            if why:
                                d1["why"] = why
                                d1.pop("why_checked", None)
                                db.execute("UPDATE attempt_events SET detail=? WHERE id=?", (json.dumps(d1), op["id"]))
                    elif not paused and op is not None:
                        d = json.loads(op["detail"] or "{}")
                        if gap is not None and d.get("gap0") is not None:
                            d["printer_measured_s"] = round(gap - d["gap0"])
                        if op["attempt_id"] != attempt_id:
                            d["note"] = "resumed while the hub was away; the end is the first moment the hub saw it"
                        db.execute("UPDATE attempt_events SET end_epoch=?, detail=? WHERE id=?",
                                   (at_epoch, json.dumps(d), op["id"]))
            except (LedgerError, sqlite3.Error, OSError) as e:
                self._fail(e, "sync_pause")

    def _why_paused(self, db: sqlite3.Connection, ids: list[str], mark: str, pause_at: float, now: float,
                    printer_said: str | None, observed: dict[str, Any] | None = None) -> dict[str, Any] | None:
        """The recorded reason for a pause first seen at `pause_at`, or None. A command this hub sent wins over
        words from the printer, because "you pressed pause" explains a pause that a stale printer message cannot."""
        row = db.execute(f"SELECT id, at FROM commands WHERE attempt_id IN ({mark}) AND action='pause' "
                         f"AND result LIKE 'sent%' ORDER BY id DESC LIMIT 5", ids).fetchall()
        for r in row:
            t = _parse(r["at"])
            # delta > 0: the command was written AFTER the tick that first saw the pause (it is written once the
            # printer has answered). delta < 0: the pause was seen after the command went out.
            if t is not None and -HUB_PAUSE_SEEN_AFTER_S <= t.timestamp() - pause_at <= HUB_PAUSE_WRITTEN_AFTER_S:
                return {"source": "hub", "command_id": r["id"]}
        text = (printer_said or "").strip()
        if text and now - pause_at <= WHY_WINDOW_S:
            return {"source": "printer", "text": text[:WHY_TEXT_MAX]}
        seen = str((observed or {}).get("text") or "").strip()
        src = (observed or {}).get("source")
        if seen and src in OBSERVED_SOURCES and now - pause_at <= WHY_WINDOW_S:
            return {"source": src, "text": seen[:WHY_TEXT_MAX]}
        return None

    def note_print(self, attempt_id: str | None, *, printer_job_id: str | None = None, printer_file: str | None = None,
                   observed_from: str | None = None, printer_start_epoch: float | None = None) -> bool:
        """Say what the printer told us this print is, and whether the hub watched it BEGIN. A value left None keeps
        what was already there (so a late-learned id adds to a record, never blanks it). Never raises."""
        if attempt_id is None:
            return False
        if observed_from not in (None, "start", "mid_print"):
            self._fail(ValueError(f"bad observed_from: {observed_from!r}"), "note_print")
            return False
        return self._append(
            "note_print",
            "INSERT INTO attempt_print(attempt_id,printer_job_id,printer_file,observed_from,printer_start_epoch) "
            "VALUES(?,?,?,?,?) "
            "ON CONFLICT(attempt_id) DO UPDATE SET printer_job_id=COALESCE(excluded.printer_job_id,printer_job_id), "
            "printer_file=COALESCE(excluded.printer_file,printer_file), "
            "observed_from=COALESCE(excluded.observed_from,observed_from), "
            "printer_start_epoch=COALESCE(excluded.printer_start_epoch,printer_start_epoch)",
            (attempt_id, printer_job_id, printer_file, observed_from, printer_start_epoch), attempt_id)

    def touch(self, attempt_id: str | None, *, file: str | None, layer: int | None, at_epoch: float,
              print_s: float | None = None) -> bool:
        """The print was alive at `at_epoch`, on this layer, with the printer's print clock here. What the
        no-identity fallback reasons from. A clock the printer did not report keeps the last one that was seen,
        the same as the layer: it is the newest thing known, not a gap."""
        return self._append(
            "touch",
            "INSERT INTO attempt_print(attempt_id,printer_file,last_seen_epoch,last_layer,last_print_s) "
            "VALUES(?,?,?,?,?) "
            "ON CONFLICT(attempt_id) DO UPDATE SET last_seen_epoch=excluded.last_seen_epoch, "
            "last_layer=COALESCE(excluded.last_layer,last_layer), "
            "last_print_s=COALESCE(excluded.last_print_s,last_print_s), "
            "printer_file=COALESCE(printer_file,excluded.printer_file)",
            (attempt_id, file, at_epoch, layer, print_s), attempt_id)

    def note_end_state(self, attempt_id: str | None, state: str | None, *, source: str | None = None) -> bool:
        """The state the PRINTER reported as this attempt ended (complete / cancelled / error / ...). A reported
        end is a real end: nothing is ever folded into a print that ended on one, except by the printer's own id.

        `source` is one of `OUTCOME_SOURCES` and says how we came to know -- see the comment there. It is
        written only when given, so an older caller passing nothing leaves whatever is already recorded alone
        rather than erasing it."""
        if source is not None and source not in OUTCOME_SOURCES:
            raise ValueError(f"outcome_source must be one of {OUTCOME_SOURCES}, not {source!r}")
        if source is None:
            return self._append(
                "note_end_state",
                "INSERT INTO attempt_print(attempt_id,end_state) VALUES(?,?) "
                "ON CONFLICT(attempt_id) DO UPDATE SET end_state=excluded.end_state", (attempt_id, state),
                attempt_id)
        return self._append(
            "note_end_state",
            "INSERT INTO attempt_print(attempt_id,end_state,outcome_source) VALUES(?,?,?) "
            "ON CONFLICT(attempt_id) DO UPDATE SET end_state=excluded.end_state, "
            "outcome_source=excluded.outcome_source", (attempt_id, state, source), attempt_id)

    def note_unreachable(self, attempt_id: str | None, from_epoch: float, to_epoch: float) -> bool:
        """The hub could not SEE the printer from `from_epoch` to `to_epoch`, while this print was running.

        A visible gap in the record, never a boundary and never an end. It is a separate event kind from
        `hub_restart` on purpose: calling a thirty-second Wi-Fi drop a hub restart would be a false statement
        about this Mac, and the two have different fixes when someone comes to read why a print has holes in it."""
        if to_epoch < from_epoch:
            return False
        return self._append(
            "note_unreachable",
            "INSERT INTO attempt_events(attempt_id,kind,at_epoch,end_epoch,detail) VALUES(?,?,?,?,?)",
            (attempt_id, "printer_unreachable", from_epoch, to_epoch,
             json.dumps({"note": "the hub could not reach the printer"})), attempt_id)

    def print_info(self, attempt_id: str) -> dict[str, Any] | None:
        with self._lock:
            r = self._conn().execute("SELECT * FROM attempt_print WHERE attempt_id=?", (attempt_id,)).fetchone()
            return dict(r) if r else None

    def _heads(self, db: sqlite3.Connection, printer_id: str, exclude: str) -> list[dict[str, Any]]:
        """Current, unfolded attempts of one printer, oldest first, with their side-table facts. Only what is
        needed to decide a fold."""
        out = []
        for r in db.execute(
                "SELECT a.attempt_id, a.started_at, p.printer_job_id, p.printer_file, p.end_state, "
                "p.last_seen_epoch, p.last_layer, p.last_print_s, "
                "(SELECT value FROM attempt_facts f WHERE f.attempt_id=a.attempt_id AND f.field='outcome') AS outcome "
                "FROM attempts a LEFT JOIN attempt_print p ON p.attempt_id=a.attempt_id "
                "WHERE a.printer_id=? AND a.attempt_id<>? "
                "AND a.attempt_id NOT IN (SELECT supersedes FROM attempts WHERE supersedes IS NOT NULL) "
                "AND a.attempt_id NOT IN (SELECT fragment_id FROM attempt_folds) "
                "ORDER BY a.started_at, a.attempt_id", (printer_id, exclude)):
            d = dict(r)
            d["outcome"] = json.loads(d["outcome"]) if d["outcome"] else None
            dt = _parse(d["started_at"])
            d["started_epoch"] = dt.timestamp() if dt else None
            out.append(d)
        return out

    def _fold(self, db: sqlite3.Connection, into_id: str, fragment_ids: list[str], why: str) -> None:
        """Record that each fragment is an earlier piece of `into_id`. Anything already folded INTO a fragment
        follows it, so a print restarted five times is one record and not a chain of five."""
        at = now_iso()
        for f in fragment_ids:
            if f == into_id:
                continue
            db.execute("UPDATE attempt_folds SET into_id=? WHERE into_id=?", (into_id, f))
            db.execute("INSERT OR REPLACE INTO attempt_folds(fragment_id,into_id,folded_at,why) VALUES(?,?,?,?)",
                       (f, into_id, at, why))

    def continue_print(self, attempt_id: str | None, identity: dict[str, Any] | None, *, file: str | None,
                       layer: int | None, now_epoch: float, legacy_starts: tuple[float, ...] = (),
                       print_s: float | None = None) -> list[str]:
        """`attempt_id` was just opened for a print that may already have a record. Fold the earlier pieces of the
        SAME print into it and return their ids (empty when this is genuinely a new print). Never raises.

        With an identity from the printer: every earlier piece carrying the same `printer_job_id` is this print.
        A piece from BEFORE this feature has no id, and is this print only when it began inside the printer's own
        span for the job (after the printer started it, after the previous job ended) AND a recording of the same
        file started at the same instant (`legacy_starts`): the printer ran one job at a time, so that is proof.
        With NO identity: `print_identity.fallback_continues`, which is deliberately stricter, and which also
        wants `print_s` -- the printer's print clock on THIS tick -- because a clock that has gone backwards
        since the earlier piece was last seen means a new print, not a continuation of that piece.
        In every case an earlier piece that ended on a real outcome (success / failed / cancelled) is NOT a
        fragment: it finished."""
        if attempt_id is None:
            return []
        with self._lock:
            try:
                db = self._conn()
                row = self._row(db, attempt_id)
                if row is None:
                    return []
                mine = _parse(row["started_at"])
                mine_epoch = mine.timestamp() if mine else now_epoch
                key = (identity or {}).get("key")
                open_ = lambda c: c["outcome"] in (None, "unknown")        # noqa: E731
                chosen: list[dict[str, Any]] = []
                heads = [c for c in self._heads(db, row["printer_id"], attempt_id)
                         if open_(c) and c["started_epoch"] is not None and c["started_epoch"] <= mine_epoch]
                if key:
                    start = (identity or {}).get("started_epoch")
                    prev_end = (identity or {}).get("prev_end_epoch")
                    lo = None if start is None else max(start - START_SKEW_S, prev_end or float("-inf"))
                    for c in heads:
                        if c["printer_job_id"] == key:
                            chosen.append(c)
                        elif (not c["printer_job_id"] and lo is not None and c["started_epoch"] >= lo
                              and any(abs(c["started_epoch"] - t) <= SAME_TICK_S for t in legacy_starts)):
                            chosen.append(c)
                else:
                    for c in reversed(heads):          # the most recent piece only
                        if fallback_continues({**c, "last_seen_epoch": c["last_seen_epoch"]}, file=file or "",
                                              layer=layer, now_epoch=now_epoch, print_s=print_s):
                            chosen.append(c)
                            break
                if not chosen:
                    return []
                ids = [c["attempt_id"] for c in chosen]
                # WAS IT A HUB RESTART? Only if some earlier piece was left behind by a previous run of the hub. This
                # used to say "continued after a hub restart" for every fold, which is false whenever the hub never
                # stopped: the SV08's 31 h print was folded three times by a hub that was running throughout (fold
                # rows 02:10:20Z and 03:28:07Z; the hub's only restarts that day were at 00:36Z and 06:16Z). In that
                # case the hub itself ended a piece on a reading of the printer (which reading is not recorded) and
                # opened the next one a tick later, and the printer's id (or file) says it was the same print.
                restarted = any(c["attempt_id"] not in self._opened_here for c in chosen)
                ident = f"printer job {key}" if key else "same file, seen within gap"
                if restarted:
                    why = f"continued after a hub restart ({ident})"
                else:
                    why = (f"continued without a hub restart: the hub kept running, ended the earlier piece itself on "
                           f"a reading of the printer, then found the same print again ({ident})")
                with db:
                    self._fold(db, attempt_id, ids, why)
                    # The hub was away from the last moment it saw the print alive to now. Visible, not a boundary.
                    seen = [c["last_seen_epoch"] for c in chosen if c.get("last_seen_epoch") is not None]
                    away_from = max(seen) if seen else None
                    if away_from is not None and away_from <= mine_epoch:
                        if restarted:
                            db.execute("INSERT INTO attempt_events(attempt_id,kind,at_epoch,end_epoch,detail) "
                                       "VALUES(?,?,?,?,?)", (attempt_id, "hub_restart", away_from, mine_epoch,
                                                             json.dumps({"note": "the hub was not watching"})))
                        else:
                            # NOT a `hub_restart`: counting it as one tells the customer this Mac is unstable
                            # when it is not. Its own kind, so `restarts` stays a count of real restarts.
                            db.execute("INSERT INTO attempt_events(attempt_id,kind,at_epoch,end_epoch,detail) "
                                       "VALUES(?,?,?,?,?)", (attempt_id, "record_split", away_from, mine_epoch,
                                                             json.dumps({"note": "the hub was running; it closed "
                                                                         "and reopened this record"})))
                    # the record BEGAN where its earliest piece began: that piece's account of whether the hub
                    # watched the start is the record's, not this later piece's.
                    first = chosen[0]
                    obs = self._observed_of(db, first, identity)
                    db.execute("INSERT INTO attempt_print(attempt_id,observed_from) VALUES(?,?) "
                               "ON CONFLICT(attempt_id) DO UPDATE SET observed_from=excluded.observed_from",
                               (attempt_id, obs))
                return ids
            except (LedgerError, sqlite3.Error, OSError, ValueError, KeyError) as e:
                self._fail(e, "continue_print")
                return []

    def print_origin(self, printer_id: str, *, file: str | None, layer: int | None, now_epoch: float) -> float | None:
        """WHEN THE PRINT RUNNING NOW REALLY BEGAN, for a printer that reports no start time and no job id (the Bambu
        A1), or None when this hub run holds nothing earlier than what it saw itself. Read-only; never raises.

        Such a printer's start lives only in the driver's memory, so every hub restart reset it and a 15 h print read
        as 1 h old. The ledger outlives the restart. Two cases:

        * THE HUB HAS OPENED AN ATTEMPT THIS RUN: `continue_print` already decided, with `fallback_continues`, whether
          earlier pieces are this print and folded them. The origin is the earliest start among them; no folds means
          the hub judged it a new print, and this says None rather than second-guess it.
        * NOT YET (a status read before the recorder's first tick): apply the same `fallback_continues` rule to the
          newest piece a previous run left open, so the answer does not change when the tick lands.

        Same file, not ended on a state the printer reported, seen within PRINT_GAP_S, layer not gone backwards. A
        different file, a layer that fell, or a piece that really ended is NEVER bound: a new print."""
        with self._lock:
            try:
                db = self._conn()
                live = self._live.get(printer_id)
                if live:
                    rows = db.execute("SELECT a.started_at FROM attempt_folds f JOIN attempts a "
                                      "ON a.attempt_id=f.fragment_id WHERE f.into_id=?", (live,)).fetchall()
                    starts = [d.timestamp() for d in (_parse(r[0]) for r in rows) if d]
                    return min(starts) if starts else None
                heads = [c for c in self._heads(db, printer_id, "")
                         if c["outcome"] in (None, "unknown") and c["started_epoch"] is not None]
                for c in reversed(heads):
                    if fallback_continues(c, file=file or "", layer=layer, now_epoch=now_epoch):
                        rows = db.execute("SELECT a.started_at FROM attempt_folds f JOIN attempts a "
                                          "ON a.attempt_id=f.fragment_id WHERE f.into_id=?",
                                          (c["attempt_id"],)).fetchall()
                        starts = [d.timestamp() for d in (_parse(r[0]) for r in rows) if d]
                        return min([c["started_epoch"], *starts])
                    break          # only the newest piece can be this print, exactly as in `continue_print`
                return None
            except (LedgerError, sqlite3.Error, OSError, ValueError, KeyError) as e:
                self._fail(e, "print_origin")
                return None

    def _observed_of(self, db: sqlite3.Connection, piece: dict[str, Any], identity: dict[str, Any] | None) -> str | None:
        """Did the hub watch the START of the print whose earliest piece is `piece`? Its own note when it has one;
        otherwise (a piece from before this feature) provable only from the printer's start time."""
        if piece.get("observed_from"):
            return piece["observed_from"]
        r = db.execute("SELECT observed_from FROM attempt_print WHERE attempt_id=?", (piece["attempt_id"],)).fetchone()
        if r and r[0]:
            return r[0]
        start = (identity or {}).get("started_epoch")
        if start is not None and piece.get("started_epoch") is not None:
            return "start" if 0 <= piece["started_epoch"] - start <= START_SEEN_S else "mid_print"
        return None

    def plan_job_span(self, printer_id: str, *, key: str, file: str, start_epoch: float, end_epoch: float | None,
                      prev_end_epoch: float | None, other_spans: tuple[tuple[float, float], ...] = (),
                      legacy_starts: tuple[float, ...] = ()) -> dict[str, Any]:
        """For the RECONCILER: which existing attempts are provably pieces of one printer job? Read-only.

        A piece qualifies when its start lies inside the job's span (after the printer started it and after the
        previous job ended, and not inside any OTHER job's span) AND a recording of the same file started at that
        same instant. All but the last must be unfinished (outcome none / unknown): a middle piece that claims
        `success` contradicts the printer, so the whole job is left alone and reported. Returns
        {"pieces": [ids oldest..newest], "survivor": id|None, "left": [{"id", "why"}...], "conflict": str|None}."""
        lo = max(start_epoch - START_SKEW_S, prev_end_epoch or float("-inf"))
        hi = end_epoch if end_epoch is not None else float("inf")
        pieces: list[dict[str, Any]] = []
        left: list[dict[str, Any]] = []
        with self._lock:
            db = self._conn()
            for c in self._heads(db, printer_id, ""):
                t = c["started_epoch"]
                if t is None or not (lo <= t <= hi):
                    continue
                if c["printer_job_id"] and c["printer_job_id"] != key:
                    left.append({"id": c["attempt_id"], "why": f"already belongs to {c['printer_job_id']}"})
                elif any(a <= t <= b for a, b in other_spans):
                    left.append({"id": c["attempt_id"], "why": "starts inside another printer job's span"})
                elif not c["printer_job_id"] and not any(abs(t - x) <= SAME_TICK_S for x in legacy_starts):
                    left.append({"id": c["attempt_id"], "why": f"no recording of {file!r} started with it, so its file is unproven"})
                else:
                    pieces.append(c)
        conflict = None
        if any(not (c["outcome"] in (None, "unknown")) for c in pieces[:-1]):
            conflict = "a piece before the last one has a real outcome; the printer says one job, the ledger says otherwise"
        return {"pieces": [c["attempt_id"] for c in pieces], "survivor": pieces[-1]["attempt_id"] if pieces else None,
                "first_started_epoch": pieces[0]["started_epoch"] if pieces else None,
                "left": left, "conflict": conflict}

    def apply_job_span(self, printer_id: str, plan: dict[str, Any], *, key: str, file: str, start_epoch: float,
                       why: str, print_s: float | None = None) -> bool:
        """Carry out `plan_job_span`: stamp the printer's id on the survivor and fold the earlier pieces into it.
        One transaction. Appends and mutates side tables only; no `attempts` row is touched."""
        if plan.get("conflict") or not plan.get("survivor"):
            return False
        pieces = plan["pieces"]
        survivor, earlier = plan["survivor"], pieces[:-1]
        first = plan.get("first_started_epoch")
        obs = None if first is None else ("start" if 0 <= first - start_epoch <= START_SEEN_S else "mid_print")
        with self._lock:
            try:
                db = self._conn()
                with db:
                    db.execute("INSERT INTO attempt_print(attempt_id,printer_job_id,printer_file,observed_from,"
                               "printer_start_epoch) VALUES(?,?,?,?,?) ON CONFLICT(attempt_id) DO UPDATE SET "
                               "printer_job_id=excluded.printer_job_id, printer_file=excluded.printer_file, "
                               "observed_from=excluded.observed_from, "
                               "printer_start_epoch=excluded.printer_start_epoch",
                               (survivor, key, file, obs, start_epoch))
                    for e in earlier:
                        db.execute("INSERT INTO attempt_print(attempt_id,printer_job_id,printer_file) VALUES(?,?,?) "
                                   "ON CONFLICT(attempt_id) DO UPDATE SET printer_job_id=excluded.printer_job_id, "
                                   "printer_file=excluded.printer_file", (e, key, file))
                    self._fold(db, survivor, earlier, why)
                    # The restarts the old hub never noticed: between one piece's end and the next piece's start.
                    # Marked `reconciled` so an undo removes exactly these and nothing the live hub wrote.
                    for prev, nxt in zip(pieces, pieces[1:]):
                        e = db.execute("SELECT value FROM attempt_facts WHERE attempt_id=? AND field='ended_at'",
                                       (prev,)).fetchone()
                        n = db.execute("SELECT started_at FROM attempts WHERE attempt_id=?", (nxt,)).fetchone()
                        a0, b0 = (_parse(json.loads(e[0])) if e else None), (_parse(n[0]) if n else None)
                        if a0 and b0 and a0 <= b0:
                            db.execute("INSERT INTO attempt_events(attempt_id,kind,at_epoch,end_epoch,detail) "
                                       "VALUES(?,?,?,?,?)", (survivor, "hub_restart", a0.timestamp(), b0.timestamp(),
                                                             json.dumps({"reconciled": True, "note": "found afterwards: "
                                                                         "from the earlier record's end to the next one's start"})))
                    if print_s is not None:
                        db.execute("INSERT OR IGNORE INTO attempt_time(attempt_id,print_s) VALUES(?,?)",
                                   (survivor, print_s))
                return True
            except (LedgerError, sqlite3.Error, OSError) as e:
                self._fail(e, "apply_job_span")
                return False

    def plan_outcome_recovery(self, printer_id: str, *, key: str, start_epoch: float, end_epoch: float,
                              prev_end_epoch: float | None,
                              other_spans: tuple[tuple[float, float], ...] = ()) -> list[str]:
        """For the RECONCILER: which attempts were RUNNING inside this printer job, and still have no end
        recorded? Read-only. Returns their ids, oldest first.

        PROVING THE FILE AND PROVING THE OUTCOME ARE DIFFERENT QUESTIONS, and conflating them stranded 21 of the
        user's prints. `plan_job_span` needs a camera recording of the same file before it will MERGE two records,
        and it is right to: a wrong merge puts two prints in one row of someone's real history and is worse than a
        leftover fragment. But the OUTCOME needs no such proof. A Moonraker printer runs one job at a time, so an
        attempt that began after this job started, before it ended, and inside no other job's span was watching
        THIS job, whatever the hub believed the file was called. The printer's verdict for that job is therefore
        its verdict too -- and that holds even when no camera was running, which is exactly the case where the hub
        knows least and the printer is needed most.

        Left alone, deliberately: an attempt that already carries an `end_state` (something already knows how
        it ended; this is not here to overrule it), one claiming a real outcome (it finished properly), and one
        carrying a DIFFERENT printer's job id (it belongs to another print)."""
        lo = max(start_epoch - START_SKEW_S, prev_end_epoch or float("-inf"))
        out: list[str] = []
        with self._lock:
            for c in self._heads(self._conn(), printer_id, ""):
                t = c["started_epoch"]
                if t is None or not (lo <= t <= end_epoch):
                    continue
                # `in REPORTED_ENDS`, not merely truthy. The old `note_end_state(live, st)` wrote the printer's raw
                # state, so "offline" / "printing" / "idle" sit in this column on 47 of the user's rows -- none of which
                # is a verdict. Treating them as one would skip exactly the prints lost to the offline bug, which are the
                # prints this recovery exists for.
                if c["end_state"] in REPORTED_ENDS or c["outcome"] not in (None, "unknown"):
                    continue
                if c["printer_job_id"] and c["printer_job_id"] != key:
                    continue
                if any(a <= t <= b for a, b in other_spans):
                    continue
                out.append(c["attempt_id"])
        return out

    def record_reconciled_outcome(self, attempt_ids: list[str], end_state: str) -> int:
        """Write a verdict the PRINTER gave us after the fact: `end_state` plus `outcome_source` "reconciled".

        Nothing append-only is touched. The `outcome` fact stays exactly as it was written -- "unknown", which
        is the true record of what the hub knew at the time and may not be rewritten -- and the printer's own
        word for how the print ended goes beside it in the mutable side table, where `_assemble` reads it back.
        That is the designed route for a fact learned late, and it is why the side table exists.

        Reversible, with ONE stated exception: `clear_reconciled_outcome` sets `end_state` back to NULL, so an
        attempt that carried a LEGACY non-verdict value ("offline" / "printing" / "idle") does not get that
        value back. Nothing is lost by it -- such a value is not a verdict, and since this change the read side
        reports it as no end either way -- but the undo restores the MEANING, not the exact bytes, and saying
        otherwise would be a comment asserting something the code does not do."""
        if end_state not in REPORTED_ENDS:
            raise ValueError(f"end_state must be one of {REPORTED_ENDS}, not {end_state!r}")
        n = 0
        with self._lock:
            try:
                db = self._conn()
                with db:
                    for aid in attempt_ids:
                        # `rowcount`, not one-per-id: the WHERE below silently declines to overwrite a verdict
                        # that is already recorded, and a count that included those would report having
                        # recovered prints it deliberately left alone.
                        # The WHERE protects a REAL verdict only, for the same reason as the planner above: a
                        # legacy "offline" / "printing" / "idle" in this column is not a verdict and must not
                        # be allowed to block the printer's actual answer.
                        n += db.execute(
                            "INSERT INTO attempt_print(attempt_id,end_state,outcome_source) VALUES(?,?,'reconciled') "
                            "ON CONFLICT(attempt_id) DO UPDATE SET end_state=excluded.end_state, "
                            f"outcome_source='reconciled' WHERE attempt_print.end_state IS NULL "
                            f"OR attempt_print.end_state NOT IN ({','.join('?' * len(REPORTED_ENDS))})",
                            (aid, end_state, *REPORTED_ENDS)).rowcount
            except (LedgerError, sqlite3.Error, OSError) as e:
                self._fail(e, "record_reconciled_outcome")
                return 0
        return n

    def clear_reconciled_outcome(self, attempt_ids: list[str]) -> int:
        """Undo `record_reconciled_outcome`: only rows it wrote (`outcome_source` == "reconciled") are cleared,
        so nothing the live hub recorded for itself can be removed by an undo. `end_state` goes to NULL rather
        than to whatever was there before -- see the exception noted on `record_reconciled_outcome`."""
        n = 0
        with self._lock:
            db = self._conn()
            with db:
                for aid in attempt_ids:
                    n += db.execute("UPDATE attempt_print SET end_state=NULL, outcome_source=NULL "
                                    "WHERE attempt_id=? AND outcome_source='reconciled'", (aid,)).rowcount
        return n

    def unfold(self, fragment_ids: list[str]) -> int:
        """Undo folds: each fragment is its own record again. Used to reverse a reconciliation."""
        n = 0
        with self._lock:
            db = self._conn()
            with db:
                for f in fragment_ids:
                    n += db.execute("DELETE FROM attempt_folds WHERE fragment_id=?", (f,)).rowcount
        return n

    # ---- writing: user-initiated (raises LedgerError so the caller can say so) -------------------------------
    def _head(self, db: sqlite3.Connection, attempt_id: str) -> sqlite3.Row:
        row = self._row(db, attempt_id)
        if row is None:
            raise KeyError(attempt_id)
        if db.execute("SELECT 1 FROM attempts WHERE supersedes=?", (attempt_id,)).fetchone():
            raise ValueError("that attempt has already been corrected; correct the newer one")
        return row

    def supersede(self, attempt_id: str, **fields: Any) -> str:
        """A correction: a NEW row carrying `supersedes=attempt_id` and the old state with `fields` applied.
        The original row is untouched. Raises KeyError (no such attempt), ValueError (bad field/value, or the
        attempt was already corrected) or LedgerError (storage). `materials=[...]` replaces the material list."""
        materials = fields.pop("materials", None)
        replace_materials = materials is not None
        bt = fields.pop("blessed_tuple", None)
        bad = set(fields) - set(IDENTITY_FIELDS) - set(FACT_FIELDS)
        if bad or (bt and set(bt) - set(BLESSED_KEYS)):
            raise ValueError(f"unknown field(s): {', '.join(sorted(bad)) or 'blessed_tuple key'}")
        for k, v in (bt or {}).items():
            fields[k] = v
        _check_source(fields.get("source"))
        _check_facts(fields)
        with self._lock:
            db = self._conn()
            try:
                with db:
                    old = self._head(db, attempt_id)
                    new_id = new_ulid()
                    cols = {k: old[k] for k in IDENTITY_FIELDS + ("printer_id", "bed_mesh_sha256", "bed_mesh_status")}
                    cols.update({k: v for k, v in fields.items() if k in IDENTITY_FIELDS})
                    cols.update({"attempt_id": new_id, "supersedes": attempt_id, "created_at": now_iso()})
                    db.execute(f"INSERT INTO attempts({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
                               list(cols.values()))
                    facts = self._facts(db, attempt_id)
                    facts.update({k: v for k, v in fields.items() if k in FACT_FIELDS})
                    _check_facts(facts)
                    self._insert_facts(db, new_id, facts, now_iso())
                    if replace_materials:
                        self._insert_materials(db, new_id, materials)
                    else:
                        self._insert_materials(db, new_id, self._assemble(db, old, False)["materials"])
                    for t, c in (("commands", "at,action,args,approval_card_id,state_before,result"),
                                 ("eta_predictions", "at,predicted_finish,method"),
                                 ("interventions", "at,kind")):
                        db.execute(f"INSERT INTO {t}(attempt_id,{c}) SELECT ?,{c} FROM {t} WHERE attempt_id=? ORDER BY id",
                                   (new_id, attempt_id))
                for p, a in list(self._live.items()):
                    if a == attempt_id:
                        self._live[p] = new_id
                return new_id
            except sqlite3.Error as e:
                self._fail(e, "supersede")
                raise LedgerError(str(e)) from e

    def set_usable_objects(self, attempt_id: str, usable: int, attempted: int) -> str:
        """The one human-supplied field. First answer is recorded in place; a changed answer is a correction
        (supersede). Returns the id of the row now holding the answer. KeyError / ValueError / LedgerError as
        `supersede`."""
        if not _is_int(attempted) or attempted < 1:
            raise ValueError("attempted must be a whole number, 1 or more")
        _check_facts({"usable_objects": usable, "attempted_objects": attempted})
        if usable is None:
            raise ValueError("usable is required")
        with self._lock:
            db = self._conn()
            try:
                with db:
                    self._head(db, attempt_id)
                    f = self._facts(db, attempt_id)
                    if f["usable_objects"] is None and f["attempted_objects"] is None:
                        self._insert_facts(db, attempt_id, {"usable_objects": usable, "attempted_objects": attempted},
                                           now_iso())
                        return attempt_id
            except sqlite3.Error as e:
                self._fail(e, "set_usable_objects")
                raise LedgerError(str(e)) from e
        return self.supersede(attempt_id, usable_objects=usable, attempted_objects=attempted)

    # ---- customer deletion (the only DELETE in this module) --------------------------------------------------------
    def _chain(self, db: sqlite3.Connection, attempt_id: str) -> set[str]:
        seen, todo = set(), [attempt_id]
        while todo:
            a = todo.pop()
            if a in seen:
                continue
            seen.add(a)
            r = db.execute("SELECT supersedes FROM attempts WHERE attempt_id=?", (a,)).fetchone()
            if r and r[0]:
                todo.append(r[0])
            todo += [x[0] for x in db.execute("SELECT attempt_id FROM attempts WHERE supersedes=?", (a,))]
        return seen

    def _delete(self, db: sqlite3.Connection, ids: set[str]) -> None:
        db.execute("UPDATE ledger_control SET deleting=1")
        try:
            for i in ids:
                for t in ("attempt_facts", "materials", "commands", "eta_predictions", "interventions",
                          "attempt_print", "attempt_events", "attempt_time", "attempt_settings", "attempts"):
                    db.execute(f"DELETE FROM {t} WHERE attempt_id=?", (i,))
                db.execute("DELETE FROM attempt_folds WHERE fragment_id=? OR into_id=?", (i, i))
            db.execute("DELETE FROM settings_blobs WHERE settings_sha256 NOT IN "
                       "(SELECT settings_sha256 FROM attempts WHERE settings_sha256 IS NOT NULL) AND settings_sha256 NOT IN "
                       "(SELECT settings_sha256 FROM attempt_settings WHERE settings_sha256 IS NOT NULL)")
            db.execute("DELETE FROM bed_mesh_blobs WHERE bed_mesh_sha256 NOT IN "
                       "(SELECT bed_mesh_sha256 FROM attempts WHERE bed_mesh_sha256 IS NOT NULL)")
        finally:
            db.execute("UPDATE ledger_control SET deleting=0")

    def delete_attempt(self, attempt_id: str) -> int:
        """The customer deletes an attempt, with every version of it (the whole supersede chain). Returns rows
        of `attempts` removed. This degrades print memory; the caller should say so."""
        with self._lock:
            db = self._conn()
            try:
                with db:
                    ids = self._chain(db, attempt_id)
                    if self._row(db, attempt_id) is None:
                        return 0
                    # the earlier pieces of a print are part of it: deleting the print deletes them too
                    for i in list(ids):
                        for (f,) in db.execute("SELECT fragment_id FROM attempt_folds WHERE into_id=?", (i,)).fetchall():
                            ids |= self._chain(db, f)
                    self._delete(db, ids)
                for p, a in list(self._live.items()):
                    if a in ids:
                        del self._live[p]
                return len(ids)
            except sqlite3.Error as e:
                self._fail(e, "delete_attempt")
                raise LedgerError(str(e)) from e

    def delete_all(self) -> int:
        with self._lock:
            db = self._conn()
            try:
                with db:
                    ids = {r[0] for r in db.execute("SELECT attempt_id FROM attempts")}
                    self._delete(db, ids)
                self._live.clear()
                return len(ids)
            except sqlite3.Error as e:
                self._fail(e, "delete_all")
                raise LedgerError(str(e)) from e

    # ---- reads ----------------------------------------------------------------------------------------------------------
    def attempt(self, attempt_id: str, eta: str = "all") -> dict[str, Any] | None:
        with self._lock:
            db = self._conn()
            row = self._row(db, attempt_id)
            return self._assemble(db, row, eta=eta) if row else None

    def settings_blob(self, settings_sha256: str) -> dict[str, Any] | None:
        with self._lock:
            r = self._conn().execute("SELECT blob FROM settings_blobs WHERE settings_sha256=?",
                                     (settings_sha256,)).fetchone()
            return json.loads(r[0]) if r else None

    def bed_mesh_for(self, attempt_id: str) -> dict[str, Any] | None:
        """The bed mesh recorded for one print: None if no such attempt, else
        {"attempt_id", "status", "mesh"} where `mesh` is the driver's dict only when status == "captured"."""
        with self._lock:
            db = self._conn()
            row = self._row(db, attempt_id)
            if row is None:
                return None
            status = row["bed_mesh_status"] or "not_recorded"
            mesh = None
            if status == "captured" and row["bed_mesh_sha256"]:
                r = db.execute("SELECT blob FROM bed_mesh_blobs WHERE bed_mesh_sha256=?",
                               (row["bed_mesh_sha256"],)).fetchone()
                mesh = json.loads(r[0]) if r else None
                if mesh is None:
                    status = "failed"      # the row says captured but the blob is gone: say so, never draw a blank
            return {"attempt_id": attempt_id, "status": status, "mesh": mesh}

    def attempts(self, printer_id: str | None = None, limit: int = 50, include_superseded: bool = False,
                 eta: str = "all", before: str | None = None) -> list[dict[str, Any]]:
        """Newest first. By default only the CURRENT version of each attempt (a corrected row is hidden behind
        its correction, but still exists and is reachable by id). `eta`: see `_assemble`.

        `before` PAGES: only attempts stored after that attempt id in the order this query walks (its own start, then
        its id, newest first), so passing the last id of one page gives the next. Raises KeyError for an id the
        ledger does not hold. A folded print is listed at its first piece's start but walked at its own, so on a
        list mixing printers a page's last row is not always the one the walk ended on; one printer's list (what
        every client asks for) has no other print between the pieces of one print."""
        q, args = "SELECT * FROM attempts WHERE 1=1", []
        if printer_id:
            q += " AND printer_id=?"
            args.append(printer_id)
        if not include_superseded:
            q += " AND attempt_id NOT IN (SELECT supersedes FROM attempts WHERE supersedes IS NOT NULL)"
        q += " AND attempt_id NOT IN (SELECT fragment_id FROM attempt_folds)"      # an earlier piece of a print
        with self._lock:
            db = self._conn()
            if before:
                cur = self._row(db, before)
                if cur is None:
                    raise KeyError(before)
                q += " AND (started_at < ? OR (started_at = ? AND attempt_id < ?))"
                args += [cur["started_at"], cur["started_at"], cur["attempt_id"]]
            q += " ORDER BY started_at DESC, attempt_id DESC LIMIT ?"
            args.append(max(1, int(limit)))
            out = [self._assemble(db, r, eta=eta) for r in db.execute(q, args).fetchall()]
        out.sort(key=lambda a: (a["started_at"], a["attempt_id"]), reverse=True)   # a folded print starts EARLIER
        return out

    def printed_files(self, limit: int = 500) -> list[tuple[str, str]]:
        """`(printer_file, when)` for every attempt that named a file, newest first. Read-only.

        `when` is the attempt's `ended_at` when it has one and its `started_at` otherwise: a print still running
        HAS been printed, and "when did I last print this" means the run, not its end.

        This is the ONLY fact any attempt on this host records about WHICH file it printed: `model_ref` and `gcode_sha256` are both NULL on every attempt here (162 of 162;
        109 of 109 so the pattern holds as the ledger grows), so the file name is all there is. `last_printed.attribute` turns these rows into an answer per file; the
        matching is kept out of here so it can be tested without a database.

        Superseded rows and folded fragments are excluded, exactly as `attempts` excludes them, so one print
        counts once. `ended_at` lives in `attempt_facts` as JSON and is decoded here.
        """
        q = ("SELECT p.printer_file AS file, a.started_at AS started,"
             " (SELECT value FROM attempt_facts f WHERE f.attempt_id=a.attempt_id AND f.field='ended_at') AS ended"
             " FROM attempts a JOIN attempt_print p ON p.attempt_id=a.attempt_id"
             " WHERE p.printer_file IS NOT NULL AND p.printer_file!=''"
             " AND a.attempt_id NOT IN (SELECT supersedes FROM attempts WHERE supersedes IS NOT NULL)"
             " AND a.attempt_id NOT IN (SELECT fragment_id FROM attempt_folds)"
             " ORDER BY a.started_at DESC, a.attempt_id DESC LIMIT ?")
        out: list[tuple[str, str]] = []
        with self._lock:
            db = self._conn()
            for r in db.execute(q, (max(1, int(limit)),)).fetchall():
                when = r["started"]
                if r["ended"]:
                    try:
                        when = json.loads(r["ended"]) or when
                    except ValueError:
                        pass            # a damaged fact is not a reason to drop the print; the start is still true
                if when:
                    out.append((str(r["file"]), str(when)))
        return out

    def print_records(self, limit: int = 500) -> list[dict[str, Any]]:
        """One dict per attempt that named a file, newest first: what a file list needs to say HOW a print went.

        ``{file, when, printer_id, model, end_state, outcome, last_layer, failed_at_layer}``. Read-only, and the
        same attempts ``printed_files`` returns (superseded rows and folded fragments excluded).

        THE PRINTER'S OWN END STATE IS CARRIED NEXT TO THE ATTRIBUTED OUTCOME ON PURPOSE. Measured on this host: of 182
        attempts the recorded ``outcome`` is ``unknown`` on 139, and 41 of those are ``end_state='offline'`` (the hub
        lost the printer; nobody knows how it ended) and 8 are ``cancelled``. The end state is the better evidence where
        it exists: ``complete`` is ``success`` 27 of 27, ``error`` is ``failed`` 4 of 4. ``file_verdict.classify_print``
        decides what each combination means; this method only reads. ``failed_at_layer`` is carried too. It was written
        by nothing until the recorder began passing it for a printer-reported error (0 rows before then), so for older
        prints ``last_layer`` -- the last layer the hub SAW -- is what a "stopped at layer N" sentence has to use, and
        it is not more exact than that.
        """
        q = ("SELECT p.printer_file AS file, a.started_at AS started, a.printer_id AS printer_id, a.model AS model,"
             " p.end_state AS end_state, p.last_layer AS last_layer,"
             " (SELECT value FROM attempt_facts f WHERE f.attempt_id=a.attempt_id AND f.field='ended_at') AS ended,"
             " (SELECT value FROM attempt_facts f WHERE f.attempt_id=a.attempt_id AND f.field='outcome') AS outcome,"
             " (SELECT value FROM attempt_facts f WHERE f.attempt_id=a.attempt_id AND f.field='failed_at_layer') AS fl"
             " FROM attempts a JOIN attempt_print p ON p.attempt_id=a.attempt_id"
             " WHERE p.printer_file IS NOT NULL AND p.printer_file!=''"
             " AND a.attempt_id NOT IN (SELECT supersedes FROM attempts WHERE supersedes IS NOT NULL)"
             " AND a.attempt_id NOT IN (SELECT fragment_id FROM attempt_folds)"
             " ORDER BY a.started_at DESC, a.attempt_id DESC LIMIT ?")

        def decoded(raw: Any) -> Any:
            if raw is None or raw == "":
                return None
            try:
                return json.loads(raw)
            except ValueError:
                return None                 # a damaged fact reads as "not known", never as a value

        out: list[dict[str, Any]] = []
        with self._lock:
            db = self._conn()
            for r in db.execute(q, (max(1, int(limit)),)).fetchall():
                when = decoded(r["ended"]) or r["started"]
                if not when:
                    continue
                out.append({"file": str(r["file"]), "when": str(when), "printer_id": r["printer_id"],
                            "model": r["model"], "end_state": r["end_state"], "outcome": decoded(r["outcome"]),
                            "last_layer": r["last_layer"], "failed_at_layer": decoded(r["fl"])})
        return out

    def memory_for(self, model_ref: str | None = None, gcode_sha256: str | None = None,
                   printer_model: str | None = None) -> list[dict[str, Any]]:
        """Finished attempts of this model (by public `model_ref` or exact `gcode_sha256`), optionally on one
        printer model: what print memory is built from. Unknown outcomes ARE returned, labelled as such."""
        if not model_ref and not gcode_sha256:
            raise ValueError("model_ref or gcode_sha256 is required")
        conds, args = [], []
        for col, v in (("model_ref", model_ref), ("gcode_sha256", gcode_sha256), ("model", printer_model)):
            if v:
                conds.append(f"{col}=?")
                args.append(v)
        q = ("SELECT * FROM attempts WHERE " + " AND ".join(conds) +
             " AND attempt_id NOT IN (SELECT supersedes FROM attempts WHERE supersedes IS NOT NULL)"
             " AND attempt_id NOT IN (SELECT fragment_id FROM attempt_folds)"
             " AND attempt_id IN (SELECT attempt_id FROM attempt_facts WHERE field='outcome')"
             " ORDER BY started_at DESC, attempt_id DESC")
        keep = ("attempt_id", "started_at", "printer_id", "brand", "model", "variant", "firmware_version",
                "nozzle_diameter", "nozzle_type", "nozzle_status", "settings_sha256", "gcode_sha256", "model_ref", "blessed_tuple",
                "materials", "outcome", "usable_objects", "attempted_objects", "failure_class",
                "failed_at_layer", "interventions")
        with self._lock:
            db = self._conn()
            return [{k: a[k] for k in keep} for a in
                    (self._assemble(db, r, False) for r in db.execute(q, args).fetchall())]

    def metrics(self, printer_id: str | None = None) -> dict[str, Any]:
        """The three north-star numbers, with every exclusion shown (spec 3.2, 3.4). Only the current version of
        each attempt is looked at, and only finished ones. An attempt with no human answer for usable objects is
        NOT counted as a success and NOT counted as zero: it is excluded and reported."""
        rows = self.attempts(printer_id, limit=10 ** 9)
        finished = [a for a in rows if a["outcome"] is not None]
        in_progress = len(rows) - len(finished)
        counted = [a for a in finished if a["usable_objects"] is not None and a["attempted_objects"] is not None]
        unanswered = [a for a in finished if a not in counted]
        excluded_unknown = [a for a in unanswered if a["outcome"] == "unknown"]
        usable = sum(a["usable_objects"] for a in counted)
        attempted = sum(a["attempted_objects"] for a in counted)
        good = [a for a in counted if a["usable_objects"] > 0]
        errs: list[float] = []
        for a in finished:
            end = _parse(a["ended_at"]) if a["ended_at"] else None
            if a["outcome"] not in ("success", "partial") or end is None:
                continue
            e = [abs((_parse(p["predicted_finish"]) - end).total_seconds()) for p in a["eta_predictions"]
                 if _parse(p["predicted_finish"]) is not None]
            if e:
                errs.append(sum(e) / len(e))
        return {
            "printer_id": printer_id,
            "attempts_finished": len(finished), "in_progress": in_progress,
            "counted": len(counted),
            "excluded_unknown": len(excluded_unknown),
            "excluded_unanswered": len(unanswered) - len(excluded_unknown),
            "usable_objects": usable, "attempted_objects": attempted,
            "usable_per_attempted_object": round(usable / attempted, 4) if attempted else None,
            "usable_per_attempt": round(usable / len(counted), 4) if counted else None,
            "interventions_per_successful_object": (
                round(sum(a["interventions"] for a in good) / sum(a["usable_objects"] for a in good), 4)
                if good else None),
            "eta_error": {"counted": len(errs),
                          "mean_abs_error_s": round(sum(errs) / len(errs), 1) if errs else None},
            "note": "Attempts without a human answer for usable objects are excluded, not counted as successes.",
        }

    def health(self) -> dict[str, Any]:
        """For GET /v1/health. `writable` is checked live; `attempts` is None when the file cannot be read."""
        with self._lock:
            try:
                db = self._conn()
                db.execute("BEGIN IMMEDIATE")
                db.execute("ROLLBACK")
                n = db.execute("SELECT COUNT(*) FROM attempts").fetchone()[0]
                return {"writable": True, "attempts": n, "failed_writes": self.failed_writes,
                        "last_error": self.last_error}
            except (LedgerError, sqlite3.Error, OSError) as e:
                try:
                    if self._db is not None and self._db.in_transaction:
                        self._db.rollback()
                except sqlite3.Error:
                    pass
                return {"writable": False, "attempts": None, "failed_writes": self.failed_writes,
                        "last_error": self.last_error or f"{type(e).__name__}: {e}"}
