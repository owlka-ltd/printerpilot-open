#!/usr/bin/env python3
"""Run the whole hub (and devd) test suite, one test FILE per pytest process, and add up the result.

WHY: one `pytest` over all of hub/tests grows past 2 GB, and the Mac mini's kill-switch watcher SIGTERMs any single Python
process over 2,000 MB (a memory watcher on the machine it was written on). The run
then dies part way with exit 143 and no total, so "how many tests fail" had no answer. That ceiling is a safety control and
is NOT raised here: each file gets a fresh interpreter, so memory is returned between files.

    hub/.venv/bin/python hub/scripts/run_tests_chunked.py            # hub + devd, 4 files at a time
    hub/.venv/bin/python hub/scripts/run_tests_chunked.py -j 2 -k cad   # only files whose name contains "cad"
    hub/.venv/bin/python hub/scripts/run_tests_chunked.py --hub-only

Prints every failing test id, every file whose process died (a signal, a crash, or no pytest summary), and one total line:
    TOTAL: <passed> passed, <failed> failed, <errors> errors, <skipped> skipped, <dead> files died  (<n> files)
Exit status 0 only when nothing failed, errored or died. A file that died is reported as such, never counted as passed.
Aggregate memory: -j processes at once (default 4), each well under 2 GB, against the watcher's 12 GB all-Python ceiling.
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HUB = Path(__file__).resolve().parents[1]
REPO = HUB.parent
SUITES = {"hub": HUB, "devd": REPO / "devd"}
_COUNT = re.compile(r"(\d+) (passed|failed|errors?|skipped|xfailed|xpassed|deselected)\b")


def _files(root: Path, k: str | None) -> list[Path]:
    out = sorted((root / "tests").rglob("test_*.py"))
    return [f for f in out if not k or k in f.name]


def _run(root: Path, f: Path, py: str, timeout: int) -> dict:
    rel = f.relative_to(root).as_posix()
    t0 = time.time()
    # EACH FILE GETS ITS OWN BASETEMP. Concurrent pytest processes share `pytest-of-<user>/`, and every session prunes the
    # older `pytest-N` folders on start (keeping 3), which deleted the LIVE tmp_path of a sibling running with -j 4:
    # FileNotFoundError in setup, on a different file each run.
    base = tempfile.mkdtemp(prefix="pytest-chunk-")
    cmd = [py, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--no-header", "-rfE", f"--basetemp={base}/t", rel]
    try:
        p = subprocess.run(cmd, cwd=root, capture_output=True, text=True, timeout=timeout)
        out, rc = p.stdout + p.stderr, p.returncode
    except subprocess.TimeoutExpired as e:
        out, rc = (e.stdout or b"").decode("utf-8", "replace") if isinstance(e.stdout, bytes) else (e.stdout or ""), "timeout"
    finally:
        shutil.rmtree(base, ignore_errors=True)
    tail = "\n".join(out.strip().splitlines()[-3:])
    counts = {"passed": 0, "failed": 0, "errors": 0, "skipped": 0}
    summary = [ln for ln in out.splitlines() if re.search(r"\b(passed|failed|error|errors|skipped|no tests ran)\b", ln) and " in " in ln]
    if summary:
        for n, what in _COUNT.findall(summary[-1]):
            key = "errors" if what.startswith("error") else what
            if key in counts:
                counts[key] += int(n)
    failed_ids = [ln.split(" ", 1)[1].split(" - ")[0] for ln in out.splitlines() if ln.startswith(("FAILED ", "ERROR "))]
    # pytest exit 5 = no tests collected (a helper module named test_*): not a death.
    dead = rc == "timeout" or (isinstance(rc, int) and (rc < 0 or rc not in (0, 1, 5))) or (rc == 1 and not summary)
    return {"suite": root.name, "file": rel, "rc": rc, "dead": dead, "secs": time.time() - t0, "tail": tail,
            "failed_ids": failed_ids, **counts}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-j", "--jobs", type=int, default=4)
    ap.add_argument("-k", help="only test files whose name contains this")
    ap.add_argument("--hub-only", action="store_true")
    ap.add_argument("--python", default=sys.executable, help="interpreter to run pytest with (default: this one)")
    ap.add_argument("--timeout", type=int, default=1800, help="seconds per file before it is reported as died")
    a = ap.parse_args()
    jobs = [(root, f) for name, root in SUITES.items() if not (a.hub_only and name != "hub") for f in _files(root, a.k)]
    print(f"{len(jobs)} test files, {a.jobs} at a time, with {a.python}", flush=True)
    results = []
    with ThreadPoolExecutor(max_workers=max(1, a.jobs)) as ex:
        for r in ex.map(lambda j: _run(j[0], j[1], a.python, a.timeout), jobs):
            results.append(r)
            mark = "DIED" if r["dead"] else ("FAIL" if r["failed"] or r["errors"] else "ok")
            print(f"{mark:4} {r['suite']}/{r['file']}  {r['passed']}p {r['failed']}f {r['errors']}e {r['skipped']}s  "
                  f"{r['secs']:.0f}s", flush=True)
    tot = {k: sum(r[k] for r in results) for k in ("passed", "failed", "errors", "skipped")}
    dead = [r for r in results if r["dead"]]
    print()
    for r in results:
        for t in r["failed_ids"]:
            print(f"FAILED {r['suite']}/{t}")
    for r in dead:
        print(f"DIED   {r['suite']}/{r['file']} (exit {r['rc']}; 143 or -15 is a SIGTERM, e.g. the memory ceiling)\n       {r['tail']}")
    print(f"TOTAL: {tot['passed']} passed, {tot['failed']} failed, {tot['errors']} errors, {tot['skipped']} skipped, "
          f"{len(dead)} files died  ({len(results)} files)")
    return 0 if not (tot["failed"] or tot["errors"] or dead) else 1


if __name__ == "__main__":
    os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
    sys.exit(main())
