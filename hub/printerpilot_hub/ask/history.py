"""AI search history: every agentic search, with the finds it made, kept on this Mac.

The results used to live only in the phone's sheet. The hub now writes each run down when it ends, on ANY path (finished, the phone dropped,
cancelled), so closing the sheet never loses a find.

What is stored is the exact wire events the search emitted (`ask_agentic.search`), so the phone rebuilds the results screen by
replaying them through the same parser it uses for a live stream. Bounded: the newest `MAX_SEARCHES` are kept. Local only.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MAX_SEARCHES = 200

SCHEMA = """
CREATE TABLE IF NOT EXISTS ai_searches (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT NOT NULL UNIQUE,
    started_at TEXT NOT NULL,
    description TEXT NOT NULL,
    finished INTEGER NOT NULL,
    find_count INTEGER NOT NULL,
    events TEXT NOT NULL
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def new_id() -> str:
    return uuid.uuid4().hex


class AISearchHistory:
    """Thread-safe: one lazily-opened connection, one lock (same shape as `CrashStore`)."""

    def __init__(self, db_path: Path, max_rows: int = MAX_SEARCHES):
        self._path = db_path
        self._max = max_rows
        self._lock = threading.Lock()
        self._db: sqlite3.Connection | None = None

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

    def record(self, run_id: str, started_at: str, description: str, events: list[dict[str, Any]], finished: bool) -> bool:
        """Write one run. A run with no events says nothing worth keeping and is skipped (returns False)."""
        if not events:
            return False
        finds = sum(1 for e in events if isinstance(e, dict) and e.get("type") == "find")
        blob = json.dumps(events)
        db = self._conn()
        with self._lock:
            db.execute("INSERT OR REPLACE INTO ai_searches (id, started_at, description, finished, find_count, events)"
                       " VALUES (?,?,?,?,?,?)", (run_id, started_at, description, 1 if finished else 0, finds, blob))
            db.execute("DELETE FROM ai_searches WHERE seq NOT IN (SELECT seq FROM ai_searches ORDER BY seq DESC LIMIT ?)",
                       (self._max,))
            db.commit()
        return True

    def list(self) -> list[dict[str, Any]]:
        """Newest first, without the events."""
        with self._lock:
            rows = self._conn().execute(
                "SELECT id, description, started_at, find_count, finished FROM ai_searches ORDER BY seq DESC").fetchall()
        return [{"id": r["id"], "description": r["description"], "started_at": r["started_at"],
                 "find_count": r["find_count"], "finished": bool(r["finished"])} for r in rows]

    def get(self, run_id: str) -> dict[str, Any] | None:
        with self._lock:
            r = self._conn().execute("SELECT id, description, started_at, find_count, finished, events FROM ai_searches"
                                     " WHERE id=?", (run_id,)).fetchone()
        if r is None:
            return None
        return {"id": r["id"], "description": r["description"], "started_at": r["started_at"], "find_count": r["find_count"],
                "finished": bool(r["finished"]), "events": json.loads(r["events"])}

    def delete(self, run_id: str) -> bool:
        with self._lock:
            cur = self._conn().execute("DELETE FROM ai_searches WHERE id=?", (run_id,))
            self._conn().commit()
            return cur.rowcount > 0
