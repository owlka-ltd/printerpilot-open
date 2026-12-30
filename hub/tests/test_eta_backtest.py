"""The estimate, scored against a whole print history (made up: tests/fixtures/eta_backtest/README.md).

Each completed run is predicted only from what finished before it. The thresholds are loose enough for the noise in
the history and tight enough to fail if the history stops being used, the slicer correction stops being applied, or a
run that did not really print the file is believed.
"""
from __future__ import annotations

import statistics
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import eta_backtest as B  # noqa: E402

HISTORY = B.load_history(B.FIXTURES)
PRINTERS = ("snapmaker-u1", "sv08-max")


def p90(v: list[float]) -> float:
    v = sorted(v)
    return v[int(0.9 * (len(v) - 1))]


@pytest.mark.parametrize("printer", PRINTERS)
def test_the_history_is_big_and_varied_enough_to_mean_something(printer):
    done = B.baseline_runs(HISTORY[printer])
    assert len(done) >= 60
    assert min(d["truth"] for d in done) < 1800 and max(d["truth"] for d in done) > 24 * 3600
    for kind, at_least in (("slicer", 30), ("prior+slicer [agreeing prior]", 15)):
        assert sum(d["tag"] == kind for d in done) >= at_least, kind


@pytest.mark.parametrize("printer", PRINTERS)
def test_a_file_printed_before_is_predicted_from_its_own_runs(printer):
    done = B.baseline_runs(HISTORY[printer])
    agreeing = [d["error"] for d in done if d["tag"] == "prior+slicer [agreeing prior]"]
    first_time = [d["error"] for d in done if d["tag"] == "slicer"]
    assert statistics.median(agreeing) < 0.005
    assert p90(agreeing) < 0.02
    assert statistics.median(agreeing) * 5 < statistics.median(first_time)


@pytest.mark.parametrize("printer", PRINTERS)
def test_a_new_file_is_corrected_by_what_this_printer_really_takes(printer):
    new = [d for d in B.baseline_runs(HISTORY[printer]) if d["tag"] == "slicer"]
    raw = statistics.median(abs(d["slicer"] - d["truth"]) / d["truth"] for d in new)
    assert statistics.median(d["error"] for d in new) < 0.7 * raw


@pytest.mark.parametrize("printer", PRINTERS)
def test_no_real_print_is_badly_wrong(printer):
    """`truth > half the estimate` leaves out the runs that called themselves completed after two minutes."""
    real = [d for d in B.baseline_runs(HISTORY[printer]) if d["truth"] > 0.5 * d["slicer"]]
    worst = max(real, key=lambda d: d["error"])
    assert worst["error"] < 0.25, (worst["run"]["filename"], worst["tag"], worst["error"])
