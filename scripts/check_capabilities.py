#!/usr/bin/env python3
"""THE CAPABILITY CHECKLIST, AS A RELEASE GATE (redesign).

It replaces the old parity file's question ("does a desktop FILE exist for this phone file?") with the one the user cares about: **can
a person do this thing on the iPhone AND on the Mac, and is there a real test on each side that presses the control and checks the
result?** One row per capability in `docs/capabilities.json`:

    {"area": "Printers", "capability": "See the verdict and its age",
     "ios": ["PrinterPilotTests/OverviewTests.swift::testVerdictTicksAndGoesStale"],
     "mac": ["desktop/src/__tests__/overview.test.tsx::goes stale when the hub is silent"]}

A row passes when every named test exists in that file (Swift: `func <name>(`; Rust: `fn <name>(`; vitest: `it('<name>'` /
`test("<name>"`).
The suites themselves must be green for the release (the release script runs them); this gate makes sure each
capability HAS a test on both sides, so a capability can no longer be "mirrored" by a file that does nothing.

A row may instead carry `"gap": "<plain reason and what closes it>"` on one side. Gaps are printed and make the gate FAIL unless
`--allow-gaps` is given, which the release card names explicitly (so the user sees what is missing).

Exit 0 = every row has tests on both sides (or gaps allowed). Exit 1 = a missing test or a disallowed gap.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ALLOWED_DIFFERENCES = ("phone-only", "mac-only")


def test_exists(ref: str) -> bool:
    path, _, name = ref.partition("::")
    f = ROOT / path
    if not name or not f.is_file():
        return False
    text = f.read_text(encoding="utf-8", errors="replace")
    if f.suffix == ".swift":
        return re.search(r"func\s+" + re.escape(name) + r"\s*\(", text) is not None
    if f.suffix == ".py":
        return re.search(r"def\s+" + re.escape(name) + r"\s*\(", text) is not None
    if f.suffix == ".rs":
        return re.search(r"fn\s+" + re.escape(name) + r"\s*\(", text) is not None
    return re.search(r"\b(?:it|test)\s*\(\s*(['\"`])" + re.escape(name) + r"\1", text) is not None


def check(doc: dict, allow_gaps: bool) -> tuple[list[str], list[str]]:
    problems, gaps = [], []
    for i, row in enumerate(doc.get("rows") or []):
        label = f"{row.get('area')}: {row.get('capability')}"
        for side in ("ios", "mac"):
            if row.get(side) in ALLOWED_DIFFERENCES:
                if not row.get("why"):
                    problems.append(f"{label} [{side}]: an allowed difference needs a `why`")
                continue
            gap = row.get(f"{side}_gap")
            refs = row.get(side) or []
            if gap:
                gaps.append(f"{label} [{side}]: {gap}")
                continue
            if not refs:
                problems.append(f"{label} [{side}]: no test named")
            for ref in refs:
                if not test_exists(ref):
                    problems.append(f"{label} [{side}]: test not found: {ref}")
    if gaps and not allow_gaps:
        problems.append(f"{len(gaps)} gap(s) and --allow-gaps was not given")
    return problems, gaps


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--allow-gaps", action="store_true")
    ap.add_argument("--file", default=str(ROOT / "docs" / "capabilities.json"))
    a = ap.parse_args()
    doc = json.loads(Path(a.file).read_text(encoding="utf-8"))
    problems, gaps = check(doc, a.allow_gaps)
    rows = len(doc.get("rows") or [])
    for g in gaps:
        print("GAP   " + g)
    for p in problems:
        print("FAIL  " + p)
    print(f"{rows} capabilities, {len(gaps)} gap(s), {len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
