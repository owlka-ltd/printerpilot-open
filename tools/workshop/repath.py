#!/usr/bin/env python3
"""Rewrite the live hub's absolute paths inside a CLONED data dir so the sandbox hub only ever touches its own copies.

    repath.py <data dir> <old prefix>=<new prefix> [...]

Text files (json, jsonl, txt, toml) are rewritten in place; every TEXT column of every table of every SQLite file is
updated with replace(). Large media folders are skipped (no paths in them). Prints a count per file. Used by
tools/realdata_sandbox.sh: without it, a Delete tapped in the sandbox would have moved one of the owner's REAL files."""
import os, sqlite3, sys
from pathlib import Path

SKIP_DIRS = {"recordings", "gcode_previews", "preview-cache", "bin", "slicer", "cad", "cad-venv", "search-index-images",
             "online_pictures", "print_pictures", "sites-files", "copies", "chat_attachments"}
TEXT_EXT = {".json", ".jsonl", ".txt", ".toml", ".tsv", ".csv", ".ndjson", ""}


def main() -> int:
    root = Path(sys.argv[1])
    pairs = [tuple(a.split("=", 1)) for a in sys.argv[2:]]
    total = 0
    for dirpath, dirnames, files in os.walk(root):
        rel = Path(dirpath).relative_to(root)
        if rel.parts and rel.parts[0] in SKIP_DIRS:
            dirnames[:] = []
            continue
        for f in files:
            p = Path(dirpath) / f
            if p.suffix in (".sqlite", ".db") and not f.endswith(("-wal", "-shm")):
                try:
                    con = sqlite3.connect(p)
                    n = 0
                    for (t,) in con.execute("select name from sqlite_master where type='table'").fetchall():
                        for col in con.execute(f'pragma table_info("{t}")').fetchall():
                            if (col[2] or "").upper() not in ("TEXT", "", "VARCHAR", "JSON"):
                                continue
                            for old, new in pairs:
                                try:
                                    cur = con.execute(f'update "{t}" set "{col[1]}" = replace("{col[1]}", ?, ?) '
                                                      f'where instr("{col[1]}", ?) > 0', (old, new, old))
                                    n += cur.rowcount
                                except sqlite3.Error:
                                    pass          # an FTS shadow table: rebuilt from its content table
                    con.commit()
                    con.close()
                    if n:
                        print(f"{p.relative_to(root)}: {n} rows")
                        total += n
                except sqlite3.Error as e:
                    print(f"{p.relative_to(root)}: sqlite error {e}")
                continue
            if p.suffix not in TEXT_EXT or p.stat().st_size > 200_000_000:
                continue
            try:
                s = p.read_text()
            except (UnicodeDecodeError, OSError):
                continue
            n = sum(s.count(old) for old, _ in pairs)
            if n:
                for old, new in pairs:
                    s = s.replace(old, new)
                p.write_text(s)
                total += n
    print(f"rewritten: {total}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
