"""A Bambu print keeps its start time across a hub restart.

The A1 reports no start time and no job id, so the driver's `started_at` is "when THIS run of the hub first saw
the job" and every restart reset it (a 15 h print read as 1 h old). The ledger outlives the restart;
`Recorder.job_origin` reads the true start back from it, under the ledger's own continuity rule (same file, not
ended, seen within the gap, layer not gone backwards). Fakes only: no printer is touched."""
from datetime import datetime, timedelta, timezone

import pytest

from printerpilot_hub.ledger import Ledger
from printerpilot_hub.manager import Manager
from printerpilot_hub.models import iso
from printerpilot_hub.recorder import Recorder

from test_ledger import T0
from test_recorder import make_store

FILE = "0.15mm layer, 1 walls, 19% infill.3mf"


class Sim:
    def __init__(self):
        self.t = T0.timestamp()
        self.p = {"id": "bambu-a1", "state": "idle", "online": True, "alerts": [], "cameras": [],
                  "family": "bambu", "brand": "Bambu Lab", "model": "A1", "job": None, "materials": [],
                  "temps": {"nozzles": [], "bed": {"current": 0, "target": 0}, "chamber": None}}

    async def sources(self):
        return [self.p]

    def show(self, file=FILE, layer=1, state="printing"):
        """What the driver reports: `started_at` is the hub's own first sight, i.e. NOW on this run."""
        self.p.update(state=state, job={"file": file, "layer": layer, "started_at": iso(self._seen)})

    def first_seen_now(self):
        self._seen = datetime.fromtimestamp(self.t, timezone.utc)


def build(isolated_dirs, sim):
    store, _ = make_store(isolated_dirs, 1, 10 ** 12)

    async def snap(cid):
        return b""
    lg = Ledger()
    return store, lg, Recorder(store, sim.sources, snap, clock=lambda: sim.t, ledger=lg)


async def first_run(isolated_dirs, sim, layer=40):
    store, lg, rec = build(isolated_dirs, sim)
    sim.first_seen_now()
    sim.show(layer=1)
    await rec.tick()
    for step in range(1, 4):                      # a print that has been going a while, seen alive throughout
        sim.t += 40
        sim.show(layer=layer * step // 3)
        await rec.tick()
    began = T0.timestamp()
    store.close()
    lg.close()
    return began


async def restart(isolated_dirs, sim, gap=20):
    sim.t += gap
    store, lg, rec = build(isolated_dirs, sim)
    sim.first_seen_now()
    return store, lg, rec


async def test_a_restart_mid_print_keeps_the_original_start(isolated_dirs):
    sim = Sim()
    began = await first_run(isolated_dirs, sim)
    store, lg, rec = await restart(isolated_dirs, sim)
    sim.show(layer=41)                                          # same file, layer beyond the last one seen
    want = iso(datetime.fromtimestamp(began, timezone.utc))
    assert sim.p["job"]["started_at"] != want
    # BEFORE the recorder's first tick of this run: the held record answers.
    assert rec.job_origin(sim.p) == want
    await rec.tick()
    # AFTER it: the attempt this run opened folded the old piece, and the answer does not move.
    assert lg.live_attempt("bambu-a1")
    assert rec.job_origin(sim.p) == want
    store.close()
    lg.close()


async def test_the_manager_shows_the_original_start(isolated_dirs):
    """Through `Manager.printer()`, the call every reader (the app, the ETA history, the alert key) goes through."""
    from printerpilot_hub.credentials import MemoryStore
    sim = Sim()
    began = await first_run(isolated_dirs, sim)
    store, lg, rec = await restart(isolated_dirs, sim)
    sim.show(layer=41)

    class Stub:
        async def status(self):
            return {**sim.p, "job": dict(sim.p["job"]), "host": "x"}

    m = Manager(MemoryStore(), store=store)
    m.entries = {"bambu-a1": {"id": "bambu-a1", "host": "10.0.0.1", "family": "bambu", "name": "A1"}}
    m.drivers = {"bambu-a1": Stub()}
    m.connected = {"bambu-a1"}
    assert (await m.printer("bambu-a1"))["job"]["started_at"] == iso(datetime.fromtimestamp(sim._seen.timestamp(), timezone.utc))
    m.job_origin = rec.job_origin
    got = (await m.printer("bambu-a1"))["job"]
    assert got["started_at"] == iso(datetime.fromtimestamp(began, timezone.utc))
    assert got["file"] == FILE and got["layer"] == 41
    import time      # elapsed follows the start the ledger settled on, not the driver's "first seen by this run"
    assert abs(got["elapsed_s"] - (time.time() - began)) < 5
    store.close()
    lg.close()


@pytest.mark.parametrize("what", ["layer went backwards", "a different file"])
async def test_a_different_print_is_a_new_start(isolated_dirs, what):
    sim = Sim()
    await first_run(isolated_dirs, sim)
    store, lg, rec = await restart(isolated_dirs, sim)
    if what == "layer went backwards":
        sim.show(layer=2)
    else:
        sim.show(file="another.3mf", layer=41)
    assert rec.job_origin(sim.p) is None
    await rec.tick()
    assert rec.job_origin(sim.p) is None
    store.close()
    lg.close()


async def test_a_print_that_already_ended_is_not_rebound(isolated_dirs):
    sim = Sim()
    store, lg, rec = build(isolated_dirs, sim)
    sim.first_seen_now()
    sim.show(layer=1)
    await rec.tick()
    sim.t += 40
    sim.show(layer=40)
    await rec.tick()
    sim.t += 40
    sim.p.update(state="complete")                              # the printer reported an end: a real one
    await rec.tick()
    store.close()
    lg.close()
    store, lg, rec = await restart(isolated_dirs, sim)
    sim.show(layer=41)
    assert rec.job_origin(sim.p) is None
    await rec.tick()
    assert rec.job_origin(sim.p) is None
    store.close()
    lg.close()


async def test_a_long_absence_is_not_rebound(isolated_dirs):
    sim = Sim()
    await first_run(isolated_dirs, sim)
    store, lg, rec = await restart(isolated_dirs, sim, gap=3 * 3600)
    sim.show(layer=41)
    assert rec.job_origin(sim.p) is None
    store.close()
    lg.close()


async def test_only_a_printer_without_its_own_start_is_asked(isolated_dirs):
    sim = Sim()
    await first_run(isolated_dirs, sim)
    store, lg, rec = await restart(isolated_dirs, sim)
    sim.show(layer=41)
    sim.p["family"] = "moonraker"
    assert rec.job_origin(sim.p) is None
    store.close()
    lg.close()
