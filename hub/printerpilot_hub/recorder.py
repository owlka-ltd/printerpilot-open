"""Camera recorder (read-only: it sends nothing to any printer).

Contract: 1 frame / 5 s per camera while printing, 1 fps for 60 s after a pause / error / state change,
SQLite index, frames under ~/.local/share/printerpilot/recordings/.

SIZE:
  * COMPACTION (compactor.py): a print that ended more than 3 days ago has its frames turned into one HEVC video
    (video.py), about 10x smaller. Frames within 60 s of a problem flag (the red ticks that are not plain state
    changes), and the first and last frame, stay as full-quality JPEGs. The index keeps one row per frame, so every
    reader -- the timeline, "First problem", "Jump to layer", the rewind, the end-of-print photo -- is unchanged; a
    frame that now lives in the video is decoded on request (`frame_bytes`).
  * THE CAP (`apply_cap`): all recordings together stay under 25 GB (PRINTERPILOT_RECORDINGS_CAP_GB). Over it, whole
    prints go oldest first; never a print still recording and never a printer's newest print. A printer's three most
    recent prints are first cut down to their problem frames before they are deleted outright.
  * THE FREE-DISK FLOOR, unchanged, is the second brake: below it the recorder prunes oldest-first before every write, and
    stops writing (deleting nothing) when pruning cannot help. Record until free space drops below 10 GB.

The old age rule (72 h OR the last 20 prints, then delete) is RETIRED: it deleted prints that compaction now keeps small, and
the cap is the size limit the user chose.
"""
from __future__ import annotations

import asyncio
import io
import logging
import os
import shutil
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable

from . import hostos, paths
from . import gcode_settings
from .drivers.base import PrinterOffline, Unsupported
from .ledger import Ledger
from .models import ACTIVE_STATES, iso
from . import pause_reason, print_name, thumbnails
from .overview import span_words
from .print_identity import (PRINT_GAP_S, REPORTED_ENDS, SAME_TICK_S, START_SEEN_S, START_SKEW_S,
                             print_boundary)

log = logging.getLogger("printerpilot.recorder")

GB = 1024 ** 3
# Below this the recorder stops writing frames, so it is the point at which watching a print quietly becomes not
# watching a print. He set the number; it was not ours to round up for safety. Nothing ever pinned 12 -- every
# test passes its own value -- which is why the drift survived two corrections and was found by an audit rather
# than by a failure.
DEFAULT_MIN_FREE_BYTES = 10 * GB
DEFAULT_CAP_BYTES = 25 * GB      # . PRINTERPILOT_RECORDINGS_CAP_GB overrides it.
CAP_EVERY_S = 300                # how often the recorder loop checks the cap
CAP_KEEP_PROBLEMS_OF = 3         # a printer's newest N prints are cut to their problem frames before being deleted
PROBLEM_WINDOW_MS = 60_000       # frames within this of a problem flag are kept full quality
NEAREST_FRAME_MS = 30_000        # a frame request is answered by the nearest frame within this
FRAME_INTERVAL_S = 5.0
BURST_INTERVAL_S = 1.0
BURST_DURATION_S = 60.0
THUMB_MAX_PX = 240
MESH_CAPTURE_TIMEOUT_S = 5.0     # a bed-mesh read at print start may not hold the recorder longer than this
SETTINGS_RETRYABLE = ("pending", "ambiguous")   # reasons a LATER tick may still read the settings
SETTINGS_MAX_READS = 3          # REAL reads of the printer's file after the open-time one, per attempt. Then the reason stands.
SETTINGS_RETRY_GAP_S = 30.0     # between two real reads; a `pending` answer costs no I/O and is asked every tick
SETTINGS_WAIT_MAX_S = 1800.0    # a print that never gets past preparing stops being waited for
TITLE_FETCH_TIMEOUT_S = 90.0     # the whole download of the job's 3MF from the printer (print_name.py)
TITLE_MAX_TRIES = 3              # reads of the job file per recording; then the title stays unknown
TITLE_RETRY_GAP_S = 120.0
SETTINGS_CAPTURE_TIMEOUT_S = 5.0   # nor may the read of the sliced file's config block (one ~190 KB range request)

# One PRINT is often several recording segments: the hub closes every open recording when it restarts
# (end_orphans, outcome "unknown") and the next tick opens a fresh one seconds later; a printer dropping
# offline briefly does the same. A person sees one print, so the read side stitches them back together.
# Segments belong to one print when they are the same printer and file, the earlier one did NOT end on a
# state the printer reported (complete / cancelled / error: that is a real end, so what follows is a new
# run), and the gap is short. Measured roll gaps are 14-58 s; 15 minutes covers a slow restart or a
# network blip while a reprint of the same file after a real stop is nearly always later than that AND
# already separated by the state rule. Grouping never touches a recording: it is computed at read time.
# (PRINT_GAP_S and REPORTED_ENDS now live in print_identity.py, next to the rule that shares them, and are
# re-exported here because other code and tests import them from this module.)
#
# When the PRINTER gave the print an id (print_identity.py) the gap and state rules are not consulted at all: the same id
# is one print however long the gap, and two different ids are two prints however short it. HOW LONG A RESTARTED HUB HOLDS
# A PREVIOUS RUN'S OPEN RECORDS BEFORE CALLING THEM ORPHANS. Startup used to write outcome "unknown" onto every open record
# BEFORE the first look at any printer, which is an outcome invented from no evidence -- the thing the tick path forbids.
# Now a record the last run left open is HELD, and each printer's first sight decides it: still printing it (the existing
# fold carries on as one record), reports it ended (finish it from that), or is online and not printing (nobody saw it
# end). Only a printer that stays unreachable falls to this clock, and then it is the honest `unknown`/`not_observed`. 30
# minutes: well past a Klipper restart (~1-2 min), a printer power cycle with a Wi-Fi rejoin (~5), a router reboot (~10)
# and a Bambu firmware install (~15), and twice PRINT_GAP_S. Holding is cheap -- the record reads "in progress" and its
# frames are not pruned -- whereas a false `unknown` costs the user the print's outcome. Expiry is not final either: a
# print the printer later identifies by its own job id still folds into the closed record at any gap, and the reconciler
# can still ask the printer.
ORPHAN_GRACE_S = 30 * 60
IDENT_RETRIES = 8          # tries to learn the printer's id for a print that has just started

# WHICH NOTIFICATION THE "HOW WAS IT?" ASK RIDES ON. It is NOT a new kind of notification: it is the print-finished
# notification with an answerable prompt attached. That matters for one specific reason -- `HubState.push_allowed` lets an
# UNKNOWN event name through (it fails towards telling him), so a new name like "print_feedback" would be a push the user has
# no switch for, and the prompt is the most likely thing he would want to switch off. Riding the existing events means his
# existing notification preferences already govern it, and he gets ONE buzz per print instead of two. Keyed on the PRINTER's
# own end state, for the same reason the ask itself is: an unattributed cancel has an `outcome` of "unknown", and keying on
# that would announce a cancel as a completion.
#
# CHECKED: this is the ONLY caller of these events anywhere. `print_complete` appears on hub-live solely as a preference NAME
# in state.py, and the APNs sender on `notify/push-sender` has no caller of `send()` at all. So riding these events
# duplicates nothing today. Whoever later adds a plain "your print finished" push must send ONE notification for a print, not
# a second one beside this -- the collapse id here is the print key, so reusing it is the easy way to get that right.
#
# WHO CHECKS THE CUSTOMER'S SWITCH: the SENDER does, not this module. `PushSender.send` asks
# `state.push_allowed(event)` before it builds anything and returns an empty list if the answer is no (checked
# against that branch's source). So nothing here needs to consult the preferences, and nothing here may assume a
# queued push was delivered -- `_send_ask_pushes` deliberately claims nothing about delivery.
PUSH_EVENT = {"complete": "print_complete", "error": "print_error", "cancelled": "print_cancelled"}
IDENT_RETRY_S = 15.0       # ...at least this far apart
# --- SUPERVISION. The recording loop once stopped for seven hours and said nothing. ---------------
SOURCES_TIMEOUT_S = 30.0       # reading every printer's status for one pass
PRINTER_DEADLINE_S = 90.0      # one printer's whole pass (identity, mesh, ledger, capture); a legitimate one takes seconds
TICK_DEADLINE_S = 240.0        # the whole pass: the backstop under the two above
SNAPSHOT_TIMEOUT_S = 20.0      # one camera picture. A camera that answers nothing must not hold the other printers
WATCH_EVERY_S = 15.0           # how often the watchdog looks
LOOP_STALL_S = 180.0           # no pass has FINISHED for this long: the loop is stuck or dead
FRAME_SILENCE_S = 180.0        # a print is live and no picture has been saved for this long (the contract is one per 5 s)
RESTART_BACKOFF_S = (1.0, 2.0, 5.0, 15.0, 30.0, 60.0)
HEALTHY_RUN_S = 300.0          # a loop that stayed up this long starts its backoff over
RECORDING_ALERT_ID = "recording-stopped"
# SELF-REPAIR BEFORE COMPLAINT. A camera that has gone quiet is first something the hub fixes. The "needs you" card is
# only for a camera the hub has genuinely tried to bring back and could not: this many restarts of it, with none
# producing a picture. If a driver cannot report attempts at all, the old behaviour stands (it cannot heal, so say so
# at once).
RECOVERY_ATTEMPTS_BEFORE_ASKING = 3
RECOVERY_GIVE_UP_FACTOR = 4    # never wait past this many silences for attempts that are not happening
# ONE ALERT PER OUTAGE, NOT ONE EVERY FEW MINUTES. The H3C's camera stopped answering at 08:30 and he was pushed at 08:43 and 08:50
# and so on: a stray picture got through now and then, or the printer itself dropped off the network for a moment, and either one
# ended the episode, so three minutes later the same dead camera was a "new" outage. Once the alert stands it now stays standing
# until pictures have genuinely FLOWED again for RECOVERED_AFTER_S (no gap longer than FLOWING_GAP_S inside that window), or the
# print is over, or the kill switch stops recording on purpose. A printer the hub cannot see holds the alert as it is: a blip says
# nothing about the camera.
RECOVERED_AFTER_S = 300.0
FLOWING_GAP_S = 60.0
IDENT_TIMEOUT_S = 5.0      # a read of the printer's history may not hold the recorder longer than this
PRESENCE_EVERY_S = 30.0    # how often a live print is noted as alive (what the no-identity fallback reasons from)

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  job_id TEXT PRIMARY KEY, printer_id TEXT NOT NULL, camera_id TEXT, file TEXT,
  started_at TEXT NOT NULL, ended_at TEXT, outcome TEXT);
CREATE TABLE IF NOT EXISTS frames (
  id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL, at_ms INTEGER NOT NULL,
  layer INTEGER, state TEXT, path TEXT NOT NULL, thumb_path TEXT, bytes INTEGER NOT NULL,
  UNIQUE(job_id, at_ms));
CREATE INDEX IF NOT EXISTS frames_at ON frames(at_ms);
CREATE TABLE IF NOT EXISTS flags (
  id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL, at_ms INTEGER NOT NULL,
  layer INTEGER, kind TEXT NOT NULL, text TEXT);
-- The model's real title for a recording whose file name is only slicer settings (print_name.py). Keyed by the
-- RECORDING, never by file name: eleven different prints share "0.2mm layer, 2 walls, 15% infill.3mf". `title` is NULL
-- while unknown; `tries` counts reads so a file that cannot be read is not asked for for ever.
CREATE TABLE IF NOT EXISTS print_titles (
  job_id TEXT PRIMARY KEY, title TEXT, tries INTEGER NOT NULL DEFAULT 0);
-- One row per recording the compactor has dealt with (compactor.py). state: 'done' (its frames with a `vidx` live in
-- `video`), 'skipped' (nothing worth encoding), 'failed' (JPEGs untouched; retried until `tries` runs out), 'stripped'
-- (the cap cut it to its problem frames; never compacted again). `bytes` is the video's size, counted against the cap.
CREATE TABLE IF NOT EXISTS compaction (
  job_id TEXT PRIMARY KEY, state TEXT NOT NULL, video TEXT, bytes INTEGER NOT NULL DEFAULT 0,
  frames INTEGER NOT NULL DEFAULT 0, replaced_bytes INTEGER NOT NULL DEFAULT 0, tries INTEGER NOT NULL DEFAULT 0,
  last_error TEXT, at TEXT);
"""


def is_problem(kind: str | None, text: str | None) -> bool:
    """A flag the app shows as a problem: everything that is not a plain state change (PlaybackModel.firstProblem), and
    a print that ENDED in error, which is written as a state flag but is the biggest problem of all."""
    return (kind or "") != "state" or (text or "").startswith("print ended: error")


def keep_frame_ids(frames: list[tuple[int, int]], flags: list[tuple[int, str | None, str | None]],
                   *, first_and_last: bool = True) -> set[int]:
    """Which frames stay full-quality JPEGs: those within PROBLEM_WINDOW_MS of a problem flag, plus the first and the
    last. `frames` is (id, at_ms) in time order; `flags` is (at_ms, kind, text). Pure."""
    keep: set[int] = set()
    if not frames:
        return keep
    if first_and_last:
        keep |= {frames[0][0], frames[-1][0]}
    marks = sorted(at for at, kind, text in flags if is_problem(kind, text))
    if marks:
        import bisect
        for fid, at in frames:
            i = bisect.bisect_left(marks, at - PROBLEM_WINDOW_MS)
            if i < len(marks) and marks[i] <= at + PROBLEM_WINDOW_MS:
                keep.add(fid)
    return keep


def disk_free_bytes(path: Path) -> int:
    probe = path
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    return shutil.disk_usage(probe).free


def _ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


def _iso_ms(ms: int) -> str:
    return iso(datetime.fromtimestamp(ms / 1000, timezone.utc))


def parse_at(value: str) -> int:
    """Accept ISO-8601 UTC, or epoch seconds / milliseconds, return epoch ms."""
    v = value.strip()
    if v.isdigit():
        n = int(v)
        return n if n > 10_000_000_000 else n * 1000
    return _ms(datetime.fromisoformat(v.replace("Z", "+00:00")))


def _parse_iso(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


#: The alert families that are the PRINTER speaking about the print itself: Klipper's `print_stats.message`
#: (`print-message`, `print-error`), Bambu's `print_error` (`print-error-<code>`) and its health messages (`hms-<id>`).
#: Nothing the hub works out for itself belongs here.
PRINTER_WORDS_PREFIXES = ("print-message", "print-error", "hms-")
PRINTER_WORDS_MAX = 2


def new_printer_words(alerts: Any, previous_ids: Any) -> tuple[str | None, list[str]]:
    """(the printer's own words that are NEW since the previous tick, every such alert id now showing).

    NEW matters: a message that was already on the screen before the print paused (a stale `print_stats.message`,
    a health notice from yesterday) says nothing about THIS pause, and attributing it would invent a cause. With no
    previous tick the caller passes nothing on, for the same reason. Verbatim; never summarised or re-worded."""
    before = set(previous_ids or ())
    now_ids: list[str] = []
    fresh: list[str] = []
    for a in alerts or []:
        if not isinstance(a, dict) or not str(a.get("id", "")).startswith(PRINTER_WORDS_PREFIXES):
            continue
        now_ids.append(a["id"])
        text = str(a.get("text") or "").strip()
        if a["id"] not in before and text and text not in fresh:
            fresh.append(text)
    return ("; ".join(fresh[:PRINTER_WORDS_MAX]) or None), now_ids


def group_prints(segments: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    """Fold recording segments (rows from list_recordings, one printer) into prints, newest first.

    `state` is what the LAST segment ended on, and only what was observed: "in_progress" while the last
    segment is still open, a state the printer reported ("complete" / "cancelled" / "error"), or
    "not_recorded" when the hub never saw the print end. Earlier segments' "unknown" is just the roll."""
    groups: list[list[dict[str, Any]]] = []
    for seg in sorted(segments, key=lambda r: r["started_at"]):
        prev = groups[-1][-1] if groups else None
        if prev is not None and prev.get("printer_job_id") and seg.get("printer_job_id"):
            same = prev["printer_job_id"] == seg["printer_job_id"]      # the printer's own word, both ways
        else:
            same = (prev is not None and prev["file"] == seg["file"] and prev["ended_at"]
                    and prev["outcome"] not in REPORTED_ENDS
                    and (_parse_iso(seg["started_at"]) - _parse_iso(prev["ended_at"])).total_seconds() <= PRINT_GAP_S)
        if same:
            groups[-1].append(seg)
        else:
            groups.append([seg])
    out = []
    for g in groups:
        first, last = g[0], g[-1]
        end = last["ended_at"]
        state = ("in_progress" if end is None else last["outcome"] if last["outcome"] in REPORTED_ENDS
                 else "not_recorded")
        stop = _parse_iso(end) if end else now
        title = next((x["title"] for x in g if x.get("title")), None)
        dname, ddetail = print_name.display(first["file"], title)
        out.append({
            "print_id": first["job_id"], "file": first["file"], "started_at": first["started_at"],
            # What to CALL it (print_name.py): a settings-only file name becomes the model's title, or "Unnamed model".
            "display_name": dname, "display_detail": ddetail,
            # The one place a client asks for "a picture of this print"; see print_picture.py.
            "picture_url": f"/v1/prints/{first['job_id']}/picture",
            "printer_job_id": next((x["printer_job_id"] for x in g if x.get("printer_job_id")), None),
            "observed_from": first.get("observed_from") or "not_recorded",
            "ended_at": end, "duration_s": max(0, round((stop - _parse_iso(first["started_at"])).total_seconds())),
            "state": state, "frames": sum(s["frames"] for s in g), "has_video": any(s["has_video"] for s in g),
            "flags": sorted((f for s in g for f in s["flags"]), key=lambda f: f["at"]),
            "segments": [{"job_id": s["job_id"], "started_at": s["started_at"], "ended_at": s["ended_at"],
                          "frames": s["frames"], "outcome": s["outcome"]} for s in g]})
    return out[::-1]


def thin(rows: list[Any], limit: int | None) -> list[Any]:
    """At most `limit` of `rows`, evenly spaced by position, first and last always kept. Pure. `None`/<2 means no cap."""
    n = len(rows)
    if limit is None or limit < 2 or n <= limit:
        return rows
    return [rows[round(i * (n - 1) / (limit - 1))] for i in range(limit)]


def make_thumb(jpeg: bytes) -> bytes | None:
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(jpeg))
        im.thumbnail((THUMB_MAX_PX, THUMB_MAX_PX))
        out = io.BytesIO()
        im.convert("RGB").save(out, "JPEG", quality=60)
        return out.getvalue()
    except Exception:
        return None


class RecordingStore:
    def __init__(self, root: Path | None = None, db_path: Path | None = None, *,
                 min_free_bytes: int = DEFAULT_MIN_FREE_BYTES,
                 free_fn: Callable[[], int] | None = None, cap_bytes: int = DEFAULT_CAP_BYTES,
                 decoder: Any = None):
        self.root = root or paths.recordings_dir()
        self.cap_bytes = cap_bytes
        self._decoder = decoder          # video.Decoder, made on first use: importing PyObjC costs nothing until needed
        self.busy_jobs: set[str] = set()  # recordings the compactor is encoding right now; the cap leaves them alone
        self.capped_prints = 0            # whole prints the cap has deleted since start
        self.cap_short: str | None = None  # why the cap could not be met, when it could not
        self.foreign_bytes = 0            # bytes of rows whose files were outside our root (never counted as freed)
        self.foreign_skipped = 0          # paths outside our own root that a prune refused to touch
        self._foreign_warned = False
        self.db_path = db_path or paths.recorder_db_path()
        self.min_free = min_free_bytes
        self._free_fn = free_fn or (lambda: disk_free_bytes(self.root))
        self._lock = threading.RLock()
        self.root.mkdir(parents=True, exist_ok=True)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self.db_path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(SCHEMA)
        # Jobs recorded before the printer's own id was captured lack these. ADD COLUMN keeps every row; NULL is
        # "not recorded", never a claim either way.
        have = {r[1] for r in self._db.execute("PRAGMA table_info(jobs)")}
        for col in ("printer_job_id", "observed_from"):
            if col not in have:
                self._db.execute(f"ALTER TABLE jobs ADD COLUMN {col} TEXT")
        # `vidx`: NULL = the frame is the JPEG at `path`; a number = it is frame `vidx` of its recording's compacted
        # video (compaction.video). A compacted row keeps its `path` only until its JPEG is deleted, then holds ''.
        if "vidx" not in {r[1] for r in self._db.execute("PRAGMA table_info(frames)")}:
            self._db.execute("ALTER TABLE frames ADD COLUMN vidx INTEGER")
        self._db.commit()
        self.writing = True
        self.pruned_frames = 0

    # ---- jobs / flags --------------------------------------------------------------------
    def start_job(self, printer_id: str, camera_id: str | None, file: str, started: datetime, *,
                  printer_job_id: str | None = None, observed_from: str | None = None) -> str:
        job_id = f"{printer_id}-{started.astimezone(timezone.utc):%Y%m%dT%H%M%S}"
        with self._lock:
            self._db.execute("INSERT OR IGNORE INTO jobs(job_id,printer_id,camera_id,file,started_at,printer_job_id,"
                             "observed_from) VALUES(?,?,?,?,?,?,?)",
                             (job_id, printer_id, camera_id, file, iso(started), printer_job_id, observed_from))
            self._db.commit()
        return job_id

    def reopen_job(self, printer_id: str, printer_job_id: str) -> str | None:
        """The hub restarted mid-print and the printer says this is the SAME print: carry on the recording that
        was open for it instead of starting a second. Only a recording that did not end on a state the printer
        reported can be reopened (the hub's own orphan-closing writes `unknown`, which is not an end). Returns its
        job id, or None when there is none."""
        with self._lock:
            r = self._db.execute(
                "SELECT job_id FROM jobs WHERE printer_id=? AND printer_job_id=? "
                "AND (outcome IS NULL OR outcome='unknown') ORDER BY started_at DESC LIMIT 1",
                (printer_id, printer_job_id)).fetchone()
            if r is None:
                return None
            self._db.execute("UPDATE jobs SET ended_at=NULL, outcome=NULL WHERE job_id=?", (r[0],))
            self._db.commit()
            return r[0]

    def legacy_jobs_in_span(self, printer_id: str, file: str, lo_epoch: float, hi_epoch: float | None) -> list[sqlite3.Row]:
        """Recordings of `file` on this printer, from before the printer's id was captured, that began inside a
        printer job's span. Read-only."""
        hi = float("inf") if hi_epoch is None else hi_epoch
        with self._lock:
            rows = self._db.execute("SELECT job_id, started_at, ended_at, outcome FROM jobs WHERE printer_id=? "
                                    "AND file=? AND printer_job_id IS NULL ORDER BY started_at",
                                    (printer_id, file)).fetchall()
        return [r for r in rows if lo_epoch <= _parse_iso(r["started_at"]).timestamp() <= hi]

    def stamp_jobs(self, job_ids: list[str], printer_job_id: str, observed_first: str | None) -> int:
        """Give recordings the printer's id. Adds a fact to rows; moves no frame and loses nothing, so
        `group_prints` then reads them as one print. `observed_first` goes on the earliest."""
        n = 0
        with self._lock:
            for i, j in enumerate(job_ids):
                n += self._db.execute("UPDATE jobs SET printer_job_id=? WHERE job_id=? AND printer_job_id IS NULL",
                                      (printer_job_id, j)).rowcount
                if i == 0 and observed_first:
                    self._db.execute("UPDATE jobs SET observed_from=COALESCE(observed_from,?) WHERE job_id=?",
                                     (observed_first, j))
            self._db.commit()
        return n

    def end_job(self, job_id: str, outcome: str, ended: datetime) -> None:
        with self._lock:
            self._db.execute("UPDATE jobs SET ended_at=?, outcome=? WHERE job_id=?", (iso(ended), outcome, job_id))
            self._db.commit()

    def add_flag(self, job_id: str, at: datetime, layer: int | None, kind: str, text: str) -> None:
        with self._lock:
            self._db.execute("INSERT INTO flags(job_id,at_ms,layer,kind,text) VALUES(?,?,?,?,?)",
                             (job_id, _ms(at), layer, kind, text))
            self._db.commit()

    # ---- disk accounting -------------------------------------------------------------------
    def used_bytes(self) -> int:
        """Everything the recordings take: JPEG frames (a compacted frame counts 0) plus the compacted videos."""
        with self._lock:
            return (self._db.execute("SELECT COALESCE(SUM(bytes),0) FROM frames").fetchone()[0]
                    + self._db.execute("SELECT COALESCE(SUM(bytes),0) FROM compaction").fetchone()[0])

    def free_bytes(self) -> int:
        return self._free_fn()

    def stats(self) -> dict[str, Any]:
        with self._lock:
            done = self._db.execute("SELECT COUNT(*), COALESCE(SUM(replaced_bytes),0), COALESCE(SUM(bytes),0) "
                                    "FROM compaction WHERE state='done'").fetchone()
        out = {"writing": self.writing, "free_gb": round(self.free_bytes() / GB, 2),
               "used_gb": round(self.used_bytes() / GB, 3), "cap_gb": round(self.cap_bytes / GB, 2),
               "compacted_recordings": done[0], "compaction_saved_gb": round((done[1] - done[2]) / GB, 3),
               "capped_prints": self.capped_prints}
        if self.cap_short:
            out["cap_short"] = self.cap_short
        return out

    _NOT_ACTIVE = "job_id NOT IN (SELECT job_id FROM jobs WHERE ended_at IS NULL)"

    def prunable_bytes(self) -> int:
        """Bytes the recorder could free: frames and videos of jobs that are NOT the one currently recording."""
        with self._lock:
            return (self._db.execute(f"SELECT COALESCE(SUM(bytes),0) FROM frames WHERE {self._NOT_ACTIVE}").fetchone()[0]
                    + self._db.execute(f"SELECT COALESCE(SUM(bytes),0) FROM compaction WHERE {self._NOT_ACTIVE}"
                                       ).fetchone()[0])

    def _oldest(self, n: int = 25) -> list[sqlite3.Row]:
        """Oldest frames first. Frames of an active (still recording) job are never offered."""
        return self._db.execute(
            f"SELECT id,path,thumb_path,bytes,job_id FROM frames WHERE {self._NOT_ACTIVE} "
            "ORDER BY at_ms ASC, id ASC LIMIT ?", (n,)).fetchall()

    def end_orphans(self, now: datetime) -> int:
        """Close jobs left open by a crashed/killed hub, so their frames become prunable."""
        with self._lock:
            cur = self._db.execute("UPDATE jobs SET ended_at=?, outcome='unknown' WHERE ended_at IS NULL", (iso(now),))
            self._db.commit()
            return cur.rowcount

    # ---- the own-root guard ---------------------------------------------------------------------
    # THREAT MODEL: ACCIDENTS, not an adversary. A sandbox hub started from a COPY of the live data directory; its
    # recorder database still held absolute paths into the LIVE recordings folder, and its (smaller) size cap then
    # deleted 4.1 GB of real camera frames there. So no pruner, compactor or cap path may delete a file whose
    # resolved path is not inside THIS store's own recordings root (a symlink pointing out resolves outside, and is
    # refused too). A row that points outside is skipped, warned about once, and its bytes are not freed.
    def _is_own(self, p: Any, *, strictly_inside: bool = False) -> bool:
        try:
            root = Path(self.root).resolve()
            rp = Path(p).resolve()
        except (OSError, RuntimeError, ValueError):
            return False
        if rp == root:
            return not strictly_inside
        return root in rp.parents

    def _note_foreign(self, p: Any) -> None:
        self.foreign_skipped += 1
        if not self._foreign_warned:
            self._foreign_warned = True
            log.warning("recordings: %s is outside this hub's own recordings folder %s (a copied database?); NOT "
                        "touching it, and not counting it as freed. Further such paths are skipped silently.",
                        p, self.root)

    def unlink_own(self, p: Any, *, missing_ok: bool = False) -> bool:
        """Delete `p` only if it lies inside this store's own root. True if it was ours (deleted or already gone),
        False if it was refused. Raises FileNotFoundError like unlink unless missing_ok."""
        if not self._is_own(p, strictly_inside=True):
            self._note_foreign(p)
            return False
        hostos.unlink(p, missing_ok=missing_ok) if missing_ok else hostos.unlink(p)
        return True

    def _rmdir_own(self, d: Any) -> None:
        if self._is_own(d, strictly_inside=True):
            os.rmdir(d)
        else:
            raise OSError("not our directory")

    def _delete_rows(self, rows: list[sqlite3.Row]) -> None:
        for r in rows:
            for p in (r["path"], r["thumb_path"]):
                if p:
                    try:
                        self.unlink_own(p)
                    except FileNotFoundError:
                        pass
            if r["path"] and not self._is_own(r["path"]):
                self.foreign_bytes += r["bytes"] or 0       # its row goes, its file stays: not freed
            self._db.execute("DELETE FROM frames WHERE id=?", (r["id"],))
        self._db.commit()
        self.pruned_frames += len(rows)
        jobs = {r["job_id"] for r in rows}
        self._drop_unused_videos(jobs)
        for d in {os.path.dirname(r["path"]) for r in rows if r["path"]} | self._job_dirs(jobs):
            try:                                               # drop per-job directories that are now empty
                self._rmdir_own(d)
                self._rmdir_own(os.path.dirname(d))                   # and the printer directory if that is empty too
            except OSError:
                pass

    def _job_dirs(self, job_ids: set[str]) -> set[str]:
        out = set()
        for jid in job_ids:
            r = self._db.execute("SELECT printer_id FROM jobs WHERE job_id=?", (jid,)).fetchone()
            if r is not None:
                out.add(str(self.root / r[0] / jid))
        return out

    def _drop_unused_videos(self, job_ids: set[str]) -> None:
        """A compacted video no frame row points at any more is deleted and stops counting against the cap."""
        for jid in job_ids:
            c = self._db.execute("SELECT video FROM compaction WHERE job_id=? AND video IS NOT NULL", (jid,)).fetchone()
            if c is None:
                continue
            if self._db.execute("SELECT 1 FROM frames WHERE job_id=? AND vidx IS NOT NULL LIMIT 1", (jid,)).fetchone():
                continue
            self._forget_video(c[0])
            self._db.execute("UPDATE compaction SET video=NULL, bytes=0 WHERE job_id=?", (jid,))
        self._db.commit()

    def _forget_video(self, path: str) -> None:
        if self._decoder is not None:
            self._decoder.forget(path)
        try:
            self.unlink_own(path)
        except FileNotFoundError:
            pass

    def prune_until(self, enough: Callable[[], bool]) -> bool:
        """Delete oldest frames, a batch at a time, until `enough()` or nothing is left."""
        with self._lock:
            while not enough():
                rows = self._oldest()
                if not rows:
                    return False
                self._delete_rows(rows)
            return True

    # ---- the cap ------------------------------------------------------------------------------
    def _job_sizes(self) -> dict[str, int]:
        sizes: dict[str, int] = {}
        for jid, b in self._db.execute("SELECT job_id, COALESCE(SUM(bytes),0) FROM frames GROUP BY job_id"):
            sizes[jid] = sizes.get(jid, 0) + b
        for jid, b in self._db.execute("SELECT job_id, bytes FROM compaction"):
            sizes[jid] = sizes.get(jid, 0) + (b or 0)
        return sizes

    def delete_job(self, job_id: str) -> int:
        """Delete one recording entirely: its frames, its video, its flags, its title, its plate pictures, its row and
        its directory. Returns the bytes it was counted as. Refuses (returns 0) for a recording that is still open."""
        with self._lock:
            r = self._db.execute("SELECT printer_id, ended_at FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            if r is None or r["ended_at"] is None:
                return 0
            size = self._job_sizes().get(job_id, 0)
            for f in self._db.execute("SELECT path, thumb_path, bytes FROM frames WHERE job_id=?", (job_id,)).fetchall():
                for p in (f[0], f[1]):
                    if p:
                        try:
                            self.unlink_own(p)
                        except FileNotFoundError:
                            pass
                if f[0] and not self._is_own(f[0]):
                    size -= f[2] or 0                       # not ours: nothing was freed
            c = self._db.execute("SELECT video, bytes FROM compaction WHERE job_id=?", (job_id,)).fetchone()
            if c is not None and c[0]:
                if not self._is_own(c[0]):
                    size -= c[1] or 0
                self._forget_video(c[0])
            size = max(size, 0)
            for table in ("frames", "flags", "print_titles", "compaction", "jobs"):
                self._db.execute(f"DELETE FROM {table} WHERE job_id=?", (job_id,))
            self._db.commit()
            for sz in ("small", "large"):
                hostos.unlink(self.root / "plates" / f"{job_id}.{sz}.img", missing_ok=True)
            hostos.rmtree(self.root / r["printer_id"] / job_id, ignore_errors=True)
            try:
                os.rmdir(self.root / r["printer_id"])
            except OSError:
                pass
            return size

    def strip_to_problems(self, job_id: str) -> int:
        """Cut one finished recording down to the frames within a minute of a problem flag, and its last frame (the
        end-of-print photo). Its video goes. Returns the bytes freed. It is never compacted again ('stripped')."""
        with self._lock:
            r = self._db.execute("SELECT ended_at FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            if r is None or r["ended_at"] is None:
                return 0
            before = self._job_sizes().get(job_id, 0)
            foreign_before = self.foreign_bytes
            frames = [(x[0], x[1]) for x in self._db.execute(
                "SELECT id, at_ms FROM frames WHERE job_id=? AND vidx IS NULL ORDER BY at_ms", (job_id,))]
            flags = [(x[0], x[1], x[2]) for x in self._db.execute(
                "SELECT at_ms, kind, text FROM flags WHERE job_id=?", (job_id,))]
            keep = keep_frame_ids(frames, flags, first_and_last=False)
            if frames:
                keep.add(frames[-1][0])
            doomed = [x for x in self._db.execute("SELECT id,path,thumb_path,bytes,job_id FROM frames WHERE job_id=?",
                                                  (job_id,)).fetchall() if x["id"] not in keep]
            for i in range(0, len(doomed), 500):
                self._delete_rows(doomed[i:i + 500])
            self._drop_unused_videos({job_id})
            self._db.execute("INSERT INTO compaction(job_id,state,at) VALUES(?,?,?) ON CONFLICT(job_id) DO UPDATE SET "
                             "state='stripped', video=NULL, bytes=0", (job_id, "stripped", iso(datetime.now(timezone.utc))))
            self._db.commit()
            return max(0, before - self._job_sizes().get(job_id, 0) - (self.foreign_bytes - foreign_before))

    def apply_cap(self, now: datetime | None = None) -> dict[str, int]:
        """Bring all recordings under `cap_bytes`. Whole PRINTS go (every recording segment of one print together),
        oldest first. Never touched: a print still recording, a printer's newest print, a recording the compactor is
        encoding. A printer's CAP_KEEP_PROBLEMS_OF newest prints go last, and are first cut to their problem frames.
        Returns what it did: {"deleted_prints", "stripped_prints", "freed_bytes"}."""
        out = {"deleted_prints": 0, "stripped_prints": 0, "freed_bytes": 0}
        with self._lock:
            used = self.used_bytes()
            if used <= self.cap_bytes:
                self.cap_short = None
                return out
            now = now or datetime.now(timezone.utc)
            sizes = self._job_sizes()
            open_jobs = {r[0] for r in self._db.execute("SELECT job_id FROM jobs WHERE ended_at IS NULL")}
            older: list[tuple[str, list[str]]] = []      # (started_at, segment job ids)
            recent: list[tuple[str, list[str]]] = []
            for (pid,) in self._db.execute("SELECT DISTINCT printer_id FROM jobs").fetchall():
                prints = self.list_prints(pid, now)                       # newest first
                for rank, pr in enumerate(prints):
                    segs = [sg["job_id"] for sg in pr["segments"]]
                    if rank == 0 or pr["state"] == "in_progress" or any(j in open_jobs or j in self.busy_jobs
                                                                         for j in segs):
                        continue                                          # the newest, the live, the being-encoded
                    (recent if rank < CAP_KEEP_PROBLEMS_OF else older).append((pr["started_at"], segs))
            older.sort()
            recent.sort()
            # 1. whole older prints, oldest first
            for _, segs in older:
                if used <= self.cap_bytes:
                    break
                for j in segs:
                    freed = self.delete_job(j)
                    used -= freed
                    out["freed_bytes"] += freed
                out["deleted_prints"] += 1
            # 2. the recent ones, cut to their problem frames
            for _, segs in recent:
                if used <= self.cap_bytes:
                    break
                if sum(sizes.get(j, 0) for j in segs) == 0:
                    continue
                for j in segs:
                    freed = self.strip_to_problems(j)
                    used -= freed
                    out["freed_bytes"] += freed
                out["stripped_prints"] += 1
            # 3. and only then the recent ones entirely
            for _, segs in recent:
                if used <= self.cap_bytes:
                    break
                for j in segs:
                    freed = self.delete_job(j)
                    used -= freed
                    out["freed_bytes"] += freed
                out["deleted_prints"] += 1
            self.capped_prints += out["deleted_prints"]
            self.cap_short = None if used <= self.cap_bytes else (
                f"recordings are {used / GB:.1f} GB, over the {self.cap_bytes / GB:.0f} GB cap, and what is left is "
                "each printer's newest or live print, which the cap never deletes")
            if out["deleted_prints"] or out["stripped_prints"]:
                log.info("recording cap %.1f GB: deleted %d prints, cut %d to their problem frames, freed %.2f GB",
                         self.cap_bytes / GB, out["deleted_prints"], out["stripped_prints"], out["freed_bytes"] / GB)
            return out

    # ---- compaction (driven by compactor.py) ---------------------------------------------------------
    def compaction_candidates(self, ended_before: datetime, max_tries: int) -> list[str]:
        """Finished recordings that ended before `ended_before` and have not been compacted, skipped, stripped, or
        failed `max_tries` times. Oldest first."""
        with self._lock:
            return [r[0] for r in self._db.execute(
                "SELECT j.job_id FROM jobs j LEFT JOIN compaction c ON c.job_id=j.job_id "
                "WHERE j.ended_at IS NOT NULL AND j.ended_at < ? AND (c.job_id IS NULL OR "
                "(c.state='failed' AND c.tries < ?)) ORDER BY j.started_at", (iso(ended_before), max_tries))]

    def compaction_plan(self, job_id: str) -> dict[str, Any] | None:
        """What compacting this recording would do: the frames to encode (time order, JPEG on disk) and how many stay
        full quality. None when the recording is open or gone."""
        with self._lock:
            j = self._db.execute("SELECT printer_id, ended_at FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            if j is None or j["ended_at"] is None:
                return None
            rows = self._db.execute("SELECT id, at_ms, path, bytes FROM frames WHERE job_id=? AND vidx IS NULL "
                                    "ORDER BY at_ms", (job_id,)).fetchall()
            flags = [(x[0], x[1], x[2]) for x in self._db.execute(
                "SELECT at_ms, kind, text FROM flags WHERE job_id=?", (job_id,))]
        keep = keep_frame_ids([(r["id"], r["at_ms"]) for r in rows], flags)
        encode = [{"id": r["id"], "at_ms": r["at_ms"], "path": r["path"], "bytes": r["bytes"]}
                  for r in rows if r["id"] not in keep and r["path"] and os.path.exists(r["path"])]
        return {"printer_id": j["printer_id"], "dir": str(self.root / j["printer_id"] / job_id),
                "encode": encode, "keep": len(keep)}

    def commit_compaction(self, job_id: str, video_path: str, video_bytes: int, mapping: list[tuple[int, int]],
                          replaced_bytes: int) -> bool:
        """Point frames at the video (frame id -> index in it), in ONE transaction, and count the video. Refuses (False)
        and changes nothing if the recording or any of those frames has changed since the plan. The JPEGs are deleted
        afterwards by `finish_compaction_deletes`, so a crash between the two leaves files, never a hole."""
        with self._lock:
            if not self._db.execute("SELECT 1 FROM jobs WHERE job_id=? AND ended_at IS NOT NULL", (job_id,)).fetchone():
                return False
            ids = [fid for fid, _ in mapping]
            n = 0
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                n += self._db.execute(f"SELECT COUNT(*) FROM frames WHERE job_id=? AND vidx IS NULL AND id IN "
                                      f"({','.join('?' * len(chunk))})", (job_id, *chunk)).fetchone()[0]
            if n != len(ids):
                return False
            try:
                self._db.executemany("UPDATE frames SET vidx=?, bytes=0 WHERE id=?", [(k, fid) for fid, k in mapping])
                self._db.execute(
                    "INSERT INTO compaction(job_id,state,video,bytes,frames,replaced_bytes,tries,at) "
                    "VALUES(?,?,?,?,?,?,0,?) ON CONFLICT(job_id) DO UPDATE SET state='done', video=excluded.video, "
                    "bytes=excluded.bytes, frames=excluded.frames, replaced_bytes=excluded.replaced_bytes, "
                    "last_error=NULL, at=excluded.at",
                    (job_id, "done", video_path, video_bytes, len(mapping), replaced_bytes,
                     iso(datetime.now(timezone.utc))))
                self._db.commit()
            except Exception:
                self._db.rollback()
                raise
            return True

    def finish_compaction_deletes(self, job_id: str | None = None) -> int:
        """Delete the JPEGs of frames that now live in a video. Resumable: it works from the index, so a hub that
        stopped half way finishes on its next pass. Returns files removed."""
        with self._lock:
            q = "SELECT id, path, thumb_path FROM frames WHERE vidx IS NOT NULL AND path != ''"
            rows = self._db.execute(q + (" AND job_id=?" if job_id else ""), (job_id,) if job_id else ()).fetchall()
            n = 0
            for i in range(0, len(rows), 500):
                for r in rows[i:i + 500]:
                    for p in (r["path"], r["thumb_path"]):
                        if p:
                            try:
                                if self.unlink_own(p):
                                    n += 1
                            except FileNotFoundError:
                                pass
                self._db.executemany("UPDATE frames SET path='', thumb_path=NULL WHERE id=?",
                                     [(r["id"],) for r in rows[i:i + 500]])
                self._db.commit()
            return n

    def note_compaction(self, job_id: str, state: str, error: str | None = None) -> None:
        """Record a recording that was 'skipped' (nothing to encode) or 'failed' (tries + 1; JPEGs untouched)."""
        with self._lock:
            self._db.execute(
                "INSERT INTO compaction(job_id,state,tries,last_error,at) VALUES(?,?,?,?,?) ON CONFLICT(job_id) DO UPDATE "
                "SET state=excluded.state, tries=compaction.tries+excluded.tries, last_error=excluded.last_error, "
                "at=excluded.at", (job_id, state, 1 if state == "failed" else 0, error, iso(datetime.now(timezone.utc))))
            self._db.commit()

    def compaction_state(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            r = self._db.execute("SELECT * FROM compaction WHERE job_id=?", (job_id,)).fetchone()
        return dict(r) if r else None

    def video_of(self, job_id: str) -> str | None:
        with self._lock:
            r = self._db.execute("SELECT video FROM compaction WHERE job_id=? AND state='done'", (job_id,)).fetchone()
        return r[0] if r and r[0] else None

    def decoder(self) -> Any:
        if self._decoder is None:
            from .video import Decoder
            self._decoder = Decoder()
        return self._decoder

    # ---- the write path ----------------------------------------------------------------------
    def write_frame(self, job_id: str, printer_id: str, at: datetime, layer: int | None, state: str,
                    jpeg: bytes) -> bool:
        """Write one frame, if the disk floor allows. Free space is measured BEFORE every write.

        Returns False (and sets `writing` False), deleting NOTHING, when pruning every finished recording
        still could not restore the floor. Frames of the print being recorded are never pruned.
        """
        need = len(jpeg) + THUMB_MAX_PX * THUMB_MAX_PX // 4  # frame + generous thumb allowance
        with self._lock:
            if self._free_fn() - need < self.min_free:
                # Under the floor. Only prune if pruning can actually get back above it; if the disk is
                # full of OTHER things, deleting recordings would lose them for nothing.
                if self._free_fn() + self.prunable_bytes() - need < self.min_free:
                    self.writing = False
                    log.warning("recorder stopped: free disk below %.1f GB floor and pruning cannot fix it",
                                self.min_free / GB)
                    return False
                if not self.prune_until(lambda: self._free_fn() - need >= self.min_free):
                    self.writing = False
                    return False
            self.writing = True
            at_ms = _ms(at)
            d = self.root / printer_id / job_id
            d.mkdir(parents=True, exist_ok=True)
            path = d / f"{at_ms}.jpg"
            tmp = d / f".{at_ms}.tmp"
            tmp.write_bytes(jpeg)
            hostos.replace(tmp, path)
            thumb = make_thumb(jpeg)
            tpath = None
            if thumb:
                tpath = d / f"{at_ms}.t.jpg"
                tpath.write_bytes(thumb)
            self._db.execute(
                "INSERT OR REPLACE INTO frames(job_id,at_ms,layer,state,path,thumb_path,bytes) VALUES(?,?,?,?,?,?,?)",
                (job_id, at_ms, layer, state, str(path), str(tpath) if tpath else None,
                 len(jpeg) + (len(thumb) if thumb else 0)))
            self._db.commit()
            return True

    # ---- reads for the API ---------------------------------------------------------------------
    def list_recordings(self, printer_id: str) -> list[dict[str, Any]]:
        with self._lock:
            jobs = self._db.execute("SELECT * FROM jobs WHERE printer_id=? ORDER BY started_at DESC",
                                    (printer_id,)).fetchall()
            out = []
            compacted = {r[0] for r in self._db.execute(
                "SELECT c.job_id FROM compaction c JOIN jobs j ON j.job_id=c.job_id WHERE c.state='done' AND j.printer_id=?",
                (printer_id,))}
            titles = {r[0]: r[1] for r in self._db.execute(
                "SELECT t.job_id, t.title FROM print_titles t JOIN jobs j ON j.job_id=t.job_id "
                "WHERE t.title IS NOT NULL AND j.printer_id=?", (printer_id,))}
            for j in jobs:
                n = self._db.execute("SELECT COUNT(*) FROM frames WHERE job_id=?", (j["job_id"],)).fetchone()[0]
                flags = self._db.execute("SELECT * FROM flags WHERE job_id=? ORDER BY at_ms", (j["job_id"],)).fetchall()
                out.append({"job_id": j["job_id"], "file": j["file"], "started_at": j["started_at"],
                            "title": titles.get(j["job_id"]),
                            "ended_at": j["ended_at"], "outcome": j["outcome"], "frames": n,
                            "printer_job_id": j["printer_job_id"], "observed_from": j["observed_from"],
                            # Still False when compacted: the video is the hub's storage, not something a client plays.
                            # Every frame is still asked for by time, exactly as before.
                            "has_video": False, "compacted": j["job_id"] in compacted,
                            "flags": [{"at": _iso_ms(f["at_ms"]), "layer": f["layer"], "kind": f["kind"],
                                       "text": f["text"]} for f in flags]})
            return out

    def list_prints(self, printer_id: str, now: datetime | None = None) -> list[dict[str, Any]]:
        return group_prints(self.list_recordings(printer_id), now or datetime.now(timezone.utc))

    def print_started(self, job_id: str) -> str | None:
        """When the PRINT this recording belongs to began, per the hub's own record: the earliest segment of the same printer
        job (a continuation after a blip or a hub restart shares its printer job id), else this recording's own start."""
        with self._lock:
            r = self._db.execute(
                "SELECT MIN(started_at) FROM jobs WHERE job_id=? OR (printer_job_id IS NOT NULL AND printer_job_id="
                "(SELECT printer_job_id FROM jobs WHERE job_id=?))", (job_id, job_id)).fetchone()
        return r[0] if r and r[0] else None

    def title_of(self, job_id: str) -> str | None:
        """The model title captured for this recording, or for another recording of the SAME print (same printer job
        id: a continuation after an offline blip or a hub restart finds the title an earlier segment read)."""
        with self._lock:
            r = self._db.execute(
                "SELECT t.title FROM print_titles t JOIN jobs j ON j.job_id=t.job_id WHERE t.title IS NOT NULL AND "
                "(t.job_id=? OR (j.printer_job_id IS NOT NULL AND j.printer_job_id="
                "(SELECT printer_job_id FROM jobs WHERE job_id=?))) ORDER BY j.started_at LIMIT 1",
                (job_id, job_id)).fetchone()
        return r[0] if r else None

    def last_end(self, printer_id: str) -> dict[str, Any] | None:
        """How this printer's most recent recording ended: `{"outcome", "started_at", "ended_at", "file", "job_id"}`, or None
        when it has none or it is still open (a print in progress). `outcome` is the printer's own word when it reported one
        ("complete" / "cancelled" / "error"), else "unknown" (the hub did not see it end). `started_at` is what lets the
        status route stop a finished job's elapsed time at its end (`Manager._stop_elapsed_at_end`). Read-only, one query."""
        with self._lock:
            r = self._db.execute("SELECT job_id, file, started_at, ended_at, outcome FROM jobs WHERE printer_id=? "
                                 "ORDER BY started_at DESC LIMIT 1", (printer_id,)).fetchone()
        if r is None or not r["ended_at"]:
            return None
        outcome = r["outcome"] if r["outcome"] in REPORTED_ENDS else "unknown"
        return {"outcome": outcome, "started_at": r["started_at"], "ended_at": r["ended_at"], "file": r["file"],
                "job_id": r["job_id"]}

    def save_plate(self, job_id: str, small: bytes | None, large: bytes | None) -> None:
        """Keep the plate picture read out of the job's 3MF (Metadata/plate_1.png) for this recording."""
        d = self.root / "plates"
        d.mkdir(parents=True, exist_ok=True)
        for size, data in (("small", small), ("large", large)):
            if data:
                (d / f"{job_id}.{size}.img").write_bytes(data)

    def plate_picture(self, job_ids: list[str], size: str) -> bytes | None:
        """The kept plate picture of the newest recording that has one, or None."""
        d = self.root / "plates"
        for jid in reversed(job_ids):
            for sz in ((size, "large", "small") if size == "small" else (size, "small")):
                try:
                    data = (d / f"{jid}.{sz}.img").read_bytes()
                except OSError:
                    continue
                if data:
                    return data
        return None

    def title_tries(self, job_id: str) -> int:
        with self._lock:
            r = self._db.execute("SELECT tries FROM print_titles WHERE job_id=?", (job_id,)).fetchone()
        return r[0] if r else 0

    def note_title_try(self, job_id: str, title: str | None = None, done: bool = False) -> None:
        """Count one read of the job file; with a title, keep it. ``done`` = the file WAS read (whether or not it
        carried a title), so it is never fetched again for this recording."""
        n = TITLE_MAX_TRIES if done else 1
        with self._lock:
            self._db.execute(
                "INSERT INTO print_titles(job_id,title,tries) VALUES(?,?,?) ON CONFLICT(job_id) DO UPDATE SET "
                "tries=CASE WHEN ? THEN ? ELSE tries+1 END, title=COALESCE(excluded.title, title)",
                (job_id, title, n, int(done), TITLE_MAX_TRIES))
            self._db.commit()

    def job_exists(self, job_id: str) -> bool:
        with self._lock:
            return self._db.execute("SELECT 1 FROM jobs WHERE job_id=?", (job_id,)).fetchone() is not None

    def index(self, job_id: str, frm: str | None = None, to: str | None = None,
              max_frames: int | None = None, limit: int | None = None) -> list[dict[str, Any]]:
        """The pictures of a recording, oldest first.

        `max_frames` thins the answer to at most that many, spread evenly over the whole span, ALWAYS keeping the first
        and last: a 14,377-frame print is a 3.3 MB answer, and a scrubber cannot show more than a few hundred. Without
        it the answer is every frame, exactly as before.

        `limit` returns only the FIRST that many (after `frm`), so a caller can walk a long recording in pages by asking
        again from the last `at` it received. It exists for the relay, which refuses any answer over about 1 MiB: at
        ~274 bytes sealed per entry a print of more than about 3,800 frames cannot be sent in one answer, and a 14,364
        frame print is 3.95 MB.
        """
        q, args = "SELECT at_ms,layer,state FROM frames WHERE job_id=?", [job_id]
        if frm:
            q += " AND at_ms>=?"
            args.append(parse_at(frm))
        if to:
            q += " AND at_ms<=?"
            args.append(parse_at(to))
        with self._lock:
            rows = self._db.execute(q + " ORDER BY at_ms", args).fetchall()
        rows = thin(rows, max_frames)
        if limit is not None and limit >= 1:
            rows = rows[:limit]
        return [{"at": _iso_ms(r["at_ms"]), "layer": r["layer"], "state": r["state"],
                 "thumb_url": f"/v1/recordings/{job_id}/thumb/{_iso_ms(r['at_ms'])}",
                 "frame_url": f"/v1/recordings/{job_id}/frame/{_iso_ms(r['at_ms'])}"} for r in rows]

    def frame_path(self, job_id: str, at: str, thumb: bool = False) -> Path | None:
        """Nearest frame to `at` (within 30 s), when that frame is a JPEG on disk. A frame that lives in a compacted
        video has no file of its own: use `frame_bytes`, which serves both."""
        target = parse_at(at)
        with self._lock:
            r = self._db.execute("SELECT path,thumb_path,at_ms FROM frames WHERE job_id=? "
                                 "ORDER BY ABS(at_ms-?) LIMIT 1", (job_id, target)).fetchone()
        if r is None or abs(r["at_ms"] - target) > NEAREST_FRAME_MS:
            return None
        p = r["thumb_path"] if thumb and r["thumb_path"] else r["path"]
        return Path(p) if p and Path(p).exists() else None

    def frame_bytes(self, job_id: str, at: str, thumb: bool = False) -> bytes | None:
        """The JPEG of the frame nearest `at` (within 30 s): read from disk, or decoded from the recording's compacted
        video. A thumbnail when `thumb`. None when there is no frame near that time or it cannot be read."""
        target = parse_at(at)
        with self._lock:
            r = self._db.execute(
                "SELECT f.path, f.thumb_path, f.at_ms, f.vidx, c.video FROM frames f LEFT JOIN compaction c "
                "ON c.job_id=f.job_id AND c.state='done' WHERE f.job_id=? ORDER BY ABS(f.at_ms-?) LIMIT 1",
                (job_id, target)).fetchone()
        if r is None or abs(r["at_ms"] - target) > NEAREST_FRAME_MS:
            return None
        p = r["thumb_path"] if thumb and r["thumb_path"] else r["path"]
        if p:                         # a JPEG on disk (including a compacted frame whose file is not deleted yet)
            try:
                return Path(p).read_bytes()
            except OSError:
                if r["vidx"] is None:
                    return None
        if r["vidx"] is None or not r["video"]:
            return None
        return self.decoder().frame(r["video"], r["vidx"], thumb)

    def last_frame_file(self, job_ids: list[str], thumb: bool) -> Path | None:
        """The newest picture on disk across these recordings (newest recording first), or ``None``.

        Used for "a picture of this print": the last frame of a print is the plate as it ended. A frame whose file
        has since been cleared to make room is skipped, so the answer is always something that can be served."""
        with self._lock:
            for jid in reversed(job_ids):
                for r in self._db.execute("SELECT path,thumb_path FROM frames WHERE job_id=? "
                                          "ORDER BY at_ms DESC LIMIT 5", (jid,)):
                    p = r["thumb_path"] if thumb and r["thumb_path"] else r["path"]
                    if p and Path(p).exists():
                        return Path(p)
        return None

    def last_frame_url(self, job_ids: list[str]) -> str | None:
        """URL of the newest frame still on disk across these recordings, or None (no frames, or all cleared)."""
        with self._lock:
            for jid in reversed(job_ids):
                for r in self._db.execute("SELECT path,at_ms FROM frames WHERE job_id=? ORDER BY at_ms DESC LIMIT 5", (jid,)):
                    if r["path"] and Path(r["path"]).exists():
                        return f"/v1/recordings/{jid}/frame/{_iso_ms(r['at_ms'])}"
        return None

    def print_for_job(self, job_id: str) -> tuple[str, dict[str, Any]] | None:
        """(printer_id, grouped print) of the print that CONTAINS this recording, whichever segment it is."""
        with self._lock:
            r = self._db.execute("SELECT printer_id FROM jobs WHERE job_id=?", (job_id,)).fetchone()
        if r is None:
            return None
        for row in self.list_prints(r["printer_id"]):
            if any(sg["job_id"] == job_id for sg in row["segments"]):
                return r["printer_id"], row
        return None

    def print_by_id(self, print_id: str) -> tuple[str, dict[str, Any]] | None:
        """(printer_id, the grouped print) whose ``print_id`` is this, or ``None``. A print id is its first
        recording's job id, so the printer is read off that job and only its recordings are grouped."""
        with self._lock:
            r = self._db.execute("SELECT printer_id FROM jobs WHERE job_id=?", (print_id,)).fetchone()
        if r is None:
            return None
        for row in self.list_prints(r["printer_id"]):
            if row["print_id"] == print_id:
                return r["printer_id"], row
        return None

    # ---- read-only helpers for the plate watch ------------------------------------------------------------
    def open_job_rows(self) -> list[tuple[str, str, str | None]]:
        """(job_id, printer_id, file) of every recording that has not ended."""
        with self._lock:
            return [(r[0], r[1], r[2]) for r in self._db.execute(
                "SELECT job_id, printer_id, file FROM jobs WHERE ended_at IS NULL")]

    def flags_of(self, job_id: str) -> list[tuple[int, str, str]]:
        with self._lock:
            return [(r[0], r[1], r[2] or "") for r in self._db.execute(
                "SELECT at_ms, kind, text FROM flags WHERE job_id=? ORDER BY at_ms, id", (job_id,))]

    def job_first_ms(self, job_id: str) -> int | None:
        with self._lock:
            return self._db.execute("SELECT MIN(at_ms) FROM frames WHERE job_id=?", (job_id,)).fetchone()[0]

    def seed_frames(self, job_id: str, n: int, before_ms: int) -> list[tuple[int, str, str | None]]:
        """The last `n` frames of a recording strictly before `before_ms`, oldest first: (at_ms, state, thumbnail path)."""
        with self._lock:
            rows = self._db.execute("SELECT at_ms, state, COALESCE(thumb_path, path) FROM frames "
                                    "WHERE job_id=? AND at_ms<? ORDER BY at_ms DESC LIMIT ?",
                                    (job_id, before_ms, n)).fetchall()
        return [(r[0], r[1], r[2]) for r in reversed(rows)]

    def delete_printer(self, printer_id: str) -> dict[str, int]:
        with self._lock:
            n = self._db.execute("SELECT COUNT(*) FROM frames WHERE job_id IN (SELECT job_id FROM jobs WHERE printer_id=?)",
                                 (printer_id,)).fetchone()[0]
            jobs = self._db.execute("SELECT COUNT(*) FROM jobs WHERE printer_id=?", (printer_id,)).fetchone()[0]
            self._db.execute("DELETE FROM frames WHERE job_id IN (SELECT job_id FROM jobs WHERE printer_id=?)", (printer_id,))
            self._db.execute("DELETE FROM flags WHERE job_id IN (SELECT job_id FROM jobs WHERE printer_id=?)", (printer_id,))
            for (jid,) in self._db.execute("SELECT job_id FROM jobs WHERE printer_id=?", (printer_id,)).fetchall():
                for sz in ("small", "large"):
                    hostos.unlink(self.root / "plates" / f"{jid}.{sz}.img", missing_ok=True)
            self._db.execute("DELETE FROM print_titles WHERE job_id IN (SELECT job_id FROM jobs WHERE printer_id=?)", (printer_id,))
            for (v,) in self._db.execute("SELECT video FROM compaction WHERE video IS NOT NULL AND job_id IN "
                                         "(SELECT job_id FROM jobs WHERE printer_id=?)", (printer_id,)).fetchall():
                self._forget_video(v)
            self._db.execute("DELETE FROM compaction WHERE job_id IN (SELECT job_id FROM jobs WHERE printer_id=?)", (printer_id,))
            self._db.execute("DELETE FROM jobs WHERE printer_id=?", (printer_id,))
            self._db.commit()
        hostos.rmtree(self.root / printer_id, ignore_errors=True)
        return {"recordings": jobs, "frames": n}

    def close(self) -> None:
        self._db.close()


@dataclass
class _Track:
    job_id: str | None = None
    file: str = ""
    last_state: str = ""
    last_capture: float = 0.0
    burst_until: float = 0.0
    seen_alerts: set[str] = field(default_factory=set)
    plate_absent_ticks: int = 0        # consecutive ticks with no plate-empty alert (see _close_plate_episode)
    acquired: str | None = None
    # The printer's own identity for the print running now (print_identity.py) and how we came by it.
    saw_inactive: bool = False         # this run of the hub watched the printer sit idle, then start: it saw the START
    ident: dict[str, Any] | None = None
    ident_file: str | None = None      # the file `ident` was asked for: a new file is a new print, ask again
    ident_tries: int = 0
    ident_at: float = 0.0
    obs: str | None = None             # "start" or "mid_print": did THIS hub watch the print begin?
    began_at: float = 0.0              # when this recording opened (the watchdog's clock before the first frame)
    last_wrote: float = 0.0            # when a frame last reached disk for this print
    name: str = ""                     # the printer's name, for the words the watchdog sends
    camera_id: str = ""                # the camera this recording is taking pictures from
    family: str = ""                   # the printer's driver family ("bambu", "moonraker")
    online: bool = True                # could the hub see the printer on the last pass (the watchdog holds an alert across a blip)


def _failed_at(outcome: str, last: dict[str, Any], held: bool) -> dict[str, Any]:
    """How far in a FAILED print got, from what the printer itself reported on its last look. Only for outcome
    "failed" (the printer's own `error`), and only the values it really gave: a layer of 0 or less, and a missing,
    zero or negative print clock, are left out, never written as 0. Nothing is derived here: the Bambu A1 reports no
    print clock at all (drivers/bambu.py `elapsed_s: None`), so its failures carry a layer and no elapsed time,
    on purpose. A record held across a hub restart has the previous run's clocks, so it records neither."""
    if outcome != "failed" or held:
        return {}
    layer, secs = last.get("layer"), last.get("print_s")
    has_layer = isinstance(layer, int) and not isinstance(layer, bool) and layer > 0
    has_secs = isinstance(secs, (int, float)) and not isinstance(secs, bool) and secs > 0
    found = {"failed_at_layer": layer if has_layer else None,
             "failed_at_elapsed_s": round(float(secs)) if has_secs else None}
    return {k: v for k, v in found.items() if v is not None}


class Recorder:
    """Drives the store from live printer status. `tick()` is one pass; `run()` loops it."""

    def __init__(self, store: RecordingStore,
                 sources: Callable[[], Awaitable[list[dict[str, Any]]]],
                 snapshot: Callable[[str], Awaitable[bytes]],
                 *, acquire: Callable[[str], Any] | None = None, release: Callable[[str], Any] | None = None,
                 persistent: Callable[[str], bool] | None = None,
                 kill_switch: Callable[[], bool] = paths.kill_switch_active,
                 clock: Callable[[], float] = time.time, ledger: Ledger | None = None,
                 bed_mesh: Callable[[str], Awaitable[dict[str, Any]]] | None = None,
                 nozzle: Callable[[str], Awaitable[dict[str, Any]]] | None = None,
                 file_tail: Callable[[str], Awaitable[str]] | None = None,
                 identity: Callable[[str], Awaitable[dict[str, Any] | None]] | None = None,
                 history: Callable[[str], Awaitable[list[dict[str, Any]]]] | None = None,
                 on_print_event: Callable[[dict[str, Any], str], None] | None = None,
                 asks: Any = None, push: Any = None, push_account: Any = None,
                 filament: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
                 on_conditions: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
                 plate_watch: Any = None,
                 on_recording_stopped: Callable[[dict[str, Any], list[dict[str, Any]]], Awaitable[None]] | None = None,
                 camera_recovery: Callable[[str], dict[str, Any] | None] | None = None,
                 job_file: Callable[[str, Path], Awaitable[Path | None]] | None = None,
                 incidents: Any = None):
        # shutdown_incident.ShutdownIncidents: told every tick what each printer is doing, so a printer that STOPS ITSELF
        # mid-print (Klipper shutdown, a Bambu fault) is an urgent incident and not an ordinary "print failed".
        self._incidents = incidents
        # printer_id, scratch dir -> the 3MF the printer is running, downloaded (a READ) into the dir; see `_title_followup`.
        self._job_file = job_file
        self._title_tasks: dict[str, asyncio.Task] = {}      # one fetch in flight per printer, at most
        self._title_next: dict[str, float] = {}              # job_id -> earliest next try
        # camera id -> what the driver has done to bring a silent camera back ({"attempts", "tried", "last_problem"}),
        # or None when the driver has no way to. Read-only; see the watchdog.
        self._camera_recovery = camera_recovery
        self.plate_watch = plate_watch    # plate_watch.PlateWatch: looks at each frame written; alerts only, never acts
        self.ledger = ledger
        self._push_account = push_account
        # Called when a print STARTS, PAUSES, RESUMES or ENDS, with the printer dict and one of the
        # hub's event names. This is the producer the push sender was missing: the transitions were
        # already detected here for the Ledger, and nothing was telling the phone about them.
        # Never raises into the tick: a push problem must not stop recording or printing.
        self._on_print_event = on_print_event
        self._identity = identity
        # The driver's `job_history()`: the printer's OWN record of how its jobs ended. Read-only, one GET.
        # Used on reconnect, to ask the printer what happened to a print the hub stopped being able to see,
        # instead of writing "unknown" and never finding out. `None`, or a driver that keeps no history (a
        # Bambu on the LAN), simply means the answer stays "not observed" -- honestly.
        self._history = history
        self.asks = asks                 # howwasit.AskStore: opens the "how was it?" ask when a print ends
        # push.PushSender, duck-typed so this module does not depend on it. A print that finished overnight has to
        # reach his phone with the app closed, or "answerable later" means "found by chance days later".
        self._push = push
        self._ask_pushes: list[dict[str, Any]] = []
        self._filament = filament          # the reel bookkeeper's observe(); read-only, never raises into a tick
        # CALLED FOR EVERY PRINTER EVERY TICK, INCLUDING THE ONES THE HUB CANNOT REACH -- which is why
        # it hangs off the tick and not off `_ledger_step`. `_on_print_event` above fires from the
        # Ledger step, which needs an active print; a printer that has stopped answering has no print
        # and no camera, so nothing in that path can ever speak for it. That is how a printer going
        # quiet came to notify the customer of nothing at all. `print_notices.announce_conditions` is
        # the production listener; it decides for itself when a condition has stood long enough to be
        # worth a buzz. Never raises into the tick, exactly like `filament` above.
        self._on_conditions = on_conditions
        self._loop: asyncio.AbstractEventLoop | None = None   # set by `tick`; see `_fire`
        self._bed_mesh = bed_mesh          # printer_id -> the driver's bed_mesh() (read-only query)
        self._nozzle = nozzle              # printer_id -> the driver's nozzle() (read-only)
        # printer_id -> the END of the file that printer is printing (the driver's `fetch_job_tail`, read-only).
        # THE ONLY SOURCE OF A PRINT'S SLICER SETTINGS. See `_capture_settings`.
        self._file_tail = file_tail
        self._lg_file: dict[str, str] = {}
        self._lg_eta: dict[str, str] = {}
        # Per printer, what the live print was last seen at: print_s / total_s / layer. Compared against the next
        # tick to notice that a DIFFERENT print has begun, and kept because the printer's own clocks for a print
        # are gone from `job` the moment the next print overwrites them. Only ever two reads from THIS run of the
        # hub, so a restart gap cannot be mistaken for a boundary.
        self._lg_seen: dict[str, dict[str, Any]] = {}
        self._tick_epoch = 0.0      # the pass in hand's clock, so `_began_new_print` can say how long since the last look
        # printer_id -> the attempt whose settings were not readable when it opened but may be on a later tick
        # (`_settings_followup`). Absent = nothing waiting. Held in memory only: a hub restart opens a continuation
        # attempt that makes its own first read.
        self._settings_wait: dict[str, dict[str, Any]] = {}
        # Per printer, WHEN THE HUB LOST SIGHT of it while a print was live. Set on the first tick the printer
        # is unreachable, cleared the tick it answers again, and the span between the two becomes a
        # `printer_unreachable` event on the print. While an entry is here the print's record is held open:
        # being unable to see a printer says nothing whatever about its print. Only ever holds observations
        # from THIS run of the hub, exactly like `_lg_seen`, so a restart gap cannot be read as a sight gap.
        self._blind: dict[str, float] = {}
        # Recording ids this run of the hub opened or reopened: how a resume is told from a restart. See the
        # resume branch of `_tick_printer`.
        self._jobs_held_here: set[str] = set()
        self._origin_cache: dict[str, tuple[Any, str | None]] = {}
        self._last_print_cache: dict[str, tuple[float, dict[str, Any] | None]] = {}
        # Startup holds the previous run's open records (see `startup`). `_settled` is the printers this run has
        # already looked at once (online) and decided any held record for; `_sweep_pending` is the clock.
        self._started_at = 0.0
        self._sweep_pending = False
        self._settled: set[str] = set()
        self._presence: dict[str, float] = {}
        self.store = store
        self._sources = sources
        self._snapshot = snapshot
        self._acquire = acquire
        self._release = release
        self._persistent = persistent or (lambda cid: False)
        self._kill = kill_switch
        self._clock = clock
        self._tracks: dict[str, _Track] = {}
        self.last_error: str | None = None
        self._last_cap = 0.0
        self._watching: set[str] = set()
        self._look_tasks: set[asyncio.Task] = set()
        # SUPERVISION. `faults` is what the watchdog currently believes is wrong, per printer; the manager serves it as an
        # alert and `_on_recording_stopped` sends it to his phone, so it reaches him on the same channels as every
        # other alert and never depends on the loop it is reporting on.
        self._on_recording_stopped = on_recording_stopped
        self.faults: dict[str, dict[str, Any]] = {}
        self._told_pids: set[str] = set()
        # Printers whose on-disk "already told" record has been checked against a print that is over, once per run of the
        # hub. That record outlives a restart on purpose (so a deploy mid-outage does not push again), and without this a
        # camera that healed while the hub was down would leave it standing, swallowing the NEXT real outage.
        self._book_checked: set[str] = set()
        self.stalls = 0                        # passes (or printers' passes) abandoned at their deadline
        self.restarts = 0                      # times the loop itself had to be started again
        self._last_tick_done = 0.0
        self._watch_task: asyncio.Task | None = None

    async def startup(self) -> None:
        # The camera RECORDING store can close its open jobs now: `reopen_job` re-attaches a recording by the
        # printer's job id when the same print is seen again, which is proven (one recording across restarts).
        self.store.end_orphans(datetime.fromtimestamp(self._clock(), timezone.utc))   # jobs left open by a previous crash
        # The LEDGER must not. A record the last run left open is HELD, not closed: the hub has not looked at a
        # single printer yet, and closing on no evidence closed prints that were still running and lost the
        # outcome of those that ended while the hub was down. `_settle_held` decides each one on its printer's
        # first sight; `_sweep_orphans` closes what is still unclaimed after ORPHAN_GRACE_S.
        self._started_at = self._clock()
        self._sweep_pending = self.ledger is not None
        self._settled.clear()

    async def _sweep_orphans(self, now: float) -> None:
        """A genuinely crashed hub leaves records open forever, and a record never closed is its own kind of
        lost. Once the grace has passed, close whatever no printer has claimed or settled."""
        if not self._sweep_pending or self.ledger is None or now - self._started_at < ORPHAN_GRACE_S:
            return
        self._sweep_pending = False
        await asyncio.to_thread(self.ledger.close_orphans)

    @staticmethod
    def _cancelled_on_purpose() -> bool:
        """Was THIS task asked to stop (shutdown), or did a CancelledError merely arrive from something it awaited?

        The old loop re-raised every CancelledError, so a cancellation leaking out of any awaited object ended the
        recorder for good with no log line and no exception: the task simply finished. `cancelling()` is the
        count of cancel() calls made on this very task, which a leaked one never increments."""
        task = asyncio.current_task()
        counter = getattr(task, "cancelling", None)
        return True if counter is None else counter() > 0

    async def run(self, interval: float = 1.0) -> None:
        """Start, then keep the pass going for as long as the hub lives. It returns only when cancelled ON PURPOSE.

        Three layers, because the loop once died silently for seven hours: each printer's pass has a deadline
        (`_guarded_printer`), the whole pass has one, and if anything still gets out of the loop this starts it again
        after a growing wait and says so. A separate watchdog (`watch`) reports what the loop cannot report about itself."""
        await self.startup()
        self._last_tick_done = self._clock()
        step = 0
        try:
            while True:
                up_since = time.monotonic()
                try:
                    await self._pass_loop(interval)
                except asyncio.CancelledError:
                    if self._cancelled_on_purpose():
                        raise
                    why = "a cancellation reached it from something it was waiting on"
                except Exception as e:
                    why = f"{type(e).__name__}: {e}"
                else:
                    why = "it returned"       # _pass_loop never returns; if it did, that is the bug
                self.restarts += 1
                self.last_error = f"recorder loop restarted: {why}"
                log.critical("recorder loop ended (%s); starting it again (restart #%d)", why, self.restarts)
                if time.monotonic() - up_since > HEALTHY_RUN_S:
                    step = 0
                await asyncio.sleep(RESTART_BACKOFF_S[min(step, len(RESTART_BACKOFF_S) - 1)])
                step += 1
        finally:
            if self._watch_task is not None:
                self._watch_task.cancel()

    async def _pass_loop(self, interval: float) -> None:
        while True:
            if self._watch_task is None or self._watch_task.done():
                if self._watch_task is not None and not self._watch_task.cancelled():
                    log.error("recorder watchdog ended (%r); starting it again", self._watch_task.exception())
                self._watch_task = asyncio.create_task(self.watch(), name="recorder-watchdog")
            try:
                await asyncio.wait_for(self.tick(), TICK_DEADLINE_S)
            except asyncio.CancelledError:
                if self._cancelled_on_purpose():
                    raise
                self.last_error = "a cancellation reached a pass from something it was waiting on"
                log.error("recorder: %s", self.last_error)
                self._last_tick_done = self._clock()
            except asyncio.TimeoutError:
                self.stalls += 1
                self.last_error = f"a whole pass took longer than {TICK_DEADLINE_S:.0f} s and was abandoned"
                log.error("recorder: %s", self.last_error)
            except Exception as e:  # the recorder must outlive any single bad pass
                self.last_error = f"{type(e).__name__}: {e}"
                log.exception("recorder tick failed")
                self._last_tick_done = self._clock()
            else:
                self._last_tick_done = self._clock()
            if self._cancelled_on_purpose():     # Python 3.11's wait_for can consume a cancel that races its inner task finishing
                raise asyncio.CancelledError()
            await asyncio.sleep(interval)

    # ---- the watchdog -----------------------------------------------------------------------------------------
    async def watch(self) -> None:
        """Notice that recording has gone quiet, WITHOUT depending on the loop that should be recording.

        It judges by two facts only: when a pass last finished, and when a picture last reached disk for each print
        that is live. Neither depends on why recording stopped, so it catches the NEXT cause as well as the one that
        was found. It runs as its own task and the loop restarts it if it ever ends."""
        while True:
            try:
                await self.watch_once()
            except asyncio.CancelledError:
                if self._cancelled_on_purpose():
                    raise
                log.error("recorder watchdog: a cancellation reached it from something it was waiting on")
            except Exception:
                log.exception("recorder watchdog pass failed")
            await asyncio.sleep(WATCH_EVERY_S)

    async def watch_once(self, now: float | None = None) -> None:
        now = self._clock() if now is None else now
        deliberate = self._kill()           # the kill switch stops recording on purpose; that is not a fault
        stuck = (not deliberate and self._last_tick_done > 0 and now - self._last_tick_done > LOOP_STALL_S)
        if stuck and "__loop__" not in self.faults:
            log.critical("recorder loop: no pass has finished for %.0f s", now - self._last_tick_done)
        if stuck:
            self.faults["__loop__"] = {"since": self.faults.get("__loop__", {}).get("since", now)}
        else:
            self.faults.pop("__loop__", None)
        for pid, tr in list(self._tracks.items()):
            live = bool(tr.job_id) and tr.last_state in ACTIVE_STATES and not deliberate
            quiet = now - max(tr.last_wrote, tr.began_at) if live else 0.0
            prev = self.faults.get(pid)
            if prev is not None and prev.get("job") not in (None, tr.job_id):
                prev = None                 # a different print: its outage is its own news (the old one ended with its print)
            fault = None
            if live and (stuck or quiet > FRAME_SILENCE_S):
                mins = max(1, int(quiet // 60))
                name = tr.name or pid
                if stuck:
                    text = (f"Recording has stopped on {name}. PrinterPilot's recorder is stuck, so no pictures or print "
                            f"history are being saved (about {span_words(mins * 60)} so far). It is restarting itself; if this stays, "
                            f"restart the PrinterPilot hub on your Mac.")
                elif not self.store.writing:
                    text = (f"Recording has stopped on {name}: your Mac's free disk space is below the limit, so no "
                            f"pictures are being saved. Free up space to resume.")
                else:
                    text = self._silent_camera_text(tr, name, mins, quiet)
                if text:
                    fault = {"since": prev["since"] if prev else now, "text": text, "job": tr.job_id}
                elif prev is not None:
                    # "Still mending" (attempts below the threshold again) must not withdraw an alert that already
                    # stands: absence ends the episode, and the next attempt cycle would push it to him again.
                    fault = {"since": prev["since"], "text": prev["text"], "job": tr.job_id}
            elif prev is not None and not deliberate:
                fault = self._outage_still_open(tr, prev, live, quiet, now)
            if fault:
                self.faults[pid] = fault
            else:
                self.faults.pop(pid, None)
            await self._tell(pid, tr)

    @staticmethod
    def _outage_still_open(tr: _Track, prev: dict[str, Any], live: bool, quiet: float,
                           now: float) -> dict[str, Any] | None:
        """A standing 'recording has stopped' alert whose trigger is not met on this look: is the outage really over?

        Returns the fault to keep (unchanged words, so nothing new reaches him), or None when it is over. Over means
        the print has ended (the printer is reachable and not printing, so the recording is closed), or pictures have
        been reaching disk for RECOVERED_AFTER_S with no gap longer than FLOWING_GAP_S. Neither one stray picture nor
        the printer dropping off the network for a moment ends it."""
        if tr.job_id and not tr.online:
            return prev                     # the hub cannot see the printer; the recording is held open, so is the alert
        if not live:
            return None                     # the print is over: the alert ends with it (one alert per outage per print)
        if quiet > FLOWING_GAP_S:
            return {k: v for k, v in prev.items() if k != "recovering_since"}   # a gap: not flowing, start again
        since = prev.get("recovering_since")
        if not isinstance(since, (int, float)):
            return {**prev, "recovering_since": now}
        if now - since >= RECOVERED_AFTER_S:
            return None
        return prev

    def _silent_camera_text(self, tr: _Track, name: str, mins: int, quiet: float) -> str | None:
        """The words for a camera that has stopped giving pictures, or None while the hub is still mending it.

        The driver reopens the camera on every request, so by the time a picture has been missing for
        FRAME_SILENCE_S it has normally already healed itself and this is never reached. It is reached only once
        the hub has made RECOVERY_ATTEMPTS_BEFORE_ASKING real attempts and none produced a picture, and the words
        then say what was tried. Never silent forever: past RECOVERY_GIVE_UP_FACTOR silences it speaks regardless,
        because "it is fixing itself" must not become the reason nothing is ever said."""
        rec = None
        if self._camera_recovery is not None and tr.camera_id:
            try:
                rec = self._camera_recovery(tr.camera_id)
            except Exception as e:      # a broken reporter must not hide the problem it reports on
                log.warning("camera recovery report failed: %s: %s", type(e).__name__, e)
        base = f"No pictures have been saved from {name} for about {span_words(mins * 60)} while it is printing."
        if rec is None:
            return f"{base} The recorder is running, but its camera is not sending anything usable."
        attempts = int(rec.get("attempts") or 0)
        if attempts < RECOVERY_ATTEMPTS_BEFORE_ASKING and quiet <= FRAME_SILENCE_S * RECOVERY_GIVE_UP_FACTOR:
            return None
        tried = "; ".join(f"{t.get('action')}: {t.get('outcome')}" for t in rec.get("tried") or []) or "nothing got a reply"
        problem = rec.get("last_problem")
        return (f"{base} PrinterPilot has tried to restart the camera {attempts} time{'s' if attempts != 1 else ''} "
                f"and it is still not sending pictures ({tried}). "
                + (f"Last problem: {problem}. " if problem else "")
                + "It will keep trying on its own. If it stays like this, check the camera on the printer itself.")

    async def _tell(self, pid: str, tr: _Track) -> None:
        """Hand the standing fault (or its absence) to the notifier. An absence matters: it ends the episode, so
        the next stoppage is news again rather than being swallowed as 'already told'."""
        if self._on_recording_stopped is None:
            return
        alerts = self.alerts_for(pid)
        if not alerts and pid not in self._told_pids:
            print_over = tr.online and not (tr.job_id and tr.last_state in ACTIVE_STATES)
            if not print_over or pid in self._book_checked:
                return
            self._book_checked.add(pid)
        self._told_pids.add(pid)
        printer = {"id": pid, "name": tr.name or pid, "online": True, "state": tr.last_state}
        try:
            await asyncio.wait_for(self._on_recording_stopped(printer, alerts), 30.0)
        except asyncio.CancelledError:
            raise
        except Exception as e:     # telling him must never touch recording; it is retried on the next pass
            log.warning("could not announce the recording fault for %s: %s: %s", pid, type(e).__name__, e)
            self._book_checked.discard(pid)  # check it again on the next pass
        if not alerts:
            self._told_pids.discard(pid)

    def alerts_for(self, pid: str) -> list[dict[str, Any]]:
        """The standing 'recording has stopped' alert for one printer, in the shape every other alert has, so the
        manager serves it to the app through the same lifecycle (shown, kept, retired, listed in the bell)."""
        f = self.faults.get(pid)
        if f is None:
            return []
        return [{"id": RECORDING_ALERT_ID, "at": iso(datetime.fromtimestamp(f["since"], timezone.utc)),
                 "level": "error", "text": f["text"]}]

    def in_burst(self) -> bool:
        """Is any printer in its 1 fps burst after a pause / error / state change? The compactor waits while one is."""
        now = self._clock()
        return any(tr.burst_until > now for tr in self._tracks.values())

    def health(self) -> dict[str, Any]:
        """For /v1/health. 'seconds_since_pass' is the number a human or a probe should look at."""
        now = self._clock()
        return {"seconds_since_pass": round(now - self._last_tick_done, 1) if self._last_tick_done else None,
                "stalls": self.stalls, "restarts": self.restarts,
                "watchdog_alive": bool(self._watch_task and not self._watch_task.done()),
                "faults": {k: v.get("text", "recorder loop stuck") for k, v in self.faults.items()},
                "last_error": self.last_error}

    def _began_new_print(self, pid: str, job: dict[str, Any], active: bool) -> bool:
        """Did a DIFFERENT print begin between the last tick and this one, with no inactive tick in between?

        The file changing is the obvious case. The other is the same file started again, which used to be
        invisible: without an inactive tick the hub had no signal at all and carried the old print's identity
        onto the new one, merging two prints into one record. The printer's own print clock going backwards is
        that signal (`print_identity.print_boundary`).

        Says nothing about whether there is anything to finish -- each caller already knows that for itself. Both
        answers come from `_lg_seen`, which only ever holds observations from THIS run of the hub, so the gap
        across a restart can never present itself as a boundary."""
        if not active:
            return False
        file = job.get("file") or ""
        if file and self._lg_file.get(pid) and file != self._lg_file[pid]:
            return True
        seen = self._lg_seen.get(pid) or {}
        at = seen.get("at")
        return print_boundary(print_s_before=seen.get("print_s"), print_s_now=job.get("print_duration_s"),
                              layer_before=seen.get("layer"), layer_now=job.get("layer"),
                              since_s=(self._tick_epoch - at) if at is not None and self._tick_epoch else None)

    def _closing_blind(self, pid: str, p: dict[str, Any], active: bool) -> bool:
        """Would `_ledger_step` close a live record on this pass WITHOUT the printer having reported an end?

        Mirrors its own test, in the same order, so the two cannot drift: there is a live attempt, the printer
        is reachable (an unreachable one has its record HELD, never closed), it is either not printing or has
        plainly started something else, and its state is not one of the three ends it reports for itself. That
        is precisely the case where the printer's history knows the answer and the hub used to write
        "unknown"."""
        try:
            if not bool(p.get("online", True)) or p["state"] in REPORTED_ENDS:
                return False
            if not self.ledger.live_attempt(pid):
                return False
            return bool(not active or self._began_new_print(pid, p.get("job") or {}, active))
        except Exception:   # noqa: BLE001 - deciding whether to ASK must never touch recording or printing
            return False

    def _starting_attempt(self, p: dict[str, Any], active: bool) -> bool:
        """Would `_ledger_step` open a new attempt for this printer on this pass? (Mirrors its own test, so the
        bed mesh and nozzle are captured for a print that begins straight on top of another one too.)"""
        try:
            live = self.ledger.live_attempt(p["id"])
            return bool(active and (not live or self._began_new_print(p["id"], p.get("job") or {}, active)))
        except Exception:
            return False

    async def _capture_mesh(self, pid: str) -> dict[str, Any]:
        """Ask the printer for its bed mesh at print start, as kwargs for `start_attempt`. Never raises and is
        bounded by MESH_CAPTURE_TIMEOUT_S: history must not hold up a print. A read, never a calibrate."""
        if self._bed_mesh is None:
            return {}
        try:
            return {"bed_mesh": await asyncio.wait_for(self._bed_mesh(pid), MESH_CAPTURE_TIMEOUT_S)}
        except asyncio.CancelledError:
            raise
        except Unsupported:
            return {"bed_mesh_status": "unsupported"}
        except (PrinterOffline, asyncio.TimeoutError):
            return {"bed_mesh_status": "unreachable"}
        except Exception as e:
            log.warning("bed mesh capture failed for %s: %s: %s", pid, type(e).__name__, e)
            return {"bed_mesh_status": "failed"}

    async def _capture_nozzle(self, pid: str) -> dict[str, Any]:
        """Ask the printer what nozzle is fitted, as kwargs for `start_attempt`. Same contract as the mesh read:
        never raises, bounded, read-only. A field the printer did not report is left None, never defaulted."""
        if self._nozzle is None:
            return {}
        try:
            n = await asyncio.wait_for(self._nozzle(pid), MESH_CAPTURE_TIMEOUT_S)
            if n.get("diameter_mm") is None and n.get("type") is None:
                # asked, and answered, but with no single nozzle (e.g. mixed diameters across a toolchanger):
                # that is not "never asked", which a bare NULL status would read as
                return {"nozzle_status": "ambiguous"}
            return {"nozzle_diameter": n.get("diameter_mm"), "nozzle_type": n.get("type")}
        except asyncio.CancelledError:
            raise
        except Unsupported:
            return {"nozzle_status": "unsupported"}
        except (PrinterOffline, asyncio.TimeoutError):
            return {"nozzle_status": "unreachable"}
        except Exception as e:
            log.warning("nozzle capture failed for %s: %s: %s", pid, type(e).__name__, e)
            return {"nozzle_status": "failed"}

    async def _capture_settings(self, pid: str) -> dict[str, Any]:
        """The slicer settings the print starting now was sliced with, as kwargs for `start_attempt`.

        THE COLUMN THAT NOTHING WROTE, SECOND OF TWO. `Ledger.start_attempt(settings=...)` has existed since the
        ledger did, `settings_sha256` is in `IDENTITY_FIELDS`, `ask/tuning_evidence.py` reads it, and no caller ever
        passed it, 0 of 216 attempts had settings and `settings_blobs` was empty, so the AI tuning tool refused every
        filament. (The first was `firmware_version`, see `_ledger_step`.) A column that exists proves nothing about
        it being written.

        The recorder watches a printer and never sees the slicer, so the settings come from the one place that
        always has them: the config block Orca writes into the END of the file (`gcode_settings`). That works for a
        file sliced an hour ago, one the hub sliced, and one the customer put on the printer themselves.

        CONTRACT, the same as `_capture_mesh`: never raises, bounded by SETTINGS_CAPTURE_TIMEOUT_S, read-only, and a
        failure opens the attempt WITHOUT settings. A print that goes unrecorded because a parse threw is a far worse
        bug than the one this fixes. NOT silent: every non-capture is `{"settings_status": <why>}`, written to the
        ledger, and anything other than "the file simply has no block" is also logged with its detail.

        Cost is one HTTP range request of `gcode_settings.TAIL_BYTES` at the START of an attempt only (never per
        tick), whatever the file's size, and the parse is a string slice of that window.
        """
        if self._file_tail is None:
            return {}
        try:
            tail = await asyncio.wait_for(self._file_tail(pid), SETTINGS_CAPTURE_TIMEOUT_S)
            return {"settings": gcode_settings.parse_config_block(tail)}
        except asyncio.CancelledError:
            raise
        except gcode_settings.SettingsError as e:
            if e.status not in ("no_block", "pending"):
                log.warning("slicer settings for %s not captured (%s): %s", pid, e.status, e.detail)
            return {"settings_status": e.status}
        except Unsupported:
            return {"settings_status": "unsupported"}
        except (PrinterOffline, asyncio.TimeoutError):
            return {"settings_status": "unreachable"}
        except Exception as e:
            log.warning("slicer settings capture failed for %s: %s: %s", pid, type(e).__name__, e)
            return {"settings_status": "failed"}

    async def _settings_followup(self, pid: str, active: bool, online: bool, now: float) -> None:
        """READ THE SETTINGS LATER, for an attempt that opened before the printer could say which file it was running.

        A Bambu is `printing` from PREPARE, and in PREPARE its layer count and extracted file may still be the
        previous print's, so the read at open correctly answers `pending` -- and, with a single read at open, the A1
        would record nothing at all. This asks again, under hard limits:

          * a `pending` answer does no I/O (the driver says it from state it already holds), so it is asked every tick;
          * a REAL read of the printer's file that does not match (`ambiguous`) is repeated at most
            `SETTINGS_MAX_READS` times, `SETTINGS_RETRY_GAP_S` apart, and then the reason stands;
          * any other answer (captured, tail_only, failed, ...) ends the wait on the spot;
          * the wait ends when the print does, and after `SETTINGS_WAIT_MAX_S`.

        Never raises. A read that cannot be tied to the print stays `ambiguous`; nothing is recorded on a guess."""
        w = self._settings_wait.get(pid)
        if w is None or self.ledger is None:
            return
        try:
            live = self.ledger.live_attempt(pid)
            if online and (not active or live != w["attempt"]):
                self._settings_wait.pop(pid, None)       # the print is over (or replaced): the reason is final
                await asyncio.to_thread(self.ledger.note_settings, w["attempt"], status="ambiguous")
                return
            if not active or now < w["next_at"]:
                return
            if now - w["since"] > SETTINGS_WAIT_MAX_S:
                self._settings_wait.pop(pid, None)
                await asyncio.to_thread(self.ledger.note_settings, w["attempt"], status="ambiguous")
                return
            got = await self._capture_settings(pid)
            if "settings" in got:
                self._settings_wait.pop(pid, None)
                await asyncio.to_thread(self.ledger.note_settings, w["attempt"], settings=got["settings"])
                return
            status = got.get("settings_status", "failed")
            if status == "pending":
                return                                    # no I/O happened; ask again next tick
            w["reads"] += 1                                   # this was a REAL read of the printer's file
            if status == "ambiguous" and w["reads"] < SETTINGS_MAX_READS:
                w["next_at"] = now + SETTINGS_RETRY_GAP_S
                return
            self._settings_wait.pop(pid, None)
            await asyncio.to_thread(self.ledger.note_settings, w["attempt"], status=status)
        except asyncio.CancelledError:
            raise
        except Exception as e:   # noqa: BLE001 - history must never touch recording or printing
            log.warning("late settings read for %s failed: %s: %s", pid, type(e).__name__, e)
            self._settings_wait.pop(pid, None)

    def job_title(self, pid: str) -> str | None:
        """The captured model title of the print recording NOW on this printer, or None. Cheap: one indexed read."""
        tr = self._tracks.get(pid)
        if tr is None or not tr.job_id:
            return None
        try:
            return self.store.title_of(tr.job_id)
        except Exception:      # a display nicety must never reach the status route
            return None

    def job_started(self, pid: str) -> str | None:
        """The ISO start of the print recording NOW on this printer, from the hub's own print record (the one Jobs history
        uses), or None. For a printer whose own status carries no start time. Never raises."""
        tr = self._tracks.get(pid)
        if tr is None or not tr.job_id:
            return None
        try:
            return self.store.print_started(tr.job_id)
        except Exception:      # noqa: BLE001 - a display nicety must never reach the status route
            return None

    def last_print(self, pid: str) -> dict[str, Any] | None:
        """THE LAST PRINT ON AN IDLE PRINTER, for the Printers screen's second line ("Last print finished 2h ago").

        The A1 said "Done" while the SV08 and the U1 said "Ready", because Bambu keeps reporting FINISH until the next print and
        Klipper says standby after a restart. Every idle printer is now "Ready" in the apps, and this is what still tells him the
        plate may be holding the last part. Taken from the hub's own recordings, so it survives a Klipper restart that wipes the
        printer's own memory of the job. None while a print is live, and None for a printer with no recording. Cached for 10 s: the
        recorder reads every printer several times a second."""
        now = self._clock()
        hit = self._last_print_cache.get(pid)
        if hit is not None and now - hit[0] < 10.0:
            return hit[1]
        try:
            got = self.store.last_end(pid)
            if got is not None:
                job_id = got.pop("job_id")
                got["display_name"] = print_name.display(got.get("file"), self.store.title_of(job_id))[0]
        except Exception:      # noqa: BLE001 - a display nicety must never reach the status route
            got = None
        self._last_print_cache[pid] = (now, got)
        return got

    def job_origin(self, p: dict[str, Any]) -> str | None:
        """The ISO start the hub should show for a print on a printer that reports no start time and no job id, when
        the ledger knows it began before this run of the hub saw it; else None (keep the driver's). Only the Bambu
        driver synthesises its start from "first seen by this run", so only it is asked. Cheap: cached per
        (file, driver start, live attempt). Never raises."""
        try:
            job = p.get("job")
            if self.ledger is None or p.get("family") != "bambu" or not isinstance(job, dict):
                return None
            seen_iso, file = job.get("started_at"), job.get("file")
            if not seen_iso or not file or p.get("state") not in ACTIVE_STATES:
                return None
            pid = p["id"]
            key = (file, seen_iso, self.ledger.live_attempt(pid))
            hit = self._origin_cache.get(pid)
            if hit and hit[0] == key:
                return hit[1]
            seen = _parse_iso(seen_iso).timestamp()
            origin = self.ledger.print_origin(pid, file=file, layer=job.get("layer"), now_epoch=seen)
            out = iso(datetime.fromtimestamp(origin, timezone.utc)) if origin is not None and origin < seen - 1 else None
            self._origin_cache[pid] = (key, out)
            return out
        except Exception as e:      # noqa: BLE001 - a display nicety must never reach the status route
            log.debug("no print origin for %s: %s", p.get("id"), e)
            return None

    def _title_followup(self, pid: str, tr: _Track, job: dict[str, Any], active: bool, now: float) -> None:
        """READ THE REAL MODEL TITLE for a print whose file name is only slicer settings. Never raises, never blocks.

        The Bambu A1 reports a MakerWorld job by its PROFILE name ("0.2mm layer, 2 walls, 15% infill"), so eleven
        prints look identical. The job's 3MF carries ``<metadata name="Title">`` and the driver can download it from the
        printer's SD (a read). Rules: only when the file name looks like settings (a name the customer chose is never
        fetched); once the print is past preparing (layer >= 1: in PREPARE the printer may still name the PREVIOUS
        print's file); keyed by the RECORDING, never by file name; one fetch in flight per printer; at most
        TITLE_MAX_TRIES reads per recording, TITLE_RETRY_GAP_S apart; the download is bounded by TITLE_FETCH_TIMEOUT_S and
        its scratch directory is deleted. A continuation segment finds the title an earlier segment read."""
        if self._job_file is None or not active or not tr.job_id:
            return
        try:
            file = job.get("file") or ""
            # A settings-only name needs the real title; a Bambu's job 3MF also carries the plate PICTURE (the
            # printer's own copy of the model render), so a Bambu print is read once whatever it is called.
            if not (print_name.looks_like_settings(print_name.stem(file)) or tr.family == "bambu"):
                return
            layer = job.get("layer")
            if not (isinstance(layer, int) and layer >= 1):
                return
            t = self._title_tasks.get(pid)
            if t is not None and not t.done():
                return
            jid = tr.job_id
            if now < self._title_next.get(jid, 0.0) or self.store.title_of(jid) \
                    or self.store.title_tries(jid) >= TITLE_MAX_TRIES:
                return
            self._title_next[jid] = now + TITLE_RETRY_GAP_S
            self._title_tasks[pid] = asyncio.create_task(self._fetch_title(pid, jid, file))
        except Exception as e:   # noqa: BLE001 - a name must never touch recording or printing
            log.warning("model title for %s not started: %s: %s", pid, type(e).__name__, e)

    async def _fetch_title(self, pid: str, job_id: str, file: str) -> None:
        import tempfile
        title: str | None = None
        scratch = Path(tempfile.mkdtemp(prefix="pp-title-"))
        try:
            got = await asyncio.wait_for(self._job_file(pid, scratch), TITLE_FETCH_TIMEOUT_S)
            small = large = None
            if got is not None:
                title = print_name.read_title(Path(got), whole=False)   # a front-of-file read: no plate name in it
                small = thumbnails.from_3mf(Path(got), thumbnails.PREFER_SMALL)
                large = thumbnails.from_3mf(Path(got), thumbnails.PREFER_LARGE)
            tr = self._tracks.get(pid)
            if tr is None or tr.job_id != job_id or tr.file != file:
                return          # the print changed while we were reading: what we read may be another print's
            if small or large:
                await asyncio.to_thread(self.store.save_plate, job_id, small, large)
            # DONE only when the read gave something. A file that was there but yielded no title and no picture (the printer
            # still writing it: robot ams) is an ordinary try, not the last one.
            await asyncio.to_thread(self.store.note_title_try, job_id, title, bool(title or small or large))
        except asyncio.CancelledError:
            raise
        except Exception as e:   # noqa: BLE001 - failure leaves the title unknown (counted, so not retried for ever)
            log.warning("model title for %s not read: %s: %s", pid, type(e).__name__, e)
            try:
                await asyncio.to_thread(self.store.note_title_try, job_id, None)
            except Exception:    # noqa: BLE001
                pass
        finally:
            await asyncio.to_thread(hostos.rmtree, scratch, ignore_errors=True)

    async def _capture_identity(self, pid: str) -> dict[str, Any] | None:
        """Ask the printer which print this is. Never raises, bounded, read-only (a GET of the printer's own job
        history, or a read of status already held). None means "it did not say", for any reason: the caller falls
        back, and tries again a few times, because the printer may simply not have written its record yet."""
        if self._identity is None:
            return None
        try:
            ident = await asyncio.wait_for(self._identity(pid), IDENT_TIMEOUT_S)
            return ident if isinstance(ident, dict) and ident.get("key") else None
        except asyncio.CancelledError:
            raise
        except Exception as e:   # noqa: BLE001 - an identity read must never touch recording or printing
            log.debug("print identity unavailable for %s: %s: %s", pid, type(e).__name__, e)
            return None

    # Moonraker's words for how a job ended -> the hub's own (`REPORTED_ENDS`). Anything else that ENDED is an
    # error, which is exactly what `drivers.moonraker.map_history` already decided, so this only has to carry
    # the three words that reach us. A status not listed here is not a verdict and is ignored.
    _HISTORY_END = {"completed": "complete", "cancelled": "cancelled", "error": "error"}

    async def _capture_verdict(self, pid: str, p: dict[str, Any], active: bool) -> dict[str, Any] | None:
        """RECONCILE ON RECONNECT: ask the printer how the print we were watching actually ended.

        Called only when the hub is about to close a record WITHOUT having seen the end -- it lost sight of the
        printer, or the printer came back idle, or a different print had already started. The printer kept its
        own job history through all of that, so the answer usually exists; it was simply never asked for. This
        is the difference between "the app did not see how it ended" and a real answer.

        Never raises, bounded, and READ-ONLY: a GET of the printer's own job history, never a command. None
        means "it did not say", for any reason, and the caller then records `not_observed`, which is the honest
        answer and not a guess.
        """
        lg = self.ledger
        if lg is None or self._history is None:
            return None
        try:
            live = lg.live_attempt(pid)
            if not live:
                return None
            if p["state"] in REPORTED_ENDS:
                return None                       # the printer just told us; no need to ask it twice
            key = (lg.print_info(live) or {}).get("printer_job_id")
            if not key or ":" not in key:
                return None                       # no id for this print, so no row of its history to find
            want = key.split(":", 1)[1]
            rows = await asyncio.wait_for(self._history(pid), IDENT_TIMEOUT_S)
            for r in rows or []:
                if str(r.get("job_id")) != want:
                    continue
                end = self._HISTORY_END.get(str(r.get("status")))
                # A row with no end_time is still running: `map_history` drops those, so reaching here with no
                # verdict means the printer has not finished the job and there is nothing to close.
                return {"end_state": end, "job_id": want} if end else None
            return None
        except asyncio.CancelledError:
            raise
        except Exception as e:   # noqa: BLE001 - asking must never touch recording or printing
            log.debug("the printer's verdict is unavailable for %s: %s: %s", pid, type(e).__name__, e)
            return None

    async def _held_verdict(self, pid: str, p: dict[str, Any], held: str) -> dict[str, Any] | None:
        """How did the record the previous run left open END, if the printer can prove it is THAT print's end?

        Two proofs, and nothing else counts. (1) The printer's own job history has a finished row for the
        record's job id: that row is the answer, whatever the printer's current state says. (2) The printer
        reports an end (`REPORTED_ENDS`) for a job whose file is the record's file. A printer that merely reads
        "idle", or reports an end for a different file, proves nothing about this record: it comes back None and
        the record is closed `not_observed` rather than given an end it was not shown. Never raises, read-only."""
        lg = self.ledger
        try:
            info = lg.print_info(held) or {}
            key, pfile = info.get("printer_job_id"), info.get("printer_file")
            if key and ":" in key and self._history is not None:
                want = key.split(":", 1)[1]
                try:
                    rows = await asyncio.wait_for(self._history(pid), IDENT_TIMEOUT_S)
                except asyncio.CancelledError:
                    raise
                except Exception as e:   # noqa: BLE001 - no history is not "no answer": the state below may still prove it
                    log.debug("no job history for %s: %s: %s", pid, type(e).__name__, e)
                    rows = None
                for r in rows or []:
                    if str(r.get("job_id")) == want:
                        end = self._HISTORY_END.get(str(r.get("status")))
                        if end:
                            return {"end_state": end, "source": "reconciled"}
                        break
            file_now = (p.get("job") or {}).get("file") or ""
            if p["state"] in REPORTED_ENDS and pfile and file_now == pfile:
                return {"end_state": p["state"], "source": "printer"}
            return None
        except asyncio.CancelledError:
            raise
        except Exception as e:   # noqa: BLE001 - asking must never touch recording or printing
            log.debug("no verdict for the held record %s on %s: %s: %s", held, pid, type(e).__name__, e)
            return None

    @staticmethod
    def _observed_from(tr: _Track, ident: dict[str, Any] | None, now: float) -> str:
        """Did this hub watch the print BEGIN? Yes when it saw the printer idle and then start, or when it first
        saw the print within START_SEEN_S of the printer's own start. Otherwise the hub joined mid-print: what it
        holds is a partial observation, and it says so rather than reading as a complete run."""
        if tr.saw_inactive:
            return "start"
        se = (ident or {}).get("started_epoch")
        return "start" if se is not None and 0 <= now - se <= START_SEEN_S else "mid_print"

    def _span_lo(self, ident: dict[str, Any] | None) -> float | None:
        start = (ident or {}).get("started_epoch")
        if start is None:
            return None
        return max(start - START_SKEW_S, (ident or {}).get("prev_end_epoch") or float("-inf"))

    def _legacy_starts(self, pid: str, file: str, ident: dict[str, Any] | None) -> tuple[float, ...]:
        """Start instants of recordings of this file, from before the printer's id was captured, that began inside
        the printer's span for this job: the proof a ledger attempt of the same instant was this file."""
        lo = self._span_lo(ident)
        if lo is None or not (ident or {}).get("key"):
            return ()
        return tuple(_parse_iso(r["started_at"]).timestamp()
                     for r in self.store.legacy_jobs_in_span(pid, file, lo, None))

    def _stamp_legacy_recordings(self, pid: str, file: str, ident: dict[str, Any], keep: str | None) -> None:
        lo = self._span_lo(ident)
        if lo is None:
            return
        rows = [r for r in self.store.legacy_jobs_in_span(pid, file, lo, None) if r["job_id"] != keep]
        if rows:
            first = _parse_iso(rows[0]["started_at"]).timestamp()
            obs = "start" if 0 <= first - ident["started_epoch"] <= START_SEEN_S else "mid_print"
            self.store.stamp_jobs([r["job_id"] for r in rows], ident["key"], obs)

    def _adopt_identity(self, p: dict[str, Any], tr: _Track, ident: dict[str, Any], now_dt: datetime) -> None:
        """The printer's id was learned AFTER the print began (its history row was not written yet, or the read
        failed). Put it on what is already open and fold in any earlier pieces. Never raises."""
        try:
            pid, file = p["id"], (p.get("job") or {}).get("file") or ""
            if self.ledger is not None:
                live = self.ledger.live_attempt(pid)
                if live:
                    self.ledger.note_print(live, printer_job_id=ident["key"], printer_file=file,
                                           printer_start_epoch=ident.get("started_epoch"))
                    self.ledger.continue_print(live, ident, file=file, layer=(p.get("job") or {}).get("layer"),
                                               now_epoch=now_dt.timestamp(),
                                               legacy_starts=self._legacy_starts(pid, file, ident))
            if tr.job_id:
                self.store.stamp_jobs([tr.job_id], ident["key"], tr.obs)
                self._stamp_legacy_recordings(pid, file, ident, tr.job_id)
        except Exception as e:   # noqa: BLE001
            self.last_error = f"identity {p.get('id')}: {type(e).__name__}: {e}"
            log.warning("adopting the printer's job id failed: %s", e)

    def _fire(self, printer: dict[str, Any], event: str) -> None:
        """Tell whoever is listening that a print changed state. NEVER RAISES.

        Same contract as `_ledger_step` itself: a problem in a listener (the push sender, today)
        must not stop the recording or touch the print. A failure to SEND is reported by the sender,
        which records it where `/health` shows it -- the swallow here is only for a listener that
        throws, which is a bug in the listener and not a lost alert.

        ONE COUPLING, STATED SO IT IS NOT A SURPRISE LATER: this fires from `_ledger_step`, and the
        tick only calls that `if self.ledger is not None` (see the call site). So a hub running with
        the print Ledger disabled sends no notifications either. That is deliberate rather than
        overlooked -- the alternative is a second copy of the start/pause/resume/end detection, and
        two detectors that can disagree about when a print ended is a worse problem than this
        dependency. Production always has a Ledger (`hub.build_context` always constructs one).
        """
        if self._on_print_event is None:
            return
        loop = self._loop
        if loop is not None and loop.is_running() and not self._on_loop_thread(loop):
            # THE REAL TICK GETS HERE FROM A WORKER THREAD, AND THAT SILENTLY DROPPED EVERY TRANSITION PUSH.
            # `_ledger_step` runs under `asyncio.to_thread`, and the production listener
            # (`PrintNotices.on_print_event`) schedules its send with `get_running_loop()`, which has no
            # answer in a worker thread: it logged at DEBUG that there was "no event loop" and returned.
            # So a paused print never went to the lock screen on the transition, a RESUME never did, and
            # neither did a finish or a start. Seen: a Bambu A1 resumed five times in just over an hour
            # UTC and the hub pushed nothing for any of them; the card kept saying Paused until the next
            # ten-minute paused-card refresh. The tests all called `_ledger_step` on the loop thread, which
            # is the one place the listener works. Hand the event to the loop instead.
            try:
                loop.call_soon_threadsafe(self._deliver, dict(printer), event)   # a copy: the loop reads it later
            except RuntimeError:     # the loop closed between the check and the call (shutdown)
                log.warning("the event loop is gone, so %s for %s was not announced", event, printer.get("id"))
            return
        self._deliver(printer, event)

    @staticmethod
    def _on_loop_thread(loop: asyncio.AbstractEventLoop) -> bool:
        try:
            return asyncio.get_running_loop() is loop
        except RuntimeError:
            return False

    def _deliver(self, printer: dict[str, Any], event: str) -> None:
        try:
            self._on_print_event(printer, event)
        except Exception:
            log.exception("a print-event listener raised for %s on %s", event, printer.get("id"))

    def _ledger_step(self, p: dict[str, Any], active: bool, recording_id: str | None, now_dt: datetime,
                     mesh: dict[str, Any] | None = None, ident: dict[str, Any] | None = None,
                     observed_from: str | None = None, verdict: dict[str, Any] | None = None,
                     held: str | None = None) -> None:
        """Open an attempt when a printer starts printing; finish it when it stops (or the file changes).
        Never raises: a Ledger problem must not touch recording or printing."""
        lg = self.ledger
        try:
            pid, st = p["id"], p["state"]
            job = p.get("job") or {}
            file = job.get("file") or ""
            live = lg.live_attempt(pid)
            if held and not live and not active:
                # A record the PREVIOUS run left open, on this run's first sight of a printer that is online and
                # not printing. It is not "live" (this run never saw it start), but it is closed by exactly the
                # same rule as one that is: on evidence. The one difference is the end TIME, which we do not know.
                live = held
            else:
                held = None
            online = bool(p.get("online", True))
            # Has a DIFFERENT print already begun on this tick, with no inactive tick in between? Two ways to
            # know: the file changed, or the printer's own print clock went backwards (`print_boundary`).
            fresh = self._began_new_print(pid, job, active)
            # ABSENCE OF EVIDENCE IS NOT AN OUTCOME, AND THIS IS WHERE MOST OF THE USER'S HISTORY WAS LOST.
            #
            # `active` is `state in ACTIVE_STATES and online`, so ONE tick with the printer unreachable made it
            # false and the branch below finished the print. The hub serves a `blank_printer` with
            # `online: False` / `state: "offline"` for as long as a driver is reconnecting, which is seconds --
            # so a Wi-Fi blip, a printer reboot, or a driver reconnect ENDED THE RECORD of a print that was
            # still running, and the next tick opened a second one. That is the same reading that produced the
            # false "Lost track" on his lock screen.
            #
            # A print is finished only on EVIDENCE: either we can see the printer and it says it is not
            # printing, or a different print has demonstrably begun (`fresh`). While we cannot see it we hold
            # the record open and remember when we lost sight, and `note_unreachable` below puts the gap in the
            # record when sight returns. A print record must survive everything except the print ending.
            #
            # If the printer never comes back, the record stays open until the next hub start, where
            # `close_orphans` closes it honestly -- and the reconciler can still ask the printer afterwards.
            # That is strictly better than closing it now on no evidence at all.
            # `st not in REPORTED_ENDS` so a printer's OWN word for the end always closes the record, whatever
            # the `online` flag happens to say. A reported end is positive evidence from the printer itself,
            # which is the one thing that should never be held back; holding it would be the opposite mistake
            # to the one above, and just as expensive.
            if live and not online and not fresh and st not in REPORTED_ENDS:
                self._blind.setdefault(pid, now_dt.timestamp())
                return
            blind_from = self._blind.pop(pid, None)
            if blind_from is not None and live and blind_from <= now_dt.timestamp():
                lg.note_unreachable(live, blind_from, now_dt.timestamp())
            if live and (not active or fresh) and st not in REPORTED_ENDS and not held:
                # THE HUB IS ABOUT TO END A RECORD ON NO WORD FROM THE PRINTER. Say why, with the numbers, because it
                # did this twice to a healthy 31 h SV08 print (02:10Z and 03:28Z) and afterwards NOTHING recorded
                # which reading caused it: not the log, not the ledger. Every candidate (file changed, print clock
                # retreated, layer retreated, printer read as not printing) leaves the same trace behind, so the next
                # occurrence has to leave the evidence itself.
                seen = self._lg_seen.get(pid) or {}
                log.warning("ending %s's record with no end reported by the printer: state=%s active=%s online=%s "
                            "fresh=%s file=%r (record opened on %r) print_s %s -> %s layer %s -> %s",
                            pid, st, active, online, fresh, file, self._lg_file.get(pid), seen.get("print_s"),
                            job.get("print_duration_s"), seen.get("layer"), job.get("layer"))
            if live and (not active or fresh):
                # HOW IT ENDED, AND HOW WE KNOW -- three different facts that used to be one word, "unknown".
                # `st` is only the printer's word when the printer actually reported an end; on a reconnect it
                # is "idle", and on a back-to-back print (`fresh`) it is the NEW print's "printing".
                # `verdict` is what the printer's own job history said about THIS job, read on reconnect.
                if held:
                    # `st` is the printer's CURRENT state and may belong to another job: only the verdict, which
                    # `_held_verdict` has tied to this record, may name its end.
                    if verdict and verdict.get("end_state") in REPORTED_ENDS:
                        end_state, source = verdict["end_state"], verdict.get("source", "reconciled")
                    else:
                        end_state, source = None, "not_observed"
                elif st in REPORTED_ENDS:
                    end_state, source = st, "printer"
                elif verdict and verdict.get("end_state") in REPORTED_ENDS:
                    end_state, source = verdict["end_state"], "reconciled"
                else:
                    end_state, source = None, "not_observed"
                if end_state == "complete":
                    outcome = "success"
                elif end_state == "error":
                    outcome = "failed"
                elif end_state == "cancelled":
                    # who cancelled is only known if a stop of ours went out during this attempt
                    stops = [c for c in (lg.attempt(live) or {}).get("commands", [])
                             if c["action"] == "stop" and str(c["result"]).startswith("sent")]
                    outcome = "cancelled_by_user" if stops else "unknown"
                else:
                    outcome = "unknown"
                # The printer's final clocks, and a pause still open when it ended is closed here. WHOSE clocks
                # matters: when a new print has already begun on this tick (`fresh`), the numbers in `job` are
                # the NEW print's and are tiny, and `note_time` OVERWRITES `print_s` -- writing them here would
                # understate the finishing print's printing time by its whole duration. The last values seen
                # while the old print was still the live one are its real final ones.
                last = (self._lg_seen.get(pid) or {}) if fresh else {
                    "print_s": job.get("print_duration_s"), "total_s": job.get("total_duration_s"),
                    "layer": job.get("layer")}
                if not held:     # a held record's clocks are the previous run's; this tick's `job` is not its
                    lg.note_time(live, print_s=last.get("print_s"), total_s=last.get("total_s"))
                    lg.sync_pause(live, False, at_epoch=now_dt.timestamp(), layer=last.get("layer"),
                                  print_s=last.get("print_s"), total_s=last.get("total_s"))
                lg.finish_attempt(live, outcome, ended_at=now_dt, recording_id=recording_id,
                                  end_time_unknown=bool(held), **_failed_at(outcome, last, held))
                lg.note_end_state(live, end_state, source=source)
                # TWO LISTENERS, ONE BUZZ, AND THEY DO DIFFERENT JOBS.
                #
                # `_ask_how_it_went` sends THE print-finished notification, with the "how was it?"
                # prompt attached -- the comment on `PUSH_EVENT` above is explicit that whoever adds
                # a plain "your print finished" push must not send a second one beside it. So
                # `print_notices` deliberately does NOT send an alert for a terminal event; it only
                # ends the lock-screen tile, which nothing else does. One buzz, one tile ending.
                #
                # ONLY A STATE THE PRINTER ITSELF REPORTED REACHES EITHER, and the default used to
                # be `print_error`, which was wrong in two ordinary cases:
                #
                # * A printer that goes offline mid-print -- a Wi-Fi blip, a reboot -- reaches here
                #   with `st` of "offline" or "idle", because `active` is false. The print is
                #   usually still running. It was announced as "Print failed … stopped", the
                #   lock-screen tile was ended with outcome `failed`, and its push token was
                #   dropped, while the printer carried on printing.
                # * A back-to-back print (`fresh`) reaches here with `st == "printing"`, because
                #   the NEW print's state is what is in `p`. A clean finish read as a failure.
                #
                # `REPORTED_ENDS` is the hub's own answer to the same question (`print_identity.py`)
                # and the Ledger already records anything else as outcome `unknown`.
                # `end_state`, not `st`: a verdict recovered from the printer's own history on reconnect is just
                # as real an end as one seen live, so it asks him how it went and it ENDS THE LOCK-SCREEN TILE.
                # Leaving the tile running for a print the printer has already finished is how a stale tile
                # outlives its print, and until now a print that ended while the hub was blind never got here
                # with a reported end at all.
                self._ask_how_it_went(live, p, outcome, job, end_state)
                if end_state in REPORTED_ENDS:
                    self._fire(p, {"complete": "print_complete", "error": "print_error",
                                   "cancelled": "print_cancelled"}[end_state])
                self._lg_eta.pop(pid, None)
                self._presence.pop(pid, None)
                self._lg_seen.pop(pid, None)
                live = None
            if active and not live:
                self._lg_file[pid] = file
                mats = [{"slot": m.get("slot"), "type": m.get("type"), "brand": m.get("brand"),
                         "colour": m.get("colour_hex"), "spool_id": m.get("spool_id")} for m in (p.get("materials") or []) if m.get("active")]
                chamber = (p.get("temps") or {}).get("chamber")
                live = lg.start_attempt(
                    pid, started_at=now_dt, family=p.get("family"), brand=p.get("brand"), model=p.get("model"),
                    # THE COLUMN THAT NOTHING WROTE. `firmware_version` has been in IDENTITY_FIELDS and in the
                    # attempts table all along, is read by `ask/why.py` and shown by `JobDetailLogic`, and the
                    # only writer anywhere in the tree was a test fixture — so the job-detail firmware row has
                    # always been blank. The driver now keeps `software_version` from the `/printer/info` call
                    # it already made, so there is finally a value to record. It is recorded AT THE START of
                    # the attempt on purpose: a firmware update mid-print would make the end-of-print reading
                    # describe a machine that did not print the job.
                    firmware_version=p.get("firmware"),
                    materials=mats, **(mesh or {}),
                    chamber_temp_at_start=chamber.get("current") if isinstance(chamber, dict) else None)
                if live:
                    # The printer's own id for this print, and whether the hub watched it begin. THEN: is this the
                    # continuation of a print the hub already has a record of (it restarted mid-print)? If so, fold
                    # the earlier pieces into this one and the whole print reads as one record.
                    lg.note_print(live, printer_job_id=(ident or {}).get("key"), printer_file=file,
                                  observed_from=observed_from,
                                  printer_start_epoch=(ident or {}).get("started_epoch"))
                    lg.continue_print(live, ident, file=file, layer=job.get("layer"), now_epoch=now_dt.timestamp(),
                                      legacy_starts=self._legacy_starts(pid, file, ident),
                                      print_s=job.get("print_duration_s"))
                    # ONLY WHEN THE HUB WATCHED IT BEGIN. `observed_from` is "mid_print" when the
                    # hub joined a print already running -- which is every hub restart during a
                    # print -- and "Print started" for a print begun hours ago is a lie with a
                    # timestamp on it. Inside `if live:` as well, so an attempt that did not open
                    # does not announce one.
                    if observed_from == "start":
                        self._fire(p, "print_started")
            if live and active:
                # every tick, so a pause is caught within a tick and a restart mid-pause carries the one pause over
                seen = self._lg_seen.get(pid)
                words, alert_ids = new_printer_words(p.get("alerts"), (seen or {}).get("alert_ids"))
                # What the driver read from the printer's own log and sensor when the pause began (moonraker.explain_pause).
                cause = p.get("pause_cause") if isinstance(p.get("pause_cause"), dict) else {}
                # The hub's plain-English reason (pause_reason.py) wins when it is a SPECIFIC one: the printer's own
                # clog/runout/error words, a filament change or a sensor. A bare pause command, a macro with no words,
                # a hub-sent pause (the ledger records that from its own commands) and "unknown" add nothing here.
                reason = p.get("pause_reason") if isinstance(p.get("pause_reason"), dict) else {}
                if reason.get("kind") in pause_reason.SPECIFIC_KINDS and reason.get("text"):
                    cause = {"source": "pause_reason", "text": reason["text"]}
                lg.sync_pause(live, st == "paused", at_epoch=now_dt.timestamp(), layer=job.get("layer"),
                              print_s=job.get("print_duration_s"), total_s=job.get("total_duration_s"),
                              printer_said=words if seen is not None else None,
                              observed=cause if seen is not None and cause.get("source") else None,
                              checked=cause.get("checked") if seen is not None else None)
                # ONLY ON THE TRANSITION, AND ONLY WITH A PREVIOUS OBSERVATION TO COMPARE AGAINST.
                #
                # The first condition stops a banner every tick for as long as a print stays paused.
                # The second stops one on the FIRST tick of an attempt: `_lg_seen` is empty then, so
                # a missing entry read as "was not paused" announced a pause on every hub restart
                # during a paused print. A pause that happens on the very first tick we see a print
                # is missed, which is the same tick it started and vanishingly rare -- far cheaper
                # than a false banner every time the hub is restarted.
                if seen is not None and (st == "paused") != bool(seen.get("paused")):
                    self._fire(p, "print_paused" if st == "paused" else "print_resumed")
                # What this print was last seen at, for the NEXT tick to compare against: it is how a boundary is
                # noticed, and it is the finishing print's own final clocks when one turns up mid-tick.
                self._lg_seen[pid] = {"print_s": job.get("print_duration_s"), "at": now_dt.timestamp(),
                                      "total_s": job.get("total_duration_s"), "layer": job.get("layer"),
                                      # Carried so the next tick can tell a pause TRANSITION from a
                                      # print that has simply been paused for a while.
                                      "paused": st == "paused", "alert_ids": alert_ids}
            if live and active and now_dt.timestamp() - self._presence.get(pid, 0.0) >= PRESENCE_EVERY_S:
                self._presence[pid] = now_dt.timestamp()
                lg.touch(live, file=file, layer=job.get("layer"), at_epoch=now_dt.timestamp(),
                         print_s=job.get("print_duration_s"))
                lg.note_time(live, print_s=job.get("print_duration_s"), total_s=job.get("total_duration_s"))
            eta = job.get("eta_at")
            if live and active and eta and self._lg_eta.get(pid) != eta:
                self._lg_eta[pid] = eta
                lg.record_eta(live, eta, job.get("eta_method") or "printer")
        except Exception as e:
            self.last_error = f"ledger {p.get('id')}: {type(e).__name__}: {e}"
            log.warning("ledger step failed: %s", e)

    def _ask_how_it_went(self, attempt_id: str, p: dict[str, Any], outcome: str, job: dict[str, Any],
                         end_state: str | None) -> None:
        """Open the "how was it?" ask for a print that has just ended. Best-effort; never touches the print path.

        THE TEST IS THE PRINTER'S OWN REPORTED STATE, NOT THE ATTRIBUTED OUTCOME, and getting that wrong cost a
        whole class of print. `outcome` is "unknown" for TWO completely different situations:

          * the hub restarted or the printer dropped off the network -- the print may well still be running, and
            asking here would spend its ONE ask on a fragment and never ask about the real end;
          * the printer reported `cancelled` but nothing of OURS stopped it, so the ledger cannot say WHO cancelled.

        The second is a print stopped at the printer's own panel, which is exactly the case the user asked to be offered help
        with. Gating on `outcome != "unknown"` silently skipped every one of them. `end_state` is the printer's own word
        (`REPORTED_ENDS`), recorded by `note_end_state`, and a reported end is a real end.

        Called inside `_ledger_step`'s try/except, which already swallows and records, so a store problem cannot
        interrupt recording or printing.
        """
        if self.asks is None or end_state not in REPORTED_ENDS:
            return
        a = self.ledger.attempt(attempt_id) if self.ledger is not None else None
        if a is None:
            return
        layer = job.get("layer") if isinstance(job.get("layer"), int) else None
        name = p.get("name") or p.get("model") or "Your printer"
        ask = self.asks.open_ask(a, name, layer=layer, end_state=end_state)
        # Only a NEWLY opened ask is worth a notification. `already` means this print has been asked about before,
        # and pushing again would be the nag the store exists to prevent -- the constraint stops the second PROMPT,
        # so this has to stop the second BUZZ.
        if not ask or ask.get("already"):
            return
        # A PRINTER THAT STOPPED ITSELF HAS ITS OWN, URGENT, ALERT (shutdown_incident). The ordinary "stopped this print / the
        # printer reported it as failed" sent beside it is what read as routine and let the bed cool unnoticed, so it is not
        # sent: the ask row above is already the once-per-print marker, and one loud message beats two.
        if end_state == "error" and self._incidents is not None and self._incidents.is_open(str(p.get("id") or "")):
            return
        # NO QUESTION. This is still THE print-finished notification, but it only SAYS what happened: no "How did it come
        # out?", no answer buttons, no `ask` flag for the app to turn into a card. The ask row above stays only as the
        # once-per-print marker that stops a second buzz for the same print.
        where = f" at layer {layer}" if isinstance(layer, int) and layer > 0 else ""
        title, body = {"complete": (f"{name} finished a print.", "It is done and ready to take off the bed."),
                       "error": (f"{name} stopped this print{where}.", "The printer reported it as failed."),
                       "cancelled": (f"{name}: print cancelled{where}.", "")}[end_state]
        self._ask_pushes.append({"event": PUSH_EVENT.get(end_state, "print_complete"),
                                 "title": title, "body": body,
                                 "collapse_id": ask["print_key"],
                                 "data": {"print": ask["print_key"],
                                          "printerId": str(p.get("id") or "")}})

    def _end(self, pid: str, tr: _Track, outcome: str, now_dt: datetime) -> None:
        if self.plate_watch is not None:
            self.plate_watch.forget(pid)
        if tr.job_id:
            self.store.end_job(tr.job_id, outcome, now_dt)
        if tr.acquired and self._release:
            self._release(tr.acquired)
        tr.job_id, tr.acquired = None, None

    async def _send_ask_pushes(self) -> None:
        """Send the notifications queued by `_ask_how_it_went`, which runs in a worker thread and cannot await.

        Drained here rather than fired and forgotten: a bare `create_task` can be garbage-collected before it runs and
        swallows its own exception, so a push that silently never happened would look exactly like a push the user ignored.
        A failure is logged and the queue is cleared either way -- the ask itself is already safely on disk, so a missed
        notification costs a buzz, never the question.
        """
        queued, self._ask_pushes = self._ask_pushes, []
        if self._push is None:
            return
        for msg in queued:
            try:
                sent = await self._push.send(**msg)
            except Exception as e:                      # a push problem is never a recording problem
                log.warning("how-was-it push failed: %s: %s", type(e).__name__, e)
                self._account_push(lambda a, ev=msg["event"], e=e: a.account_error(ev, getattr(e, "reason", "") or str(e)))
                continue
            self._account_push(lambda a, ev=msg["event"], s=sent: a.account_send(ev, s))

    def _account_push(self, call: Any) -> None:
        """Hand the outcome to whoever keeps the books (`PrintNotices`). Never raises into the tick."""
        if self._push_account is None:
            return
        try:
            call(self._push_account)
        except Exception:
            log.exception("could not record the outcome of a push")

    async def tick(self) -> None:
        if self._kill():
            self.store.writing = False  # kill switch: recorder stops entirely
            for pid, tr in self._tracks.items():
                if tr.acquired and self._release:
                    self._release(tr.acquired)
                    tr.acquired = None
            return
        # Remembered so `_fire` can hand an event back to this loop from the worker thread the ledger step runs in.
        self._loop = asyncio.get_running_loop()
        now = self._clock()
        now_dt = datetime.fromtimestamp(now, timezone.utc)
        if now - self._last_cap >= CAP_EVERY_S:
            self._last_cap = now
            await asyncio.to_thread(self.store.apply_cap, now_dt)
        try:
            printers = await asyncio.wait_for(self._sources(), SOURCES_TIMEOUT_S)
        except asyncio.TimeoutError:
            # Reading the printers hung. Nothing can be recorded this pass, and the watchdog will say so if it goes on.
            self.last_error = f"reading the printers took longer than {SOURCES_TIMEOUT_S:.0f} s"
            log.error("recorder: %s", self.last_error)
            printers = []
        for p in printers:
            await self._guarded_printer(p, now, now_dt)
        await self._sweep_orphans(now)
        await self._send_ask_pushes()

    async def _guarded_printer(self, p: dict[str, Any], now: float, now_dt: datetime) -> None:
        """ONE PRINTER'S PASS, WALLED OFF FROM THE OTHERS. Previously, a single await that never returned (a camera, a
        status read) held the whole loop, so a Bambu camera dropping stopped recording on all three printers and
        nothing logged a word. Now each printer has a deadline, and whatever goes wrong is recorded as that printer's
        fault and the next printer still gets its turn."""
        pid = str(p.get("id") or "?")
        try:
            await asyncio.wait_for(self._tick_printer(p, now, now_dt), PRINTER_DEADLINE_S)
        except asyncio.CancelledError:
            if self._cancelled_on_purpose():
                raise
            self.last_error = f"{pid}: a cancellation reached the recorder from inside a printer's pass"
            log.error("recorder: %s", self.last_error)
        except asyncio.TimeoutError:
            self.last_error = f"{pid}: its pass took longer than {PRINTER_DEADLINE_S:.0f} s and was abandoned"
            self.stalls += 1
            log.error("recorder: %s", self.last_error)
        except Exception as e:   # one printer's bug must not stop the others being recorded
            self.last_error = f"{pid}: {type(e).__name__}: {e}"
            log.exception("recorder pass failed for %s", pid)

    async def _tick_printer(self, p: dict[str, Any], now: float, now_dt: datetime) -> None:
        pid, st = p["id"], p["state"]
        self._tick_epoch = now_dt.timestamp()
        # Extra cameras (extra_cameras.py) are for looking at, not for recording: the recorder keeps its one camera per printer.
        cams = [c for c in (p.get("cameras") or []) if not c.get("extra")]
        tr = self._tracks.setdefault(pid, _Track())
        tr.name = str(p.get("name") or tr.name or "")
        tr.family = str(p.get("family") or tr.family or "")
        job = p.get("job") or {}
        layer = job.get("layer")
        online = p.get("online", True)
        tr.online = bool(online) and st != "offline"
        active = st in ACTIVE_STATES and online
        if self._filament is not None:
            try:
                await self._filament(p)
            except Exception as e:   # reel bookkeeping must never touch recording or printing
                self.last_error = f"filament {pid}: {type(e).__name__}: {e}"
        if self._on_conditions is not None:
            # BEFORE the `active` gates below, deliberately: a printer the hub cannot reach is not
            # active, has no job and has no camera, so everything after this point skips it. It is
            # the one printer that most needs someone to speak for it.
            try:
                await self._on_conditions(p)
            except Exception as e:   # telling him must never touch recording or printing
                self.last_error = f"conditions {pid}: {type(e).__name__}: {e}"
                log.exception("the condition listener raised for %s", pid)
        if self._incidents is not None:
            # BEFORE the ledger step below, deliberately: the ledger closes the print on this same tick and
            # `_ask_how_it_went` must already know the printer STOPPED ITSELF, so the ordinary passive "print failed" is held
            # back for the urgent alert. `observe` never raises. `tr.last_state` is the previous tick's state.
            await self._incidents.observe(p, tr.last_state)
        file_now = job.get("file") or ""
        # The SAME file started again with no inactive tick in between is a new print, and the only thing that
        # says so is the printer's own clock going backwards. Without this the identity below is never
        # re-asked, so the old print's id stays on the track and two prints become one record.
        began = tr.ident_file == file_now and self._began_new_print(pid, job, active)
        if online and not active and self.plate_watch is not None:
            # Reachable and definitely not printing: any plate episode, including one preloaded at start-up that
            # no frame ever confirmed, is over. NOT when offline: a blip says nothing about the print.
            self.plate_watch.forget(pid)
        if not active:
            tr.ident, tr.ident_file, tr.ident_tries = None, None, 0
            tr.saw_inactive = bool(online)        # offline is a gap in our sight: a start in it was not witnessed
        elif tr.ident_file != file_now or began:
            # first sight of this print by this run of the hub (or a new file, or a new print of the same
            # file): ask the PRINTER which print it is
            tr.ident = await self._capture_identity(pid)
            tr.ident_file, tr.ident_tries, tr.ident_at = file_now, 1, now
            if began:
                # The hub held the old print on one tick and this one on the next, so it DID watch this print
                # begin -- better evidence than the idle tick `saw_inactive` normally stands for.
                tr.saw_inactive = True
            tr.obs = self._observed_from(tr, tr.ident, now)
        if self.ledger is not None:   # same transition point as the recording below, but needs no camera
            mesh = None
            if self._starting_attempt(p, active):
                mesh = {**await self._capture_mesh(pid), **await self._capture_nozzle(pid),
                        **await self._capture_settings(pid)}
            # ONLY when a record is about to be closed on no evidence, and only once per close: the printer
            # is reachable again (so there is something to ask) but it is not printing, or a different
            # print has started. A printer we still cannot see is never asked -- its record is held, not
            # closed -- so a drop costs no extra reads of anything.
            verdict = None
            if self._closing_blind(pid, p, active):
                verdict = await self._capture_verdict(pid, p, active)
            held = None
            if online and pid not in self._settled and not self.ledger.live_attempt(pid):
                # THIS RUN'S FIRST SIGHT OF THIS PRINTER. If it is printing, `start_attempt` + `continue_print`
                # below fold the held record into the print; if not, the held record is settled here, on
                # what the printer says, and not before.
                self._settled.add(pid)
                if not active:
                    held = await asyncio.to_thread(self.ledger.held_attempt, pid)
                    if held:
                        verdict = await self._held_verdict(pid, p, held)
            if mesh and mesh.get("settings_status") in SETTINGS_RETRYABLE:
                mesh["settings_status"] = "pending"      # "not read YET": a later tick will try (`_settings_followup`)
            await asyncio.to_thread(self._ledger_step, p, active, tr.job_id, now_dt, mesh, tr.ident, tr.obs,
                                    verdict, held)
            if mesh and mesh.get("settings_status") == "pending":
                live_now = self.ledger.live_attempt(pid)
                if live_now:
                    self._settings_wait[pid] = {"attempt": live_now, "reads": 0, "next_at": 0.0,
                                                "since": now_dt.timestamp()}
            await self._settings_followup(pid, active, online, now_dt.timestamp())
        await self._retry_identity(p, tr, active, now, now_dt)

        # `began` closes the recording too. Without it the ledger would open a second attempt while the camera kept
        # filing frames of the new print under the old print's recording. A PRINTER THE HUB CANNOT SEE IS NOT A PRINT
        # THAT HAS ENDED. `active` is false for an offline printer, so this branch used to finish the recording on
        # the first unreachable tick and the next tick opened a second one: one A1 print became SIX recordings, five
        # of them `unknown`, cut every six hours at the minute a neighbouring job on the same Mac knocks the printers
        # off the network for about 80 s. The ledger above was taught this; this is the same rule for the recording.
        # Hold it open and let `last_state` carry the gap onto the record as "-> offline" / "offline ->". It still
        # closes the moment there is EVIDENCE: the printer back and not printing, the printer's own word for an end,
        # or a different print. If the printer never returns the recording stays open until the next hub start,
        # exactly like the ledger's.
        blind = bool(tr.job_id) and not online and not began and st not in REPORTED_ENDS
        if tr.job_id and not blind and (not active or began or (job.get("file") and job["file"] != tr.file)):
            outcome = st if st in ("complete", "cancelled", "error") else "unknown"
            if st in ("complete", "cancelled", "error"):
                tr.burst_until = now + BURST_DURATION_S  # capture the final frames below
                await self._capture(pid, cams, tr, tr.job_id, layer, st, now_dt, force=True)
            # "print ended" IS THE PRINTER'S WORD, NEVER THE HUB'S GUESS. The recording closing with no end reported
            # ("unknown") is bookkeeping, and used to put "print ended: unknown" on a print that was still running
            # (SV08, layer 26/109). The outcome pill carries the rest; no flag is filed for it.
            if outcome != "unknown":
                self.store.add_flag(tr.job_id, now_dt, layer, "state", f"print ended: {outcome}")
            self._end(pid, tr, outcome, now_dt)
        if active and not tr.job_id and cams:
            tr.file = job.get("file") or ""
            tr.camera_id = cams[0]["id"]
            key = (tr.ident or {}).get("key")
            resumed = self.store.reopen_job(pid, key) if key else None
            if resumed:
                # the printer says this is the print we were already recording: one record, not a second
                tr.job_id = resumed
                # NO FLAG: the hub restarting, or joining a recording it already held, is not a thing that happened to
                # the PRINT. ~20 deploys in one day put 23 "recording resumed after a hub restart" flags on one SV08
                # job. The user reads this list; it carries pauses, errors, filament and skips.
                self._jobs_held_here.add(resumed)
            else:
                # A print JOINED part way through starts when the PRINTER says it did, not when the hub first saw it:
                # history said "Printing now · <1m" for a print two hours in (real-maker check).
                se = (tr.ident or {}).get("started_epoch")
                started = (datetime.fromtimestamp(se, timezone.utc)
                           if tr.obs == "mid_print" and isinstance(se, (int, float)) and 0 < se <= now else now_dt)
                tr.job_id = self.store.start_job(pid, cams[0]["id"], tr.file, started, printer_job_id=key,
                                                 observed_from=tr.obs)
                self._jobs_held_here.add(tr.job_id)
            if key:
                self._stamp_legacy_recordings(pid, tr.file, tr.ident, tr.job_id)
            tr.last_capture = 0.0
            # THE WATCHDOG'S CLOCK for this recording: from now, and with the PREVIOUS print's last frame forgotten, or a
            # first frame that fails (a camera slow to wake) reads as "no picture for 28 million minutes".
            tr.began_at, tr.last_wrote = now, 0.0
            if self._acquire and self._persistent(cams[0]["id"]):
                self._acquire(cams[0]["id"])
                tr.acquired = cams[0]["id"]
        if tr.job_id:
            # "offline" is the HUB losing sight of the printer (a deploy, a Wi-Fi blip), not a print event: no flag.
            if tr.last_state and st != tr.last_state and "offline" not in (st, tr.last_state):
                kind = "pause" if st == "paused" else "error" if st == "error" else "state"
                self.store.add_flag(tr.job_id, now_dt, layer, kind, f"{tr.last_state} -> {st}")
                tr.burst_until = now + BURST_DURATION_S
            for a in p.get("alerts") or []:
                if a["level"] == "error" and a["id"] not in tr.seen_alerts:
                    tr.seen_alerts.add(a["id"])
                    self.store.add_flag(tr.job_id, now_dt, layer, "error", a["text"])
                    tr.burst_until = now + BURST_DURATION_S
            await asyncio.to_thread(self._close_plate_episode, p, tr, layer, now_dt)
            interval = BURST_INTERVAL_S if now < tr.burst_until else FRAME_INTERVAL_S
            if now - tr.last_capture >= interval:
                await self._capture(pid, cams, tr, tr.job_id, layer, st, now_dt)
        tr.last_state = st
        self._title_followup(pid, tr, job, active, now)      # last: the recording for this print exists by now

    def _close_plate_episode(self, p: dict[str, Any], tr: _Track, layer: int | None, now_dt: datetime) -> None:
        """A "plate looks empty" error flag the printer has since disproved must not stay a live red ERROR in the
        history. When the alert has been gone for CLEARED_AFTER_TICKS ticks but the job's newest plate flag still says
        "empty" (the hub restarted, or the print carried on without the camera ever saying "occupied again"), write the
        same "occupied again" flag the watch itself writes, so the apps show the episode as cleared."""
        from . import plate_watch as pw
        try:
            if any(str(a.get("id", "")).startswith(pw.PLATE_ALERT_ID) for a in p.get("alerts") or []):
                tr.plate_absent_ticks = 0
                return
            tr.plate_absent_ticks += 1
            if tr.plate_absent_ticks != pw.CLEARED_AFTER_TICKS:
                return                                   # check once per absence, not every tick
            if pw.episode_unresolved(self.store.flags_of(tr.job_id)):
                self.store.add_flag(tr.job_id, now_dt, layer, "state", f"{pw.BACK_FLAG_PREFIX}.")
        except Exception:
            log.exception("could not close the plate-empty episode for %s", p.get("id"))

    async def _retry_identity(self, p: dict[str, Any], tr: _Track, active: bool, now: float, now_dt: datetime) -> None:
        """A print whose id we do not have yet: ask again a few times. The printer writes its history row a moment
        after the print starts, and a read can fail, so one miss at the first tick must not condemn the print to
        the fallback for good."""
        if (not active or tr.ident_file is None or (tr.ident or {}).get("key") or self._identity is None
                or tr.ident_tries >= IDENT_RETRIES or now - tr.ident_at < IDENT_RETRY_S):
            return
        tr.ident_tries += 1
        tr.ident_at = now
        ident = await self._capture_identity(p["id"])
        if ident:
            tr.ident = ident
            await asyncio.to_thread(self._adopt_identity, p, tr, ident, now_dt)

    async def _capture(self, pid: str, cams: list[dict[str, Any]], tr: _Track, job_id: str,
                       layer: int | None, st: str, now_dt: datetime, force: bool = False) -> None:
        tr.last_capture = self._clock()
        for cam in cams[:1]:  # one camera per printer in wave 1
            try:
                jpeg = await asyncio.wait_for(self._snapshot(cam["id"]), SNAPSHOT_TIMEOUT_S)
            except Exception as e:     # includes the timeout: a camera that answers nothing is one failed picture
                self.last_error = f"snapshot {cam['id']}: {type(e).__name__}"
                continue
            try:
                wrote = await asyncio.to_thread(self.store.write_frame, job_id, pid, now_dt, layer, st, jpeg)
            except Exception as e:   # one bad write must not starve the other printers in this tick
                self.last_error = f"write {pid}: {type(e).__name__}: {e}"
                log.warning("frame write failed for %s: %s", pid, e)
                continue
            if wrote:
                tr.last_wrote = self._clock()
            if wrote and self.plate_watch is not None and pid not in self._watching:
                # NOT AWAITED: looking at a frame (and, once after a restart, rebuilding history from disk) must never
                # hold up the next capture, so the camera keeps exactly the timing it had. One look in flight per
                # printer; a frame that arrives while one is running is simply not looked at (samples are ~5 s apart
                # and the detector needs 40 s of evidence).
                self._watching.add(pid)
                task = asyncio.create_task(self._look(pid, job_id, tr.file, _ms(now_dt), st, layer, jpeg))
                self._look_tasks.add(task)
                task.add_done_callback(self._look_tasks.discard)

    async def _look(self, pid: str, job_id: str, file: str, at_ms: int, st: str, layer: int | None,
                    jpeg: bytes) -> None:
        try:
            await asyncio.to_thread(self.plate_watch.observe, pid, job_id, file, at_ms, st, layer, jpeg)
        except Exception as e:   # observe never raises; this is belt and braces
            self.last_error = f"plate watch {pid}: {type(e).__name__}: {e}"
        finally:
            self._watching.discard(pid)
