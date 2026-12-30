#!/usr/bin/env python3
"""docs/ACTIONS.md is the standard: every action on every screen of the iPhone and Mac apps, and the test that proves it.
This holds the tests to it.

    tools/check_actions.py                       no simulator: every row's test exists and calls covers("<id>"); no test
                                                 claims an id the list does not have; no id twice; every external row
                                                 gives a reason; every `unproved` row is listed, with its reason,
                                                 under a "### ... cannot prove yet" heading
    tools/check_actions.py --suites ios|mac      the test classes / sweep scripts the sweep runs for that app
    tools/check_actions.py --suites ios --shard I/N
                                                 only shard I (1-based) of N: the classes dealt out so each shard has about the
                                                 same number of test methods (largest first, to the lightest shard). Every class
                                                 is in exactly one shard, and a new class lands in one without touching CI.
    tools/check_actions.py --covered <dir> [ios|mac]
                                                 after a sweep: every row of that app (both if omitted; external rows
                                                 excepted) was proved by a passing test in THIS run (<dir>/<id> is
                                                 written by covers() after its assertions)
    --app ios|mac                                with either of the above: hold only ONE app's half to the standard, for
                                                 a change that ships one app (the Mac half lands before the iPhone's).
                                                 `--app mac` skips ios.* rows and the iPhone controls list, ignores what
                                                 iPhone test classes claim, and checks a user.* row only for the Mac
                                                 proofs it names (a SweepMac* script); a user.* row naming none is the
                                                 other app's. `--covered <dir> mac` implies `--app mac`.
    tools/check_actions.py --selftest            the heading-skip parsing (rows under "Being built" / "not built" /
                                                 "do not have yet" headings are not yet the standard and are ignored)
Exit 1, naming every gap, on any failure.

Where proofs live: iPhone rows (`ios.*`): XCUITest classes in PrinterPilotUITests/*.swift; `covers("id")` in that class's file.
  Mac rows (`mac.*`): sweep scripts desktop/sweep/<Name>.mjs; "Proved by" names the file stem; `covers('id')` in it. the user's
  rows (`user.*`): either; "Proved by" names the class or script that proves it on each app it applies to
                         (several may be listed, separated by `+`).
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOC = ROOT / "docs" / "ACTIONS.md"
IOS_TESTS = ROOT / "PrinterPilotUITests"
MAC_TESTS = ROOT / "desktop" / "sweep"
ROW = re.compile(r"^\|\s*`([a-z0-9_.-]+)`\s*\|(.*)\|\s*([A-Za-z0-9_+ ]+|external)\s*\|\s*$")
# covers("a", "b") / covers('a') / a helper's `covers: "a"` argument / covered(["a"], ...)
COVERS = re.compile(r"""covers\(([^)]*)\)|covers:\s*("[^"]*")|covered\(\[([^\]]*)\]""")
ID = re.compile(r"""["']([a-z0-9_.-]+)["']""")
CLASS = re.compile(r"\bclass\s+([A-Za-z0-9_]+)\s*:")
CONTROLS = {"ios": ROOT / "docs" / "actions" / "ios-controls.md", "mac": ROOT / "docs" / "actions" / "mac-controls.md"}
# A row the made-up workshop cannot reach yet: "Proved by" says `unproved` and the row is listed, with its reason, as
# `- <id>[, <id>...][ (Mac half)]: <reason>` under a heading ending "cannot prove yet". It is never asked of a sweep.
UNPROVED_HEADING = re.compile(r"^#{2,4}\s.*cannot prove yet\s*$")
UNPROVED_ITEM = re.compile(r"^-\s+([a-z0-9_.,\s-]+?)(?:\s+\([^)]*\))?:\s+(\S.*)$")
CONTROL = re.compile(r"^\|\s*`?((?:ios|mac)\.[a-z0-9_.-]+)`?\s*\|.*\|\s*`?([a-z0-9_.-]+)`?\s*\|\s*$")


NOT_YET = re.compile(r"being built|not built|do not have yet", re.I)


def parse_rows(text: str):
    """Rows of the table. Rows under a heading that says the feature is "Being built", "not built" or "do not have yet" are
    not yet the standard, so they are skipped (by the static check and --covered alike)."""
    out = []
    skipping = False
    for n, line in enumerate(text.splitlines(), 1):
        if line.startswith("#"):
            skipping = bool(NOT_YET.search(line))
            continue
        if skipping:
            continue
        m = ROW.match(line)
        if m:
            by = [b.strip() for b in m.group(3).split("+") if b.strip()]
            out.append({"id": m.group(1), "body": m.group(2), "by": by, "line": n})
    return out


def rows():
    return parse_rows(DOC.read_text())


def shard_suites(suites: list, i: int, n: int) -> list:
    """Shard i (1-based) of n: classes dealt largest-first to the lightest shard, by their number of test methods."""
    def weight(c):
        f = ROOT / "PrinterPilotUITests" / f"{c}.swift"
        return max(1, len(re.findall(r"func test\w+\(", f.read_text()))) if f.is_file() else 1
    shards = [[] for _ in range(n)]
    load = [0] * n
    for c in sorted(suites, key=lambda c: (-weight(c), c)):
        k = min(range(n), key=lambda j: (load[j], j))
        shards[k].append(c)
        load[k] += weight(c)
    return sorted(shards[i - 1])


def selftest() -> int:
    every = [c for c in ("A", "B", "C", "D", "E", "F", "G")]
    parts = [shard_suites(every, k, 3) for k in (1, 2, 3)]
    assert sorted(sum(parts, [])) == every and all(parts), parts
    row = "| `ios.x.a` | does a thing | SomeTests |\n"
    doc = ("## Standard\n" + row + "### Being built\n" + row.replace("x.a", "x.b") + "### Complaints about things the apps "
           "do not have yet\n" + row.replace("x.a", "x.c") + "## Next\n" + row.replace("x.a", "x.d") + "#### NOT BUILT\n"
           + row.replace("x.a", "x.e"))
    got = [r["id"] for r in parse_rows(doc)]
    assert got == ["ios.x.a", "ios.x.d"], got
    print("check_actions selftest ok")
    return 0


def unproved_list() -> dict:
    """{id: (line, reason)} from the "cannot prove yet" section(s) of docs/ACTIONS.md."""
    out, inside = {}, False
    for n, line in enumerate(DOC.read_text().splitlines(), 1):
        if line.startswith("#"):
            inside = bool(UNPROVED_HEADING.match(line))
            continue
        m = UNPROVED_ITEM.match(line) if inside else None
        if m:
            for i in (x.strip() for x in m.group(1).split(",")):
                if i:
                    out[i] = (n, m.group(2))
    return out


def unproved(r) -> bool:
    return r["by"] == ["unproved"]


def app_of(rid: str) -> str:
    return "mac" if rid.startswith("mac.") else "ios" if rid.startswith("ios.") else "alex"


def proof_app(name: str, kind: dict) -> str:
    """Which app a "Proved by" name tests: what its file is, else by its name (a missing Mac script is SweepMac*)."""
    return kind.get(name) or ("mac" if name.startswith("SweepMac") else "ios")


def proofs_for(r, only: str | None, kind: dict) -> list:
    """The proofs of row `r` that this run holds it to. Every one with no `--app`; one app's only with it."""
    if only is None or app_of(r["id"]) == only:
        return r["by"]
    return [b for b in r["by"] if proof_app(b, kind) == only]


def in_scope(r, only: str | None) -> bool:
    return only is None or app_of(r["id"]) in (only, "alex")


def claims(only: str | None = None):
    """({test class or sweep script: ids its file claims}, {id: files claiming it}, {name: 'ios'|'mac'})."""
    by_name, everywhere, kind = {}, {}, {}
    files = [(f, "ios") for f in sorted(IOS_TESTS.glob("*.swift"))]
    if MAC_TESTS.is_dir():
        files += [(f, "mac") for f in sorted(MAC_TESTS.glob("*.mjs"))]
    files = [(f, k) for f, k in files if only is None or k == only]
    for f, k in files:
        src = f.read_text()
        ids = {i for groups in COVERS.findall(src) for c in groups for i in ID.findall(c)}
        names = CLASS.findall(src) if k == "ios" else [f.stem]
        for n in names:
            by_name.setdefault(n, set()).update(ids)
            kind[n] = k
        for i in ids:
            everywhere.setdefault(i, set()).add(f.name)
    return by_name, everywhere, kind


def static(only: str | None = None) -> list:
    errs = []
    rs = rows()
    if len(rs) < 10:
        return [f"{DOC} has {len(rs)} rows: the table did not parse"]
    seen = {}
    for r in rs:
        if r["id"] in seen:
            errs.append(f"line {r['line']}: {r['id']} is listed twice (also line {seen[r['id']]})")
        seen[r["id"]] = r["line"]
    by_name, everywhere, kind = claims(only)
    listed = unproved_list()
    for i, (n, _) in sorted(listed.items()):
        if i not in seen:
            errs.append(f"line {n}: {i} is listed as unproved but is not a row of docs/ACTIONS.md")
    for r in rs:
        if not in_scope(r, only):
            continue
        if r["by"] == ["external"]:
            if "external:" not in r["body"]:
                errs.append(f"line {r['line']}: {r['id']} is external but its row does not say why (`external: <reason>`)")
            continue
        if unproved(r):
            if r["id"] not in listed:
                errs.append(f"line {r['line']}: {r['id']} is unproved but is not listed with its reason under a "
                            f"\"cannot prove yet\" heading")
            continue
        for b in proofs_for(r, only, kind):
            if b not in by_name:
                errs.append(f"line {r['line']}: {r['id']} names {b}, and no UI test class or desktop/sweep script has that name")
            elif r["id"] not in by_name[b]:
                errs.append(f"line {r['line']}: {r['id']} has no covers(\"{r['id']}\") in {b}: nothing proves it")
            elif app_of(r["id"]) not in ("alex", kind[b]):
                errs.append(f"line {r['line']}: {r['id']} is a {app_of(r['id'])} row but {b} tests the {kind[b]} app")
    # Every control of each app is listed one by one and names the row that covers it.
    for app, f in CONTROLS.items():
        if only is not None and app != only:
            continue
        if not f.exists():
            errs.append(f"{f} is missing: every {app} control must be listed and mapped to a row")
            continue
        n = 0
        ctrl_seen = set()
        for k, line in enumerate(f.read_text().splitlines(), 1):
            m = CONTROL.match(line)
            if not m:
                continue
            n += 1
            if m.group(1) in ctrl_seen:
                errs.append(f"{f.name} line {k}: control {m.group(1)} is listed twice")
            ctrl_seen.add(m.group(1))
            if m.group(2) not in seen:
                errs.append(f"{f.name} line {k}: control {m.group(1)} names row {m.group(2)}, which is not in docs/ACTIONS.md")
        if n < 100:
            errs.append(f"{f} has {n} controls: the table did not parse")
    for i, files in sorted(everywhere.items()):
        if i not in seen:
            errs.append(f"{', '.join(sorted(files))} claims covers(\"{i}\"), which is not in docs/ACTIONS.md")
    return errs


def wanted(r, app: str | None, kind: dict) -> bool:
    if r["by"] in (["external"], ["unproved"]):
        return False
    return app is None or any(proof_app(b, kind) == app for b in r["by"])


def covered(d: Path, app: str | None) -> list:
    done = {p.name for p in d.iterdir()} if d.is_dir() else set()
    _, _, kind = claims()
    return [f"{r['id']} ({' + '.join(r['by'])}) was not proved by any passing test in this run"
            for r in rows() if wanted(r, app, kind) and r["id"] not in done]


def main(argv):
    if argv[:1] == ["--selftest"]:
        return selftest()
    argv = list(argv)
    only = None
    if "--app" in argv:
        i = argv.index("--app")
        if i + 1 >= len(argv) or argv[i + 1] not in ("ios", "mac"):
            print("check_actions: --app takes ios or mac")
            return 2
        only = argv[i + 1]
        del argv[i:i + 2]
    if argv[:1] == ["--suites"]:
        app = argv[1] if len(argv) > 1 else (only or "ios")
        _, _, kind = claims()
        names = sorted({b for r in rows() for b in r["by"] if kind.get(b) == app})
        if "--shard" in argv:
            try:
                i, n = (int(x) for x in argv[argv.index("--shard") + 1].split("/"))
                assert 1 <= i <= n
            except (ValueError, IndexError, AssertionError):
                print("check_actions: --shard takes I/N, for example 1/3")
                return 2
            names = shard_suites(names, i, n)
        print(" ".join(names))
        return 0
    if argv[:1] == ["--covered"]:
        if len(argv) < 2:
            print("check_actions: --covered needs the folder a sweep wrote")
            return 2
        app = argv[2] if len(argv) > 2 else None
        if app is not None and only is not None and app != only:
            print(f"check_actions: --covered ... {app} and --app {only} disagree")
            return 2
        only = only or app
    errs = static(only)
    if argv[:1] == ["--covered"]:
        errs += covered(Path(argv[1]), only)
    if errs:
        print("ACTIONS CHECK FAILED: docs/ACTIONS.md is the standard and these break it:")
        for e in errs:
            print("  -", e)
        return 1
    _, _, kind = claims(only)
    rs = [r for r in rows() if in_scope(r, only) and (only is None or app_of(r["id"]) == only or proofs_for(r, only, kind))]
    ext = sum(r["by"] == ["external"] for r in rs)
    unp = sum(unproved(r) for r in rs)
    per = {k: sum(app_of(r["id"]) == k for r in rs) for k in ("ios", "mac", "alex")}
    scope = "" if only is None else f" [{'Mac' if only == 'mac' else 'iPhone'} half only: {'ios' if only == 'mac' else 'mac'}.* rows not checked]"
    print(f"actions check: {len(rs)} actions (iPhone {per['ios']}, Mac {per['mac']}, the user's complaints {per['alex']}), "
          f"{len(rs) - ext - unp} proved by tests, {ext} external and {unp} not provable on the workshop yet "
          f"(each with its reason){scope}"
          + (f" — every {only or 'iPhone and Mac'} one proved in this run" if argv[:1] == ["--covered"] else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
