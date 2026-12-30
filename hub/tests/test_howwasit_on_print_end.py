"""The ask opens by itself when a print ends -- and NOT when the hub merely lost sight of one.

This is the whole feature's trigger. Get it wrong in one direction and nobody is ever asked; get it wrong in the
other and a print's one ask is spent on a restart fragment, so the real end is never asked about at all.
"""
from __future__ import annotations

import pytest

from printerpilot_hub.howwasit import AskStore
from printerpilot_hub.recorder import Recorder

from test_ledger import Sim, lg, T0  # noqa: F401  (fixtures)


@pytest.fixture
def asks(tmp_path):
    s = AskStore(tmp_path / "howwasit.sqlite")
    yield s
    s.close()


class FakePush:
    """`push.PushSender.send` by signature only, so this does not depend on that branch landing."""

    def __init__(self, error: Exception | None = None):
        self.sent: list[dict] = []
        self.error = error

    async def send(self, *, event, title, body, data=None, collapse_id=None, category=None):
        if self.error:
            raise self.error
        self.sent.append({"event": event, "title": title, "body": body, "data": data,
                          "collapse_id": collapse_id})
        return []


@pytest.fixture
def sim_rec_asks(isolated_dirs, lg, asks):
    from test_recorder import make_store
    store, _ = make_store(isolated_dirs, 1, 10 ** 12)
    sim = Sim()

    async def snap(cid):
        return b""
    push = FakePush()
    rec = Recorder(store, sim.sources, snap, clock=lambda: sim.t, ledger=lg, asks=asks, push=push)
    rec.pushes = push
    yield sim, rec, asks
    store.close()


async def printing(sim, rec, layer=1):
    sim.p.update(state="printing", job={"file": "a.gcode", "layer": layer})
    await rec.tick()


async def test_a_print_that_completes_opens_the_ask_by_itself(sim_rec_asks):
    """MUTATION: drop the `_ask_how_it_went` call in `_ledger_step` and nobody is ever asked anything."""
    sim, rec, asks = sim_rec_asks
    await printing(sim, rec)
    assert asks.pending() == [], "nothing is asked while it is still printing"
    sim.t += 3600
    sim.p.update(state="complete")
    await rec.tick()
    [ask] = asks.pending()
    assert ask["shape"] == "finished" and ask["printer_outcome"] == "success"
    assert ask["printer_id"] == "sv08-max"


async def test_a_print_the_printer_errored_opens_the_offer_of_help_not_the_question(sim_rec_asks):
    sim, rec, asks = sim_rec_asks
    await printing(sim, rec, layer=47)
    sim.t += 60
    sim.p.update(state="error")
    await rec.tick()
    [ask] = asks.pending()
    assert ask["shape"] == "stopped" and ask["printer_outcome"] == "failed"


async def test_losing_sight_of_a_print_does_not_spend_its_one_ask(sim_rec_asks):
    """A hub restart or an offline blip closes the attempt as "unknown" -- the print may well still be running.

    MUTATION: ask on every outcome including "unknown" and this print's single ask is spent on the fragment, so when
    it really does finish nobody is ever asked how it went. That is the nag rule biting from the other side.
    """
    sim, rec, asks = sim_rec_asks
    await printing(sim, rec)
    sim.t += 60
    sim.p.update(state="idle", online=False, job=None)        # the printer dropped off the network
    await rec.tick()
    assert asks.pending() == [], "an attempt closed as unknown must not be asked about"


async def test_after_losing_sight_the_real_end_is_still_asked_about(sim_rec_asks):
    sim, rec, asks = sim_rec_asks
    await printing(sim, rec)
    sim.t += 60
    sim.p.update(state="idle", online=False, job=None)
    await rec.tick()
    sim.t += 60
    sim.p.update(online=True)
    await printing(sim, rec)                                   # a fresh attempt for the same physical print
    sim.t += 3600
    sim.p.update(state="complete")
    await rec.tick()
    assert len(asks.pending()) == 1, "exactly one ask, for the end the printer actually reported"


async def test_two_ticks_on_the_same_completion_do_not_ask_twice(sim_rec_asks):
    sim, rec, asks = sim_rec_asks
    await printing(sim, rec)
    sim.t += 3600
    sim.p.update(state="complete")
    await rec.tick()
    await rec.tick()
    await rec.tick()
    assert len(asks.pending()) == 1


async def test_a_broken_ask_store_cannot_stop_a_print_being_recorded(sim_rec_asks, lg):
    """The ask is best-effort by design: it runs inside the ledger step, which must never touch printing.

    MUTATION: let the exception out of `_ask_how_it_went` and a feedback-store problem becomes a recording failure.
    """
    sim, rec, asks = sim_rec_asks
    asks.close()
    asks._path = asks._path.parent / "no-such-dir" / "x" / "howwasit.sqlite"
    asks._path.parent.mkdir(parents=True)
    asks._path.parent.chmod(0o500)                             # the store cannot be created here
    try:
        await printing(sim, rec)
        sim.t += 3600
        sim.p.update(state="complete")
        await rec.tick()
        [a] = lg.attempts()
        assert a["outcome"] == "success", "the print was still recorded"
        assert rec.last_error is None, "a store problem is not a recorder error"
    finally:
        asks._path.parent.chmod(0o700)


async def test_the_ask_is_keyed_so_a_second_print_gets_its_own_question(sim_rec_asks):
    sim, rec, asks = sim_rec_asks
    for _ in range(2):
        await printing(sim, rec)
        sim.t += 3600
        sim.p.update(state="complete")
        await rec.tick()
        sim.t += 60
        sim.p.update(state="idle", job=None)
        await rec.tick()
    keys = [a["print_key"] for a in asks.pending()]
    assert len(keys) == 2 and len(set(keys)) == 2


# ------------------------------------------------------------------------------------------------ reaching his phone
async def test_the_ask_reaches_his_phone_with_the_app_closed(sim_rec_asks):
    """An overnight finish has to arrive as a notification, or "answerable later" means "found days later".

    MUTATION: drop the `await self._send_ask_pushes()` at the end of `tick` and the ask is recorded but nothing is
    ever sent, which is indistinguishable from a print nobody cared about.
    """
    sim, rec, asks = sim_rec_asks
    await printing(sim, rec)
    assert rec.pushes.sent == [], "nothing is pushed while it is still printing"
    sim.t += 3600
    sim.p.update(state="complete")
    await rec.tick()
    [msg] = rec.pushes.sent
    assert msg["title"].endswith("finished a print.") and "How did it come out" not in msg["title"]
    assert msg["event"] == "print_complete"
    assert msg["collapse_id"] == asks.pending()[0]["print_key"]


async def test_the_notification_asks_nothing_and_carries_no_buttons(sim_rec_asks):
    """The print-finished buzz stays; the question goes.
    MUTATION: put `"ask": True` / `"options"` back into the payload in `_ask_how_it_went` -- red."""
    sim, rec, asks = sim_rec_asks
    await printing(sim, rec)
    sim.t += 3600
    sim.p.update(state="complete")
    await rec.tick()
    msg = rec.pushes.sent[0]
    data = msg["data"]
    assert "ask" not in data and "options" not in data and data["print"] == asks.pending()[0]["print_key"]
    assert "?" not in msg["title"] + msg["body"], "the notification says what happened and asks nothing"


async def test_a_stopped_print_pushes_on_the_error_event_not_the_complete_one(sim_rec_asks):
    """The ask rides the EXISTING notification events, so the user's existing switches govern it and he gets one buzz, not
    two. An invented event name would be a push he has no switch for.

    MUTATION: send "print_complete" for everything and a failed print is announced as a completed one.
    """
    sim, rec, _ = sim_rec_asks
    await printing(sim, rec, layer=47)
    sim.t += 60
    sim.p.update(state="error")
    await rec.tick()
    assert rec.pushes.sent[0]["event"] == "print_error"
    assert "stopped this print" in rec.pushes.sent[0]["title"]


async def test_a_cancelled_print_pushes_on_the_cancelled_event(sim_rec_asks):
    sim, rec, _ = sim_rec_asks
    await printing(sim, rec)
    sim.t += 60
    sim.p.update(state="cancelled")
    await rec.tick()
    assert rec.pushes.sent[0]["event"] == "print_cancelled"


async def test_only_the_events_the_customer_already_has_switches_for_are_used(sim_rec_asks):
    """Every event this feature can emit must be one HubState already knows, or it is a push with no off switch."""
    from printerpilot_hub.recorder import PUSH_EVENT
    from printerpilot_hub.state import EVENT_TO_PREF, PREF_EVENTS
    for event in set(PUSH_EVENT.values()):
        assert event in EVENT_TO_PREF, f"{event} has no preference mapping"
        assert EVENT_TO_PREF[event] in PREF_EVENTS, f"{event} maps to a switch that does not exist"


async def test_repeated_ticks_after_a_completion_push_once(sim_rec_asks):
    sim, rec, _ = sim_rec_asks
    await printing(sim, rec)
    sim.t += 3600
    sim.p.update(state="complete")
    await rec.tick()
    await rec.tick()
    await rec.tick()
    assert len(rec.pushes.sent) == 1


async def test_two_ledger_attempts_for_ONE_physical_print_buzz_once(sim_rec_asks, lg):
    """The reachable case for the `already` guard, and it only became reachable once identity folded fragments.

    Two ledger attempts carrying the SAME printer job id are one physical print, so `open_ask` returns the existing
    row with `already`. Without the guard the second one pushes again -- the nag arriving by a different route,
    with the stored prompt correctly refusing to duplicate while the phone buzzes twice.

    MUTATION: drop `ask.get("already")` from the guard and this sends two notifications for one print.
    """
    sim, rec, asks = sim_rec_asks
    first = lg.start_attempt("sv08-max")
    lg.note_print(first, printer_job_id="moonraker:00019A")      # the printer's own id for this print
    lg.finish_attempt(first, "success")
    second = lg.start_attempt("sv08-max")
    lg.note_print(second, printer_job_id="moonraker:00019A")     # a restart fragment of the SAME print
    lg.finish_attempt(second, "success")
    p = {"id": "sv08-max", "name": "SV08 Max"}
    for aid in (first, second):
        rec._ask_how_it_went(aid, p, "success", {}, "complete")
    await rec._send_ask_pushes()
    assert len(asks.recent()) == 1, "one physical print, one ask"
    assert len(rec.pushes.sent) == 1, "one physical print, one buzz"


async def test_losing_sight_of_a_print_pushes_nothing(sim_rec_asks):
    sim, rec, _ = sim_rec_asks
    await printing(sim, rec)
    sim.t += 60
    sim.p.update(state="idle", online=False, job=None)
    await rec.tick()
    assert rec.pushes.sent == []


async def test_a_failing_push_does_not_break_the_tick_or_lose_the_ask(sim_rec_asks, lg):
    """A missed notification costs a buzz. The question itself is already on disk, so it is not lost.

    MUTATION: let the exception out of `_send_ask_pushes` and one APNs hiccup stops the recorder's pass, which
    stops recording.
    """
    sim, rec, asks = sim_rec_asks
    rec._push = FakePush(error=RuntimeError("apns down"))
    await printing(sim, rec)
    sim.t += 3600
    sim.p.update(state="complete")
    await rec.tick()
    assert len(asks.pending()) == 1, "the ask survived the failed push"
    assert lg.attempts()[0]["outcome"] == "success"
    await rec.tick()
    assert rec._ask_pushes == [], "a failed push is not retried for ever"


async def test_with_no_push_sender_at_all_the_ask_still_happens(isolated_dirs, lg, asks):
    """The sender lives on another branch. This must work the moment it lands and before it does."""
    from test_recorder import make_store
    store, _ = make_store(isolated_dirs, 1, 10 ** 12)
    sim = Sim()

    async def snap(cid):
        return b""
    rec = Recorder(store, sim.sources, snap, clock=lambda: sim.t, ledger=lg, asks=asks, push=None)
    try:
        await printing(sim, rec)
        sim.t += 3600
        sim.p.update(state="complete")
        await rec.tick()
        assert len(asks.pending()) == 1
    finally:
        store.close()


# ------------------------------------------------------------------------------------------------ cancel at the panel
async def test_a_print_cancelled_at_the_printers_own_panel_is_still_offered_help(sim_rec_asks):
    """The case that was silently skipped. Nothing of OURS stopped it, so the ledger cannot attribute the cancel and
    records `outcome = "unknown"` -- the same word it uses for "the hub lost sight of a running print". Gating on the
    outcome dropped every panel cancel, which is exactly the print the user asked to be offered help with.

    MUTATION: gate `_ask_how_it_went` on `outcome != "unknown"` again and this asks nothing at all.
    """
    sim, rec, asks = sim_rec_asks
    await printing(sim, rec, layer=12)
    sim.t += 60
    sim.p.update(state="cancelled")
    await rec.tick()
    [ask] = asks.pending()
    assert ask["shape"] == "stopped", "a cancel must never be asked 'how did it come out?'"
    assert ask["printer_outcome"] == "cancelled_by_user"
    # The words themselves travel in the notification, and that is what he actually reads.
    assert "How did it come out" not in rec.pushes.sent[0]["title"]
    assert rec.pushes.sent[0]["title"].endswith("print cancelled at layer 12.")
    assert "?" not in rec.pushes.sent[0]["title"] + rec.pushes.sent[0]["body"]
    assert rec.pushes.sent[0]["event"] == "print_cancelled"


async def test_the_two_meanings_of_an_unknown_outcome_are_told_apart(sim_rec_asks, lg):
    """A real end and a lost sight of are different facts, and he is asked about exactly one of them.

    UPDATED, because this test used to pin the loss itself: it asserted that losing sight of a printer WROTE `outcome =
    "unknown"`, i.e. that the record was closed on no evidence. That one line was responsible for 66 of the 118 prints in
    the user's ledger having no recorded end at all. Losing sight now HOLDS the record open -- the print is very probably
    still running -- so there is no outcome to read yet, which is the honest state and is what is asserted here now. What
    this test was really for is unchanged and still checked: a sight loss asks him nothing and buzzes him not at all, and
    a reported end does both."""
    sim, rec, asks = sim_rec_asks
    await printing(sim, rec)
    sim.t += 60
    sim.p.update(state="idle", online=False, job=None)       # lost sight: no end state reported
    await rec.tick()
    assert asks.pending() == [] and rec.pushes.sent == []
    assert lg.attempts()[0]["outcome"] is None, "a print the hub merely stopped seeing was given an outcome"
    assert lg.live_attempt(sim.p["id"]), "the record must stay open while the printer cannot be seen"

    sim.t += 60
    sim.p.update(online=True)
    await printing(sim, rec)
    sim.t += 60
    sim.p.update(state="cancelled")                          # a real end the printer reported, also "unknown"
    await rec.tick()
    assert len(asks.pending()) == 1


async def test_the_finished_push_names_the_printer_so_a_tap_opens_it(sim_rec_asks):
    """Review C1: the phone's tap handler reads `printerId`; without it the tap opened nothing.
    MUTATION: drop `"printerId"` from the `data` in `_ask_how_it_went` -- red."""
    sim, rec, asks = sim_rec_asks
    await printing(sim, rec)
    sim.t += 3600
    sim.p.update(state="complete")
    await rec.tick()
    data = rec.pushes.sent[0]["data"]
    assert data["printerId"] == "sv08-max" and data["print"] == asks.pending()[0]["print_key"]
