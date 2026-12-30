"""The guard that keeps tests off the user's live print data must actually stop a write.

Every path used here is inside the live directory but does not exist and never will, so if the guard ever fails, nothing of
the user's is touched (at worst a stray file with an obviously fake name appears, and the test asserts not).
"""
import os
import sqlite3

import pytest

import live_data_guard as g

LIVE = g.LIVE_DIRS[0]
GHOST = os.path.join(LIVE, "__guard_test_never_exists__")


@pytest.fixture
def expect_refusal():
    yield
    assert g.violations, "guard recorded nothing"
    g.violations.clear()  # we provoked it on purpose; do not let the autouse fixture fail this test
    assert not os.path.exists(GHOST)


def test_open_for_write_is_refused_with_one_line_message(expect_refusal):
    with pytest.raises(g.LiveDataWriteError) as e:
        open(os.path.join(GHOST, "bambu_hms_039.json"), "w")
    assert str(e.value).startswith("This test tried to write the user's live print data at ")
    assert "set PRINTERPILOT_DATA_DIR to a tmp_path" in str(e.value) and "\n" not in str(e.value)


def test_path_write_text_and_unset_env_are_refused(expect_refusal, monkeypatch):
    from pathlib import Path
    monkeypatch.delenv("PRINTERPILOT_DATA_DIR")  # the exact hazard: fallback resolves to the live dir
    with pytest.raises(g.LiveDataWriteError):
        Path(GHOST + ".json").write_text("{}")


def test_rename_mkdir_sqlite_are_refused(expect_refusal, tmp_path):
    src = tmp_path / "a"
    src.write_text("x")
    with pytest.raises(g.LiveDataWriteError):
        os.replace(src, GHOST + "_r")
    with pytest.raises(g.LiveDataWriteError):
        os.makedirs(GHOST + "_d")
    with pytest.raises(g.LiveDataWriteError):
        sqlite3.connect(GHOST + ".db")


def test_swallowed_refusal_still_fails_the_test():
    """Code under test that catches the exception must not turn it into a pass: the violation is recorded."""
    try:
        open(GHOST + "_s", "w")
    except Exception:
        pass
    assert g.violations
    g.violations.clear()


def test_reads_are_allowed():
    # reading a path inside the live dir is not refused (it does not exist; the error is FileNotFound, not ours)
    with pytest.raises(FileNotFoundError):
        open(GHOST + "_read")
    assert not g.violations


@pytest.mark.parametrize("name", ["ledger.sqlite", "recorder.sqlite", "ledger.sqlite-wal", "recorder.sqlite-journal",
                                  "bambu_hms_039.json"])
def test_the_real_files_that_matter_are_named_and_refused(name):
    """The print ledger and recorder are what would cost the user his history. Named, not left to the directory rule.

    Drives the hook with the REAL paths but performs no I/O (the hook decides before anything opens), so a failure
    here can never touch the real file the way an actual open() would.
    """
    real = os.path.join(LIVE, name)
    for event, args in (("sqlite3.connect", (real,)), ("open", (real, "w", 0)), ("open", (real, "r+b", 0)),
                        ("os.remove", (real,)), ("os.rename", (real + ".x", real))):
        with pytest.raises(g.LiveDataWriteError):
            g._hook(event, args)
    g.violations.clear()  # provoked on purpose
    g._hook("open", (real, "r", os.O_RDONLY))  # reading is still allowed
    assert not g.violations


def test_hub_path_helpers_resolve_into_the_guarded_dir_when_env_unset(monkeypatch):
    monkeypatch.delenv("PRINTERPILOT_DATA_DIR")
    from printerpilot_hub import paths
    for fn in (paths.ledger_db_path, paths.recorder_db_path):
        assert g._inside_live(fn()), fn


_NESTED_TEST = """
import os, live_data_guard

def test_swallows_the_refusal():
    ghost = os.path.join(live_data_guard.LIVE_DIRS[0], "__guard_test_never_exists__", "x")
    try:
        live_data_guard._hook("open", (ghost, "w", 0))  # drives the hook directly: no filesystem I/O at all
    except Exception:
        pass  # code under test that swallows the refusal
"""


def _run_nested(tmp_path, conftest_text):
    import pathlib
    import subprocess
    import sys
    here = pathlib.Path(__file__).parent
    (tmp_path / "conftest.py").write_text(conftest_text)
    (tmp_path / "test_nested.py").write_text(_NESTED_TEST)
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(here.parent), str(here)]))
    return subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--rootdir", str(tmp_path),
                           "-c", "/dev/null", str(tmp_path / "test_nested.py")],
                          cwd=tmp_path, env=env, capture_output=True, text=True, timeout=600)


def test_a_swallowed_refusal_FAILS_the_test_through_the_real_fixture(tmp_path):
    """Pins the autouse fixture itself, not just the bookkeeping: delete it from conftest and this goes red."""
    import pathlib
    real = (pathlib.Path(__file__).parent / "conftest.py").read_text()
    (tmp_path / "real").mkdir()
    r = _run_nested(tmp_path / "real", real)
    # a failure in fixture teardown is reported by pytest as an ERROR on the test, and the run exits non-zero
    assert r.returncode != 0 and "1 error" in r.stdout and "1 passed" in r.stdout, r.stdout + r.stderr
    assert "This test tried to write the user's live print data" in r.stdout


def test_the_nested_check_can_tell_the_difference(tmp_path):
    """Negative control: with the fixture made opt-in (the mutation) the same nested test PASSES, so the test above
    discriminates rather than failing for some unrelated reason."""
    import pathlib
    real = (pathlib.Path(__file__).parent / "conftest.py").read_text()
    needle = "@pytest.fixture(autouse=True)\ndef no_live_data_writes"
    assert needle in real
    (tmp_path / "mut").mkdir()
    r = _run_nested(tmp_path / "mut", real.replace(needle, "@pytest.fixture\ndef no_live_data_writes"))
    assert r.returncode == 0 and "1 passed" in r.stdout, r.stdout + r.stderr
