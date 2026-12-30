"""Slice W4 against the REAL Windows: the sleep request, the Recycle Bin and the file places. Skipped everywhere else.

These run the same checks as the CI steps ``w4_awake``, ``w4_recycle`` and ``w4_places`` (``scripts/windows_lan_smoke.py``), so a
developer on a Windows PC gets them from ``pytest`` and the runner gets each as a step with its own verdict file. The sections that
announce on and probe the real network (``lan``, ``hub``) and ask the firewall (``firewall``) are CI steps only: they depend on the
network the machine happens to be on.

Nothing here touches the customer's data: files are made under the temp folder, sent to the Recycle Bin and removed from it again, and
the one registry key written (an OneDrive account entry named PPW4Test, to prove the reader) is deleted.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from platform_marks import WINDOWS

pytestmark = pytest.mark.skipif(not WINDOWS, reason="the real Windows shell, registry and power API")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))


@pytest.fixture
def environment_restored():
    """The sections set environment variables for the hub's own folders; put them back."""
    before = dict(os.environ)
    yield
    os.environ.clear()
    os.environ.update(before)


def run_section(name: str, tmp_path: Path) -> list[str]:
    import windows_lan_smoke as smoke
    v = smoke.Verdict(tmp_path / f"verdict-{name}.txt")
    smoke.SECTIONS[name](v, tmp_path)
    lines = (tmp_path / f"verdict-{name}.txt").read_text(encoding="utf-8").splitlines()
    print("\n".join(lines))
    return lines


@pytest.mark.parametrize("name", ["awake", "recycle", "places"])
def test_the_real_windows_does_what_the_hub_asks(name, tmp_path, environment_restored):
    lines = run_section(name, tmp_path)
    failed = [l for l in lines if l.startswith("FAIL")]
    assert not failed, "\n".join(failed)
    assert any(l.startswith("PASS") for l in lines), "a section that proved nothing is not a pass"
