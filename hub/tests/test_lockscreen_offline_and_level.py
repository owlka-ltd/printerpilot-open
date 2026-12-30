"""The lock-screen card follows the printer's STATE LEVEL, not only its edges.

`test_lockscreen_state_change.py` pins the edges: pause, resume, finish, each pushed when the recorder sees them.
This file pins what the edges cannot cover, because an edge is a thing you can miss:

* a printer that goes OFFLINE mid-print used to fall off the tile with nothing pushed (or sit on it for ever);
* a printer that COMES BACK has to correct the card that says Offline;
* a resume that no event announced (hub restart, dropped callback) is still corrected on the next tick.
"""
from __future__ import annotations

import pytest

from printerpilot_hub import print_notices as pn
from printerpilot_hub.print_notices import OFFLINE_CARD_GRACE_S, PrintNotices
from printerpilot_hub.state import HubState

from test_print_notices import FakeSender, _provider, in_hours, printer


@pytest.fixture
def state(tmp_path) -> HubState:
    s = HubState(path=tmp_path / "hub_state.json")
    s.register_activity(HubState.FLEET_ACTIVITY_ID, "FLEET")
    return s


def a1(st="printing", **kw):
    return printer(pid="bambu-a1", name="Bambu A1", st=st, eta=in_hours(4), progress=0.84, **kw)


def offline(pid="bambu-a1"):
    """What the hub serves for a printer it cannot reach: no job at all."""
    return {"id": pid, "name": "Bambu A1", "state": "offline", "online": False, "job": None}


def rows(sender):
    return [a["content_state"] for a in sender.activities if a["token"] == "FLEET"]


def row(cs, pid="bambu-a1"):
    return next(p for p in cs["prints"] if p["printerId"] == pid)


async def test_a_printer_that_goes_offline_mid_print_says_so_on_the_card_after_the_grace(state):
    """MUTATION: delete the `_reconcile_card` line in `announce_conditions`. This test fails."""
    sender = FakeSender(state)
    fleet = [a1()]
    n = PrintNotices(state, sender, printers=_provider(fleet))
    await n.announce_conditions(fleet[0], now=1000.0)               # running: remembered, nothing pushed
    assert rows(sender) == []
    fleet[0] = offline()
    await n.announce_conditions(fleet[0], now=1010.0)               # out of sight 0 s
    await n.announce_conditions(fleet[0], now=1010.0 + OFFLINE_CARD_GRACE_S - 1)
    assert rows(sender) == [], "a stutter must say nothing"
    await n.announce_conditions(fleet[0], now=1010.0 + OFFLINE_CARD_GRACE_S + 1)
    assert len(rows(sender)) == 1
    r = row(rows(sender)[0])
    assert r["stateLabel"] == "Offline" and r["outcome"] == "lostTrack"
    assert r["fileName"] == "bracket.gcode" and r["progress"] == 0.84, "the print's last known figures stay"
    assert r["eta"]["at"] is None, "an offline printer has no finish time to show"
    assert rows(sender)[0]["runningCount"] == 0, "a printer we cannot see is not counted as running"


async def test_the_offline_row_is_pushed_once_not_every_tick(state):
    sender = FakeSender(state)
    fleet = [a1()]
    n = PrintNotices(state, sender, printers=_provider(fleet))
    await n.announce_conditions(fleet[0], now=1000.0)
    fleet[0] = offline()
    for t in range(0, 600, 5):
        await n.announce_conditions(fleet[0], now=1010.0 + t)
    assert len(rows(sender)) == 1


async def test_coming_back_corrects_the_offline_card(state):
    """The card said Offline, the printer says Printing: push. A recovered printer must not look stuck.
    MUTATION: delete the `was_lost` / label-drift branch in `_reconcile_card`. This test fails."""
    sender = FakeSender(state)
    fleet = [a1()]
    n = PrintNotices(state, sender, printers=_provider(fleet))
    await n.announce_conditions(fleet[0], now=1000.0)
    fleet[0] = offline()
    await n.announce_conditions(fleet[0], now=1010.0)
    await n.announce_conditions(fleet[0], now=1100.0)
    assert row(rows(sender)[-1])["stateLabel"] == "Offline"
    fleet[0] = a1()
    await n.announce_conditions(fleet[0], now=1200.0)
    assert len(rows(sender)) == 2
    back = row(rows(sender)[-1])
    assert back["stateLabel"] == "Printing" and back["outcome"] is None and rows(sender)[-1]["runningCount"] == 1


async def test_a_blip_shorter_than_the_grace_costs_no_push_at_all(state):
    sender = FakeSender(state)
    fleet = [a1()]
    n = PrintNotices(state, sender, printers=_provider(fleet))
    await n.announce_conditions(fleet[0], now=1000.0)
    fleet[0] = offline()
    await n.announce_conditions(fleet[0], now=1010.0)
    fleet[0] = a1()
    await n.announce_conditions(fleet[0], now=1030.0)
    assert rows(sender) == []


async def test_a_printer_that_was_never_running_has_no_offline_row(state):
    sender = FakeSender(state)
    n = PrintNotices(state, sender, printers=_provider([offline()]))
    for t in range(0, 300, 10):
        await n.announce_conditions(offline(), now=1000.0 + t)
    assert rows(sender) == []


async def test_a_resume_no_event_announced_is_corrected_on_the_next_tick(state):
    """A hub restart loses the recorder's memory AND this object's paused-card keeper, so neither the resume event
    nor the keeper's `was_kept` branch can fire. The card still says Paused; the printer says Printing.
    MUTATION: delete the `st == "printing" and said is not None` branch in `_reconcile_card`. This test fails."""
    sender = FakeSender(state)
    fleet = [a1("paused")]
    n = PrintNotices(state, sender, printers=_provider(fleet))
    await n._tile(fleet[0], "update", now=1000.0)                    # the card the phone is holding: Paused
    assert row(rows(sender)[-1])["stateLabel"] == "Paused"
    n._tile_kept.clear()                                             # ... and the keeper's memory is gone
    fleet[0] = a1("printing")
    await n.announce_conditions(fleet[0], now=1060.0)
    assert row(rows(sender)[-1])["stateLabel"] == "Printing", [r["prints"][0]["stateLabel"] for r in rows(sender)]


async def test_a_card_that_already_says_printing_is_not_pushed_again(state):
    sender = FakeSender(state)
    fleet = [a1()]
    n = PrintNotices(state, sender, printers=_provider(fleet))
    await n._tile(fleet[0], "update", now=1000.0)
    sent = len(sender.activities)
    for t in range(1, 20):
        await n.announce_conditions(fleet[0], now=1000.0 + t * 5)
    assert len(sender.activities) == sent


async def test_the_lost_row_leaves_when_the_printer_returns_idle_and_others_are_still_printing(state):
    sender = FakeSender(state)
    other = printer(pid="u1", name="U1", st="printing", eta=in_hours(2))
    fleet = [a1(), other]
    n = PrintNotices(state, sender, printers=_provider(fleet))
    await n.announce_conditions(fleet[0], now=1000.0)
    fleet[0] = offline()
    await n.announce_conditions(fleet[0], now=1010.0)
    await n.announce_conditions(fleet[0], now=1100.0)
    assert {p["printerId"] for p in rows(sender)[-1]["prints"]} == {"u1", "bambu-a1"}
    assert rows(sender)[-1]["runningCount"] == 1
    fleet[0] = {"id": "bambu-a1", "name": "Bambu A1", "state": "idle", "online": True, "job": None}
    await n.announce_conditions(fleet[0], now=1200.0)
    assert [p["printerId"] for p in rows(sender)[-1]["prints"]] == ["u1"]


async def test_the_per_print_activity_gets_the_lost_row_too(state):
    state.register_activity("bambu-a1", "OWN")
    sender = FakeSender(state)
    fleet = [a1()]
    n = PrintNotices(state, sender, printers=_provider(fleet))
    await n.announce_conditions(fleet[0], now=1000.0)
    fleet[0] = offline()
    await n.announce_conditions(fleet[0], now=1010.0)
    await n.announce_conditions(fleet[0], now=1100.0)
    own = [a for a in sender.activities if a["token"] == "OWN"]
    assert own and own[-1]["content_state"]["prints"][0]["outcome"] == "lostTrack"
    assert not own[-1]["ending"], "losing sight of a printer is not the end of its activity"


def test_the_outcome_word_is_one_the_app_can_decode():
    """An unknown raw value fails the decode of the WHOLE update on the phone, silently."""
    import re
    from pathlib import Path
    swift = (Path(__file__).resolve().parents[2] / "PrinterPilot" / "Shared" / "PrintSnapshot.swift").read_text()
    cases = re.search(r"enum PrintActivityOutcome[^{]*\{(.*?)\n\}", swift, re.S).group(1)
    assert re.search(r"case\s+lostTrack\b", cases)
    assert pn.OUTCOME_FOR_EVENT[pn.EVENT_LOST] == "lostTrack"


async def test_coming_back_paused_corrects_the_offline_card(state):
    """The paused-card keeper pushes at most every ten minutes. A printer that was paused, vanished and came back
    paused inside that window would otherwise leave the card saying Offline.
    (The keeper forgets the card the moment the printer goes offline, which is what makes this work: MUTATION:
    delete `self._tile_kept.pop(pid, None)` in `_keep_paused_card_alive`'s not-paused branch and this fails.)"""
    sender = FakeSender(state)
    fleet = [a1("paused")]
    n = PrintNotices(state, sender, printers=_provider(fleet))
    await n.announce_conditions(fleet[0], now=1000.0)               # keeper pushes Paused
    fleet[0] = offline()
    await n.announce_conditions(fleet[0], now=1010.0)
    await n.announce_conditions(fleet[0], now=1100.0)               # card now says Offline
    assert row(rows(sender)[-1])["stateLabel"] == "Offline"
    fleet[0] = a1("paused")
    await n.announce_conditions(fleet[0], now=1200.0)               # 200 s after the keeper's last push
    assert row(rows(sender)[-1])["stateLabel"] == "Paused"


async def test_a_second_outage_is_announced_again(state):
    """MUTATION: delete `self._lost_shown.discard(pid)` in the running branch of `_reconcile_card`. Fails."""
    sender = FakeSender(state)
    fleet = [a1()]
    n = PrintNotices(state, sender, printers=_provider(fleet))
    for start in (1000.0, 5000.0):
        fleet[0] = a1()
        await n.announce_conditions(fleet[0], now=start)
        fleet[0] = offline()
        await n.announce_conditions(fleet[0], now=start + 10)
        await n.announce_conditions(fleet[0], now=start + 100)
    assert [row(r)["stateLabel"] for r in rows(sender)].count("Offline") == 2
