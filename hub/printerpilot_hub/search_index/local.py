"""An index in one SQLite file on this Mac, searched with FTS5.

RETRIEVAL IS DELIBERATELY DUMB. Its only job is a BROAD NET of plausible candidates for the model to judge: any word of any
search term, ordered by SQLite's own match score, capped. There is no popularity blend, no category weighting, no similarity
formula. The model is shown each candidate's figures and decides how much they matter. If this ever needs to be clever to
produce decent candidates, that is the point where the design is fighting itself, and the answer is a better index (embeddings
made when indexing), not a smarter query.

WHAT IS STORED: the list fields, then per model the full description, the designer's own sliced files with their print time,
weight and layer height, our own resized thumbnail, and an `extra` JSON column that keeps anything else the site returns so a
field it adds later needs no migration. NEVER the model files themselves.

DROPPING. `drop(source=..)` or `drop(designer=..)` deletes the rows, the search text and the stored thumbnails' records, and
writes a block so no later crawl brings them back. Asking us to stop is a configuration change, not a rebuild.
"""
from __future__ import annotations

import json
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .base import IndexItem, IndexStatus, Profile

NET = 80                   # candidates the model is shown at most

# THE CACHE OF LISTINGS A LIVE SEARCH ALREADY FETCHED (not a crawl: no extra request, see `remember`). 3,000 rows is about 4 full
# searches' worth (a search is at most 20 requests x 40 results, and many repeat), about 2.6 MB measured with search text (3,000 rows of 150-character
# summaries; real ones are longer, so call it a few MB): a hard ceiling, so it cannot grow the way a scratch build once filled the Mini.
CACHE_CAP = 3000
CACHE_TAG = "cached_from"

# THE SCHEMA VERSION OF THIS FILE. Bump it whenever a column, table or the meaning of a stored value changes. It is written into the file
# (SQLite's `user_version`) when the file is created and CHECKED ON EVERY OPEN. A file with any other number, and a file with NONE
# (user_version 0, which is every file written before this existed), is STALE: reads return NOTHING from it (which is what an empty index
# returns too, so a caller that must tell the two apart asks `is_stale()` / `status().stale`; the search route does, and says "older
# version" rather than "not built"), it is never read as current, and the next write discards it and rebuilds. This directory has produced
# the same bug twice (the Orca schema cache, written by an old generator, outranked the bundled data and was trusted for ever; a cache with
# no version cannot say it is old). A database full of rows in an old shape, read as if current, gives wrong answers to the ranking the
# user relies on, and silently. Rebuilding is cheap now and a migration is not once the user is using it.
SCHEMA_VERSION = 1

_WORD = re.compile(r"[A-Za-z0-9]+")

_COLUMNS = ("source", "source_id", "title", "summary", "category", "url", "thumb_url", "likes", "downloads", "rating",
            "published", "designer", "fetched_at", "description", "detail_at", "image_file", "extra")


def match_expression(terms: list[str]) -> str | None:
    """FTS5 expression: any word of any term, quoted, joined by OR. None if there are no words."""
    words: list[str] = []
    for t in terms:
        for w in _WORD.findall(t.lower()):
            if len(w) > 1 and w not in words:
                words.append(w)
    return " OR ".join(f'"{w}"' for w in words) if words else None


class LocalIndex:
    def __init__(self, path: Path):
        self.path = Path(path)

    def _exists(self) -> bool:
        return self.path.exists() and self.path.stat().st_size > 0

    def _stamp(self) -> int:
        """The schema version written in the file, 0 for none, -1 if it cannot be read at all."""
        try:
            c = sqlite3.connect(self.path, timeout=15)
            try:
                return int(c.execute("PRAGMA user_version").fetchone()[0])
            finally:
                c.close()
        except sqlite3.DatabaseError:
            return -1

    def is_stale(self) -> bool:
        """A file is there but is not stamped with THIS schema version (or is unreadable)."""
        return self._exists() and self._stamp() != SCHEMA_VERSION

    def _carry_blocks(self) -> list[tuple]:
        """The drop-on-request blocks of the file about to be discarded. A rebuild must NOT forget that someone asked us to
        stop indexing them: that would bring their items back. Unreadable blocks are an error, not an empty list."""
        try:
            c = sqlite3.connect(self.path, timeout=15)
            try:
                return [tuple(r) for r in c.execute("SELECT source, designer, at FROM blocks")]
            finally:
                c.close()
        except sqlite3.OperationalError as e:
            if "no such table" in str(e):
                return []
            raise

    def _discard(self) -> None:
        for suffix in ("", "-wal", "-shm"):
            Path(str(self.path) + suffix).unlink(missing_ok=True)

    def _connect(self, create: bool) -> sqlite3.Connection | None:
        if not create and not self._exists():
            return None
        carried: list[tuple] = []
        if self._exists() and self._stamp() != SCHEMA_VERSION:
            if not create:
                return None                    # stale: not "empty", not "current": unusable until the next write rebuilds it
            carried = self._carry_blocks()     # raises rather than lose a block
            self._discard()
        if create:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=15)           # a busy file waits, it does not look like an empty index
        try:
            db.row_factory = sqlite3.Row
            if create:
                db.execute("PRAGMA journal_mode=WAL")             # readers (a search) are not blocked by a crawl writing
            db.execute("""CREATE TABLE IF NOT EXISTS items (
                key TEXT PRIMARY KEY, source TEXT, source_id TEXT, title TEXT, summary TEXT, category TEXT, url TEXT,
                thumb_url TEXT, likes INTEGER, downloads INTEGER, rating REAL, published TEXT, designer TEXT, fetched_at TEXT,
                description TEXT DEFAULT '', detail_at TEXT DEFAULT '', image_file TEXT DEFAULT '', extra TEXT DEFAULT '{}')""")
            db.execute("""CREATE TABLE IF NOT EXISTS profiles (
                key TEXT NOT NULL, pid TEXT NOT NULL, ord INTEGER NOT NULL, title TEXT, seconds INTEGER, grams REAL, printer TEXT,
                nozzle_mm REAL, needs_ams INTEGER, colours INTEGER, plates INTEGER, filament_grams TEXT, layer_mm REAL,
                PRIMARY KEY (key, pid))""")
            db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS search_fts USING fts5(title, summary, category, description, key UNINDEXED)")
            db.execute("CREATE TABLE IF NOT EXISTS blocks (source TEXT NOT NULL, designer TEXT NOT NULL DEFAULT '', "
                       "at TEXT, PRIMARY KEY (source, designer))")
            if create:
                for row in carried:
                    db.execute("INSERT OR REPLACE INTO blocks VALUES (?,?,?)", row)
                db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
                db.commit()
        except BaseException:
            db.close()
            raise
        return db

    @contextmanager
    def _write(self):
        """A writable connection in one transaction that is ALWAYS closed, error or not."""
        db = self._connect(create=True)
        assert db is not None
        try:
            with db:
                yield db
        finally:
            db.close()

    # ------------------------------------------------------------------------------------------------ writing
    def is_blocked(self, source: str, designer: str = "") -> bool:
        db = self._connect(create=False)
        if db is None:
            return False
        try:
            return _blocked(db, source, designer)
        except sqlite3.DatabaseError:
            return False
        finally:
            db.close()

    def upsert(self, items: list[IndexItem]) -> int:
        """Write the LIST fields. A row already read in detail keeps its detail, its thumbnail and its extra."""
        n = 0
        with self._write() as db:
            for i in items:
                if _blocked(db, i.source, i.designer):
                    continue
                db.execute("""INSERT INTO items (key, source, source_id, title, summary, category, url, thumb_url, likes,
                                downloads, rating, published, designer, fetched_at)
                              VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                              ON CONFLICT(key) DO UPDATE SET title=excluded.title,
                                summary=CASE WHEN excluded.summary != '' THEN excluded.summary ELSE items.summary END,
                                category=CASE WHEN excluded.category != '' THEN excluded.category ELSE items.category END,
                                url=excluded.url,
                                thumb_url=CASE WHEN excluded.thumb_url != '' THEN excluded.thumb_url ELSE items.thumb_url END,
                                likes=excluded.likes, downloads=excluded.downloads, rating=excluded.rating,
                                published=excluded.published, designer=excluded.designer, fetched_at=excluded.fetched_at""",
                           (i.key, i.source, i.source_id, i.title, i.summary, i.category, i.url, i.thumb_url, i.likes,
                            i.downloads, i.rating, i.published, i.designer, i.fetched_at))
                self._reindex(db, i.key)
                n += 1
        return n

    def remember(self, items: list[IndexItem], *, cap: int = CACHE_CAP) -> int:
        """Keep listings a live search ALREADY FETCHED, so "more like this" can find them afterwards. NOT a crawl: it makes no
        request and is only ever handed what a search pulled back. Rows are tagged in `extra` (`cached_from`) so that:
          * a row the crawler wrote is never touched or evicted (the tag is absent, the row is left exactly as it was);
          * the cache is BOUNDED: after the write, tagged rows beyond `cap` are deleted, oldest `fetched_at` first. A row seen
            again has its `fetched_at` refreshed, so what customers keep meeting stays and what they met once ages out.
        A file written by another schema version is NOT discarded for this (a search must never wipe the index): it raises.
        Returns how many rows were written or refreshed."""
        cap = max(int(cap), 1)
        if self.is_stale():
            raise RuntimeError("the search index file is from another version; not rewriting it for a cache")
        tag = json.dumps({CACHE_TAG: "live-search"})
        n = 0
        with self._write() as db:
            for i in items:
                if _blocked(db, i.source, i.designer):
                    continue
                db.execute("""INSERT INTO items (key, source, source_id, title, summary, category, url, thumb_url, likes,
                                downloads, rating, published, designer, fetched_at, extra)
                              VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                              ON CONFLICT(key) DO UPDATE SET title=excluded.title, summary=excluded.summary,
                                category=excluded.category, url=excluded.url, thumb_url=excluded.thumb_url, likes=excluded.likes,
                                downloads=excluded.downloads, rating=excluded.rating, published=excluded.published,
                                designer=excluded.designer, fetched_at=excluded.fetched_at
                              WHERE items.extra LIKE ?""",
                           (i.key, i.source, i.source_id, i.title, i.summary, i.category, i.url, i.thumb_url, i.likes,
                            i.downloads, i.rating, i.published, i.designer, i.fetched_at, tag, f'%"{CACHE_TAG}"%'))
                self._reindex(db, i.key)
                n += 1
            over = db.execute(f"SELECT COUNT(*) FROM items WHERE extra LIKE '%\"{CACHE_TAG}\"%'").fetchone()[0] - cap
            if over > 0:
                for (k,) in db.execute(f"SELECT key FROM items WHERE extra LIKE '%\"{CACHE_TAG}\"%' "
                                       "ORDER BY fetched_at ASC, rowid ASC LIMIT ?", (over,)).fetchall():
                    db.execute("DELETE FROM search_fts WHERE key = ?", (k,))
                    db.execute("DELETE FROM profiles WHERE key = ?", (k,))
                    db.execute("DELETE FROM items WHERE key = ?", (k,))
        return n

    @staticmethod
    def _reindex(db: sqlite3.Connection, key: str) -> None:
        db.execute("DELETE FROM search_fts WHERE key = ?", (key,))
        db.execute("INSERT INTO search_fts (title, summary, category, description, key) "
                   "SELECT title, summary, category, description, key FROM items WHERE key = ?", (key,))

    def set_detail(self, key: str, *, description: str, profiles: list[Profile], extra: dict, at: str,
                   summary: str | None = None, category: str | None = None) -> None:
        with self._write() as db:
            db.execute("UPDATE items SET description=?, extra=?, detail_at=? WHERE key = ?",
                       (description, json.dumps(extra), at, key))
            if summary:
                db.execute("UPDATE items SET summary = ? WHERE key = ?", (summary, key))
            if category:
                db.execute("UPDATE items SET category = ? WHERE key = ?", (category, key))
            db.execute("DELETE FROM profiles WHERE key = ?", (key,))
            for n, p in enumerate(profiles):
                db.execute("INSERT OR REPLACE INTO profiles VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (key, p.pid, n, p.title, p.seconds, p.grams, p.printer, p.nozzle_mm,
                            None if p.needs_ams is None else int(p.needs_ams), p.colours, p.plates,
                            json.dumps(list(p.filament_grams)), p.layer_mm))
            self._reindex(db, key)

    def drop(self, *, source: str | None = None, designer: str | None = None) -> int:
        """Remove a whole site (`source`), or one designer's items on every site (`designer`, or with `source`, on that
        site only), and WRITE THE BLOCK EVEN WHEN NOTHING MATCHED: someone asking us not to index them BEFORE we have is the
        case this exists for. A block with `source='*'` is a designer on any site; with `designer=''` it is a whole site."""
        if not source and not designer:
            raise ValueError("say what to drop: a source, a designer, or both")
        where, args = [], []
        if source:
            where.append("source = ?"); args.append(source)
        if designer:
            where.append("designer = ?"); args.append(designer)
        clause = " AND ".join(where)
        with self._write() as db:
            keys = [r[0] for r in db.execute(f"SELECT key FROM items WHERE {clause}", args).fetchall()]
            for k in keys:
                db.execute("DELETE FROM search_fts WHERE key = ?", (k,))
                db.execute("DELETE FROM profiles WHERE key = ?", (k,))
            db.execute(f"DELETE FROM items WHERE {clause}", args)
            db.execute("INSERT OR REPLACE INTO blocks (source, designer, at) VALUES (?, ?, datetime('now'))",
                       (source or "*", designer or ""))
        return len(keys)

    def _select(self, sql: str, args: tuple) -> list[IndexItem]:
        db = self._connect(create=False)
        if db is None:
            return []
        try:
            rows = db.execute(sql, args).fetchall()
            by_key: dict[str, list[Profile]] = {}
            if rows:
                marks = ",".join("?" * len(rows))
                for p in db.execute(f"SELECT * FROM profiles WHERE key IN ({marks}) ORDER BY key, ord", [r["key"] for r in rows]):
                    by_key.setdefault(p["key"], []).append(_profile(p))
            return [_item(r, tuple(by_key.get(r["key"], ()))) for r in rows]
        except sqlite3.DatabaseError:
            return []
        finally:
            db.close()

    # ------------------------------------------------------------------------------------------------ reading
    def query(self, terms: list[str], limit: int = NET) -> list[IndexItem]:
        expr = match_expression(terms)
        if expr is None:
            return []
        return self._select("SELECT i.* FROM search_fts JOIN items i ON i.key = search_fts.key WHERE search_fts MATCH ? "
                            "ORDER BY bm25(search_fts, 4.0, 1.0, 0.5, 0.5) LIMIT ?", (expr, limit))

    def around(self, pick: IndexItem, limit: int = NET) -> list[IndexItem]:
        """A broad net around one item, for "find others like this": items sharing its title words, plus some in its
        category and some by the same designer. Still no ranking of closeness: the model judges that."""
        out: dict[str, IndexItem] = {}
        words = [w for w in _WORD.findall(pick.title.lower()) if len(w) > 2]
        for i in self.query(words, limit):
            out.setdefault(i.key, i)
        if pick.category:
            for i in self._select("SELECT * FROM items WHERE category = ? AND key != ? LIMIT 20", (pick.category, pick.key)):
                out.setdefault(i.key, i)
        if pick.designer:
            for i in self._select("SELECT * FROM items WHERE designer = ? AND key != ? LIMIT 10", (pick.designer, pick.key)):
                out.setdefault(i.key, i)
        out.pop(pick.key, None)
        return list(out.values())[:limit + 30]

    def get(self, key: str) -> IndexItem | None:
        got = self._select("SELECT * FROM items WHERE key = ?", (key,))
        return got[0] if got else None

    def status(self) -> IndexStatus:
        db = self._connect(create=False)
        if db is None:
            return IndexStatus(0, None, (), stale=self.is_stale())
        try:
            n, newest = db.execute("SELECT COUNT(*), MAX(fetched_at) FROM items").fetchone()
            sources = tuple(r[0] for r in db.execute("SELECT DISTINCT source FROM items ORDER BY source"))
        except sqlite3.DatabaseError:
            return IndexStatus(0, None, ())
        finally:
            db.close()
        return IndexStatus(n, newest, sources)


def _blocked(db: sqlite3.Connection, source: str, designer: str) -> bool:
    """A whole site, or a designer (on this site or on any: source '*')."""
    return db.execute("SELECT 1 FROM blocks WHERE (source = ? OR source = '*') AND (designer = '' OR designer = ?) "
                      "AND NOT (source = '*' AND designer = '')", (source, designer)).fetchone() is not None


def _profile(r: sqlite3.Row) -> Profile:
    return Profile(pid=r["pid"], title=r["title"] or "", seconds=r["seconds"], grams=r["grams"], printer=r["printer"] or "",
                   nozzle_mm=r["nozzle_mm"], needs_ams=None if r["needs_ams"] is None else bool(r["needs_ams"]),
                   colours=r["colours"], plates=r["plates"], filament_grams=tuple(json.loads(r["filament_grams"] or "[]")),
                   layer_mm=r["layer_mm"])


def _item(r: sqlite3.Row, profiles: tuple = ()) -> IndexItem:
    d = {k: r[k] for k in _COLUMNS}
    for k in ("description", "image_file", "detail_at"):
        d[k] = d[k] or ""
    d["extra"] = d["extra"] or "{}"
    return IndexItem(profiles=profiles, **d)
