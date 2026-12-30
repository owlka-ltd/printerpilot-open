"""Every Swift file under PrinterPilotTests/ (and PrinterPilotUITests/) is COMPILED by its test target.

WHY. `PrinterPilotTests/LiveNetworkGuardTests.swift` was merged without its entry in
`PrinterPilot.xcodeproj/project.pbxproj`, which lists every file by hand. Nothing compiled it, and `xcodebuild
-only-testing:PrinterPilotTests/LiveNetworkGuardTests` ran ZERO tests and exited 0. A test file that is not in the target is
not a weak test, it is no test, and it looks identical to a passing one.

WHAT THIS CHECKS. Being listed in the file references is not enough (that is the half that is easy to do): the file must be
in the `PBXSourcesBuildPhase` of the target. The chain read is target -> its Sources phase -> build files -> file
references, matched by file name. A target whose folder is a synchronized group (Xcode 16
`PBXFileSystemSynchronizedRootGroup`) compiles everything under the folder by rule, so for those the check is that the
folder is a synchronized root of that target. This project uses explicit entries today, so that branch is not exercised
here; it is written so a move to synchronized groups does not make this test lie.

WHAT IT CANNOT SEE: two files with the same name in different folders (matched by name), or a file excluded from a target by
a membership exception in a synchronized group. Neither exists today.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PBXPROJ = ROOT / "PrinterPilot.xcodeproj" / "project.pbxproj"

# folder -> the target that must compile it
TARGETS = {"PrinterPilotTests": "PrinterPilotTests", "PrinterPilotUITests": "PrinterPilotUITests"}


def _section(text: str, name: str) -> str:
    m = re.search(rf"/\* Begin {name} section \*/(.*?)/\* End {name} section \*/", text, re.S)
    return m.group(1) if m else ""


def compiled_names(text: str, target: str) -> set[str] | None:
    """File names in the target's Sources build phase, or None if the target does not exist."""
    nt = _section(text, "PBXNativeTarget")
    t = re.search(rf"\n\t\t(\w+) /\* {re.escape(target)} \*/ = \{{(.*?)\n\t\t\}};", nt, re.S)
    if not t:
        return None
    phases = re.search(r"buildPhases = \((.*?)\);", t.group(2), re.S).group(1)
    phase_ids = re.findall(r"(\w+) /\* Sources \*/", phases)
    sources = _section(text, "PBXSourcesBuildPhase")
    file_ids: list[str] = []
    for pid in phase_ids:
        p = re.search(rf"\n\t\t{pid} /\* Sources \*/ = \{{(.*?)\n\t\t\}};", sources, re.S)
        if p:
            file_ids += re.findall(r"(\w+) /\* .*? in Sources \*/", re.search(r"files = \((.*?)\);", p.group(1), re.S).group(1))
    build_files = _section(text, "PBXBuildFile")
    refs = _section(text, "PBXFileReference")
    names: set[str] = set()
    for bid in file_ids:
        b = re.search(rf"\n\t\t{bid} /\* .*? \*/ = \{{[^\n]*fileRef = (\w+)", build_files)
        if not b:
            continue
        r = re.search(rf"\n\t\t{b.group(1)} /\* .*? \*/ = \{{[^\n]*?path = \"?([^\";]+)\"?;", refs)
        if r:
            names.add(Path(r.group(1)).name)
    return names


def synchronized_roots(text: str, target: str) -> set[str]:
    """Folder paths that are synchronized roots of the target (Xcode 16), if the project uses them."""
    nt = _section(text, "PBXNativeTarget")
    t = re.search(rf"\n\t\t(\w+) /\* {re.escape(target)} \*/ = \{{(.*?)\n\t\t\}};", nt, re.S)
    if not t:
        return set()
    groups = re.search(r"fileSystemSynchronizedGroups = \((.*?)\);", t.group(2), re.S)
    if not groups:
        return set()
    sync = _section(text, "PBXFileSystemSynchronizedRootGroup")
    out = set()
    for gid in re.findall(r"(\w+) /\*", groups.group(1)):
        g = re.search(rf"\n\t\t{gid} /\* .*? \*/ = \{{(.*?)\n\t\t\}};", sync, re.S)
        if g and (p := re.search(r"path = \"?([^\";]+)\"?;", g.group(1))):
            out.add(p.group(1))
    return out


def missing(text: str, root: Path = ROOT) -> list[str]:
    """One sentence per Swift file that no target compiles."""
    problems: list[str] = []
    for folder, target in TARGETS.items():
        files = sorted((root / folder).rglob("*.swift")) if (root / folder).is_dir() else []
        if not files:
            continue
        names = compiled_names(text, target)
        if names is None:
            problems.append(f"{folder}/ has Swift files but the project has no target called {target}")
            continue
        sync = synchronized_roots(text, target)
        for f in files:
            if f.name in names or folder in sync:
                continue
            problems.append(
                f"{f.relative_to(root)} is not compiled: it is not in the Sources build phase of the {target} target. "
                f"Add it to the {target} target in PrinterPilot.xcodeproj (File inspector > Target Membership, or a "
                f"PBXBuildFile + PBXFileReference + group + Sources entry). Until then its tests never run and "
                f"`-only-testing` on it executes 0 tests and exits 0."
            )
    return problems


def test_every_ios_test_file_is_in_its_targets_sources_phase():
    text = PBXPROJ.read_text()
    assert "PBXSourcesBuildPhase" in text, "could not read the project file"
    problems = missing(text)
    assert not problems, "\n".join(problems)


def test_the_check_goes_red_for_a_file_the_target_does_not_compile():
    """The check must actually be able to fail: take the real project, remove one file's Sources entry, and expect a finding."""
    text = PBXPROJ.read_text()
    victim = "LiveNetworkGuardTests.swift"
    assert missing(text) == [], "the real project should be clean for this mutation to mean anything"
    mutated = re.sub(rf"\n\t\t\t\t\w+ /\* {re.escape(victim)} in Sources \*/,", "", text)
    assert mutated != text, "the mutation removed nothing; the project no longer lists the guard test"
    found = missing(mutated)
    assert len(found) == 1 and victim in found[0] and "PrinterPilotTests target" in found[0], found
    # Listed as a file reference alone is NOT enough.
    assert victim in re.sub(r"\n[^\n]*in Sources[^\n]*"+re.escape(victim)+r"[^\n]*", "", mutated)


def test_a_synchronized_root_counts_for_everything_under_it():
    fake = (
        "/* Begin PBXFileSystemSynchronizedRootGroup section */\n\t\tAAA /* PrinterPilotTests */ = {\n\t\t\tisa = X;\n\t\t\tpath = PrinterPilotTests;\n\t\t};\n"
        "/* End PBXFileSystemSynchronizedRootGroup section */\n"
        "/* Begin PBXNativeTarget section */\n\t\tTTT /* PrinterPilotTests */ = {\n\t\t\tbuildPhases = (\n\t\t\t);\n"
        "\t\t\tfileSystemSynchronizedGroups = (\n\t\t\t\tAAA /* PrinterPilotTests */,\n\t\t\t);\n\t\t};\n/* End PBXNativeTarget section */\n"
    )
    assert synchronized_roots(fake, "PrinterPilotTests") == {"PrinterPilotTests"}
