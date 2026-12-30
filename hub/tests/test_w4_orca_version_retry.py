"""Slice W4, the W3 nit: a TRANSIENT failure to read Orca's version is not remembered, so the next ask tries again.

Before: ``_ask_orca`` wrote ``_version_cache[key] = None`` for every outcome, so one timeout on a busy PC, or one virus-scanner lock on
the exe as it started, made the version "unknown" until the hub restarted. Now only a version that was READ, or "Orca ran and its log
names none", is remembered.

MUTATION: put ``_version_cache[key] = ver`` back unconditionally: the transient tests go red (the second ask never reaches Orca).
"""
import subprocess

from printerpilot_hub.slicer import orca_install

from orca_slow_help import fake_run
from test_orca_on_windows import make_install


def failing_then(good_version, failure, calls):
    """Fails with ``failure`` the first time it is run, then behaves like Orca 2.4.2."""
    inner = fake_run(good_version)

    def run(argv, **kw):
        calls.append(argv)
        if len(calls) == 1:
            raise failure
        return inner(argv, **kw)
    return run


def test_a_timeout_is_retried_on_the_next_ask(tmp_path):
    exe = make_install(tmp_path / "O")
    calls = []
    run = failing_then("2.4.2", subprocess.TimeoutExpired(["orca"], 30), calls)
    assert orca_install.read_version(exe, run=run) is None
    assert orca_install.read_version(exe, run=run) == "2.4.2" and len(calls) == 2
    assert orca_install.read_version(exe, run=run) == "2.4.2" and len(calls) == 2, "and once it is read it is remembered"


def test_a_failure_to_start_is_retried(tmp_path):
    exe = make_install(tmp_path / "O")
    calls = []
    run = failing_then("2.4.2", PermissionError(13, "the file is in use by another process"), calls)
    assert orca_install.read_version(exe, run=run) is None
    assert orca_install.read_version(exe, run=run) == "2.4.2"


def test_orca_that_ran_but_left_no_log_is_retried(tmp_path):
    """No log file: Orca died before writing it, which is the same kind of "could not tell" as a timeout."""
    exe = make_install(tmp_path / "O")
    calls = []
    silent, good = fake_run("2.4.2", write_log=False), fake_run("2.4.2")

    def run(argv, **kw):
        calls.append(argv)
        return (silent if len(calls) == 1 else good)(argv, **kw)
    assert orca_install.read_version(exe, run=run) is None
    assert orca_install.read_version(exe, run=run) == "2.4.2"


def test_a_log_that_names_no_version_is_remembered_so_orca_is_not_started_for_every_ask(tmp_path):
    """Orca ran and wrote a readable log without the version line: asking again will not change the file, so do not start it again."""
    exe = make_install(tmp_path / "O")
    calls = []
    from pathlib import Path
    from orca_slow_help import Done

    def run(argv, **kw):
        calls.append(argv)
        Path(argv[argv.index("--logfile") + 1]).write_text("System OpenGL library released\n", encoding="utf-8")
        return Done()
    assert orca_install.read_version(exe, run=run) is None
    assert orca_install.read_version(exe, run=run) is None
    assert len(calls) == 1
