"""After a print finishes, ask once how it went, and record the answer against the PRINTER's own print.

ASK ONCE, EVER, AND LET SQLITE ENFORCE IT. A nagging prompt is worse than no prompt, so "ask once" is not a rule this module
remembers -- it is `asked.print_key PRIMARY KEY` plus `covers.attempt_id UNIQUE`. `open_ask` INSERTs, and a second attempt
to open the same print hits the constraint and returns the existing row instead. A future code path that forgets the rule
gets an IntegrityError, not a second prompt on the user's phone.

DISMISSING IS AN ANSWER. "Not now" and "go away" are the same instruction from the customer's side: do not ask again
about this print. So a dismissal writes `rating = "dismissed"` and closes the ask exactly as a rating does. There is no
"ask me later" state, because that is the nagging state wearing a politer name.

ANSWERABLE LATER IS THE DEFAULT, NOT A FEATURE. The row persists with `answered_at` NULL, so `pending()` returns every
print nobody has answered yet, oldest first. A customer who was asleep when it finished finds it waiting. Nothing
expires it: an unanswered ask is a question still worth answering, and deleting it would be the hub deciding the
customer missed their chance.

THE KEY IS THE PRINTER'S, AND WHEN IT IS NOT, IT SAYS SO. `key_source` is stored beside every key and is either
"printer" (the printer's own job id) or "hub" (this hub's attempt id, because the printer offered nothing to key on).
Nothing may later read a hub key as though the printer had said it. The format matches `print_identity.py` on branch
`ledger/one-print-one-record` -- `moonraker:<job id>`, `bambu:<task>:<subtask>` -- so when that branch lands,
`resolve_print_key` reads the `printer_job_id` it stores and the keys agree without a migration.

WHY A SEPARATE DATABASE AND NOT THE LEDGER. The ledger is append-only and keyed per ATTEMPT, and one physical print can
be several attempts (a hub restart opens a fresh one). A rating is one customer judgement about one physical print, and
it can be revised. Putting it in the ledger would mean either a `supersede` per rating -- a new attempt row for a
sentence the customer typed -- or fragmenting one verdict across the restarts of one print. It lives here, keyed on the
print, and joins to the ledger through `covers`.
"""
from __future__ import annotations

import hashlib
import logging
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import paths
from .models import now_iso

log = logging.getLogger("printerpilot.howwasit")

# What the customer may say. Four, because the user asked for three or four and is a real answer to "how did it come out" that
# must not be forced into "poor": a print that fell off the bed and a print with a rough top surface need different help.
# `dismissed` is not offered as a button -- it is what closing the prompt records.
RATINGS = ("great", "ok", "poor", "failed")
DISMISSED = "dismissed"
ANSWERS = (*RATINGS, DISMISSED)

# A rating that means "help me". `poor` and `failed` are the two that offer the photo and the diagnosis.
WANTS_HELP = ("poor", "failed")

KEY_SOURCES = ("printer", "hub")

# How the printer itself described the end of the print. This decides WHICH question is asked, and it is the printer's
# word, never ours: see `question_for`.
ENDED_WELL = ("success", "partial")
ENDED_BADLY = ("failed", "cancelled_by_printer")
ENDED_BY_USER = ("cancelled_by_user",)

MAX_NOTE = 2000

SCHEMA = """
CREATE TABLE IF NOT EXISTS asked (
  print_key TEXT PRIMARY KEY,
  key_source TEXT NOT NULL,
  printer_id TEXT NOT NULL,
  printer_outcome TEXT,
  shape TEXT NOT NULL,
  asked_at TEXT NOT NULL,
  answered_at TEXT,
  rating TEXT,
  note TEXT);
CREATE INDEX IF NOT EXISTS asked_pending ON asked(answered_at, asked_at);
CREATE TABLE IF NOT EXISTS covers (
  print_key TEXT NOT NULL,
  attempt_id TEXT NOT NULL UNIQUE);
CREATE INDEX IF NOT EXISTS covers_key ON covers(print_key);
CREATE TABLE IF NOT EXISTS photos (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  print_key TEXT NOT NULL,
  at TEXT NOT NULL,
  path TEXT NOT NULL,
  bytes INTEGER NOT NULL,
  UNIQUE(print_key, path));
CREATE INDEX IF NOT EXISTS photos_key ON photos(print_key);
"""


class AskError(Exception):
    """The ask could not be stored. Never raised into the print path: callers there get None / False."""


def _family_prefix(family: Any) -> str:
    return str(family) if family in ("moonraker", "bambu") else "printer"


def resolve_print_key(attempt: dict[str, Any], *, printer_job_id: str | None = None) -> tuple[str, str]:
    """(key, key_source) for one print. The printer's own job id wins; this hub's attempt id is the fallback and is
    labelled as such.

    `printer_job_id` is the caller's chance to pass an id it read from the printer itself (Moonraker's history job_id,
    Bambu's task id). `attempt["printer_job_id"]` is read first because that is where `ledger/one-print-one-record`
    stores the same fact, so this needs no change when that branch lands.

    A key is NEVER invented from a file name plus a timestamp. Two prints of one file minutes apart would collide, and
    the collision would silently suppress the second print's prompt -- the exact "never ask again" failure, caused by
    us rather than by the customer.
    """
    native = attempt.get("printer_job_id") or printer_job_id
    if isinstance(native, str) and native.strip():
        native = native.strip()
        # Already qualified by the branch that wrote it (`moonraker:00019A`): keep it byte-for-byte.
        if ":" in native:
            return native, "printer"
        return f"{_family_prefix(attempt.get('family'))}:{native}", "printer"
    aid = attempt.get("attempt_id")
    if not isinstance(aid, str) or not aid.strip():
        raise AskError("A print with no attempt id and no printer job id cannot be keyed.")
    return f"hub:{aid.strip()}", "hub"


def question_for(printer_outcome: Any, printer_name: str, *, layer: Any = None,
                 end_state: str | None = None) -> dict[str, Any]:
    """The exact words the customer sees, and the buttons. The printer's own verdict decides the SHAPE.

    So there are two shapes and they are not interchangeable:

      "finished"  the printer says it completed. We genuinely do not know how it came out, so we ask.
      "stopped"   the printer says it failed or stopped it. Asking "how was it?" here would be the app failing to
                  read its own records, so we say what we know and offer help instead.

    A print the CUSTOMER cancelled gets the "stopped" shape without the sympathy: they know why it stopped, and the
    offer of help is still worth making for a cancel that happened because it was going wrong.

    `end_state` is the printer's OWN word for the end (`complete` / `cancelled` / `error`) and OUTRANKS the
    attributed outcome, because the outcome can be "unknown" for a cancel nobody could attribute -- a print stopped
    at the printer's own panel. Reading that as "finished" asked "how did it come out?" about a print the customer
    had just abandoned, which is the app failing to read its own records.
    """
    name = printer_name or "your printer"
    oc = printer_outcome if isinstance(printer_outcome, str) else None
    if end_state == "error" and oc not in ENDED_BADLY:
        oc = "failed"
    elif end_state == "cancelled" and oc not in (*ENDED_BADLY, *ENDED_BY_USER):
        oc = "cancelled_by_user"
    where = ""
    if isinstance(layer, int) and layer > 0:
        where = f" at layer {layer}"
    if oc in ENDED_BADLY:
        return {"shape": "stopped", "printer_outcome": oc,
                "title": f"{name} stopped this print{where}.",
                "body": "Want me to work out why, and what to change?",
                "options": [{"id": "failed", "label": "Yes, help me fix it"},
                            {"id": "dismissed", "label": "No thanks"}]}
    if oc in ENDED_BY_USER:
        return {"shape": "stopped", "printer_outcome": oc,
                "title": f"You cancelled this print{where}.",
                "body": "If it was going wrong, I can work out why and what to change.",
                "options": [{"id": "failed", "label": "Yes, it was going wrong"},
                            {"id": "dismissed", "label": "No thanks"}]}
    return {"shape": "finished", "printer_outcome": oc,
            "title": "How did it come out?",
            "body": "One tap. If it came out badly I can look at why.",
            "options": [{"id": "great", "label": "Great"},
                        {"id": "ok", "label": "Mostly fine"},
                        {"id": "poor", "label": "Poor"},
                        {"id": "failed", "label": "It failed"}]}


def photo_dir(print_key: str) -> Path:
    """Where this print's photos live. The key is HASHED into the path rather than used as a folder name: a key comes
    from a printer and could carry a slash or a dot-dot, and a photo must never be written outside this folder."""
    digest = hashlib.sha256(print_key.encode("utf-8")).hexdigest()[:32]
    return paths.print_photos_dir() / digest


class AskStore:
    """Thread-safe store of asks, answers and photo references. One row per physical print, for ever."""

    def __init__(self, db_path: Path | None = None):
        self._path = db_path or paths.howwasit_db_path()
        self._lock = threading.Lock()
        self._db: sqlite3.Connection | None = None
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

    def _fail(self, e: Exception, what: str) -> None:
        self.failed_writes += 1
        log.warning("howwasit %s failed: %s", what, e.__class__.__name__)

    # ------------------------------------------------------------------------------------ asking
    def already_asked(self, attempt: dict[str, Any], *, printer_job_id: str | None = None) -> str | None:
        """The print_key this print was already asked under, or None. Checks the key AND the attempt id.

        Both, because one physical print can be keyed two different ways over its life: a hub restart mid-print opens
        a second attempt, and the printer's job id may only become readable later. Checking the attempt id as well
        means an already-answered print cannot come back under a new key and ask again.
        """
        try:
            db = self._conn()
            with self._lock:
                key, _ = resolve_print_key(attempt, printer_job_id=printer_job_id)
                r = db.execute("SELECT print_key FROM asked WHERE print_key=?", (key,)).fetchone()
                if r:
                    return r["print_key"]
                aid = attempt.get("attempt_id")
                if isinstance(aid, str) and aid:
                    r = db.execute("SELECT print_key FROM covers WHERE attempt_id=?", (aid,)).fetchone()
                    if r:
                        return r["print_key"]
                return None
        except (sqlite3.Error, AskError) as e:
            self._fail(e, "already_asked")
            # Fail towards SILENCE: if the store cannot be read we cannot prove we have not asked, and asking twice is the
            # failure the user named. A missed prompt costs one unanswered question; a repeat prompt is the nag.
            return "unknown"

    def open_ask(self, attempt: dict[str, Any], printer_name: str, *, printer_job_id: str | None = None,
                 layer: Any = None, end_state: str | None = None) -> dict[str, Any] | None:
        """Record that this print is being asked about, and return the question. Idempotent by construction.

        Returns None only if the write failed. If the print was already asked, the EXISTING row is returned with
        `already` set, and no second prompt exists to show.
        """
        try:
            db = self._conn()
            key, source = resolve_print_key(attempt, printer_job_id=printer_job_id)
            q = question_for(attempt.get("outcome"), printer_name, layer=layer,
                             end_state=end_state or attempt.get("end_state"))
            aid = attempt.get("attempt_id")
            with self._lock:
                try:
                    with db:
                        db.execute(
                            "INSERT INTO asked(print_key, key_source, printer_id, printer_outcome, shape, asked_at)"
                            " VALUES(?,?,?,?,?,?)",
                            (key, source, str(attempt.get("printer_id") or ""), q["printer_outcome"], q["shape"],
                             now_iso()))
                        if isinstance(aid, str) and aid:
                            db.execute("INSERT OR IGNORE INTO covers(print_key, attempt_id) VALUES(?,?)", (key, aid))
                except sqlite3.IntegrityError:
                    # The constraint IS the "ask once" rule. Reaching here is the rule working.
                    row = db.execute("SELECT * FROM asked WHERE print_key=?", (key,)).fetchone()
                    if row is None:
                        raise
                    if isinstance(aid, str) and aid:
                        with db:
                            db.execute("INSERT OR IGNORE INTO covers(print_key, attempt_id) VALUES(?,?)", (key, aid))
                    out = self._view(db, row)
                    out["already"] = True
                    return out
                row = db.execute("SELECT * FROM asked WHERE print_key=?", (key,)).fetchone()
            out = self._view(db, row)
            out.update({"already": False, **{k: q[k] for k in ("title", "body", "options")}})
            return out
        except (sqlite3.Error, AskError) as e:
            self._fail(e, "open_ask")
            return None

    def cover(self, print_key: str, attempt_id: str) -> bool:
        """Note that another ledger attempt is part of this same physical print (a restart fragment)."""
        try:
            db = self._conn()
            with self._lock, db:
                db.execute("INSERT OR IGNORE INTO covers(print_key, attempt_id) VALUES(?,?)", (print_key, attempt_id))
            return True
        except sqlite3.Error as e:
            self._fail(e, "cover")
            return False

    # ------------------------------------------------------------------------------------ answering
    def answer(self, print_key: str, rating: str, *, note: str | None = None) -> dict[str, Any]:
        """Record the customer's answer. A later answer REPLACES an earlier one.

        Replacing is right here and would be wrong in the ledger: this is the customer's own opinion of their print,
        and "actually it was fine once I cleaned it up" is a correction they are entitled to make. The ledger's
        append-only rule protects recorded FACTS about the machine, not the customer's verdict.
        """
        if rating not in ANSWERS:
            raise ValueError(f"rating must be one of {', '.join(ANSWERS)}")
        if note is not None and not isinstance(note, str):
            raise ValueError("note must be text")
        db = self._conn()
        with self._lock:
            with db:
                cur = db.execute("UPDATE asked SET rating=?, note=?, answered_at=? WHERE print_key=?",
                                 (rating, (note or "").strip()[:MAX_NOTE] or None, now_iso(), print_key))
            if cur.rowcount == 0:
                raise KeyError(print_key)
            row = db.execute("SELECT * FROM asked WHERE print_key=?", (print_key,)).fetchone()
            return self._view(db, row)

    def add_photo(self, print_key: str, path: str, size: int) -> bool:
        """Reference a photo the customer sent for this print. Several are expected: one angle rarely shows a failure."""
        try:
            db = self._conn()
            with self._lock, db:
                db.execute("INSERT OR IGNORE INTO photos(print_key, at, path, bytes) VALUES(?,?,?,?)",
                           (print_key, now_iso(), str(path), int(size)))
            return True
        except sqlite3.Error as e:
            self._fail(e, "add_photo")
            return False

    def photos(self, print_key: str) -> list[dict[str, Any]]:
        db = self._conn()
        with self._lock:
            rows = db.execute("SELECT at, path, bytes FROM photos WHERE print_key=? ORDER BY id", (print_key,))
            return [dict(r) for r in rows]

    # ------------------------------------------------------------------------------------ reading
    def _view(self, db: sqlite3.Connection, row: sqlite3.Row | None) -> dict[str, Any]:
        if row is None:
            return {}
        d = dict(row)
        d["attempts"] = [r[0] for r in db.execute(
            "SELECT attempt_id FROM covers WHERE print_key=? ORDER BY attempt_id", (d["print_key"],))]
        d["photo_count"] = db.execute("SELECT COUNT(*) FROM photos WHERE print_key=?",
                                      (d["print_key"],)).fetchone()[0]
        d["wants_help"] = d.get("rating") in WANTS_HELP
        return d

    def get(self, print_key: str) -> dict[str, Any] | None:
        db = self._conn()
        with self._lock:
            row = db.execute("SELECT * FROM asked WHERE print_key=?", (print_key,)).fetchone()
        return self._view(db, row) or None

    def pending(self, limit: int = 50, *, newest_first: bool = False) -> list[dict[str, Any]]:
        """Asks nobody has answered. Oldest first by default (the order the hub has always returned them in).

        `newest_first` exists because the phone's list must show the newest question first, and with a backlog larger
        than `limit` an oldest-first read cannot be re-sorted client-side: the newest ones are exactly the rows it cut."""
        db = self._conn()
        order = "DESC" if newest_first else "ASC"
        with self._lock:
            rows = db.execute(f"SELECT * FROM asked WHERE answered_at IS NULL ORDER BY asked_at {order}, rowid {order} LIMIT ?",
                              (int(limit),)).fetchall()
        return [self._view(db, r) for r in rows]

    def dismiss_older_than(self, days: int) -> int:
        """Dismiss every UNANSWERED ask opened more than ``days`` days ago: the same stored answer ``answer(key,
        "dismissed")`` writes. Returns how many. Touches nothing but the ask rows."""
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
        db = self._conn()
        with self._lock, db:
            cur = db.execute("UPDATE asked SET rating=?, note=NULL, answered_at=? WHERE answered_at IS NULL AND asked_at<?",
                             (DISMISSED, now_iso(), cutoff))
            return cur.rowcount

    def pending_count(self) -> int:
        db = self._conn()
        with self._lock:
            return db.execute("SELECT COUNT(*) FROM asked WHERE answered_at IS NULL").fetchone()[0]

    def recent(self, printer_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        db = self._conn()
        q, args = "SELECT * FROM asked", []
        if printer_id:
            q += " WHERE printer_id=?"
            args.append(printer_id)
        q += " ORDER BY asked_at DESC LIMIT ?"
        args.append(int(limit))
        with self._lock:
            rows = db.execute(q, tuple(args)).fetchall()
        return [self._view(db, r) for r in rows]

    # ------------------------------------------------------------------------------------ what the ratings are worth
    def success_rate(self, printer_id: str | None = None) -> dict[str, Any]:
        """Answered ratings per printer. `dismissed` is counted apart: it is an instruction, not an opinion of the print.

        The denominator is ANSWERED asks only, and `answered` is reported beside `asked` so nobody reads a rate off
        three replies as though it were off three hundred.
        """
        db = self._conn()
        q = "SELECT printer_id, rating, COUNT(*) n FROM asked WHERE answered_at IS NOT NULL"
        args: list[Any] = []
        if printer_id:
            q += " AND printer_id=?"
            args.append(printer_id)
        q += " GROUP BY printer_id, rating"
        with self._lock:
            rows = db.execute(q, tuple(args)).fetchall()
            total_asked = db.execute(
                "SELECT COUNT(*) FROM asked" + (" WHERE printer_id=?" if printer_id else ""),
                tuple(args[:1]) if printer_id else ()).fetchone()[0]
        per: dict[str, dict[str, int]] = {}
        for r in rows:
            per.setdefault(r["printer_id"], {})[r["rating"] or "unknown"] = r["n"]
        out = {}
        for pid, counts in per.items():
            rated = {k: v for k, v in counts.items() if k in RATINGS}
            n = sum(rated.values())
            good = rated.get("great", 0) + rated.get("ok", 0)
            out[pid] = {"counts": rated, "dismissed": counts.get(DISMISSED, 0), "rated": n,
                        "good_rate": round(good / n, 3) if n else None}
        return {"asked": total_asked, "printers": out}

    def health(self) -> dict[str, Any]:
        db = self._conn()
        with self._lock:
            asked = db.execute("SELECT COUNT(*) FROM asked").fetchone()[0]
            answered = db.execute("SELECT COUNT(*) FROM asked WHERE answered_at IS NOT NULL").fetchone()[0]
        return {"asked": asked, "answered": answered, "pending": asked - answered,
                "failed_writes": self.failed_writes}
