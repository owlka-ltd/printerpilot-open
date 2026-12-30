"""No hub test may write into the real PrinterPilot folder (a fake "3DBenchy.stl" appeared in it, saved by a test that had
called ``monkeypatch.undo()`` and so removed the redirect along with its own stub). Nothing here touches the disk: a
broken guard must not be able to write anywhere while being tested."""
import os
from pathlib import Path

import pytest

import live_data_guard
from printerpilot_hub import paths
from printerpilot_hub.library import LibraryStore

REAL = Path(live_data_guard._HOME) / "Documents" / "PrinterPilot"


def test_a_test_undoing_its_own_patches_keeps_the_redirect(monkeypatch, tmp_path):
    """MUTATION: give ``isolated_dirs`` the test's ``monkeypatch`` again -> red."""
    monkeypatch.setenv("SOMETHING_OF_THE_TESTS_OWN", "1")
    monkeypatch.undo()
    assert "SOMETHING_OF_THE_TESTS_OWN" not in os.environ
    for got in (paths.printerpilot_folder(), LibraryStore(tmp_path / "lib").folder, paths.data_dir()):
        assert tmp_path in Path(got).parents, got


@pytest.mark.parametrize("event, args", [
    ("open", (str(REAL / "3DBenchy.stl"), "wb", os.O_WRONLY | os.O_CREAT)),
    ("os.rename", ("/tmp/x.part", str(REAL / "3DBenchy.stl"))),
    ("os.remove", (str(REAL / "model.3mf"),)),
])
def test_a_write_into_the_real_folder_is_refused(event, args):
    """MUTATION: drop the folder from ``LIVE_DIRS`` -> red."""
    with pytest.raises(live_data_guard.LiveDataWriteError):
        live_data_guard._hook(event, args)
    assert live_data_guard.violations, "recorded, so code that swallows the refusal still fails its test"
    live_data_guard.violations.clear()


def test_reading_the_real_folder_is_still_allowed():
    live_data_guard._hook("open", (str(REAL / "model.3mf"), "rb", os.O_RDONLY))
    assert not live_data_guard.violations
