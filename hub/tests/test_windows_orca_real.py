"""Slice W3 against the REAL OrcaSlicer 2.4.2 for Windows. Skipped everywhere else, with the reason in the skip line.

The Windows CI job downloads the pinned portable build (``hub/orca_windows_pin.json``, SHA-256 checked), unpacks it, and
points ``PRINTERPILOT_WINDOWS_ORCA_EXE`` at its ``orca-slicer.exe``. Without that variable, or off Windows, nothing here runs:
there is no Orca to ask. The Mac-runnable half of the slice is ``test_orca_on_windows.py``.

Slices here are a 20 mm cube. The folder names carry a space and an accent (``Zoë Smith``) on purpose: that is what a real
Windows profile folder looks like, and Orca's argument handling is the part most likely to break on it."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from platform_marks import WINDOWS

EXE = os.environ.get("PRINTERPILOT_WINDOWS_ORCA_EXE", "")
pytestmark = pytest.mark.skipif(
    not (WINDOWS and EXE and os.path.isfile(EXE)),
    reason="needs a real Windows PC and OrcaSlicer for Windows: set PRINTERPILOT_WINDOWS_ORCA_EXE to its orca-slicer.exe "
           "(the Windows CI job downloads the pinned 2.5.1 portable build and does)")

from printerpilot_hub import hostos  # noqa: E402
from printerpilot_hub.slicer import orca_install, runner  # noqa: E402
from printerpilot_hub.slicer.profiles import ProfileStore  # noqa: E402

PINNED_VERSION = "2.5.1"
U1_MACHINE, U1_PROCESS, U1_FILAMENT = ("Snapmaker U1 (0.4 nozzle)", "0.20 Standard @Snapmaker U1 (0.4 nozzle)", "Snapmaker PLA @U1")


@pytest.fixture(autouse=True)
def the_real_orca(monkeypatch):
    monkeypatch.setenv("PRINTERPILOT_ORCA_BIN", EXE)
    monkeypatch.delenv("PRINTERPILOT_ORCA_PROFILES", raising=False)
    monkeypatch.delenv("PRINTERPILOT_ORCA_CALIB", raising=False)


@pytest.fixture
def store():
    return ProfileStore()          # no root given: the hub finds the profiles beside the exe by itself


@pytest.fixture
def cube(tmp_path):
    from test_orca_real import cube_stl
    d = tmp_path / "Zoë Smith" / "My Models"
    d.mkdir(parents=True)
    return cube_stl(d / "pièce é.stl")


def test_the_hub_finds_this_orca_and_its_profiles_and_calibration_models_beside_the_exe():
    got = orca_install.locate_windows()
    assert got is not None and got.exe == Path(EXE) and got.how == "PRINTERPILOT_ORCA_BIN"
    assert runner.orca_binary() == EXE
    root = ProfileStore().root
    assert root == Path(EXE).resolve().parent / "resources" / "profiles" and (root / "Snapmaker.json").is_file()
    from printerpilot_hub.slicer import calibration
    assert any(calibration.calib_root().glob("*")), calibration.calib_root()


def test_the_version_of_this_orca_is_read_and_is_the_pinned_one():
    """A portable copy has no registry entry and (measured) prints no help text to a pipe, so this is the version line at the top of
    Orca's own log from a throw-away ``--info`` call. If that log line does not arrive the version is None and this fails BY NAME. It
    is not allowed to settle for 'unknown': that would hide a source that stopped working."""
    assert orca_install.read_version(EXE) == PINNED_VERSION


def test_the_exes_own_version_resource_is_not_the_version():
    """Why the version is not read from the file's properties: measured on the 2.4.2 zip, the fixed file info says 2.0.0.0."""
    import ctypes
    from ctypes import wintypes
    v = ctypes.WinDLL("version")
    size = v.GetFileVersionInfoSizeW(EXE, None)
    if not size:
        return                                            # no version resource at all: the same conclusion
    buf = ctypes.create_string_buffer(size)
    assert v.GetFileVersionInfoW(EXE, 0, size, buf)
    ptr, ln = ctypes.c_void_p(), wintypes.UINT()
    assert v.VerQueryValueW(buf, "\\", ctypes.byref(ptr), ctypes.byref(ln))
    ms, ls = ctypes.cast(ptr.value + 8, ctypes.POINTER(ctypes.c_uint32 * 2)).contents
    print("exe fixed file version:", ms >> 16, ms & 0xFFFF, ls >> 16, ls & 0xFFFF)
    assert (ms >> 16, ms & 0xFFFF) != (2, 4)


async def test_a_slice_through_the_runner_with_spaces_and_accents_in_every_path(store, cube, tmp_path):
    """Orca's whole command line, built by the runner, is accepted by the real Orca on Windows. MUTATION: build the command as one
    string, or encode paths lossily: Orca then cannot open the model, the presets or the output folder."""
    machine = store.resolve("Snapmaker", "machine", U1_MACHINE)
    process = store.resolve("Snapmaker", "process", U1_PROCESS)
    filament = store.resolve("Snapmaker", "filament", U1_FILAMENT)
    work = tmp_path / "Zoë Smith" / "job 1"
    events = []
    r = await runner.slice(cube, machine, process, filament, {}, {}, store=store, workdir=work,
                           datadir=tmp_path / "Zoë Smith" / "orca data", timeout_s=300, on_progress=events.append)
    assert r.ok, (r.error.to_dict() if r.error else None)
    assert r.exit_code == 0 and Path(r.gcode_path).parent == work / "out" and Path(r.gcode_path).stat().st_size > 1000
    assert r.layer_count and r.predicted_time_s
    assert not any("--pipe" in a for a in r.command)               # Windows has no named pipe to give it
    pct = sorted({e.percent for e in events if e.source == "stdout" and e.percent is not None})
    print("percentages Orca printed on stdout:", pct)               # a measurement for the CI log, not an assertion
    assert events and events[-1].stage == "done"


async def test_a_real_crash_is_reported_with_its_windows_error_never_as_a_raw_unsigned_number(store, tmp_path):
    """The recipe that kills the Mac's 2.4.2 with a segmentation fault (a per-slot ``filament_id`` in a project), run for real.
    Whatever Orca does with it on Windows, the result must read right: a crash is an access violation in words; a refusal keeps
    its small Mac number. MUTATION: drop ``_exit_code`` / ``crash_sentence``: the exit code is then 4294967xxx or 3221225477 with
    'printed no explanation'."""
    from adapt_helpers import a1_settings, make_3mf
    (tmp_path / "Zoë Smith").mkdir(exist_ok=True)
    src = make_3mf(tmp_path / "Zoë Smith" / "crash.3mf", a1_settings(filament_id=["GFA00"]))
    machine = store.resolve("Snapmaker", "machine", U1_MACHINE)
    process = store.resolve("Snapmaker", "process", U1_PROCESS)
    filament = store.resolve("Snapmaker", "filament", U1_FILAMENT)
    r = await runner.slice(src, machine, process, filament, {}, {}, store=store, timeout_s=300)
    print("exit code seen for the crash recipe:", r.exit_code, "| kind:", r.error.kind if r.error else None)
    if r.ok:
        pytest.fail("Orca sliced the project that crashes the Mac's 2.4.2; the recipe no longer crashes it. Re-measure.")
    assert r.exit_code is not None and not (0xFFFFFF00 <= r.exit_code <= 0xFFFFFFFF)
    if r.exit_code in orca_install.CRASH_CODES:
        assert "crashed" in r.error.message and f"0x{r.exit_code:08X}" in r.error.message
    else:
        assert r.exit_code < 256 or r.exit_code >= 0xC0000000, r.exit_code


def test_starting_orca_with_a_path_it_cannot_open_is_a_plain_failure_not_a_hang():
    """--info on a file that is not there: Orca answers and exits, with the number the Mac shows for it, inside the timeout."""
    done = hostos.run([EXE, "--info", r"C:\no such folder\Zoë.stl"], capture_output=True, timeout=120, stdin=subprocess.DEVNULL)
    code = orca_install.normalise_exit(done.returncode)
    assert code != 0 and (code < 256 or code >= 0xC0000000), done.returncode
