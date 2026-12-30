"""Fill in the model's real title for old history rows, from data already on this Mac. Read-only toward printers.

Rows in the Jobs list read "Unnamed model". Going forward the recorder reads the title from the job's 3MF
(``print_name.read_title``); this fills rows recorded before that, and only where the answer is certain.

THE RULE, narrow on purpose:

* Only a recording with NO title (no ``print_titles`` row, or a NULL title) is touched; an existing title is never
  overwritten, and the write itself refuses (``WHERE title IS NULL``), so a hub writing at the same moment cannot be
  clobbered.
* Only a recording whose file name LOOKS LIKE SETTINGS: that is the only case where a title is shown at all.
* The candidates are the titles the hub's own print-files store holds for that PRINTER and EXACT file name, from records
  in state ``kept``: the record's own ``title`` when it is a real one (not merely the file name cleaned, not "Unnamed
  model"), and the title read out of the kept 3MF itself. EXACTLY ONE distinct title, or nothing: two means "cannot tell".
* A settings-style file name is shared by many unrelated prints ("0.2mm layer, 2 walls, 15% infill.3mf"), so a title
  found for the NAME says nothing about a neighbouring job. It is applied only when this printer has exactly ONE
  recording of that name. Camera frames are never consulted.
* Bounded (``limit`` rows per run), idempotent (a second run finds nothing to do), and it opens the database read-only
  for a dry run.

THREAT MODEL: accidents (a wrong title on a row, a hub write racing this). Not an adversary.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Callable

from . import print_name

DEFAULT_LIMIT = 500


def _real_record_title(rec: dict[str, Any]) -> str | None:
    t = " ".join(str(rec.get("title") or "").split())
    file = str(rec.get("file") or "")
    if not t or t == print_name.UNNAMED or t == print_name.display(file)[0] or print_name.looks_like_settings(t):
        return None                      # a name derived from the FILE NAME is not the file's own title
    return t


def candidate_titles(records: list[dict[str, Any]], printer_id: str, file: str,
                     kept_title: Callable[[dict[str, Any]], str | None] | None = None) -> set[str]:
    out: set[str] = set()
    for r in records:
        if r.get("printer_id") != printer_id or r.get("file") != file or r.get("state") != "kept":
            continue
        for t in (_real_record_title(r), (kept_title(r) if kept_title else None)):
            if t and not print_name.looks_like_settings(t) and t != print_name.UNNAMED:
                out.add(t)
    return out


def plan(db: sqlite3.Connection, records: list[dict[str, Any]],
         kept_title: Callable[[dict[str, Any]], str | None] | None = None,
         limit: int = DEFAULT_LIMIT) -> list[tuple[str, str, str, str]]:
    """[(job_id, printer_id, file, title)] this would write. Pure reading."""
    rows = db.execute(
        "SELECT j.job_id, j.printer_id, j.file FROM jobs j "
        "LEFT JOIN print_titles t ON t.job_id=j.job_id WHERE j.file IS NOT NULL AND t.title IS NULL "
        "ORDER BY j.started_at").fetchall()
    out: list[tuple[str, str, str, str]] = []
    for job_id, printer_id, file in rows:
        if len(out) >= limit:
            break
        if not print_name.looks_like_settings(print_name.stem(file)):
            continue
        groups = {r[0] for r in db.execute(
            "SELECT COALESCE(printer_job_id, job_id) FROM jobs WHERE printer_id=? AND file=?", (printer_id, file))}
        if len(groups) != 1:
            continue                     # the name is shared by several prints: no title for the name fits them all
        titles = candidate_titles(records, printer_id, file, kept_title)
        if len(titles) == 1:
            out.append((job_id, printer_id, file, next(iter(titles))))
    return out


def run(db_path: Path, records: list[dict[str, Any]], *, dry_run: bool,
        kept_title: Callable[[dict[str, Any]], str | None] | None = None,
        limit: int = DEFAULT_LIMIT) -> list[tuple[str, str, str, str]]:
    """Plan, and unless ``dry_run`` write. Returns what was (or would be) changed."""
    if dry_run:
        db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=10)
    else:
        db = sqlite3.connect(str(db_path), timeout=30)
    try:
        todo = plan(db, records, kept_title, limit)
        if not dry_run:
            for job_id, _p, _f, title in todo:
                db.execute("INSERT INTO print_titles(job_id,title,tries) VALUES(?,?,0) ON CONFLICT(job_id) DO UPDATE "
                           "SET title=excluded.title WHERE print_titles.title IS NULL", (job_id, title))
            db.commit()
        return todo
    finally:
        db.close()


def main(dry_run: bool, db_path: Path | None = None, data_dir: Path | None = None) -> int:
    from . import paths
    from .library import LibraryStore
    db_path = db_path or paths.recorder_db_path()
    pf = (data_dir or paths.data_dir()) / "print_files.json"
    try:
        records = json.loads(pf.read_text(encoding="utf-8")).get("records", [])
    except (OSError, ValueError):
        records = []
    lib = LibraryStore(root=(data_dir / "library") if data_dir else None)

    def kept_title(rec: dict[str, Any]) -> str | None:
        try:
            e = lib.entry(rec["gcode_id"]) if rec.get("gcode_id") else None
            p = lib.file_path(e) if e else None
            return print_name.read_title(p, whole=True) if p is not None and p.suffix.lower() == ".3mf" else None
        except Exception:                # noqa: BLE001 - an unreadable file is "no title", never a wrong one
            return None

    done = run(db_path, records, dry_run=dry_run, kept_title=kept_title)
    verb = "would change" if dry_run else "changed"
    print(f"backfill-names: {verb} {len(done)} row(s)")
    for job_id, printer_id, file, title in done:
        print(f"  {job_id}  {printer_id}  {file!r} -> {title!r}")
    return 0
