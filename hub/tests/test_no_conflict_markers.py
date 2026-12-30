"""No tracked file may carry a source-control conflict marker.

Written after one reached `main`'s integration branch. `PrinterPilotApp.swift` was committed on a
feature branch with `<<<<<<< HEAD` still in it, so the iOS target did not compile at all -- `error:
source control conflict marker in source file`. Nothing caught it: the hub tests do not build the
app, and the branch's independent review read only the Python it changed.

The guard is here rather than in the Xcode test bundle on purpose: a conflict marker is
the one defect that stops the test bundle from BUILDING, so a check that lives inside it
cannot report the thing it exists to report. This runs in pytest, which needs no compiler.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

# Anchored at the start of a line, which is where git writes them. `=======` needs the
# length check: a markdown rule or a row of equals signs inside a string is not a marker,
# and git's is exactly seven characters on its own line.
MARKER = re.compile(r"^(<{7} |>{7} |={7}$)")


def _tracked_text_files() -> list[Path]:
    out = subprocess.run(["git", "-C", str(REPO), "ls-files", "-z"],
                         capture_output=True, text=True, check=True).stdout
    paths = []
    for rel in out.split("\0"):
        if not rel:
            continue
        p = REPO / rel
        # This file quotes the markers it hunts for, so it would always find itself.
        if not p.is_file() or p.name == Path(__file__).name:
            continue
        paths.append(p)
    return paths


def test_no_tracked_file_carries_a_conflict_marker():
    bad: list[str] = []
    for p in _tracked_text_files():
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue                                    # a binary or unreadable file cannot carry one
        for n, line in enumerate(text.splitlines(), 1):
            if MARKER.match(line):
                bad.append(f"{p.relative_to(REPO)}:{n}: {line[:60]}")
    assert not bad, "unresolved conflict markers are committed:\n" + "\n".join(bad[:20])


def test_the_guard_can_actually_see_a_marker(tmp_path):
    """So the test above cannot pass because the pattern matches nothing. MUTATION: break
    MARKER and this fails."""
    assert MARKER.match("<<<<<<< HEAD")
    assert MARKER.match(">>>>>>> branch-name")
    assert MARKER.match("=======")
    assert not MARKER.match("========")                 # a markdown rule is not a marker
    assert not MARKER.match("# ======= section =======")
    assert not MARKER.match('    s = "<<<<<<< HEAD"')   # a marker inside a string, indented
