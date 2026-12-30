"""Every idle printer reads "Ready", and `last_print` says how the newest print ended (the A1 said "Done" while the SV08 and U1 said
"Ready" -- Bambu reports FINISH until the next print, Klipper says standby after a restart).

Each docstring names the MUTATION that must turn it red.
"""
from datetime import datetime, timedelta, timezone

from printerpilot_hub.recorder import Recorder

from test_ledger import Sim, lg, T0  # noqa: F401  (fixtures)

T = datetime(2026, 10, 30, 9, 0, tzinfo=timezone.utc)


def store_for(isolated_dirs):
    from test_recorder import make_store
    store, _ = make_store(isolated_dirs, 1, 10 ** 12)
    return store


def test_last_end_is_the_newest_recording_and_its_own_word(isolated_dirs):
    """MUTANT: ORDER BY started_at ASC in `RecordingStore.last_end` (the OLDEST print would be reported)."""
    store = store_for(isolated_dirs)
    try:
        assert store.last_end("a1") is None                                  # never printed
        old = store.start_job("a1", None, "old.3mf", T - timedelta(days=2))
        store.end_job(old, "cancelled", T - timedelta(days=2, hours=-1))
        new = store.start_job("a1", None, "new.3mf", T)
        assert store.last_end("a1") is None                                  # the newest is still printing
        store.end_job(new, "complete", T + timedelta(hours=2))
        got = store.last_end("a1")
        assert got["outcome"] == "complete" and got["file"] == "new.3mf"
        assert got["ended_at"].startswith("2026-10-30T11:00")
        assert store.last_end("sv08-max") is None                            # another printer's prints are not this one's
    finally:
        store.close()


def test_an_end_the_printer_did_not_report_is_unknown(isolated_dirs):
    """MUTANT: pass the stored outcome through without checking it against REPORTED_ENDS."""
    store = store_for(isolated_dirs)
    try:
        j = store.start_job("sv08-max", None, "x.gcode", T)
        store.end_job(j, "hub-restart-orphan", T + timedelta(minutes=5))
        assert store.last_end("sv08-max")["outcome"] == "unknown"
    finally:
        store.close()


async def test_manager_adds_last_print_only_to_an_idle_printer(isolated_dirs):
    """MUTANT: delete the `last_print` block in `Manager.printer`, or drop its state check."""
    from printerpilot_hub.manager import Manager
    from printerpilot_hub.credentials import MemoryStore
    from fakes import FakeDriver, ManagedFake
    mgr = Manager(MemoryStore(), driver_factory=lambda fam: ManagedFake)
    mgr.entries["a1"] = {"id": "a1", "name": "A1", "colour": "#fff", "family": "bambu", "host": "x",
                         "brand": "Bambu Lab", "model": "A1", "shape": "bedslinger"}
    lp = {"outcome": "complete", "ended_at": "2026-10-30T11:00:00Z", "file": "x.3mf", "display_name": "x"}
    mgr.last_print = lambda pid: lp
    for state, shown in (("complete", True), ("idle", True), ("cancelled", True), ("printing", False),
                         ("paused", False), ("error", False)):
        mgr.drivers["a1"] = FakeDriver("a1", state)
        mgr.connected.add("a1")
        p = await mgr.printer("a1")
        assert ("last_print" in p) is shown, state
        if shown:
            assert p["last_print"] == lp


async def test_the_recorder_reads_it_with_the_model_title_and_caches_it(isolated_dirs, lg):  # noqa: F811
    """MUTANT: drop the 10 s cache in `Recorder.last_print` (it would query on every one of the recorder's reads)."""
    store = store_for(isolated_dirs)
    sim = Sim()

    async def snap(cid):
        return b""
    rec = Recorder(store, sim.sources, snap, clock=lambda: sim.t, ledger=lg)
    try:
        j = store.start_job("sv08-max", None, "Macaroon_fidget.gcode", T)
        store.end_job(j, "complete", T + timedelta(hours=1))
        got = rec.last_print("sv08-max")
        assert got == {"outcome": "complete", "started_at": "2026-10-30T09:00:00Z", "ended_at": got["ended_at"],
                       "file": "Macaroon_fidget.gcode", "display_name": "Macaroon fidget"}
        j2 = store.start_job("sv08-max", None, "next.gcode", T + timedelta(hours=2))
        store.end_job(j2, "cancelled", T + timedelta(hours=3))
        assert rec.last_print("sv08-max")["file"] == "Macaroon_fidget.gcode"     # cached
        sim.t += 11
        assert rec.last_print("sv08-max")["outcome"] == "cancelled"
    finally:
        store.close()
