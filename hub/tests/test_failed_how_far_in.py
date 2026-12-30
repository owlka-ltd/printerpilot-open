"""A print the printer reports as failed records how far in it got -- only what the printer itself said.

The hub used to throw both values away at the one place a failure is recorded (`Recorder._ledger_step` ->
`finish_attempt`), so `failed_at_layer` and `failed_at_elapsed_s` held 0 rows in 224 attempts.
"""
from __future__ import annotations

import pytest

from printerpilot_hub.recorder import Recorder, _failed_at

from test_ledger import Sim, lg, T0  # noqa: F401  (fixtures)


@pytest.fixture
def sim_rec(isolated_dirs, lg):
    from test_recorder import make_store
    store, _ = make_store(isolated_dirs, 1, 10 ** 12)
    sim = Sim()

    async def snap(cid):
        return b""
    rec = Recorder(store, sim.sources, snap, clock=lambda: sim.t, ledger=lg)
    yield sim, rec
    store.close()


async def _fail(sim, rec, lg, job_extra, *, end="error"):
    sim.p.update(state="printing", job={"file": "a.gcode", "layer": 40, **job_extra})
    await rec.tick()
    sim.t += 60
    sim.p.update(state=end)
    await rec.tick()
    [a] = lg.attempts(include_superseded=True)
    return a


async def test_a_failed_print_keeps_the_layer_and_the_printers_own_clock(sim_rec, lg):
    """MUTATION: drop `**_failed_at(...)` from the `finish_attempt` call and both are None again."""
    sim, rec = sim_rec
    a = await _fail(sim, rec, lg, {"print_duration_s": 7312.4})
    assert a["outcome"] == "failed"
    assert a["failed_at_layer"] == 40 and a["failed_at_elapsed_s"] == 7312


async def test_a_printer_with_no_print_clock_records_the_layer_and_NO_elapsed(sim_rec, lg):
    """The Bambu A1 case: nothing is derived to fill the gap. MUTATION: fall back to wall-clock time and this goes red."""
    sim, rec = sim_rec
    a = await _fail(sim, rec, lg, {})
    assert a["failed_at_layer"] == 40 and a["failed_at_elapsed_s"] is None


async def test_a_cancelled_print_records_no_failure_position(sim_rec, lg):
    """A stop is not a failure. MUTATION: drop the `outcome != "failed"` guard and this goes red."""
    sim, rec = sim_rec
    a = await _fail(sim, rec, lg, {"print_duration_s": 900.0}, end="cancelled")
    assert a["failed_at_layer"] is None and a["failed_at_elapsed_s"] is None


def test_zero_and_missing_values_are_left_out_not_written_as_zero():
    assert _failed_at("failed", {"layer": 0, "print_s": 0}, False) == {}
    assert _failed_at("failed", {"layer": None, "print_s": None}, False) == {}
    assert _failed_at("failed", {"layer": 3, "print_s": 5.6}, False) == {"failed_at_layer": 3, "failed_at_elapsed_s": 6}


def test_a_record_held_across_a_restart_records_nothing():
    """Its clocks are the previous run's. MUTATION: drop the `held` guard and this goes red."""
    assert _failed_at("failed", {"layer": 9, "print_s": 100}, True) == {}
