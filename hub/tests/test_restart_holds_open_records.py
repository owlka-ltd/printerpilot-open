"""A hub restart must not invent an outcome for a print it has not looked at yet.

`Recorder.startup` used to write outcome "unknown" onto every record the previous run left open, BEFORE the
first tick, so before the hub had seen a single printer. The tick path already forbids that ("a print is
finished only on EVIDENCE"). Startup now HOLDS those records and each printer's first sight decides them.

SHAPES ARE THE USER'S OWN, read from a copy of his ledger: the three printers (U1, SV08 Max, A1) all open a record at
once and all restart together; the restarts that really happened were 3.7 s, 29 s, 35 s, 93 s and 238 s apart; the A1's
id is `bambu:<a>:<a>` and the A1 keeps no job history (so its proof is its own state plus the file), the Moonraker
pair's is `moonraker:0000xx` and they do; file names carry spaces and commas.

These drive the real Recorder and Ledger through a restart (new objects, same files). Fakes only.
"""
import sqlite3
from datetime import datetime, timezone

from printerpilot_hub import paths
from printerpilot_hub.ledger import Ledger
from printerpilot_hub.recorder import ORPHAN_GRACE_S, Recorder, RecordingStore

START = datetime(2026, 10, 12, 7, 48, 7, tzinfo=timezone.utc)
SPECS = {   # id -> (file, printer's job key)
    "snapmaker-u1": ("Blocky_Diamond_Paddle_U1.gcode", "moonraker:00A10E"),
    "sv08-max": ("16x_Wyverns_60pct_SV08.gcode", "moonraker:00A083"),
    "bambu-a1": ("12x50mm 0.2mm layer, 3 walls.gcode", "bambu:1200000022:1200000022"),
}


class Farm:
    """All three printers as the hub sees them, each able to be offline, printing, ended, or idle."""

    def __init__(self):
        self.t = START.timestamp()
        self.p = {pid: {"id": pid, "state": "idle", "online": True, "alerts": [], "family": "x", "brand": "b",
                        "model": "m", "job": None, "materials": [], "cameras": [],
                        "temps": {"nozzles": [], "bed": {"current": 0, "target": 0}, "chamber": None}}
                  for pid in SPECS}
        self.history: dict[str, list[dict]] = {pid: [] for pid in SPECS}
        self.events: list[tuple[str, str]] = []

    def printing(self, pid, layer):
        f = SPECS[pid][0]
        self.p[pid].update(state="printing", online=True, job={"file": f, "layer": layer, "total_layers": 400,
                                                               "print_duration_s": layer * 60.0})

    def state(self, pid, state, *, keep_job=True):
        self.p[pid].update(state=state, online=True)
        if not keep_job:
            self.p[pid]["job"] = None

    def offline(self, pid):
        self.p[pid].update(state="offline", online=False, job=None)

    async def sources(self):
        return list(self.p.values())

    async def identity(self, pid):
        if self.p[pid]["state"] not in ("printing", "paused"):
            return None
        return {"key": SPECS[pid][1], "source": pid, "started_epoch": START.timestamp() - 3 * 3600,
                "prev_end_epoch": START.timestamp() - 4 * 3600}

    def history_fn(self, pid):
        async def h(_):
            return self.history[pid]
        return h


class Hub:
    def __init__(self, farm: Farm):
        self.farm = farm
        self.ledger = Ledger()
        self.store = RecordingStore(paths.recordings_dir(), paths.recorder_db_path(), min_free_bytes=1,
                                    free_fn=lambda: 10 ** 12)

        async def snap(cid):
            raise AssertionError("no camera here")

        async def hist(pid):    # the A1 keeps no history; the two Moonraker printers do
            if pid == "bambu-a1":
                raise RuntimeError("no job history on this printer")
            return farm.history[pid]

        self.rec = Recorder(self.store, farm.sources, snap, clock=lambda: farm.t, ledger=self.ledger,
                            identity=farm.identity, history=hist,
                            on_print_event=lambda p, ev: farm.events.append((p["id"], ev)))

    async def up(self):
        await self.rec.startup()
        return self

    async def tick(self, advance=0):
        self.farm.t += advance
        await self.rec.tick()

    def crash(self):
        self.ledger.close()
        self.store.close()


async def _running(farm, layer=50):
    """The previous run: all three printers are printing and each has an open record."""
    old = await Hub(farm).up()
    await old.tick()
    for pid in SPECS:
        farm.printing(pid, layer)
    await old.tick(advance=5)
    for pid in SPECS:
        assert old.ledger.live_attempt(pid)
    old.crash()


def _unknown_facts(farm_ledger_path=None):
    """How many `outcome: unknown` facts the ledger FILE holds, read straight off disk."""
    db = sqlite3.connect(str(paths.ledger_db_path()))
    try:
        return db.execute("SELECT COUNT(*) FROM attempt_facts WHERE field='outcome' AND value='\"unknown\"'").fetchone()[0]
    finally:
        db.close()


# ---------------------------------------------------------------------------------------------------------
async def test_startup_does_not_write_an_outcome_before_any_printer_has_been_looked_at(isolated_dirs):
    farm = Farm()
    await _running(farm)
    farm.t += 29                                       # the measured 29 s restart
    hub = await Hub(farm).up()                         # startup() has run; tick() has NOT
    for pid in SPECS:
        [a] = hub.ledger.attempts(pid)
        assert a["outcome"] is None, f"{pid}: an outcome was invented before the hub had looked: {a['outcome']!r}"
    assert _unknown_facts() == 0
    hub.crash()


async def test_a_restart_while_all_three_are_printing_leaves_three_records_and_no_unknown(isolated_dirs):
    farm = Farm()
    await _running(farm)
    farm.t += 35
    hub = await Hub(farm).up()
    for pid in SPECS:
        farm.printing(pid, 51)
    await hub.tick()
    for pid in SPECS:
        farm.state(pid, "complete")
    await hub.tick(advance=60)
    for pid in SPECS:
        [a] = hub.ledger.attempts(pid)                 # ONE record each, however the restart fell
        assert (a["outcome"], a["end_state"]) == ("success", "complete"), pid
        assert a["restarts"] == 1, pid
    assert _unknown_facts() == 0, "a record that was still printing was given an outcome of unknown"
    hub.crash()


async def test_a_print_that_ended_while_the_hub_was_down_is_finished_from_what_the_printer_says(isolated_dirs):
    """The case startup used to destroy: the printer still reports `complete` for the file, and the hub threw
    that away. Ended time is NOT stamped: the hub only knows when it looked."""
    farm = Farm()
    await _running(farm)
    farm.t += 238                                      # the longest measured gap
    farm.state("bambu-a1", "complete")                 # the A1 keeps no history: its own state is the proof
    farm.printing("snapmaker-u1", 90)
    farm.printing("sv08-max", 90)
    hub = await Hub(farm).up()
    await hub.tick()
    [a] = hub.ledger.attempts("bambu-a1")
    assert (a["outcome"], a["end_state"], a["outcome_source"]) == ("success", "complete", "printer")
    assert a["ended_at"] is None, "an end time was invented: the hub only knows when it looked"
    assert ("bambu-a1", "print_complete") in farm.events, "the customer was never told the print finished"
    for pid in ("snapmaker-u1", "sv08-max"):           # the two still printing were not touched
        [b] = hub.ledger.attempts(pid)
        assert b["outcome"] is None
    hub.crash()


async def test_the_printers_job_history_names_the_end_even_when_it_now_reads_idle(isolated_dirs):
    farm = Farm()
    await _running(farm)
    farm.t += 93
    farm.state("sv08-max", "standby", keep_job=False)
    farm.history["sv08-max"] = [{"job_id": "00A083", "status": "cancelled"}]
    hub = await Hub(farm).up()
    await hub.tick()
    [a] = hub.ledger.attempts("sv08-max")
    assert (a["end_state"], a["outcome_source"]) == ("cancelled", "reconciled")
    assert a["ended_at"] is None
    hub.crash()


async def test_a_state_that_belongs_to_another_file_is_not_this_records_end(isolated_dirs):
    """`complete` is the printer's CURRENT state. If its file is not the record's, it proves nothing about the
    record, and the record must not be given a success it was not shown."""
    farm = Farm()
    await _running(farm)
    farm.t += 93
    farm.state("bambu-a1", "complete")
    farm.p["bambu-a1"]["job"] = {"file": "something_else.gcode", "layer": 9, "total_layers": 9}
    hub = await Hub(farm).up()
    await hub.tick()
    [a] = hub.ledger.attempts("bambu-a1")
    assert a["outcome"] == "unknown" and a["end_state"] is None
    assert a["outcome_source"] == "not_observed"
    hub.crash()


async def test_a_printer_that_is_online_and_idle_with_no_proof_is_closed_not_observed(isolated_dirs):
    """The genuine-crash case: nothing is running it, nothing can say how it ended. It is closed, not left
    open forever, and the record says nobody saw the end."""
    farm = Farm()
    await _running(farm)
    farm.t += 600
    for pid in SPECS:
        farm.state(pid, "idle", keep_job=False)
    hub = await Hub(farm).up()
    await hub.tick()
    for pid in SPECS:
        [a] = hub.ledger.attempts(pid)
        assert (a["outcome"], a["outcome_source"]) == ("unknown", "not_observed"), pid
    hub.crash()


async def test_an_unreachable_printer_keeps_its_print_for_the_whole_grace_then_is_closed_honestly(isolated_dirs):
    farm = Farm()
    await _running(farm)
    farm.t += 29
    farm.offline("snapmaker-u1")
    hub = await Hub(farm).up()
    waited = 0
    while waited < ORPHAN_GRACE_S - 60:
        await hub.tick(advance=60)
        waited += 60
        assert hub.ledger.attempts("snapmaker-u1")[0]["outcome"] is None, f"closed after only {waited} s"
    assert ORPHAN_GRACE_S >= 15 * 60, "the user: nothing here may be under fifteen minutes"
    await hub.tick(advance=120)                        # grace has now passed
    [a] = hub.ledger.attempts("snapmaker-u1")
    assert (a["outcome"], a["outcome_source"]) == ("unknown", "not_observed")
    hub.crash()


async def test_a_printer_that_comes_back_after_a_twenty_minute_reboot_is_still_one_record(isolated_dirs):
    farm = Farm()
    await _running(farm)
    farm.t += 29
    farm.offline("snapmaker-u1")
    hub = await Hub(farm).up()
    for _ in range(20):
        await hub.tick(advance=60)
    farm.printing("snapmaker-u1", 120)                 # it printed on, throughout
    await hub.tick(advance=5)
    farm.state("snapmaker-u1", "complete")
    await hub.tick(advance=5)
    [a] = hub.ledger.attempts("snapmaker-u1")
    assert (a["outcome"], a["end_state"]) == ("success", "complete")
    assert len(a["fragments"]) == 1
    hub.crash()


async def test_a_print_that_comes_back_after_the_grace_still_folds_by_the_printers_own_id(isolated_dirs):
    """Expiry is not final: the closed record is `unknown`, which `continue_print` still treats as open."""
    farm = Farm()
    await _running(farm)
    farm.t += 29
    farm.offline("snapmaker-u1")
    hub = await Hub(farm).up()
    for _ in range(ORPHAN_GRACE_S // 60 + 2):
        await hub.tick(advance=60)
    farm.printing("snapmaker-u1", 200)
    await hub.tick(advance=5)
    assert len(hub.ledger.attempts("snapmaker-u1")) == 1
    hub.crash()


def test_close_orphans_says_why_and_held_attempt_ignores_folded_and_live(isolated_dirs):
    lg = Ledger()
    a = lg.start_attempt("p", started_at=START)
    lg.close()
    lg = Ledger()
    assert lg.held_attempt("p") == a
    assert lg.close_orphans() == 1
    assert lg.held_attempt("p") is None
    assert lg.print_info(a)["outcome_source"] == "not_observed"
    live = lg.start_attempt("p", started_at=START)
    assert lg.held_attempt("p") is None                # the live one is not "held"
    assert live
    lg.close()
