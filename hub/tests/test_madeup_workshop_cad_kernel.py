"""THE WORKSHOP HUB GETS THE DESIGN AND MESH KERNEL (tools/madeup_workshop.py `hub_env`).

The kernel (build123d, manifold3d, trimesh) lives in its own environment, never the hub's (hub/requirements-cad.txt); the live
hub reaches it through PRINTERPILOT_CAD_PYTHON. The workshop strips every PRINTERPILOT_ variable and gives the hub a throwaway
HOME, so before this the workshop hub fell back to its own interpreter and refused every mesh "Make it" (mac.models.edit).

MUTATION: drop the PRINTERPILOT_CAD_PYTHON line from `hub_env` -> the first two tests fail.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import madeup_workshop as mw  # noqa: E402


def _env(tmp_path: Path) -> dict[str, str]:
    return mw.Workshop(tmp_path / "ws").hub_env()


def test_the_named_kernel_reaches_the_workshop_hub(tmp_path, monkeypatch):
    monkeypatch.setenv("PP_WORKSHOP_CAD_PYTHON", "/opt/kernel/bin/python")
    assert _env(tmp_path)["PRINTERPILOT_CAD_PYTHON"] == "/opt/kernel/bin/python"


def test_the_developer_kernel_is_used_when_this_mac_has_one(tmp_path, monkeypatch):
    monkeypatch.delenv("PP_WORKSHOP_CAD_PYTHON", raising=False)
    fake = tmp_path / "cad-venv" / "bin" / "python"
    fake.parent.mkdir(parents=True)
    fake.write_text("#!/bin/sh\n")
    fake.chmod(0o755)
    monkeypatch.setattr(mw, "DEV_CAD_PYTHON", fake)
    assert _env(tmp_path)["PRINTERPILOT_CAD_PYTHON"] == str(fake)


@pytest.mark.parametrize("named", ["", None])
def test_no_kernel_means_none_is_passed(tmp_path, monkeypatch, named):
    """An empty PP_WORKSHOP_CAD_PYTHON, or no kernel on this Mac: nothing is passed, and nothing leaks in from the caller."""
    monkeypatch.setenv("PRINTERPILOT_CAD_PYTHON", "/leaked/from/the/caller")
    if named is None:
        monkeypatch.delenv("PP_WORKSHOP_CAD_PYTHON", raising=False)
        monkeypatch.setattr(mw, "DEV_CAD_PYTHON", tmp_path / "absent" / "python")
    else:
        monkeypatch.setenv("PP_WORKSHOP_CAD_PYTHON", named)
    assert "PRINTERPILOT_CAD_PYTHON" not in _env(tmp_path)
