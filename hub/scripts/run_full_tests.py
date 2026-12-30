"""Run EVERY hub test, in a few fresh processes, and give one answer.

    python -m pytest ...                 # fine for a file or a handful
    python scripts/run_full_tests.py     # the whole suite, from hub/

WHY. One pytest over all ~8,500 tests grows to about 2 GB by the end: thousands of 3D, slicing and preview tests each leave memory the
process keeps (measured: returning freed memory to macOS between files saved only ~75 MB). On a shared Mac a watcher stops any Python
process over 2,000 MB, so a single full run was killed part-way four times that day and said nothing about the tests it never reached.
Here the test files are split into batches, each run by its own pytest that starts empty, so no batch comes near that line; the batches
run one after another, and the run fails if any batch fails.

Output streams as it happens, so a failing test still names itself the moment it fails (`FAILED NOW`, tests/conftest.py)
and a stuck one after 5 minutes (`faulthandler_timeout`, pytest.ini). Extra arguments go to every pytest, e.g. `-x`.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
import time
from pathlib import Path

HUB = Path(__file__).resolve().parents[1]
#: Test files per fresh process. About 45 keeps every batch well under 1.5 GB on the heaviest stretch (the 3D tests).
DEFAULT_BATCH = 45
#: pytest's exit code 0 is the only good one. 5 means NO tests were collected in that batch, which in a full run means
#: files went missing or stopped being collected -- a failure, never green -- unless the caller filtered deliberately
#: (`-k`, `-m`, `--deselect`), when an empty batch is expected. A batch of only skipped tests exits 0, not 5.
SELECTORS = ("-k", "-m", "--deselect")
_COUNT = re.compile(r"(\d+) (passed|failed|skipped|errors?|xfailed|xpassed)")


def batches(root: Path, size: int) -> list[list[str]]:
    """Every test file under tests/, in pytest's own order (sorted paths), split into runs of ``size`` files. A
    sub-folder (tests/e2e) is one batch of its own: it has its own conftest and is collected as a unit."""
    tests = root / "tests"
    top = sorted(p for p in tests.glob("test_*.py"))
    subs = sorted(d for d in tests.iterdir() if d.is_dir() and any(d.rglob("test_*.py")))
    out = [[str(d.relative_to(root))] for d in subs]
    for i in range(0, len(top), size):
        out.append([str(p.relative_to(root)) for p in top[i:i + size]])
    return out


def tally(text: str) -> dict[str, int]:
    """The counts from a pytest summary line ("3 failed, 120 passed, 2 skipped in 9.1s")."""
    lines = [ln for ln in text.splitlines() if " in " in ln and _COUNT.search(ln)]
    found: dict[str, int] = {}
    for n, word in _COUNT.findall(lines[-1] if lines else ""):
        found["errors" if word.startswith("error") else word] = int(n)
    return found


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--batch", type=int, default=DEFAULT_BATCH, help="test files per fresh process")
    args, extra = ap.parse_known_args(argv)
    groups = batches(HUB, max(1, args.batch))
    totals: dict[str, int] = {}
    bad: list[tuple[int, int]] = []
    start = time.monotonic()
    for i, files in enumerate(groups, 1):
        print(f"\n=== batch {i}/{len(groups)}: {files[0]} .. {files[-1]} ({len(files)} file(s))", flush=True)
        proc = subprocess.Popen([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *extra, *files],
                                cwd=HUB, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
        seen: list[str] = []
        assert proc.stdout is not None
        for line in proc.stdout:
            sys.stdout.write(line)
            sys.stdout.flush()
            seen.append(line)
        code = proc.wait()
        for k, v in tally("".join(seen)).items():
            totals[k] = totals.get(k, 0) + v
        filtered = any(a == sel or a.startswith(sel + "=") or (sel == "-k" and a.startswith("-k")) for a in extra for sel in SELECTORS)
        if code != 0 and not (code == 5 and filtered):
            bad.append((i, code))
    mins = (time.monotonic() - start) / 60
    summary = ", ".join(f"{v} {k}" for k, v in sorted(totals.items())) or "no results"
    print(f"\n=== ALL {len(groups)} BATCHES: {summary} in {mins:.1f} min", flush=True)
    for i, code in bad:
        why = ("killed from outside (signal)" if code < 0 or code >= 128 else
               "no tests were collected" if code == 5 else f"pytest exit {code}")
        print(f"=== batch {i} FAILED: {why}", flush=True)
    ran = sum(totals.get(k, 0) for k in ("passed", "failed", "errors", "xfailed", "xpassed"))
    if ran == 0:
        print("=== FAILED: no test ran at all, so this run proves nothing", flush=True)
        return 1
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
