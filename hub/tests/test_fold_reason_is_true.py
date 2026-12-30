"""A fold's stated reason must be TRUE.

An SV08 ran one 31 h print and the ledger folded it back together three times, every row saying "continued
after a hub restart (printer job moonraker:00A086)". The hub restarted at 00:36Z and 06:16Z only; the folds at
02:10Z and 03:28Z were written by a hub that had been running throughout. Someone reading that history would
conclude the Mac is unstable. The reason now follows from a fact the Ledger holds: whether the earlier piece was
opened by THIS run of the hub.

Drives the real Recorder, Ledger and RecordingStore. Fakes only: no printer is touched.
"""
from test_one_print_one_record import FILE, Hub, KEY, Printer, jpeg  # noqa: F401  (helpers shared on purpose)


def _folds(hub):
    return [r[0] for r in hub.ledger._conn().execute("SELECT why FROM attempt_folds ORDER BY folded_at, fragment_id")]


def _flags(hub):
    return [r[0] for r in hub.store._db.execute("SELECT text FROM flags WHERE kind='state' ORDER BY id")]


def _record(hub, pid="snapmaker-u1"):
    [a] = hub.ledger.attempts(pid)
    return a


def _clock_goes_backwards(pr, hub_tick_s=5):
    """The one signal that makes a RUNNING hub end a piece and open the next: the print clock retreating."""
    pr.p["job"]["print_duration_s"] = 3.0     # a fresh print: the clock restarts near zero


async def _running_print(pr):
    hub = await Hub(pr).up()
    await hub.tick()                                      # idle: the hub watches it start
    pr.printing(5)
    pr.p["job"]["print_duration_s"] = 9000.0
    await hub.tick()
    pr.p["job"]["print_duration_s"] = 9005.0
    await hub.tick(advance=5)
    return hub


async def test_a_fold_inside_one_run_of_the_hub_does_not_claim_a_restart(isolated_dirs):
    pr = Printer()
    hub = await _running_print(pr)
    _clock_goes_backwards(pr)                              # the hub itself ends the piece and opens the next
    await hub.tick(advance=5)
    [why] = _folds(hub)
    assert "without a hub restart" in why, why
    assert "after a hub restart" not in why, why
    assert KEY in why                                      # what makes it the same print is still stated
    rec = _record(hub)
    assert rec["restarts"] == 0, rec["events"]             # this Mac did not restart, so nobody is told it did
    assert [e["kind"] for e in rec["events"]] == ["record_split"], rec["events"]
    # the camera recording's own note told the same lie ("recording resumed after a hub restart") ...and
    # neither it nor "kept running" is filed at all: not events of the PRINT
    assert not any("hub restart" in f or "kept running" in f for f in _flags(hub)), _flags(hub)
    hub.crash()


async def test_a_fold_across_a_real_restart_still_says_so(isolated_dirs):
    pr = Printer()
    first = await _running_print(pr)
    first.crash()
    pr.t += 60
    second = await Hub(pr).up()
    pr.p["job"]["print_duration_s"] = 9100.0
    await second.tick(advance=5)
    [why] = _folds(second)
    assert why.startswith("continued after a hub restart"), why
    rec = _record(second)
    assert rec["restarts"] == 1 and [e["kind"] for e in rec["events"]] == ["hub_restart"], rec["events"]
    assert not any("hub restart" in f for f in _flags(second)), _flags(second)   # the ledger's fold says it; no flag
    second.crash()


async def test_a_restart_followed_by_an_in_run_fold_gets_one_true_reason_each(isolated_dirs):
    """Both kinds on one print: the second fold must not inherit the first's cause, or the first the second's."""
    pr = Printer()
    first = await _running_print(pr)
    first.crash()
    pr.t += 60
    second = await Hub(pr).up()
    pr.p["job"]["print_duration_s"] = 9100.0
    await second.tick(advance=5)                           # fold 1: a real restart
    pr.p["job"]["print_duration_s"] = 2.0
    await second.tick(advance=5)                           # fold 2: this run, clock backwards
    reasons = sorted(_folds(second))
    assert len(reasons) == 2, reasons
    assert sum("without a hub restart" in r for r in reasons) == 1, reasons
    assert sum(r.startswith("continued after a hub restart") for r in reasons) == 1, reasons
    flags = _flags(second)       # the recording reopened after the restart is then reopened again by a hub that kept running
    assert not any("hub restart" in f or "kept running" in f for f in flags), flags
    second.crash()


async def test_ending_a_record_on_no_word_from_the_printer_leaves_the_evidence(isolated_dirs, caplog):
    """Which reading ended it was unrecoverable. It is now said, with the numbers, when it happens."""
    import logging
    pr = Printer()
    hub = await _running_print(pr)
    _clock_goes_backwards(pr)
    with caplog.at_level(logging.WARNING, logger="printerpilot.recorder"):
        await hub.tick(advance=5)
    [msg] = [r.getMessage() for r in caplog.records if "no end reported by the printer" in r.getMessage()]
    assert "fresh=True" in msg and "print_s 9005.0 -> 3.0" in msg, msg
    hub.crash()
