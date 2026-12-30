"""The batched full-suite runner (scripts/run_full_tests.py): it must cover every test file exactly once, and must never
call a run good when a batch failed or was killed."""
import importlib.util
import sys
from pathlib import Path

HUB = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("run_full_tests", HUB / "scripts" / "run_full_tests.py")
rft = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rft)


def test_every_test_file_is_in_exactly_one_batch():
    groups = rft.batches(HUB, 45)
    flat = [f for g in groups for f in g]
    assert len(flat) == len(set(flat))
    expected = {str(p.relative_to(HUB)) for p in (HUB / "tests").glob("test_*.py")}
    top = {f for f in flat if f.endswith(".py")}
    assert top == expected
    assert "tests/e2e" in flat                     # a sub-folder of tests is run, as a unit
    assert all(len(g) <= 45 for g in groups)


def test_the_tally_reads_pytests_summary_line():
    out = "....F\nFAILED tests/x.py::y\n2 failed, 120 passed, 3 skipped, 1 xfailed, 1 error in 9.10s\n"
    assert rft.tally(out) == {"failed": 2, "passed": 120, "skipped": 3, "xfailed": 1, "errors": 1}
    assert rft.tally("no summary at all") == {}


def _fake_batches(tmp_path, monkeypatch, bodies):
    """A hub folder whose tests are ``bodies``, one file each, one file per batch."""
    t = tmp_path / "tests"
    t.mkdir()
    for i, body in enumerate(bodies):
        (t / f"test_f{i}.py").write_text(body)
    monkeypatch.setattr(rft, "HUB", tmp_path)


def test_a_failing_batch_fails_the_run(tmp_path, monkeypatch, capsys):
    _fake_batches(tmp_path, monkeypatch, ["def test_ok():\n    pass\n", "def test_bad():\n    assert False\n"])
    assert rft.main(["--batch", "1"]) == 1
    out = capsys.readouterr().out
    assert "batch 2 FAILED" in out and "1 failed" in out and "1 passed" in out


def test_a_killed_batch_is_called_killed_not_passed(tmp_path, monkeypatch, capsys):
    _fake_batches(tmp_path, monkeypatch, ["import os, signal\ndef test_dies():\n    os.kill(os.getpid(), signal.SIGTERM)\n"])
    assert rft.main(["--batch", "1"]) == 1
    assert "killed from outside" in capsys.readouterr().out


def test_all_green_is_zero(tmp_path, monkeypatch, capsys):
    _fake_batches(tmp_path, monkeypatch, ["def test_a():\n    pass\n", "def test_b():\n    pass\n"])
    assert rft.main(["--batch", "1"]) == 0
    assert "2 passed" in capsys.readouterr().out


def test_a_batch_that_collects_nothing_fails_the_run(tmp_path, monkeypatch, capsys):
    """A file with no tests in it (or files that stopped being collected) must never read as green."""
    _fake_batches(tmp_path, monkeypatch, ["def test_ok():\n    pass\n", "x = 1\n"])
    assert rft.main(["--batch", "1"]) == 1
    assert "no tests were collected" in capsys.readouterr().out


def test_a_run_where_nothing_ran_fails_even_when_filtered(tmp_path, monkeypatch, capsys):
    _fake_batches(tmp_path, monkeypatch, ["def test_ok():\n    pass\n"])
    assert rft.main(["--batch", "1", "-k", "no_such_test"]) == 1
    assert "no test ran at all" in capsys.readouterr().out


def test_a_deliberate_filter_may_leave_some_batches_empty(tmp_path, monkeypatch, capsys):
    _fake_batches(tmp_path, monkeypatch, ["def test_keep():\n    pass\n", "def test_other():\n    pass\n"])
    assert rft.main(["--batch", "1", "-k", "keep"]) == 0
    assert "1 passed" in capsys.readouterr().out
