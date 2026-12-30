"""The hub finds its CAD kernel's interpreter without an environment variable. Nothing here touches the real cad-venv:
PRINTERPILOT_DATA_DIR points at a tmp_path holding a fake interpreter."""
import logging
import os
import sys

import pytest

from printerpilot_hub.cad import interpreter as I
from printerpilot_hub.cad import sandbox as sb
from printerpilot_hub.cad.worker import ProcessKernel
from printerpilot_hub.fuse import apply as fuse_apply
from platform_marks import WINDOWS, mac_only


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.delenv("PRINTERPILOT_CAD_PYTHON", raising=False)
    monkeypatch.setenv("PRINTERPILOT_DATA_DIR", str(tmp_path / "data"))
    I._logged.clear()
    yield
    I._logged.clear()


def fake_venv(tmp_path, rel=("python.exe",) if WINDOWS else ("bin", "python"), executable=True):
    """A stand-in kernel laid out the way this platform's real one is (the Windows pack keeps python.exe at its top). Never run."""
    p = tmp_path / "data" / "cad-venv"
    for part in rel[:-1]:
        p = p / part
    p.mkdir(parents=True)
    exe = p / rel[-1]
    exe.write_text("#!/bin/sh\nexit 0\n")
    exe.chmod(0o755 if executable else 0o644)
    return str(exe)


def test_conventional_path_is_used_when_no_override(tmp_path):
    exe = fake_venv(tmp_path)
    assert I.resolve() == (exe, "conventional path")
    assert sb._interpreter() == exe and ProcessKernel().python == exe and fuse_apply.kernel_python() == exe


def test_override_wins_over_conventional(tmp_path, monkeypatch):
    fake_venv(tmp_path)
    monkeypatch.setenv("PRINTERPILOT_CAD_PYTHON", "/somewhere/else/python")
    assert I.resolve() == ("/somewhere/else/python", "override")


def test_falls_back_to_sys_executable_when_nothing_is_there():
    assert I.resolve() == (sys.executable, "fallback")


@pytest.mark.skipif(WINDOWS, reason="'present but not runnable' is a missing execute bit, which Windows files do not have (any existing file counts "
                                    "as runnable there). Windows' form of 'nothing usable' is held by test_falls_back_to_sys_executable_when_nothing_is_"
                                    "there, and a pack python that is missing by test_cad_kernel_pack_windows.py (state damaged)")
def test_a_present_but_unrunnable_interpreter_is_not_chosen(tmp_path):
    fake_venv(tmp_path, executable=False)
    assert I.resolve() == (sys.executable, "fallback")


def test_windows_layout(tmp_path, monkeypatch):
    """The kernel pack (python-build-standalone) keeps python.exe at the top of its folder, so that is the answer when nothing is
    there yet. MUTATION: return Scripts\\python.exe for an empty folder again, and a Windows pack is never looked for."""
    monkeypatch.setattr(I.sys, "platform", "win32")
    assert I.conventional_python() == tmp_path / "data" / "cad-venv" / "python.exe"
    monkeypatch.setattr(I.sys, "platform", "darwin")
    assert I.conventional_python() == tmp_path / "data" / "cad-venv" / "bin" / "python"


def test_windows_pack_layout_is_what_gets_found(tmp_path, monkeypatch):
    exe = fake_venv(tmp_path, rel=("python.exe",))
    monkeypatch.setattr(I.sys, "platform", "win32")
    assert I.conventional_python() == tmp_path / "data" / "cad-venv" / "python.exe"
    assert I.resolve() == (exe, "conventional path")


def test_a_pack_python_wins_over_a_scripts_python_when_both_exist(tmp_path, monkeypatch):
    fake_venv(tmp_path, rel=("Scripts", "python.exe"))
    venv = tmp_path / "data" / "cad-venv"
    (venv / "python.exe").write_text("stand-in")
    monkeypatch.setattr(I.sys, "platform", "win32")
    assert I.conventional_python() == venv / "python.exe"
    (venv / "python.exe").unlink()
    assert I.conventional_python() == venv / "Scripts" / "python.exe"


def test_windows_scripts_dir_is_what_gets_found(tmp_path, monkeypatch):
    exe = fake_venv(tmp_path, rel=("Scripts", "python.exe"))
    monkeypatch.setattr(I.sys, "platform", "win32")
    assert I.resolve() == (exe, "conventional path")


def test_choice_is_logged_once_with_how(tmp_path, caplog):
    exe = fake_venv(tmp_path)
    with caplog.at_level(logging.INFO, logger=I.__name__):
        for _ in range(3):
            I.resolve()
    lines = [r.getMessage() for r in caplog.records]
    assert lines == [f"CAD interpreter: {exe} (chosen by conventional path)"]


@mac_only
def test_a_venv_that_cannot_import_the_kernel_is_plainly_unavailable(tmp_path):
    """The conventional path holds a real, runnable interpreter that lacks the tools (a symlink to the test interpreter).
    The real child in the real sandbox must say 'unavailable' in plain words, with no traceback."""
    from printerpilot_hub.cad import mesh_sandbox as MS
    if MS.sb.available()[0] is False:
        pytest.skip("no macOS sandbox here")
    probe = os.popen(f"{sys.executable} -c 'import trimesh, manifold3d' 2>&1 >/dev/null").read()
    if not probe:
        pytest.skip("the test interpreter has the mesh tools, so it cannot stand in for one that lacks them")
    bindir = tmp_path / "data" / "cad-venv" / "bin"
    bindir.mkdir(parents=True)
    (bindir / "python").symlink_to(sys.executable)
    model = tmp_path / "m.stl"
    model.write_text("solid x\nendsolid x\n")
    r = MS.run_mesh_job({"op": "cut", "tool": {"shape": "sphere", "diameter_mm": 3}}, {"base": str(model)},
                        work_root=tmp_path / "w")
    assert not r.ok and r.kind == "unavailable", (r.kind, r.reason)
    assert "Traceback" not in r.reason + r.fix and "on this Mac" in r.reason
