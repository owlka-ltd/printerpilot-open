"""Reasons a test cannot run on Windows, given in words, as ``pytest.mark.skipif`` marks.

A skip here means "this test is about something that does not exist on Windows", NOT "this fails there and we gave up":
a test that should work on Windows is never marked. Each mark names what is missing so the skip report reads as a list
of differences, and the slice that gives Windows its own version is named where there is one.
"""
import os
import sys

import pytest

WINDOWS = sys.platform == "win32"

no_file_modes = pytest.mark.skipif(
    WINDOWS, reason="asserts the mechanics of Unix permission bits (a umask, a chmod to 0644, the mode seen mid-replace); "
                    "Windows has no such bits. Whether a file is PRIVATE is asserted on both with ``assert_private``")

posix_stand_in_program = pytest.mark.skipif(
    WINDOWS, reason="runs a stand-in program written as a #! script; Windows cannot start a file by its #! line")

mac_only = pytest.mark.skipif(
    WINDOWS, reason="tests something that only exists on a Mac (its installer, sandbox, keychain or signing tools)")


def windows_xfail(slice_name: str, why: str):
    """A test that fails on Windows BECAUSE of work a later slice owns. ``strict``: when that slice fixes it the test
    starts passing and the run turns red until this mark is removed, so a mark cannot outlive its reason."""
    return pytest.mark.xfail(WINDOWS, reason=f"{slice_name}: {why}", strict=True)


mac_installer_script = pytest.mark.skipif(
    WINDOWS, reason="checks a Mac installer shell script with bash; bash on Windows is the WSL stub "
                    "(the Windows installer is slice W5)")


def windows_acl_principals(path) -> list[tuple[str, str]]:
    """[(principal, rights)] on a Windows file, read back by ``icacls`` (a reader independent of the ctypes that set it).
    ``rights`` is the text in the brackets, e.g. ``"(F)"`` or ``"(I)(F)"`` (``(I)`` = inherited)."""
    import re
    import subprocess
    out = subprocess.run(["icacls", str(path)], capture_output=True, text=True, check=True).stdout
    rows = []
    for line in out.splitlines():
        line = line.strip()
        if not line or line.startswith("Successfully processed"):
            continue
        if line.lower().startswith(str(path).lower()):
            line = line[len(str(path)):].strip()
        m = re.match(r"^(.+?):((?:\(\w+(?:,\w+)*\))+)$", line)
        assert m, f"unrecognised icacls line: {line!r}"
        rows.append((m.group(1), m.group(2)))
    return rows


def assert_private(path) -> None:
    """The file is readable by its owner alone: mode 0600 on a Mac; on Windows an access list with exactly one entry, the
    signed-in user, granting full control and inherited from nowhere."""
    import os
    import stat
    if not WINDOWS:
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
        return
    import subprocess
    me = subprocess.run(["whoami"], capture_output=True, text=True, check=True).stdout.strip().lower()
    rows = windows_acl_principals(path)
    assert [(n.lower(), r) for n, r in rows] == [(me, "(F)")], rows


mac_layout_pack = pytest.mark.skipif(
    WINDOWS, reason="builds a stand-in kernel pack in the Mac layout (bin/python3, a link to a folder, a #! program); the Windows "
                    "layout (python.exe at the top) is pinned by tests/test_cad_kernel_pack_windows.py")


def skip_unless_windows_cad_job() -> None:
    """Module-level gate for tests that drive the REAL design sandbox. On a Mac they run whenever the sandbox is there. On Windows
    they run only in the CI job that builds the kernel pack and sets ``PRINTERPILOT_WINDOWS_CAD=1`` (slice W7): they start real
    programs inside an AppContainer, and the general hub job has neither the pack nor a reason to pay for that."""
    if WINDOWS and os.environ.get("PRINTERPILOT_WINDOWS_CAD") != "1":
        pytest.skip("drives the real design sandbox; on Windows that runs in the CAD job (slice W7), which sets "
                    "PRINTERPILOT_WINDOWS_CAD=1", allow_module_level=True)


def covered_on_windows_by(where: str):
    """A Mac-shaped sandbox test (it reads sandbox-exec's argv or drives its profile). Skipped on Windows BY NAME, saying which
    Windows test or CI check holds the same guarantee there, so a skip reads as 'moved', not 'dropped'."""
    return pytest.mark.skipif(WINDOWS, reason=f"drives the Mac sandbox-exec profile; the Windows guarantee is held by {where}")
