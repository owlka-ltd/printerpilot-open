"""The lock-screen card must change when the PRINTER's state changes, not when a timer happens to fire.

Seen: the card said "Bambu A1 - Paused 84%" while the A1 was printing, for most of an hour. The A1 had
resumed five times between 15:52 and 17:06 UTC and the hub pushed nothing for any of them.

ROOT CAUSE, found by driving the real tick rather than the ledger step on its own: the transition listener
was called from the worker thread `asyncio.to_thread` runs `_ledger_step` in, and the production listener
needs a running loop. Every unit test called `_ledger_step` on the loop thread, the one place it works.
"""
from __future__ import annotations

import asyncio
import threading
from datetime import datetime, timezone

import pytest

from printerpilot_hub import print_notices as pn
from printerpilot_hub.howwasit import AskStore
from printerpilot_hub.ledger import Ledger
from printerpilot_hub.print_notices import PrintNotices
from printerpilot_hub.recorder import Recorder, RecordingStore
from printerpilot_hub.state import HubState

from test_print_notices import FakeSender, _provider, in_hours, printer


@pytest.fixture
def state(tmp_path) -> HubState:
    return HubState(path=tmp_path / "hub_state.json")


def _recorder(tmp_path, listener, live):
    async def sources():
        return list(live)

    async def snap(cid):
        return b""

    store = RecordingStore(root=tmp_path / "rec", db_path=tmp_path / "rec.db")
    return Recorder(store, sources, snap, ledger=Ledger(tmp_path / "ledger.db"),
                    on_print_event=listener, asks=AskStore(tmp_path / "asks.db"))


async def _settle(notices):
    for _ in range(5):
        await asyncio.sleep(0)
    while notices._inflight:
        await asyncio.gather(*list(notices._inflight))
        await asyncio.sleep(0)


async def test_the_listener_runs_on_the_loop_thread_when_the_ledger_step_runs_in_a_worker(tmp_path):
    """MUTATION: make `_fire` call `self._on_print_event(printer, event)` directly (the old body)."""
    where: list[tuple[str, int]] = []

    def listener(p, event):
        where.append((event, threading.get_ident()))

    live = [printer(st="printing")]
    rec = _recorder(tmp_path, listener, live)
    await rec.tick()
    await rec.tick()
    live[0] = printer(st="paused")
    await rec.tick()
    live[0] = printer(st="printing")
    await rec.tick()
    await asyncio.sleep(0.05)      # `call_soon_threadsafe` callbacks, if any, run here
    # No `print_started`: the first tick of a run sees the print as `mid_print`, which announces nothing.
    assert [e for e, _ in where] == ["print_paused", "print_resumed"], where
    assert {t for _, t in where} == {threading.get_ident()}, (
        "the listener ran in a worker thread, where `get_running_loop()` raises and the push is dropped")


async def test_a_resume_reaches_the_lock_screen_through_the_real_tick(state, tmp_path):
    """The whole path, nothing stubbed but Apple: paused -> printing through `Recorder.tick` must put a
    "Printing" card on the fleet token. MUTATION: same as above."""
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    state.register_activity(HubState.FLEET_ACTIVITY_ID, "FLEET")
    live = [printer(pid="bambu-a1", name="Bambu A1", st="printing", eta=in_hours(4), progress=0.84)]
    sender = FakeSender(state)
    notices = PrintNotices(state, sender, printers=_provider(live))
    rec = _recorder(tmp_path, notices.on_print_event, live)
    await rec.tick()
    await rec.tick()
    live[0] = {**live[0], "state": "paused"}
    await rec.tick()
    await _settle(notices)
    assert _fleet_labels(sender)[-1] == "Paused"
    sent_before = len(sender.activities)
    live[0] = {**live[0], "state": "printing"}
    await rec.tick()
    await _settle(notices)
    assert len(sender.activities) > sent_before, "a resume pushed nothing"
    assert _fleet_labels(sender)[-1] == "Printing", _fleet_labels(sender)


def _fleet_labels(sender):
    return [a["content_state"]["prints"][0]["stateLabel"] for a in sender.activities if a["token"] == "FLEET"]


# ---- the other way a resume is missed: the hub restarted while the print was paused ------------------------


def _paused(state="paused"):
    return printer(pid="bambu-a1", name="Bambu A1", st=state, eta=in_hours(4), progress=0.84)


async def test_a_resume_with_no_event_is_still_pushed_once(state):
    """A hub restart mid-pause loses the recorder's memory of the previous tick, so no resume event fires.
    The paused-card keeper knows it was keeping this card and says so when the pause ends.
    MUTATION: delete the `was_kept` branch in `_keep_paused_card_alive`."""
    state.register_activity(HubState.FLEET_ACTIVITY_ID, "FLEET")
    sender = FakeSender(state)
    fleet = [_paused()]
    notices = PrintNotices(state, sender, printers=_provider(fleet))
    await notices.announce_conditions(_paused(), now=1000.0)               # card kept alive, says Paused
    assert _fleet_labels(sender) == ["Paused"]
    fleet[0] = _paused("printing")
    await notices.announce_conditions(fleet[0], now=1020.0)                # 20 s later, nowhere near the 10 min
    assert _fleet_labels(sender) == ["Paused", "Printing"]
    await notices.announce_conditions(fleet[0], now=1040.0)                # and not again
    assert _fleet_labels(sender) == ["Paused", "Printing"]


async def test_a_resume_the_event_already_announced_is_not_pushed_twice(state):
    """MUTATION: drop the `_tile_label` comparison."""
    state.register_activity(HubState.FLEET_ACTIVITY_ID, "FLEET")
    sender = FakeSender(state)
    fleet = [_paused()]
    notices = PrintNotices(state, sender, printers=_provider(fleet))
    await notices.announce_conditions(_paused(), now=1000.0)
    fleet[0] = _paused("printing")
    await notices.announce(fleet[0], "print_resumed")                      # the event got there first
    await notices.announce_conditions(fleet[0], now=1020.0)
    assert _fleet_labels(sender) == ["Paused", "Printing"], _fleet_labels(sender)


async def test_a_pause_that_ends_in_a_finish_is_not_announced_as_a_resume(state):
    state.register_activity(HubState.FLEET_ACTIVITY_ID, "FLEET")
    sender = FakeSender(state)
    notices = PrintNotices(state, sender, printers=_provider([_paused()]))
    await notices.announce_conditions(_paused(), now=1000.0)
    await notices.announce_conditions(_paused("cancelled"), now=1020.0)
    assert _fleet_labels(sender) == ["Paused"]


# ---- a RUNNING print's card is refreshed on change, and rate-limited -------------------------------------------


def _running(progress, layer, pid="bambu-a1"):
    return printer(pid=pid, name="Bambu A1", st="printing", eta=in_hours(4), progress=progress, layer=layer)


async def test_a_running_prints_card_follows_its_percent_but_never_faster_than_the_gap(state):
    """Before this nothing refreshed a running card: "84%" sat there and dimmed.
    MUTATION: delete the `_refresh_progress_card` call in `announce_conditions`."""
    state.register_activity(HubState.FLEET_ACTIVITY_ID, "FLEET")
    sender = FakeSender(state)
    live = [_running(0.50, 100)]
    notices = PrintNotices(state, sender, printers=_provider(live))
    t = 10_000.0
    await notices.announce_conditions(live[0], now=t)                       # first sight: seeds, sends nothing
    assert sender.activities == []
    for i in range(1, 400):                                                 # 400 ticks of 20 s, moving every tick
        live[0] = _running(0.50 + i * 0.001, 100 + i)
        await notices.announce_conditions(live[0], now=t + i * 20)
    n = len(sender.activities)
    hours = 400 * 20 / 3600
    assert n >= 1, "a running print's card was never refreshed"
    assert n <= hours * 3600 / pn.PROGRESS_REFRESH_MIN_GAP_S + 1, f"{n} pushes in {hours:.1f} h breaks the ceiling"
    assert all(a["alert"] is None and not a["ending"] for a in sender.activities)
    assert _fleet_labels(sender)[-1] == "Printing"


async def test_a_running_print_that_has_not_moved_costs_nothing(state):
    """MUTATION: drop the `key == seen` test (push on the clock alone)."""
    state.register_activity(HubState.FLEET_ACTIVITY_ID, "FLEET")
    sender = FakeSender(state)
    live = [_running(0.50, 100)]
    notices = PrintNotices(state, sender, printers=_provider(live))
    for i in range(300):
        await notices.announce_conditions(live[0], now=10_000.0 + i * 20)
    assert sender.activities == []


async def test_two_running_printers_share_one_ceiling(state):
    """Each push carries every printer's figures, so two printers must not double the rate.
    MUTATION: make the gap test `stamp - self._last_tile_at < 0`."""
    state.register_activity(HubState.FLEET_ACTIVITY_ID, "FLEET")
    sender = FakeSender(state)
    live = [_running(0.50, 100, "a"), _running(0.10, 10, "b")]
    notices = PrintNotices(state, sender, printers=_provider(live))
    t = 10_000.0
    for p in live:
        await notices.announce_conditions(p, now=t)
    for i in range(1, 100):
        live[0] = _running(0.50 + i * 0.001, 100 + i, "a")
        live[1] = _running(0.10 + i * 0.001, 10 + i, "b")
        for p in live:
            await notices.announce_conditions(p, now=t + i * 20)
    assert len(sender.activities) <= 100 * 20 / pn.PROGRESS_REFRESH_MIN_GAP_S + 1, len(sender.activities)
