"""A print record survives everything except the print ending.

MEASURED ON THE USER'S OWN LEDGER. Of 118 prints the hub held, 66 said `outcome` "unknown" with no end state at all:
for the large majority of his history the app could not say whether a print worked. The mechanism was one line.
`active` is `state in ACTIVE_STATES and online`, and the hub serves a `blank_printer` with `online: False` / `state:
"offline"` for as long as a driver is reconnecting -- so ONE tick of a Wi-Fi blip, a printer reboot or a driver
reconnect made `active` false, which finished the print record with "unknown" and opened a second one on the next
tick. The printer carried on printing throughout. It is the same reading that put a false "Lost track" on his lock
screen.

These tests drive the real Recorder and Ledger. Fakes only: no printer is touched. They assert the MECHANISM
-- which record exists, what it says, and where it says the answer came from -- never a wall-clock duration.
"""
from datetime import datetime, timezone

from printerpilot_hub import paths
from printerpilot_hub.ledger import Ledger
from printerpilot_hub.recorder import Recorder, RecordingStore

FILE = "25x_Paddle_Plate_SV08Max.gcode"
START = datetime(2026, 10, 12, 9, 0, 0, tzinfo=timezone.utc)
KEY = "moonraker:00A111"
PID = "sv08-max"


class Printer:
    """One printer as the hub sees it, able to drop off the network exactly as a real one does."""

    def __init__(self):
        self.t = START.timestamp()
        self.identity = {"key": KEY, "source": "moonraker", "started_epoch": START.timestamp(),
                         "prev_end_epoch": START.timestamp() - 3600}
        self.history: list[dict] = []
        self.history_calls = 0
        self.p = {"id": PID, "state": "idle", "online": True, "alerts": [], "family": "moonraker",
                  "brand": "Sovol", "model": "SV08 Max", "job": None, "materials": [], "cameras": [],
                  "temps": {"nozzles": [], "bed": {"current": 0, "target": 0}, "chamber": None}}

    def printing(self, layer, print_s=None, file=FILE):
        self.p.update(state="printing", online=True,
                      job={"file": file, "layer": layer, "total_layers": 400,
                           "print_duration_s": print_s if print_s is not None else layer * 60.0})

    def offline(self):
        """What `models.blank_printer` serves while a driver reconnects: no job, no state, not online."""
        self.p.update(state="offline", online=False, job=None)

    def idle(self):
        self.p.update(state="idle", online=True, job=None)

    def ended(self, state):
        self.p.update(state=state, online=True)

    async def sources(self):
        return [self.p]

    async def ask_identity(self, pid):
        return self.identity if self.p["state"] in ("printing", "paused") else None

    async def ask_history(self, pid):
        self.history_calls += 1
        return self.history


class Hub:
    def __init__(self, printer, *, history=True):
        self.printer = printer
        self.ledger = Ledger()
        self.store = RecordingStore(paths.recordings_dir(), paths.recorder_db_path(), min_free_bytes=1,
                                    free_fn=lambda: 10 ** 12)

        async def snap(cid):
            raise AssertionError("no camera in these tests")

        kw = {"history": printer.ask_history} if history else {}
        self.rec = Recorder(self.store, printer.sources, snap, clock=lambda: printer.t,
                            ledger=self.ledger, identity=printer.ask_identity, **kw)

    async def up(self):
        await self.rec.startup()
        return self

    async def tick(self, advance=0):
        self.printer.t += advance
        await self.rec.tick()

    def close(self):
        self.ledger.close()
        self.store.close()


async def _printing(pr, hub, layer=50):
    """Get a print running, witnessed from its start, with one live attempt."""
    await hub.tick()                      # idle: the hub is watching
    pr.printing(layer)
    await hub.tick(advance=5)
    assert hub.ledger.live_attempt(PID), "the attempt should be open while the printer is printing"
    return hub


# --------------------------------------------------------------------------------------------------------------
# 1. Absence of evidence is not an outcome.
# --------------------------------------------------------------------------------------------------------------
async def test_a_printer_dropping_offline_mid_print_does_not_end_the_record(isolated_dirs):
    """THE BUG, DIRECTLY. A five-second reconnect must not close a print that is still running."""
    pr = Printer()
    hub = await _printing(pr, await Hub(pr).up())
    live = hub.ledger.live_attempt(PID)

    pr.offline()
    for _ in range(4):                    # twenty seconds of the hub seeing nothing at all
        await hub.tick(advance=5)

    assert hub.ledger.live_attempt(PID) == live, "the record was abandoned because the hub could not see"
    assert hub.ledger.attempt(live)["outcome"] is None, "an outcome was invented from no evidence"
    assert hub.ledger.attempt(live)["ended_at"] is None
    assert len(hub.ledger.attempts(PID)) == 1
    hub.close()


async def test_the_print_carries_on_as_ONE_record_when_the_printer_comes_back(isolated_dirs):
    pr = Printer()
    hub = await _printing(pr, await Hub(pr).up(), layer=50)
    live = hub.ledger.live_attempt(PID)

    pr.offline()
    await hub.tick(advance=5)
    await hub.tick(advance=30)
    pr.printing(60)                       # it never stopped printing: 10 layers further on
    await hub.tick(advance=5)

    assert hub.ledger.live_attempt(PID) == live
    assert len(hub.ledger.attempts(PID)) == 1, "the blip split one print into two records"
    pr.ended("complete")
    await hub.tick(advance=5)

    [a] = hub.ledger.attempts(PID)
    assert a["outcome"] == "success"
    assert a["end_state"] == "complete"
    assert a["outcome_source"] == "printer"
    # The hole in the record is VISIBLE, and is not called a hub restart: this Mac never restarted.
    assert a["unreachable_spells"] == 1, a["events"]
    assert a["restarts"] == 0
    assert [e["kind"] for e in a["events"]] == ["printer_unreachable"]
    hub.close()


async def test_a_reported_end_still_finishes_the_record_immediately(isolated_dirs):
    """The control for the test above: holding a record while blind must not stop a real end from landing."""
    pr = Printer()
    hub = await _printing(pr, await Hub(pr).up())
    pr.ended("error")
    await hub.tick(advance=5)

    assert hub.ledger.live_attempt(PID) is None
    [a] = hub.ledger.attempts(PID)
    assert a["outcome"] == "failed"
    assert a["end_state"] == "error"
    assert a["outcome_source"] == "printer"
    assert a["unreachable_spells"] == 0
    hub.close()


# --------------------------------------------------------------------------------------------------------------
# 2. Reconcile on reconnect: ask the printer rather than giving up.
# --------------------------------------------------------------------------------------------------------------
async def test_the_printers_own_history_closes_a_print_the_hub_never_saw_end(isolated_dirs):
    """The print finished while the hub was blind. The printer knew; nothing used to ask it."""
    pr = Printer()
    hub = await _printing(pr, await Hub(pr).up())

    pr.offline()
    await hub.tick(advance=5)
    # It finished out of sight, and the printer wrote its own history row for it.
    pr.history = [{"job_id": "00A111", "file": FILE, "status": "completed",
                   "started_at": "2026-10-12T09:00:00Z", "ended_at": "2026-10-12T15:00:00Z"}]
    pr.idle()                             # back on the network, no longer printing
    await hub.tick(advance=5)

    [a] = hub.ledger.attempts(PID)
    assert a["outcome"] == "success", "the printer said completed and the hub still shrugged"
    assert a["end_state"] == "complete"
    assert a["outcome_source"] == "reconciled", "the answer came from the printer after the fact; say so"
    assert hub.ledger.live_attempt(PID) is None
    hub.close()


async def test_a_cancel_found_afterwards_is_recorded_as_a_cancel_not_a_failure(isolated_dirs):
    pr = Printer()
    hub = await _printing(pr, await Hub(pr).up())
    pr.offline()
    await hub.tick(advance=5)
    pr.history = [{"job_id": "00A111", "file": FILE, "status": "cancelled",
                   "started_at": "2026-10-12T09:00:00Z", "ended_at": "2026-10-12T11:00:00Z"}]
    pr.idle()
    await hub.tick(advance=5)

    [a] = hub.ledger.attempts(PID)
    assert a["end_state"] == "cancelled"
    assert a["outcome_source"] == "reconciled"
    assert a["outcome"] == "unknown", "nothing of ours stopped it, so WHO cancelled is still not known"
    assert a["outcome"] != "failed", "a cancel is not a failure"
    hub.close()


async def test_the_printer_is_not_asked_while_it_cannot_be_seen_or_when_it_already_said(isolated_dirs):
    """No read is spent on a printer that cannot answer, nor on one that has just told us itself."""
    pr = Printer()
    hub = await _printing(pr, await Hub(pr).up())
    pr.offline()
    for _ in range(3):
        await hub.tick(advance=5)
    assert pr.history_calls == 0, "asked a printer the hub cannot even reach"

    pr.ended("complete")
    await hub.tick(advance=5)
    assert pr.history_calls == 0, "asked the printer something it had already reported"
    hub.close()


# --------------------------------------------------------------------------------------------------------------
# 3. "I do not know" is recorded distinctly from "it failed".
# --------------------------------------------------------------------------------------------------------------
async def test_a_print_nobody_saw_end_says_not_observed_and_never_failed(isolated_dirs):
    """A printer that keeps no history the hub can read -- a Bambu A1 over the LAN. The honest answer is "I
    was not watching", and it must be a DIFFERENT fact from "it failed"."""
    pr = Printer()
    hub = await _printing(pr, await Hub(pr, history=False).up())
    pr.offline()
    await hub.tick(advance=5)
    pr.idle()
    await hub.tick(advance=5)

    [a] = hub.ledger.attempts(PID)
    assert a["outcome"] == "unknown"
    assert a["outcome_source"] == "not_observed", "why we do not know is itself a fact worth keeping"
    assert a["end_state"] is None, "no end state may be invented for a print nobody watched end"
    assert a["outcome"] != "failed"
    hub.close()


async def test_the_three_answers_are_distinguishable_from_one_another(isolated_dirs):
    """The whole point: 139 prints became indistinguishable because one word covered three facts."""
    seen, found, blind = [], [], []
    for state, bucket, hist in (("complete", seen, None),
                                ("idle", found, "completed"),
                                ("idle", blind, None)):
        pr = Printer()
        hub = await _printing(pr, await Hub(pr, history=hist is not None).up())
        if hist:
            pr.offline()
            await hub.tick(advance=5)
            pr.history = [{"job_id": "00A111", "file": FILE, "status": hist,
                           "started_at": "x", "ended_at": "y"}]
        pr.p.update(state=state, online=True, job=None)
        await hub.tick(advance=5)
        bucket.append(hub.ledger.attempts(PID)[0]["outcome_source"])
        hub.close()
        for p in (paths.ledger_db_path(), paths.recorder_db_path()):
            p.unlink(missing_ok=True)

    assert seen == ["printer"] and found == ["reconciled"] and blind == ["not_observed"]
    assert len({seen[0], found[0], blind[0]}) == 3, "three different facts must read as three different facts"


async def test_a_reported_end_closes_the_record_even_if_the_printer_reads_as_offline(isolated_dirs):
    """Holding a record while blind must never hold back the printer's OWN word for the end. A reported end is
    positive evidence from the printer itself -- the opposite mistake to the one this file is about, and just
    as expensive, because a finished print would sit open until the next hub restart."""
    pr = Printer()
    hub = await _printing(pr, await Hub(pr).up())
    pr.p.update(state="complete", online=False, job=None)
    await hub.tick(advance=5)

    assert hub.ledger.live_attempt(PID) is None, "a reported end was held back by the online flag"
    [a] = hub.ledger.attempts(PID)
    assert a["outcome"] == "success" and a["end_state"] == "complete"
    assert a["outcome_source"] == "printer"
